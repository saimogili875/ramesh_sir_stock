from datetime import datetime

from app.market_hours import IST, is_market_open


def test_2027_nse_holidays_keep_the_market_closed():
    assert not is_market_open(datetime(2027, 1, 26, 11, 0, tzinfo=IST))
    assert not is_market_open(datetime(2027, 3, 10, 11, 0, tzinfo=IST))
    assert is_market_open(datetime(2027, 1, 27, 11, 0, tzinfo=IST))
