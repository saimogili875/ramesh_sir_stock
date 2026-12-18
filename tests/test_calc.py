"""Unit tests for app.calc option formulas."""

import pytest

from app.calc import (
    DEFAULT_LOT_SIZE,
    be_move_pct,
    break_even,
    buyer_cost,
    classify_option,
    compute_option_metrics,
    estimate_charges,
    intrinsic_value,
    is_price_suspect,
    margin_required,
    payoff_curve,
    profit_at_target,
    roi_percent,
    seller_profit_per_share,
    seller_roi_pct,
    time_value,
    value_at_target,
)


def test_25800_ce_break_even_and_cost():
    assert break_even("CE", 25800, 127) == 25927.0
    assert buyer_cost(127) == 8255.0


def test_25800_pe_break_even_and_cost():
    assert break_even("PE", 25800, 68.30) == 25731.70
    assert buyer_cost(68.30) == 4439.50


def test_25800_ce_target_26100_roi():
    val = value_at_target("CE", 25800, 26100)
    assert val == 300.0
    roi = roi_percent(127, val)
    assert roi == pytest.approx(136.2, abs=0.05)


def test_pe_target_value_and_profit():
    # 25800 PE @ 68.30, target 25600 -> value = 200
    val = value_at_target("PE", 25800, 25600)
    assert val == 200.0
    profit = profit_at_target(68.30, val, lot_size=DEFAULT_LOT_SIZE)
    assert profit == pytest.approx((200 - 68.30) * 65, abs=0.01)


def test_otm_expires_worthless():
    val = value_at_target("CE", 25800, 25700)
    assert val == 0.0
    assert roi_percent(127, val) == -100.0
    assert profit_at_target(127, val) == -8255.0


def test_intrinsic_and_time_value():
    # Nifty spot 25900: 25800 CE @ 127 -> intrinsic 100, time value 27
    intr_ce = intrinsic_value("CE", 25800, 25900)
    assert intr_ce == 100.0
    assert time_value(127, intr_ce) == 27.0

    # Nifty spot 25900: 25800 PE @ 68.30 -> intrinsic 0, time value 68.30
    intr_pe = intrinsic_value("PE", 25800, 25900)
    assert intr_pe == 0.0
    assert time_value(68.30, intr_pe) == 68.30


def test_configurable_lot_size():
    assert buyer_cost(100, lot_size=75) == 7500.0
    assert profit_at_target(100, 150, lot_size=75) == 3750.0


def test_compute_option_metrics_full_and_missing():
    metrics = compute_option_metrics(
        option_type="ce",
        strike=25800,
        ltp=127,
        nifty_spot=25900,
        target_nifty=26100,
    )
    assert metrics["break_even"] == 25927.0
    assert metrics["cost"] == 8255.0
    assert metrics["value_at_target"] == 300.0
    assert metrics["roi_pct"] == pytest.approx(136.2, abs=0.05)
    assert metrics["profit"] == pytest.approx((300 - 127) * 65, abs=0.01)
    assert metrics["intrinsic"] == 100.0
    assert metrics["time_value"] == 27.0

    missing = compute_option_metrics("PE", 25800, ltp=None, nifty_spot=25750)
    assert missing["break_even"] is None
    assert missing["cost"] is None
    assert missing["roi_pct"] is None
    assert missing["intrinsic"] == 50.0
    assert missing["time_value"] is None


def test_zero_ltp_and_validation():
    assert roi_percent(0.0, 100.0) is None
    with pytest.raises(ValueError):
        break_even("CALL", 25800, 100)
    with pytest.raises(ValueError):
        buyer_cost(100, lot_size=0)


def test_payoff_curve_buy_ce_and_sell_pe():
    buy_ce = payoff_curve("CE", "BUY", strike=25800, entry_price=127, lots=1, lot_size=65, span=300, step=100)
    assert buy_ce["break_even"] == 25927.0
    pts = {p["nifty"]: p["profit"] for p in buy_ce["points"]}
    assert pts[25500.0] == -8255.0
    assert pts[25800.0] == -8255.0
    assert pts[26100.0] == pytest.approx((300 - 127) * 65, abs=0.01)

    sell_pe = payoff_curve("PE", "SELL", strike=25800, entry_price=68.30, lots=1, lot_size=65, span=200, step=100)
    assert sell_pe["break_even"] == 25731.70
    pts_sell = {p["nifty"]: p["profit"] for p in sell_pe["points"]}
    # At 26000 (above strike), PE expires worthless -> seller keeps full premium
    assert pts_sell[26000.0] == 4439.50
    # At 25600, PE value = 200 -> seller loses (200 - 68.30) * 65
    assert pts_sell[25600.0] == pytest.approx((68.30 - 200) * 65, abs=0.01)


def test_be_move_pct_edge_cases():
    # CE: (25927 - 25800) / 25800 * 100 = 0.4922...
    assert be_move_pct("CE", 25927.0, 25800.0) == pytest.approx(0.492248, abs=1e-4)
    # PE: (25800 - 25731.70) / 25800 * 100 = 0.2647...
    assert be_move_pct("PE", 25731.70, 25800.0) == pytest.approx(0.264728, abs=1e-4)
    assert be_move_pct("CE", None, 25800.0) is None
    assert be_move_pct("CE", 25927.0, None) is None
    assert be_move_pct("CE", 25927.0, 0.0) is None


def test_classify_option_all_classes_and_boundaries():
    # Exact boundary values (be_min=10, roi_min=6) -> QUALIFIED
    assert classify_option(10.0, 6.0, be_min=10.0, roi_min=6.0) == "QUALIFIED"
    assert classify_option(12.5, 15.0, be_min=10.0, roi_min=6.0) == "QUALIFIED"

    # Exactly one passes -> PARTIAL
    assert classify_option(10.0, 5.99, be_min=10.0, roi_min=6.0) == "PARTIAL"
    assert classify_option(9.99, 6.0, be_min=10.0, roi_min=6.0) == "PARTIAL"

    # Neither passes -> REJECTED
    assert classify_option(9.99, 5.99, be_min=10.0, roi_min=6.0) == "REJECTED"

    # Missing values -> NO DATA
    assert classify_option(None, 10.0) == "NO DATA"
    assert classify_option(12.0, None) == "NO DATA"
    assert classify_option(None, None) == "NO DATA"

    # Missing ROI (target missing) -> always NO DATA, never REJECTED
    assert classify_option(5.0, None, be_min=10.0, roi_min=6.0) == "NO DATA"
    assert classify_option(12.0, None, be_min=10.0, roi_min=6.0) == "NO DATA"

    # Side-aware BE rule: SELL requires be_pct >= be_min; BUY uses be_max when set
    assert classify_option(8.0, 12.0, be_min=10.0, roi_min=6.0, side="BUY", be_max=10.0) == "QUALIFIED"
    assert classify_option(12.0, 12.0, be_min=10.0, roi_min=6.0, side="BUY", be_max=10.0) == "PARTIAL"
    assert classify_option(8.0, 12.0, be_min=10.0, roi_min=6.0, side="SELL", margin=50000.0, be_max=10.0) == "PARTIAL"
    assert classify_option(12.0, 12.0, be_min=10.0, roi_min=6.0, side="SELL", margin=50000.0, be_max=10.0) == "QUALIFIED"


def test_margin_required_buy_and_sell():
    assert margin_required("BUY", 127.0, lot_size=65) == 8255.0
    assert margin_required("BUY", None, lot_size=65) is None
    assert margin_required("SELL", 127.0, lot_size=65, span_margin=145000.0) == 145000.0
    assert margin_required("SELL", 127.0, lot_size=65, span_margin=None) is None
    with pytest.raises(ValueError):
        margin_required("HOLD", 127.0)


def test_seller_roi_and_profit_ce_and_pe():
    # OTM CE seller keeps full premium: 127 * 65 / 130000 * 100 = 6.35%
    assert seller_profit_per_share(127.0, 0.0) == 127.0
    assert seller_roi_pct(127.0, 0.0, lot_size=65, margin=130000.0) == 6.35

    # ITM PE seller with intrinsic value 200 and LTP 68.30 -> loss (68.30 - 200) = -131.70/share
    assert seller_profit_per_share(68.30, 200.0) == -131.70
    assert seller_roi_pct(68.30, 200.0, lot_size=65, margin=130000.0) == pytest.approx(-6.59, abs=0.01)

    # Missing or zero margin -> None
    assert seller_roi_pct(127.0, 0.0, lot_size=65, margin=None) is None
    assert seller_roi_pct(127.0, 0.0, lot_size=65, margin=0.0) is None

    # compute_option_metrics in SELL mode vs BUY regression
    sell_m = compute_option_metrics(
        "CE", 25800, 127.0, nifty_spot=25800, target_nifty=25800, lot_size=65, side="SELL", span_margin=130000.0
    )
    assert sell_m["roi_pct"] == 6.35
    assert sell_m["profit"] == 8255.0

    buy_m = compute_option_metrics(
        "CE", 25800, 127.0, nifty_spot=25800, target_nifty=26100, lot_size=65, side="BUY"
    )
    assert buy_m["roi_pct"] == pytest.approx(136.2, abs=0.05)

    # SELL with margin None -> NO DATA, never REJECTED
    assert classify_option(0.5, None, be_min=10.0, roi_min=6.0, side="SELL", margin=None) == "NO DATA"


def test_signed_be_move_pct_and_itm_never_qualified():
    # OTM CE: spot=1280, strike=1400, ltp=45 -> BE=1445 -> (1445-1280)/1280*100 = +12.89%
    otm_ce = be_move_pct("CE", 1445.0, 1280.0)
    assert otm_ce == pytest.approx(12.890625, abs=1e-4)
    assert classify_option(otm_ce, 20.0, be_min=10.0, roi_min=6.0) == "QUALIFIED"

    # ITM CE: spot=1272, strike=1120, ltp=170 -> BE=1290 (above spot) vs deep ITM BE=1200 -> negative
    itm_ce = be_move_pct("CE", 1200.0, 1272.0)
    assert itm_ce < 0
    assert classify_option(itm_ce, 50.0, be_min=10.0, roi_min=6.0) == "PARTIAL"  # never QUALIFIED

    # OTM PE: spot=4000, strike=3500, ltp=40 -> BE=3460 -> (4000-3460)/4000*100 = +13.5%
    otm_pe = be_move_pct("PE", 3460.0, 4000.0)
    assert otm_pe == pytest.approx(13.5, abs=1e-4)

    # ITM PE: spot=4000, strike=4200, ltp=250 -> BE=3950 or 4100 -> BE=4100 gives negative
    itm_pe = be_move_pct("PE", 4100.0, 4000.0)
    assert itm_pe < 0

    # Exact boundary at be_min=10
    assert classify_option(10.0, 6.0, be_min=10.0, roi_min=6.0) == "QUALIFIED"


def test_suspect_price_below_intrinsic_and_charges():
    # spot=1272, strike=1120 CE -> intrinsic=152, ltp=17.65 < 152*0.98 -> SUSPECT
    assert is_price_suspect("CE", 1120.0, 17.65, 1272.0) is True
    assert is_price_suspect("CE", 1120.0, 155.0, 1272.0) is False
    assert estimate_charges(22500.0, brokerage_per_order=20.0, rate_pct=0.1) == 42.50


def test_beyond_be_target_and_thin_edge_boundary():
    from app.calc import beyond_be_target, is_thin_edge

    # CE: be + spot * 5%
    assert beyond_be_target("CE", 2600.0, 2500.0, extra_pct=5.0) == pytest.approx(2725.0)
    # PE: be - spot * 5%
    assert beyond_be_target("PE", 2400.0, 2500.0, extra_pct=5.0) == pytest.approx(2275.0)

    # Thin-edge boundary: >= 0.9 * default_move_pct (15 * 0.9 = 13.5)
    assert is_thin_edge(13.5, 15.0) is True
    assert is_thin_edge(13.49, 15.0) is False
    assert is_thin_edge(-2.0, 15.0) is False


