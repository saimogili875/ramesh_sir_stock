from datetime import date
from types import SimpleNamespace

from app.alerts import evaluate_investment_alerts


def test_stock_price_alerts_on_a_bought_put_follow_a_falling_stock():
    inv = SimpleNamespace(id=1, status="OPEN", symbol="TCS", strike=100.0, option_type="PE",
                          side="BUY", entry_price=5.0, expiry="2027-01-26")
    rule = SimpleNamespace(enabled=True, price_source="STOCK", loss_pct=None, target_price=90.0,
                           stop_loss_price=110.0, expiry_days=0)

    def kinds(price):
        return [e[0] for e in evaluate_investment_alerts(inv, rule, price, None, date(2026, 12, 31))]

    assert kinds(89.0) == ["TARGET_HIT"]
    assert kinds(111.0) == ["STOP_LOSS"]
    assert kinds(100.0) == []
