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
from app.market_hours import IST, is_price_old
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


def test_qualified_sort_fresh_volume_oi_and_old_downgraded_excluded_from_cards():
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
        old_utc = now_utc - timedelta(days=5)

        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        for sym, lot, strike in [("AAA", 100, 1080.0), ("BBB", 100, 1090.0), ("OLD", 100, 1080.0)]:
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE_EQ|{sym}",
                lot_size=lot,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", lot)]},
                strikes_by_expiry={exp: [strike]},
            )
        stock_poller.universe = u

        db = SessionLocal()
        # AAA: fresh, lower ROI (100% -> strike 1080, ltp 35 -> V=70, ROI=100%), HIGH volume=5000, oi=10000
        db.add(StockOptionRow(symbol="AAA", expiry=exp, strike=1080.0, option_type="CE", ltp=35.0, spot_price=1000.0, lot_size=100, oi=10000, volume=5000, instrument_key="NSE_FO|AAA", source="upstox", updated_at=now_utc))
        # BBB: fresh, higher ROI (200% -> strike 1090, ltp 20 -> V=60, ROI=200%), LOW volume=100, oi=500
        db.add(StockOptionRow(symbol="BBB", expiry=exp, strike=1090.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=100, oi=500, volume=100, instrument_key="NSE_FO|BBB", source="upstox", updated_at=now_utc))
        # OLD: 2h old, huge ROI (250% -> strike 1080, ltp 20 -> V=70, ROI=250%), must be PARTIAL and excluded from cards
        db.add(StockOptionRow(symbol="OLD", expiry=exp, strike=1080.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=100, oi=99999, volume=99999, instrument_key="NSE_FO|OLD", source="upstox", updated_at=old_utc))
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)
        res = client.get(f"/api/stocks/options?expiry={exp}&side=BUY&be_min=10&roi_min=6&include_charges=true&classification=ALL")
        assert res.status_code == 200
        data = res.json()
        rows = {r["symbol"]: r for r in data["rows"]}

        assert rows["AAA"]["classification"] == "QUALIFIED"
        assert rows["BBB"]["classification"] == "QUALIFIED"
        assert rows["OLD"]["is_old"] is True
        assert rows["OLD"]["classification"] == "PARTIAL"

        # Default sort: QUALIFIED fresh by volume/OI desc -> AAA before BBB, OLD last (PARTIAL)
        assert [r["symbol"] for r in data["rows"]] == ["AAA", "BBB", "OLD"]
        # Cards must exclude OLD (250%) and pick BBB (200%)
        assert data["best_roi_label"] == "BBB 1090 CE"
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_unrealistic_target_becomes_partial_and_excluded_from_cards():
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
        for sym, strike in [("LOTTO", 1090.0), ("NORMAL", 1080.0)]:
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE_EQ|{sym}",
                lot_size=500,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", 500)]},
                strikes_by_expiry={exp: [strike]},
            )
        stock_poller.universe = u

        db = SessionLocal()
        # LOTTO: spot=1000, K=1090, ltp=10 -> target=1150, V=60, ROI=500% (>300% -> roi_warn=True -> PARTIAL)
        db.add(StockOptionRow(symbol="LOTTO", expiry=exp, strike=1090.0, option_type="CE", ltp=10.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, instrument_key="NSE_FO|LOTTO", source="upstox", updated_at=now_utc))
        # NORMAL: spot=1000, K=1080, ltp=30 -> target=1150, V=70, ROI=133.33% (<=300% -> QUALIFIED)
        db.add(StockOptionRow(symbol="NORMAL", expiry=exp, strike=1080.0, option_type="CE", ltp=30.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, instrument_key="NSE_FO|NORMAL", source="upstox", updated_at=now_utc))
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)
        res = client.get(f"/api/stocks/options?expiry={exp}&side=BUY&be_min=10&roi_min=6&include_charges=true&classification=ALL")
        assert res.status_code == 200
        data = res.json()
        rows = {r["symbol"]: r for r in data["rows"]}

        assert rows["LOTTO"]["roi_warn"] is True
        assert rows["LOTTO"]["classification"] == "PARTIAL"
        assert rows["NORMAL"]["roi_warn"] is False
        assert rows["NORMAL"]["classification"] == "QUALIFIED"
        assert data["best_roi_label"] == "NORMAL 1080 CE"
        assert data["best_net_profit_label"] == "NORMAL 1080 CE"
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_loss_if_expires_worthless_buy_includes_entry_charges():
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
        u.stocks["INFY"] = StockUniverseEntry(
            symbol="INFY",
            eq_instrument_key="NSE_EQ|INFY",
            lot_size=500,
            contracts_by_expiry={exp: [StockContract("INFY", exp, 1090.0, "CE", "NSE_FO|INFY", 500)]},
            strikes_by_expiry={exp: [1090.0]},
        )
        stock_poller.universe = u

        db = SessionLocal()
        db.add(StockOptionRow(symbol="INFY", expiry=exp, strike=1090.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=500, instrument_key="NSE_FO|INFY", source="upstox", updated_at=now_utc))
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)
        res = client.get(f"/api/stocks/options?expiry={exp}&side=BUY&classification=ALL")
        assert res.status_code == 200
        row = res.json()["rows"][0]
        # cost = 20 * 500 = 10000; entry charges = 20 + 0.1% * 10000 = 30 -> loss = 10030.0
        assert row["loss_if_worthless"] == 10030.0
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_playwright_visible_min_oi_min_ltp_and_loss_if_worthless():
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
        lot_size=500,
        contracts_by_expiry={exp: [StockContract("INFY", exp, 1090.0, "CE", "NSE_FO|INFY", 500)]},
        strikes_by_expiry={exp: [1090.0]},
    )
    stock_poller.universe = u

    db = SessionLocal()
    db.add(StockOptionRow(symbol="INFY", expiry=exp, strike=1090.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=500, oi=1000, volume=500, instrument_key="NSE_FO|INFY", source="upstox", updated_at=datetime.now(timezone.utc)))
    db.commit()
    db.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=8778, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.8)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto("http://127.0.0.1:8778/login")
            page.fill('input[name="username"]', TEST_ADMIN_USER)
            page.fill('input[name="password"]', TEST_ADMIN_PASS)
            page.click('button[type="submit"]')
            page.wait_for_url("**/stocks**")
            page.wait_for_timeout(700)

            # Min LTP and Min OI must be visible without opening Advanced
            assert page.locator("#stock-min-ltp").is_visible()
            assert page.locator("#stock-min-oi").is_visible()
            assert float(page.input_value("#stock-min-ltp")) == 1.0
            assert float(page.input_value("#stock-min-oi")) == 0.0

            tbody_text = page.inner_text("#stock-tbody")
            assert "Loss if expires worthless:" in tbody_text

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_is_price_old_evening_weekend_holiday_and_market_hours():
    # 1. Evening (Mon 28 Dec 2026 20:00 IST, market closed): today's session is NOT old, Thu 24 Dec IS old
    evening = datetime(2026, 12, 28, 20, 0, tzinfo=IST)
    assert is_price_old(datetime(2026, 12, 28, 15, 20, tzinfo=IST), now=evening, stale_minutes=15) is False
    assert is_price_old(datetime(2026, 12, 24, 15, 20, tzinfo=IST), now=evening, stale_minutes=15) is True

    # 2. Weekend (Sun 27 Dec 2026 12:00 IST; Fri 25 Dec was Christmas, so last session is Thu 24 Dec)
    weekend = datetime(2026, 12, 27, 12, 0, tzinfo=IST)
    assert is_price_old(datetime(2026, 12, 24, 15, 25, tzinfo=IST), now=weekend, stale_minutes=15) is False
    assert is_price_old(datetime(2026, 12, 23, 15, 25, tzinfo=IST), now=weekend, stale_minutes=15) is True

    # 3. Holiday (Fri 25 Dec 2026 14:00 IST Christmas; last session is Thu 24 Dec)
    holiday = datetime(2026, 12, 25, 14, 0, tzinfo=IST)
    assert is_price_old(datetime(2026, 12, 24, 15, 10, tzinfo=IST), now=holiday, stale_minutes=15) is False
    assert is_price_old(datetime(2026, 12, 23, 15, 10, tzinfo=IST), now=holiday, stale_minutes=15) is True

    # 4. During market hours (Mon 28 Dec 2026 11:00 IST): 15-minute rule applies
    market_open_dt = datetime(2026, 12, 28, 11, 0, tzinfo=IST)
    assert is_price_old(datetime(2026, 12, 28, 10, 55, tzinfo=IST), now=market_open_dt, stale_minutes=15) is False
    assert is_price_old(datetime(2026, 12, 28, 10, 40, tzinfo=IST), now=market_open_dt, stale_minutes=15) is True
