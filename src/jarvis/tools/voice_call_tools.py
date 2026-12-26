"""Voice call tools: Jarvis can call the user's phone to request approval or deliver urgent messages.

The call is placed by whichever telephony provider is set up and suits the country being called — Exotel or
Plivo for India, Twilio or Telnyx for North America, Vonage or Sinch elsewhere (see `call_providers`). With no
provider set up, the computer's own calling app is opened instead (no speech, no programmatic response).

Provider credentials are stored in the key vault (never in settings); `voice_call_config` lists the key names
each provider needs and whether each is stored.
"""

from __future__ import annotations

import asyncio
import logging
import re

from pydantic import Field

from .. import call_providers, host
from ..policy import Tier
from .registry import Args, ToolError, tool

log = logging.getLogger(__name__)

_recent: dict[str, str] = {}  # call id → provider id, so a later status check goes to the right service


def _escape_xml(text: str) -> str:
    return call_providers.escape_xml(text)


# ---------------------------------------------------------------------------
# Call the user with a spoken message
# ---------------------------------------------------------------------------

class VoiceCallArgs(Args):
    phone: str = Field(..., pattern=r"^\+[1-9]\d{6,14}$", description="Phone number in E.164 format (+1234567890)")
    message: str = Field(..., min_length=1, max_length=2000, description="Message to speak to the user via TTS")
    gather_response: bool = Field(
        False,
        description="If true, ask the user to press 1 to approve or 2 to deny after the message.",
    )
    provider: str = Field("", max_length=20, pattern=r"^[a-z]*$",
                          description="Force one provider: twilio, plivo, exotel, vonage, telnyx or sinch. "
                                      "Empty picks the best configured one for the number's country.")


@tool(
    "voice_call",
    "Call the user's phone and speak a message using text-to-speech, through the telephony provider that is set "
    "up and suits the number's country (Exotel, Plivo, Twilio, Vonage, Telnyx or Sinch). "
    "Use when Jarvis needs urgent approval or the user is away from the PC. "
    "Falls back to the computer's calling app if no provider is configured.",
    VoiceCallArgs, Tier.T2, sensitive=True,
    summary=lambda a: f"Call {a.phone}: {a.message[:50]}",
)
async def voice_call(a: VoiceCallArgs) -> dict:
    provider = call_providers.choose(a.phone, a.provider)
    if provider is None:
        return await _call_phone_link(a)
    result = await asyncio.to_thread(provider.call, a.phone, a.message, a.gather_response)
    if result["call_id"]:
        _recent[result["call_id"]] = provider.id
        while len(_recent) > 50:
            _recent.pop(next(iter(_recent)))
    return {**result, "call_sid": result["call_id"], "to": a.phone}


async def _call_phone_link(a: VoiceCallArgs) -> dict:
    digits = re.sub(r"[^\d+]", "", a.phone)
    try:
        await asyncio.to_thread(host.open_uri, f"tel:{digits}")
    except OSError as exc:
        raise ToolError(
            "No calling app is available and no telephony provider is set up. "
            f"Either {'turn on iPhone calls in FaceTime' if host.IS_MAC else 'pair your phone in Phone Link'}, "
            "or store a provider's keys in Settings → Keys (voice_call_config lists them)."
        ) from exc
    return {
        "provider": "phone_link",
        "dialling": digits,
        "message_spoken": False,
        "note": "The calling app was opened. Speech is not available without a telephony provider. "
                "The message was NOT spoken — tell the user manually.",
        "intended_message": a.message,
    }


# ---------------------------------------------------------------------------
# Check call status
# ---------------------------------------------------------------------------

class CallStatusArgs(Args):
    call_sid: str = Field(..., min_length=10, max_length=64, pattern=r"^[A-Za-z0-9-]+$",
                          description="Call id returned by voice_call")
    provider: str = Field("", max_length=20, pattern=r"^[a-z]*$",
                          description="The provider that placed it, if known (defaults to the one remembered for this id)")


@tool(
    "voice_call_status",
    "Check the status of a voice call (queued, ringing, in-progress, completed, failed, etc.).",
    CallStatusArgs, Tier.T0,
    summary=lambda a: f"Call status: {a.call_sid[:20]}",
)
async def voice_call_status(a: CallStatusArgs) -> dict:
    ident = a.provider or _recent.get(a.call_sid) or "twilio"
    provider = call_providers.PROVIDERS.get(ident)
    if provider is None:
        raise ToolError(f"There is no call provider called {ident}.")
    return {"provider": provider.id, **await asyncio.to_thread(provider.status, a.call_sid)}


# ---------------------------------------------------------------------------
# Configuration status
# ---------------------------------------------------------------------------

class VoiceConfigArgs(Args):
    pass


@tool(
    "voice_call_config",
    "Which telephony providers are set up for voice calls, the regions each suits, and the key names each needs "
    "(whether each is stored — never the values).",
    VoiceConfigArgs, Tier.T0,
    summary=lambda a: "Voice call config",
)
async def voice_call_config(a: VoiceConfigArgs) -> dict:
    providers = await asyncio.to_thread(call_providers.status)
    twilio = next(p for p in providers if p["id"] == "twilio")
    ready = [p["id"] for p in providers if p["configured"]]
    return {
        "providers": providers,
        "configured": ready,
        "twilio_configured": twilio["configured"],
        "twilio_sid_stored": twilio["keys"]["twilio_sid"],
        "twilio_token_stored": twilio["keys"]["twilio_token"],
        "twilio_number_stored": twilio["keys"]["twilio_number"],
        "fallback": None if ready else "phone_link",
        "setup_instructions": "Ready to make calls." if ready else (
            "Store one provider's keys in Settings → Keys. For India: Exotel or Plivo. Elsewhere: Twilio "
            "(twilio_sid, twilio_token, twilio_number), Vonage, Telnyx or Sinch. Each provider's entry lists its key names."
        ),
    }
