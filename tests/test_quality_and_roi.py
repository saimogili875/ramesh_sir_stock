"""Tests for signed BE%, suspect price protection, filters, ROI warn, HOT cap, and Playwright labels."""

from __future__ import annotations

from datetime import datetime as _dt, timedelta as _td
from zoneinfo import ZoneInfo as _ZI
_TODAY_IST = _dt.now(_ZI("Asia/Kolkata")).date()
FUTURE_EXP = (_TODAY_IST + _td(days=20)).isoformat()
FUTURE_EXP_2 = (_TODAY_IST + _td(days=48)).isoformat()
PAST_TD = (_TODAY_IST - _td(days=1) if _TODAY_IST.weekday() not in (0, 6) else _TODAY_IST - _td(days=3)).isoformat()

import socket
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.database import Base, get_db
from app.instruments import StockUniverse
from app.main import app, login_limiter, stock_poller
from helpers import TEST_ADMIN_PASS, TEST_ADMIN_USER, authenticate_client


@pytest.fixture()
def client():
    login_limiter.clear_all()
    stock_poller.universe = StockUniverse()
    stock_poller.active_expiry = None
    stock_poller.qualified_symbols = set()
    stock_poller.visible_symbols = set()
    stock_poller.selected_symbols = set()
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

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        authenticate_client(test_client)
        yield test_client
    app.dependency_overrides.clear()


def test_suspect_price_below_intrinsic_excluded_from_qualified(client: TestClient):
    # spot=1272, strike=1120 CE, ltp=17.65 -> intrinsic=152 -> SUSPECT -> NO DATA
    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1120, "option_type": "CE", "ltp": 17.65, "spot_price": 1272.0, "lot_size": 500},
            {"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1450, "option_type": "CE", "ltp": 40.0, "spot_price": 1272.0, "lot_size": 500},
        ],
    )
    res = client.get(
        "/api/stocks/options",
        params={"symbol": "RELIANCE", "target_price": 1600, "classification": "ALL", "min_ltp": 0},
    ).json()
    suspect_row = next(r for r in res["rows"] if r["strike"] == 1120.0)
    assert suspect_row["price_quality"] == "SUSPECT"
    assert suspect_row["classification"] == "NO DATA"
    assert "below intrinsic" in suspect_row["no_data_reason"]
    assert res["counts"]["QUALIFIED"] == 1  # only 1450 CE


def test_min_ltp_min_oi_stale_filters_and_roi_warn(client: TestClient, monkeypatch):
    now = datetime.now(timezone.utc)
    stale_time = (now - timedelta(minutes=30)).isoformat()
    fresh_time = (now - timedelta(minutes=1)).isoformat()

    client.post(
        "/api/stocks/manual",
        json=[
            # Filtered by min_ltp=1.0
            {"symbol": "STK1", "expiry": FUTURE_EXP, "strike": 1500, "option_type": "CE", "ltp": 0.5, "spot_price": 1200.0, "lot_size": 500, "oi": 5000, "last_trade_time": fresh_time},
            # Filtered by min_oi=1000
            {"symbol": "STK2", "expiry": FUTURE_EXP, "strike": 1500, "option_type": "CE", "ltp": 20.0, "spot_price": 1200.0, "lot_size": 500, "oi": 200, "last_trade_time": fresh_time},
            # Filtered by stale_minutes=15 ONLY when market is open
            {"symbol": "STK3", "expiry": FUTURE_EXP, "strike": 1500, "option_type": "CE", "ltp": 20.0, "spot_price": 1200.0, "lot_size": 500, "oi": 5000, "last_trade_time": stale_time},
            # Passes all + ROI > 300% -> roi_warn=True
            {"symbol": "STK4", "expiry": FUTURE_EXP, "strike": 1350, "option_type": "CE", "ltp": 10.0, "spot_price": 1200.0, "lot_size": 500, "oi": 5000, "last_trade_time": fresh_time},
        ],
    )

    # Market closed -> stale filter is skipped
    monkeypatch.setattr(main_module, "is_market_open", lambda: False)
    closed_res = client.get(
        "/api/stocks/options",
        params={"classification": "ALL", "min_ltp": 1.0, "min_oi": 1000, "stale_minutes": 15, "default_move_pct": 25},
    ).json()
    assert set(r["symbol"] for r in closed_res["rows"]) == {"STK4", "STK3"}
    assert closed_res["stale_hidden_count"] == 0

    # Market open -> stale filter hides STK3 and reports stale_hidden_count=1
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)
    res = client.get(
        "/api/stocks/options",
        params={"classification": "ALL", "min_ltp": 1.0, "min_oi": 1000, "stale_minutes": 15, "default_move_pct": 25},
    ).json()
    assert [r["symbol"] for r in res["rows"]] == ["STK4"]
    assert res["stale_hidden_count"] == 1
    assert res["rows"][0]["roi_warn"] is True
    assert res["rows"][0]["roi_pct"] > 300.0


def test_hot_tier_capped_at_hot_max_stocks(client: TestClient, monkeypatch):
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, hot_max_stocks=3))
    rows = [
        {"symbol": f"SYM{i:02d}", "expiry": FUTURE_EXP, "strike": 1150, "option_type": "CE", "ltp": 20.0 + i, "spot_price": 1000.0, "lot_size": 100}
        for i in range(6)
    ]
    client.post("/api/stocks/manual", json=rows)
    res = client.get("/api/stocks/options", params={"classification": "ALL", "default_move_pct": 20}).json()
    assert res["counts"]["QUALIFIED"] == 6
    assert len(stock_poller.qualified_symbols) == 3
    assert res["hot_count"] <= 3


def test_buy_regression_and_est_charges(client: TestClient):
    client.post(
        "/api/stocks/manual",
        json={"symbol": "RELIANCE", "expiry": FUTURE_EXP, "strike": 1400, "option_type": "CE", "ltp": 45.0, "spot_price": 1280.0, "lot_size": 500},
    )
    base = client.get("/api/stocks/options", params={"symbol": "RELIANCE", "target_price": 1600, "classification": "ALL"}).json()
    row = base["rows"][0]
    assert row["margin"] == 22500.0
    assert row["roi_pct"] == pytest.approx((200 - 45) / 45 * 100, abs=0.05)

    with_chg = client.get(
        "/api/stocks/options",
        params={"symbol": "RELIANCE", "target_price": 1600, "classification": "ALL", "include_charges": "true"},
    ).json()
    from app.calc import estimate_roundtrip_charges
    chg_row = with_chg["rows"][0]
    assert chg_row["est_charges"] == estimate_roundtrip_charges(22500.0, 100000.0, side="BUY")
    assert chg_row["total_cost_with_charges"] == round(22500.0 + chg_row["est_charges"], 2)
    assert chg_row["net_profit"] == round(chg_row["profit_at_target"] - chg_row["est_charges"], 2)
    assert chg_row["net_roi_pct"] == round(chg_row["net_profit"] / 22500.0 * 100.0, 2)
    assert chg_row["margin_source"] == "premium"


def test_playwright_buy_labels_and_delayed_badge(monkeypatch):
    from playwright.sync_api import sync_playwright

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

    app.dependency_overrides[get_db] = override_get_db
    stock_poller.universe = StockUniverse()
    stock_poller.active_expiry = None
    monkeypatch.setattr(main_module, "_update_call_budget_throttle", lambda: None)
    stock_poller.effective_hot_poll = 2.0
    stock_poller.last_fetch_time = (datetime.now(timezone.utc) - timedelta(seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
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

            # Verify 3-second-old fetch with 2s poll interval (threshold 6s) does NOT show Update delayed badge
            stock_poller.effective_hot_poll = 2.0
            stock_poller.last_fetch_time = (datetime.now(timezone.utc) - timedelta(seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
            page.reload(wait_until="networkidle")
            assert "hidden" in (page.locator("#stock-delayed-badge").get_attribute("class") or "")

            assert "STOCK" in page.locator(".brand-wordmark").text_content()
            assert "ROI % @ target" in page.locator("#stock-th-roi").text_content()
            assert "Cost (premium x lot)" in page.locator("#stock-th-margin").text_content()
            assert "Spot" in page.locator("table.option-table thead").text_content()
            assert "Profit @ target" in page.locator("table.option-table thead").text_content()
            assert page.locator("#stock-target-mode").count() == 1

            browser.close()
            assert page_errors == []
            assert console_errors == []
    finally:
        stock_poller.effective_hot_poll = 1.0
        server.should_exit = True
        thread.join(timeout=3)
        app.dependency_overrides.clear()


def test_target_2_decimals_profit_beyond_be_thin_edge_and_counts(client: TestClient):
    from app.calc import roi_percent, value_at_target

    # spot=2604.92 -> 15% up = 2995.658 -> rounded to 2995.66 (exact 2-decimal target_used)
    # CE strike=2800, ltp=100, lot=500 -> BE=2900 -> BE% = (2900-2604.92)/2604.92*100 = 11.33%
    # PE strike=2300, ltp=80, lot=500 -> BE=2220 -> BE% = (2604.92-2220)/2604.92*100 = 14.78% (>= 0.9*15 = 13.5 -> thin_edge!)
    # Missing lot row -> NO DATA
    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 2800, "option_type": "CE", "ltp": 100.0, "spot_price": 2604.92, "lot_size": 500},
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 2300, "option_type": "PE", "ltp": 80.0, "spot_price": 2604.92, "lot_size": 500},
            {"symbol": "INFY", "expiry": FUTURE_EXP, "strike": 1500, "option_type": "CE", "ltp": 30.0, "spot_price": 1400.0, "lot_size": None},
        ],
    )

    fixed = client.get(
        "/api/stocks/options",
        params={"expiry": FUTURE_EXP, "default_move_pct": 15, "target_mode": "fixed"},
    ).json()
    assert fixed["total_matching"] == 3
    assert sum(fixed["counts"].values()) == fixed["total_matching"]
    assert fixed["counts"]["NO DATA"] == 1

    by_key = {(r["symbol"], r["option_type"]): r for r in fixed["rows"]}
    ce = by_key[("TCS", "CE")]
    pe = by_key[("TCS", "PE")]
    assert ce["target_used"] == 2995.66
    expected_ce_roi = roi_percent(ce["ltp"], value_at_target("CE", ce["strike"], ce["target_used"]))
    assert ce["roi_pct"] == expected_ce_roi
    assert ce["profit_at_target"] == round((value_at_target("CE", ce["strike"], ce["target_used"]) - ce["ltp"]) * 500, 2)
    assert pe["profit_at_target"] == round((value_at_target("PE", pe["strike"], pe["target_used"]) - pe["ltp"]) * 500, 2)
    assert ce["thin_edge"] is False
    assert pe["thin_edge"] is True

    # Beyond-BE mode: ROI is independent of default_move_pct
    b1 = client.get(
        "/api/stocks/options",
        params={"expiry": FUTURE_EXP, "default_move_pct": 10, "target_mode": "beyond_be", "extra_move_pct": 5},
    ).json()
    b2 = client.get(
        "/api/stocks/options",
        params={"expiry": FUTURE_EXP, "default_move_pct": 30, "target_mode": "beyond_be", "extra_move_pct": 5},
    ).json()
    r1 = {(r["symbol"], r["option_type"]): r["roi_pct"] for r in b1["rows"]}
    r2 = {(r["symbol"], r["option_type"]): r["roi_pct"] for r in b2["rows"]}
    assert r1 == r2


def test_data_incomplete_and_poller_exception_recording(client: TestClient, monkeypatch):
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    # 2026-12-10 is Thursday; 14:08 IST fetch checked at 16:00 IST after close -> incomplete
    fetch_1408 = datetime(2026, 12, 10, 14, 8, tzinfo=ist).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    incomplete, msg = main_module._check_data_incomplete(fetch_1408, now_ist=datetime(2026, 12, 10, 16, 0, tzinfo=ist))
    assert incomplete is True
    assert "Data incomplete: last fetch 14:08 IST, market closed at 15:30" == msg

    # Poller catches unexpected exception, records last_error, and does not crash
    import asyncio
    from app.instruments import StockContract, StockUniverse, StockUniverseEntry

    stock_poller.universe = StockUniverse(
        stocks={
            "TCS": StockUniverseEntry(
                symbol="TCS",
                eq_instrument_key="NSE_EQ|INE467B01029",
                lot_size=175,
                contracts_by_expiry={
                    FUTURE_EXP: [StockContract("TCS", FUTURE_EXP, 4000.0, "CE", "NSE_FO|1", 175)]
                },
                strikes_by_expiry={FUTURE_EXP: [4000.0]},
            )
        },
        expiries=[FUTURE_EXP],
        nearest_expiry=FUTURE_EXP,
    )
    # Keep the background loop from overwriting the poller state under test
    async def idle_tick(db, now, next_nifty_at, next_stocks_at):
        return next_nifty_at, next_stocks_at

    monkeypatch.setattr(main_module, "_run_poller_tick", idle_tick)
    stock_poller.visible_symbols = {"TCS"}
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)
    monkeypatch.setattr(main_module, "get_token_status", lambda db: {"token": "tok", "needs_relogin": False, "mode": "analytics"})

    async def boom(*args, **kwargs):
        raise RuntimeError("boom-network")

    monkeypatch.setattr(main_module, "fetch_ltp_batch", boom)
    db = main_module._open_db_session()
    try:
        asyncio.run(main_module.poll_stocks_once(db))
    finally:
        main_module._close_db_session(db)

    assert stock_poller.last_error == "boom-network"
    assert stock_poller.poller_reason == "exception"
    assert stock_poller.last_error_time is not None
    status = client.get("/api/status").json()
    assert status["last_error"] == "boom-network"
    assert status["poller_reason"] == "exception"


def test_be_max_buy_filter_and_badge_tooltip(client: TestClient):
    page = client.get("/stocks")
    assert page.status_code == 200
    assert 'id="stock-be-max"' in page.text
    assert "BE Min % is for SELL" in page.text

    js = client.get("/static/stocks.js").text
    assert "badge.title = row.no_data_reason" in js

    client.post(
        "/api/stocks/manual",
        json=[
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 4300, "option_type": "CE", "ltp": 100.0, "spot_price": 4000.0, "lot_size": 175},
            {"symbol": "TCS", "expiry": FUTURE_EXP, "strike": 4500, "option_type": "CE", "ltp": 30.0, "spot_price": 4000.0, "lot_size": 175},
        ],
    )
    # 4300 CE: BE=4400, BE%=10.0% <= be_max(11.0), ROI=200% <= 300% -> QUALIFIED
    # 4500 CE: BE=4530, BE%=13.25% > be_max(11.0), ROI=233.33% >= 6% -> PARTIAL
    res = client.get(
        "/api/stocks/options",
        params={"symbol": "TCS", "side": "BUY", "be_max": 11.0, "default_move_pct": 15, "classification": "ALL"},
    ).json()
    by_strike = {r["strike"]: r["classification"] for r in res["rows"]}
    assert by_strike[4300.0] == "QUALIFIED"
    assert by_strike[4500.0] == "PARTIAL"


def test_simplified_screener_formulas_and_reverification(client: TestClient, monkeypatch):
    from helpers import complete_upstox_oauth

    # Verify simplified UI defaults on /stocks
    page_html = client.get("/stocks").text
    assert 'id="stock-est-charges" type="checkbox" checked' in page_html
    assert '<option value="15" selected>15s</option>' in page_html

    # Seed S=1000, P=20, L=500, CE K=1090, PE K=910
    client.post(
        "/api/stocks/manual",
        json=[
            {
                "symbol": "TESTSTK",
                "expiry": FUTURE_EXP,
                "strike": 1090,
                "option_type": "CE",
                "ltp": 20.0,
                "spot_price": 1000.0,
                "lot_size": 500,
                "instrument_key": "NSE_FO|TEST_CE",
            },
            {
                "symbol": "TESTSTK",
                "expiry": FUTURE_EXP,
                "strike": 910,
                "option_type": "PE",
                "ltp": 20.0,
                "spot_price": 1000.0,
                "lot_size": 500,
                "instrument_key": "NSE_FO|TEST_PE",
            },
        ],
    )

    # BUY: fixed 15% move, include_charges=true, QUALIFIED only
    buy_res = client.get(
        "/api/stocks/options",
        params={
            "side": "BUY",
            "be_min": 10,
            "roi_min": 6,
            "default_move_pct": 15,
            "target_mode": "fixed",
            "include_charges": "true",
            "classification": "QUALIFIED",
        },
    ).json()
    assert len(buy_res["rows"]) == 2
    for row in buy_res["rows"]:
        assert row["be_pct"] == 11.0
        assert row["roi_pct"] == 200.0
        assert row["profit_at_target"] == 20000.0
        assert row["margin"] == 10000.0  # Cost = LTP * lot without charges added
        from app.calc import estimate_roundtrip_charges
        expected_buy_chg = estimate_roundtrip_charges(10000.0, 30000.0, side="BUY")
        assert row["net_profit"] == round(20000.0 - expected_buy_chg, 2)
        assert row["net_roi_pct"] == round((20000.0 - expected_buy_chg) / 10000.0 * 100.0, 2)
        assert row["classification"] == "QUALIFIED"
        # Reverify V = P * (1 + ROI/100)
        from app.calc import value_at_target
        v = value_at_target(row["option_type"], row["strike"], row["target_used"])
        assert v == pytest.approx(row["ltp"] * (1.0 + row["roi_pct"] / 100.0), abs=1e-6)

    # SELL: mocked margin=150000, flat scenario (target=1000), include_charges=true
    async def fake_exchange(code: str):
        return "tok-verify"

    monkeypatch.setattr(main_module, "exchange_code_for_token", fake_exchange)
    complete_upstox_oauth(client, code="abc")
    monkeypatch.setattr(main_module, "is_market_open", lambda: True)

    async def fake_margins(token: str, items: list[tuple[str, int]]):
        return {k: 150000.0 for k, _ in items}

    monkeypatch.setattr(main_module, "fetch_sell_margins", fake_margins)
    sell_res = client.get(
        "/api/stocks/options",
        params={
            "side": "SELL",
            "be_min": 10,
            "roi_min": 6,
            "sell_scenario": "flat",
            "include_charges": "true",
            "classification": "QUALIFIED",
        },
    ).json()
    assert len(sell_res["rows"]) == 2
    for row in sell_res["rows"]:
        assert row["be_pct"] == 11.0
        assert row["roi_pct"] == 6.67
        assert row["profit_at_target"] == 10000.0
        assert row["margin"] == 150000.0
        from app.calc import estimate_roundtrip_charges
        expected_sell_chg = estimate_roundtrip_charges(10000.0, 0.0, side="SELL")
        assert row["net_profit"] == round(10000.0 - expected_sell_chg, 2)
        assert row["net_roi_pct"] == round((10000.0 - expected_sell_chg) / 150000.0 * 100.0, 2)
        assert row["classification"] == "QUALIFIED"
        # Reverify V = P - profit / L
        from app.calc import value_at_target
        v = value_at_target(row["option_type"], row["strike"], row["target_used"])
        assert v == pytest.approx(row["ltp"] - row["profit_at_target"] / row["lot_size"], abs=1e-6)
