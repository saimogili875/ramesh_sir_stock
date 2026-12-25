from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

ensure_test_env()

from app.database import Base, get_db
from app.instruments import parse_nse_instruments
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


def test_parse_nse_instruments_includes_four_indices_cash_settled():
    today = datetime.now(IST).date()
    exp = (today + timedelta(days=5)).isoformat()
    raw_items = [
        {"segment": "NSE_INDEX", "instrument_type": "INDEX", "trading_symbol": "NIFTY", "instrument_key": "NSE_INDEX|Nifty 50"},
        {"segment": "NSE_FO", "instrument_type": "CE", "underlying_type": "INDEX", "underlying_symbol": "NIFTY", "underlying_key": "NSE_INDEX|Nifty 50", "expiry": exp, "strike_price": 24000, "lot_size": 65, "instrument_key": "NSE_FO|N1"},
        {"segment": "NSE_FO", "instrument_type": "PE", "underlying_type": "INDEX", "underlying_symbol": "BANKNIFTY", "underlying_key": "NSE_INDEX|Nifty Bank", "expiry": exp, "strike_price": 51000, "lot_size": 30, "instrument_key": "NSE_FO|BN1"},
        {"segment": "NSE_FO", "instrument_type": "CE", "underlying_type": "INDEX", "underlying_symbol": "FINNIFTY", "underlying_key": "NSE_INDEX|Nifty Fin Service", "expiry": exp, "strike_price": 23000, "lot_size": 60, "instrument_key": "NSE_FO|FN1"},
        {"segment": "NSE_FO", "instrument_type": "PE", "underlying_type": "INDEX", "underlying_symbol": "MIDCPNIFTY", "underlying_key": "NSE_INDEX|NIFTY MID SELECT", "expiry": exp, "strike_price": 12000, "lot_size": 120, "instrument_key": "NSE_FO|MN1"},
        {"segment": "NSE_FO", "instrument_type": "CE", "underlying_type": "INDEX", "underlying_symbol": "NIFTYNXT50", "underlying_key": "NSE_INDEX|NIFTY NEXT 50", "expiry": exp, "strike_price": 70000, "lot_size": 25, "instrument_key": "NSE_FO|NN1"},
    ]
    u = parse_nse_instruments(raw_items, today_ist=today.isoformat())
    assert set(u.stocks.keys()) == {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"}
    assert "NIFTYNXT50" not in u.stocks
    assert u.stocks["NIFTY"].eq_instrument_key == "NSE_INDEX|Nifty 50"
    assert u.stocks["NIFTY"].lot_size == 65
    assert u.stocks["NIFTY"].is_index is True
    assert u.stocks["NIFTY"].settlement_type == "cash"
    assert u.stocks["BANKNIFTY"].lot_size == 30
    assert u.stocks["FINNIFTY"].lot_size == 60
    assert u.stocks["MIDCPNIFTY"].lot_size == 120


def test_index_ce_pe_buy_and_sell(monkeypatch):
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
        exp = (today + timedelta(days=5)).isoformat()
        now_utc = datetime.now(timezone.utc)
        raw_items = [
            {"segment": "NSE_FO", "instrument_type": "CE", "underlying_type": "INDEX", "underlying_symbol": "NIFTY", "underlying_key": "NSE_INDEX|Nifty 50", "expiry": exp, "strike_price": 24000, "lot_size": 65, "instrument_key": "NSE_FO|NIFTY_CE"},
            {"segment": "NSE_FO", "instrument_type": "PE", "underlying_type": "INDEX", "underlying_symbol": "NIFTY", "underlying_key": "NSE_INDEX|Nifty 50", "expiry": exp, "strike_price": 24000, "lot_size": 65, "instrument_key": "NSE_FO|NIFTY_PE"},
        ]
        stock_poller.universe = parse_nse_instruments(raw_items, today_ist=today.isoformat())

        db = SessionLocal()
        db.add(StockOptionRow(symbol="NIFTY", expiry=exp, strike=24000.0, option_type="CE", ltp=200.0, spot_price=24000.0, lot_size=65, instrument_key="NSE_FO|NIFTY_CE", source="upstox", updated_at=now_utc))
        db.add(StockOptionRow(symbol="NIFTY", expiry=exp, strike=24000.0, option_type="PE", ltp=200.0, spot_price=24000.0, lot_size=65, instrument_key="NSE_FO|NIFTY_PE", source="upstox", updated_at=now_utc))
        db.commit()
        db.close()

        client = TestClient(app)
        authenticate_client(client)

        # BUY mode with index_default_move_pct=5 -> CE target 25200, PE target 22800
        res_buy = client.get(f"/api/stocks/options?symbol=NIFTY&expiry={exp}&side=BUY&index_default_move_pct=5&classification=ALL")
        assert res_buy.status_code == 200
        rows_buy = {r["option_type"]: r for r in res_buy.json()["rows"]}
        assert rows_buy["CE"]["is_index"] is True
        assert rows_buy["CE"]["settlement_type"] == "cash"
        assert rows_buy["CE"]["target_used"] == 25200.0
        assert rows_buy["CE"]["roi_pct"] == 500.0
        assert rows_buy["PE"]["target_used"] == 22800.0
        assert rows_buy["PE"]["roi_pct"] == 500.0

        # SELL mode with mocked margins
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
        mock_margins = {"NSE_FO|NIFTY_CE": 130000.0, "NSE_FO|NIFTY_PE": 130000.0}
        with patch("app.main.fetch_sell_margins", new=AsyncMock(return_value=mock_margins)), patch(
            "app.main.fetch_quotes_batch", new=AsyncMock(return_value={})
        ):
            res_sell = client.get(f"/api/stocks/options?symbol=NIFTY&expiry={exp}&side=SELL&be_min=0&classification=ALL")
            assert res_sell.status_code == 200
            rows_sell = {r["option_type"]: r for r in res_sell.json()["rows"]}
            assert rows_sell["CE"]["margin"] == 130000.0
            assert rows_sell["CE"]["profit_at_target"] == 13000.0
            assert rows_sell["CE"]["roi_pct"] == 10.0
            assert rows_sell["PE"]["roi_pct"] == 10.0
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
