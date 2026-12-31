import asyncio
from types import SimpleNamespace

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

import app.main as main_module
from app.database import Base
from app.models import StockOptionRow
from app.schemas import StockOptionRowIn


def test_client_ip_ignores_spoofed_first_forwarded_value(monkeypatch):
    monkeypatch.setattr(main_module, "settings", SimpleNamespace(trust_proxy=True))

    def ip(headers):
        return main_module._get_client_ip(SimpleNamespace(headers=headers, client=None))

    assert ip({"x-forwarded-for": "1.1.1.1, 2.2.2.2"}) == "2.2.2.2"
    assert ip({"x-forwarded-for": "1.1.1.1", "cf-connecting-ip": "3.3.3.3"}) == "3.3.3.3"


def test_upsert_uses_one_lookup_and_keeps_price_time_without_a_price():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    selects = []
    event.listen(engine, "before_cursor_execute",
                 lambda c, cur, sql, *a: selects.append(sql) if sql.startswith("SELECT") else None)

    def rows(ltp):
        return [StockOptionRowIn(symbol="TCS", expiry="2027-01-26", strike=s, option_type="CE", ltp=ltp)
                for s in range(100, 150)]

    with Session(engine) as db:
        main_module._upsert_stock_rows(db, rows(5.0))
        first = db.execute(select(StockOptionRow.ltp_updated_at)).scalars().first()
        selects.clear()
        main_module._upsert_stock_rows(db, rows(None))
        assert len(selects) == 1
        assert db.execute(select(StockOptionRow.ltp_updated_at)).scalars().first() == first
