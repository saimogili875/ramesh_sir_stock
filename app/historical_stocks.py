"""Historical V3 daily candle caching, All-Stocks background job, and SELL margin snapshots."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.instruments import StockUniverse, select_strikes_around_spot
from app.investments import is_trading_day, last_completed_trading_day
from app.market_hours import IST
from app.models import HistoricalOptionBar, SellMarginSnapshot
from app.upstox import CANDLE_FAILED, UpstoxError, fetch_daily_candles_v3, get_upstox_call_stats


def list_past_trading_dates(
    expiry: Optional[str] = None,
    days_back: int = 30,
    now_ist: Optional[datetime] = None,
) -> list[str]:
    """Return past trading dates (newest first) before/on expiry, skipping weekends & NSE holidays."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    last_close = date.fromisoformat(last_completed_trading_day(cur_dt))
    if expiry:
        try:
            exp_d = date.fromisoformat(expiry[:10])
            if exp_d < last_close:
                last_close = exp_d
        except ValueError:
            pass

    dates: list[str] = []
    cur = last_close
    guard = 0
    while len(dates) < days_back and guard < 120:
        if is_trading_day(cur):
            dates.append(cur.isoformat())
        cur -= timedelta(days=1)
        guard += 1
    return dates


def upsert_historical_bar(
    db: Session,
    symbol: str,
    expiry: str,
    strike: float,
    option_type: str,
    trade_date: str,
    stock_close: Optional[float],
    option_close: Optional[float],
    volume: Optional[int],
    instrument_key: Optional[str],
) -> HistoricalOptionBar:
    """Insert or update cached HistoricalOptionBar for (contract, trade_date)."""
    existing = db.execute(
        select(HistoricalOptionBar).where(
            HistoricalOptionBar.symbol == symbol,
            HistoricalOptionBar.expiry == expiry,
            HistoricalOptionBar.strike == strike,
            HistoricalOptionBar.option_type == option_type,
            HistoricalOptionBar.trade_date == trade_date,
        )
    ).scalar_one_or_none()
    now_utc = datetime.now(timezone.utc)
    if existing is not None:
        existing.stock_close = stock_close
        existing.option_close = option_close
        existing.volume = volume
        existing.instrument_key = instrument_key or existing.instrument_key
        existing.fetched_at = now_utc
        return existing

    bar = HistoricalOptionBar(
        symbol=symbol,
        expiry=expiry,
        strike=strike,
        option_type=option_type,
        trade_date=trade_date,
        stock_close=stock_close,
        option_close=option_close,
        volume=volume,
        instrument_key=instrument_key,
        fetched_at=now_utc,
    )
    db.add(bar)
    db.flush()
    return bar


def save_sell_margin_snapshot(
    db: Session,
    symbol: str,
    expiry: str,
    strike: float,
    option_type: str,
    margin_date: str,
    margin: float,
    fetched_at: Optional[datetime] = None,
) -> SellMarginSnapshot:
    """Save or update daily SELL margin with date and fetch timestamp."""
    ts = fetched_at or datetime.now(timezone.utc)
    existing = db.execute(
        select(SellMarginSnapshot).where(
            SellMarginSnapshot.symbol == symbol,
            SellMarginSnapshot.expiry == expiry,
            SellMarginSnapshot.strike == strike,
            SellMarginSnapshot.option_type == option_type,
            SellMarginSnapshot.margin_date == margin_date,
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.margin = margin
        existing.fetched_at = ts
        return existing

    snap = SellMarginSnapshot(
        symbol=symbol,
        expiry=expiry,
        strike=strike,
        option_type=option_type,
        margin_date=margin_date,
        margin=margin,
        fetched_at=ts,
    )
    db.add(snap)
    db.flush()
    return snap


async def fetch_historical_for_symbol(
    db: Session,
    universe: StockUniverse,
    token: Optional[str],
    symbol: str,
    expiry: str,
    trade_date: str,
    client: Optional[httpx.AsyncClient] = None,
    now_ist: Optional[datetime] = None,
) -> tuple[int, Optional[str]]:
    """Fetch & cache HistoricalOptionBar rows for one stock on trade_date.

    Reuses already-cached rows. Returns (fetched_count, warning_or_error_message).
    """
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    if expiry < today_str:
        return 0, "Expired contracts need Upstox Plus"

    sym = symbol.strip().upper()
    entry = universe.stocks.get(sym)
    if entry is None:
        return 0, None
    contracts = entry.contracts_by_expiry.get(expiry, [])
    if not contracts:
        return 0, None

    cached_rows = db.execute(
        select(HistoricalOptionBar).where(
            HistoricalOptionBar.symbol == sym,
            HistoricalOptionBar.expiry == expiry,
            HistoricalOptionBar.trade_date == trade_date,
        )
    ).scalars().all()
    cached_keys = {(r.strike, r.option_type) for r in cached_rows}
    if len(cached_keys) >= len(contracts) or (len(cached_keys) > 0 and not token):
        return 0, None

    if not token:
        return 0, "Upstox not connected"

    # Respect 30-min Upstox call budget
    if get_upstox_call_stats()["calls_last_30m"] >= settings.max_calls_per_30min // 2:
        return 0, "Upstox API call budget reached; try again shortly"

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    fetched = 0
    failed: Optional[str] = None
    try:
        stock_bars, stock_err = await fetch_daily_candles_v3(
            token, entry.eq_instrument_key, trade_date, trade_date, client=http
        )
        if stock_err:
            return fetched, stock_err
        stock_tuple = stock_bars.get(trade_date)
        stock_close = stock_tuple[0] if stock_tuple is not None else None

        target_contracts = contracts
        if stock_close is not None:
            strikes = entry.strikes_by_expiry.get(expiry, [])
            win_strikes = set(
                select_strikes_around_spot(strikes, stock_close, settings.stock_atm_window)
            )
            if win_strikes:
                target_contracts = [c for c in contracts if c.strike in win_strikes]

        for c in target_contracts:
            if (c.strike, c.option_type) in cached_keys:
                continue
            if get_upstox_call_stats()["calls_last_30m"] >= settings.max_calls_per_30min // 2:
                db.commit()
                return fetched, "Upstox API call budget reached; try again shortly"
            opt_bars, opt_err = await fetch_daily_candles_v3(
                token, c.instrument_key, trade_date, trade_date, client=http
            )
            if opt_err == CANDLE_FAILED:
                failed = opt_err  # leave uncached so it is retried
                continue
            if opt_err:
                db.commit()
                return fetched, opt_err
            opt_tuple = opt_bars.get(trade_date)
            opt_close = opt_tuple[0] if opt_tuple is not None else None
            opt_vol = opt_tuple[1] if opt_tuple is not None else 0
            upsert_historical_bar(
                db,
                symbol=sym,
                expiry=expiry,
                strike=c.strike,
                option_type=c.option_type,
                trade_date=trade_date,
                stock_close=stock_close,
                option_close=opt_close,
                volume=opt_vol,
                instrument_key=c.instrument_key,
            )
            fetched += 1
        db.commit()
        return fetched, failed
    except UpstoxError as exc:
        db.rollback()
        return fetched, f"Upstox error ({exc.status_code})"
    finally:
        if owns_client:
            await http.aclose()


@dataclass
class HistoricalJobState:
    running: bool = False
    key: str = ""
    done: int = 0
    total: int = 0
    complete: bool = False
    error: Optional[str] = None
    finished_at: float = 0.0
    task: Optional[asyncio.Task] = field(default=None, repr=False)
