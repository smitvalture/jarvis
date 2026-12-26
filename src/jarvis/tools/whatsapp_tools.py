"""WhatsApp tools: write a message, manage auto-reply rules.

A message is prepared in the user's own WhatsApp app, chat and text filled in, and the user presses Send there. That
needs no account with Meta and no keys. (Sending without the app takes a WhatsApp Business account; Jarvis has no place
to set one up.)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any
from urllib.parse import quote

from pydantic import Field

from .. import host
from ..config import DATA_DIR
from ..policy import Tier
from .registry import Args, ToolError, tool

log = logging.getLogger(__name__)

_AUTOREPLY_FILE = DATA_DIR / "whatsapp_autoreply.json"


async def _prepare(to: str, text: str) -> dict:
    number = re.sub(r"\D", "", to).removeprefix("00")
    if to.strip() and not 8 <= len(number) <= 15:
        raise ToolError("That is no phone number with a country code. Leave it empty and the user picks the chat in WhatsApp.")
    link = "whatsapp://send?" + (f"phone={number}&" if number else "") + f"text={quote(text, safe='')}"
    try:
        await asyncio.to_thread(host.open_uri, link)
    except OSError as exc:
        raise ToolError("WhatsApp could not be opened. The WhatsApp app has to be installed on this computer.") from exc
    return {"sent": False, "opened": "WhatsApp, with the message filled in", "to": number or None,
            "next": "The user presses Send in WhatsApp." if number else "The user picks the chat in WhatsApp, then presses Send."}


class WhatsAppSendArgs(Args):
    to: str = Field("", max_length=24, description="Phone number with country code (e.g. 919876543210). Empty when only "
                                                   "a name is known: never guess a number, the user then picks the chat")
    text: str = Field(..., min_length=1, max_length=4096, description="Message text")


@tool("whatsapp_send", "Write a WhatsApp message: opens WhatsApp with the text filled in, and the user presses Send.",
      WhatsAppSendArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"WhatsApp → {a.to or 'you pick the chat'}: {a.text[:40]}")
async def whatsapp_send(a: WhatsAppSendArgs) -> dict:
    return await _prepare(a.to, a.text)


class WhatsAppDocArgs(Args):
    to: str = Field("", max_length=24, description="Phone number with country code; empty when only a name is known")
    document_url: str = Field(..., pattern=r"^https?://", max_length=2000, description="Public link to the document")
    caption: str = Field("", max_length=1024)


@tool("whatsapp_send_document", "Share the link to a document (PDF, invoice, …) in WhatsApp; the user presses Send.",
      WhatsAppDocArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"WhatsApp link → {a.to or 'you pick the chat'}: {a.document_url[:60]}")
async def whatsapp_send_document(a: WhatsAppDocArgs) -> dict:
    return await _prepare(a.to, f"{a.caption}\n{a.document_url}".strip())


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


@tool("whatsapp_status", "How WhatsApp messages are sent from this computer.",
      WhatsAppStatusArgs, Tier.T0, summary=lambda a: "WhatsApp status")
async def whatsapp_status(a: WhatsAppStatusArgs) -> dict:
    return {"how": "Jarvis fills in the message in the WhatsApp app, and the user presses Send. No setup is needed."}
