"""Tests for NSE F&O instrument universe, tiered stock poller, paging, and Playwright smoke test."""

from __future__ import annotations

from datetime import datetime as _dt, timedelta as _td
from zoneinfo import ZoneInfo as _ZI
_TODAY_IST = _dt.now(_ZI("Asia/Kolkata")).date()
FUTURE_EXP = (_TODAY_IST + _td(days=20)).isoformat()
FUTURE_EXP_2 = (_TODAY_IST + _td(days=48)).isoformat()
PAST_TD = (_TODAY_IST - _td(days=1) if _TODAY_IST.weekday() not in (0, 6) else _TODAY_IST - _td(days=3)).isoformat()

import asyncio
import gzip
import json
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app import upstox as upstox_module
from app.config import Settings
from app.database import Base, get_db
from app.instruments import (
    chunk_keys,
    load_or_download_instruments,
    parse_nse_instruments,
    select_strikes_around_spot,
)
from app.main import (
    StockPollerState,
    app,
    login_limiter,
    poll_stocks_once,
    select_tier_symbols,
    stock_poller,
)
from app.upstox import UpstoxError, reset_upstox_call_stats
from helpers import TEST_ADMIN_PASS, TEST_ADMIN_USER, authenticate_client, complete_upstox_oauth


def _sample_nse_items() -> list[dict]:
    items = [
        # Equity underlyings
        {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "RELIANCE", "instrument_key": "NSE_EQ|INE002A01018"},
        {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "TCS", "instrument_key": "NSE_EQ|INE467B01029"},
        {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "INFY", "instrument_key": "NSE_EQ|INE009A01021"},
        # Index options (must be excluded)
        {"segment": "NSE_FO", "instrument_type": "CE", "underlying_type": "INDEX", "underlying_symbol": "NIFTY", "expiry": FUTURE_EXP, "strike_price": 25800, "lot_size": 65, "instrument_key": "NSE_FO|NIFTY1"},
        {"segment": "NSE_FO", "instrument_type": "PE", "underlying_type": "INDEX", "underlying_symbol": "BANKNIFTY", "expiry": FUTURE_EXP, "strike_price": 52000, "lot_size": 30, "instrument_key": "NSE_FO|BN1"},
    ]
    # Equity F&O options for RELIANCE (lot_size=500), TCS (lot_size=175), INFY (lot_size=400)
    for strike in range(1100, 1550, 50):
        items.append({
            "segment": "NSE_FO",
            "instrument_type": "CE",
            "underlying_type": "EQUITY",
            "underlying_symbol": "RELIANCE",
            "expiry": FUTURE_EXP,
            "strike_price": strike,
            "lot_size": 500,
            "instrument_key": f"NSE_FO|REL_CE_{strike}",
        })
        items.append({
            "segment": "NSE_FO",
            "instrument_type": "PE",
            "underlying_type": "EQUITY",
            "underlying_symbol": "RELIANCE",
            "expiry": FUTURE_EXP,
            "strike_price": strike,
            "lot_size": 500,
            "instrument_key": f"NSE_FO|REL_PE_{strike}",
        })
    items.append({
        "segment": "NSE_FO",
        "instrument_type": "CE",
        "underlying_type": "EQUITY",
        "underlying_symbol": "TCS",
        "expiry": FUTURE_EXP,
        "strike_price": 4500,
        "lot_size": 175,
        "instrument_key": "NSE_FO|TCS_CE_4500",
    })
    items.append({
        "segment": "NSE_FO",
        "instrument_type": "CE",
        "underlying_type": "EQUITY",
        "underlying_symbol": "INFY",
        "expiry": FUTURE_EXP,
        "strike_price": 2000,
        "lot_size": 400,
        "instrument_key": "NSE_FO|INFY_CE_2000",
    })
    return items


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    # Reset shared stock_poller state between tests
    stock_poller.universe = parse_nse_instruments([], today_ist="2026-12-01")
    stock_poller.active_expiry = None
    stock_poller.visible_symbols = set()
    stock_poller.selected_symbols = set()
    stock_poller.qualified_symbols = set()
    stock_poller.warm_cursor = 0
    stock_poller.last_fetch_time = None
    stock_poller.last_warning = None
    stock_poller.needs_relogin = False
    stock_poller.throttled = False
    stock_poller.backoff_seconds = 1.0

    app.dependency_overrides[get_db] = override_get_db
    login_limiter.clear_all()
    with TestClient(app) as test_client:
        authenticate_client(test_client)
        yield test_client
    app.dependency_overrides.clear()


def test_instruments_parser_includes_supported_indices_and_reads_lot_size():
    universe = parse_nse_instruments(_sample_nse_items(), today_ist="2026-12-01")
    assert set(universe.stocks.keys()) == {"RELIANCE", "TCS", "INFY", "NIFTY", "BANKNIFTY"}
    assert universe.stocks["NIFTY"].is_index is True
    assert universe.stocks["NIFTY"].settlement_type == "cash"
    assert universe.stocks["NIFTY"].lot_size == 65
    assert universe.stocks["BANKNIFTY"].is_index is True
    assert universe.stocks["BANKNIFTY"].settlement_type == "cash"
    assert universe.stocks["BANKNIFTY"].lot_size == 30
    assert universe.stocks["RELIANCE"].is_index is False
    assert universe.stocks["RELIANCE"].settlement_type == "physical"
    assert universe.stocks["RELIANCE"].lot_size == 500
    assert universe.stocks["TCS"].lot_size == 175
    assert universe.nearest_expiry == FUTURE_EXP


def test_instruments_cached_fallback_on_download_failure(tmp_path: Path):
    cache_file = tmp_path / "nse_instruments.json.gz"
    cache_file.write_bytes(gzip.compress(json.dumps(_sample_nse_items()).encode("utf-8")))
    # Set mtime to yesterday so download is attempted
    old_ts = time.time() - 90000
    import os
    os.utime(cache_file, (old_ts, old_ts))

    class FailingClient:
        async def get(self, url):
            raise RuntimeError("offline")

    universe = asyncio.run(load_or_download_instruments(cache_file, client=FailingClient()))
    assert set(universe.stocks.keys()) == {"RELIANCE", "TCS", "INFY", "NIFTY", "BANKNIFTY"}
    assert universe.warning is not None
    assert "cached" in universe.warning.lower()


def test_strike_window_and_batch_chunking():
    strikes = [float(s) for s in range(1000, 3000, 50)]  # 40 strikes
    windowed = select_strikes_around_spot(strikes, spot=1820.0, window=10)
    # ATM is 1800 -> 10 below (1300) to 10 above (2300) = 21 strikes
    assert len(windowed) == 21
    assert windowed[0] == 1300.0
    assert windowed[-1] == 2300.0

    keys = [f"KEY_{i}" for i in range(1205)]
    batches = chunk_keys(keys, max_size=500)
    assert [len(b) for b in batches] == [500, 500, 205]


def test_tier_selection_and_warm_rotation():
    universe = parse_nse_instruments(_sample_nse_items(), today_ist="2026-12-01")
    hot_set = {"RELIANCE"}
    seen_warm: set[str] = set()
    cursor = 0
    # With warm_sweep=2s and hot_poll=1s, 2 steps cover TCS & INFY
    for _ in range(3):
        hot, warm, cursor = select_tier_symbols(
            universe, hot_set, cursor, hot_poll_seconds=1.0, warm_sweep_seconds=2.0
        )
        assert hot == ["RELIANCE"]
        seen_warm.update(warm)
    assert seen_warm == {"TCS", "INFY", "NIFTY", "BANKNIFTY"}


def test_stock_poller_upserts_and_skips_when_closed_or_no_token(client: TestClient, monkeypatch):
    stock_poller.universe = parse_nse_instruments(_sample_nse_items(), today_ist="2026-12-01")
    stock_poller.visible_symbols = {"RELIANCE"}

    async def fake_exchange(code: str):
        return "token-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")

    fetch_calls = 0

    async def fake_ltp_batch(token: str, keys: list[str]):
        nonlocal fetch_calls
        fetch_calls += 1
        out = {}
        for k in keys:
            if k.startswith("NSE_EQ|"):
                out[k] = 1280.0 if "INE002" in k else 4000.0
            else:
                out[k] = 45.0
        return out

    monkeypatch.setattr(main_module, "fetch_ltp_batch", fake_ltp_batch)

    # 1) Market closed -> skips
    monkeypatch.setattr(main_module, "is_market_open", lambda: False)
    db = main_module._open_db_session()
    try:
        asyncio.run(poll_stocks_once(db))
    finally:
        main_module._close_db_session(db)
    assert fetch_calls == 0

    # 2) Market open -> fetches spot + option LTPs and upserts with lot_size
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)
    db = main_module._open_db_session()
    try:
        asyncio.run(poll_stocks_once(db))
    finally:
        main_module._close_db_session(db)
    assert fetch_calls == 2  # 1 spot batch + 1 contract batch

    res = client.get("/api/stocks/options", params={"symbol": "RELIANCE", "classification": "ALL"}).json()
    assert res["total_rows"] > 0
    assert res["rows"][0]["lot_size"] == 500
    assert res["rows"][0]["spot_price"] == 1280.0
    assert res["last_fetch_time"].endswith("Z")


def test_stock_poller_call_budget_429_and_401(client: TestClient, monkeypatch):
    reset_upstox_call_stats()
    stock_poller.universe = parse_nse_instruments(_sample_nse_items(), today_ist="2026-12-01")

    async def fake_exchange(code: str):
        return "token-123"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    # Simulate 80% of call budget used -> throttles HOT tier (>= HOT_POLL_SECONDS=10) and slows Nifty poller too
    monkeypatch.setattr(main_module, "settings", Settings(max_calls_per_30min=100, hot_poll_seconds=10.0, poll_seconds=5.0))
    stock_poller.visible_symbols = {"RELIANCE"}
    for _ in range(80):
        upstox_module.record_upstox_call()

    async def fake_429(token: str, keys: list[str]):
        raise UpstoxError("Rate limit", status_code=429, rate_limited=True)

    monkeypatch.setattr(main_module, "fetch_ltp_batch", fake_429)
    db = main_module._open_db_session()
    try:
        asyncio.run(poll_stocks_once(db))
    finally:
        main_module._close_db_session(db)

    assert stock_poller.throttled is True
    assert stock_poller.effective_hot_poll == 20.0
    assert stock_poller.effective_hot_poll >= main_module.settings.hot_poll_seconds
    assert main_module.poller.throttled is True
    assert main_module.poller.effective_poll == 10.0
    assert stock_poller.backoff_seconds >= 2.0

    async def fake_401(token: str, keys: list[str]):
        raise UpstoxError("Unauthorized", status_code=401, needs_relogin=True)

    monkeypatch.setattr(main_module, "fetch_ltp_batch", fake_401)
    db = main_module._open_db_session()
    try:
        asyncio.run(poll_stocks_once(db))
    finally:
        main_module._close_db_session(db)

    assert stock_poller.needs_relogin is True
    assert client.get("/auth/status").json()["connected"] is False


def test_stocks_paging_search_and_two_ws_clients(client: TestClient):
    # Seed 5 rows across 3 stocks
    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1400, "option_type": "CE", "ltp": 45, "spot_price": 1280, "lot_size": 500},
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1450, "option_type": "CE", "ltp": 30, "spot_price": 1280, "lot_size": 500},
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 4500, "option_type": "CE", "ltp": 80, "spot_price": 4000, "lot_size": 175},
            {"symbol": "INFY", "expiry": FUTURE_EXP, "strike": 1800, "option_type": "PE", "ltp": 25, "spot_price": 1800, "lot_size": 400},
        ],
    )

    page1 = client.get(
        "/api/stocks/options",
        params={"classification": "ALL", "page": 1, "page_size": 2},
    ).json()
    assert page1["total_rows"] == 4
    assert len(page1["rows"]) == 2
    assert sum(page1["counts"].values()) == 4

    searched = client.get(
        "/api/stocks/options",
        params={"classification": "ALL", "search": "REL"},
    ).json()
    assert searched["total_rows"] == 2
    assert all(r["symbol"] == "RELIANCE" for r in searched["rows"])

    # Two /ws/stocks clients read DB without making Upstox calls
    with client.websocket_connect("/ws/stocks?interval=1&classification=ALL") as ws1:
        with client.websocket_connect("/ws/stocks?interval=1&classification=ALL") as ws2:
            m1 = ws1.receive_json()
            m2 = ws2.receive_json()
            assert m1["total_rows"] == 4
            assert m2["total_rows"] == 4


def test_playwright_stocks_smoke():
    from playwright.sync_api import sync_playwright

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        # Wait briefly for server socket
        for _ in range(30):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(f"http://127.0.0.1:{port}/login", wait_until="networkidle")
            page.fill("input[name='username']", TEST_ADMIN_USER)
            page.fill("input[name='password']", TEST_ADMIN_PASS)
            page.click("button[type='submit']")
            page.wait_for_url(f"http://127.0.0.1:{port}/stocks")
            assert page.locator("#stock-status-line").is_visible()

            # Open + Manual / CSV and click Load Sample Stocks
            page.evaluate("document.getElementById('stock-toggle-entry-btn').click()")
            page.once("dialog", lambda d: d.accept())
            page.click("#stock-sample-btn")
            page.wait_for_selector("#stock-tbody tr[data-key]", timeout=5000)

            # Click Show all classes and Shortlist
            page.evaluate("document.getElementById('stock-show-all-btn').click()")
            page.click("#stock-apply-btn")

            browser.close()
            assert page_errors == []
            assert console_errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=3)
