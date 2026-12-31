"""WAHA WhatsApp sender, retry-without-duplicates delivery, and 4:00 PM IST daily summary."""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import record_alert_event_once
from app.config import settings
from app.investments import is_trading_day, serialize_investments_payload
from app.market_hours import IST
from app.models import AlertEvent
from app.watchlist import serialize_watchlist_payload

logger = logging.getLogger(__name__)
DAILY_SUMMARY_TIME = time(16, 0)


def normalize_chat_id(phone_or_jid: str) -> str:
    """Convert phone number like '9198XXXXXXXX' to WAHA chatId '9198XXXXXXXX@c.us'."""
    raw = (phone_or_jid or "").strip()
    if not raw:
        return ""
    if "@" in raw:
        return raw
    digits = "".join(ch for ch in raw if ch.isdigit())
    return f"{digits}@c.us" if digits else ""


async def send_waha_text(
    text: str,
    chat_id: Optional[str] = None,
    *,
    waha_url: Optional[str] = None,
    api_key: Optional[str] = None,
    session: Optional[str] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> tuple[bool, str]:
    """Send a WhatsApp message via WAHA POST /api/sendText with X-Api-Key."""
    base = (waha_url or settings.waha_url or "").rstrip("/")
    key = api_key if api_key is not None else settings.waha_api_key
    sess = session or settings.waha_session or "default"
    default_owner = (settings.whatsapp_owner or "").split(",")[0].strip()
    target = normalize_chat_id(chat_id or default_owner)

    if not base or not key or not target:
        return False, "WAHA_URL, WAHA_API_KEY, or WHATSAPP_OWNER not configured"

    url = f"{base}/api/sendText"
    headers = {"X-Api-Key": key, "Content-Type": "application/json"}
    payload = {"session": sess, "chatId": target, "text": text}

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http.post(url, headers=headers, json=payload)
        if 200 <= resp.status_code < 300:
            logger.info("WAHA sendText succeeded (%s)", resp.status_code)
            return True, f"HTTP {resp.status_code}"
        logger.warning("WAHA sendText failed: HTTP %s", resp.status_code)
        return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        logger.warning("WAHA sendText error: %s", exc)
        return False, str(exc)[:150]
    finally:
        if owns_client:
            await http.aclose()


async def deliver_pending_alerts(
    db: Session,
    client: Optional[httpx.AsyncClient] = None,
    *,
    waha_url: Optional[str] = None,
    api_key: Optional[str] = None,
    session: Optional[str] = None,
    owner: Optional[str] = None,
) -> tuple[int, int]:
    """Send PENDING/FAILED AlertEvents via WAHA without duplicating already-SENT events."""
    pending = db.execute(
        select(AlertEvent)
        .where(AlertEvent.delivery_status.in_(("PENDING", "FAILED")))
        .order_by(AlertEvent.id.asc())
    ).scalars().all()

    sent_cnt = 0
    fail_cnt = 0
    for ev in pending:
        if ev.delivery_status == "SENT":
            continue
        if ev.delivery_status == "FAILED" and ev.created_at:
            made = ev.created_at if ev.created_at.tzinfo else ev.created_at.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - made > timedelta(hours=1):
                continue
        ok, _ = await send_waha_text(
            ev.message,
            chat_id=owner,
            waha_url=waha_url,
            api_key=api_key,
            session=session,
            client=client,
        )
        if ok:
            ev.delivery_status = "SENT"
            ev.sent_at = datetime.now(timezone.utc)
            sent_cnt += 1
        else:
            ev.delivery_status = "FAILED"
            fail_cnt += 1
    db.commit()
    return sent_cnt, fail_cnt


def build_daily_summary_text(db: Session, now_ist: Optional[datetime] = None) -> str:
    """Build the 4:00 PM IST summary from DB investments, watchlist, and today's alerts."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    today_str = cur_dt.date().isoformat()
    data_time = cur_dt.strftime("%d %b %Y, %I:%M %p IST")

    inv_payload = serialize_investments_payload(db, now_ist=cur_dt)
    open_invs = [i for i in inv_payload["investments"] if i["status"] == "OPEN"]
    inv_snaps = inv_payload["snapshots"]

    wl_payload = serialize_watchlist_payload(db, now_ist=cur_dt)
    active_wl = [w for w in wl_payload["items"] if w["status"] == "ACTIVE"]

    today_alerts = db.execute(
        select(AlertEvent)
        .where(AlertEvent.event_type != "DAILY_SUMMARY")
        .order_by(AlertEvent.id.desc())
        .limit(20)
    ).scalars().all()
    alerts_today = [
        a for a in today_alerts
        if a.created_at and a.created_at.astimezone(IST).date().isoformat() == today_str
    ]

    lines = [f"Daily Summary ({data_time})", ""]
    lines.append(f"Investments ({len(open_invs)} open):")
    if not open_invs:
        lines.append("- None")
    else:
        for inv in open_invs:
            snaps = inv_snaps.get(str(inv["id"]), [])
            day_chg_txt = "No data"
            if len(snaps) >= 2 and snaps[-1]["pnl"] is not None and snaps[-2]["pnl"] is not None:
                d_chg = snaps[-1]["pnl"] - snaps[-2]["pnl"]
                day_chg_txt = f"{'+' if d_chg >= 0 else '-'}₹{abs(d_chg):,.2f}"
            pnl_txt = (
                f"{'+' if inv['current_pnl'] >= 0 else '-'}₹{abs(inv['current_pnl']):,.2f} ({inv['current_pnl_pct']:+.2f}%)"
                if inv["current_pnl"] is not None and inv["current_pnl_pct"] is not None
                else "No data"
            )
            lines.append(
                f"- {inv['symbol']} {int(inv['strike']) if float(inv['strike']).is_integer() else inv['strike']} {inv['option_type']} ({inv['side']}): P/L {pnl_txt} | Day {day_chg_txt}"
            )

    lines.append("")
    lines.append(f"Watchlist ({len(active_wl)} active):")
    if not active_wl:
        lines.append("- None")
    else:
        for w in active_wl[:10]:
            lbl = f"{w['symbol']} (EQ)" if w["item_type"] == "STOCK" else f"{w['symbol']} {int(w['strike']) if float(w['strike']).is_integer() else w['strike']} {w['option_type']}"
            px = w["current_stock_price"] if w["item_type"] == "STOCK" else w["current_price"]
            px_txt = f"₹{px:,.2f}" if px is not None else "No data"
            chg_txt = f"{w['day_change_pct']:+.2f}%" if w["day_change_pct"] is not None else "No data"
            lines.append(f"- {lbl}: {px_txt} (Day {chg_txt})")

    lines.append("")
    lines.append(f"Alerts hit today ({len(alerts_today)}):")
    if not alerts_today:
        lines.append("- None")
    else:
        for a in alerts_today[:5]:
            lines.append(f"- {a.message}")

    return "\n".join(lines)


async def send_daily_summary_if_due(
    db: Session,
    now_ist: Optional[datetime] = None,
    client: Optional[httpx.AsyncClient] = None,
    *,
    waha_url: Optional[str] = None,
    api_key: Optional[str] = None,
    session: Optional[str] = None,
    owner: Optional[str] = None,
) -> bool:
    """At/after 16:00 IST on trading days, record and send the daily summary once."""
    cur_dt = now_ist.astimezone(IST) if now_ist is not None else datetime.now(IST)
    if not is_trading_day(cur_dt.date()) or cur_dt.time() < DAILY_SUMMARY_TIME:
        return False

    today_str = cur_dt.date().isoformat()
    dedupe_key = f"SYS:DAILY_SUMMARY:{today_str}"
    summary_text = build_daily_summary_text(db, now_ist=cur_dt)
    ev = record_alert_event_once(
        db,
        rule_id=None,
        item_kind="SYSTEM",
        item_id=0,
        event_type="DAILY_SUMMARY",
        dedupe_key=dedupe_key,
        message=summary_text,
    )
    db.commit()
    if ev is None:
        return False

    sent_cnt, _ = await deliver_pending_alerts(
        db,
        client=client,
        waha_url=waha_url,
        api_key=api_key,
        session=session,
        owner=owner,
    )
    return sent_cnt > 0
