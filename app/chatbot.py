"""WAHA webhook verification and Groq tool-calling assistant (records & alerts only)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import serialize_alerts_payload, upsert_alert_rule
from app.config import settings
from app.investments import serialize_investments_payload
from app.models import Investment, PendingChatAction, ProcessedWebhookMessage, WatchlistItem
from app.watchlist import serialize_watchlist_payload

logger = logging.getLogger(__name__)
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

SYSTEM_PROMPT = (
    "You are a concise personal assistant for A.G Quant Trading's Indian F&O options record-keeping dashboard. "
    "Records and alerts only: NEVER give buy/sell advice, NEVER recommend trades, and NEVER place orders. "
    "ALWAYS call tools to read investments, P/L, watchlist, or alerts, and quote ONLY numbers returned by tools. "
    "If the user asks to add or change an alert rule, call propose_alert_rule and ask them to reply YES to confirm."
)

GROQ_TOOLS: list[dict[str, Any]] = [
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


def _execute_tool(db: Session, channel_key: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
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
