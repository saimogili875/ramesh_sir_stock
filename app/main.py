"""FastAPI application for the personal Nifty options dashboard."""

from __future__ import annotations

import asyncio
import csv
import hmac
import io
import logging
import math
import os
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.calc import (
    be_move_pct,
    beyond_be_target,
    break_even,
    classify_option,
    compute_option_metrics,
    estimate_charges,
    estimate_roundtrip_charges,
    is_price_suspect,
    is_thin_edge,
    margin_required,
    payoff_curve,
)
from app.config import settings
from app.database import get_db, init_db, log_db_error
from app.market_hours import MARKET_CLOSE_TIME, MARKET_OPEN_TIME, NSE_HOLIDAYS, is_market_open, market_status_label
from app.models import OptionRow, StockOptionRow, Trade
from app.schemas import (
    OptionRowComputed,
    OptionRowIn,
    OptionsResponse,
    StockOptionRowComputed,
    StockOptionRowIn,
    StockOptionsResponse,
    TradeCloseIn,
    TradeIn,
    TradeOut,
    VisibleStocksIn,
)
from app.instruments import (
    StockUniverse,
    load_or_download_instruments,
    select_strikes_around_spot,
)
from app.security import (
    OAUTH_STATE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    LoginRateLimiter,
    create_oauth_state_token,
    create_session_token,
    normalize_password_hash,
    validate_admin_password_hash,
    validate_session_secret,
    verify_admin_credentials,
    verify_admin_credentials_with_reason,
    verify_oauth_state_token,
    verify_session_token,
)
from app.upstox import (
    UpstoxError,
    build_login_url,
    clear_access_token,
    clear_analytics_token,
    exchange_code_for_token,
    fetch_ltp_batch,
    fetch_option_chain,
    fetch_quotes_batch,
    fetch_sell_margins,
    fetch_typical_monthly_move,
    get_active_token,
    get_token_status,
    get_upstox_call_stats,
    mark_analytics_token_invalid,
    record_upstox_call,
    save_access_token,
    save_analytics_token,
    probe_token_capabilities,
)

logger = logging.getLogger("nifty_dashboard")
IST = ZoneInfo("Asia/Kolkata")
login_limiter = LoginRateLimiter()


@dataclass
class PollerState:
    last_fetch_time: Optional[str] = None
    last_warning: Optional[str] = None
    poller_state: str = "stopped"
    poller_reason: Optional[str] = None
    last_error: Optional[str] = None
    last_error_time: Optional[str] = None
    needs_relogin: bool = False
    throttled: bool = False
    effective_poll: float = settings.poll_seconds
    backoff_seconds: float = settings.poll_seconds
    active_expiry: Optional[str] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


poller = PollerState()
active_ws_clients: set[int] = set()


@dataclass
class StockPollerState:
    universe: StockUniverse = field(default_factory=StockUniverse)
    instruments_loading: bool = False
    visible_symbols: set[str] = field(default_factory=set)
    selected_symbols: set[str] = field(default_factory=set)
    qualified_symbols: set[str] = field(default_factory=set)
    warm_cursor: int = 0
    active_expiry: Optional[str] = None
    last_fetch_time: Optional[str] = None
    last_warning: Optional[str] = None
    poller_state: str = "stopped"
    poller_reason: Optional[str] = None
    last_error: Optional[str] = None
    last_error_time: Optional[str] = None
    needs_relogin: bool = False
    throttled: bool = False
    effective_hot_poll: float = settings.hot_poll_seconds
    backoff_seconds: float = settings.hot_poll_seconds
    margin_fetching: bool = False
    margin_fetched: int = 0
    margin_total: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


stock_poller = StockPollerState()


def select_tier_symbols(
    universe: StockUniverse,
    hot_set: set[str],
    warm_cursor: int,
    hot_poll_seconds: float,
    warm_sweep_seconds: float,
) -> tuple[list[str], list[str], int]:
    """Split universe stocks into HOT tier and a rotating WARM chunk."""
    hot = sorted(s for s in hot_set if s in universe.stocks)
    warm_pool = sorted(s for s in universe.stocks if s not in hot_set)
    if not warm_pool:
        return hot, [], 0
    steps_per_sweep = max(1, int(math.ceil(warm_sweep_seconds / max(0.5, hot_poll_seconds))))
    chunk_size = max(1, int(math.ceil(len(warm_pool) / steps_per_sweep)))
    warm_batch = [
        warm_pool[(warm_cursor + i) % len(warm_pool)]
        for i in range(min(chunk_size, len(warm_pool)))
    ]
    next_cursor = (warm_cursor + len(warm_batch)) % len(warm_pool)
    return hot, warm_batch, next_cursor


def _update_call_budget_throttle() -> None:
    calls_30m = get_upstox_call_stats()["calls_last_30m"]
    max_calls = max(1, settings.max_calls_per_30min)
    base_hot = max(1.0, settings.hot_poll_seconds)
    base_nifty = max(1.0, settings.poll_seconds)
    if calls_30m >= int(max_calls * 0.90):
        stock_poller.throttled = True
        poller.throttled = True
        stock_poller.effective_hot_poll = max(base_hot, base_hot * 5.0)
        poller.effective_poll = max(base_nifty, base_nifty * 5.0)
        poller.backoff_seconds = max(poller.backoff_seconds, poller.effective_poll)
    elif calls_30m >= int(max_calls * 0.75):
        stock_poller.throttled = True
        poller.throttled = True
        stock_poller.effective_hot_poll = max(base_hot, base_hot * 2.0)
        poller.effective_poll = max(base_nifty, base_nifty * 2.0)
        poller.backoff_seconds = max(poller.backoff_seconds, poller.effective_poll)
    else:
        stock_poller.throttled = False
        poller.throttled = False
        stock_poller.effective_hot_poll = settings.hot_poll_seconds
        poller.effective_poll = settings.poll_seconds


async def poll_stocks_once(db: Session) -> None:
    """Run one non-overlapping tiered stock F&O poll cycle if market is open."""
    if stock_poller.lock.locked():
        return
    async with stock_poller.lock:
        _update_call_budget_throttle()
        if not is_market_open():
            stock_poller.poller_state = "paused"
            stock_poller.poller_reason = "market closed"
            return
        status = get_token_status(db)
        if not status["token"] or status["needs_relogin"]:
            stock_poller.poller_state = "paused"
            stock_poller.poller_reason = "token expired"
            if status.get("mode") == "expired":
                poller.last_warning = "Please re-login"
                poller.needs_relogin = True
            return
        if not stock_poller.universe.stocks:
            return

        qualified_capped = set(
            sorted(stock_poller.qualified_symbols)[: max(0, settings.hot_max_stocks)]
        )
        hot_set = (
            stock_poller.visible_symbols
            | stock_poller.selected_symbols
            | qualified_capped
        )
        hot, warm_batch, next_cursor = select_tier_symbols(
            stock_poller.universe,
            hot_set,
            stock_poller.warm_cursor,
            stock_poller.effective_hot_poll,
            settings.warm_sweep_seconds,
        )
        batch_symbols = list(dict.fromkeys(hot + warm_batch))
        if not batch_symbols:
            return

        target_expiry = stock_poller.active_expiry or stock_poller.universe.nearest_expiry
        if not target_expiry:
            return

        try:
            eq_keys = [stock_poller.universe.stocks[s].eq_instrument_key for s in batch_symbols]
            spot_map = await fetch_ltp_batch(status["token"], eq_keys)

            contracts_to_fetch = []
            symbol_spots: dict[str, float] = {}
            for sym in batch_symbols:
                entry = stock_poller.universe.stocks[sym]
                spot = spot_map.get(entry.eq_instrument_key)
                if spot is None or spot <= 0:
                    continue
                symbol_spots[sym] = spot
                strikes = entry.strikes_by_expiry.get(target_expiry, [])
                chosen_strikes = set(
                    select_strikes_around_spot(strikes, spot, window=settings.stock_atm_window)
                )
                for c in entry.contracts_by_expiry.get(target_expiry, []):
                    if c.strike in chosen_strikes:
                        contracts_to_fetch.append(c)

            if contracts_to_fetch:
                ltp_map = await fetch_ltp_batch(
                    status["token"], [c.instrument_key for c in contracts_to_fetch]
                )
                upsert_items: list[StockOptionRowIn] = []
                for c in contracts_to_fetch:
                    ltp = ltp_map.get(c.instrument_key)
                    upsert_items.append(
                        StockOptionRowIn(
                            symbol=c.symbol,
                            expiry=c.expiry,
                            strike=c.strike,
                            option_type=c.option_type,
                            ltp=ltp,
                            spot_price=symbol_spots.get(c.symbol),
                            lot_size=c.lot_size,
                            instrument_key=c.instrument_key,
                        )
                    )
                if upsert_items:
                    _upsert_stock_rows(db, upsert_items, source="upstox")

            stock_poller.warm_cursor = next_cursor
            stock_poller.last_fetch_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            stock_poller.last_warning = None
            stock_poller.poller_state = "running"
            stock_poller.poller_reason = None
            stock_poller.needs_relogin = False
            stock_poller.backoff_seconds = stock_poller.effective_hot_poll
        except UpstoxError as exc:
            stock_poller.last_warning = exc.message
            stock_poller.last_error = exc.message
            stock_poller.last_error_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if exc.needs_relogin:
                if status.get("mode") == "analytics":
                    mark_analytics_token_invalid(db, True, token=status["token"])
                    stock_poller.last_warning = "Analytics token invalid"
                    stock_poller.poller_reason = "Analytics token invalid"
                else:
                    clear_access_token(db)
                    stock_poller.poller_reason = "token expired"
                stock_poller.needs_relogin = True
                stock_poller.poller_state = "paused"
                stock_poller.backoff_seconds = stock_poller.effective_hot_poll
            elif exc.rate_limited:
                stock_poller.poller_state = "running"
                stock_poller.poller_reason = "rate-limited"
                stock_poller.backoff_seconds = min(
                    max(stock_poller.backoff_seconds * 2, 2.0),
                    10.0,
                )
            else:
                stock_poller.poller_reason = "exception"
        except Exception as exc:
            logger.exception("Stock poller error: %s", exc)
            stock_poller.last_warning = f"Poller error: {exc}"
            stock_poller.last_error = str(exc)[:300]
            stock_poller.last_error_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            stock_poller.poller_state = "running"
            stock_poller.poller_reason = "exception"
            stock_poller.backoff_seconds = min(
                max(stock_poller.backoff_seconds * 2, 2.0),
                10.0,
            )


def _open_db_session() -> Session:
    """Open a DB session respecting FastAPI dependency overrides in tests."""
    provider = app.dependency_overrides.get(get_db, get_db)
    gen = provider()
    db = next(gen)
    db._close_gen = gen  # type: ignore[attr-defined]
    return db


def _close_db_session(db: Session) -> None:
    gen = getattr(db, "_close_gen", None)
    if gen is not None:
        with suppress(StopIteration):
            next(gen)
    else:
        db.close()


async def poll_upstox_once(db: Session) -> None:
    """Run one non-overlapping Upstox option-chain poll cycle if market is open."""
    if poller.lock.locked():
        return
    async with poller.lock:
        _update_call_budget_throttle()
        if not is_market_open():
            return
        status = get_token_status(db)
        if not status["token"] or status["needs_relogin"]:
            if status.get("mode") == "expired":
                poller.last_warning = "Please re-login"
                poller.needs_relogin = True
            return

        record_upstox_call()
        try:
            items, _, resolved = await fetch_option_chain(
                access_token=status["token"], expiry_date=poller.active_expiry
            )
            upsert_option_rows(db, items, source="upstox")
            if poller.active_expiry is None and resolved:
                poller.active_expiry = resolved
            poller.last_fetch_time = datetime.now(IST).isoformat()
            poller.last_warning = None
            poller.needs_relogin = False
            poller.backoff_seconds = poller.effective_poll
        except UpstoxError as exc:
            poller.last_warning = exc.message
            if exc.needs_relogin:
                if status.get("mode") == "analytics":
                    mark_analytics_token_invalid(db, True, token=status["token"])
                    poller.last_warning = "Analytics token invalid"
                else:
                    clear_access_token(db)
                poller.needs_relogin = True
                poller.backoff_seconds = settings.poll_seconds
            elif exc.rate_limited:
                poller.backoff_seconds = min(
                    max(poller.backoff_seconds * 2, settings.poll_seconds * 2),
                    10.0,
                )


async def _refresh_instruments_loop() -> None:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    cache_path = BASE_DIR / settings.instruments_cache_path
    while True:
        stock_poller.instruments_loading = True
        try:
            universe = await load_or_download_instruments(cache_path)
            stock_poller.universe = universe
            if universe.warning:
                stock_poller.last_warning = universe.warning
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            stock_poller.last_warning = f"Instruments error: {exc}"
        finally:
            stock_poller.instruments_loading = False
        await asyncio.sleep(3600)


def _reset_relogin_state() -> None:
    """Clear poller re-login flags and stale auth warnings after saving a new token."""
    poller.needs_relogin = False
    poller.last_warning = None
    stock_poller.needs_relogin = False
    stock_poller.last_warning = None
    if stock_poller.poller_reason in ("token expired", "Analytics token invalid"):
        stock_poller.poller_reason = None


async def _run_poller_tick(
    db: Session,
    now: float,
    next_nifty_at: float,
    next_stocks_at: float,
) -> tuple[float, float]:
    """Run each poller only when at least one WebSocket client is connected and market is open."""
    if not active_ws_clients:
        if not is_market_open():
            stock_poller.poller_state = "paused"
            stock_poller.poller_reason = "market closed"
        else:
            stock_poller.poller_state = "paused"
            stock_poller.poller_reason = "no active clients"
        return next_nifty_at, next_stocks_at

    if now >= next_nifty_at:
        await poll_upstox_once(db)
        next_nifty_at = now + max(0.1, poller.backoff_seconds)
    if now >= next_stocks_at:
        await poll_stocks_once(db)
        next_stocks_at = now + max(0.1, stock_poller.backoff_seconds)
    return next_nifty_at, next_stocks_at


async def _background_poller_loop() -> None:
    stock_poller.poller_state = "running"
    next_nifty_at = 0.0
    next_stocks_at = 0.0
    while True:
        db = _open_db_session()
        now = time.monotonic()
        try:
            next_nifty_at, next_stocks_at = await _run_poller_tick(
                db, now, next_nifty_at, next_stocks_at
            )
        except asyncio.CancelledError:
            stock_poller.poller_state = "stopped"
            raise
        except Exception as exc:
            logger.exception("Poller loop error: %s", exc)
            poller.last_warning = f"Poller error: {exc}"
            stock_poller.last_warning = f"Poller error: {exc}"
            stock_poller.last_error = str(exc)[:300]
            stock_poller.last_error_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            stock_poller.poller_state = "running"
            stock_poller.poller_reason = "exception"
            stock_poller.backoff_seconds = min(
                max(stock_poller.backoff_seconds * 2, 2.0),
                10.0,
            )
            next_stocks_at = time.monotonic() + max(0.1, stock_poller.backoff_seconds)
        finally:
            _close_db_session(db)
        wait_sec = max(0.1, min(next_nifty_at, next_stocks_at) - time.monotonic())
        await asyncio.sleep(wait_sec)


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_session_secret(settings.session_secret)
    ok_hash, _, hash_detail = validate_admin_password_hash(settings.admin_password_hash)
    if not ok_hash:
        logger.warning("Startup auth check: %s", hash_detail)
    if settings.host == "0.0.0.0" and not settings.admin_password_hash:
        logger.warning(
            "SECURITY WARNING: HOST is 0.0.0.0 while ADMIN_PASSWORD_HASH is not set! "
            "Run scripts/make_password_hash.py and set ADMIN_PASSWORD_HASH in .env."
        )
    behind_proxy = bool(os.getenv("RENDER")) or (
        bool(os.getenv("PORT")) and settings.host not in ("127.0.0.1", "localhost")
    )
    if behind_proxy and not settings.trust_proxy:
        logger.warning(
            "TRUST_PROXY is false behind a proxy: session cookie won't be Secure and all clients share one IP for login rate limiting"
        )
    init_db()
    poller.backoff_seconds = settings.poll_seconds
    stock_poller.backoff_seconds = settings.hot_poll_seconds
    instruments_task = asyncio.create_task(_refresh_instruments_loop())
    poller_task = asyncio.create_task(_background_poller_loop())
    try:
        yield
    finally:
        stock_poller.poller_state = "stopped"
        instruments_task.cancel()
        poller_task.cancel()
        with suppress(asyncio.CancelledError):
            await instruments_task
        with suppress(asyncio.CancelledError):
            await poller_task


app = FastAPI(
    title="Nifty Options Dashboard",
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

BASE_DIR = Path(__file__).resolve().parent.parent
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _asset_version(filename: str) -> str:
    try:
        return str(int((BASE_DIR / "static" / filename).stat().st_mtime))
    except OSError:
        return "1"


templates.env.globals["asset_v"] = _asset_version


def _get_csrf_token(request: Request) -> str:
    return getattr(request.state, "csrf_token", "")


templates.env.globals["csrf_token"] = _get_csrf_token


def _is_public_path(path: str) -> bool:
    if path in ("/health", "/login"):
        return True
    if path.startswith("/static/"):
        return True
    if settings.debug and path in ("/docs", "/redoc", "/openapi.json"):
        return True
    return False


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto") if settings.trust_proxy else None
    effective = (proto.split(",")[0].strip().lower() if proto else "") or request.url.scheme.lower()
    return effective == "https"


def _get_client_ip(request: Request) -> str:
    if settings.trust_proxy:
        forwarded_for = request.headers.get("x-forwarded-for", "")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _require_ws_session(websocket: WebSocket) -> bool:
    cookie = websocket.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(cookie, settings.session_secret) is not None


@app.middleware("http")
async def auth_and_csrf_middleware(request: Request, call_next):
    path = request.url.path
    if _is_public_path(path):
        return await call_next(request)

    if path == "/auth/callback" and verify_oauth_state_token(
        request.cookies.get(OAUTH_STATE_COOKIE_NAME),
        request.query_params.get("state"),
        settings.session_secret,
    ):
        return await call_next(request)

    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    session = verify_session_token(cookie, settings.session_secret)
    if session is None:
        if path == "/auth/login":
            return RedirectResponse(url="/login", status_code=302)
        if path.startswith("/api/") or path.startswith("/auth/"):
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
        return RedirectResponse(url="/login", status_code=302)

    request.state.admin_user = session["u"]
    request.state.csrf_token = session["csrf"]

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        provided_csrf = request.headers.get("X-CSRF-Token", "")
        if not provided_csrf or not hmac.compare_digest(provided_csrf, session["csrf"]):
            return JSONResponse({"detail": "CSRF token missing or invalid"}, status_code=403)

    return await call_next(request)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def upsert_option_rows(
    db: Session, items: list[OptionRowIn], source: str = "manual"
) -> int:
    """Insert or update OptionRow records keyed by (expiry, strike, option_type)."""
    now = _utcnow()
    count = 0
    for item in items:
        existing = db.execute(
            select(OptionRow).where(
                OptionRow.expiry == item.expiry,
                OptionRow.strike == item.strike,
                OptionRow.option_type == item.option_type,
            )
        ).scalar_one_or_none()

        if existing is None:
            db.add(
                OptionRow(
                    expiry=item.expiry,
                    strike=item.strike,
                    option_type=item.option_type,
                    ltp=item.ltp,
                    oi=item.oi,
                    nifty_spot=item.nifty_spot,
                    instrument_key=item.instrument_key,
                    source=source,
                    updated_at=now,
                )
            )
        else:
            existing.ltp = item.ltp
            existing.oi = item.oi
            if item.nifty_spot is not None:
                existing.nifty_spot = item.nifty_spot
            if item.instrument_key is not None:
                existing.instrument_key = item.instrument_key
            existing.source = source
            existing.updated_at = now
        count += 1

    db.commit()
    return count


def _determine_atm_strike(
    strikes: list[float], nifty_spot: Optional[float]
) -> Optional[float]:
    if not strikes or nifty_spot is None:
        return None
    return min(strikes, key=lambda s: abs(s - nifty_spot))


def _moneyness(
    option_type: str, strike: float, atm_strike: Optional[float]
) -> Optional[str]:
    if atm_strike is None:
        return None
    if strike == atm_strike:
        return "ATM"
    if option_type == "CE":
        return "ITM" if strike < atm_strike else "OTM"
    return "ITM" if strike > atm_strike else "OTM"


def _compute_trade_pnl(trade: Trade, current_ltp: Optional[float] = None) -> Optional[float]:
    ref_price = trade.exit_price if trade.status == "CLOSED" else current_ltp
    if ref_price is None:
        return None
    diff = ref_price - trade.entry_price if trade.side == "BUY" else trade.entry_price - ref_price
    return round(diff * trade.lots * trade.lot_size, 2)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(
        request,
        "login.html",
        {"error": None, "market_open": is_market_open(), "market_label": market_status_label()},
    )


@app.post("/login")
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    client_ip = _get_client_ip(request)
    locked, retry_after = login_limiter.is_locked(client_ip)
    if locked:
        mins = max(1, (retry_after + 59) // 60)
        logger.warning("Login blocked for %s: rate limited", client_ip)
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": f"Too many failed login attempts. Try again in {mins} minute(s).",
                "market_open": is_market_open(),
                "market_label": market_status_label(),
            },
            status_code=429,
        )

    ok, failure_reason = verify_admin_credentials_with_reason(
        username=username,
        password=password,
        expected_username=settings.admin_username,
        password_hash=settings.admin_password_hash,
    )
    if not ok:
        is_config_err = failure_reason in ("missing password hash", "invalid hash format")
        if not is_config_err:
            login_limiter.record_failure(client_ip)
        logger.warning("Login failed from %s: %s", client_ip, failure_reason)
        if is_config_err:
            _, _, detail_msg = validate_admin_password_hash(settings.admin_password_hash)
            cleaned_len = len(normalize_password_hash(settings.admin_password_hash))
            err_msg = f"Server login is misconfigured: {detail_msg or f'Hash must be 60 characters starting with $2b$ (found {cleaned_len} characters)'}"
        else:
            err_msg = "Invalid username or password."
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": err_msg,
                "market_open": is_market_open(),
                "market_label": market_status_label(),
            },
            status_code=401,
        )

    login_limiter.reset(client_ip)
    try:
        signed, _ = create_session_token(username.strip(), settings.session_secret)
    except Exception:
        logger.error("Login failed from %s: session error", client_ip)
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": "Unable to create session. Check server configuration.",
                "market_open": is_market_open(),
                "market_label": market_status_label(),
            },
            status_code=500,
        )

    resp = RedirectResponse(url="/stocks", status_code=302)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=signed,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return resp


@app.get("/logout")
@app.post("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=302)
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/", response_class=HTMLResponse)
def dashboard_page(request: Request):
    if not settings.legacy_pages_enabled:
        return RedirectResponse(url="/stocks", status_code=302)
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "active_page": "dashboard",
            "default_lot_size": stock_poller.universe.nifty_lot_size or settings.lot_size,
            "default_be_min": settings.be_min_pct,
            "default_roi_min": settings.roi_min_pct,
            "default_move_pct": settings.default_move_pct,
            "default_extra_move_pct": settings.extra_move_pct,
            "default_sell_scenario": settings.sell_scenario,
            "market_open": is_market_open(),
            "market_label": market_status_label(),
        },
    )


@app.get("/trades", response_class=HTMLResponse)
async def trades_page(
    request: Request,
    code: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    if error:
        return RedirectResponse(url=f"/?auth_error={quote(error)}")
    if code:
        try:
            token = await exchange_code_for_token(code)
            save_access_token(db, token)
            _reset_relogin_state()
        except UpstoxError as exc:
            return RedirectResponse(url=f"/?auth_error={quote(exc.message)}")
        return RedirectResponse(url="/?auth=ok")

    if not settings.legacy_pages_enabled:
        raise HTTPException(status_code=404, detail="Legacy page disabled.")

    return templates.TemplateResponse(
        request,
        "trades.html",
        {
            "active_page": "trades",
            "default_lot_size": settings.lot_size,
            "market_open": is_market_open(),
            "market_label": market_status_label(),
        },
    )


@app.get("/agent", response_class=HTMLResponse)
def agent_page(request: Request):
    return templates.TemplateResponse(
        request,
        "agent.html",
        {
            "active_page": "agent",
            "trading_enabled": settings.trading_enabled,
            "market_open": is_market_open(),
            "market_label": market_status_label(),
        },
    )


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    status = get_token_status(db)
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "active_page": "settings",
            "token_mode": status["mode"],
            "analytics_masked": status["analytics_masked"],
            "expires_at_ist": status["expires_at_ist"],
            "needs_relogin": status["needs_relogin"],
            "trading_enabled": settings.trading_enabled,
            "market_open": is_market_open(),
            "market_label": market_status_label(),
        },
    )


@app.post("/api/settings/analytics-token")
def api_save_analytics_token(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    raw_token = str(payload.get("token") or "").strip()
    if not raw_token:
        raise HTTPException(status_code=400, detail="Analytics token cannot be empty.")
    try:
        masked = save_analytics_token(db, raw_token)
        _reset_relogin_state()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"saved": True, "masked": masked, "mode": "analytics"}


@app.delete("/api/settings/analytics-token")
def api_clear_analytics_token(db: Session = Depends(get_db)):
    clear_analytics_token(db)
    status = get_token_status(db)
    return {"cleared": True, "mode": status["mode"], "needs_relogin": status["needs_relogin"]}


@app.post("/api/settings/test-connection")
async def api_test_connection(db: Session = Depends(get_db)):
    active = get_active_token(db)
    if not active["token"]:
        return {
            "ok": False,
            "mode": active["mode"],
            "error": "No active Upstox token. Save an Analytics Token or log in via Upstox OAuth.",
            "ltp": {"allowed": False, "error": "No active token"},
            "option_chain": {"allowed": False, "error": "No active token"},
            "margin": {"allowed": False, "error": "No active token"},
            "allowed_list": [],
        }
    result = await probe_token_capabilities(active["token"])
    return {
        "mode": active["mode"],
        "expires_at_ist": active["expires_at_ist"],
        **result,
    }


@app.get("/stocks", response_class=HTMLResponse)
def stocks_page(request: Request):
    return templates.TemplateResponse(
        request,
        "stocks.html",
        {
            "active_page": "stocks",
            "default_be_min": settings.be_min_pct,
            "default_be_max": settings.be_max_pct,
            "default_roi_min": settings.roi_min_pct,
            "default_move_pct": settings.default_move_pct,
            "default_extra_move_pct": settings.extra_move_pct,
            "default_sell_scenario": settings.sell_scenario,
            "default_min_ltp": settings.min_ltp,
            "default_min_oi": settings.min_oi,
            "default_stale_minutes": settings.stale_minutes,
            "hot_poll_seconds": settings.hot_poll_seconds,
            "warm_sweep_seconds": settings.warm_sweep_seconds,
            "market_open": is_market_open(),
            "market_label": market_status_label(),
        },
    )


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ok", "db": "ok"}
    except Exception as exc:
        err_type = log_db_error(exc, "/health check")
        return JSONResponse({"db": err_type}, status_code=503)


@app.get("/api/status")
def api_status():
    stats = get_upstox_call_stats()
    return {
        "market_open": is_market_open(),
        "market_label": market_status_label(),
        "poll_seconds": settings.poll_seconds,
        "backoff_seconds": poller.backoff_seconds,
        "last_fetch_time": poller.last_fetch_time,
        "last_warning": poller.last_warning,
        "needs_relogin": poller.needs_relogin,
        "poller_state": stock_poller.poller_state,
        "poller_reason": stock_poller.poller_reason,
        "last_error": stock_poller.last_error,
        "last_error_time": stock_poller.last_error_time,
        "margin_fetching": stock_poller.margin_fetching,
        "margin_fetched": stock_poller.margin_fetched,
        "margin_total": stock_poller.margin_total,
        **stats,
    }


_CLASSIFICATION_RANK = {
    "QUALIFIED": 0,
    "PARTIAL": 1,
    "REJECTED": 2,
    "NO DATA": 3,
}


def _normalize_sell_scenario(sell_scenario: Optional[str]) -> str:
    val = (sell_scenario or settings.sell_scenario or "flat").strip().lower()
    return val if val in ("flat", "adverse") else "flat"


def _check_data_incomplete(
    last_fetch_time: Optional[str],
    now_ist: Optional[datetime] = None,
) -> tuple[bool, Optional[str]]:
    """Return (True, message) when market is closed on a trading day and last fetch was before 15:25 IST."""
    if not last_fetch_time:
        return False, None
    current_ist = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    if current_ist.weekday() >= 5 or current_ist.date() in NSE_HOLIDAYS:
        return False, None
    market_open_now = (
        (MARKET_OPEN_TIME <= current_ist.time() <= MARKET_CLOSE_TIME)
        if now_ist is not None
        else is_market_open()
    )
    if market_open_now:
        return False, None
    try:
        parsed = datetime.fromisoformat(last_fetch_time.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        fetch_ist = parsed.astimezone(IST)
    except ValueError:
        return False, None
    if fetch_ist.date() == current_ist.date() and (fetch_ist.hour, fetch_ist.minute) < (15, 25):
        return (
            True,
            f"Data incomplete: last fetch {fetch_ist.strftime('%H:%M')} IST, market closed at 15:30",
        )
    return False, None


async def _resolve_sell_margins_for_items(
    token: Optional[str],
    needs_relogin: bool,
    items: list[tuple[str, int]],
) -> tuple[dict[str, Optional[float]], Optional[str]]:
    """Fetch SELL margins on demand only when market is open and token is valid."""
    if not is_market_open():
        return {}, "Market closed"
    if not token or needs_relogin:
        return {}, "Upstox not connected"
    if not items:
        return {}, "Margin API failed"
    margins = await fetch_sell_margins(token, items)
    return margins, None


def _build_options_response(
    db: Session,
    expiry: Optional[str] = None,
    target_nifty: Optional[float] = None,
    nifty_spot: Optional[float] = None,
    lot_size: Optional[int] = None,
    be_min: float = settings.be_min_pct,
    roi_min: float = settings.roi_min_pct,
    classification: Optional[str] = None,
    side: str = "BUY",
    sell_scenario: str = settings.sell_scenario,
    default_move_pct: float = settings.default_move_pct,
    span_margins: Optional[dict[str, Optional[float]]] = None,
    margin_reason: Optional[str] = None,
) -> OptionsResponse:
    norm_side = side.strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail="side must be 'BUY' or 'SELL'.")
    norm_scenario = _normalize_sell_scenario(sell_scenario)
    effective_lot_size = (
        lot_size
        if (lot_size is not None and lot_size > 0)
        else (stock_poller.universe.nifty_lot_size or settings.lot_size)
    )

    expiries = list(
        db.execute(select(OptionRow.expiry).distinct().order_by(OptionRow.expiry)).scalars()
    )
    selected_expiry = expiry if expiry in expiries else (expiries[0] if expiries else None)

    rows_db: list[OptionRow] = []
    if selected_expiry is not None:
        rows_db = list(
            db.execute(
                select(OptionRow)
                .where(OptionRow.expiry == selected_expiry)
                .order_by(OptionRow.strike, OptionRow.option_type)
            ).scalars()
        )

    effective_spot = nifty_spot
    if effective_spot is None:
        for r in rows_db:
            if r.nifty_spot is not None:
                effective_spot = r.nifty_spot
                break

    atm_strike = _determine_atm_strike([r.strike for r in rows_db], effective_spot)
    margins_map = span_margins or {}

    counts = {"QUALIFIED": 0, "PARTIAL": 0, "REJECTED": 0, "NO DATA": 0}
    computed_rows: list[OptionRowComputed] = []

    for r in rows_db:
        if target_nifty is not None:
            row_target: Optional[float] = target_nifty
        elif norm_side == "SELL" and effective_spot is not None:
            if norm_scenario == "flat":
                row_target = effective_spot
            else:
                factor = 1.0 + (default_move_pct / 100.0) if r.option_type == "CE" else 1.0 - (default_move_pct / 100.0)
                row_target = round(effective_spot * factor, 2)
        else:
            row_target = None

        raw_span = margins_map.get(r.instrument_key) if r.instrument_key else None
        margin = margin_required(norm_side, r.ltp, lot_size=effective_lot_size, span_margin=raw_span)
        if norm_side == "BUY":
            margin_source = "premium" if margin is not None else "unavailable"
        else:
            margin_source = "upstox" if margin is not None else "unavailable"

        metrics = compute_option_metrics(
            option_type=r.option_type,
            strike=r.strike,
            ltp=r.ltp,
            nifty_spot=effective_spot,
            target_nifty=row_target,
            lot_size=effective_lot_size,
            side=norm_side,
            span_margin=margin,
        )
        b_pct_raw = be_move_pct(r.option_type, metrics["break_even"], effective_spot)
        b_pct = round(b_pct_raw, 2) if b_pct_raw is not None else None
        cls = classify_option(
            b_pct_raw,
            metrics["roi_pct_raw"],
            be_min=be_min,
            roi_min=roi_min,
            side=norm_side,
            margin=margin,
            be_max=settings.be_max_pct,
        )
        no_data_reason: Optional[str] = None
        if cls == "NO DATA":
            if norm_side == "SELL" and margin is None:
                no_data_reason = "margin pending" if margin_reason is None else margin_reason
            elif r.ltp is None:
                no_data_reason = "LTP missing"
            elif effective_spot is None:
                no_data_reason = "spot missing"
            elif row_target is None:
                no_data_reason = "target missing"

        counts[cls] = counts.get(cls, 0) + 1

        computed_rows.append(
            OptionRowComputed(
                id=r.id,
                expiry=r.expiry,
                strike=r.strike,
                option_type=r.option_type,
                ltp=r.ltp,
                oi=r.oi,
                nifty_spot=r.nifty_spot,
                source=r.source,
                updated_at=r.updated_at,
                break_even=metrics["break_even"],
                cost=metrics["cost"],
                value_at_target=metrics["value_at_target"],
                roi_pct=metrics["roi_pct"],
                profit=metrics["profit"],
                intrinsic=metrics["intrinsic"],
                time_value=metrics["time_value"],
                be_pct=b_pct,
                margin=margin,
                margin_source=margin_source,
                classification=cls,
                no_data_reason=no_data_reason,
                instrument_key=r.instrument_key,
                moneyness=_moneyness(r.option_type, r.strike, atm_strike),
                is_atm=(atm_strike is not None and r.strike == atm_strike),
            )
        )

    computed_rows.sort(
        key=lambda row: (_CLASSIFICATION_RANK.get(row.classification, 3), row.strike, row.option_type)
    )

    if classification:
        norm_cls = classification.strip().upper()
        if norm_cls != "ALL":
            computed_rows = [row for row in computed_rows if row.classification == norm_cls]

    return OptionsResponse(
        market_open=is_market_open(),
        market_label=market_status_label(),
        lot_size=effective_lot_size,
        be_min=be_min,
        roi_min=roi_min,
        side=norm_side,
        sell_scenario=norm_scenario,
        nifty_spot=effective_spot,
        atm_strike=atm_strike,
        target_nifty=target_nifty,
        selected_expiry=selected_expiry,
        expiries=expiries,
        last_fetch_time=poller.last_fetch_time,
        poll_seconds=settings.poll_seconds,
        counts=counts,
        rows=computed_rows,
    )


async def _build_options_response_with_margins(
    db: Session,
    expiry: Optional[str] = None,
    target_nifty: Optional[float] = None,
    nifty_spot: Optional[float] = None,
    lot_size: Optional[int] = None,
    be_min: float = settings.be_min_pct,
    roi_min: float = settings.roi_min_pct,
    classification: Optional[str] = None,
    side: str = "BUY",
    sell_scenario: str = settings.sell_scenario,
    default_move_pct: float = settings.default_move_pct,
) -> OptionsResponse:
    norm_side = side.strip().upper()
    span_margins: dict[str, Optional[float]] = {}
    margin_reason: Optional[str] = None

    if norm_side == "SELL":
        # Read only instrument_keys for the selected expiry, then fetch margins outside DB query
        preview = _build_options_response(
            db=db,
            expiry=expiry,
            target_nifty=target_nifty,
            nifty_spot=nifty_spot,
            lot_size=lot_size,
            be_min=be_min,
            roi_min=roi_min,
            classification=classification,
            side=side,
            sell_scenario=sell_scenario,
            default_move_pct=default_move_pct,
        )
        items = [(r.instrument_key, preview.lot_size) for r in preview.rows if r.instrument_key]
        status = get_token_status(db)
        span_margins, margin_reason = await _resolve_sell_margins_for_items(
            status["token"], status["needs_relogin"], items
        )
        if not span_margins and margin_reason is None and items:
            margin_reason = "Margin API failed"

    return _build_options_response(
        db=db,
        expiry=expiry,
        target_nifty=target_nifty,
        nifty_spot=nifty_spot,
        lot_size=lot_size,
        be_min=be_min,
        roi_min=roi_min,
        classification=classification,
        side=side,
        sell_scenario=sell_scenario,
        default_move_pct=default_move_pct,
        span_margins=span_margins,
        margin_reason=margin_reason,
    )


@app.get("/api/options", response_model=OptionsResponse)
async def get_options(
    expiry: Optional[str] = Query(default=None),
    target_nifty: Optional[float] = Query(default=None, gt=0),
    nifty_spot: Optional[float] = Query(default=None, gt=0),
    lot_size: Optional[int] = Query(default=None, gt=0),
    be_min: float = Query(default=settings.be_min_pct, ge=0),
    roi_min: float = Query(default=settings.roi_min_pct),
    classification: Optional[str] = Query(default=None),
    side: str = Query(default="BUY"),
    sell_scenario: str = Query(default=settings.sell_scenario),
    default_move_pct: float = Query(default=settings.default_move_pct, ge=0),
    db: Session = Depends(get_db),
):
    return await _build_options_response_with_margins(
        db=db,
        expiry=expiry,
        target_nifty=target_nifty,
        nifty_spot=nifty_spot,
        lot_size=lot_size,
        be_min=be_min,
        roi_min=roi_min,
        classification=classification,
        side=side,
        sell_scenario=sell_scenario,
        default_move_pct=default_move_pct,
    )


@app.post("/api/options/manual")
def add_options_manual(
    payload: list[OptionRowIn] | OptionRowIn,
    db: Session = Depends(get_db),
):
    items = payload if isinstance(payload, list) else [payload]
    if not items:
        raise HTTPException(status_code=400, detail="No option rows provided.")
    saved = upsert_option_rows(db, items, source="manual")
    return {"saved": saved, "source": "manual"}


def _parse_optional_float(raw: Optional[str]) -> Optional[float]:
    if raw is None or raw.strip() == "":
        return None
    return float(raw.strip())


def _parse_optional_int(raw: Optional[str]) -> Optional[int]:
    if raw is None or raw.strip() == "":
        return None
    return int(float(raw.strip()))


@app.post("/api/options/csv")
async def upload_options_csv(
    file: Optional[UploadFile] = File(default=None),
    csv_text: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
):
    if file is not None:
        raw_bytes = await file.read()
        content = raw_bytes.decode("utf-8-sig", errors="replace")
    elif csv_text is not None:
        content = csv_text
    else:
        raise HTTPException(status_code=400, detail="Provide a CSV file or csv_text.")

    reader = csv.DictReader(io.StringIO(content.strip()))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV appears empty or missing headers.")

    normalized_fields = {f.strip().lower(): f for f in reader.fieldnames if f}
    required = {"expiry", "strike", "option_type"}
    if not required.issubset(normalized_fields.keys()):
        raise HTTPException(
            status_code=400,
            detail="CSV must include columns: expiry, strike, option_type (optional: ltp, oi, nifty_spot).",
        )

    valid_items: list[OptionRowIn] = []
    errors: list[str] = []

    for idx, row in enumerate(reader, start=2):
        try:
            lowered = {k.strip().lower(): v for k, v in row.items() if k}
            valid_items.append(
                OptionRowIn(
                    expiry=lowered["expiry"],
                    strike=float(lowered["strike"]),
                    option_type=lowered["option_type"],
                    ltp=_parse_optional_float(lowered.get("ltp")),
                    oi=_parse_optional_int(lowered.get("oi")),
                    nifty_spot=_parse_optional_float(lowered.get("nifty_spot")),
                )
            )
        except Exception as exc:
            errors.append(f"Row {idx}: {exc}")

    if not valid_items:
        raise HTTPException(status_code=400, detail={"message": "No valid rows found.", "errors": errors})

    saved = upsert_option_rows(db, valid_items, source="csv")
    return {"saved": saved, "skipped": len(errors), "errors": errors, "source": "csv"}


@app.delete("/api/options")
def clear_options(expiry: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    query = db.query(OptionRow)
    if expiry:
        query = query.filter(OptionRow.expiry == expiry)
    deleted = query.delete()
    db.commit()
    return {"deleted": deleted}


@app.get("/api/trades", response_model=list[TradeOut])
def list_trades(db: Session = Depends(get_db)):
    trades = list(db.execute(select(Trade).order_by(Trade.created_at.desc())).scalars())
    option_ltp_map: dict[tuple[str, float, str], Optional[float]] = {}
    for opt in db.execute(select(OptionRow)).scalars():
        option_ltp_map[(opt.expiry, opt.strike, opt.option_type)] = opt.ltp

    result: list[TradeOut] = []
    for t in trades:
        current_ltp = option_ltp_map.get((t.expiry, t.strike, t.option_type))
        result.append(
            TradeOut(
                id=t.id,
                expiry=t.expiry,
                strike=t.strike,
                option_type=t.option_type,
                side=t.side,
                entry_price=t.entry_price,
                lots=t.lots,
                lot_size=t.lot_size,
                exit_price=t.exit_price,
                status=t.status,
                notes=t.notes,
                created_at=t.created_at,
                closed_at=t.closed_at,
                pnl=_compute_trade_pnl(t, current_ltp),
            )
        )
    return result


@app.post("/api/trades", response_model=TradeOut, status_code=201)
def create_trade(payload: TradeIn, db: Session = Depends(get_db)):
    trade = Trade(
        expiry=payload.expiry,
        strike=payload.strike,
        option_type=payload.option_type,
        side=payload.side,
        entry_price=payload.entry_price,
        lots=payload.lots,
        lot_size=payload.lot_size,
        notes=payload.notes,
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return TradeOut(
        id=trade.id,
        expiry=trade.expiry,
        strike=trade.strike,
        option_type=trade.option_type,
        side=trade.side,
        entry_price=trade.entry_price,
        lots=trade.lots,
        lot_size=trade.lot_size,
        exit_price=trade.exit_price,
        status=trade.status,
        notes=trade.notes,
        created_at=trade.created_at,
        closed_at=trade.closed_at,
        pnl=None,
    )


@app.patch("/api/trades/{trade_id}/close", response_model=TradeOut)
def close_trade(trade_id: int, payload: TradeCloseIn, db: Session = Depends(get_db)):
    trade = db.get(Trade, trade_id)
    if trade is None:
        raise HTTPException(status_code=404, detail="Trade not found.")
    trade.exit_price = payload.exit_price
    trade.status = "CLOSED"
    trade.closed_at = _utcnow()
    db.commit()
    db.refresh(trade)
    return TradeOut(
        id=trade.id,
        expiry=trade.expiry,
        strike=trade.strike,
        option_type=trade.option_type,
        side=trade.side,
        entry_price=trade.entry_price,
        lots=trade.lots,
        lot_size=trade.lot_size,
        exit_price=trade.exit_price,
        status=trade.status,
        notes=trade.notes,
        created_at=trade.created_at,
        closed_at=trade.closed_at,
        pnl=_compute_trade_pnl(trade),
    )


@app.delete("/api/trades/{trade_id}")
def delete_trade(trade_id: int, db: Session = Depends(get_db)):
    trade = db.get(Trade, trade_id)
    if trade is None:
        raise HTTPException(status_code=404, detail="Trade not found.")
    db.delete(trade)
    db.commit()
    return {"deleted": trade_id}


@app.get("/api/trades/{trade_id}/payoff")
def get_trade_payoff(
    trade_id: int,
    span: int = Query(default=500, ge=100, le=2000),
    step: int = Query(default=50, ge=10, le=200),
    db: Session = Depends(get_db),
):
    trade = db.get(Trade, trade_id)
    if trade is None:
        raise HTTPException(status_code=404, detail="Trade not found.")
    curve = payoff_curve(
        option_type=trade.option_type,
        side=trade.side,
        strike=trade.strike,
        entry_price=trade.entry_price,
        lots=trade.lots,
        lot_size=trade.lot_size,
        span=span,
        step=step,
    )
    return {
        "trade_id": trade.id,
        "label": f"{trade.side} {int(trade.strike)} {trade.option_type} ({trade.expiry}) @ {trade.entry_price}",
        "break_even": curve["break_even"],
        "points": curve["points"],
    }


@app.get("/auth/status")
def auth_status(db: Session = Depends(get_db)):
    status = get_token_status(db)
    return {
        "configured": status["configured"],
        "connected": status["connected"],
        "token_date": status["token_date"],
        "needs_relogin": status["needs_relogin"],
        "mode": status["mode"],
        "expires_at_ist": status["expires_at_ist"],
        "analytics_masked": status["analytics_masked"],
    }


@app.get("/auth/login")
def auth_login(request: Request):
    state, signed_state = create_oauth_state_token(settings.session_secret)
    try:
        url = build_login_url(state=state)
    except UpstoxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    resp = RedirectResponse(url=url)
    resp.set_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        value=signed_state,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return resp


@app.get("/auth/callback")
async def auth_callback(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    state_cookie = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
    if not verify_oauth_state_token(state_cookie, state, settings.session_secret):
        resp = RedirectResponse(url="/stocks?auth_error=Invalid+or+expired+OAuth+state")
        resp.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/")
        return resp
    if error:
        resp = RedirectResponse(url=f"/stocks?auth_error={quote(error)}")
        resp.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/")
        return resp
    if not code:
        resp = RedirectResponse(url="/stocks?auth_error=Missing+authorization+code")
        resp.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/")
        return resp

    try:
        token = await exchange_code_for_token(code)
        save_access_token(db, token)
        _reset_relogin_state()
    except UpstoxError as exc:
        resp = RedirectResponse(url=f"/stocks?auth_error={quote(exc.message)}")
        resp.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/")
        return resp

    resp = RedirectResponse(url="/stocks?auth=ok")
    resp.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/")
    return resp


@app.post("/auth/logout")
def auth_logout(db: Session = Depends(get_db)):
    clear_access_token(db)
    return {"connected": False}


@app.post("/api/upstox/fetch")
async def upstox_fetch(
    expiry: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    status = get_token_status(db)
    if not status["token"]:
        raise HTTPException(
            status_code=401,
            detail={"message": "Upstox not connected. Please log in first.", "needs_relogin": True},
        )
    try:
        record_upstox_call()
        items, spot, resolved_expiry = await fetch_option_chain(
            access_token=status["token"], expiry_date=expiry
        )
    except UpstoxError as exc:
        if exc.needs_relogin:
            if status.get("mode") == "analytics":
                mark_analytics_token_invalid(db, True, token=status["token"])
            else:
                clear_access_token(db)
            poller.needs_relogin = True
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": exc.message,
                "needs_relogin": exc.needs_relogin,
                "rate_limited": exc.rate_limited,
            },
        ) from exc

    saved = upsert_option_rows(db, items, source="upstox")
    poller.last_fetch_time = datetime.now(IST).isoformat()
    poller.last_warning = None
    poller.needs_relogin = False
    if resolved_expiry:
        poller.active_expiry = resolved_expiry
    return {"saved": saved, "nifty_spot": spot, "expiry": resolved_expiry}


@app.websocket("/ws/options")
async def ws_options(
    websocket: WebSocket,
    expiry: Optional[str] = Query(default=None),
    target_nifty: Optional[float] = Query(default=None),
    nifty_spot: Optional[float] = Query(default=None),
    lot_size: Optional[int] = Query(default=None),
    be_min: float = Query(default=settings.be_min_pct),
    roi_min: float = Query(default=settings.roi_min_pct),
    classification: Optional[str] = Query(default=None),
    side: str = Query(default="BUY"),
    sell_scenario: str = Query(default=settings.sell_scenario),
    default_move_pct: float = Query(default=settings.default_move_pct),
    interval: int = Query(default=1, ge=1, le=60),
    db: Session = Depends(get_db),
):
    if not _require_ws_session(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    ws_id = id(websocket)
    active_ws_clients.add(ws_id)
    current_expiry = expiry
    current_target = target_nifty
    current_spot = nifty_spot
    current_lot = lot_size if (lot_size is not None and lot_size > 0) else None
    current_be_min = be_min
    current_roi_min = roi_min
    current_cls = classification
    current_side = side if side.strip().upper() in ("BUY", "SELL") else "BUY"

    try:
        while True:
            db.expire_all()
            status = get_token_status(db)
            resp_obj = await _build_options_response_with_margins(
                db=db,
                expiry=current_expiry,
                target_nifty=current_target,
                nifty_spot=current_spot,
                lot_size=current_lot,
                be_min=current_be_min,
                roi_min=current_roi_min,
                classification=current_cls,
                side=current_side,
                sell_scenario=sell_scenario,
                default_move_pct=default_move_pct,
            )
            payload = resp_obj.model_dump(mode="json")
            payload["warning"] = poller.last_warning
            payload["needs_relogin"] = poller.needs_relogin or status["needs_relogin"]
            payload["upstox_connected"] = bool(status["token"]) and not payload["needs_relogin"]

            await websocket.send_json(payload)
            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        return
    finally:
        active_ws_clients.discard(ws_id)


def _upsert_stock_rows(db: Session, items: list[StockOptionRowIn], source: str = "manual") -> int:
    now = _utcnow()
    count = 0
    for item in items:
        existing = db.execute(
            select(StockOptionRow).where(
                StockOptionRow.symbol == item.symbol,
                StockOptionRow.expiry == item.expiry,
                StockOptionRow.strike == item.strike,
                StockOptionRow.option_type == item.option_type,
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                StockOptionRow(
                    symbol=item.symbol,
                    expiry=item.expiry,
                    strike=item.strike,
                    option_type=item.option_type,
                    ltp=item.ltp,
                    spot_price=item.spot_price,
                    lot_size=item.lot_size,
                    instrument_key=item.instrument_key,
                    oi=item.oi,
                    volume=item.volume,
                    last_trade_time=item.last_trade_time,
                    source=source,
                    updated_at=now,
                )
            )
        else:
            if item.ltp is not None:
                existing.ltp = item.ltp
            if item.spot_price is not None:
                existing.spot_price = item.spot_price
            if item.lot_size is not None:
                existing.lot_size = item.lot_size
            if item.instrument_key is not None:
                existing.instrument_key = item.instrument_key
            if item.oi is not None:
                existing.oi = item.oi
            if item.volume is not None:
                existing.volume = item.volume
            if item.last_trade_time is not None:
                existing.last_trade_time = item.last_trade_time
            existing.source = source
            existing.updated_at = now
        count += 1
    db.commit()
    return count


def _build_stock_options_response(
    db: Session,
    symbol: Optional[str] = None,
    expiry: Optional[str] = None,
    target_price: Optional[float] = None,
    spot_override: Optional[float] = None,
    default_move_pct: float = settings.default_move_pct,
    target_mode: str = "fixed",
    extra_move_pct: float = settings.extra_move_pct,
    be_min: float = settings.be_min_pct,
    be_max: Optional[float] = settings.be_max_pct,
    roi_min: float = settings.roi_min_pct,
    option_type: Optional[str] = None,
    max_strike: Optional[float] = None,
    max_cost: Optional[float] = None,
    min_ltp: float = settings.min_ltp,
    min_oi: int = settings.min_oi,
    stale_minutes: int = settings.stale_minutes,
    include_charges: bool = False,
    move_source: str = "fixed",
    historical_moves: Optional[dict[str, Optional[float]]] = None,
    classification: Optional[str] = None,
    side: str = "BUY",
    sell_scenario: str = settings.sell_scenario,
    search: Optional[str] = None,
    sort: str = "classification",
    page: int = 1,
    page_size: int = 50,
    limit_page: bool = True,
    span_margins: Optional[dict[str, Optional[float]]] = None,
    margin_reason: Optional[str] = None,
    margin_fetching: bool = False,
    margin_fetched: int = 0,
    margin_total: int = 0,
) -> StockOptionsResponse:
    norm_side = side.strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail="side must be 'BUY' or 'SELL'.")
    norm_scenario = _normalize_sell_scenario(sell_scenario)
    norm_move_source = "historical" if (move_source or "").strip().lower() == "historical" else "fixed"
    norm_target_mode = "beyond_be" if (target_mode or "").strip().lower() == "beyond_be" else "fixed"
    hist_map = historical_moves or {}
    margins_map = span_margins or {}

    db_symbols = list(
        db.execute(select(StockOptionRow.symbol).distinct().order_by(StockOptionRow.symbol)).scalars()
    )
    universe_symbols = list(stock_poller.universe.stocks.keys())
    symbols = sorted(set(db_symbols) | set(universe_symbols))

    selected_symbol = symbol.strip().upper() if symbol and symbol.strip() else None
    if selected_symbol == "ALL":
        selected_symbol = None
    if selected_symbol:
        stock_poller.selected_symbols = {selected_symbol}

    exp_query = select(StockOptionRow.expiry).distinct().order_by(StockOptionRow.expiry)
    if selected_symbol:
        exp_query = exp_query.where(StockOptionRow.symbol == selected_symbol)
    db_expiries = list(db.execute(exp_query).scalars())
    expiries = sorted(set(db_expiries) | set(stock_poller.universe.expiries))

    if expiry and expiry.strip().upper() == "ALL":
        selected_expiry = None
    elif expiry and expiry in expiries:
        selected_expiry = expiry
    elif stock_poller.universe.nearest_expiry and stock_poller.universe.nearest_expiry in (db_expiries or expiries):
        selected_expiry = stock_poller.universe.nearest_expiry
    elif db_expiries:
        selected_expiry = db_expiries[0]
    else:
        selected_expiry = expiries[0] if expiries else None

    if selected_expiry:
        stock_poller.active_expiry = selected_expiry

    query = select(StockOptionRow).order_by(
        StockOptionRow.symbol, StockOptionRow.expiry, StockOptionRow.strike, StockOptionRow.option_type
    )
    if selected_symbol:
        query = query.where(StockOptionRow.symbol == selected_symbol)
    if selected_expiry:
        query = query.where(StockOptionRow.expiry == selected_expiry)
    rows_db = list(db.execute(query).scalars())

    norm_opt_type = option_type.strip().upper() if option_type and option_type.strip() else "ALL"
    if norm_opt_type not in ("ALL", "CE", "PE"):
        raise HTTPException(status_code=400, detail="option_type must be 'ALL', 'CE', or 'PE'.")

    search_term = search.strip().upper() if search and search.strip() else None
    now_utc = _utcnow()
    market_open_now = is_market_open()
    stale_hidden_count = 0
    counts = {"QUALIFIED": 0, "PARTIAL": 0, "REJECTED": 0, "NO DATA": 0}
    computed_rows: list[StockOptionRowComputed] = []
    qualified_best_roi: dict[str, float] = {}

    for r in rows_db:
        if search_term and search_term not in r.symbol.upper():
            continue
        if norm_opt_type != "ALL" and r.option_type != norm_opt_type:
            continue
        if max_strike is not None and r.strike > max_strike:
            continue
        if min_ltp > 0 and r.ltp is not None and r.ltp < min_ltp:
            continue
        if min_oi > 0 and r.oi is not None and r.oi < min_oi:
            continue

        ltt_utc: Optional[datetime] = None
        if r.last_trade_time is not None:
            ltt_utc = (
                r.last_trade_time.replace(tzinfo=timezone.utc)
                if r.last_trade_time.tzinfo is None
                else r.last_trade_time.astimezone(timezone.utc)
            )
            if market_open_now and stale_minutes > 0 and (now_utc - ltt_utc) > timedelta(minutes=stale_minutes):
                stale_hidden_count += 1
                continue

        row_cost = (r.ltp * r.lot_size) if (r.ltp is not None and r.lot_size is not None and r.lot_size > 0) else None
        if max_cost is not None and (row_cost is None or row_cost > max_cost):
            continue

        effective_spot = spot_override if (selected_symbol and spot_override is not None) else r.spot_price
        move_pct_used = default_move_pct
        if norm_move_source == "historical" and hist_map.get(r.symbol) is not None:
            move_pct_used = float(hist_map[r.symbol])  # type: ignore[arg-type]

        row_be = break_even(r.option_type, r.strike, r.ltp) if r.ltp is not None else None
        if selected_symbol and target_price is not None:
            row_target: Optional[float] = round(target_price, 2)
        elif effective_spot is not None:
            if norm_side == "SELL" and norm_scenario == "flat":
                row_target = round(effective_spot, 2)
            elif norm_target_mode == "beyond_be" and row_be is not None:
                raw_t = beyond_be_target(r.option_type, row_be, effective_spot, extra_pct=extra_move_pct)
                row_target = round(raw_t, 2) if raw_t is not None else None
            else:
                factor = 1.0 + (move_pct_used / 100.0) if r.option_type == "CE" else 1.0 - (move_pct_used / 100.0)
                row_target = round(effective_spot * factor, 2)
        else:
            row_target = None

        no_data_reason: Optional[str] = None
        margin_source = "unavailable"
        price_quality = "OK"
        roi_warn = False
        thin_edge = False
        est_charges_val: Optional[float] = None
        total_cost_charges: Optional[float] = None
        profit_val: Optional[float] = None
        net_profit_val: Optional[float] = None
        net_roi_val: Optional[float] = None

        if r.lot_size is None or r.lot_size <= 0:
            be_val = None
            b_pct = None
            roi_val = None
            margin = None
            cls = "NO DATA"
            no_data_reason = "lot size missing"
        else:
            raw_span = margins_map.get(r.instrument_key) if r.instrument_key else None
            margin = margin_required(norm_side, r.ltp, lot_size=r.lot_size, span_margin=raw_span)
            if norm_side == "BUY":
                margin_source = "premium" if margin is not None else "unavailable"
            else:
                margin_source = "upstox" if margin is not None else "unavailable"

            metrics = compute_option_metrics(
                option_type=r.option_type,
                strike=r.strike,
                ltp=r.ltp,
                nifty_spot=effective_spot,
                target_nifty=row_target,
                lot_size=r.lot_size,
                side=norm_side,
                span_margin=margin,
            )
            be_val = metrics["break_even"]
            b_pct_raw = be_move_pct(r.option_type, be_val, effective_spot)
            b_pct = round(b_pct_raw, 2) if b_pct_raw is not None else None
            roi_val = metrics["roi_pct"]
            roi_raw = metrics["roi_pct_raw"]
            profit_val = metrics["profit"]

            premium_amount = (
                round(r.ltp * r.lot_size, 2)
                if (r.ltp is not None and r.lot_size is not None and r.lot_size > 0)
                else None
            )
            if include_charges and premium_amount is not None and premium_amount > 0:
                exit_amt = (
                    (metrics["value_at_target"] * r.lot_size)
                    if (metrics["value_at_target"] is not None and r.lot_size)
                    else 0.0
                )
                est_charges_val = estimate_roundtrip_charges(
                    premium_amount,
                    exit_amt,
                    brokerage_per_order=settings.charges_brokerage_per_order,
                    rate_pct=settings.charges_rate_pct,
                )
                if est_charges_val is not None:
                    if norm_side == "BUY":
                        total_cost_charges = round(premium_amount + est_charges_val, 2)
                    if profit_val is not None:
                        net_profit_val = round(profit_val - est_charges_val, 2)
                        if margin is not None and margin > 0:
                            net_roi_val = round(net_profit_val / margin * 100.0, 2)

            if is_price_suspect(r.option_type, r.strike, r.ltp, effective_spot):
                price_quality = "SUSPECT"
                cls = "NO DATA"
                no_data_reason = "price below intrinsic (stale or mismatched)"
            else:
                cls = classify_option(
                    b_pct_raw,
                    roi_raw,
                    be_min=be_min,
                    roi_min=roi_min,
                    side=norm_side,
                    margin=margin,
                    be_max=be_max,
                )
                if cls == "NO DATA":
                    if norm_side == "SELL" and margin is None:
                        no_data_reason = "margin pending" if margin_reason is None else margin_reason
                    elif r.ltp is None:
                        no_data_reason = "LTP missing"
                    elif effective_spot is None:
                        no_data_reason = "spot missing"
                    elif row_target is None:
                        no_data_reason = "target missing"

            if roi_val is not None and roi_val > settings.roi_warn_pct:
                roi_warn = True
            if norm_target_mode == "fixed" and norm_side == "BUY" and is_thin_edge(b_pct_raw, move_pct_used):
                thin_edge = True

        if cls == "QUALIFIED" and price_quality == "OK":
            prev = qualified_best_roi.get(r.symbol)
            score = roi_val if roi_val is not None else -1e9
            if prev is None or score > prev:
                qualified_best_roi[r.symbol] = score

        updated_utc = (
            r.updated_at.replace(tzinfo=timezone.utc)
            if r.updated_at.tzinfo is None
            else r.updated_at.astimezone(timezone.utc)
        )
        age_sec = round(max(0.0, (now_utc - updated_utc).total_seconds()), 1)

        counts[cls] = counts.get(cls, 0) + 1
        computed_rows.append(
            StockOptionRowComputed(
                id=r.id,
                symbol=r.symbol,
                expiry=r.expiry,
                strike=r.strike,
                option_type=r.option_type,
                ltp=r.ltp,
                spot_price=effective_spot,
                lot_size=r.lot_size,
                source=r.source,
                updated_at=updated_utc,
                break_even=be_val,
                be_pct=b_pct,
                roi_pct=roi_val,
                profit_at_target=profit_val,
                margin=margin,
                margin_source=margin_source,
                classification=cls,
                price_quality=price_quality,
                roi_warn=roi_warn,
                thin_edge=thin_edge,
                oi=r.oi,
                volume=r.volume,
                last_trade_time=ltt_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if ltt_utc else None,
                est_charges=est_charges_val,
                total_cost_with_charges=total_cost_charges,
                net_profit=net_profit_val,
                net_roi_pct=net_roi_val,
                move_pct_used=move_pct_used,
                no_data_reason=no_data_reason,
                target_used=row_target,
                price_age_seconds=age_sec,
                instrument_key=r.instrument_key,
            )
        )

    # Cap qualified HOT symbols to top HOT_MAX_STOCKS ranked by best ROI
    ranked_qualified = sorted(
        qualified_best_roi.keys(), key=lambda s: qualified_best_roi[s], reverse=True
    )
    stock_poller.qualified_symbols = set(ranked_qualified[: max(0, settings.hot_max_stocks)])
    total_matching = len(computed_rows)

    sort_key = (sort or "classification").strip().lower()
    if sort_key == "be_pct":
        computed_rows.sort(key=lambda row: (-(row.be_pct if row.be_pct is not None else -1.0), row.symbol, row.strike))
    elif sort_key == "roi_pct":
        computed_rows.sort(key=lambda row: (-(row.roi_pct if row.roi_pct is not None else -1e9), row.symbol, row.strike))
    elif sort_key == "margin":
        computed_rows.sort(key=lambda row: (row.margin if row.margin is not None else 1e12, row.symbol, row.strike))
    elif sort_key == "symbol":
        computed_rows.sort(key=lambda row: (row.symbol, row.expiry, row.strike, row.option_type))
    else:
        computed_rows.sort(
            key=lambda row: (
                _CLASSIFICATION_RANK.get(row.classification, 3),
                row.symbol,
                row.expiry,
                row.strike,
                row.option_type,
            )
        )

    if classification:
        allowed = {c.strip().upper() for c in classification.split(",") if c.strip()}
        if "ALL" not in allowed and allowed:
            computed_rows = [row for row in computed_rows if row.classification in allowed]

    total_rows = len(computed_rows)
    safe_page_size = max(1, min(page_size, 200))
    safe_page = max(1, page)
    if limit_page:
        start_idx = (safe_page - 1) * safe_page_size
        paged_rows = computed_rows[start_idx : start_idx + safe_page_size]
    else:
        paged_rows = computed_rows

    token_status = get_token_status(db)
    needs_relogin = stock_poller.needs_relogin or token_status["needs_relogin"]
    upstox_connected = bool(token_status["token"]) and not needs_relogin
    hot_set = (
        stock_poller.visible_symbols
        | stock_poller.selected_symbols
        | stock_poller.qualified_symbols
    )

    data_incomplete, data_incomplete_msg = _check_data_incomplete(stock_poller.last_fetch_time)
    effective_warning = stock_poller.last_warning
    if token_status.get("analytics_invalid") and not effective_warning:
        effective_warning = "Analytics token invalid"

    return StockOptionsResponse(
        market_open=market_open_now,
        market_label=market_status_label(),
        be_min=be_min,
        be_max=be_max,
        roi_min=roi_min,
        default_move_pct=default_move_pct,
        target_mode=norm_target_mode,
        extra_move_pct=extra_move_pct,
        roi_warn_pct=settings.roi_warn_pct,
        include_charges=include_charges,
        move_source=norm_move_source,
        historical_moves_available=bool(token_status["token"]),
        side=norm_side,
        sell_scenario=norm_scenario,
        selected_symbol=selected_symbol,
        symbols=symbols,
        selected_expiry=selected_expiry,
        expiries=expiries,
        target_price=target_price if selected_symbol else None,
        total_matching=total_matching,
        total_rows=total_rows,
        stale_hidden_count=stale_hidden_count,
        page=safe_page,
        page_size=safe_page_size,
        stocks_loaded=len(db_symbols),
        stocks_total=len(stock_poller.universe.stocks),
        hot_count=len(hot_set),
        hot_poll_seconds=stock_poller.effective_hot_poll,
        warm_sweep_seconds=settings.warm_sweep_seconds,
        last_fetch_time=stock_poller.last_fetch_time,
        poll_seconds=stock_poller.effective_hot_poll,
        throttled=stock_poller.throttled,
        upstox_connected=upstox_connected,
        needs_relogin=needs_relogin,
        analytics_invalid=bool(token_status.get("analytics_invalid")),
        margin_fetching=margin_fetching,
        margin_fetched=margin_fetched,
        margin_total=margin_total,
        margin_reason=margin_reason,
        instruments_loading=stock_poller.instruments_loading,
        instruments_updated_at=stock_poller.universe.loaded_at,
        data_incomplete=data_incomplete,
        data_incomplete_message=data_incomplete_msg,
        poller_state=stock_poller.poller_state,
        poller_reason=stock_poller.poller_reason,
        poller_last_error=stock_poller.last_error,
        poller_last_error_time=stock_poller.last_error_time,
        warning=effective_warning,
        counts=counts,
        rows=paged_rows,
    )


@app.post("/api/stocks/visible")
def set_visible_stocks(payload: VisibleStocksIn):
    stock_poller.visible_symbols = {
        s.strip().upper() for s in payload.symbols if s and s.strip()
    }
    return {"visible_count": len(stock_poller.visible_symbols)}


async def _build_stock_options_response_with_margins(
    db: Session,
    symbol: Optional[str] = None,
    expiry: Optional[str] = None,
    target_price: Optional[float] = None,
    spot_override: Optional[float] = None,
    default_move_pct: float = settings.default_move_pct,
    target_mode: str = "fixed",
    extra_move_pct: float = settings.extra_move_pct,
    be_min: float = settings.be_min_pct,
    be_max: Optional[float] = settings.be_max_pct,
    roi_min: float = settings.roi_min_pct,
    option_type: Optional[str] = None,
    max_strike: Optional[float] = None,
    max_cost: Optional[float] = None,
    min_ltp: float = settings.min_ltp,
    min_oi: int = settings.min_oi,
    stale_minutes: int = settings.stale_minutes,
    include_charges: bool = False,
    move_source: str = "fixed",
    classification: Optional[str] = None,
    side: str = "BUY",
    sell_scenario: str = settings.sell_scenario,
    search: Optional[str] = None,
    sort: str = "classification",
    page: int = 1,
    page_size: int = 50,
) -> StockOptionsResponse:
    norm_side = side.strip().upper()
    norm_move_source = "historical" if (move_source or "").strip().lower() == "historical" else "fixed"
    span_margins: dict[str, Optional[float]] = {}
    margin_reason: Optional[str] = None
    margin_fetching = False
    margin_fetched = 0
    margin_total = 0
    historical_moves: dict[str, Optional[float]] = {}

    status = get_token_status(db)
    need_preview = (norm_side == "SELL") or (norm_move_source == "historical") or (
        is_market_open() and bool(status["token"]) and not status["needs_relogin"]
    )

    if need_preview:
        preview = _build_stock_options_response(
            db=db,
            symbol=symbol,
            expiry=expiry,
            target_price=target_price,
            spot_override=spot_override,
            default_move_pct=default_move_pct,
            target_mode=target_mode,
            extra_move_pct=extra_move_pct,
            be_min=be_min,
            be_max=be_max,
            roi_min=roi_min,
            option_type=option_type,
            max_strike=max_strike,
            max_cost=max_cost,
            min_ltp=min_ltp,
            min_oi=min_oi,
            stale_minutes=stale_minutes,
            include_charges=include_charges,
            move_source="fixed",
            classification=None if norm_side == "SELL" else classification,
            side=side,
            sell_scenario=sell_scenario,
            search=search,
            sort=sort,
            page=page,
            page_size=page_size,
            limit_page=False if norm_side == "SELL" else True,
        )

        # Page-only OI / volume / last_trade_time enrichment when missing
        if is_market_open() and status["token"] and not status["needs_relogin"]:
            missing_quote_keys = [
                r.instrument_key
                for r in preview.rows[:page_size]
                if r.instrument_key and r.oi is None
            ]
            if missing_quote_keys:
                quotes = await fetch_quotes_batch(status["token"], missing_quote_keys)
                if quotes:
                    quote_upserts = []
                    for r in preview.rows[:page_size]:
                        q = quotes.get(r.instrument_key or "")
                        if q:
                            quote_upserts.append(
                                StockOptionRowIn(
                                    symbol=r.symbol,
                                    expiry=r.expiry,
                                    strike=r.strike,
                                    option_type=r.option_type,
                                    ltp=q.get("ltp"),
                                    oi=q.get("oi"),
                                    volume=q.get("volume"),
                                    last_trade_time=q.get("last_trade_time"),
                                    instrument_key=r.instrument_key,
                                )
                            )
                    if quote_upserts:
                        _upsert_stock_rows(db, quote_upserts, source="upstox")

        if norm_move_source == "historical" and status["token"] and not status["needs_relogin"]:
            page_symbols = list({r.symbol for r in preview.rows[:page_size]})
            for sym in page_symbols:
                entry = stock_poller.universe.stocks.get(sym)
                if entry and entry.eq_instrument_key:
                    historical_moves[sym] = await fetch_typical_monthly_move(
                        status["token"], entry.eq_instrument_key
                    )

        if norm_side == "SELL":
            # Filter by BE % >= BE Min first (needs no margin), then fetch margin in batches of 20
            candidates = [
                r
                for r in preview.rows
                if r.be_pct is not None
                and r.be_pct >= be_min
                and r.price_quality != "SUSPECT"
                and r.instrument_key
                and r.lot_size
                and r.lot_size > 0
            ]
            items = [(r.instrument_key, r.lot_size) for r in candidates]
            margin_total = len(items)
            if not is_market_open():
                margin_reason = "Market closed"
            elif not status["token"] or status["needs_relogin"]:
                margin_reason = "Upstox not connected"
            elif items:
                stock_poller.margin_fetching = True
                stock_poller.margin_fetched = 0
                stock_poller.margin_total = margin_total
                try:
                    for i in range(0, len(items), 20):
                        batch = items[i : i + 20]
                        batch_res = await fetch_sell_margins(status["token"], batch)
                        span_margins.update(batch_res)
                        margin_fetched = min(margin_total, i + len(batch))
                        stock_poller.margin_fetched = margin_fetched
                finally:
                    stock_poller.margin_fetching = False
                if not span_margins and margin_reason is None and items:
                    margin_reason = "Margin API failed"

    return _build_stock_options_response(
        db=db,
        symbol=symbol,
        expiry=expiry,
        target_price=target_price,
        spot_override=spot_override,
        default_move_pct=default_move_pct,
        target_mode=target_mode,
        extra_move_pct=extra_move_pct,
        be_min=be_min,
        be_max=be_max,
        roi_min=roi_min,
        option_type=option_type,
        max_strike=max_strike,
        max_cost=max_cost,
        min_ltp=min_ltp,
        min_oi=min_oi,
        stale_minutes=stale_minutes,
        include_charges=include_charges,
        move_source=norm_move_source,
        historical_moves=historical_moves,
        classification=classification,
        side=side,
        sell_scenario=sell_scenario,
        search=search,
        sort=sort,
        page=page,
        page_size=page_size,
        span_margins=span_margins,
        margin_reason=margin_reason,
        margin_fetching=margin_fetching,
        margin_fetched=margin_fetched,
        margin_total=margin_total,
    )


@app.get("/api/stocks/options", response_model=StockOptionsResponse)
async def get_stock_options(
    symbol: Optional[str] = Query(default=None),
    expiry: Optional[str] = Query(default=None),
    target_price: Optional[float] = Query(default=None, gt=0),
    spot_price: Optional[float] = Query(default=None, gt=0),
    default_move_pct: float = Query(default=settings.default_move_pct, ge=0),
    target_mode: str = Query(default="fixed"),
    extra_move_pct: float = Query(default=settings.extra_move_pct, ge=0),
    be_min: float = Query(default=settings.be_min_pct, ge=0),
    be_max: Optional[float] = Query(default=settings.be_max_pct),
    roi_min: float = Query(default=settings.roi_min_pct),
    option_type: Optional[str] = Query(default=None),
    max_strike: Optional[float] = Query(default=None, gt=0),
    max_cost: Optional[float] = Query(default=None, ge=0),
    min_ltp: float = Query(default=settings.min_ltp, ge=0),
    min_oi: int = Query(default=settings.min_oi, ge=0),
    stale_minutes: int = Query(default=settings.stale_minutes, ge=0),
    include_charges: bool = Query(default=False),
    move_source: str = Query(default="fixed"),
    classification: Optional[str] = Query(default=None),
    side: str = Query(default="BUY"),
    sell_scenario: str = Query(default=settings.sell_scenario),
    search: Optional[str] = Query(default=None),
    sort: str = Query(default="classification"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return await _build_stock_options_response_with_margins(
        db=db,
        symbol=symbol,
        expiry=expiry,
        target_price=target_price,
        spot_override=spot_price,
        default_move_pct=default_move_pct,
        target_mode=target_mode,
        extra_move_pct=extra_move_pct,
        be_min=be_min,
        be_max=be_max,
        roi_min=roi_min,
        option_type=option_type,
        max_strike=max_strike,
        max_cost=max_cost,
        min_ltp=min_ltp,
        min_oi=min_oi,
        stale_minutes=stale_minutes,
        include_charges=include_charges,
        move_source=move_source,
        classification=classification,
        side=side,
        sell_scenario=sell_scenario,
        search=search,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@app.post("/api/stocks/manual")
def add_stock_options_manual(
    payload: list[StockOptionRowIn] | StockOptionRowIn,
    db: Session = Depends(get_db),
):
    items = payload if isinstance(payload, list) else [payload]
    if not items:
        raise HTTPException(status_code=400, detail="No stock option rows provided.")
    saved = _upsert_stock_rows(db, items, source="manual")
    return {"saved": saved, "source": "manual"}


@app.post("/api/stocks/csv")
async def upload_stock_options_csv(
    file: Optional[UploadFile] = File(default=None),
    csv_text: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
):
    if file is not None:
        raw_bytes = await file.read()
        content = raw_bytes.decode("utf-8-sig", errors="replace")
    elif csv_text is not None:
        content = csv_text
    else:
        raise HTTPException(status_code=400, detail="Provide a CSV file or csv_text.")

    reader = csv.DictReader(io.StringIO(content.strip()))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV appears empty or missing headers.")

    normalized_fields = {f.strip().lower(): f for f in reader.fieldnames if f}
    if not {"symbol", "expiry", "strike", "option_type"}.issubset(normalized_fields.keys()):
        raise HTTPException(
            status_code=400,
            detail="CSV must include columns: symbol, expiry, strike, option_type (optional: ltp, spot_price, lot_size).",
        )

    valid_items: list[StockOptionRowIn] = []
    errors: list[str] = []
    for idx, row in enumerate(reader, start=2):
        try:
            lowered = {k.strip().lower(): v for k, v in row.items() if k}
            valid_items.append(
                StockOptionRowIn(
                    symbol=lowered["symbol"],
                    expiry=lowered["expiry"],
                    strike=float(lowered["strike"]),
                    option_type=lowered["option_type"],
                    ltp=_parse_optional_float(lowered.get("ltp")),
                    spot_price=_parse_optional_float(lowered.get("spot_price")),
                    lot_size=_parse_optional_int(lowered.get("lot_size")),
                )
            )
        except Exception as exc:
            errors.append(f"Row {idx}: {exc}")

    if not valid_items:
        raise HTTPException(status_code=400, detail={"message": "No valid rows found.", "errors": errors})

    saved = _upsert_stock_rows(db, valid_items, source="csv")
    return {"saved": saved, "skipped": len(errors), "errors": errors, "source": "csv"}


@app.delete("/api/stocks")
def clear_stock_options(symbol: Optional[str] = Query(default=None), db: Session = Depends(get_db)):
    query = db.query(StockOptionRow)
    if symbol:
        query = query.filter(StockOptionRow.symbol == symbol.strip().upper())
    deleted = query.delete()
    db.commit()
    return {"deleted": deleted}


@app.websocket("/ws/stocks")
async def ws_stocks(
    websocket: WebSocket,
    symbol: Optional[str] = Query(default=None),
    expiry: Optional[str] = Query(default=None),
    target_price: Optional[float] = Query(default=None),
    spot_price: Optional[float] = Query(default=None),
    default_move_pct: float = Query(default=settings.default_move_pct),
    target_mode: str = Query(default="fixed"),
    extra_move_pct: float = Query(default=settings.extra_move_pct),
    be_min: float = Query(default=settings.be_min_pct),
    be_max: Optional[float] = Query(default=settings.be_max_pct),
    roi_min: float = Query(default=settings.roi_min_pct),
    option_type: Optional[str] = Query(default=None),
    max_strike: Optional[float] = Query(default=None),
    max_cost: Optional[float] = Query(default=None),
    min_ltp: float = Query(default=settings.min_ltp),
    min_oi: int = Query(default=settings.min_oi),
    stale_minutes: int = Query(default=settings.stale_minutes),
    include_charges: bool = Query(default=False),
    move_source: str = Query(default="fixed"),
    classification: Optional[str] = Query(default=None),
    side: str = Query(default="BUY"),
    sell_scenario: str = Query(default=settings.sell_scenario),
    search: Optional[str] = Query(default=None),
    sort: str = Query(default="classification"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    interval: int = Query(default=1, ge=1, le=60),
    db: Session = Depends(get_db),
):
    if not _require_ws_session(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    ws_id = id(websocket)
    active_ws_clients.add(ws_id)
    current_side = side if side.strip().upper() in ("BUY", "SELL") else "BUY"
    try:
        while True:
            db.expire_all()
            resp_obj = await _build_stock_options_response_with_margins(
                db=db,
                symbol=symbol,
                expiry=expiry,
                target_price=target_price,
                spot_override=spot_price,
                default_move_pct=default_move_pct,
                target_mode=target_mode,
                extra_move_pct=extra_move_pct,
                be_min=be_min,
                be_max=be_max,
                roi_min=roi_min,
                option_type=option_type,
                max_strike=max_strike,
                max_cost=max_cost,
                min_ltp=min_ltp,
                min_oi=min_oi,
                stale_minutes=stale_minutes,
                include_charges=include_charges,
                move_source=move_source,
                classification=classification,
                side=current_side,
                sell_scenario=sell_scenario,
                search=search,
                sort=sort,
                page=page,
                page_size=page_size,
            )
            await websocket.send_json(resp_obj.model_dump(mode="json"))
            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        return
    finally:
        active_ws_clients.discard(ws_id)

