from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.main as main_module
from app.calc import estimate_roundtrip_charges
from app.chatbot import _get_dashboard_summary
from app.database import Base, get_db
from app.instruments import StockContract, StockUniverse, StockUniverseEntry
from app.investments import serialize_investments_payload
from app.main import app, stock_poller
from app.market_hours import IST
from app.models import HistoricalOptionBar, Investment, InvestmentSnapshot, StockOptionRow


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_bug1_charges_buy_and_sell():
    # 1 lot = 400
    # buy at 20 (8000), sell at 30 (12000): total Rs 73.85
    chg_buy = estimate_roundtrip_charges(8000.0, 12000.0, side="BUY")
    assert chg_buy == 73.85

    # sell at 20 (8000), expires worthless (0): total Rs 38.96
    chg_sell = estimate_roundtrip_charges(8000.0, 0.0, side="SELL")
    assert chg_sell == 38.96


def test_bugs2_to_5_historical_screen(monkeypatch):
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
        for sym, lot, strike in [("AAA", 500, 900.0), ("BBB", 500, 1060.0), ("CCC", 500, 1080.0)]:
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE_EQ|{sym}",
                lot_size=lot,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, "CE", f"NSE_FO|{sym}", lot)]},
                strikes_by_expiry={exp: [strike]},
            )
        stock_poller.universe = u

        db = SessionLocal()
        # Bug 2: AAA spot=1000, strike=900 CE -> intrinsic=100, option_close=10 -> SUSPECT -> NO DATA
        db.add(HistoricalOptionBar(symbol="AAA", expiry=exp, strike=900.0, option_type="CE", trade_date=trade_date, stock_close=1000.0, option_close=10.0, volume=100, instrument_key="NSE_FO|AAA", fetched_at=now_utc))
        # Bug 3: BBB spot=1000, strike=1060 CE, option_close=10 -> BUY target=1150, V=90, ROI=800% (>300% -> roi_warn=True, excluded from Best ROI)
        db.add(HistoricalOptionBar(symbol="BBB", expiry=exp, strike=1060.0, option_type="CE", trade_date=trade_date, stock_close=1000.0, option_close=10.0, volume=100, instrument_key="NSE_FO|BBB", fetched_at=now_utc))
        # CCC: normal row spot=1000, strike=1080 CE, option_close=30 -> ROI=133.33% (<=300% -> wins Best ROI)
        db.add(HistoricalOptionBar(symbol="CCC", expiry=exp, strike=1080.0, option_type="CE", trade_date=trade_date, stock_close=1000.0, option_close=30.0, volume=100, instrument_key="NSE_FO|CCC", fetched_at=now_utc))
        db.commit()
        db.close()

        monkeypatch.setattr(main_module, "fetch_historical_for_symbol", lambda *a, **kw: _async_pair((0, None)))
        monkeypatch.setattr(
            main_module,
            "get_token_status",
            lambda db: {"token": None, "connected": False, "needs_relogin": False, "analytics_invalid": False, "mode": "none"},
        )

        client = TestClient(app)
        authenticate_client(client)

        # Bug 2 & 3:
        res = client.get(f"/api/stocks/options?expiry={exp}&data_date={trade_date}&side=BUY&classification=ALL").json()
        rows = {r["symbol"]: r for r in res["rows"]}
        assert rows["AAA"]["price_quality"] == "SUSPECT"
        assert rows["AAA"]["classification"] == "NO DATA"
        assert rows["BBB"]["roi_warn"] is True
        assert res["best_roi_label"] == "CCC 1080 CE"

        # Bug 4: spot_price and target_price must NOT apply when several stocks are selected
        res_multi = client.get(
            f"/api/stocks/options?symbol=BBB,CCC&expiry={exp}&data_date={trade_date}&spot_price=2000&target_price=2500&side=BUY&classification=ALL"
        ).json()
        assert res_multi["target_price"] is None
        for r in res_multi["rows"]:
            assert r["spot_price"] == 1000.0
            assert r["target_used"] == 1150.0

        # Bug 5: SELL + adverse + beyond_be must match live screen (uses beyond_be_target)
        res_hist = client.get(
            f"/api/stocks/options?symbol=CCC&expiry={exp}&data_date={trade_date}&side=SELL&sell_scenario=adverse&target_mode=beyond_be&extra_move_pct=5&classification=ALL"
        ).json()
        # CCC: spot=1000, K=1080, P=30 -> BE=1110 -> beyond_be(+5% of 1000) = 1160.0
        assert res_hist["rows"][0]["target_used"] == 1160.0
    finally:
        stock_poller.universe = orig_uni
        app.dependency_overrides.clear()


async def _async_pair(val):
    return val


def test_bug6_expired_investment_uses_expiry_day_intrinsic_or_no_data():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        today = date(2027, 1, 1)
        exp = "2026-12-31"
        # Inv 1: CE strike 1000, entry 20, lots 1, lot_size 100. Expiry close = 1050 -> intrinsic = 50 -> PnL = (50-20)*100 = 3000
        inv1 = Investment(
            symbol="INFY", expiry=exp, strike=1000.0, option_type="CE", side="BUY",
            entry_date="2026-12-20", entry_price=20.0, lots=1, lot_size=100, status="EXPIRED",
        )
        # Inv 2: PE strike 1000, entry 20, lots 1, lot_size 100. Missing expiry-day stock close -> PnL must be None
        inv2 = Investment(
            symbol="TCS", expiry=exp, strike=1000.0, option_type="PE", side="BUY",
            entry_date="2026-12-20", entry_price=20.0, lots=1, lot_size=100, status="EXPIRED",
        )
        db.add_all([inv1, inv2])
        db.flush()
        # Saved snapshot on 2026-12-30 had stale option_price=25, and 2026-12-31 has stock_price=1050
        db.add(InvestmentSnapshot(investment_id=inv1.id, date="2026-12-30", stock_price=1010.0, option_price=25.0, pnl=500.0, pnl_pct=25.0))
        db.add(InvestmentSnapshot(investment_id=inv1.id, date=exp, stock_price=1050.0, option_price=25.0, pnl=500.0, pnl_pct=25.0))
        # Inv 2 only has 2026-12-30 snapshot (no expiry-day close)
        db.add(InvestmentSnapshot(investment_id=inv2.id, date="2026-12-30", stock_price=990.0, option_price=25.0, pnl=500.0, pnl_pct=25.0))
        db.commit()

        payload = serialize_investments_payload(db, now_ist=datetime(2027, 1, 1, 12, 0, tzinfo=IST))
        by_sym = {it["symbol"]: it for it in payload["investments"]}
        assert by_sym["INFY"]["current_price"] == 50.0
        assert by_sym["INFY"]["current_pnl"] == 3000.0
        assert by_sym["TCS"]["current_price"] is None
        assert by_sym["TCS"]["current_pnl"] is None
    finally:
        db.close()


def test_bug7_chatbot_excludes_old_and_roi_warn_from_best():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=7)).isoformat()
        now_utc = datetime.now(timezone.utc)
        old_utc = now_utc - timedelta(days=5)

        # OLD row: high ROI (200%)
        db.add(StockOptionRow(symbol="OLD", expiry=exp, strike=1090.0, option_type="CE", ltp=20.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, source="upstox", updated_at=old_utc))
        # LOTTO row: fresh, ROI > 300% (800%)
        db.add(StockOptionRow(symbol="LOTTO", expiry=exp, strike=1060.0, option_type="CE", ltp=10.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, source="upstox", updated_at=now_utc))
        # GOOD row: fresh, ROI <= 300% (133%)
        db.add(StockOptionRow(symbol="GOOD", expiry=exp, strike=1080.0, option_type="CE", ltp=30.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000, source="upstox", updated_at=now_utc))
        db.commit()

        summary = _get_dashboard_summary(db, side="BUY")
        assert summary["qualified_count"] == 1
        assert summary["best_roi_label"] == "GOOD 1080 CE"
        assert summary["best_net_profit_label"] == "GOOD 1080 CE"
    finally:
        db.close()
