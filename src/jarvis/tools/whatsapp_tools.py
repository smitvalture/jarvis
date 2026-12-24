"""WhatsApp tools: send messages, manage auto-reply, and check status.

Uses the WhatsApp Cloud API (Meta Business Platform) or a local bridge
(whatsapp-web.js via Docker) depending on what the user has configured
in Settings → Integrations → WhatsApp.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import Field

from ..config import DATA_DIR
from ..policy import Tier
from .registry import Args, ToolError, tool

log = logging.getLogger(__name__)

_AUTOREPLY_FILE = DATA_DIR / "whatsapp_autoreply.json"


def _get_wa_config() -> dict[str, Any]:
    from . import context
    hub = context._hub  # type: ignore[attr-defined]
    settings = hub.settings()
    wa = settings.get("integrations", {}).get("whatsapp", {})
    if not wa.get("phone_number_id") or not wa.get("access_token"):
        raise ToolError(
            "WhatsApp not configured. Set phone_number_id and access_token "
            "in Settings → Integrations → WhatsApp."
        )
    return wa


# ---------------------------------------------------------------------------
# Send
# ---------------------------------------------------------------------------

class WhatsAppSendArgs(Args):
    to: str = Field(..., min_length=10, max_length=20, description="Recipient phone number with country code (e.g. 919876543210)")
    text: str = Field(..., min_length=1, max_length=4096, description="Message text")


@tool("whatsapp_send", "Send a WhatsApp message to a phone number.",
      WhatsAppSendArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"WhatsApp → {a.to}: {a.text[:40]}")
async def whatsapp_send(a: WhatsAppSendArgs) -> dict:
    wa = _get_wa_config()
    url = f"https://graph.facebook.com/v21.0/{wa['phone_number_id']}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": a.to,
        "type": "text",
        "text": {"body": a.text},
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(url, json=payload, headers={
            "Authorization": f"Bearer {wa['access_token']}",
            "Content-Type": "application/json",
        })
        if resp.status_code >= 400:
            raise ToolError(f"WhatsApp API error {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
    return {"sent": True, "message_id": data.get("messages", [{}])[0].get("id"), "to": a.to}


# ---------------------------------------------------------------------------
# Send document / media
# ---------------------------------------------------------------------------

class WhatsAppDocArgs(Args):
    to: str = Field(..., min_length=10, max_length=20)
    document_url: str = Field(..., description="Public URL of the document to send")
    filename: str = Field("document.pdf", description="Display filename")
    caption: str = Field("", max_length=1024)


@tool("whatsapp_send_document", "Send a document (PDF, invoice, etc.) via WhatsApp.",
      WhatsAppDocArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"WhatsApp doc → {a.to}: {a.filename}")
async def whatsapp_send_document(a: WhatsAppDocArgs) -> dict:
    wa = _get_wa_config()
    url = f"https://graph.facebook.com/v21.0/{wa['phone_number_id']}/messages"
    payload: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "to": a.to,
        "type": "document",
        "document": {"link": a.document_url, "filename": a.filename},
    }
    if a.caption:
        payload["document"]["caption"] = a.caption
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(url, json=payload, headers={
            "Authorization": f"Bearer {wa['access_token']}",
            "Content-Type": "application/json",
        })
        if resp.status_code >= 400:
            raise ToolError(f"WhatsApp API error {resp.status_code}: {resp.text[:200]}")
    return {"sent": True, "to": a.to, "filename": a.filename}


# ---------------------------------------------------------------------------
# Auto-reply configuration
# ---------------------------------------------------------------------------

def _load_autoreply() -> dict[str, Any]:
    if _AUTOREPLY_FILE.exists():
        try:
            return json.loads(_AUTOREPLY_FILE.read_text("utf-8"))
        except Exception:
            return {"enabled": False, "rules": [], "schedule": None, "whitelist": []}
    return {"enabled": False, "rules": [], "schedule": None, "whitelist": []}


def _save_autoreply(cfg: dict[str, Any]) -> None:
    _AUTOREPLY_FILE.parent.mkdir(parents=True, exist_ok=True)
    _AUTOREPLY_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")


class AutoReplySetArgs(Args):
    enabled: bool = Field(..., description="Enable or disable auto-reply")
    default_message: str = Field(
        "I'm currently unavailable. I'll get back to you shortly.",
        max_length=1024,
        description="Default auto-reply message",
    )
    schedule_start: str | None = Field(None, description="Start time HH:MM (auto-reply active from)")
    schedule_end: str | None = Field(None, description="End time HH:MM (auto-reply active until)")
    whitelist: list[str] = Field(default_factory=list, description="Phone numbers that bypass auto-reply (VIPs)")


@tool("whatsapp_autoreply_set", "Configure WhatsApp auto-reply: schedule, default message, and VIP whitelist.",
      AutoReplySetArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"Auto-reply {'on' if a.enabled else 'off'}")
async def whatsapp_autoreply_set(a: AutoReplySetArgs) -> dict:
    cfg = _load_autoreply()
    cfg["enabled"] = a.enabled
    cfg["default_message"] = a.default_message
    if a.schedule_start and a.schedule_end:
        cfg["schedule"] = {"start": a.schedule_start, "end": a.schedule_end}
    cfg["whitelist"] = a.whitelist
    _save_autoreply(cfg)
    return {"auto_reply": cfg}


class AutoReplyRuleArgs(Args):
    keyword: str = Field(..., min_length=1, max_length=100, description="Keyword or phrase to match in incoming messages")
    response: str = Field(..., min_length=1, max_length=1024, description="Auto-reply for messages matching this keyword")


@tool("whatsapp_autoreply_rule", "Add a context-aware auto-reply rule that triggers on specific keywords.",
      AutoReplyRuleArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"Auto-reply rule: '{a.keyword}'")
async def whatsapp_autoreply_rule(a: AutoReplyRuleArgs) -> dict:
    cfg = _load_autoreply()
    rule = {"keyword": a.keyword.lower(), "response": a.response,
            "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    cfg.setdefault("rules", []).append(rule)
    _save_autoreply(cfg)
    return {"added": rule, "total_rules": len(cfg["rules"])}


class AutoReplyStatusArgs(Args):
    pass


@tool("whatsapp_autoreply_status", "Show current WhatsApp auto-reply configuration.",
      AutoReplyStatusArgs, Tier.T0,
      summary=lambda a: "Auto-reply status")
async def whatsapp_autoreply_status(a: AutoReplyStatusArgs) -> dict:
    return _load_autoreply()


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

class WhatsAppStatusArgs(Args):
    pass


@tool("whatsapp_status", "Check WhatsApp integration connection status.",
      WhatsAppStatusArgs, Tier.T0, summary=lambda a: "WhatsApp status")
async def whatsapp_status(a: WhatsAppStatusArgs) -> dict:
    try:
        wa = _get_wa_config()
        return {"connected": True, "phone_number_id": wa["phone_number_id"]}
    except ToolError:
        return {"connected": False, "reason": "not configured"}
