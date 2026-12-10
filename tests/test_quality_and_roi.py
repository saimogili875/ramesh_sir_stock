"""Tests for signed BE%, suspect price protection, filters, ROI warn, HOT cap, and Playwright labels."""

from __future__ import annotations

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
            {"symbol": "RELIANCE", "expiry": "2026-12-31", "strike": 1120, "option_type": "CE", "ltp": 17.65, "spot_price": 1272.0, "lot_size": 500},
            {"symbol": "RELIANCE", "expiry": "2026-12-31", "strike": 1450, "option_type": "CE", "ltp": 35.0, "spot_price": 1272.0, "lot_size": 500},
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


def test_min_ltp_min_oi_stale_filters_and_roi_warn(client: TestClient):
    now = datetime.now(timezone.utc)
    stale_time = (now - timedelta(minutes=30)).isoformat()
    fresh_time = (now - timedelta(minutes=1)).isoformat()

    client.post(
        "/api/stocks/manual",
        json=[
            # Filtered by min_ltp=1.0
            {"symbol": "STK1", "expiry": "2026-12-31", "strike": 1500, "option_type": "CE", "ltp": 0.5, "spot_price": 1200.0, "lot_size": 500, "oi": 5000, "last_trade_time": fresh_time},
            # Filtered by min_oi=1000
            {"symbol": "STK2", "expiry": "2026-12-31", "strike": 1500, "option_type": "CE", "ltp": 20.0, "spot_price": 1200.0, "lot_size": 500, "oi": 200, "last_trade_time": fresh_time},
            # Filtered by stale_minutes=15
            {"symbol": "STK3", "expiry": "2026-12-31", "strike": 1500, "option_type": "CE", "ltp": 20.0, "spot_price": 1200.0, "lot_size": 500, "oi": 5000, "last_trade_time": stale_time},
            # Passes all + ROI > 300% -> roi_warn=True
            {"symbol": "STK4", "expiry": "2026-12-31", "strike": 1350, "option_type": "CE", "ltp": 10.0, "spot_price": 1200.0, "lot_size": 500, "oi": 5000, "last_trade_time": fresh_time},
        ],
    )

    res = client.get(
        "/api/stocks/options",
        params={"classification": "ALL", "min_ltp": 1.0, "min_oi": 1000, "stale_minutes": 15, "default_move_pct": 25},
    ).json()
    assert [r["symbol"] for r in res["rows"]] == ["STK4"]
    assert res["rows"][0]["roi_warn"] is True
    assert res["rows"][0]["roi_pct"] > 300.0


def test_hot_tier_capped_at_hot_max_stocks(client: TestClient, monkeypatch):
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, hot_max_stocks=3))
    rows = [
        {"symbol": f"SYM{i:02d}", "expiry": "2026-12-31", "strike": 1150, "option_type": "CE", "ltp": 20.0 + i, "spot_price": 1000.0, "lot_size": 100}
        for i in range(6)
    ]
    client.post("/api/stocks/manual", json=rows)
    res = client.get("/api/stocks/options", params={"classification": "ALL", "default_move_pct": 25}).json()
    assert res["counts"]["QUALIFIED"] == 6
    assert len(stock_poller.qualified_symbols) == 3
    assert res["hot_count"] <= 3


def test_buy_regression_and_est_charges(client: TestClient):
    client.post(
        "/api/stocks/manual",
        json={"symbol": "RELIANCE", "expiry": "2026-12-31", "strike": 1400, "option_type": "CE", "ltp": 45.0, "spot_price": 1280.0, "lot_size": 500},
    )
    base = client.get("/api/stocks/options", params={"symbol": "RELIANCE", "target_price": 1600, "classification": "ALL"}).json()
    row = base["rows"][0]
    assert row["margin"] == 22500.0
    assert row["roi_pct"] == pytest.approx((200 - 45) / 45 * 100, abs=0.05)

    with_chg = client.get(
        "/api/stocks/options",
        params={"symbol": "RELIANCE", "target_price": 1600, "classification": "ALL", "include_charges": "true"},
    ).json()
    assert with_chg["rows"][0]["est_charges"] == 42.5
    assert with_chg["rows"][0]["total_cost_with_charges"] == 22542.5
    assert with_chg["rows"][0]["margin_source"] == "estimate"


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

            assert "F&O Stocks" in page.locator(".brand-title").text_content()
            assert "ROI % @ target" in page.locator("#stock-th-roi").text_content()
            assert "Cost (premium x lot)" in page.locator("#stock-th-margin").text_content()

            browser.close()
            assert page_errors == []
            assert console_errors == []
    finally:
        stock_poller.effective_hot_poll = 1.0
        server.should_exit = True
        thread.join(timeout=3)
        app.dependency_overrides.clear()
