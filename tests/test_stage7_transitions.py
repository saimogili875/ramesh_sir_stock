from datetime import datetime, timedelta, timezone
import threading
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import uvicorn

from helpers import TEST_ADMIN_PASS, TEST_ADMIN_USER, ensure_test_env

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


def test_playwright_transitions_skeleton_and_reduced_motion():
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
    u.stocks["INFY"] = StockUniverseEntry(
        symbol="INFY",
        eq_instrument_key="NSE_EQ|INFY",
        lot_size=400,
        contracts_by_expiry={exp: [StockContract("INFY", exp, 1100.0, "CE", "NSE_FO|INFY", 400)]},
        strikes_by_expiry={exp: [1100.0]},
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
            updated_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    db.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=8777, log_level="error")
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

            page.goto("http://127.0.0.1:8777/login")
            page.fill('input[name="username"]', TEST_ADMIN_USER)
            page.fill('input[name="password"]', TEST_ADMIN_PASS)
            page.click('button[type="submit"]')
            page.wait_for_url("**/stocks**")
            page.wait_for_timeout(600)

            has_fade = page.evaluate(
                'document.getElementById("stock-tbody").classList.contains("tbody-fade")'
            )
            assert has_fade is True

            # Verify prefers-reduced-motion disables transition
            page.emulate_media(reduced_motion="reduce")
            tr_dur = page.evaluate(
                'getComputedStyle(document.getElementById("stock-tbody")).transitionDuration'
            )
            assert tr_dur in ("0s", "0ms")

            assert page_errors == []
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
