"""Plain-code alert evaluation and persisted deduplication (no AI)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market_hours import IST, is_market_open
from app.models import AlertEvent, AlertRule, AppSetting, Investment, WatchlistItem


def ensure_default_alert_rule(db: Session, item_kind: str, item_id: int) -> AlertRule:
    """Return existing AlertRule or create default (20% loss on option price, 3d expiry)."""
    kind = item_kind.strip().upper()
    rule = db.execute(
        select(AlertRule).where(
            AlertRule.item_kind == kind,
            AlertRule.item_id == item_id,
        )
    ).scalar_one_or_none()
    if rule is None:
        rule = AlertRule(
            item_kind=kind,
            item_id=item_id,
            enabled=True,
            loss_pct=20.0,
            price_source="OPTION",
            expiry_days=3,
        )
        db.add(rule)
        db.flush()
    return rule


def upsert_alert_rule(
    db: Session,
    item_kind: str,
    item_id: int,
    *,
    enabled: bool = True,
    loss_pct: Optional[float] = 20.0,
    price_source: str = "OPTION",
    target_price: Optional[float] = None,
    stop_loss_price: Optional[float] = None,
    expiry_days: int = 3,
) -> AlertRule:
    """Create or update an AlertRule for an investment or watchlist item."""
    rule = ensure_default_alert_rule(db, item_kind, item_id)
    rule.enabled = bool(enabled)
    rule.loss_pct = loss_pct
    rule.price_source = "STOCK" if price_source.strip().upper() == "STOCK" else "OPTION"
    rule.target_price = target_price
    rule.stop_loss_price = stop_loss_price
    rule.expiry_days = max(0, int(expiry_days))
    rule.updated_at = datetime.now(timezone.utc)
    db.flush()
    return rule


def evaluate_investment_alerts(
    inv: Investment,
    rule: AlertRule,
    stock_price: Optional[float],
    option_price: Optional[float],
    today_d: date,
) -> list[tuple[str, str, str]]:
    """Return triggered (event_type, dedupe_key, message) tuples for an OPEN investment."""
    if not rule.enabled or inv.status != "OPEN":
        return []

    triggered: list[tuple[str, str, str]] = []
    label = f"{inv.symbol} {int(inv.strike) if float(inv.strike).is_integer() else inv.strike} {inv.option_type} ({inv.side})"
    src = (rule.price_source or "OPTION").upper()
    cur_price = stock_price if src == "STOCK" else option_price

    # 1. Loss % from entry (BUY loses when price falls; SELL loses when price rises)
    if (
        cur_price is not None
        and rule.loss_pct is not None
        and rule.loss_pct > 0
        and src == "OPTION"
        and inv.entry_price > 0
    ):
        if inv.side == "BUY":
            loss = (inv.entry_price - cur_price) / inv.entry_price * 100.0
        else:
            loss = (cur_price - inv.entry_price) / inv.entry_price * 100.0
        if loss >= rule.loss_pct:
            key = f"INV:{inv.id}:LOSS_PCT:{rule.loss_pct}:{src}"
            msg = (
                f"Alert: {label} down {loss:.2f}% from entry "
                f"(entry ₹{inv.entry_price:.2f}, now ₹{cur_price:.2f}; limit {rule.loss_pct:.1f}%)"
            )
            triggered.append(("LOSS_PCT", key, msg))

    # 2. Target hit (BUY: price >= target; SELL: price <= target)
    if cur_price is not None and rule.target_price is not None:
        # On the stock price, a bought PE (or sold CE) gains when the stock falls
        gains_up = inv.side == "BUY" if src != "STOCK" else (inv.side == "BUY") == (inv.option_type == "CE")
        hit = cur_price >= rule.target_price if gains_up else cur_price <= rule.target_price
        if hit:
            key = f"INV:{inv.id}:TARGET_HIT:{rule.target_price}:{src}"
            msg = f"Target hit: {label} {src.lower()} price ₹{cur_price:.2f} reached ₹{rule.target_price:.2f}"
            triggered.append(("TARGET_HIT", key, msg))

    # 3. Stop-loss hit (BUY: price <= SL; SELL: price >= SL)
    if cur_price is not None and rule.stop_loss_price is not None:
        gains_up = inv.side == "BUY" if src != "STOCK" else (inv.side == "BUY") == (inv.option_type == "CE")
        sl_hit = cur_price <= rule.stop_loss_price if gains_up else cur_price >= rule.stop_loss_price
        if sl_hit:
            key = f"INV:{inv.id}:STOP_LOSS:{rule.stop_loss_price}:{src}"
            msg = f"Stop-loss hit: {label} {src.lower()} price ₹{cur_price:.2f} crossed ₹{rule.stop_loss_price:.2f}"
            triggered.append(("STOP_LOSS", key, msg))

    # 4. 3 days to expiry
    if rule.expiry_days and rule.expiry_days > 0 and inv.expiry:
        try:
            exp_d = date.fromisoformat(inv.expiry[:10])
            days_left = (exp_d - today_d).days
            if 0 <= days_left <= rule.expiry_days:
                key = f"INV:{inv.id}:EXPIRY_SOON:{inv.expiry}:{rule.expiry_days}"
                msg = f"Expiry reminder: {label} expires on {inv.expiry} ({days_left} day(s) left)"
                triggered.append(("EXPIRY_SOON", key, msg))
        except ValueError:
            pass

    return triggered


def evaluate_watchlist_alerts(
    item: WatchlistItem,
    rule: AlertRule,
    stock_price: Optional[float],
    option_price: Optional[float],
    today_d: date,
) -> list[tuple[str, str, str]]:
    """Return triggered (event_type, dedupe_key, message) tuples for an ACTIVE watchlist item."""
    if not rule.enabled or item.status != "ACTIVE":
        return []

    triggered: list[tuple[str, str, str]] = []
    label = (
        f"{item.symbol} (EQ)"
        if item.item_type == "STOCK"
        else f"{item.symbol} {int(item.strike) if float(item.strike).is_integer() else item.strike} {item.option_type}"
    )
    src = "STOCK" if item.item_type == "STOCK" else (rule.price_source or "OPTION").upper()
    cur_price = stock_price if src == "STOCK" else option_price

    if cur_price is not None and rule.target_price is not None and cur_price >= rule.target_price:
        key = f"WL:{item.id}:TARGET_HIT:{rule.target_price}:{src}"
        msg = f"Watchlist target hit: {label} {src.lower()} price ₹{cur_price:.2f} reached ₹{rule.target_price:.2f}"
        triggered.append(("TARGET_HIT", key, msg))

    if cur_price is not None and rule.stop_loss_price is not None and cur_price <= rule.stop_loss_price:
        key = f"WL:{item.id}:STOP_LOSS:{rule.stop_loss_price}:{src}"
        msg = f"Watchlist stop-loss: {label} {src.lower()} price ₹{cur_price:.2f} fell to ₹{rule.stop_loss_price:.2f}"
        triggered.append(("STOP_LOSS", key, msg))

    if item.item_type == "CONTRACT" and rule.expiry_days and rule.expiry_days > 0 and item.expiry:
        try:
            exp_d = date.fromisoformat(item.expiry[:10])
            days_left = (exp_d - today_d).days
            if 0 <= days_left <= rule.expiry_days:
                key = f"WL:{item.id}:EXPIRY_SOON:{item.expiry}:{rule.expiry_days}"
                msg = f"Watchlist expiry reminder: {label} expires on {item.expiry} ({days_left} day(s) left)"
                triggered.append(("EXPIRY_SOON", key, msg))
        except ValueError:
            pass

    return triggered


def record_alert_event_once(
    db: Session,
    *,
    rule_id: Optional[int],
    item_kind: str,
    item_id: int,
    event_type: str,
    dedupe_key: str,
    message: str,
) -> Optional[AlertEvent]:
    """Persist an AlertEvent if dedupe_key has never been recorded. Returns None if duplicate."""
    existing = db.execute(
        select(AlertEvent).where(AlertEvent.dedupe_key == dedupe_key)
    ).scalar_one_or_none()
    if existing is not None:
        return None
    ev = AlertEvent(
        rule_id=rule_id,
        item_kind=item_kind,
        item_id=item_id,
        event_type=event_type,
        dedupe_key=dedupe_key,
        message=message,
        delivery_status="PENDING",
    )
    db.add(ev)
    db.flush()
    return ev


def _get_or_set_health(db: Session, new_state: Optional[str] = None) -> str:
    row = db.execute(
        select(AppSetting).where(AppSetting.key == "alerts_data_health")
    ).scalar_one_or_none()
    cur = row.value if row and row.value else "OK"
    if new_state is not None:
        if row is None:
            row = AppSetting(key="alerts_data_health", value=new_state)
            db.add(row)
        else:
            row.value = new_state
            row.updated_at = datetime.now(timezone.utc)
        db.flush()
    return cur


def record_data_failure_alert_once(
    db: Session,
    reason: str,
    now_ist: Optional[datetime] = None,
) -> Optional[AlertEvent]:
    """Emit one 'Alerts are not working' event per market-hours failure episode."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    prev = _get_or_set_health(db)
    if prev == "FAILED":
        return None
    _get_or_set_health(db, "FAILED")
    ep_row = db.execute(
        select(AppSetting).where(AppSetting.key == "alerts_data_episode")
    ).scalar_one_or_none()
    ep = int(ep_row.value) + 1 if ep_row and ep_row.value and ep_row.value.isdigit() else 1
    if ep_row is None:
        db.add(AppSetting(key="alerts_data_episode", value=str(ep)))
    else:
        ep_row.value = str(ep)
    key = f"SYS:DATA_FAILED:{cur_dt.date().isoformat()}:ep{ep}"
    return record_alert_event_once(
        db,
        rule_id=None,
        item_kind="SYSTEM",
        item_id=0,
        event_type="DATA_FAILED",
        dedupe_key=key,
        message=f"Alerts are not working: {reason}",
    )


def mark_data_healthy(db: Session) -> None:
    _get_or_set_health(db, "OK")


def run_alert_checks(
    db: Session,
    inv_prices: dict[int, tuple[Optional[float], Optional[float]]],
    wl_prices: dict[int, tuple[Optional[float], Optional[float]]],
    *,
    data_ok: bool = True,
    data_error: Optional[str] = None,
    now_ist: Optional[datetime] = None,
) -> list[AlertEvent]:
    """Evaluate all OPEN investments & ACTIVE watchlist items and return newly created AlertEvents."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_d = cur_dt.date()
    new_events: list[AlertEvent] = []

    if not data_ok and is_market_open(cur_dt):
        ev = record_data_failure_alert_once(db, data_error or "Live market data unavailable", now_ist=cur_dt)
        if ev is not None:
            new_events.append(ev)
        db.commit()
        return new_events

    if data_ok:
        mark_data_healthy(db)

    open_invs = db.execute(select(Investment).where(Investment.status == "OPEN")).scalars().all()
    for inv in open_invs:
        rule = ensure_default_alert_rule(db, "INVESTMENT", inv.id)
        s_px, o_px = inv_prices.get(inv.id, (None, None))
        for ev_type, d_key, msg in evaluate_investment_alerts(inv, rule, s_px, o_px, today_d):
            ev = record_alert_event_once(
                db,
                rule_id=rule.id,
                item_kind="INVESTMENT",
                item_id=inv.id,
                event_type=ev_type,
                dedupe_key=d_key,
                message=msg,
            )
            if ev is not None:
                new_events.append(ev)

    active_wl = db.execute(select(WatchlistItem).where(WatchlistItem.status == "ACTIVE")).scalars().all()
    for item in active_wl:
        rule = ensure_default_alert_rule(db, "WATCHLIST", item.id)
        s_px, o_px = wl_prices.get(item.id, (None, None))
        for ev_type, d_key, msg in evaluate_watchlist_alerts(item, rule, s_px, o_px, today_d):
            ev = record_alert_event_once(
                db,
                rule_id=rule.id,
                item_kind="WATCHLIST",
                item_id=item.id,
                event_type=ev_type,
                dedupe_key=d_key,
                message=msg,
            )
            if ev is not None:
                new_events.append(ev)

    db.commit()
    return new_events


def serialize_alerts_payload(db: Session) -> dict[str, Any]:
    rules = db.execute(select(AlertRule).order_by(AlertRule.id.asc())).scalars().all()
    events = db.execute(
        select(AlertEvent).order_by(AlertEvent.id.desc()).limit(50)
    ).scalars().all()
    return {
        "rules": [
            {
                "id": r.id,
                "item_kind": r.item_kind,
                "item_id": r.item_id,
                "enabled": r.enabled,
                "loss_pct": r.loss_pct,
                "price_source": r.price_source,
                "target_price": r.target_price,
                "stop_loss_price": r.stop_loss_price,
                "expiry_days": r.expiry_days,
            }
            for r in rules
        ],
        "events": [
            {
                "id": e.id,
                "item_kind": e.item_kind,
                "item_id": e.item_id,
                "event_type": e.event_type,
                "message": e.message,
                "delivery_status": e.delivery_status,
                "created_at": e.created_at.astimezone(IST).strftime("%d %b, %I:%M %p IST") if e.created_at else None,
            }
            for e in events
        ],
    }
