from datetime import datetime, timedelta, timezone
import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import uvicorn

from helpers import TEST_ADMIN_PASS, TEST_ADMIN_USER, authenticate_client, ensure_test_env

ensure_test_env()

from app.database import Base, get_db
from app.instruments import StockContract, StockUniverse, StockUniverseEntry
from app.main import app, stock_poller
from app.market_hours import IST
from app.models import StockOptionRow


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_multiselect_symbols_and_separate_index_move_pct():
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_universe = stock_poller.universe
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=7)).isoformat()
        now_utc = datetime.now(timezone.utc)

        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        for sym, lot, strike in [("INFY", 400, 1100.0), ("TCS", 150, 4200.0), ("NIFTY", 75, 25000.0)]:
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE|{sym}",
                lot_size=lot,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", lot)]},
                strikes_by_expiry={exp: [strike]},
            )
        stock_poller.universe = u

        db = SessionLocal()
        db.add(
            StockOptionRow(
                symbol="INFY",
                expiry=exp,
                strike=1100.0,
                option_type="CE",
                ltp=20.0,
                spot_price=1000.0,
                lot_size=400,
                instrument_key="NSE_FO|INFY",
                source="upstox",
                updated_at=now_utc,
            )
        )
        db.add(
            StockOptionRow(
                symbol="TCS",
                expiry=exp,
                strike=4200.0,
                option_type="CE",
                ltp=50.0,
                spot_price=4000.0,
                lot_size=150,
                instrument_key="NSE_FO|TCS",
                source="upstox",
                updated_at=now_utc,
            )
        )
        db.add(
            StockOptionRow(
                symbol="NIFTY",
                expiry=exp,
                strike=25000.0,
                option_type="CE",
                ltp=100.0,
                spot_price=24000.0,
                lot_size=75,
                instrument_key="NSE_FO|NIFTY",
                source="upstox",
                updated_at=now_utc,
            )
        )
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)
        res = client.get(
            f"/api/stocks/options?symbol=INFY,NIFTY&expiry={exp}&default_move_pct=15&index_default_move_pct=5&classification=ALL"
        )
        assert res.status_code == 200
        rows = {r["symbol"]: r for r in res.json()["rows"]}
        assert set(rows.keys()) == {"INFY", "NIFTY"}
        assert rows["INFY"]["move_pct_used"] == 15.0
        assert rows["INFY"]["target_used"] == 1150.0
        assert rows["NIFTY"]["move_pct_used"] == 5.0
        assert rows["NIFTY"]["target_used"] == 25200.0
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_playwright_multiselect_and_advanced_panel():
    from playwright.sync_api import sync_playwright

    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_universe = stock_poller.universe

    today = datetime.now(IST).date()
    exp = (today + timedelta(days=7)).isoformat()
    u = StockUniverse(expiries=[exp], nearest_expiry=exp)
    for sym, lot, strike in [("INFY", 400, 1500.0), ("NIFTY", 75, 25000.0)]:
        u.stocks[sym] = StockUniverseEntry(
            symbol=sym,
            eq_instrument_key=f"NSE|{sym}",
            lot_size=lot,
            contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", lot)]},
            strikes_by_expiry={exp: [strike]},
        )
    stock_poller.universe = u

    config = uvicorn.Config(app, host="127.0.0.1", port=8775, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.8)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page_errors = []
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto("http://127.0.0.1:8775/login")
            page.fill('input[name="username"]', TEST_ADMIN_USER)
            page.fill('input[name="password"]', TEST_ADMIN_PASS)
            page.click('button[type="submit"]')
            page.wait_for_url("**/stocks**")
            page.wait_for_timeout(600)

            # Open multi-select, search NIFTY, Select all, then Clear
            page.click("#stock-ms-btn")
            page.fill("#stock-ms-search", "NIFTY")
            page.click("#stock-ms-select-all")
            assert page.locator("#stock-ms-btn").text_content() == "NIFTY"
            page.click("#stock-ms-clear")
            assert "All Stocks" in (page.locator("#stock-ms-btn").text_content() or "")

            # Open Advanced and verify all controls exist
            page.click("#stock-advanced-details summary")
            assert page.locator("#stock-default-move").is_visible()
            assert page.locator("#stock-index-move").is_visible()
            assert page.locator("#stock-min-ltp").is_visible()
            assert page.locator("#stock-min-oi").is_visible()
            assert page.locator("#stock-refresh-select").is_visible()
            assert float(page.input_value("#stock-default-move")) == 15.0
            assert float(page.input_value("#stock-index-move")) == 5.0
            assert page_errors == []

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
