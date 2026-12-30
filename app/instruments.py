"""NSE F&O equity option instrument universe loader and strike/batch helpers."""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")
NSE_INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
SUPPORTED_INDICES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"}
INDEX_SYMBOLS = {
    "NIFTY",
    "BANKNIFTY",
    "FINNIFTY",
    "MIDCPNIFTY",
    "NIFTYNXT50",
    "INDIA VIX",
}


@dataclass(frozen=True)
class StockContract:
    symbol: str
    expiry: str
    strike: float
    option_type: str
    instrument_key: str
    lot_size: int


@dataclass
class StockUniverseEntry:
    symbol: str
    eq_instrument_key: str
    lot_size: int
    is_index: bool = False
    settlement_type: str = "physical"
    contracts_by_expiry: dict[str, list[StockContract]] = field(default_factory=dict)
    strikes_by_expiry: dict[str, list[float]] = field(default_factory=dict)


@dataclass
class StockUniverse:
    stocks: dict[str, StockUniverseEntry] = field(default_factory=dict)
    expiries: list[str] = field(default_factory=list)
    nearest_expiry: Optional[str] = None
    nifty_lot_size: Optional[int] = None
    loaded_at: Optional[str] = None
    warning: Optional[str] = None


def _normalize_expiry(raw_expiry: Any) -> Optional[str]:
    if raw_expiry is None or raw_expiry == "":
        return None
    if isinstance(raw_expiry, (int, float)):
        # Upstox NSE.json.gz uses epoch milliseconds
        ts_sec = raw_expiry / 1000.0 if raw_expiry > 1e10 else float(raw_expiry)
        return datetime.fromtimestamp(ts_sec, tz=IST).strftime("%Y-%m-%d")
    text = str(raw_expiry).strip()
    if text.isdigit() and len(text) >= 10:
        num = int(text)
        ts_sec = num / 1000.0 if num > 1e10 else float(num)
        return datetime.fromtimestamp(ts_sec, tz=IST).strftime("%Y-%m-%d")
    return text[:10] if len(text) >= 10 else text


def parse_nse_instruments(
    raw_items: list[dict[str, Any]],
    today_ist: Optional[str] = None,
) -> StockUniverse:
    """Build the NSE_FO stock + supported index (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY) universe."""
    eq_keys: dict[str, str] = {}
    index_keys: dict[str, str] = {}
    for item in raw_items:
        seg = item.get("segment")
        if seg == "NSE_EQ":
            inst_type = str(item.get("instrument_type") or "EQ").upper()
            if inst_type not in ("EQ", ""):
                continue
            symbol = str(item.get("trading_symbol") or "").strip().upper()
            key = str(item.get("instrument_key") or "").strip()
            if symbol and key and symbol not in INDEX_SYMBOLS:
                eq_keys[symbol] = key
        elif seg == "NSE_INDEX":
            symbol = str(item.get("trading_symbol") or "").strip().upper()
            key = str(item.get("instrument_key") or "").strip()
            if symbol in SUPPORTED_INDICES and key:
                index_keys[symbol] = key

    stocks: dict[str, StockUniverseEntry] = {}
    all_expiries: set[str] = set()
    nifty_lot_size: Optional[int] = None

    for item in raw_items:
        if item.get("segment") != "NSE_FO":
            continue
        opt_type = str(item.get("instrument_type") or "").strip().upper()
        if opt_type not in ("CE", "PE"):
            continue

        symbol = str(
            item.get("underlying_symbol")
            or item.get("asset_symbol")
            or item.get("name")
            or ""
        ).strip().upper()
        if symbol == "NIFTY" and nifty_lot_size is None:
            lot_raw_nifty = item.get("lot_size")
            if lot_raw_nifty is not None:
                parsed_lot = int(float(lot_raw_nifty))
                if parsed_lot > 0:
                    nifty_lot_size = parsed_lot

        is_supported_index = symbol in SUPPORTED_INDICES
        underlying_type = str(item.get("underlying_type") or "").strip().upper()
        if not is_supported_index:
            if underlying_type == "INDEX":
                continue
            if not symbol or symbol in INDEX_SYMBOLS:
                continue
            if symbol not in eq_keys:
                continue
            spot_key = eq_keys[symbol]
        else:
            spot_key = (
                str(item.get("underlying_key") or "").strip()
                or index_keys.get(symbol)
                or f"NSE_INDEX|{symbol}"
            )

        expiry = _normalize_expiry(item.get("expiry"))
        strike_raw = item.get("strike_price")
        lot_raw = item.get("lot_size")
        inst_key = str(item.get("instrument_key") or "").strip()
        if not expiry or strike_raw is None or lot_raw is None or not inst_key:
            continue

        lot_size = int(float(lot_raw))
        strike = float(strike_raw)
        if lot_size <= 0 or strike <= 0:
            continue

        entry = stocks.get(symbol)
        if entry is None:
            entry = StockUniverseEntry(
                symbol=symbol,
                eq_instrument_key=spot_key,
                lot_size=lot_size,
                is_index=is_supported_index,
                settlement_type="cash" if is_supported_index else "physical",
            )
            stocks[symbol] = entry

        contract = StockContract(
            symbol=symbol,
            expiry=expiry,
            strike=strike,
            option_type=opt_type,
            instrument_key=inst_key,
            lot_size=lot_size,
        )
        entry.contracts_by_expiry.setdefault(expiry, []).append(contract)
        all_expiries.add(expiry)

    for entry in stocks.values():
        for exp, contracts in entry.contracts_by_expiry.items():
            entry.strikes_by_expiry[exp] = sorted({c.strike for c in contracts})

    sorted_expiries = sorted(all_expiries)
    ref_today = today_ist or datetime.now(IST).strftime("%Y-%m-%d")
    future_expiries = [e for e in sorted_expiries if e >= ref_today]
    # Default to an expiry that company stocks trade, so weekly index expiries don't hide them
    index_symbols = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"}
    stock_expiries = {
        exp for sym, entry in stocks.items() if sym not in index_symbols for exp in entry.contracts_by_expiry
    }
    future_expiries = [e for e in future_expiries if e in stock_expiries] or future_expiries
    nearest_expiry = future_expiries[0] if future_expiries else (sorted_expiries[0] if sorted_expiries else None)

    return StockUniverse(
        stocks=stocks,
        expiries=sorted_expiries,
        nearest_expiry=nearest_expiry,
        nifty_lot_size=nifty_lot_size,
        loaded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _read_cached_gzip(cache_path: Path) -> list[dict[str, Any]]:
    raw_bytes = cache_path.read_bytes()
    decompressed = gzip.decompress(raw_bytes).decode("utf-8")
    data = json.loads(decompressed)
    if not isinstance(data, list):
        raise ValueError("Instruments JSON must be a list.")
    return data


def _is_cached_today_ist(cache_path: Path) -> bool:
    if not cache_path.exists():
        return False
    mtime = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=IST).date()
    return mtime == datetime.now(IST).date()


async def load_or_download_instruments(
    cache_path: Path,
    client: Optional[httpx.AsyncClient] = None,
    force: bool = False,
) -> StockUniverse:
    """Load NSE instruments from today's disk cache or download from Upstox."""
    if not force and _is_cached_today_ist(cache_path):
        try:
            items = _read_cached_gzip(cache_path)
            return parse_nse_instruments(items)
        except Exception:
            pass

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=30.0)
    try:
        resp = await http.get(NSE_INSTRUMENTS_URL)
        resp.raise_for_status()
        raw_bytes = resp.content
        decompressed = gzip.decompress(raw_bytes).decode("utf-8")
        items = json.loads(decompressed)
        if not isinstance(items, list):
            raise ValueError("Instruments JSON must be a list.")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(raw_bytes)
        return parse_nse_instruments(items)
    except Exception as exc:
        if cache_path.exists():
            try:
                items = _read_cached_gzip(cache_path)
                universe = parse_nse_instruments(items)
                universe.warning = f"Failed to download NSE instruments ({exc}); using cached copy."
                return universe
            except Exception:
                pass
        return StockUniverse(warning=f"Failed to load NSE instruments: {exc}")
    finally:
        if owns_client:
            await http.aclose()


def select_strikes_around_spot(
    strikes: list[float],
    spot: Optional[float],
    window: int = 10,
) -> list[float]:
    """Return strikes within +/- window steps of the strike nearest to spot."""
    if not strikes or spot is None or spot <= 0:
        return []
    ordered = sorted(strikes)
    atm_idx = min(range(len(ordered)), key=lambda i: abs(ordered[i] - spot))
    lo = max(0, atm_idx - max(0, window))
    hi = min(len(ordered), atm_idx + max(0, window) + 1)
    return ordered[lo:hi]


def chunk_keys(keys: list[str], max_size: int = 500) -> list[list[str]]:
    """Split instrument keys into batches of at most max_size (Upstox limit: 500)."""
    if max_size <= 0:
        raise ValueError("max_size must be positive.")
    return [keys[i : i + max_size] for i in range(0, len(keys), max_size)]
