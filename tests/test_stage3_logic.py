from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

from app.database import Base, get_db
from app.instruments import StockContract, StockUniverse, StockUniverseEntry
from app.main import app, stock_poller
import app.main as main_module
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


def _setup_universe_and_db(SessionLocal, symbols_specs):
    today = datetime.now(IST).date()
    exp = (today + timedelta(days=7)).isoformat()
    u = StockUniverse(expiries=[exp], nearest_expiry=exp)
    now_utc = datetime.now(timezone.utc)

    db = SessionLocal()
    try:
        for idx, spec in enumerate(symbols_specs, start=1):
            sym = spec["symbol"]
            lot = spec["lot_size"]
            strike = spec["strike"]
            opt_type = spec.get("option_type", "CE")
            key = f"NSE_FO|{sym}_{int(strike)}_{opt_type}"
            u.stocks[sym] = StockUniverseEntry(
                symbol=sym,
                eq_instrument_key=f"NSE_EQ|{sym}",
                lot_size=lot,
                contracts_by_expiry={exp: [StockContract(sym, exp, strike, opt_type, key, lot)]},
                strikes_by_expiry={exp: [strike]},
            )
            db.add(
                StockOptionRow(
                    symbol=sym,
                    expiry=exp,
                    strike=strike,
                    option_type=opt_type,
                    ltp=spec["ltp"],
                    spot_price=spec["spot"],
                    lot_size=lot,
                    oi=spec.get("oi", 100),
                    volume=spec.get("volume", 100),
                    instrument_key=key,
                    source="upstox",
                    updated_at=now_utc,
                )
            )
        db.commit()
    finally:
        db.close()

    return u, exp


def test_best_cards_computed_across_all_pages_and_default_sort():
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
        # AAA: spot=1000, K=1090, LTP=20, lot=500 -> BUY target=1150, V=60, gross ROI=200%, profit=20000
        # ZZZ: spot=1000, K=1070, LTP=25, lot=1000 -> BUY target=1150, V=80, gross ROI=220% (<=300%), profit=55000, high volume
        u, exp = _setup_universe_and_db(
            SessionLocal,
            [
                {"symbol": "AAA", "lot_size": 500, "strike": 1090.0, "ltp": 20.0, "spot": 1000.0, "volume": 100, "oi": 100},
                {"symbol": "ZZZ", "lot_size": 1000, "strike": 1070.0, "ltp": 25.0, "spot": 1000.0, "volume": 5000, "oi": 5000},
                # BBB is PARTIAL (BE % = 6.5 < 7): spot=1000, K=1045, LTP=20 -> BE=1065
                {"symbol": "BBB", "lot_size": 500, "strike": 1045.0, "ltp": 20.0, "spot": 1000.0, "volume": 10, "oi": 10},
            ],
        )
        stock_poller.universe = u

        client = TestClient(app)
        authenticate_client(client)
        # Request page 1 with page_size=1, default sort=classification -> ZZZ first (QUALIFIED, highest volume/OI)
        res = client.get(
            f"/api/stocks/options?expiry={exp}&side=BUY&be_min=7&roi_min=6&include_charges=true&page=1&page_size=1"
        )
        assert res.status_code == 200
        data = res.json()
        assert data["total_rows"] == 3
        assert len(data["rows"]) == 1
        assert data["rows"][0]["symbol"] == "ZZZ"
        assert data["best_roi_label"] == "ZZZ 1070 CE"
        assert data["best_net_profit_label"] == "ZZZ 1070 CE"

        # Now sort by symbol so AAA is on page 1 while ZZZ is on page 3; cards must still show ZZZ
        res_sym = client.get(
            f"/api/stocks/options?expiry={exp}&side=BUY&be_min=7&roi_min=6&include_charges=true&sort=symbol&page=1&page_size=1"
        )
        assert res_sym.status_code == 200
        data_sym = res_sym.json()
        assert data_sym["rows"][0]["symbol"] == "AAA"
        assert data_sym["best_roi_label"] == "ZZZ 1070 CE"
        assert data_sym["best_net_profit_label"] == "ZZZ 1070 CE"
        assert data_sym["best_roi_pct"] == data["rows"][0]["net_roi_pct"]
        assert data_sym["best_net_profit"] == data["rows"][0]["net_profit"]
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_class_uses_unrounded_net_roi_when_charges_on():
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
        # Construct BUY CE row with gross ROI just above 6% (e.g. 6.5%) and net ROI < 6.0% due to charges:
        # spot=1000, target=1150, strike=1043.5, ltp=100, lot=10 ->
        # BE=1143.5 -> BE%=14.35% >= 10%
        # V = 1150 - 1043.5 = 106.5 -> gross profit = (106.5 - 100)*10 = 65 -> gross ROI = 6.5%
        # Charges = 20 + 0.001*1000 + 20 + 0.001*1065 = 42.065 -> net profit = 22.935 -> net ROI = 2.2935% < 6%
        # Even tighter: spot=1000, lot=100, ltp=100 -> margin=10000.
        # Want gross ROI = 6.05% -> V = 106.05 -> strike = 1150 - 106.05 = 1043.95.
        # Gross profit = 605. Charges = 20 + 10 + 20 + 10.605 = 60.605. Net profit = 544.395 -> Net ROI = 5.44395% < 6%.
        u, exp = _setup_universe_and_db(
            SessionLocal,
            [{"symbol": "TCS", "lot_size": 100, "strike": 1043.95, "ltp": 100.0, "spot": 1000.0}],
        )
        stock_poller.universe = u

        client = TestClient(app)
        authenticate_client(client)

        res_gross = client.get(
            f"/api/stocks/options?expiry={exp}&side=BUY&be_min=10&roi_min=6&include_charges=false"
        )
        assert res_gross.status_code == 200
        row_gross = res_gross.json()["rows"][0]
        assert row_gross["roi_pct"] == 6.05
        assert row_gross["classification"] == "QUALIFIED"

        res_net = client.get(
            f"/api/stocks/options?expiry={exp}&side=BUY&be_min=10&roi_min=6&include_charges=true"
        )
        assert res_net.status_code == 200
        row_net = res_net.json()["rows"][0]
        assert row_net["roi_pct"] == 6.05
        assert row_net["net_roi_pct"] < 6.0
        assert row_net["classification"] == "PARTIAL"
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()


def test_max_cost_buy_vs_sell_and_sell_cards_after_margins(monkeypatch):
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
        u, exp = _setup_universe_and_db(
            SessionLocal,
            [
                # RELIANCE: lot=500, ltp=20 -> premium=10000. SELL margin=150000 -> ROI=6.67%
                {"symbol": "RELIANCE", "lot_size": 500, "strike": 1090.0, "ltp": 20.0, "spot": 1000.0},
                # INFY: lot=500, ltp=30 -> premium=15000. SELL margin=100000 -> ROI=15.0%
                {"symbol": "INFY", "lot_size": 500, "strike": 1090.0, "ltp": 30.0, "spot": 1000.0},
            ],
        )
        stock_poller.universe = u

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

        client = TestClient(app)
        authenticate_client(client)

        # BUY max_cost=12000 -> keeps RELIANCE (10000), excludes INFY (15000)
        res_buy = client.get(
            f"/api/stocks/options?expiry={exp}&side=BUY&max_cost=12000&include_charges=true"
        )
        assert res_buy.status_code == 200
        buy_syms = [r["symbol"] for r in res_buy.json()["rows"]]
        assert buy_syms == ["RELIANCE"]

        # SELL with mocked margins
        mock_margins = {
            "NSE_FO|RELIANCE_1090_CE": 150000.0,
            "NSE_FO|INFY_1090_CE": 100000.0,
        }
        with patch("app.main.fetch_sell_margins", new=AsyncMock(return_value=mock_margins)), patch(
            "app.main.fetch_quotes_batch", new=AsyncMock(return_value={})
        ):
            # SELL max_cost=120000 -> keeps INFY (margin 100000), excludes RELIANCE (margin 150000)
            res_sell_cost = client.get(
                f"/api/stocks/options?expiry={exp}&side=SELL&be_min=10&roi_min=6&max_cost=120000&include_charges=true"
            )
            assert res_sell_cost.status_code == 200
            assert [r["symbol"] for r in res_sell_cost.json()["rows"]] == ["INFY"]

            # SELL without max_cost -> INFY (higher net ROI) sorted first, and cards reflect INFY
            res_sell = client.get(
                f"/api/stocks/options?expiry={exp}&side=SELL&be_min=10&roi_min=6&classification=QUALIFIED&include_charges=true&page=1&page_size=1"
            )
            assert res_sell.status_code == 200
            sell_data = res_sell.json()
            assert sell_data["total_rows"] == 2
            assert sell_data["rows"][0]["symbol"] == "INFY"
            assert sell_data["best_roi_label"] == "INFY 1090 CE"
            assert sell_data["best_net_profit_label"] == "INFY 1090 CE"
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
