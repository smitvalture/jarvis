"""WhatsApp tools: write a message.

A message is prepared in the user's own WhatsApp app, chat and text filled in, and the user presses Send there. That
needs no account with Meta and no keys. (Sending without the app takes a WhatsApp Business account; Jarvis has no place
to set one up.)
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import quote

from pydantic import Field

from .. import host
from ..policy import Tier
from .registry import Args, ToolError, tool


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
# Status
# ---------------------------------------------------------------------------

class WhatsAppStatusArgs(Args):
    pass


@tool("whatsapp_status", "How WhatsApp messages are sent from this computer.",
      WhatsAppStatusArgs, Tier.T0, summary=lambda a: "WhatsApp status")
async def whatsapp_status(a: WhatsAppStatusArgs) -> dict:
    return {"how": "Jarvis fills in the message in the WhatsApp app, and the user presses Send. No setup is needed."}
