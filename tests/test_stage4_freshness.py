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


def test_is_old_flag_and_missing_values_never_guessed():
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
        old_utc = now_utc - timedelta(minutes=30)

        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        u.stocks["INFY"] = StockUniverseEntry(
            symbol="INFY",
            eq_instrument_key="NSE_EQ|INFY",
            lot_size=400,
            contracts_by_expiry={
                exp: [
                    StockContract("INFY", exp, 1500.0, "CE", "NSE_FO|INFY_1", 400),
                    StockContract("INFY", exp, 1600.0, "CE", "NSE_FO|INFY_2", 400),
                ]
            },
            strikes_by_expiry={exp: [1500.0, 1600.0]},
        )
        stock_poller.universe = u

        db = SessionLocal()
        db.add(
            StockOptionRow(
                symbol="INFY",
                expiry=exp,
                strike=1500.0,
                option_type="CE",
                ltp=25.0,
                spot_price=1400.0,
                lot_size=400,
                instrument_key="NSE_FO|INFY_1",
                source="upstox",
                updated_at=now_utc,
            )
        )
        db.add(
            StockOptionRow(
                symbol="INFY",
                expiry=exp,
                strike=1600.0,
                option_type="CE",
                ltp=None,  # missing price
                spot_price=1400.0,
                lot_size=400,
                instrument_key="NSE_FO|INFY_2",
                source="upstox",
                updated_at=old_utc,
            )
        )
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)
        res = client.get(f"/api/stocks/options?expiry={exp}&classification=ALL&stale_minutes=15")
        assert res.status_code == 200
        rows = {r["strike"]: r for r in res.json()["rows"]}

        assert rows[1500.0]["is_old"] is False
        assert rows[1500.0]["price_age_seconds"] is not None
        assert rows[1500.0]["price_age_seconds"] < 30

        assert rows[1600.0]["is_old"] is True
        assert rows[1600.0]["ltp"] is None
        assert rows[1600.0]["roi_pct"] is None
        assert rows[1600.0]["break_even"] is None
        assert rows[1600.0]["margin"] is None
        assert rows[1600.0]["classification"] == "NO DATA"
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_playwright_freshness_time_no_data_and_filter_persistence():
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
    old_utc = datetime.now(timezone.utc) - timedelta(hours=2)

    u = StockUniverse(expiries=[exp], nearest_expiry=exp)
    u.stocks["TCS"] = StockUniverseEntry(
        symbol="TCS",
        eq_instrument_key="NSE_EQ|TCS",
        lot_size=150,
        contracts_by_expiry={exp: [StockContract("TCS", exp, 4000.0, "PE", "NSE_FO|TCS_PE", 150)]},
        strikes_by_expiry={exp: [4000.0]},
    )
    stock_poller.universe = u

    db = SessionLocal()
    db.add(
        StockOptionRow(
            symbol="TCS",
            expiry=exp,
            strike=4000.0,
            option_type="PE",
            ltp=None,
            spot_price=4200.0,
            lot_size=150,
            instrument_key="NSE_FO|TCS_PE",
            source="upstox",
            updated_at=old_utc,
        )
    )
    db.commit()
    db.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=8774, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.8)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto("http://127.0.0.1:8774/login")
            page.fill('input[name="username"]', TEST_ADMIN_USER)
            page.fill('input[name="password"]', TEST_ADMIN_PASS)
            page.click('button[type="submit"]')
            page.wait_for_url("**/stocks**")
            page.wait_for_timeout(600)

            # Change filters: PE + BE Min 12, trigger Shortlist
            page.click('#stock-type-toggle button[data-type="PE"]')
            page.fill("#stock-be-min", "12")
            page.click("#stock-apply-btn")
            page.wait_for_timeout(500)

            # Reload page and verify filters persisted
            page.reload()
            page.wait_for_timeout(700)
            assert page.input_value("#stock-be-min") == "12"
            assert "active" in (page.get_attribute('#stock-type-toggle button[data-type="PE"]', "class") or "")

            # Show all classes to inspect the NO DATA / Old row
            page.evaluate('document.getElementById("stock-show-all-btn").click()')
            page.wait_for_timeout(600)
            row_text = page.inner_text("#stock-tbody")
            assert "Old" in row_text
            assert "IST" in row_text
            assert "No data" in row_text

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
