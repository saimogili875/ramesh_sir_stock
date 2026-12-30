from app.instruments import parse_nse_instruments as parse


def _opt(sym, expiry, key, seg="NSE_FO"):
    return {"segment": seg, "instrument_type": "CE", "underlying_symbol": sym, "name": sym,
            "expiry": expiry, "strike_price": 100, "instrument_key": key, "lot_size": 1,
            "trading_symbol": key}


def test_default_expiry_skips_weekly_index_only_expiry():
    u = parse([{"segment": "NSE_EQ", "trading_symbol": "TCS", "instrument_key": "eq"}, _opt("NIFTY", "2027-01-05", "a"), _opt("TCS", "2027-01-26", "b")], today_ist="2026-12-30")
    assert u.nearest_expiry == "2027-01-26"
    assert "2027-01-05" in u.expiries
