"""Upstox API v2 client for OAuth login and Nifty option chain fetching."""

from __future__ import annotations

import statistics
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.instruments import chunk_keys
from app.models import AppSetting
from app.schemas import OptionRowIn
from app.security import decrypt_secret, encrypt_secret, mask_last4

IST = ZoneInfo("Asia/Kolkata")
NIFTY_INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"
UPSTOX_AUTH_URL = "https://api.upstox.com/v2/login/authorization/dialog"
UPSTOX_TOKEN_URL = "https://api.upstox.com/v2/login/authorization/token"
UPSTOX_OPTION_CHAIN_URL = "https://api.upstox.com/v2/option/chain"
UPSTOX_CONTRACTS_URL = "https://api.upstox.com/v2/option/contract"
UPSTOX_MARGIN_URL = "https://api.upstox.com/v2/charges/margin"
UPSTOX_LTP_URL = "https://api.upstox.com/v2/market-quote/ltp"
UPSTOX_QUOTES_URL = "https://api.upstox.com/v2/market-quote/quotes"
UPSTOX_HIST_CANDLE_URL = "https://api.upstox.com/v2/historical-candle"

_MONTHLY_MOVE_CACHE_TTL = 86400.0
_MONTHLY_MOVE_CACHE: dict[str, tuple[float, Optional[float]]] = {}

TOKEN_EXPIRES_KEY = "upstox_token_expires_at"
ANALYTICS_TOKEN_KEY = "upstox_analytics_token_enc"

_MARGIN_CACHE_TTL = 60.0
_MARGIN_CACHE: dict[tuple[str, int], tuple[float, Optional[float]]] = {}
_MARGIN_BACKOFF_SECONDS = 0.0
_MARGIN_BACKOFF_UNTIL = 0.0
_CALL_TIMESTAMPS: deque[float] = deque()


def reset_margin_cache() -> None:
    """Clear margin cache and 429 backoff state (useful for tests)."""
    global _MARGIN_BACKOFF_SECONDS, _MARGIN_BACKOFF_UNTIL
    _MARGIN_CACHE.clear()
    _MARGIN_BACKOFF_SECONDS = 0.0
    _MARGIN_BACKOFF_UNTIL = 0.0


def record_upstox_call() -> None:
    """Record an Upstox API call timestamp for rate-limit monitoring."""
    now = time.monotonic()
    _CALL_TIMESTAMPS.append(now)
    cutoff = now - 1800.0
    while _CALL_TIMESTAMPS and _CALL_TIMESTAMPS[0] < cutoff:
        _CALL_TIMESTAMPS.popleft()


def get_upstox_call_stats() -> dict[str, int]:
    """Return Upstox API call counts in the last 60s and 30m."""
    now = time.monotonic()
    cutoff_30m = now - 1800.0
    while _CALL_TIMESTAMPS and _CALL_TIMESTAMPS[0] < cutoff_30m:
        _CALL_TIMESTAMPS.popleft()
    cutoff_60s = now - 60.0
    calls_60s = sum(1 for ts in _CALL_TIMESTAMPS if ts >= cutoff_60s)
    return {
        "calls_last_60s": calls_60s,
        "calls_last_30m": len(_CALL_TIMESTAMPS),
    }


def reset_upstox_call_stats() -> None:
    """Clear recorded Upstox call timestamps (useful for tests)."""
    _CALL_TIMESTAMPS.clear()

TOKEN_KEY = "upstox_access_token"
TOKEN_DATE_KEY = "upstox_token_date"


class UpstoxError(Exception):
    """Structured error for Upstox API failures."""

    def __init__(
        self,
        message: str,
        status_code: int = 502,
        needs_relogin: bool = False,
        rate_limited: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.needs_relogin = needs_relogin
        self.rate_limited = rate_limited


def is_upstox_configured() -> bool:
    return bool(settings.upstox_api_key and settings.upstox_api_secret and settings.upstox_redirect_uri)


def build_login_url() -> str:
    if not settings.upstox_api_key or not settings.upstox_redirect_uri:
        raise UpstoxError(
            "UPSTOX_API_KEY and UPSTOX_REDIRECT_URI must be set in .env.",
            status_code=400,
        )
    params = urlencode(
        {
            "response_type": "code",
            "client_id": settings.upstox_api_key,
            "redirect_uri": settings.upstox_redirect_uri,
        }
    )
    return f"{UPSTOX_AUTH_URL}?{params}"


def _today_ist_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def _set_setting(db: Session, key: str, value: Optional[str]) -> None:
    row = db.get(AppSetting, key)
    now = datetime.now(IST)
    if row is None:
        db.add(AppSetting(key=key, value=value, updated_at=now))
    else:
        row.value = value
        row.updated_at = now


def _compute_daily_expiry_ist(now_ist: Optional[datetime] = None) -> datetime:
    """Upstox daily OAuth tokens expire at 03:30 IST the next morning."""
    now = now_ist or datetime.now(IST)
    cutoff_today = now.replace(hour=3, minute=30, second=0, microsecond=0)
    if now < cutoff_today:
        return cutoff_today
    return cutoff_today + timedelta(days=1)


def save_access_token(db: Session, token: str, now_ist: Optional[datetime] = None) -> None:
    now = now_ist or datetime.now(IST)
    expires = _compute_daily_expiry_ist(now)
    _set_setting(db, TOKEN_KEY, token)
    _set_setting(db, TOKEN_DATE_KEY, now.strftime("%Y-%m-%d"))
    _set_setting(db, TOKEN_EXPIRES_KEY, expires.isoformat())
    db.commit()


def clear_access_token(db: Session) -> None:
    _set_setting(db, TOKEN_KEY, None)
    _set_setting(db, TOKEN_DATE_KEY, None)
    _set_setting(db, TOKEN_EXPIRES_KEY, None)
    db.commit()


def save_analytics_token(
    db: Session, raw_token: str, encryption_key: Optional[str] = None
) -> str:
    """Encrypt and store the Upstox Analytics Token; returns its masked last 4 chars."""
    cleaned = raw_token.strip()
    if not cleaned:
        raise ValueError("Analytics token cannot be empty.")
    key = encryption_key if encryption_key is not None else settings.encryption_key
    enc = encrypt_secret(cleaned, key)
    _set_setting(db, ANALYTICS_TOKEN_KEY, enc)
    db.commit()
    return mask_last4(cleaned) or ""


def clear_analytics_token(db: Session) -> None:
    _set_setting(db, ANALYTICS_TOKEN_KEY, None)
    db.commit()


def get_active_token(
    db: Session,
    encryption_key: Optional[str] = None,
    now_ist: Optional[datetime] = None,
) -> dict[str, Any]:
    """Select the active Upstox token: Analytics Token first, else valid Daily OAuth token."""
    key = encryption_key if encryption_key is not None else settings.encryption_key
    analytics_row = db.get(AppSetting, ANALYTICS_TOKEN_KEY)
    analytics_token = decrypt_secret(analytics_row.value if analytics_row else None, key)
    if not analytics_token:
        env_token = (settings.upstox_analytics_token or "").strip()
        analytics_token = env_token or None
    analytics_masked = mask_last4(analytics_token)

    if analytics_token:
        return {
            "token": analytics_token,
            "mode": "analytics",
            "expires_at_ist": None,
            "needs_relogin": False,
            "analytics_masked": analytics_masked,
        }

    token_row = db.get(AppSetting, TOKEN_KEY)
    date_row = db.get(AppSetting, TOKEN_DATE_KEY)
    exp_row = db.get(AppSetting, TOKEN_EXPIRES_KEY)
    daily_token = token_row.value if token_row else None
    token_date = date_row.value if date_row else None

    if not daily_token:
        return {
            "token": None,
            "mode": "none",
            "expires_at_ist": None,
            "needs_relogin": True,
            "analytics_masked": None,
        }

    now = now_ist or datetime.now(IST)
    expires_at: Optional[datetime] = None
    if exp_row and exp_row.value:
        try:
            expires_at = datetime.fromisoformat(exp_row.value)
        except ValueError:
            expires_at = None

    if expires_at is not None:
        is_expired = now >= expires_at
        expires_str = expires_at.astimezone(IST).strftime("%Y-%m-%d 03:30 IST")
    else:
        today = now.strftime("%Y-%m-%d")
        is_expired = token_date != today
        expires_str = f"{today} 03:30 IST" if not is_expired else None

    if is_expired:
        return {
            "token": None,
            "mode": "expired",
            "expires_at_ist": expires_str,
            "needs_relogin": True,
            "analytics_masked": None,
        }

    return {
        "token": daily_token,
        "mode": "daily",
        "expires_at_ist": expires_str,
        "needs_relogin": False,
        "analytics_masked": None,
    }


def get_token_status(db: Session) -> dict[str, Any]:
    date_row = db.get(AppSetting, TOKEN_DATE_KEY)
    active = get_active_token(db)
    return {
        "configured": is_upstox_configured() or active["mode"] == "analytics",
        "connected": bool(active["token"]),
        "token_date": date_row.value if date_row else None,
        "needs_relogin": active["needs_relogin"],
        "mode": active["mode"],
        "expires_at_ist": active["expires_at_ist"],
        "analytics_masked": active["analytics_masked"],
        "token": active["token"],
    }


def _handle_upstox_response(resp: httpx.Response) -> dict[str, Any]:
    if resp.status_code == 401:
        raise UpstoxError(
            "Upstox daily access token expired or invalid. Please re-login.",
            status_code=401,
            needs_relogin=True,
        )
    if resp.status_code == 429:
        raise UpstoxError(
            "Upstox API rate limit reached. Showing last saved data.",
            status_code=429,
            rate_limited=True,
        )
    if resp.status_code >= 400:
        detail = resp.text[:200]
        raise UpstoxError(
            f"Upstox API error ({resp.status_code}): {detail}",
            status_code=502,
        )
    try:
        return resp.json()
    except Exception as exc:
        raise UpstoxError(f"Invalid JSON from Upstox: {exc}", status_code=502) from exc


async def exchange_code_for_token(
    code: str, client: Optional[httpx.AsyncClient] = None
) -> str:
    if not is_upstox_configured():
        raise UpstoxError("Upstox API credentials are missing in .env.", status_code=400)

    payload = {
        "code": code,
        "client_id": settings.upstox_api_key,
        "client_secret": settings.upstox_api_secret,
        "redirect_uri": settings.upstox_redirect_uri,
        "grant_type": "authorization_code",
    }
    headers = {"Accept": "application/json"}

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http.post(UPSTOX_TOKEN_URL, data=payload, headers=headers)
        data = _handle_upstox_response(resp)
        token = data.get("access_token")
        if not token:
            raise UpstoxError("Upstox token response did not include access_token.")
        return str(token)
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error contacting Upstox: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


async def fetch_ltp_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, float]:
    """Fetch last_price for up to 500 instrument keys per Upstox LTP request."""
    if not instrument_keys:
        return {}

    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, float] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            payload = _handle_upstox_response(resp)
            data = payload.get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                ltp_raw = item.get("last_price")
                if ltp_raw is None:
                    continue
                token = str(item.get("instrument_token") or dict_key)
                results[token] = float(ltp_raw)
                # Also map colon-normalized form if needed
                if dict_key not in results:
                    results[dict_key] = float(ltp_raw)
        return results
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error fetching LTP batch: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


def _parse_last_trade_time(raw_val: Any) -> Optional[datetime]:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, (int, float)):
        sec = raw_val / 1000.0 if raw_val > 1e10 else float(raw_val)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    text = str(raw_val).strip()
    if text.isdigit() and len(text) >= 10:
        num = int(text)
        sec = num / 1000.0 if num > 1e10 else float(num)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def fetch_quotes_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, dict[str, Any]]:
    """Fetch full market quotes (ltp, oi, volume, last_trade_time) in batches <= 500."""
    if not instrument_keys:
        return {}
    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, dict[str, Any]] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_QUOTES_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            if resp.status_code >= 400:
                continue
            data = resp.json().get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                token = str(item.get("instrument_token") or dict_key)
                parsed = {
                    "ltp": float(item["last_price"]) if item.get("last_price") is not None else None,
                    "oi": int(float(item["oi"])) if item.get("oi") is not None else None,
                    "volume": int(float(item["volume"])) if item.get("volume") is not None else None,
                    "last_trade_time": _parse_last_trade_time(item.get("last_trade_time")),
                }
                results[token] = parsed
                if dict_key not in results:
                    results[dict_key] = parsed
        return results
    except Exception:
        return results
    finally:
        if owns_client:
            await http.aclose()


async def fetch_typical_monthly_move(
    access_token: str,
    instrument_key: str,
    client: Optional[httpx.AsyncClient] = None,
) -> Optional[float]:
    """Return median monthly % move over up to 12 recent months from Upstox historical candles."""
    if not instrument_key:
        return None
    now = time.monotonic()
    cached = _MONTHLY_MOVE_CACHE.get(instrument_key)
    if cached is not None and (now - cached[0]) < _MONTHLY_MOVE_CACHE_TTL:
        return cached[1]

    to_date = datetime.now(IST).strftime("%Y-%m-%d")
    url = f"{UPSTOX_HIST_CANDLE_URL}/{quote(instrument_key, safe='')}/month/{to_date}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)
    try:
        record_upstox_call()
        resp = await http.get(url, headers=headers)
        if resp.status_code >= 400:
            _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
            return None
        candles = (resp.json().get("data") or {}).get("candles") or []
        moves: list[float] = []
        for c in candles[:12]:
            if isinstance(c, list) and len(c) >= 5:
                op = float(c[1])
                cl = float(c[4])
                if op > 0:
                    moves.append(abs(cl - op) / op * 100.0)
        val = round(statistics.median(moves), 2) if moves else None
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, val)
        return val
    except Exception:
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
        return None
    finally:
        if owns_client:
            await http.aclose()


async def probe_token_capabilities(
    access_token: str,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """Test LTP, option chain, and margin endpoints to report which ones the token allows."""
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)

    async def _probe(coro) -> dict[str, Any]:
        try:
            record_upstox_call()
            resp = await coro
            if resp.status_code < 400:
                return {"allowed": True, "error": None}
            return {"allowed": False, "error": f"HTTP {resp.status_code}: {resp.text[:160]}"}
        except Exception as exc:
            return {"allowed": False, "error": str(exc)}

    try:
        ltp_res = await _probe(
            http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        chain_res = await _probe(
            http.get(
                UPSTOX_CONTRACTS_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        margin_res = await _probe(
            http.post(
                UPSTOX_MARGIN_URL,
                json={
                    "instruments": [
                        {
                            "instrument_key": "NSE_EQ|INE002A01018",
                            "quantity": 1,
                            "transaction_type": "BUY",
                            "product": "D",
                        }
                    ]
                },
                headers={**headers, "Content-Type": "application/json"},
            )
        )
        allowed_list = [
            name
            for name, res in (
                ("ltp", ltp_res),
                ("option_chain", chain_res),
                ("margin", margin_res),
            )
            if res["allowed"]
        ]
        return {
            "ok": ltp_res["allowed"],
            "ltp": ltp_res,
            "option_chain": chain_res,
            "margin": margin_res,
            "allowed_list": allowed_list,
        }
    finally:
        if owns_client:
            await http.aclose()


async def fetch_nearest_expiry(
    access_token: str, client: Optional[httpx.AsyncClient] = None
) -> str:
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http.get(
            UPSTOX_CONTRACTS_URL,
            params={"instrument_key": NIFTY_INSTRUMENT_KEY},
            headers=headers,
        )
        data = _handle_upstox_response(resp)
        expiries = sorted(
            {str(item["expiry"]) for item in data.get("data", []) if item.get("expiry")}
        )
        if not expiries:
            raise UpstoxError("No Nifty option expiries returned by Upstox.")
        return expiries[0]
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error fetching expiries: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


async def fetch_ltp_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, float]:
    """Fetch last_price for up to 500 instrument keys per Upstox LTP request."""
    if not instrument_keys:
        return {}

    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, float] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            payload = _handle_upstox_response(resp)
            data = payload.get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                ltp_raw = item.get("last_price")
                if ltp_raw is None:
                    continue
                token = str(item.get("instrument_token") or dict_key)
                results[token] = float(ltp_raw)
                # Also map colon-normalized form if needed
                if dict_key not in results:
                    results[dict_key] = float(ltp_raw)
        return results
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error fetching LTP batch: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


def _parse_last_trade_time(raw_val: Any) -> Optional[datetime]:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, (int, float)):
        sec = raw_val / 1000.0 if raw_val > 1e10 else float(raw_val)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    text = str(raw_val).strip()
    if text.isdigit() and len(text) >= 10:
        num = int(text)
        sec = num / 1000.0 if num > 1e10 else float(num)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def fetch_quotes_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, dict[str, Any]]:
    """Fetch full market quotes (ltp, oi, volume, last_trade_time) in batches <= 500."""
    if not instrument_keys:
        return {}
    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, dict[str, Any]] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_QUOTES_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            if resp.status_code >= 400:
                continue
            data = resp.json().get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                token = str(item.get("instrument_token") or dict_key)
                parsed = {
                    "ltp": float(item["last_price"]) if item.get("last_price") is not None else None,
                    "oi": int(float(item["oi"])) if item.get("oi") is not None else None,
                    "volume": int(float(item["volume"])) if item.get("volume") is not None else None,
                    "last_trade_time": _parse_last_trade_time(item.get("last_trade_time")),
                }
                results[token] = parsed
                if dict_key not in results:
                    results[dict_key] = parsed
        return results
    except Exception:
        return results
    finally:
        if owns_client:
            await http.aclose()


async def fetch_typical_monthly_move(
    access_token: str,
    instrument_key: str,
    client: Optional[httpx.AsyncClient] = None,
) -> Optional[float]:
    """Return median monthly % move over up to 12 recent months from Upstox historical candles."""
    if not instrument_key:
        return None
    now = time.monotonic()
    cached = _MONTHLY_MOVE_CACHE.get(instrument_key)
    if cached is not None and (now - cached[0]) < _MONTHLY_MOVE_CACHE_TTL:
        return cached[1]

    to_date = datetime.now(IST).strftime("%Y-%m-%d")
    url = f"{UPSTOX_HIST_CANDLE_URL}/{quote(instrument_key, safe='')}/month/{to_date}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)
    try:
        record_upstox_call()
        resp = await http.get(url, headers=headers)
        if resp.status_code >= 400:
            _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
            return None
        candles = (resp.json().get("data") or {}).get("candles") or []
        moves: list[float] = []
        for c in candles[:12]:
            if isinstance(c, list) and len(c) >= 5:
                op = float(c[1])
                cl = float(c[4])
                if op > 0:
                    moves.append(abs(cl - op) / op * 100.0)
        val = round(statistics.median(moves), 2) if moves else None
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, val)
        return val
    except Exception:
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
        return None
    finally:
        if owns_client:
            await http.aclose()


async def probe_token_capabilities(
    access_token: str,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """Test LTP, option chain, and margin endpoints to report which ones the token allows."""
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)

    async def _probe(coro) -> dict[str, Any]:
        try:
            record_upstox_call()
            resp = await coro
            if resp.status_code < 400:
                return {"allowed": True, "error": None}
            return {"allowed": False, "error": f"HTTP {resp.status_code}: {resp.text[:160]}"}
        except Exception as exc:
            return {"allowed": False, "error": str(exc)}

    try:
        ltp_res = await _probe(
            http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        chain_res = await _probe(
            http.get(
                UPSTOX_CONTRACTS_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        margin_res = await _probe(
            http.post(
                UPSTOX_MARGIN_URL,
                json={
                    "instruments": [
                        {
                            "instrument_key": "NSE_EQ|INE002A01018",
                            "quantity": 1,
                            "transaction_type": "BUY",
                            "product": "D",
                        }
                    ]
                },
                headers={**headers, "Content-Type": "application/json"},
            )
        )
        allowed_list = [
            name
            for name, res in (
                ("ltp", ltp_res),
                ("option_chain", chain_res),
                ("margin", margin_res),
            )
            if res["allowed"]
        ]
        return {
            "ok": ltp_res["allowed"],
            "ltp": ltp_res,
            "option_chain": chain_res,
            "margin": margin_res,
            "allowed_list": allowed_list,
        }
    finally:
        if owns_client:
            await http.aclose()


def parse_upstox_option_chain(
    payload: dict[str, Any], fallback_expiry: Optional[str] = None
) -> tuple[list[OptionRowIn], Optional[float], Optional[str]]:
    """Parse Upstox /v2/option/chain JSON into OptionRowIn items, spot, and expiry."""
    items: list[OptionRowIn] = []
    spot: Optional[float] = None
    resolved_expiry = fallback_expiry

    for entry in payload.get("data", []):
        strike = entry.get("strike_price")
        expiry = entry.get("expiry") or fallback_expiry
        if strike is None or not expiry:
            continue
        resolved_expiry = str(expiry)

        if spot is None and entry.get("underlying_spot_price") is not None:
            spot = float(entry["underlying_spot_price"])

        for leg_key, opt_type in (("call_options", "CE"), ("put_options", "PE")):
            leg = entry.get(leg_key) or {}
            market_data = leg.get("market_data") or {}
            raw_ltp = market_data.get("ltp")
            raw_oi = market_data.get("oi")
            raw_key = leg.get("instrument_key")
            items.append(
                OptionRowIn(
                    expiry=str(expiry),
                    strike=float(strike),
                    option_type=opt_type,
                    ltp=float(raw_ltp) if raw_ltp is not None else None,
                    oi=int(float(raw_oi)) if raw_oi is not None else None,
                    nifty_spot=spot,
                    instrument_key=str(raw_key) if raw_key else None,
                )
            )

    return items, spot, resolved_expiry


async def fetch_option_chain(
    access_token: str,
    expiry_date: Optional[str] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> tuple[list[OptionRowIn], Optional[float], Optional[str]]:
    """Fetch Nifty option chain from Upstox and return parsed OptionRowIn records."""
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        target_expiry = expiry_date or await fetch_nearest_expiry(access_token, client=http)
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
        }
        resp = await http.get(
            UPSTOX_OPTION_CHAIN_URL,
            params={
                "instrument_key": NIFTY_INSTRUMENT_KEY,
                "expiry_date": target_expiry,
            },
            headers=headers,
        )
        data = _handle_upstox_response(resp)
        items, spot, resolved = parse_upstox_option_chain(data, fallback_expiry=target_expiry)
        if not items:
            raise UpstoxError(f"Upstox returned no option rows for expiry {target_expiry}.")
        return items, spot, resolved
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error fetching option chain: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


async def fetch_ltp_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, float]:
    """Fetch last_price for up to 500 instrument keys per Upstox LTP request."""
    if not instrument_keys:
        return {}

    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, float] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            payload = _handle_upstox_response(resp)
            data = payload.get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                ltp_raw = item.get("last_price")
                if ltp_raw is None:
                    continue
                token = str(item.get("instrument_token") or dict_key)
                results[token] = float(ltp_raw)
                # Also map colon-normalized form if needed
                if dict_key not in results:
                    results[dict_key] = float(ltp_raw)
        return results
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error fetching LTP batch: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


def _parse_last_trade_time(raw_val: Any) -> Optional[datetime]:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, (int, float)):
        sec = raw_val / 1000.0 if raw_val > 1e10 else float(raw_val)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    text = str(raw_val).strip()
    if text.isdigit() and len(text) >= 10:
        num = int(text)
        sec = num / 1000.0 if num > 1e10 else float(num)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def fetch_quotes_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, dict[str, Any]]:
    """Fetch full market quotes (ltp, oi, volume, last_trade_time) in batches <= 500."""
    if not instrument_keys:
        return {}
    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, dict[str, Any]] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_QUOTES_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            if resp.status_code >= 400:
                continue
            data = resp.json().get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                token = str(item.get("instrument_token") or dict_key)
                parsed = {
                    "ltp": float(item["last_price"]) if item.get("last_price") is not None else None,
                    "oi": int(float(item["oi"])) if item.get("oi") is not None else None,
                    "volume": int(float(item["volume"])) if item.get("volume") is not None else None,
                    "last_trade_time": _parse_last_trade_time(item.get("last_trade_time")),
                }
                results[token] = parsed
                if dict_key not in results:
                    results[dict_key] = parsed
        return results
    except Exception:
        return results
    finally:
        if owns_client:
            await http.aclose()


async def fetch_typical_monthly_move(
    access_token: str,
    instrument_key: str,
    client: Optional[httpx.AsyncClient] = None,
) -> Optional[float]:
    """Return median monthly % move over up to 12 recent months from Upstox historical candles."""
    if not instrument_key:
        return None
    now = time.monotonic()
    cached = _MONTHLY_MOVE_CACHE.get(instrument_key)
    if cached is not None and (now - cached[0]) < _MONTHLY_MOVE_CACHE_TTL:
        return cached[1]

    to_date = datetime.now(IST).strftime("%Y-%m-%d")
    url = f"{UPSTOX_HIST_CANDLE_URL}/{quote(instrument_key, safe='')}/month/{to_date}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)
    try:
        record_upstox_call()
        resp = await http.get(url, headers=headers)
        if resp.status_code >= 400:
            _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
            return None
        candles = (resp.json().get("data") or {}).get("candles") or []
        moves: list[float] = []
        for c in candles[:12]:
            if isinstance(c, list) and len(c) >= 5:
                op = float(c[1])
                cl = float(c[4])
                if op > 0:
                    moves.append(abs(cl - op) / op * 100.0)
        val = round(statistics.median(moves), 2) if moves else None
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, val)
        return val
    except Exception:
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
        return None
    finally:
        if owns_client:
            await http.aclose()


async def probe_token_capabilities(
    access_token: str,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """Test LTP, option chain, and margin endpoints to report which ones the token allows."""
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)

    async def _probe(coro) -> dict[str, Any]:
        try:
            record_upstox_call()
            resp = await coro
            if resp.status_code < 400:
                return {"allowed": True, "error": None}
            return {"allowed": False, "error": f"HTTP {resp.status_code}: {resp.text[:160]}"}
        except Exception as exc:
            return {"allowed": False, "error": str(exc)}

    try:
        ltp_res = await _probe(
            http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        chain_res = await _probe(
            http.get(
                UPSTOX_CONTRACTS_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        margin_res = await _probe(
            http.post(
                UPSTOX_MARGIN_URL,
                json={
                    "instruments": [
                        {
                            "instrument_key": "NSE_EQ|INE002A01018",
                            "quantity": 1,
                            "transaction_type": "BUY",
                            "product": "D",
                        }
                    ]
                },
                headers={**headers, "Content-Type": "application/json"},
            )
        )
        allowed_list = [
            name
            for name, res in (
                ("ltp", ltp_res),
                ("option_chain", chain_res),
                ("margin", margin_res),
            )
            if res["allowed"]
        ]
        return {
            "ok": ltp_res["allowed"],
            "ltp": ltp_res,
            "option_chain": chain_res,
            "margin": margin_res,
            "allowed_list": allowed_list,
        }
    finally:
        if owns_client:
            await http.aclose()


def _extract_item_margin(entry: dict[str, Any]) -> Optional[float]:
    total = entry.get("total_margin")
    if total is not None:
        return round(float(total), 2)
    span = entry.get("span_margin")
    exposure = entry.get("exposure_margin")
    if span is not None or exposure is not None:
        return round(float(span or 0.0) + float(exposure or 0.0), 2)
    return None


async def fetch_sell_margins(
    access_token: str,
    items: list[tuple[str, int]],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Optional[float]]:
    """Fetch SELL margin for (instrument_key, quantity) pairs in batches <= 20 with 60s cache.

    Never raises: returns None for any key whose margin cannot be fetched.
    """
    global _MARGIN_BACKOFF_SECONDS, _MARGIN_BACKOFF_UNTIL

    results: dict[str, Optional[float]] = {}
    if not items:
        return results

    now = time.monotonic()
    uncached: list[tuple[str, int]] = []
    seen: set[str] = set()
    for inst_key, qty in items:
        if not inst_key or qty <= 0 or inst_key in seen:
            continue
        seen.add(inst_key)
        cached = _MARGIN_CACHE.get((inst_key, qty))
        if cached is not None and (now - cached[0]) < _MARGIN_CACHE_TTL:
            results[inst_key] = cached[1]
        else:
            uncached.append((inst_key, qty))

    if not uncached:
        return results

    if now < _MARGIN_BACKOFF_UNTIL:
        for inst_key, _ in uncached:
            results[inst_key] = None
        return results

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)
    try:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {access_token}",
        }
        for i in range(0, len(uncached), 20):
            batch = uncached[i : i + 20]
            payload = {
                "instruments": [
                    {
                        "instrument_key": inst_key,
                        "quantity": qty,
                        "transaction_type": "SELL",
                        "product": "D",
                    }
                    for inst_key, qty in batch
                ]
            }
            try:
                record_upstox_call()
                resp = await http.post(UPSTOX_MARGIN_URL, json=payload, headers=headers)
                req_now = time.monotonic()
                if resp.status_code == 429:
                    _MARGIN_BACKOFF_SECONDS = min(
                        max(_MARGIN_BACKOFF_SECONDS * 2, 2.0),
                        10.0,
                    )
                    _MARGIN_BACKOFF_UNTIL = req_now + _MARGIN_BACKOFF_SECONDS
                    for inst_key, _ in batch:
                        results[inst_key] = None
                    continue
                if resp.status_code >= 400:
                    for inst_key, qty in batch:
                        _MARGIN_CACHE[(inst_key, qty)] = (req_now, None)
                        results[inst_key] = None
                    continue

                _MARGIN_BACKOFF_SECONDS = 0.0
                _MARGIN_BACKOFF_UNTIL = 0.0
                data = resp.json().get("data") or {}
                margins_list = data.get("margins") or []
                if isinstance(margins_list, list) and len(margins_list) == len(batch):
                    for (inst_key, qty), m_entry in zip(batch, margins_list):
                        val = _extract_item_margin(m_entry) if isinstance(m_entry, dict) else None
                        _MARGIN_CACHE[(inst_key, qty)] = (req_now, val)
                        results[inst_key] = val
                elif len(batch) == 1:
                    raw = data.get("final_margin")
                    if raw is None:
                        raw = data.get("required_margin")
                    val = round(float(raw), 2) if raw is not None else None
                    inst_key, qty = batch[0]
                    _MARGIN_CACHE[(inst_key, qty)] = (req_now, val)
                    results[inst_key] = val
                else:
                    for inst_key, qty in batch:
                        _MARGIN_CACHE[(inst_key, qty)] = (req_now, None)
                        results[inst_key] = None
            except Exception:
                req_now = time.monotonic()
                for inst_key, _ in batch:
                    results[inst_key] = None
                _ = req_now
        return results
    finally:
        if owns_client:
            await http.aclose()


async def fetch_sell_margin(
    access_token: str,
    instrument_key: str,
    quantity: int,
    client: Optional[httpx.AsyncClient] = None,
) -> Optional[float]:
    """Fetch SELL margin for a single instrument; returns None on failure."""
    res = await fetch_sell_margins(access_token, [(instrument_key, quantity)], client=client)
    return res.get(instrument_key)


async def fetch_ltp_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, float]:
    """Fetch last_price for up to 500 instrument keys per Upstox LTP request."""
    if not instrument_keys:
        return {}

    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, float] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            payload = _handle_upstox_response(resp)
            data = payload.get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                ltp_raw = item.get("last_price")
                if ltp_raw is None:
                    continue
                token = str(item.get("instrument_token") or dict_key)
                results[token] = float(ltp_raw)
                # Also map colon-normalized form if needed
                if dict_key not in results:
                    results[dict_key] = float(ltp_raw)
        return results
    except httpx.HTTPError as exc:
        raise UpstoxError(f"Network error fetching LTP batch: {exc}") from exc
    finally:
        if owns_client:
            await http.aclose()


def _parse_last_trade_time(raw_val: Any) -> Optional[datetime]:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, (int, float)):
        sec = raw_val / 1000.0 if raw_val > 1e10 else float(raw_val)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    text = str(raw_val).strip()
    if text.isdigit() and len(text) >= 10:
        num = int(text)
        sec = num / 1000.0 if num > 1e10 else float(num)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def fetch_quotes_batch(
    access_token: str,
    instrument_keys: list[str],
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, dict[str, Any]]:
    """Fetch full market quotes (ltp, oi, volume, last_trade_time) in batches <= 500."""
    if not instrument_keys:
        return {}
    unique_keys = list(dict.fromkeys(k for k in instrument_keys if k))
    results: dict[str, dict[str, Any]] = {}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        for batch in chunk_keys(unique_keys, max_size=500):
            record_upstox_call()
            resp = await http.get(
                UPSTOX_QUOTES_URL,
                params={"instrument_key": ",".join(batch)},
                headers=headers,
            )
            if resp.status_code >= 400:
                continue
            data = resp.json().get("data") or {}
            for dict_key, item in data.items():
                if not isinstance(item, dict):
                    continue
                token = str(item.get("instrument_token") or dict_key)
                parsed = {
                    "ltp": float(item["last_price"]) if item.get("last_price") is not None else None,
                    "oi": int(float(item["oi"])) if item.get("oi") is not None else None,
                    "volume": int(float(item["volume"])) if item.get("volume") is not None else None,
                    "last_trade_time": _parse_last_trade_time(item.get("last_trade_time")),
                }
                results[token] = parsed
                if dict_key not in results:
                    results[dict_key] = parsed
        return results
    except Exception:
        return results
    finally:
        if owns_client:
            await http.aclose()


async def fetch_typical_monthly_move(
    access_token: str,
    instrument_key: str,
    client: Optional[httpx.AsyncClient] = None,
) -> Optional[float]:
    """Return median monthly % move over up to 12 recent months from Upstox historical candles."""
    if not instrument_key:
        return None
    now = time.monotonic()
    cached = _MONTHLY_MOVE_CACHE.get(instrument_key)
    if cached is not None and (now - cached[0]) < _MONTHLY_MOVE_CACHE_TTL:
        return cached[1]

    to_date = datetime.now(IST).strftime("%Y-%m-%d")
    url = f"{UPSTOX_HIST_CANDLE_URL}/{quote(instrument_key, safe='')}/month/{to_date}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)
    try:
        record_upstox_call()
        resp = await http.get(url, headers=headers)
        if resp.status_code >= 400:
            _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
            return None
        candles = (resp.json().get("data") or {}).get("candles") or []
        moves: list[float] = []
        for c in candles[:12]:
            if isinstance(c, list) and len(c) >= 5:
                op = float(c[1])
                cl = float(c[4])
                if op > 0:
                    moves.append(abs(cl - op) / op * 100.0)
        val = round(statistics.median(moves), 2) if moves else None
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, val)
        return val
    except Exception:
        _MONTHLY_MOVE_CACHE[instrument_key] = (now, None)
        return None
    finally:
        if owns_client:
            await http.aclose()


async def probe_token_capabilities(
    access_token: str,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """Test LTP, option chain, and margin endpoints to report which ones the token allows."""
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)

    async def _probe(coro) -> dict[str, Any]:
        try:
            record_upstox_call()
            resp = await coro
            if resp.status_code < 400:
                return {"allowed": True, "error": None}
            return {"allowed": False, "error": f"HTTP {resp.status_code}: {resp.text[:160]}"}
        except Exception as exc:
            return {"allowed": False, "error": str(exc)}

    try:
        ltp_res = await _probe(
            http.get(
                UPSTOX_LTP_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        chain_res = await _probe(
            http.get(
                UPSTOX_CONTRACTS_URL,
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
                headers=headers,
            )
        )
        margin_res = await _probe(
            http.post(
                UPSTOX_MARGIN_URL,
                json={
                    "instruments": [
                        {
                            "instrument_key": "NSE_EQ|INE002A01018",
                            "quantity": 1,
                            "transaction_type": "BUY",
                            "product": "D",
                        }
                    ]
                },
                headers={**headers, "Content-Type": "application/json"},
            )
        )
        allowed_list = [
            name
            for name, res in (
                ("ltp", ltp_res),
                ("option_chain", chain_res),
                ("margin", margin_res),
            )
            if res["allowed"]
        ]
        return {
            "ok": ltp_res["allowed"],
            "ltp": ltp_res,
            "option_chain": chain_res,
            "margin": margin_res,
            "allowed_list": allowed_list,
        }
    finally:
        if owns_client:
            await http.aclose()
