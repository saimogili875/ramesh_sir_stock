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


def roi_percent(ltp: float, value: float) -> Optional[float]:
    """Return percentage ROI for a buyer; returns None if ltp <= 0."""
    if ltp <= 0:
        return None
    return round((value - ltp) / ltp * 100.0, 2)


def profit_at_target(ltp: float, value: float, lot_size: int = DEFAULT_LOT_SIZE) -> float:
    """Return total profit (or loss) in INR for one lot at a target value."""
    if lot_size <= 0:
        raise ValueError("lot_size must be positive.")
    return round((value - ltp) * lot_size, 2)


def seller_profit_per_share(ltp: float, value: float) -> float:
    """Return option seller profit (or loss) per share at a target expiry value."""
    return round(ltp - value, 2)


def seller_roi_pct(
    ltp: float,
    value: float,
    lot_size: int = DEFAULT_LOT_SIZE,
    margin: Optional[float] = None,
) -> Optional[float]:
    """Return percentage ROI on blocked margin for an option seller; None if margin missing/<=0."""
    if lot_size <= 0:
        raise ValueError("lot_size must be positive.")
    if margin is None or margin <= 0:
        return None
    return round((ltp - value) * lot_size / margin * 100.0, 2)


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
    profit: Optional[float] = None
    if target_nifty is not None:
        val_target = value_at_target(option_type, strike, target_nifty)
        if norm_side == "SELL":
            roi = seller_roi_pct(ltp, val_target, lot_size=lot_size, margin=span_margin)
            profit = round((ltp - val_target) * lot_size, 2)
        else:
            roi = roi_percent(ltp, val_target)
            profit = profit_at_target(ltp, val_target, lot_size=lot_size)

    return {
        "break_even": be,
        "cost": cost,
        "value_at_target": val_target,
        "roi_pct": roi,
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


def break_even_pct(be: Optional[float], spot: Optional[float]) -> Optional[float]:
    """Return percentage distance from Nifty spot to break-even; None if missing."""
    if be is None or spot is None or spot <= 0:
        return None
    return round(abs(be - spot) / spot * 100.0, 2)


def classify_option(
    be_pct: Optional[float],
    roi_pct: Optional[float],
    be_min: float = 10.0,
    roi_min: float = 6.0,
    side: str = "BUY",
    margin: Optional[float] = None,
) -> str:
    """Classify an option contract as QUALIFIED, PARTIAL, REJECTED, or NO DATA.

    In SELL mode, if margin is missing (None), returns NO DATA instead of REJECTED.
    In BUY mode, if BE % is below be_min and ROI % is None, returns REJECTED immediately.
    """
    norm_side = side.strip().upper()
    if norm_side == "SELL" and margin is None:
        return "NO DATA"
    if be_pct is None:
        return "NO DATA"
    be_ok = be_pct >= be_min
    if roi_pct is None:
        return "REJECTED" if not be_ok else "NO DATA"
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
