"""Pure calculation helpers for Nifty options analytics."""

from __future__ import annotations

from typing import Literal, Optional

OptionType = Literal["CE", "PE"]

DEFAULT_LOT_SIZE = 65


def _normalize_option_type(option_type: str) -> OptionType:
    normalized = option_type.strip().upper()
    if normalized not in ("CE", "PE"):
        raise ValueError(f"Invalid option_type {option_type!r}; expected 'CE' or 'PE'.")
    return normalized  # type: ignore[return-value]


def break_even(option_type: str, strike: float, ltp: float) -> float:
    """Return the buyer break-even Nifty level at expiry."""
    opt = _normalize_option_type(option_type)
    if opt == "CE":
        return round(strike + ltp, 2)
    return round(strike - ltp, 2)


def buyer_cost(ltp: float, lot_size: int = DEFAULT_LOT_SIZE) -> float:
    """Return total capital required to buy one lot."""
    if lot_size <= 0:
        raise ValueError("lot_size must be positive.")
    return round(ltp * lot_size, 2)


def value_at_target(option_type: str, strike: float, target_nifty: float) -> float:
    """Return option expiry value at a given target Nifty level."""
    opt = _normalize_option_type(option_type)
    if opt == "CE":
        return round(max(target_nifty - strike, 0.0), 2)
    return round(max(strike - target_nifty, 0.0), 2)


def roi_percent_raw(ltp: float, value: float) -> Optional[float]:
    """Return unrounded percentage ROI for a buyer; returns None if ltp <= 0."""
    if ltp <= 0:
        return None
    return (value - ltp) / ltp * 100.0


def roi_percent(ltp: float, value: float) -> Optional[float]:
    """Return percentage ROI for a buyer; returns None if ltp <= 0."""
    raw = roi_percent_raw(ltp, value)
    return round(raw, 2) if raw is not None else None


def profit_at_target(ltp: float, value: float, lot_size: int = DEFAULT_LOT_SIZE) -> float:
    """Return total profit (or loss) in INR for one lot at a target value."""
    if lot_size <= 0:
        raise ValueError("lot_size must be positive.")
    return round((value - ltp) * lot_size, 2)


def seller_profit_per_share(ltp: float, value: float) -> float:
    """Return option seller profit (or loss) per share at a target expiry value."""
    return round(ltp - value, 2)


def seller_roi_pct_raw(
    ltp: float,
    value: float,
    lot_size: int = DEFAULT_LOT_SIZE,
    margin: Optional[float] = None,
) -> Optional[float]:
    """Return unrounded percentage ROI on blocked margin for an option seller."""
    if lot_size <= 0:
        raise ValueError("lot_size must be positive.")
    if margin is None or margin <= 0:
        return None
    return (ltp - value) * lot_size / margin * 100.0


def seller_roi_pct(
    ltp: float,
    value: float,
    lot_size: int = DEFAULT_LOT_SIZE,
    margin: Optional[float] = None,
) -> Optional[float]:
    """Return percentage ROI on blocked margin for an option seller; None if margin missing/<=0."""
    raw = seller_roi_pct_raw(ltp, value, lot_size=lot_size, margin=margin)
    return round(raw, 2) if raw is not None else None


def intrinsic_value(option_type: str, strike: float, nifty_spot: float) -> float:
    """Return current intrinsic value given Nifty spot price."""
    return value_at_target(option_type, strike, nifty_spot)


def time_value(ltp: float, intrinsic: float) -> float:
    """Return extrinsic/time value (LTP - intrinsic)."""
    return round(ltp - intrinsic, 2)


def compute_option_metrics(
    option_type: str,
    strike: float,
    ltp: Optional[float],
    nifty_spot: Optional[float] = None,
    target_nifty: Optional[float] = None,
    lot_size: int = DEFAULT_LOT_SIZE,
    side: str = "BUY",
    span_margin: Optional[float] = None,
) -> dict[str, Optional[float]]:
    """Compute buyer or seller metrics for a single option contract.

    Missing values (e.g., ltp is None) return None for dependent fields instead of crashing.
    """
    _normalize_option_type(option_type)
    norm_side = side.strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise ValueError(f"Invalid side {side!r}; expected 'BUY' or 'SELL'.")

    if ltp is None:
        return {
            "break_even": None,
            "cost": None,
            "value_at_target": None,
            "roi_pct": None,
            "roi_pct_raw": None,
            "profit": None,
            "intrinsic": (
                intrinsic_value(option_type, strike, nifty_spot)
                if nifty_spot is not None
                else None
            ),
            "time_value": None,
        }

    be = break_even(option_type, strike, ltp)
    cost = buyer_cost(ltp, lot_size=lot_size)

    intrinsic: Optional[float] = None
    tv: Optional[float] = None
    if nifty_spot is not None:
        intrinsic = intrinsic_value(option_type, strike, nifty_spot)
        tv = time_value(ltp, intrinsic)

    val_target: Optional[float] = None
    roi: Optional[float] = None
    roi_raw: Optional[float] = None
    profit: Optional[float] = None
    if target_nifty is not None:
        val_target = value_at_target(option_type, strike, target_nifty)
        if norm_side == "SELL":
            roi_raw = seller_roi_pct_raw(ltp, val_target, lot_size=lot_size, margin=span_margin)
            roi = round(roi_raw, 2) if roi_raw is not None else None
            profit = round((ltp - val_target) * lot_size, 2)
        else:
            roi_raw = roi_percent_raw(ltp, val_target)
            roi = round(roi_raw, 2) if roi_raw is not None else None
            profit = profit_at_target(ltp, val_target, lot_size=lot_size)

    return {
        "break_even": be,
        "cost": cost,
        "value_at_target": val_target,
        "roi_pct": roi,
        "roi_pct_raw": roi_raw,
        "profit": profit,
        "intrinsic": intrinsic,
        "time_value": tv,
    }


def payoff_curve(
    option_type: str,
    side: str,
    strike: float,
    entry_price: float,
    lots: int = 1,
    lot_size: int = DEFAULT_LOT_SIZE,
    span: int = 500,
    step: int = 50,
) -> dict:
    """Return expiry payoff points (Nifty level vs profit in INR) for a position."""
    opt = _normalize_option_type(option_type)
    norm_side = side.strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise ValueError(f"Invalid side {side!r}; expected 'BUY' or 'SELL'.")
    if lots <= 0 or lot_size <= 0 or step <= 0:
        raise ValueError("lots, lot_size, and step must be positive.")

    start = int(strike - span)
    end = int(strike + span)
    qty = lots * lot_size
    points: list[dict[str, float]] = []

    for level in range(start, end + 1, step):
        val = value_at_target(opt, strike, float(level))
        raw_diff = (val - entry_price) if norm_side == "BUY" else (entry_price - val)
        points.append({"nifty": float(level), "profit": round(raw_diff * qty, 2)})

    return {
        "break_even": break_even(opt, strike, entry_price),
        "points": points,
    }


def be_move_pct(
    option_type: str, be: Optional[float], spot: Optional[float]
) -> Optional[float]:
    """Return signed % move needed from spot to reach break-even (unrounded).

    CE: (be - spot) / spot * 100
    PE: (spot - be) / spot * 100
    Positive = stock must move in buyer's favour; Negative = already past BE (ITM).
    """
    if be is None or spot is None or spot <= 0:
        return None
    opt = _normalize_option_type(option_type)
    if opt == "CE":
        return (be - spot) / spot * 100.0
    return (spot - be) / spot * 100.0


def is_price_suspect(
    option_type: str,
    strike: float,
    ltp: Optional[float],
    spot: Optional[float],
) -> bool:
    """Return True when LTP is impossibly below intrinsic value (< intrinsic * 0.98)."""
    if ltp is None or spot is None or spot <= 0:
        return False
    intr = intrinsic_value(option_type, strike, spot)
    return ltp < intr * 0.98


def estimate_charges(
    amount: Optional[float],
    brokerage_per_order: float = 20.0,
    rate_pct: float = 0.1,
) -> Optional[float]:
    """Return simple estimated brokerage + statutory charges in INR."""
    if amount is None:
        return None
    return round(brokerage_per_order + (amount * rate_pct / 100.0), 2)


def _order_charges(
    amount: float,
    is_buy: bool,
    *,
    brokerage_per_order: float = 20.0,
    stt_sell_pct: float = 0.15,
    nse_txn_pct: float = 0.03553,
    sebi_pct: float = 0.0001,
    stamp_buy_pct: float = 0.003,
    gst_pct: float = 18.0,
) -> float:
    nse_txn = amount * nse_txn_pct / 100.0
    sebi = amount * sebi_pct / 100.0
    stt = (amount * stt_sell_pct / 100.0) if not is_buy else 0.0
    stamp = (amount * stamp_buy_pct / 100.0) if is_buy else 0.0
    gst = (brokerage_per_order + nse_txn + sebi) * gst_pct / 100.0
    return brokerage_per_order + stt + nse_txn + sebi + stamp + gst


def estimate_roundtrip_charges(
    entry_amount: Optional[float],
    exit_amount: Optional[float],
    brokerage_per_order: float = 20.0,
    rate_pct: float = 0.1,
    *,
    side: str = "BUY",
    stt_sell_pct: float = 0.15,
    nse_txn_pct: float = 0.03553,
    sebi_pct: float = 0.0001,
    stamp_buy_pct: float = 0.003,
    gst_pct: float = 18.0,
) -> Optional[float]:
    """Return estimated brokerage + STT + NSE txn + SEBI + stamp duty + GST for entry (and non-zero exit)."""
    if entry_amount is None:
        return None
    norm_side = (side or "BUY").strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise ValueError(f"Invalid side: {side!r}. Expected 'BUY' or 'SELL'.")
    entry_is_buy = norm_side == "BUY"
    total = _order_charges(
        entry_amount,
        entry_is_buy,
        brokerage_per_order=brokerage_per_order,
        stt_sell_pct=stt_sell_pct,
        nse_txn_pct=nse_txn_pct,
        sebi_pct=sebi_pct,
        stamp_buy_pct=stamp_buy_pct,
        gst_pct=gst_pct,
    )
    if exit_amount is not None and exit_amount > 0:
        total += _order_charges(
            exit_amount,
            not entry_is_buy,
            brokerage_per_order=brokerage_per_order,
            stt_sell_pct=stt_sell_pct,
            nse_txn_pct=nse_txn_pct,
            sebi_pct=sebi_pct,
            stamp_buy_pct=stamp_buy_pct,
            gst_pct=gst_pct,
        )
    return round(total, 2)


def beyond_be_target(
    option_type: str,
    be: Optional[float],
    spot: Optional[float],
    extra_pct: float = 5.0,
) -> Optional[float]:
    """Return target price placed beyond break-even by extra_pct of spot in buyer's favour."""
    if be is None or spot is None or spot <= 0:
        return None
    opt = _normalize_option_type(option_type)
    delta = spot * (extra_pct / 100.0)
    return be + delta if opt == "CE" else be - delta


def is_thin_edge(be_pct: Optional[float], default_move_pct: float) -> bool:
    """Return True in fixed-move mode when BE % is within 10% of the assumed move."""
    if be_pct is None or default_move_pct <= 0:
        return False
    return be_pct >= 0.9 * default_move_pct


def classify_option(
    be_pct: Optional[float],
    roi_pct: Optional[float],
    be_min: float = 10.0,
    roi_min: float = 6.0,
    side: str = "BUY",
    margin: Optional[float] = None,
    be_max: Optional[float] = None,
) -> str:
    """Classify an option contract as QUALIFIED, PARTIAL, REJECTED, or NO DATA.

    In SELL mode, if margin is missing (None), returns NO DATA instead of REJECTED.
    When ROI % is None (target missing), always returns NO DATA.
    BE rule is side-aware: SELL requires be_pct >= be_min; BUY uses be_pct <= be_max when set.
    """
    norm_side = side.strip().upper()
    if norm_side == "SELL" and margin is None:
        return "NO DATA"
    if be_pct is None or roi_pct is None:
        return "NO DATA"
    if norm_side == "BUY" and be_max is not None:
        be_ok = be_pct <= be_max
    else:
        be_ok = be_pct >= be_min
    roi_ok = roi_pct >= roi_min
    if be_ok and roi_ok:
        return "QUALIFIED"
    if be_ok or roi_ok:
        return "PARTIAL"
    return "REJECTED"


def margin_required(
    side: str,
    ltp: Optional[float],
    lot_size: int = DEFAULT_LOT_SIZE,
    span_margin: Optional[float] = None,
) -> Optional[float]:
    """Return margin required for one lot: premium paid for BUY, span_margin for SELL."""
    norm_side = side.strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise ValueError(f"Invalid side {side!r}; expected 'BUY' or 'SELL'.")
    if lot_size <= 0:
        raise ValueError("lot_size must be positive.")

    if norm_side == "BUY":
        if ltp is None:
            return None
        return round(ltp * lot_size, 2)
    return round(span_margin, 2) if span_margin is not None else None


def investment_pnl(
    side: str,
    entry_price: float,
    price: Optional[float],
    lots: int,
    lot_size: int,
    margin: Optional[float] = None,
) -> tuple[Optional[float], Optional[float]]:
    """Return gross (pnl, pnl_pct) before charges for an investment.

    BUY:  (price - entry_price) * lots * lot_size; % on premium paid.
    SELL: (entry_price - price) * lots * lot_size; % on margin.
    """
    norm_side = side.strip().upper()
    if norm_side not in ("BUY", "SELL"):
        raise ValueError(f"Invalid side {side!r}; expected 'BUY' or 'SELL'.")
    if price is None or lots <= 0 or lot_size <= 0:
        return None, None

    qty = lots * lot_size
    if norm_side == "BUY":
        pnl = round((price - entry_price) * qty, 2)
        premium_paid = entry_price * qty
        pnl_pct = round((pnl / premium_paid) * 100.0, 2) if premium_paid > 0 else None
        return pnl, pnl_pct

    pnl = round((entry_price - price) * qty, 2)
    pnl_pct = round((pnl / margin) * 100.0, 2) if (margin is not None and margin > 0) else None
    return pnl, pnl_pct
