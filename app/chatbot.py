"""WAHA webhook verification and Groq tool-calling assistant (records & alerts only)."""

from __future__ import annotations

from datetime import datetime
import hashlib
import hmac
import json
import logging
from typing import Any, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import serialize_alerts_payload, upsert_alert_rule
from app.calc import (
    be_move_pct,
    break_even,
    classify_option,
    compute_option_metrics,
    estimate_roundtrip_charges,
    is_price_suspect,
    margin_required,
)
from app.config import settings
from app.investments import serialize_investments_payload
from app.market_hours import IST, is_market_open, is_price_old, market_status_label
from app.models import (
    Investment,
    PendingChatAction,
    ProcessedWebhookMessage,
    StockOptionRow,
    WatchlistItem,
)
from app.watchlist import serialize_watchlist_payload

logger = logging.getLogger(__name__)
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

SYSTEM_PROMPT = (
    "You are a concise personal assistant for A.G Quant Trading's Indian F&O options dashboard "
    "(covering /stocks screener, /investments, watchlists, alerts, and /settings). "
    "Records and screener data only: NEVER give buy/sell advice, NEVER recommend trades, and NEVER place orders. "
    "ALWAYS call tools to read dashboard screener rows, market status, investments, P/L, watchlist, or alerts, "
    "and quote ONLY numbers returned by tools. "
    "If the user asks to add or change an alert rule, call propose_alert_rule and ask them to reply YES to confirm."
)

GROQ_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_dashboard_summary",
            "description": (
                "Get live/saved /stocks dashboard summary: market status, qualified count, best ROI, "
                "best net profit, and top matching stock/index option contracts (optionally filtered by symbol, side, or CE/PE)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Optional stock or index symbol e.g. INFY, NIFTY"},
                    "side": {"type": "string", "enum": ["BUY", "SELL"]},
                    "option_type": {"type": "string", "enum": ["ALL", "CE", "PE"]},
                    "limit": {"type": "integer", "description": "Max rows to return (default 8, max 20)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_investments_summary",
            "description": "Get all recorded investments with current P/L, P/L %, entry price, and days left.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_watchlist_summary",
            "description": "Get all named watchlists and watched stocks/contracts with latest price and day change.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_alerts_summary",
            "description": "Get current per-item alert rules and recent triggered alert events.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_alert_rule",
            "description": "Propose adding or updating an alert rule. Does NOT save until user replies YES.",
            "parameters": {
                "type": "object",
                "properties": {
                    "item_kind": {"type": "string", "enum": ["INVESTMENT", "WATCHLIST"]},
                    "item_id": {"type": "integer"},
                    "enabled": {"type": "boolean"},
                    "loss_pct": {"type": "number"},
                    "price_source": {"type": "string", "enum": ["OPTION", "STOCK"]},
                    "target_price": {"type": "number"},
                    "stop_loss_price": {"type": "number"},
                    "expiry_days": {"type": "integer"},
                },
                "required": ["item_kind", "item_id"],
            },
        },
    },
]


def verify_waha_hmac(raw_body: bytes, signature: Optional[str], secret: Optional[str] = None) -> bool:
    """Verify WAHA X-Webhook-Hmac (HMAC-SHA512 hex digest of raw request body)."""
    key = secret if secret is not None else settings.waha_hmac_key
    if not key or not signature:
        return False
    expected = hmac.new(key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected.lower(), signature.strip().lower())


def is_owner_sender(sender_jid: Optional[str], owner: Optional[str] = None) -> bool:
    """Return True only when sender phone digits match any number in WHATSAPP_OWNER."""
    owner_raw = owner if owner is not None else settings.whatsapp_owner
    sender_user = (sender_jid or "").split("@", 1)[0]
    sender_digits = "".join(ch for ch in sender_user if ch.isdigit())
    if not owner_raw or not sender_digits:
        return False
    for entry in str(owner_raw).split(","):
        owner_digits = "".join(ch for ch in entry if ch.isdigit())
        if not owner_digits:
            continue
        if hmac.compare_digest(sender_digits, owner_digits):
            return True
        if len(sender_digits) >= 10 and len(owner_digits) >= 10:
            if hmac.compare_digest(sender_digits[-10:], owner_digits[-10:]):
                return True
    return False


def mark_webhook_message_processed(db: Session, message_id: str) -> bool:
    """Return True if message_id is new and recorded; False if duplicate."""
    if not message_id:
        return False
    existing = db.execute(
        select(ProcessedWebhookMessage).where(ProcessedWebhookMessage.message_id == message_id)
    ).scalar_one_or_none()
    if existing is not None:
        return False
    db.add(ProcessedWebhookMessage(message_id=message_id))
    db.commit()
    return True


def _get_dashboard_summary(
    db: Session,
    *,
    symbol: Optional[str] = None,
    side: str = "BUY",
    option_type: str = "ALL",
    limit: int = 8,
) -> dict[str, Any]:
    norm_side = side.strip().upper() if side and side.strip().upper() in ("BUY", "SELL") else "BUY"
    norm_type = option_type.strip().upper() if option_type and option_type.strip().upper() in ("CE", "PE") else "ALL"
    norm_sym = symbol.strip().upper() if symbol and symbol.strip() and symbol.strip().upper() != "ALL" else None
    safe_limit = max(1, min(int(limit or 8), 20))
    today_ist = datetime.now(IST).date().isoformat()

    q = select(StockOptionRow).where(StockOptionRow.expiry >= today_ist)
    if norm_sym:
        q = q.where(StockOptionRow.symbol == norm_sym)
    if norm_type != "ALL":
        q = q.where(StockOptionRow.option_type == norm_type)
    rows_db = list(db.execute(q).scalars())

    index_syms = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"}
    computed: list[dict[str, Any]] = []
    qualified_count = 0
    best_roi_pct: Optional[float] = None
    best_roi_label: Optional[str] = None
    best_net_profit: Optional[float] = None
    best_net_profit_label: Optional[str] = None

    for r in rows_db:
        if r.ltp is None or r.spot_price is None or not r.lot_size or r.lot_size <= 0:
            continue
        if r.ltp < settings.min_ltp:
            continue
        if is_price_suspect(r.option_type, r.strike, r.ltp, r.spot_price):
            continue
        move_pct = settings.index_default_move_pct if r.symbol in index_syms else settings.default_move_pct
        if norm_side == "SELL":
            target = r.spot_price
        else:
            factor = 1.0 + move_pct / 100.0 if r.option_type == "CE" else 1.0 - move_pct / 100.0
            target = round(r.spot_price * factor, 2)
        margin = margin_required(norm_side, r.ltp, lot_size=r.lot_size, span_margin=None)
        metrics = compute_option_metrics(
            option_type=r.option_type,
            strike=r.strike,
            ltp=r.ltp,
            nifty_spot=r.spot_price,
            target_nifty=target,
            lot_size=r.lot_size,
            side=norm_side,
            span_margin=None,
        )
        be_val = metrics["break_even"]
        b_pct_raw = be_move_pct(r.option_type, be_val, r.spot_price)
        profit_val = metrics["profit"]
        roi_raw = metrics["roi_pct_raw"]
        net_profit_val = None
        net_roi_val = None
        net_roi_raw = None
        if profit_val is not None and margin is not None and margin > 0:
            exit_amt = (metrics["value_at_target"] or 0.0) * r.lot_size
            charges = estimate_roundtrip_charges(
                r.ltp * r.lot_size,
                exit_amt,
                brokerage_per_order=settings.charges_brokerage_per_order,
                side=norm_side,
                stt_sell_pct=settings.charges_stt_sell_pct,
                nse_txn_pct=settings.charges_nse_txn_pct,
                sebi_pct=settings.charges_sebi_pct,
                stamp_buy_pct=settings.charges_stamp_buy_pct,
                gst_pct=settings.charges_gst_pct,
            )
            net_prof_raw = profit_val - charges
            net_profit_val = round(net_prof_raw, 2)
            net_roi_raw = net_prof_raw / margin * 100.0
            net_roi_val = round(net_roi_raw, 2)

        is_old = is_price_old(r.ltp_updated_at or r.updated_at, stale_minutes=settings.stale_minutes)
        roi_warn = bool(metrics["roi_pct"] is not None and metrics["roi_pct"] > settings.roi_warn_pct)
        cls = classify_option(
            b_pct_raw,
            net_roi_raw if net_roi_raw is not None else roi_raw,
            be_min=settings.be_min_pct,
            roi_min=settings.roi_min_pct,
            side=norm_side,
            margin=margin,
            be_max=settings.be_max_pct,
        )
        if cls == "QUALIFIED" and (is_old or roi_warn):
            cls = "PARTIAL"
        if cls == "QUALIFIED":
            qualified_count += 1
        eff_roi = net_roi_val if net_roi_val is not None else metrics["roi_pct"]
        eff_prof = net_profit_val if net_profit_val is not None else profit_val
        label = f"{r.symbol} {int(r.strike) if r.strike == int(r.strike) else r.strike} {r.option_type}"
        if not (is_old or roi_warn):
            if eff_roi is not None and (best_roi_pct is None or eff_roi > best_roi_pct):
                best_roi_pct = eff_roi
                best_roi_label = label
            if eff_prof is not None and (best_net_profit is None or eff_prof > best_net_profit):
                best_net_profit = eff_prof
                best_net_profit_label = label

        computed.append(
            {
                "symbol": r.symbol,
                "expiry": r.expiry,
                "spot": r.spot_price,
                "strike": r.strike,
                "option_type": r.option_type,
                "ltp": r.ltp,
                "be": be_val,
                "be_pct": round(b_pct_raw, 2) if b_pct_raw is not None else None,
                "net_roi_pct": eff_roi,
                "net_profit": eff_prof,
                "cost_or_margin": margin,
                "classification": cls,
                "settlement": "cash" if r.symbol in index_syms else "physical",
            }
        )

    rank_map = {"QUALIFIED": 0, "PARTIAL": 1, "REJECTED": 2, "NO DATA": 3}
    computed.sort(
        key=lambda x: (
            rank_map.get(x["classification"], 9),
            -(x["net_roi_pct"] if x["net_roi_pct"] is not None else -1e9),
            x["symbol"],
            x["strike"],
        )
    )
    return {
        "market_open": is_market_open(),
        "market_label": market_status_label(),
        "side": norm_side,
        "total_contracts": len(computed),
        "qualified_count": qualified_count,
        "best_roi_pct": best_roi_pct,
        "best_roi_label": best_roi_label,
        "best_net_profit": best_net_profit,
        "best_net_profit_label": best_net_profit_label,
        "top_rows": computed[:safe_limit],
    }


def _execute_tool(db: Session, channel_key: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "get_dashboard_summary":
        return _get_dashboard_summary(
            db,
            symbol=args.get("symbol"),
            side=args.get("side") or "BUY",
            option_type=args.get("option_type") or "ALL",
            limit=args.get("limit") or 8,
        )
    if name == "get_investments_summary":
        data = serialize_investments_payload(db)
        return {"investments": data["investments"]}
    if name == "get_watchlist_summary":
        data = serialize_watchlist_payload(db)
        return {"watchlists": data["watchlists"], "items": data["items"]}
    if name == "get_alerts_summary":
        return serialize_alerts_payload(db)
    if name == "propose_alert_rule":
        kind = str(args.get("item_kind", "")).strip().upper()
        item_id = int(args.get("item_id", 0))
        if kind == "INVESTMENT":
            item = db.get(Investment, item_id)
        elif kind == "WATCHLIST":
            item = db.get(WatchlistItem, item_id)
        else:
            return {"error": "item_kind must be INVESTMENT or WATCHLIST"}
        if item is None:
            return {"error": f"{kind} #{item_id} not found"}

        payload = {
            "item_kind": kind,
            "item_id": item_id,
            "enabled": bool(args.get("enabled", True)),
            "loss_pct": args.get("loss_pct", 20.0),
            "price_source": str(args.get("price_source", "OPTION")).upper(),
            "target_price": args.get("target_price"),
            "stop_loss_price": args.get("stop_loss_price"),
            "expiry_days": int(args.get("expiry_days", 3)),
        }
        summary = (
            f"Update {kind} #{item_id} ({item.symbol}) alert: "
            f"loss={payload['loss_pct']}%, source={payload['price_source']}, "
            f"target={payload['target_price']}, sl={payload['stop_loss_price']}, "
            f"expiry_days={payload['expiry_days']}"
        )
        pending = db.get(PendingChatAction, channel_key)
        if pending is None:
            pending = PendingChatAction(
                channel_key=channel_key,
                action_type="UPSERT_ALERT_RULE",
                payload_json=json.dumps(payload),
                summary=summary,
            )
            db.add(pending)
        else:
            pending.action_type = "UPSERT_ALERT_RULE"
            pending.payload_json = json.dumps(payload)
            pending.summary = summary
        db.commit()
        return {"status": "awaiting_confirmation", "summary": summary, "instruction": "Ask user to reply YES to save."}
    return {"error": f"Unknown tool {name}"}


def _confirm_pending_action(db: Session, channel_key: str) -> Optional[str]:
    pending = db.get(PendingChatAction, channel_key)
    if pending is None:
        return None
    if pending.action_type == "UPSERT_ALERT_RULE":
        p = json.loads(pending.payload_json)
        upsert_alert_rule(
            db,
            p["item_kind"],
            int(p["item_id"]),
            enabled=bool(p.get("enabled", True)),
            loss_pct=p.get("loss_pct"),
            price_source=p.get("price_source", "OPTION"),
            target_price=p.get("target_price"),
            stop_loss_price=p.get("stop_loss_price"),
            expiry_days=int(p.get("expiry_days", 3)),
        )
    summary = pending.summary
    db.delete(pending)
    db.commit()
    return f"Saved: {summary}"


async def handle_chat_message(
    db: Session,
    *,
    channel_key: str,
    text: str,
    groq_api_key: Optional[str] = None,
    groq_model: Optional[str] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> str:
    """Process a user chat message using Groq tool calling and YES-gated saves."""
    clean = (text or "").strip()
    if not clean:
        return "Please enter a message."

    if clean.upper() == "YES":
        confirmed = _confirm_pending_action(db, channel_key)
        if confirmed:
            return confirmed

    api_key = groq_api_key if groq_api_key is not None else settings.groq_api_key
    model = groq_model or settings.groq_model or "llama-3.3-70b-versatile"
    if not api_key:
        return "GROQ_API_KEY is not configured in .env."

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": clean},
    ]
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=20.0)
    try:
        for _ in range(4):
            resp = await http.post(
                GROQ_CHAT_URL,
                headers=headers,
                json={"model": model, "messages": messages, "tools": GROQ_TOOLS, "tool_choice": "auto"},
            )
            if resp.status_code >= 400:
                logger.warning("Groq API error: HTTP %s", resp.status_code)
                return f"Chat service unavailable (HTTP {resp.status_code})."
            msg = resp.json()["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return (msg.get("content") or "").strip() or "Done."

            messages.append(msg)
            for tc in tool_calls:
                fn = tc.get("function") or {}
                fn_name = fn.get("name", "")
                try:
                    fn_args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    fn_args = {}
                result = _execute_tool(db, channel_key, fn_name, fn_args)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": json.dumps(result),
                    }
                )
        return "Could not complete request."
    except Exception as exc:
        logger.warning("Groq chat error: %s", exc)
        return "Chat service error. Please try again."
    finally:
        if owns_client:
            await http.aclose()
