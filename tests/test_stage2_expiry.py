from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import authenticate_client, ensure_test_env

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


def test_expiry_from_instruments_only_no_past_dates_and_grouped_by_symbol():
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
    past_exp = (today - timedelta(days=5)).isoformat()
    exp1 = (today + timedelta(days=6)).isoformat()
    exp2 = (today + timedelta(days=13)).isoformat()
    exp3 = (today + timedelta(days=20)).isoformat()

    u = StockUniverse(expiries=[exp1, exp2, exp3], nearest_expiry=exp1)
    u.stocks["INFY"] = StockUniverseEntry(
        symbol="INFY",
        eq_instrument_key="NSE_EQ|INFY",
        lot_size=400,
        contracts_by_expiry={
            past_exp: [StockContract("INFY", past_exp, 1500.0, "CE", "NSE_FO|OLD", 400)],
            exp2: [StockContract("INFY", exp2, 1600.0, "CE", "NSE_FO|INFY_2", 400)],
            exp3: [StockContract("INFY", exp3, 1600.0, "CE", "NSE_FO|INFY_3", 400)],
        },
        strikes_by_expiry={past_exp: [1500.0], exp2: [1600.0], exp3: [1600.0]},
    )
    u.stocks["TCS"] = StockUniverseEntry(
        symbol="TCS",
        eq_instrument_key="NSE_EQ|TCS",
        lot_size=175,
        contracts_by_expiry={
            exp1: [StockContract("TCS", exp1, 4000.0, "CE", "NSE_FO|TCS_1", 175)],
        },
        strikes_by_expiry={exp1: [4000.0]},
    )
    stock_poller.universe = u

    # Seed an old expired row in DB to verify it is NEVER returned or defaulted to
    db = SessionLocal()
    db.add(
        StockOptionRow(
            symbol="INFY", expiry=past_exp, strike=1500.0, option_type="CE",
            ltp=10.0, spot_price=1450.0, lot_size=400, source="manual",
        )
    )
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            authenticate_client(client)

            # Single stock: INFY -> only exp2, exp3 (past_exp excluded), defaults to nearest valid exp2
            r_infy = client.get("/api/stocks/options", params={"symbol": "INFY"}).json()
            assert r_infy["expiries"] == [exp2, exp3]
            assert r_infy["selected_expiry"] == exp2
            assert past_exp not in r_infy["expiries"]

            # Multiple stocks: INFY,TCS -> expiries grouped by symbol, no past dates
            r_multi = client.get("/api/stocks/options", params={"symbol": "INFY,TCS"}).json()
            assert r_multi["expiries_by_symbol"] == {"INFY": [exp2, exp3], "TCS": [exp1]}
            assert r_multi["expiries"] == [exp1, exp2, exp3]
    finally:
        stock_poller.universe = orig_universe
        app.dependency_overrides.clear()
