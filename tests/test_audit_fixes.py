from datetime import datetime, timedelta, timezone
import inspect

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from helpers import ensure_test_env

ensure_test_env()

from app.calc import estimate_roundtrip_charges
from app.chatbot import _get_dashboard_summary
from app.config import settings
from app.database import Base
from app.main import _compute_best_kpis
from app.market_hours import IST
from app.models import StockOptionRow
from app.schemas import StockOptionRowComputed


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def test_1_compute_best_kpis_skips_suspect_rows():
    now_utc = datetime.now(timezone.utc)
    suspect = StockOptionRowComputed(
        id=1, symbol="BAD", expiry="2027-02-25", strike=1000.0, option_type="CE",
        ltp=5.0, spot_price=1200.0, lot_size=500, source="upstox", updated_at=now_utc,
        break_even=1005.0, be_pct=-16.25, roi_pct=290.0, profit_at_target=50000.0,
        margin=2500.0, margin_source="premium", classification="NO DATA",
        price_quality="SUSPECT", roi_warn=False, is_old=False,
    )
    good = StockOptionRowComputed(
        id=2, symbol="GOOD", expiry="2027-02-25", strike=1080.0, option_type="CE",
        ltp=30.0, spot_price=1000.0, lot_size=500, source="upstox", updated_at=now_utc,
        break_even=1110.0, be_pct=11.0, roi_pct=133.33, profit_at_target=20000.0,
        margin=15000.0, margin_source="premium", classification="QUALIFIED",
        price_quality="OK", roi_warn=False, is_old=False,
    )
    best_roi, best_roi_lbl, best_prof, best_prof_lbl = _compute_best_kpis([suspect, good])
    assert best_roi_lbl == "GOOD 1080 CE"
    assert best_prof_lbl == "GOOD 1080 CE"


def test_2_chatbot_uses_ltp_updated_at_for_is_old():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        today = datetime.now(IST).date()
        exp = (today + timedelta(days=7)).isoformat()
        now_utc = datetime.now(timezone.utc)
        old_utc = now_utc - timedelta(days=5)

        # updated_at is fresh (poller touched row), but ltp_updated_at is 5 days old -> must be Old!
        db.add(StockOptionRow(
            symbol="STALE_LTP", expiry=exp, strike=1090.0, option_type="CE",
            ltp=20.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000,
            source="upstox", updated_at=now_utc, ltp_updated_at=old_utc,
        ))
        db.add(StockOptionRow(
            symbol="FRESH_LTP", expiry=exp, strike=1080.0, option_type="CE",
            ltp=30.0, spot_price=1000.0, lot_size=500, oi=1000, volume=1000,
            source="upstox", updated_at=now_utc, ltp_updated_at=now_utc,
        ))
        db.commit()

        summary = _get_dashboard_summary(db, side="BUY")
        assert summary["qualified_count"] == 1
        assert summary["best_roi_label"] == "FRESH_LTP 1080 CE"
    finally:
        db.close()


def test_3_no_charges_rate_pct_or_unused_rate_pct_param():
    assert not hasattr(settings, "charges_rate_pct")
    assert "rate_pct" not in inspect.signature(estimate_roundtrip_charges).parameters
