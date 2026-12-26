"""Static configuration: paths, network, provider catalogue, default settings."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

# JARVIS_ROOT lets self-repair run the test-suite against a copy of the package that lives elsewhere.
ROOT = Path(os.environ.get("JARVIS_ROOT") or Path(__file__).resolve().parents[2])
DATA_DIR = Path(os.environ.get("JARVIS_DATA_DIR", ROOT / "data"))
UI_DIST = ROOT / "ui" / "dist"
DB_PATH = DATA_DIR / "jarvis.db"
LOG_PATH = DATA_DIR / "jarvis.log"

# Only this computer can connect. JARVIS_LAN=1 opens the door to the network for the Android app; then /api/pair
# hands the token to any device that asks, so it is off unless the owner turns it on.
LAN = os.environ.get("JARVIS_LAN") == "1"
HOST = "0.0.0.0" if LAN else "127.0.0.1"
PORT = int(os.environ.get("JARVIS_PORT", "47821"))
DEV = os.environ.get("JARVIS_DEV") == "1"
DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")

KEYRING_SERVICE = "jarvis"

# MiroFish prediction engine
MIROFISH_DIR = ROOT / "vendor" / "mirofish"
MIROFISH_URL = os.environ.get("MIROFISH_URL", "http://127.0.0.1:5001")
PROTOCOL_VERSION = 1

APPROVAL_TIMEOUT_S = 120
TOOL_TIMEOUT_S = 120
HISTORY_WINDOW = 40  # messages replayed to the model per run


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    kind: Literal["openai", "anthropic", "claude"]
    base_url: str | None
    local: bool
    needs_key: bool
    default_model: str | None = None
    key_help: str = ""


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec("lmstudio", "LM Studio", "openai", "http://127.0.0.1:1234/v1", True, False),
    ProviderSpec("ollama", "Ollama", "openai", "http://127.0.0.1:11434/v1", True, False),
    # Used only after the owner has chosen it (it is in routing.order then): it counts against their plan.
    ProviderSpec("claude", "Claude subscription", "claude", None, False, False),
    ProviderSpec(
        "nvidia", "NVIDIA NIM", "openai", "https://integrate.api.nvidia.com/v1", False, True,
        key_help="build.nvidia.com → API key (nvapi-…)",
    ),
    ProviderSpec(
        "anthropic", "Anthropic", "anthropic", None, False, True,
        default_model="claude-opus-5-5", key_help="console.anthropic.com → API keys",
    ),
    ProviderSpec(
        "openai", "OpenAI", "openai", "https://api.openai.com/v1", False, True,
        key_help="platform.openai.com → API keys",
    ),
    ProviderSpec(
        "gemini", "Google Gemini", "openai",
        "https://generativelanguage.googleapis.com/v1beta/openai/", False, True,
        key_help="aistudio.google.com → Get API key",
    ),
    ProviderSpec(
        "openrouter", "OpenRouter", "openai", "https://openrouter.ai/api/v1", False, True,
        key_help="openrouter.ai → Keys",
    ),
    ProviderSpec(
        "groq", "Groq", "openai", "https://api.groq.com/openai/v1", False, True,
        key_help="console.groq.com → API keys",
    ),
)
PROVIDER_BY_ID = {p.id: p for p in PROVIDERS}

PrivacyMode = Literal["local", "hybrid", "cloud"]

DEFAULT_SETTINGS: dict[str, Any] = {
    "onboarding_complete": False,
    "assistant_name": "J.A.R.V.I.S",
    "privacy_mode": "local",  # nothing goes to a cloud model unless the owner chooses that in Settings
    "routing": {
        # auto: first ready provider in `order` · manual: one provider · best: the best model for each kind of
        # request across every ready provider
        "mode": "auto",
        "focus": "balanced",  # balanced | fastest | smartest | latest: what "best" leans towards
        "pins": {},  # use case (or "*" for all) -> {"provider", "model"}: a model the user asked for by name
        "order": ["ollama", "lmstudio", "anthropic", "openai", "gemini", "nvidia", "openrouter", "groq"],
        "manual_provider": None,
    },
    "models": {},  # provider id -> chosen model id
    "voice": {"speak": False, "auto_send": True, "quiet_ms": 1200,
              "wake_word": False, "wake_sensitivity": 0.5, "wake_keys": "",
              "wake_ack": True, "wake_reply": "Yes?", "wake_aliases": [],
              "stt_model": "base.en", "corrections": {}, "trained_at": None,
              "tts_voice": "",  # "" = the first installed male English voice
              "wake_listen": True,  # after the name, keep listening for the whole request
              "converse": True,  # after every answer, listen again without the name, until "stop"
              "listen_window_s": 10, "listen_pause_s": 1.2,
              # Speech engines (see speech.py). "local"/"system" stay on this computer.
              "stt_engine": "local", "stt_cloud_model": "", "tts_engine": "phonon", "tts_cloud_model": "",
              "tts_cloud_voice": ""},  # how long to listen; act sooner after this much quiet
    # Windows: closing the window keeps Jarvis running (wake word, hotkeys) behind a notification-area icon.
    "background": {"keep_running": True, "start_at_login": False,
                   "auto_update": True,  # once a day; installed at the next start (updates.py)
                   "self_repair": True,  # look into a fault in its own code by itself; the change needs a click (selfheal.py)
                   "floating_globe": True,  # a small globe on top of everything while the window is not in front
                   # After a real quit, a small listener (own tray icon) keeps hearing the wake word. Needs voice.wake_word.
                   "wake_when_closed": False},  # ours: off, it would keep the microphone on, also in games
    "max_steps": 25,
    # auto: offer the model only the tools a request is likely to need (much faster). all: offer every tool.
    # lean: a short list, best for models on this computer (our default)
    "tool_selection": "lean",
    # The Desk: add to-dos by itself for what the weather and urgent messages call for (each is labelled with its source).
    "desk": {"auto_todos": True},
    # A paired phone on the home network (off unless the user turns it on; plain HTTP, see phone.py).
    "phone": {"lan_enabled": False, "port": 47822},
    # Where the user is, when IP geolocation gets it wrong: {"city", "region", "country", "lat", "lon"}. {} = detect.
    "location": {},
    "work": {"roots": []},  # folders with the owner's projects; [] = ~/Developer and the like
    "clipboard_history": False,  # keep a list of what was copied (counts from the next start)
    "game_rest": {"enabled": True, "games": []},  # step aside while a game runs; more names such as "mygame.exe"
    "autonomy": "guarded",  # guarded | trusted (see policy.decide)
    "email": {"address": "", "imap_host": "", "imap_port": 993, "smtp_host": "", "smtp_port": 465},
    "response_style": {"name": "default", "instruction": ""},
    "theme": "ion",
    "persona": "",
    "mcp_servers": {},  # name -> {"command", "args", "env"} or {"url", "headers"}
    "custom_providers": {},  # id -> {"label": str, "base_url": str, "needs_key": bool}
}

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
RESERVED_SECRETS = frozenset({p.id for p in PROVIDERS} | {"email"})


_OWN_NAME_ENDINGS = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localdomain", ".ts.net")


def on_this_computer(url: str) -> bool:
    return url.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]",
                           "https://127.0.0.1", "https://localhost", "https://[::1]"))


def own_network(url: str) -> bool:
    """Is this address on this computer or the user's own network (never the public internet)?

    Judged from the address as written, without a name lookup: a private, link-local, carrier-grade NAT
    (Tailscale and similar) or unique-local IPv6 address, a single-word machine name, or a name ending in a
    home-network suffix. A public name that happens to resolve inward does not count.
    """
    import ipaddress
    from urllib.parse import urlsplit

    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(_OWN_NAME_ENDINGS)
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local
                or (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")))


def custom_specs(settings: dict[str, Any]) -> list[ProviderSpec]:
    """User-defined OpenAI-compatible endpoints (FR-P11).

    An endpoint counts as local when it is on this computer, or when the user has marked it as their own
    machine (`local: true`) and its address is on their own network. Local endpoints are allowed in Local-only
    privacy mode, get the long first-reply wait a cold model needs, and are not swept by the model tests.
    """
    out = []
    for pid, cfg in (settings.get("custom_providers") or {}).items():
        if not isinstance(cfg, dict) or pid in PROVIDER_BY_ID or not NAME_RE.match(pid):
            continue
        base = str(cfg.get("base_url", ""))
        local = on_this_computer(base) or (bool(cfg.get("local")) and own_network(base))
        out.append(ProviderSpec(pid, str(cfg.get("label") or pid)[:40], "openai", base, local,
                                bool(cfg.get("needs_key", True)), key_help="the key for this endpoint"))
    return out


def all_specs(settings: dict[str, Any]) -> list[ProviderSpec]:
    return [*PROVIDERS, *custom_specs(settings)]


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
