from datetime import datetime as _dt, timedelta as _td
from zoneinfo import ZoneInfo as _ZI
_TODAY_IST = _dt.now(_ZI("Asia/Kolkata")).date()
FUTURE_EXP = (_TODAY_IST + _td(days=20)).isoformat()
FUTURE_EXP_2 = (_TODAY_IST + _td(days=48)).isoformat()
PAST_TD = (_TODAY_IST - _td(days=1) if _TODAY_IST.weekday() not in (0, 6) else _TODAY_IST - _td(days=3)).isoformat()
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

import app.historical_stocks as hist_mod
import app.main as main_module
from app.database import Base, get_db
from app.historical_stocks import list_past_trading_dates, save_sell_margin_snapshot
from app.instruments import StockContract, StockUniverse, StockUniverseEntry
from app.main import app, hist_job, stock_poller
from app.market_hours import IST
from app.models import HistoricalOptionBar


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def _setup_universe():
    u = StockUniverse(
        expiries=[FUTURE_EXP],
        nearest_expiry=FUTURE_EXP,
    )
    u.stocks["INFY"] = StockUniverseEntry(
        symbol="INFY",
        eq_instrument_key="NSE_EQ|INE009A01021",
        lot_size=400,
        contracts_by_expiry={
            FUTURE_EXP: [
                StockContract("INFY", FUTURE_EXP, 1120.0, "CE", "NSE_FO|INFY_CE", 400),
                StockContract("INFY", FUTURE_EXP, 880.0, "PE", "NSE_FO|INFY_PE", 400),
                StockContract("INFY", FUTURE_EXP, 1200.0, "CE", "NSE_FO|INFY_ZERO", 400),
            ]
        },
        strikes_by_expiry={FUTURE_EXP: [880.0, 1120.0, 1200.0]},
    )
    return u


def test_list_past_trading_dates_skips_weekends_and_holidays():
    # 2026-12-25 is Christmas (NSE holiday); 2026-12-26/27 are weekend.
    now = datetime(2026, 12, 25, 16, 0, tzinfo=IST)
    dates = list_past_trading_dates(expiry=FUTURE_EXP, days_back=5, now_ist=now)
    assert "2026-12-25" not in dates
    assert "2026-12-24" in dates
    for d in dates:
        dt = datetime.fromisoformat(d)
        assert dt.weekday() < 5


def test_historical_ce_pe_buy_sell_and_caching(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_universe = stock_poller.universe
    stock_poller.universe = _setup_universe()

    v3_calls = []

    async def fake_v3(token, instrument_key, from_date, to_date, client=None):
        v3_calls.append((instrument_key, from_date))
        if instrument_key == "NSE_EQ|INE009A01021":
            return {PAST_TD: (1000.0, 100000)}, None
        if instrument_key == "NSE_FO|INFY_CE":
            return {PAST_TD: (20.0, 500)}, None
        if instrument_key == "NSE_FO|INFY_PE":
            return {PAST_TD: (20.0, 400)}, None
        if instrument_key == "NSE_FO|INFY_ZERO":
            return {PAST_TD: (5.0, 0)}, None  # zero volume -> No trade
        return {}, None

    monkeypatch.setattr(hist_mod, "fetch_daily_candles_v3", fake_v3)
    monkeypatch.setattr(
        main_module,
        "get_token_status",
        lambda db: {
            "token": "tok-test",
            "connected": True,
            "needs_relogin": False,
            "analytics_invalid": False,
            "mode": "analytics",
            "configured": True,
            "token_date": None,
            "expires_at_ist": None,
            "analytics_masked": None,
        },
    )

    try:
        with TestClient(app) as client:
            authenticate_client(client)

            # 1) BUY mode on past date 2026-12-24
            res_buy = client.get(
                "/api/stocks/options",
                params={
                    "symbol": "INFY",
                    "expiry": FUTURE_EXP,
                    "data_date": PAST_TD,
                    "side": "BUY",
                    "be_min": 10,
                    "roi_min": 6,
                    "include_charges": "true",
                    "classification": "ALL",
                },
            )
            assert res_buy.status_code == 200
            data_buy = res_buy.json()
            assert data_buy["data_date"] == PAST_TD
            assert "today's live lot sizes" in (data_buy["lot_size_note"] or "")

            by_key = {(r["strike"], r["option_type"]): r for r in data_buy["rows"]}
            ce = by_key[(1120.0, "CE")]
            pe = by_key[(880.0, "PE")]
            zero = by_key[(1200.0, "CE")]

            # CE: S=1000, P=20, K=1120, L=400 -> BE=1140 (BE% +14%), T=1150, V=30, Profit=4000, ROI=50%
            assert ce["be_pct"] == 14.0
            assert ce["margin"] == 8000.0
            assert ce["profit_at_target"] == 4000.0
            assert ce["roi_pct"] == 50.0
            assert ce["classification"] == "QUALIFIED"

            # PE: S=1000, P=20, K=880, L=400 -> BE=860 (BE% +14%), T=850, V=30, Profit=4000, ROI=50%
            assert pe["be_pct"] == 14.0
            assert pe["margin"] == 8000.0
            assert pe["profit_at_target"] == 4000.0
            assert pe["roi_pct"] == 50.0
            assert pe["classification"] == "QUALIFIED"

            # Zero volume -> No trade
            assert zero["classification"] == "NO DATA"
            assert zero["no_data_reason"] == "No trade"

            # 2) Second request reuses cached DB rows (0 new V3 calls)
            calls_before = len(v3_calls)
            res_cached = client.get(
                "/api/stocks/options",
                params={
                    "symbol": "INFY",
                    "expiry": FUTURE_EXP,
                    "data_date": PAST_TD,
                    "side": "BUY",
                },
            )
            assert res_cached.status_code == 200
            assert len(v3_calls) == calls_before

            # 3) SELL mode with NO saved margin -> "Margin not saved" & no ROI
            res_sell_missing = client.get(
                "/api/stocks/options",
                params={
                    "symbol": "INFY",
                    "expiry": FUTURE_EXP,
                    "data_date": PAST_TD,
                    "side": "SELL",
                    "classification": "ALL",
                },
            )
            assert res_sell_missing.status_code == 200
            sell_rows = {(r["strike"], r["option_type"]): r for r in res_sell_missing.json()["rows"]}
            assert sell_rows[(1120.0, "CE")]["no_data_reason"] == "Margin not saved"
            assert sell_rows[(1120.0, "CE")]["roi_pct"] is None

            # 4) Save SELL margin for 2026-12-24 -> SELL ROI & Net ROI computed
            db = SessionLocal()
            save_sell_margin_snapshot(
                db, "INFY", FUTURE_EXP, 1120.0, "CE", PAST_TD, 100000.0,
                fetched_at=datetime(2026, 12, 24, 10, 5, tzinfo=timezone.utc),
            )
            save_sell_margin_snapshot(
                db, "INFY", FUTURE_EXP, 880.0, "PE", PAST_TD, 100000.0,
                fetched_at=datetime(2026, 12, 24, 10, 5, tzinfo=timezone.utc),
            )
            db.commit()
            db.close()

            res_sell_ok = client.get(
                "/api/stocks/options",
                params={
                    "symbol": "INFY",
                    "expiry": FUTURE_EXP,
                    "data_date": PAST_TD,
                    "side": "SELL",
                    "include_charges": "true",
                    "classification": "ALL",
                },
            )
            assert res_sell_ok.status_code == 200
            ok_rows = {(r["strike"], r["option_type"]): r for r in res_sell_ok.json()["rows"]}
            # SELL T=S=1000 -> V=0 -> Profit = 20*400 = 8000, ROI = 8%
            assert ok_rows[(1120.0, "CE")]["profit_at_target"] == 8000.0
            assert ok_rows[(1120.0, "CE")]["roi_pct"] == 8.0
            assert ok_rows[(1120.0, "CE")]["margin_fetched_at"] is not None
            assert ok_rows[(880.0, "PE")]["profit_at_target"] == 8000.0
            assert ok_rows[(880.0, "PE")]["roi_pct"] == 8.0

            # 5) Expired expiry -> "Expired contracts need Upstox Plus"
            res_exp = client.get(
                "/api/stocks/options",
                params={
                    "symbol": "INFY",
                    "expiry": "2025-01-30",
                    "data_date": "2025-01-29",
                    "side": "BUY",
                },
            )
            assert res_exp.status_code == 200
            assert "Upstox Plus" in (res_exp.json()["warning"] or "")
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_all_stocks_historical_job_never_returns_partial_as_complete(monkeypatch):
    SessionLocal = _make_memory_db()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    orig_universe = stock_poller.universe
    stock_poller.universe = _setup_universe()

    # Simulate an in-progress All Stocks job (1 of 5)
    hist_job.key = f"{FUTURE_EXP}|{PAST_TD}"
    hist_job.running = True
    hist_job.done = 1
    hist_job.total = 5
    hist_job.complete = False
    hist_job.error = None

    try:
        with TestClient(app) as client:
            authenticate_client(client)
            res = client.get(
                "/api/stocks/options",
                params={"expiry": FUTURE_EXP, "data_date": PAST_TD},
            )
            assert res.status_code == 200
            data = res.json()
            assert data["hist_job_running"] is True
            assert data["hist_job_complete"] is False
            assert data["hist_job_done"] == 1
            assert data["hist_job_total"] == 5
            assert data["rows"] == []
    finally:
        hist_job.running = False
        hist_job.complete = True
        hist_job.key = ""
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
