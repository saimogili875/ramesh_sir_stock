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

import app.main as main_module
from app.database import Base, get_db
from app.instruments import StockContract, StockUniverse, StockUniverseEntry
from app.main import app, stock_poller
from app.market_hours import IST
from app.models import HistoricalOptionBar, StockOptionRow


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_server_sort_across_pages_negative_be_and_missing_last():
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_uni = stock_poller.universe
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=10)).isoformat()
        now_utc = datetime.now(timezone.utc)

        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        specs = [
            # NEG_LOW: ITM CE spot=1000, strike=800, ltp=205 -> BE=1005 -> BE% = +0.5%; let's make negative BE%:
            # spot=1000, strike=800, ltp=150? Wait: 150 < intrinsic 200 -> suspect.
            # For PE: BE = K - P. If K=1200, spot=1000, intrinsic=200, ltp=210 -> BE=990 -> BE% = (1000-990)/1000 = +1%.
            # Negative BE% for CE: K=900, spot=1000, intrinsic=100, ltp=105 -> BE=1005 (+0.5%).
            # Wait: BE_move_pct CE = (be - spot)/spot*100. For it to be negative, be < spot -> impossible if ltp >= intrinsic!
            # For PE: BE = K - P, be_move_pct = (spot - be)/spot*100 = (spot - K + P)/spot*100 -> negative when K - P > spot!
            # e.g. PE spot=1000, K=1100, intrinsic=100, ltp=110 -> BE=990 -> BE% = +1%. Wait: if K=1050, spot=1000, intrinsic=50, ltp=55 -> BE=995 -> +0.5%.
            # Wait: if ltp >= intrinsic: for CE, K+P >= K + max(S-K,0) >= S, so BE >= S -> BE% >= 0.
            # Negative BE% happens on ITM when ltp is slightly < intrinsic (or within 0.98 tolerance: 198 vs 200) OR in DB?
            # Actually: spot=1000, K=1200 PE, intrinsic=200, ltp=198 (>= 0.98*200=196 -> OK!) -> BE=1002 -> BE% = (1000-1002)/1000 = -0.20%!
            # And for CE: spot=1000, K=800 CE, intrinsic=200, ltp=197 (>=196 -> OK!) -> BE=997 -> BE% = -0.30%!
            ("ZZZ", 100, 800.0, "CE", 197.0, 1000.0),   # BE% = -0.30%
            ("AAA", 500, 1090.0, "CE", 20.0, 1000.0),   # BE% = +11.0%, ROI=200%, margin=10000
            ("MMM", 200, 1050.0, "CE", 25.0, 1000.0),   # BE% = +7.5%, ROI=300%, margin=5000
            ("NOD", 100, 1000.0, "CE", None, 1000.0),   # Missing values -> always last
        ]
        for sym, lot, strike, opt, ltp, spot in specs:
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE_EQ|{sym}",
                lot_size=lot,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, opt, f"NSE_FO|{sym}", lot)]},
                strikes_by_expiry={exp: [strike]},
            )
        stock_poller.universe = u

        db = SessionLocal()
        for sym, lot, strike, opt, ltp, spot in specs:
            db.add(StockOptionRow(
                symbol=sym, expiry=exp, strike=strike, option_type=opt,
                ltp=ltp, spot_price=spot, lot_size=lot, oi=1000, volume=1000,
                instrument_key=f"NSE_FO|{sym}", source="upstox", updated_at=now_utc,
            ))
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)

        # BE % asc across all rows with page_size=2: page 1 must have ZZZ (-0.30%), MMM (+7.5%); page 2 has AAA (+11.0%), NOD (None last)
        p1_asc = client.get(f"/api/stocks/options?expiry={exp}&sort=be_pct_asc&include_charges=true&classification=ALL&page=1&page_size=2").json()
        p2_asc = client.get(f"/api/stocks/options?expiry={exp}&sort=be_pct_asc&include_charges=true&classification=ALL&page=2&page_size=2").json()
        assert [r["symbol"] for r in p1_asc["rows"]] == ["ZZZ", "MMM"]
        assert [r["symbol"] for r in p2_asc["rows"]] == ["AAA", "NOD"]

        # BE % desc: AAA (+11.0%), MMM (+7.5%), ZZZ (-0.30%), NOD (None last!)
        desc = client.get(f"/api/stocks/options?expiry={exp}&sort=be_pct_desc&include_charges=true&classification=ALL").json()
        assert [r["symbol"] for r in desc["rows"]] == ["AAA", "MMM", "ZZZ", "NOD"]

        # ROI % desc: MMM (300%), AAA (200%), ZZZ (negative), NOD (None last)
        roi_d = client.get(f"/api/stocks/options?expiry={exp}&sort=roi_pct_desc&include_charges=true&classification=ALL").json()
        assert [r["symbol"] for r in roi_d["rows"]] == ["MMM", "AAA", "ZZZ", "NOD"]

        # ROI % asc: ZZZ (negative), AAA (200%), MMM (300%), NOD (None last)
        roi_a = client.get(f"/api/stocks/options?expiry={exp}&sort=roi_pct_asc&include_charges=true&classification=ALL").json()
        assert [r["symbol"] for r in roi_a["rows"]] == ["ZZZ", "AAA", "MMM", "NOD"]

        # Margin / Cost asc: MMM (5000), AAA (10000), ZZZ (19700), NOD (None last)
        m_asc = client.get(f"/api/stocks/options?expiry={exp}&sort=margin_asc&include_charges=true&classification=ALL").json()
        assert [r["symbol"] for r in m_asc["rows"]] == ["MMM", "AAA", "ZZZ", "NOD"]

        # Net Profit desc: AAA (19900+), ZZZ (15200+), MMM (14900+), NOD (None last)
        np_desc = client.get(f"/api/stocks/options?expiry={exp}&sort=net_profit_desc&include_charges=true&classification=ALL").json()
        assert [r["symbol"] for r in np_desc["rows"]] == ["AAA", "ZZZ", "MMM", "NOD"]

        # Stock A to Z
        sym_a = client.get(f"/api/stocks/options?expiry={exp}&sort=symbol_asc&include_charges=true&classification=ALL").json()
        assert [r["symbol"] for r in sym_a["rows"]] == ["AAA", "MMM", "NOD", "ZZZ"]
    finally:
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()


def test_historical_and_live_sort_identical_with_filters(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_uni = stock_poller.universe
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=10)).isoformat()
        trade_date = (today - timedelta(days=1)).isoformat()
        now_utc = datetime.now(timezone.utc)

        u = StockUniverse(expiries=[exp], nearest_expiry=exp)
        for sym, lot, strike in [("AAA", 500, 1090.0), ("BBB", 200, 1070.0)]:
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE_EQ|{sym}",
                lot_size=lot,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", lot)]},
                strikes_by_expiry={exp: [strike]},
            )
        stock_poller.universe = u

        db = SessionLocal()
        db.add(StockOptionRow(symbol="AAA", expiry=exp, strike=1090.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, instrument_key="NSE_FO|AAA", source="upstox", updated_at=now_utc))
        db.add(StockOptionRow(symbol="BBB", expiry=exp, strike=1070.0, option_type="CE", ltp=25.0, spot_price=1000.0, lot_size=200, oi=1000, volume=1000, instrument_key="NSE_FO|BBB", source="upstox", updated_at=now_utc))
        db.add(HistoricalOptionBar(symbol="AAA", expiry=exp, strike=1090.0, option_type="CE", trade_date=trade_date, stock_close=1000.0, option_close=20.0, volume=1000, instrument_key="NSE_FO|AAA", fetched_at=now_utc))
        db.add(HistoricalOptionBar(symbol="BBB", expiry=exp, strike=1070.0, option_type="CE", trade_date=trade_date, stock_close=1000.0, option_close=25.0, volume=1000, instrument_key="NSE_FO|BBB", fetched_at=now_utc))
        db.commit()
        db.close()

        monkeypatch.setattr(main_module, "fetch_historical_for_symbol", lambda *a, **kw: _async_pair((0, None)))
        monkeypatch.setattr(main_module, "get_token_status", lambda db: {"token": None, "connected": False, "needs_relogin": False, "analytics_invalid": False, "mode": "none"})

        client = TestClient(app)
        authenticate_client(client)

        for sort_opt in ("be_pct_asc", "be_pct_desc", "roi_pct_desc", "net_roi_pct_desc", "net_profit_desc", "margin_asc", "symbol_asc"):
            live = client.get(f"/api/stocks/options?expiry={exp}&option_type=CE&side=BUY&classification=QUALIFIED&include_charges=true&sort={sort_opt}").json()
            hist = client.get(f"/api/stocks/options?expiry={exp}&data_date={trade_date}&option_type=CE&side=BUY&classification=QUALIFIED&include_charges=true&sort={sort_opt}").json()
            assert [r["symbol"] for r in live["rows"]] == [r["symbol"] for r in hist["rows"]]
    finally:
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()


async def _async_pair(val):
    return val


def test_playwright_visible_sort_dropdown_clickable_headers_and_persistence():
    from playwright.sync_api import sync_playwright

    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_uni = stock_poller.universe

    today = datetime.now(IST).date()
    exp = (today + timedelta(days=10)).isoformat()
    u = StockUniverse(expiries=[exp], nearest_expiry=exp)
    for sym, strike, ltp in [("AAA", 1090.0, 20.0), ("BBB", 1080.0, 30.0)]:
        u.stocks[sym] = StockUniverseEntry(
            symbol=sym, eq_instrument_key=f"NSE_EQ|{sym}", lot_size=500,
            contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", 500)]},
            strikes_by_expiry={exp: [strike]},
        )
    stock_poller.universe = u

    db = SessionLocal()
    now_utc = datetime.now(timezone.utc)
    db.add(StockOptionRow(symbol="AAA", expiry=exp, strike=1090.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, instrument_key="NSE_FO|AAA", source="upstox", updated_at=now_utc))
    db.add(StockOptionRow(symbol="BBB", expiry=exp, strike=1080.0, option_type="CE", ltp=30.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, instrument_key="NSE_FO|BBB", source="upstox", updated_at=now_utc))
    db.commit()
    db.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=8779, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.8)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto("http://127.0.0.1:8779/login")
            page.fill('input[name="username"]', TEST_ADMIN_USER)
            page.fill('input[name="password"]', TEST_ADMIN_PASS)
            page.click('button[type="submit"]')
            page.wait_for_url("**/stocks**")
            page.wait_for_timeout(700)

            assert page.locator("#stock-sort-select").is_visible()

            # Click BE % header -> asc (▲), dropdown synced to be_pct_asc
            page.click("#stock-th-be")
            page.wait_for_timeout(500)
            assert "▲" in (page.locator("#stock-th-be").text_content() or "")
            assert page.input_value("#stock-sort-select") == "be_pct_asc"

            # Click BE % header again -> desc (▼), dropdown synced to be_pct_desc
            page.click("#stock-th-be")
            page.wait_for_timeout(500)
            assert "▼" in (page.locator("#stock-th-be").text_content() or "")
            assert page.input_value("#stock-sort-select") == "be_pct_desc"

            # Reload and confirm sort & arrow persisted
            page.reload()
            page.wait_for_timeout(700)
            assert page.input_value("#stock-sort-select") == "be_pct_desc"
            assert "▼" in (page.locator("#stock-th-be").text_content() or "")

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()
