"""FastAPI gateway: loopback WebSocket with token + Origin checks, static HUD, telemetry push."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import psutil
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import (
    __version__, ack, ears, game_rest, hearing, host, kokoro, local_models, mcp_oauth, overlay, phonon, playing,
    protocol, secrets, selfheal, speech, telemetry, tray, updates, voice_training, work, workflows,
)
from . import wake as wake_mod
from .agents import AgentManager, PlanManager
from .background_tasks import BackgroundTaskEngine, TaskRunner
from .clipboard import ClipboardHistory
from .config import own_network
from .config import (
    DATA_DIR,
    DB_PATH,
    DEV,
    DEV_ORIGINS,
    HOST,
    LAN,
    NAME_RE,
    PORT,
    PROTOCOL_VERSION,
    PROVIDER_BY_ID,
    RESERVED_SECRETS,
    UI_DIST,
    ensure_dirs,
)
from .file_index import FileIndex
from .memory import MemoryStore
from .scheduler import Scheduler
from .skills import SkillRegistry
from .timers import TimerManager
from .mcp_client import McpManager
from .orchestrator import Orchestrator
from .policy import normalise_web_url
from .protocol import msg
from .providers import Router, ollama_native, selector
from .providers.base import Completion
from .store import Store, now_iso
from . import channels, desk, health, location, maps
from . import phone as phone_mod
from .errors import ToolError
from .tools import browser as browser_tools
from .tools import (digital_human_tools, inbox_tools, situation_tools, todo_tools, voice_memo_tools,
                    weather_tools)
from .tools import context as tool_context
from .tools.registry import REGISTRY
from .wake import WakeListener

log = logging.getLogger(__name__)

HOTKEYS = host.HOTKEYS
ANSWER_S = 20.0  # how long "yes" to a question of Jarvis counts without the name
FINISH_S = 5.0  # what was begun in that time may be finished
NEVER = float("-inf")
_SETTINGS_KEYS = {"work", "game_rest", "clipboard_history", "onboarding_complete", "assistant_name", "privacy_mode", "routing", "models", "voice",
                  "max_steps", "autonomy", "email", "mcp_servers", "custom_providers", "integrations",
                  "theme", "persona", "response_style", "background", "tool_selection", "location", "desk", "phone"}


def _private_ips() -> list[str]:
    """All private/CGNAT IPv4 addresses on this machine (LAN + Tailscale)."""
    import socket
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            first = int(addr.split(".")[0])
            if first == 10 or first == 172 and 16 <= int(addr.split(".")[1]) <= 31 \
               or first == 192 and addr.startswith("192.168.") \
               or first == 100 and 64 <= int(addr.split(".")[1]) <= 127:
                if addr not in ips:
                    ips.append(addr)
    except OSError:
        pass
    if not ips:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                ips.append(s.getsockname()[0])
        except OSError:
            pass
    return ips


def allowed_origins(port: int = PORT) -> set[str]:
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    if DEV:
        origins.update(DEV_ORIGINS)
    for ip in _private_ips():
        origins.add(f"http://{ip}:{port}")
    return origins


def allowed_hosts(port: int = PORT) -> set[str]:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    for ip in _private_ips():
        hosts.add(f"{ip}:{port}")
    return hosts


def validate_settings_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """Accept only known keys with sane shapes; the HUD is not trusted to write arbitrary settings."""
    clean: dict[str, Any] = {}
    for key, value in patch.items():
        if key not in _SETTINGS_KEYS:
            raise ValueError(f"unknown setting: {key}")
        if key == "privacy_mode":
            if value not in ("local", "hybrid", "cloud"):
                raise ValueError("privacy_mode must be local, hybrid or cloud")
        elif key == "routing":
            if not isinstance(value, dict) or not set(value) <= {"mode", "order", "manual_provider", "focus", "pins"}:
                raise ValueError("invalid routing settings")
            if "mode" in value and value["mode"] not in ("auto", "manual", "best"):
                raise ValueError("routing.mode must be auto, manual or best")
            if "focus" in value and value["focus"] not in selector.FOCUSES:
                raise ValueError("routing.focus must be balanced, fastest, smartest or latest")
            if "pins" in value:
                pins = value["pins"]
                if not isinstance(pins, dict) or len(pins) > 8 or not all(
                        k in (*selector.USE_CASES, "*") and isinstance(v, dict) and set(v) == {"provider", "model"}
                        and isinstance(v["provider"], str) and NAME_RE.match(v["provider"])
                        and isinstance(v["model"], str) and 0 < len(v["model"]) <= 200 for k, v in pins.items()):
                    raise ValueError("routing.pins must map a use case to a provider and model")
            if "order" in value and not (isinstance(value["order"], list)
                                         and all(isinstance(p, str) and NAME_RE.match(p) for p in value["order"])):
                raise ValueError("routing.order contains an unknown provider")
            manual = value.get("manual_provider")
            if manual is not None and not (isinstance(manual, str) and NAME_RE.match(manual)):
                raise ValueError("unknown provider")
        elif key == "models":
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and NAME_RE.match(k) and (v is None or (isinstance(v, str) and 0 < len(v) <= 200))
                for k, v in value.items()
            ):
                raise ValueError("invalid model selection")
        elif key == "voice":
            if not isinstance(value, dict) or not set(value) <= {"speak", "auto_send", "quiet_ms", "wake_word",
                                                                  "wake_sensitivity", "wake_keys", "wake_ack", "wake_reply",
                                                                  "wake_aliases", "stt_model", "corrections",
                                                                  "trained_at", "tts_voice", "wake_listen", "stt_engine",
                                                                  "stt_cloud_model", "tts_engine", "tts_cloud_model",
                                                                  "tts_cloud_voice", "converse",
                                                                  "listen_window_s", "listen_pause_s"}:
                raise ValueError("invalid voice settings")
            if "wake_sensitivity" in value and not (isinstance(value["wake_sensitivity"], int | float)
                                                    and 0.1 <= value["wake_sensitivity"] <= 0.85):
                raise ValueError("wake_sensitivity must be 0.1–0.85")
            if "wake_keys" in value and not (isinstance(value["wake_keys"], str)
                                             and re.fullmatch(r"[A-Za-z0-9+ ]{0,40}", value["wake_keys"])):
                raise ValueError("wake_keys must be a key combination such as ctrl+win+space")
            for name in ("stt_engine", "tts_engine"):
                if name in value and not (isinstance(value[name], str) and (value[name] in ("local", "system")
                                                                              or NAME_RE.match(value[name]))):
                    raise ValueError(f"voice.{name} must be an engine id")
            for name in ("stt_cloud_model", "tts_cloud_model", "tts_cloud_voice"):
                if name in value and not (isinstance(value[name], str) and re.fullmatch(r"[\w./:\-]{0,80}", value[name])):
                    raise ValueError(f"voice.{name} must be a short model or voice id")
            for flag in ("wake_word", "wake_ack", "wake_listen", "converse"):
                if flag in value and not isinstance(value[flag], bool):
                    raise ValueError(f"voice.{flag} must be true or false")
            if "listen_window_s" in value and not (isinstance(value["listen_window_s"], int | float)
                                                   and 3 <= value["listen_window_s"] <= 30):
                raise ValueError("listen_window_s must be 3–30 seconds")
            if "listen_pause_s" in value and not (isinstance(value["listen_pause_s"], int | float)
                                                  and (value["listen_pause_s"] == 0 or 1 <= value["listen_pause_s"] <= 10)):
                raise ValueError("listen_pause_s must be 0 (use the full time) or 1–10 seconds")
            if "tts_voice" in value and not (isinstance(value["tts_voice"], str)
                                             and re.fullmatch(r"[\w ()\-.,]{0,80}", value["tts_voice"])):
                raise ValueError("invalid voice name")
            if "stt_model" in value and value["stt_model"] not in ("tiny.en", "base.en", "small.en"):
                raise ValueError("unknown speech model")
            if "corrections" in value and not (isinstance(value["corrections"], dict) and len(value["corrections"]) <= 150
                                               and all(isinstance(k, str) and isinstance(v, str)
                                                       and re.fullmatch(r"[a-z']{2,30}", k) and re.fullmatch(r"[a-z']{2,30}", v)
                                                       for k, v in value["corrections"].items())):
                raise ValueError("corrections must map lowercase words to lowercase words")
            if "trained_at" in value and not (value["trained_at"] is None or isinstance(value["trained_at"], str)):
                raise ValueError("invalid trained_at")
            if "wake_reply" in value and not (isinstance(value["wake_reply"], str)
                                              and re.fullmatch(r"[\w ,.!?'-]{0,60}", value["wake_reply"])):
                raise ValueError("wake_reply must be a short phrase")
            if "wake_aliases" in value and not (isinstance(value["wake_aliases"], list) and len(value["wake_aliases"]) <= 12
                                                and all(isinstance(a, str) and re.fullmatch(r"[a-z']+( [a-z']+){0,2}", a)
                                                        and 3 <= len(a) <= 40 for a in value["wake_aliases"])):
                raise ValueError("wake_aliases must be up to 12 short lowercase phrases")
            if "quiet_ms" in value and not (isinstance(value["quiet_ms"], int) and 400 <= value["quiet_ms"] <= 5000):
                raise ValueError("quiet_ms must be 400–5000")
            for flag in ("speak", "auto_send"):
                if flag in value and not isinstance(value[flag], bool):
                    raise ValueError(f"voice.{flag} must be true or false")
        elif key == "autonomy":
            if value not in ("guarded", "trusted"):
                raise ValueError("autonomy must be guarded or trusted")
        elif key == "email":
            if not isinstance(value, dict) or not set(value) <= {"address", "imap_host", "imap_port", "smtp_host", "smtp_port"}:
                raise ValueError("invalid email settings")
            for field in ("address", "imap_host", "smtp_host"):
                if field in value and not (isinstance(value[field], str) and len(value[field]) <= 200
                                           and not any(c.isspace() for c in value[field])):
                    raise ValueError(f"email.{field} is not valid")
            for field in ("imap_port", "smtp_port"):
                if field in value and not (isinstance(value[field], int) and 1 <= value[field] <= 65535):
                    raise ValueError(f"email.{field} must be a port number")
        elif key == "mcp_servers":
            if not isinstance(value, dict) or len(value) > 20:
                raise ValueError("invalid MCP server list")
            for name, cfg in value.items():
                if cfg is None:
                    continue  # null removes a server
                if not (isinstance(name, str) and name.isidentifier() and len(name) <= 32):
                    raise ValueError("MCP server names must be short identifiers (letters, digits, underscore)")
                if not isinstance(cfg, dict) or not (("command" in cfg) ^ ("url" in cfg)):
                    raise ValueError(f"MCP server {name} needs either a command or a url")
                if "url" in cfg and not (isinstance(cfg["url"], str) and cfg["url"].startswith(("http://", "https://"))):
                    raise ValueError(f"MCP server {name}: url must be http(s)")
                for bag in ("headers", "env"):
                    extra = cfg.get(bag, {})
                    if not (isinstance(extra, dict) and len(extra) <= 20 and all(
                            isinstance(k, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", k)
                            and isinstance(v, str) and len(v) <= 2000 and "\n" not in v and "\r" not in v
                            for k, v in extra.items())):
                        raise ValueError(f"MCP server {name}: invalid {bag}")
                if "command" in cfg and not (isinstance(cfg["command"], str) and cfg["command"].strip()
                                             and isinstance(cfg.get("args", []), list)
                                             and all(isinstance(a, str) for a in cfg.get("args", []))
                                             and isinstance(cfg.get("env", {}), dict)):
                    raise ValueError(f"MCP server {name}: invalid command definition")
        elif key == "custom_providers":
            if not isinstance(value, dict) or len(value) > 20:
                raise ValueError("invalid custom provider list")
            for pid, cfg in value.items():
                if cfg is None:
                    continue
                if not (isinstance(pid, str) and NAME_RE.match(pid)) or pid in PROVIDER_BY_ID or pid in RESERVED_SECRETS:
                    raise ValueError("provider ids use lowercase letters, digits and underscore, and must not reuse a built-in name")
                if not isinstance(cfg, dict) or not set(cfg) <= {"label", "base_url", "needs_key", "local"}:
                    raise ValueError(f"custom provider {pid}: invalid definition")
                base = cfg.get("base_url")
                if not (isinstance(base, str) and normalise_web_url(base) and len(base) <= 300):
                    raise ValueError(f"custom provider {pid}: base URL must be a plain http(s) address")
                if "local" in cfg and not isinstance(cfg["local"], bool):
                    raise ValueError(f"custom provider {pid}: local must be true or false")
                if cfg.get("local") and not own_network(base):
                    # Local-only mode trusts this flag, so it may only describe an address that cannot be public.
                    raise ValueError(f"custom provider {pid}: only an address on this computer or your own network "
                                     "can be marked as your own machine")
        elif key == "integrations":
            if not isinstance(value, dict) or not set(value) <= {"homeassistant", "telegram", "file_index", "clipboard",
                                                                   "screen_history"}:
                raise ValueError("invalid integrations settings")
        elif key == "background":
            if not isinstance(value, dict) or not set(value) <= {"keep_running", "start_at_login", "floating_globe",
                                                                 "wake_when_closed", "auto_update", "self_repair"} or not all(
                    isinstance(v, bool) for v in value.values()):
                raise ValueError("background settings must be true or false")
        elif key == "max_steps":
            if not (isinstance(value, int) and 1 <= value <= 40):
                raise ValueError("max_steps must be 1–40")
        elif key == "phone":
            if not isinstance(value, dict) or not set(value) <= {"lan_enabled", "port"}:
                raise ValueError("invalid phone settings")
            if "lan_enabled" in value and not isinstance(value["lan_enabled"], bool):
                raise ValueError("phone.lan_enabled must be true or false")
            if "port" in value and not (isinstance(value["port"], int) and not isinstance(value["port"], bool)
                                        and 1024 <= value["port"] <= 65535 and value["port"] != PORT):
                raise ValueError("phone.port must be between 1024 and 65535 and differ from the core's port")
        elif key == "desk":
            if not isinstance(value, dict) or not set(value) <= {"auto_todos"} or not all(
                    isinstance(v, bool) for v in value.values()):
                raise ValueError("desk settings must be true or false")
        elif key == "clipboard_history":
            if not isinstance(value, bool):
                raise ValueError("clipboard_history must be true or false")
        elif key == "work":
            roots = value.get("roots") if isinstance(value, dict) else None
            if not isinstance(value, dict) or set(value) != {"roots"} or not isinstance(roots, list) or len(roots) > 10 \
                    or not all(isinstance(r, str) and 0 < len(r) <= 400 for r in roots):
                raise ValueError("work.roots must be up to 10 folders")
        elif key == "game_rest":
            games = value.get("games", []) if isinstance(value, dict) else None
            if not isinstance(value, dict) or not set(value) <= {"enabled", "games"} \
                    or not isinstance(value.get("enabled", True), bool) or not isinstance(games, list) or len(games) > 60 \
                    or not all(isinstance(g, str) and re.fullmatch(r"[\w .()'-]{1,80}\.exe", g) for g in games):
                raise ValueError("game_rest needs enabled (true or false) and games, a list of .exe names")
        elif key == "tool_selection":
            if value not in ("lean", "auto", "all"):
                raise ValueError("tool_selection must be lean, auto or all")
        elif key == "location":
            if not isinstance(value, dict) or not set(value) <= {"city", "region", "country", "lat", "lon", "timezone"}:
                raise ValueError("location must be a place with city, lat and lon (or empty to detect it)")
            if value:
                try:
                    lat, lon = float(value["lat"]), float(value["lon"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError("location needs a city, a latitude and a longitude") from exc
                if not (isinstance(value.get("city"), str) and 1 <= len(value["city"].strip()) <= 80
                        and -90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError("location needs a city name and valid coordinates")
        elif key == "theme":
            if value not in ("ion", "holographic", "sovereign", "hairline", "unslop", "terminal", "astryx", "liquid", "cosmic", "neonblade", "gold"):
                raise ValueError("theme must be a valid theme id")
        elif key == "onboarding_complete":
            if not isinstance(value, bool):
                raise ValueError("onboarding_complete must be true or false")
        elif key == "assistant_name":
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 40:
                raise ValueError("assistant_name must be 1–40 characters")
            if not wake_mod.called(value):
                raise ValueError("I listen for the name, so it needs at least 3 letters from A to Z, in up to 3 words, and no digits")
        elif key == "persona":
            if not isinstance(value, str) or len(value) > 2000:
                raise ValueError("persona must be a string under 2000 chars")
        elif key == "response_style":
            if not isinstance(value, dict) or not set(value) <= {"name", "instruction"}:
                raise ValueError("invalid response_style")
        clean[key] = value
    return clean


class _HudFiles(StaticFiles):
    """index.html must never be cached, or a rebuilt HUD keeps loading the previous hashed assets."""

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response


async def _aside(work: Callable[[], Any]) -> None:
    """Like asyncio.to_thread, for a download: closing Jarvis does not wait for it."""
    loop, done = asyncio.get_running_loop(), asyncio.Event()
    problem: list[Exception] = []

    def run() -> None:
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - raised again below, where somebody waits for it
            problem.append(exc)
        with suppress(RuntimeError):  # Jarvis has closed meanwhile
            loop.call_soon_threadsafe(done.set)

    threading.Thread(target=run, name="jarvis-download", daemon=True).start()
    await done.wait()
    if problem:
        raise problem[0]


class Hub:
    """Owns the long-lived services and the set of authenticated HUD connections."""

    def __init__(self, token: str, store: Store | None = None, router: Router | None = None,
                 window_control: Callable[[str], None] | None = None,
                 faults: selfheal.FaultLog | None = None) -> None:
        ensure_dirs()
        self.token = token
        self.store = store or Store(DB_PATH)
        self.router = router or Router(
            self.store.get_settings, bench_store=lambda patch: self.store.kv("model_bench", patch))
        self.router.on_change = self.refresh_providers
        self.orchestrator = Orchestrator(self.store, self.router, self.broadcast)
        tool_context.bind_settings(self.store.get_settings)
        tool_context._hub = self  # type: ignore[attr-defined]

        self.memory = MemoryStore(DATA_DIR / "memory.db")
        self.scheduler = Scheduler(DATA_DIR / "scheduler.db")
        self.file_index = FileIndex(DATA_DIR / "file_index.db")
        self.clipboard = ClipboardHistory(DATA_DIR / "clipboard.db")
        self.skills = SkillRegistry(DATA_DIR / "skills")
        self.agents = AgentManager()
        self.plans = PlanManager()
        self.timers = TimerManager(DATA_DIR / "reminders.db", on_fire=self._on_timer_fire)

        self.bg_engine = BackgroundTaskEngine(DATA_DIR / "bg_tasks.db")
        self.bg_runner = TaskRunner(self.bg_engine, on_update=self._on_bg_update)
        self.bg_runner.register_runner(workflows.WORKFLOW_GOAL, workflows.run_task)

        self.ha = None
        self.telegram = None
        self.game: str | None = None  # the game that is running, while Jarvis rests

        self.mcp = McpManager()
        self.mcp.on_change = self.broadcast_integrations
        self._trainer: voice_training.Trainer | None = None
        self._speak_reply = False  # the request in flight was spoken, so its answer should be spoken too
        self._talk: speech.Talk | None = None  # the answer being spoken while it is still being written
        self._reply_open = False
        self._reply_turn = 0
        self._speak_all = False
        self._wake_ack: tuple[bool, str, str] = (True, "Yes?", "")
        self._dictation_keys = ""
        self._voice_settings: dict[str, Any] = {}
        self._fetching = False  # the voice files are being downloaded
        self._wake_lock = threading.Lock()  # one change to the listener at a time; it can take seconds
        self._user_messages = 0  # how many requests have arrived (to tell whether the dictation app delivered one)
        self.summon: Callable[[], None] | None = None  # set by the entry point: brings the window forward
        self.wake = WakeListener(self._on_wake, lambda: self.call_soon(self.broadcast_integrations))
        self.wake.on_level = self._on_level
        self.wake.names, self.wake.spoken = work.known_names, speech.spoken_lately
        self.wake.on_stop, self.wake.engaged = lambda: self.call_soon(self.rest), lambda: self._conversing
        self.wake.clips, self.wake.on_hold = lambda: speech.clips, lambda on: speech.hold() if on else bool(speech.go_on())
        self.wake.may_cut_in = lambda: self._conversing and not self.orchestrator.pending_approvals()
        self._converse = True  # the setting
        self._conversing = False  # Jarvis listens again after every answer, until "stop"
        self._asked = NEVER  # when Jarvis had finished asking "Should I?"; 0 = still asking
        self._handed_over = 0.0  # when a spoken request went to the window, which sends it back as a message
        self.quit_for_update: Callable[[], None] | None = None  # set by the entry point (Windows)
        self._release: dict[str, Any] | None = None  # the newer version that was found
        self._updating = False
        self._update_told: dict[str, Any] | None = None  # for a window that connects later
        self._pull: asyncio.Task[None] | None = None  # one model at a time
        self._pulling: dict[str, Any] | None = None  # {"name", "title", "percent", "size"} while it is downloaded
        self.floats: Callable[[], bool] = bool  # set by the entry point: the floating globe shows what goes on
        self.window_control = window_control
        self.can_background = False  # set by the entry point once the notification-area icon is up
        self._desk_pending = False  # a Desk refresh is already scheduled
        self.phone = phone_mod.PhoneServer(self, ask=self.ask_text)  # listens only while the user has it on
        self._pairing_code = ""  # shown in the HUD while a phone is being paired; never stored
        self._reply_capture: tuple[list[str], asyncio.Event] | None = None  # see ask_text
        self._reply_kept = 0  # how many of its parts belong to finished answers
        # A hub given its own store (tests) must not write faults into the real data folder.
        self.faults = faults or selfheal.FaultLog(None if store is None else Path(tempfile.mkdtemp()) / "faults.json")
        self.faults.on_change = lambda: self.call_soon(self.broadcast_selfheal)
        self.healer = selfheal.Healer(self.faults, self._ask_model)
        self._one_repair = asyncio.Lock()
        if store is None:
            self.faults.on_fault = lambda fault_id: self.call_soon(lambda: self._mend(fault_id))
        self._fault_handler = selfheal.FaultHandler(self.faults)
        self.clients: set[WebSocket] = set()
        self.joining: dict[WebSocket, list[str]] = {}  # still waiting for `ready`: what was broadcast meanwhile
        self.loop: asyncio.AbstractEventLoop | None = None
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._tasks = [asyncio.create_task(self._telemetry_loop()), asyncio.create_task(self._probe_loop()),
                       asyncio.create_task(self._heal_loop()), asyncio.create_task(self._desk_loop()),
                       asyncio.create_task(self._game_loop()), asyncio.create_task(self._update_loop())]
        work.JOBS.on_end = self._job_ended
        speech.on_level = self._on_speaking
        logging.getLogger().addHandler(self._fault_handler)
        settings = await asyncio.to_thread(self.store.get_settings)
        if settings["voice"].get("tts_engine") == "kokoro" and not kokoro.ready():
            # The old default was saved, but that voice was never installed: a robotic system voice spoke instead.
            settings = await asyncio.to_thread(self.store.update_settings, {"voice": {
                "tts_engine": "phonon", **({"listen_pause_s": 1.2} if settings["voice"].get("listen_pause_s") == 2.5 else {})}})
        await self.mcp.sync(settings.get("mcp_servers") or {})
        await asyncio.to_thread(self._apply_wake, settings)
        location.set_override(settings.get("location") or None)
        try:
            await self.phone.apply(settings)
        except Exception:
            log.exception("the phone server could not be started")
        if settings.get("privacy_mode") != "local":  # otherwise only when the weather or the traffic is asked for
            location.cached()  # start finding the place now, so the first request does not wait for it
        voice_memo_tools.recorder.on_limit = lambda: self.call_soon(self._memo_limit)

        if settings.get("clipboard_history"):  # everything that is copied would be written down: only if it is wanted
            self.clipboard.start()
        self.timers.start()
        self._tasks.append(asyncio.create_task(self.scheduler.run_loop()))
        self._tasks.append(asyncio.create_task(self.bg_runner.run_loop()))
        self._init_routines()
        self._register_agent_runner()
        self._init_integrations(settings)
        self._want_voice(settings)

    def _want_voice(self, settings: dict[str, Any]) -> None:
        """Voice is in use: get Jarvis's own voice and the better hearing, once, if they are not here yet."""
        voice = settings.get("voice") or {}
        if (voice.get("wake_word") or voice.get("speak")) and not self._fetching and not (phonon.ready() and ears.ready()):
            self._fetching = True
            self._tasks.append(asyncio.create_task(self._fetch_voice()))

    async def _fetch_voice(self) -> None:
        await self.broadcast(msg("notice", level="info", message="Getting Jarvis's voice and hearing, once (about 600 MB)."))
        try:
            for step in (phonon.download, ears.download, self.wake.load_second):
                await _aside(step)
            await self.broadcast(msg("notice", level="info", message="Voice and hearing are ready."))
        except Exception as exc:  # noqa: BLE001 - offline: the next start tries again
            log.warning("could not fetch the voice files: %s", exc)
        finally:
            self._fetching = False

    def _register_agent_runner(self) -> None:
        from .agents import AgentTask
        from collections.abc import Awaitable

        async def _default_runner(task: AgentTask, report: Callable[[str, float], Awaitable[None]]) -> Any:
            await report("Starting sub-agent...", 0.1)
            try:
                result = await self.orchestrator.run_headless(task.goal)
                await report("Completed", 1.0)
                await self.broadcast(msg("agent.update", task_id=task.id, status="done",
                                         result=str(result)[:500]))
                return result
            except Exception as exc:
                await self.broadcast(msg("agent.update", task_id=task.id, status="failed",
                                         error=str(exc)[:300]))
                raise

        self.agents.register_runner("default", _default_runner)

    def _init_routines(self) -> None:
        from .routines import RoutineEngine
        self.routines = RoutineEngine(
            self.scheduler,
            run_model_fn=self.orchestrator.run_headless,
            broadcast_fn=self.broadcast,
            tell_fn=lambda text: self._on_timer_fire("routine", text),
        )
        self.routines.register_handlers()
        for kind in ("timer", "reminder", "recurring"):
            self.scheduler.on_fire(kind, self._tell_task)
        self.routines.register(workflows.ROUTINE_TYPE, self._run_scheduled_reconciliation)

    async def _tell_task(self, payload: dict[str, Any]) -> None:
        self._on_timer_fire("reminder", payload["_task"]["name"])

    async def _run_scheduled_reconciliation(self, payload: dict[str, Any]) -> dict[str, str]:
        run_id = await asyncio.to_thread(workflows.enqueue_scheduled, self.bg_engine, payload)
        return {"run_id": run_id, "summary": f"Queued reconciliation {run_id}."}

    def _on_timer_fire(self, kind: str, message: str) -> None:
        voice = (self._voice_settings or {}).get("voice") or {}
        text = f"Reminder: {message}" if kind == "reminder" else message
        if voice.get("wake_word") or voice.get("speak"):
            self._say(text)
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.broadcast(msg("notice", level="info", message=text)),
                self.loop,
            )

    async def _on_bg_update(self, task_id: str, task: dict[str, Any]) -> None:
        await self.broadcast(msg("bg_task.update", task_id=task_id, status=task.get("status"),
                                  progress=task.get("progress", 0), name=task.get("name", "")))

    def _init_integrations(self, settings: dict[str, Any]) -> None:
        integrations = settings.get("integrations") or {}
        ha_cfg = integrations.get("homeassistant") or {}
        if ha_cfg.get("url") and ha_cfg.get("token"):
            try:
                from .homeassistant import HomeAssistant
                self.ha = HomeAssistant(ha_cfg["url"], ha_cfg["token"])
            except Exception:
                log.warning("Home Assistant init failed", exc_info=True)
        tg_cfg = integrations.get("telegram") or {}
        if tg_cfg.get("token"):
            try:
                from .telegram_bot import TelegramBot
                allowed = tg_cfg.get("allowed_users", [])
                self.telegram = TelegramBot(tg_cfg["token"], allowed, self._on_telegram)
                asyncio.create_task(self.telegram.start())
            except Exception:
                log.warning("Telegram bot init failed", exc_info=True)

    async def _on_telegram(self, text: str, chat_id: str) -> str:
        try:  # what arrives on Telegram also shows in the unified inbox
            inbox_tools.upsert("telegram", f"Telegram {chat_id}", text[:80], text, read=True)
            self.desk_changed()
        except Exception:
            log.debug("could not file a Telegram message in the inbox", exc_info=True)
        return await self.ask_text(text)

    async def ask_text(self, text: str) -> str:
        """Run a request that arrived from outside the HUD (Telegram, a paired phone) and return the reply as text.

        Nothing can be approved from there: when an action needs approval the reply says it is waiting on the
        computer, where the usual approval card is shown.
        """
        if self.orchestrator.busy:
            return "Jarvis is still working on the previous request. Try again in a moment."
        parts: list[str] = []
        done = asyncio.Event()
        self._reply_capture = (parts, done)
        self._reply_kept = 0
        try:
            await self.orchestrator.submit(text, here=False)
            await asyncio.wait_for(done.wait(), timeout=120)
        except TimeoutError:
            parts.append("\n(Still working after two minutes; the answer will be on the computer.)")
        finally:
            self._reply_capture = None
        return "".join(parts).strip() or "Done."

    def _capture_reply(self, message: dict[str, Any]) -> None:
        """Collect the text of the run started by `ask_text` (the orchestrator reports through `broadcast`)."""
        capture = self._reply_capture
        if capture is None:
            return
        parts, done = capture
        kind = message.get("type")
        if kind == "assistant.start":
            del parts[self._reply_kept:]  # of an answer that broke off: another model starts it again
        elif kind == "assistant.delta":
            parts.append(str(message.get("text", "")))
        elif kind == "approval.request":
            parts.append("\n[This needs your approval on the computer: " + str(message.get("summary", ""))[:160] + "]")
            done.set()
        elif kind == "error":
            parts.append(f"Error: {message.get('message', 'unknown')}")
            done.set()
        elif kind == "assistant.done":
            self._reply_kept = len(parts)
            if not message.get("has_tools"):
                done.set()

    async def stop(self) -> None:
        await self.orchestrator.cancel("Jarvis is shutting down.")
        logging.getLogger().removeHandler(self._fault_handler)
        self.clipboard.stop()
        self.timers.close()
        if self.telegram:
            await self.telegram.stop()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with suppress(asyncio.CancelledError):
                await t
        await self.bg_runner.stop()
        self.bg_engine.close()
        self.scheduler.close()
        await asyncio.to_thread(self.wake.stop)
        await asyncio.to_thread(ollama_native.SERVER.stop)  # only if Jarvis started it
        await asyncio.to_thread(work.JOBS.stop_all)  # dev servers must not stay behind without anybody knowing
        try:
            await self.phone.stop()
        except Exception:
            log.debug("stopping the phone server failed", exc_info=True)
        await self.mcp.aclose()
        await browser_tools.shutdown()
        await self.router.aclose()
        self.store.close()

    def _track_reply(self, message: dict[str, Any]) -> None:
        """Speak the answer to a request that was made by voice, or every answer when that is switched on."""
        kind = message.get("type")
        if kind == "approval.request":
            self._asked = 0.0 if self._speak_reply else NEVER
        if kind == "user.echo":
            self._reply_turn = speech.stop()  # a new request: the old answer has been heard enough
            self._leave_talk()
        elif kind == "assistant.start":
            if self._reply_open and self._talk:  # the model broke off and another one starts the answer again
                if self._reply_turn == speech.turn():
                    self._reply_turn = speech.stop()
                self._leave_talk()
            self._reply_open = True
        elif kind == "assistant.delta" and (self._speak_reply or self._speak_all):
            if self._talk is None:  # in the turn of the request: silent if the user has stopped Jarvis since
                self._talk = speech.Talk(self._voice_settings, self._system_voice, self._reply_turn)
            self._talk.feed(str(message.get("text", "")))
        elif kind == "assistant.done":
            self._reply_open = False
            if message.get("cancelled"):
                speech.stop()
            if message.get("cancelled") or message.get("has_tools"):
                self._leave_talk()
            elif self._talk:
                self._talk.end()
                self._talk = None
            if not message.get("has_tools"):
                self._speak_reply = False
        elif kind == "state" and message.get("state") == "idle":  # also after a run that ended without an answer
            self._leave_talk()
            self._speak_reply = self._reply_open = False
        elif kind == "error":
            self._leave_talk()
            if self._speak_reply:
                self._say("Sorry, that didn't work. The window shows what went wrong.")
            self._speak_reply = self._reply_open = False
        elif kind == "approval.request" and self._speak_reply:
            self._leave_talk()
            what = str(message.get("summary", "")).strip().rstrip(".")[:160]
            self._say(f"{what}. " + ("Should I?" if message.get("by_word") else "Are you sure?"))
        elif kind == "notice" and message.get("say") and self._speak_reply:
            self._asked = 0.0  # asked once more: the time for an answer begins again
            self._say(message["say"])
        elif kind == "approval.resolved":
            self._reply_turn = speech.turn()  # "Jarvis, yes" has stopped the question, not the answer

    def _leave_talk(self) -> None:
        if self._talk:
            self._talk.forget()
            self._talk.end()
            self._talk = None

    async def broadcast(self, message: dict[str, Any]) -> None:
        self._track_reply(message)
        self._capture_reply(message)
        if not self.clients and not self.joining:
            return
        data = json.dumps(message, default=str, ensure_ascii=False)
        for queued in self.joining.values():
            queued.append(data)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except (WebSocketDisconnect, RuntimeError, OSError):
                self.clients.discard(ws)

    def call_soon(self, coro_fn: Callable[[], Any]) -> None:
        """Schedule a coroutine from another thread (hotkeys)."""
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(coro_fn()))

    async def _telemetry_loop(self) -> None:
        await asyncio.to_thread(telemetry.sample)  # prime CPU and network deltas
        while True:
            await asyncio.sleep(1.0)
            if self.clients and not self.game:
                try:
                    sample = await asyncio.to_thread(telemetry.sample)
                    sample["wake"] = self.wake.live()
                    await self.broadcast(msg("telemetry", **sample))
                except Exception:
                    log.exception("telemetry sample failed")

    async def _game_loop(self) -> None:
        """While a game runs, let go of the microphone and the graphics memory, and come back by itself."""
        while host.IS_WINDOWS:
            settings = await asyncio.to_thread(self.store.get_settings)
            rest = settings.get("game_rest") or {}
            game = await asyncio.to_thread(game_rest.running_game, rest.get("games")) if rest.get("enabled", True) else None
            if game != self.game:
                await self.set_game(game, settings)
            elif game and not self.orchestrator.busy:  # a typed question, or a load that was under way, brought it back
                await asyncio.to_thread(game_rest.free_models)
            await asyncio.sleep(game_rest.PLAYING_EVERY_S if self.game else game_rest.IDLE_EVERY_S)

    async def set_game(self, game: str | None, settings: dict[str, Any]) -> None:
        self.game = game
        if game:
            log.info("%s is running: resting", game)
            self._conversing = False
            speech.stop()
            await asyncio.to_thread(self._stop_wake)
            await self.broadcast(msg("voice.session", state="ended", text=""))
            await asyncio.to_thread(game_rest.free_models)
            self.orchestrator._warm_at = -1e9
            if self.window_control:
                self.window_control("minimize")
            await self.broadcast(msg("notice", level="info", message=f"Resting while {game} runs."))
            await self.broadcast_integrations()  # the floating globe goes too
        else:
            log.info("the game is over: back")
            await asyncio.to_thread(self._apply_wake, settings)
            await self.broadcast(msg("notice", level="info", message="The game is over. I'm back."))
            await self.broadcast_integrations()

    def _job_ended(self, job: work.Job) -> None:
        """A script or a Claude Code task finished. Runs on the job's own thread."""
        if job.state == "stopped" or job.kind == "emulator":
            return
        text = f"{job.title} is done." if job.state == "done" else f"{job.title} failed."
        level = "info" if job.state == "done" else "warn"
        self.call_soon(lambda: self.broadcast(msg("notice", level=level, message=f"{text} (job {job.id})")))
        voice = (self._voice_settings or {}).get("voice") or {}
        if not self.game and (voice.get("wake_word") or voice.get("speak")):
            self._say(text)  # only this line: what the job printed is never read out by itself

    async def _probe_loop(self) -> None:
        warm = False
        while True:
            if not self.game:
                await self.refresh_providers()
                if not warm and not self.game:  # looked at again: a game may have been noticed during that wait
                    warm = True
                    asyncio.ensure_future(self.orchestrator.warm_up())  # noqa: RUF006 - it reports for itself
            await asyncio.sleep(30.0)

    # -- Desk, weather and avatar ---------------------------------------------------------------------

    def publish_weather(self, report: dict[str, Any]) -> None:
        """A tool fetched a weather report: show it in the weather panel too. Any thread."""
        self.call_soon(lambda: self.broadcast(msg("weather", report=report, error="")))

    def show_card(self, card: str, tab: str = "") -> None:
        """Bring a Desk card (or the Weather view) forward in the HUD. Any thread."""
        if self.summon:
            self.summon()
        self.call_soon(lambda: self.broadcast(msg("desk.show", card=card, tab=tab)))

    def show_marks(self, marks: list[dict[str, Any]]) -> bool:
        """Rings on the screen around controls. The Mac app draws them itself; False when it is not there. Any thread."""
        if host.IS_WINDOWS:
            overlay.show(marks)
            return True
        self.call_soon(lambda: self.broadcast(msg("screen.marks", marks=marks)))
        return bool(self.clients)

    async def connections(self) -> dict[str, Any]:
        """What is connected and what each missing piece needs: wearables, map providers, channels, calendars, phones."""
        from .tools import calendar_tools

        summary = await asyncio.to_thread(health.summary, 1)
        phone = self.phone.status()
        if not phone["pairing"].get("active"):
            self._pairing_code = ""
        elif self._pairing_code:
            phone = {**phone, "pairing": {**phone["pairing"], "code": self._pairing_code}}
        from . import call_providers, news_sources, weather_providers

        def rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            """One shape for every provider list: what it is, whether its key is stored, and what it still needs."""
            out = []
            for r in items:
                names = r.get("key_names") or r.get("keys") or ([r["key_name"]] if r.get("key_name") else [])
                if isinstance(names, dict):  # {key name: stored?}
                    names = list(names)
                out.append({"id": r["id"], "label": r["label"], "kind": r.get("kind", ""),
                            "configured": bool(r.get("configured")), "verified": bool(r.get("verified")),
                            "regions": sorted(r["regions"]) if isinstance(r.get("regions"), (set, frozenset, list, tuple))
                            else [str(r.get("regions") or "global")],
                            "keys": [str(n) for n in names], "help": str(r.get("key_help") or ""),
                            "note": str(r.get("note") or ""), "error": str(r.get("error") or "")})
            return out

        country = await asyncio.to_thread(maps.user_country)
        providers = {"weather": rows(await asyncio.to_thread(weather_providers.status)),
                     "news": rows(await asyncio.to_thread(news_sources.status, country or "")),
                     "calls": rows(await asyncio.to_thread(call_providers.status))}
        return {"providers": providers, "country": country or "",
                "health": summary.get("sources", []), "maps": await asyncio.to_thread(maps.status),
                "channels": await asyncio.to_thread(channels.connectors),
                "calendar": await asyncio.to_thread(calendar_tools.status), "phone": phone,
                "health_push_help": health.push_help()}

    async def _send_connections(self, ws: WebSocket | None = None) -> None:
        payload = json.dumps(msg("connections", **await self.connections()), default=str)
        if ws is not None:
            await ws.send_text(payload)
        else:
            for client in list(self.clients):
                try:
                    await client.send_text(payload)
                except (WebSocketDisconnect, RuntimeError, OSError):
                    self.clients.discard(client)

    async def _phone_action(self, ws: WebSocket, m: Any) -> None:
        extra: dict[str, Any] = {}
        try:
            if m.action in ("enable", "disable"):
                settings = await asyncio.to_thread(self.store.update_settings, validate_settings_patch(
                    {"phone": {"lan_enabled": m.action == "enable"}}))
                await self.phone.apply(settings)
                await self.broadcast(msg("settings", settings=settings))
                if m.action == "disable":
                    self._pairing_code = ""
            elif m.action == "pair":
                self._pairing_code = str(self.phone.begin_pairing()["code"])
            elif m.action == "cancel_pairing":
                self.phone.state.cancel_pairing()
                self._pairing_code = ""
            elif m.action == "revoke":
                self.phone.revoke(m.id)
            elif m.action == "revoke_all":
                self.phone.revoke_all()
            elif m.action == "push_token":
                made = self.phone.create_push_token("Health push")
                extra["push_token"] = {"token": made["token"], "url": made.get("url", ""), "name": made.get("name", "")}
        except ToolError as exc:
            await ws.send_text(json.dumps(msg("error", message=str(exc), code="phone")))
        # The new token goes only to the window that asked for it, once.
        await ws.send_text(json.dumps(msg("connections", **await self.connections(), **extra), default=str))

    async def _health_action(self, ws: WebSocket, m: Any) -> None:
        try:
            if m.action == "import":
                result = await asyncio.to_thread(health.import_path, m.path.strip().strip('"'))
                await ws.send_text(json.dumps(msg("notice", level="info", message=(
                    f"Health import: {result.get('rows', result.get('imported', 0))} readings"
                    f"{' from ' + str(result['format']) if result.get('format') else ''}.")), default=str))
            else:
                results = await health.sync_all(7)
                failed = [f"{r.get('id', r.get('source', ''))}: {r['error']}" for r in results if r.get("error")]
                await ws.send_text(json.dumps(msg("notice", level="warn" if failed else "info", message=(
                    "Health sync: " + ("; ".join(failed)[:300] if failed else
                                       f"{len(results)} source{'s' if len(results) != 1 else ''} checked.")))))
        except ToolError as exc:
            await ws.send_text(json.dumps(msg("error", message=str(exc), code="health")))
        self.desk_changed()
        await self._send_connections(ws)

    def publish_traffic(self, report: dict[str, Any]) -> None:
        """A tool fetched a traffic report: the Desk's traffic card should show it."""
        self.desk_changed()

    def publish_avatar(self, state: dict[str, Any]) -> None:
        self.call_soon(lambda: self.broadcast(msg("avatar", **state)))

    def desk_changed(self) -> None:
        """Something a Desk card shows has changed. Refreshes are batched: many changes, one snapshot."""
        if self._desk_pending or not self.clients:
            return
        self._desk_pending = True
        self.call_soon(self._send_desk)

    async def _fresh_desk(self) -> None:
        try:
            await inbox_tools.sync_all()
        except Exception:
            log.exception("syncing the inbox failed")
        await self._send_desk(fresh=True)

    async def _send_desk(self, fresh: bool = False) -> None:
        await asyncio.sleep(0.3)
        self._desk_pending = False
        try:
            await self.broadcast(msg("desk", **await desk.snapshot(self, fresh=fresh)))
        except Exception:
            log.exception("building the Desk failed")

    async def _memo_limit(self) -> None:
        try:
            memo = await voice_memo_tools.finish_recording()
            await self.broadcast(msg("notice", level="info",
                                     message=f"Voice memo stopped at the 30-minute limit and saved: {memo['title']}"))
        except Exception:
            log.exception("saving a memo at the length limit failed")
        self.desk_changed()

    async def _desk_loop(self) -> None:
        """Once a minute: announce to-dos that fall due, read feeds whose interval has passed, pull new mail."""
        minute = 0
        while True:
            await asyncio.sleep(60.0)
            if self.game:
                continue
            minute += 1
            try:
                changed = False
                for item in await asyncio.to_thread(todo_tools.take_due):
                    changed = True
                    await self.broadcast(msg("notice", level="info", message=f"To-do due now: {item['title']}"))
                    if not self.clients or self._speak_all:
                        self._say(f"Reminder: {item['title']}")
                if await asyncio.to_thread(situation_tools.due_feeds):
                    result = await asyncio.to_thread(situation_tools.refresh, True)
                    changed = changed or result["new_items"] > 0
                    for alert in result["alerts"]:
                        await self.broadcast(msg("notice", level="warn", message=(
                            f"Alert “{alert['alert']}”: {alert['matches']} matching item"
                            f"{'s' if alert['matches'] != 1 else ''} — {alert['headlines'][0][:140]}")))
                if minute % 5 == 0:
                    settings = await asyncio.to_thread(self.store.get_settings)
                    mail = settings.get("email") or {}
                    if mail.get("address") and mail.get("imap_host") and await asyncio.to_thread(secrets.has_key, "email"):
                        synced = await inbox_tools.sync_all()
                        new = sum(r.get("new", 0) for r in synced["results"])
                        if new:
                            changed = True
                            await self.broadcast(msg("notice", level="info",
                                                     message=f"{new} new message{'s' if new != 1 else ''} in the inbox."))
                if changed:
                    self.desk_changed()
            except Exception:
                log.exception("desk loop tick failed")

    async def _desk_action(self, ws: WebSocket, m: Any) -> None:
        try:
            if m.action == "todo_done":
                todo_tools.complete(m.id)
            elif m.action == "todo_add":
                title, _, due = m.text.partition("@")  # "Call the bank @ tomorrow 10am"
                if not title.strip():
                    raise ToolError("Type what needs doing.")
                todo_tools.add(title, due, source="user")
            elif m.action in ("inbox_read", "inbox_archive"):
                inbox_tools.mark(m.id, "read" if m.action == "inbox_read" else "archive")
            elif m.action == "inbox_sync":
                failed = [r["error"] for r in (await inbox_tools.sync_all())["results"] if not r["ok"]]
                if failed:
                    raise ToolError(failed[0])
            elif m.action == "feeds_refresh":
                await asyncio.to_thread(situation_tools.refresh, False, 20)
            elif m.action == "feeds_add_local":
                loc = await asyncio.to_thread(location.get)
                added = 0
                for preset in situation_tools.presets(loc.get("city", ""), "")[:3]:
                    try:
                        feed = await asyncio.to_thread(situation_tools.add_feed, preset["name"], "rss", preset["url"],
                                                       preset["interval_minutes"], preset["tags"])
                        await asyncio.to_thread(situation_tools.poll_feed, feed)
                        added += 1
                    except ToolError:
                        continue  # already followed, or unreachable right now
                if not added:
                    raise ToolError("No new feed could be added. Check the connection and try again.")
            elif m.action == "memo_start":
                await asyncio.to_thread(voice_memo_tools.recorder.start, m.text)
            elif m.action == "memo_stop":
                await voice_memo_tools.finish_recording(m.text)
            elif m.action == "memo_delete":
                voice_memo_tools.delete_memo(m.id)
        except ToolError as exc:
            await ws.send_text(json.dumps(msg("error", message=str(exc), code="desk")))
        await ws.send_text(json.dumps(msg("desk", **await desk.snapshot(self)), default=str))

    async def refresh_providers(self, retest: bool = False) -> None:
        statuses = await self.router.probe(retest=retest)
        await self.broadcast(msg("providers", providers=[s.to_json() for s in statuses]))

    async def broadcast_selfheal(self) -> None:
        await self.broadcast(msg("selfheal", **self.faults.snapshot()))

    async def _ask_model(self, system: str, user: str) -> str:
        """One plain question to the best available model (used by self-repair). No tools are offered."""
        text = ""
        async for event in self.router.stream(system, [{"role": "user", "content": user}], [], "smart"):
            if isinstance(event, Completion):
                text = event.text or text
        return text

    async def _ask_claude(self, system: str, user: str) -> str:
        """The same question to the owner's Claude subscription, after they said yes to this one repair."""
        text = ""
        client = self.router.client("claude")
        async for event in client.stream((await client.list_models())[0], system, [{"role": "user", "content": user}], []):
            if isinstance(event, Completion):
                text = event.text or text
        return text

    async def _mend(self, fault_id: str) -> None:
        """Something in Jarvis's own code broke: find the cause, prepare a repair, ask once, and go on with the request."""
        wanted = (await asyncio.to_thread(self.store.get_settings))["background"].get("self_repair", True)
        useless = (self.faults.faults.get(fault_id) or {}).get("no_help")
        due = self.healer.due(fault_id)
        if not wanted or self.game or not (due or useless):
            return
        stopped = self.orchestrator.current() if self.orchestrator.busy else None
        async with self._one_repair:
            fault = self.faults.faults.get(fault_id) or {}
            tool = re.match(r"tool (\w+) crashed", fault.get("message", ""))
            what = tool[1] if tool else fault.get("file", "")
            if fault.get("no_help"):  # the last repair changed nothing: away with it, then look again, once
                await asyncio.to_thread(self.healer.rollback, fault_id)
                self.healer.load(fault_id)
            if not due:
                if useless:
                    await self.broadcast(msg("notice", level="warn", message=f"{what} still doesn't work after the repair, so I "
                                             "took the repair back. The Repair page shows what I tried."))
                return
            fault = await self.healer.propose(fault_id, alone=True) or {}
            if fault.get("status") == "open" and fault.get("note", "").startswith("No repair") and "claude" not in self.router.away():
                fault = await self._mend_with_claude(fault_id, what) or fault
            if fault.get("status") != "proposed":
                await self.broadcast(msg("notice", level="warn", message=f"{what} has a fault that I couldn't repair. "
                                         + (fault.get("diagnosis") or "The Repair page shows it.")))
                return
            self._tell("I found out what broke, and I have a repair. Shall I use it?")
            if not await self.orchestrator.offer("self_repair", f"Repair {what}: {fault['diagnosis']}", "This changes Jarvis's own "
                                                 f"code. {fault['check']} After your yes it is tried on a copy first. The original is kept.",
                                                 {"change": fault["diff"].splitlines()}):
                return  # it stays on the Repair page
            fault = await asyncio.to_thread(self.healer.apply, fault_id) or {}
            try:
                live = fault.get("status") == "applied" and self.healer.load(fault_id)
            except Exception:
                log.warning("a repair could not be loaded and is taken back", exc_info=True)
                await asyncio.to_thread(self.healer.rollback, fault_id)
                live = False
            if live and tool and stopped and await self.orchestrator.carry_on(
                    stopped, f"{what} is repaired. Do what I asked for just now; don't repeat what already worked."):
                return
            done = (self.faults.faults.get(fault_id) or {}).get("status") == "applied"
            await self.broadcast(msg("notice", level="info" if done else "warn", message=f"{what} is repaired."
                                     + ("" if live else " It counts from the next start of Jarvis.") if done
                                     else f"The repair of {what} did not work out. Everything is as before."))

    async def _mend_with_claude(self, fault_id: str, what: str) -> dict[str, Any] | None:
        try:
            await self.router.client("claude").list_models()
        except Exception:  # noqa: BLE001 - not installed or not signed in: there is nobody to offer
            return None
        self._tell("I couldn't find the cause by myself. May I ask Claude?")
        if not await self.orchestrator.offer("self_repair", f"Ask Claude why {what} broke", "The model on this computer did not find "
                                             "the cause. Claude would get the kind of fault and parts of Jarvis's own code, nothing "
                                             "of yours. It counts against your Claude plan.", {}):
            return None
        return await self.healer.propose(fault_id, alone=True, ask=self._ask_claude)

    def _tell(self, text: str) -> None:
        voice = (self._voice_settings or {}).get("voice") or {}
        if not self.game and (voice.get("wake_word") or voice.get("speak")):
            self._say(text)

    async def _heal_loop(self) -> None:
        """Recovery: restart services that have stopped. Code is never changed from here."""
        while True:
            await asyncio.sleep(5.0)
            try:
                settings = await asyncio.to_thread(self.store.get_settings)
                wanted = bool((settings.get("voice") or {}).get("wake_word"))
                failed = wanted and self.wake.state == "error" and "microphone" not in self.wake.error.lower()
                await asyncio.to_thread(self.healer.recover, "Wake word listener", failed,
                                        lambda s=settings: self._apply_wake(s), self.wake.error)
            except Exception:
                log.debug("heal loop tick failed", exc_info=True)

    async def set_wake_word(self, enabled: bool) -> None:
        """Turn the wake word on or off from outside the HUD (the notification-area menu)."""
        settings = await asyncio.to_thread(
            self.store.update_settings, validate_settings_patch({"voice": {"wake_word": enabled}}))
        await asyncio.to_thread(self._apply_wake, settings)
        self._want_voice(settings)
        await self.broadcast(msg("settings", settings=settings))
        await self.broadcast_integrations()

    def background_status(self) -> tuple[str, bool]:
        """One line on what the microphone is doing, and whether the wake word is on. Any thread."""
        voice = getattr(self, "_voice_settings", {}).get("voice") or {}
        if not voice.get("wake_word"):
            return "Wake word off · microphone not in use", False
        if self.wake.state == "listening":
            return "Microphone on · listening for the wake word", True
        if self.wake.state == "error":
            return "Wake word is on but the microphone is not working", True
        return "Wake word starting", True

    def _stop_wake(self) -> None:
        with self._wake_lock:
            self.wake.stop()

    def _rename(self, patch: dict[str, Any]) -> None:
        """The spellings learned from the user's voice belong to one name: put them away, and bring back the new one's."""
        settings = self.store.get_settings()
        old, new = wake_mod.answer_to(settings), wake_mod.answer_to(patch)
        if old != new:
            learned = self.store.kv("learned_names", {old: list(settings["voice"].get("wake_aliases") or [])})
            patch["voice"] = {**(patch.get("voice") or {}), "wake_aliases": learned.get(new, [])}

    @property
    def spoken_name(self) -> str:
        return str(self.store.get_settings().get("assistant_name") or "").replace(".", "").strip().title() \
            if wake_mod._called != wake_mod.JARVIS else "Jarvis"

    def _apply_wake(self, settings: dict[str, Any] | None = None) -> None:
        """Blocking: it may wait seconds for the listener to end. Without settings: the newest ones."""
        with self._wake_lock:
            self._tune_wake(settings or self.store.get_settings())

    def _tune_wake(self, settings: dict[str, Any]) -> None:
        if self.game:  # settings changed during a game: they count when it is over
            self._voice_settings = settings
            return
        voice = settings.get("voice") or {}
        self.wake.apply(bool(voice.get("wake_word")), float(voice.get("wake_sensitivity", 0.5)),
                        list(voice.get("wake_aliases") or []), str(voice.get("stt_model") or "base.en"),
                        voice.get("corrections") or {}, wake_mod.answer_to(settings))
        self._wake_ack = (bool(voice.get("wake_ack", True)), str(voice.get("wake_reply", "Yes?")),
                          str(voice.get("tts_voice") or ""))
        self._speak_all = bool(voice.get("speak"))
        # With a dictation shortcut (Wispr Flow) the window still runs: it times when to stop dictation, and its
        # own transcript is the fallback if the dictation app delivers nothing.
        self._dictation_keys = str(voice.get("wake_keys") or "").strip()
        self.wake.capture_enabled = bool(voice.get("wake_listen", True)) or bool(self._dictation_keys)
        self._converse = bool(voice.get("converse", True)) and self.wake.capture_enabled and not self._dictation_keys
        self._voice_settings = settings
        engine = str(voice.get("stt_engine") or "local")
        if engine != "local" and settings.get("privacy_mode") != "local":
            model = str(voice.get("stt_cloud_model") or "")
            self.wake.request_stt = lambda pcm: speech.transcribe(pcm, engine, settings, model)
        else:
            self.wake.request_stt = None
        self.wake.listen_window = float(voice.get("listen_window_s", 10))
        self.wake.listen_pause = float(voice.get("listen_pause_s", 1.2))

    def _say(self, text: str) -> None:
        """Speak with the chosen voice engine; the Windows voice is the fallback."""
        speech.say(text, self._voice_settings, self._system_voice)

    def _system_voice(self, text: str, turn: int) -> None:
        ack.say(text, self._wake_ack[2], turn)

    async def _finish_dictation(self, heard: str) -> None:
        """Stop the dictation app, then make sure the request arrives even if that app delivered nothing."""
        before = self._user_messages
        await self._after_wake(delay=0.0)  # the same shortcut ends hands-free dictation; the app then types the text
        await self.broadcast(msg("voice.session", state="ended", text=""))
        await asyncio.sleep(5.0)
        if heard and self._user_messages == before and not self.orchestrator.busy:
            log.info("the dictation app delivered nothing; using Jarvis's own transcript")
            await self.broadcast(msg("voice.session", state="final", text=heard[:2000]))

    def _on_wake(self, score: float, text: str, stage: str) -> None:
        """Runs on a listener thread. Stages are documented on wake.WakeHandler."""
        ack_on, reply, voice = getattr(self, "_wake_ack", (True, "Yes?", ""))
        listening_mode = self.wake.capture_enabled
        if stage == "early":
            speech.stop()  # the user talks: Jarvis stops talking
            self.call_soon(self.orchestrator.warm_up)  # while the request is still being spoken
            if ack_on:
                ack.chime()  # immediate: the user knows they were heard before they finish speaking
            if self.summon and (self._dictation_keys or not self.floats()):  # a dictation app types into the window in front
                self.summon()
            self.call_soon(lambda: self.broadcast(msg("ui.focus", reason="wake", text="")))
            if listening_mode:
                window = self.wake.listen_window
                self.call_soon(lambda: self.broadcast(msg("voice.session", state="listening", text="", window_s=window)))
                self.call_soon(self.converse)
                self.call_soon(self._turn_down)
            if self._dictation_keys:
                self.call_soon(self._after_wake)  # start the dictation app (Wispr Flow hands-free)
            return
        if stage == "nothing":
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="ended", text="")))
            return
        if stage == "over":  # no sound: that Jarvis has fallen silent says enough
            self.call_soon(self.orchestrator.warm_up)
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="listening", text="", window_s=0, follow=True)))
            return
        if stage == "partial":
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="listening", text=text[:400])))
            return
        if self._dictation_keys and stage in ("ended", "final"):
            self._speak_reply = bool(text)
            self.call_soon(lambda: self._finish_dictation(text))
            return
        if stage == "ended":
            self._reply_turn = speech.turn()  # only the name, or a noise: an answer on its way may still be heard
            if not (self.orchestrator.busy and self._speak_reply):  # else the microphone opens again after the answer
                self._conversing = False  # nobody is talking any more
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="ended", text="")))
            return
        if text and hearing.is_stop(text):
            self.call_soon(self.rest)
            return
        if text:
            # The whole request has been heard: hand it to the agent, and answer aloud when it is done.
            if speech.waiting():
                speech.stop()  # somebody talked over the answer: the rest of it is not wanted
            self._speak_reply = True
            self._handed_over = time.monotonic()
            if self.orchestrator.busy and len(self.orchestrator.pending_approvals()) > 1:
                self._reply_turn = speech.turn()  # the answer on its way may still be heard
                self._say("I'm still on the last one. What you just said waits in the window.")
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="final", text=text[:2000])))
            return
        if ack_on:
            ack.speak(reply, voice)  # listening mode is off: acknowledge the name by voice

    async def rest(self) -> None:
        """"Stop": say, do and hear nothing more until the name is called."""
        self._conversing, self._handed_over = False, 0.0
        speech.stop()
        self.wake.hush()
        await self.broadcast(msg("voice.session", state="ended", text=""))
        await self.orchestrator.cancel()

    async def converse(self) -> None:
        """Listen again after every answer, like in a phone call: while Jarvis works or talks the microphone only waits
        for "stop" or the name, so it never takes its own voice for a request."""
        if self._conversing or not self._converse or not (self.wake.capturing or time.monotonic() - self._handed_over < 5):
            return  # it is on already, not wanted, or was ended before it began
        self._conversing, looked = True, 0.0
        if not self._asked and not speech.talking():
            self._asked = NEVER  # asked while nobody listened, so nobody knows how long ago
        while self._conversing and self._converse and self.wake.state == "listening":
            # Only a question that was asked aloud may be answered without the name, and only for a moment: an "okay"
            # minutes later is meant for somebody else.
            if not self._asked and not speech.talking():
                self._asked = time.monotonic()
            at_work = self.orchestrator.busy and not (self._speak_reply and self.orchestrator.pending_approvals()
                                                      and time.monotonic() - self._asked
                                                      < ANSWER_S + (FINISH_S if self.wake.answering else 0))
            on_its_way = time.monotonic() - self._handed_over < 5
            if self.wake.capturing:
                if self.wake.following and (at_work or speech.talking()) and self.wake.hush(unless_heard=True):
                    await self.broadcast(msg("voice.session", state="ended", text=""))
                elif self.wake.following and time.monotonic() - looked > 1:
                    looked = time.monotonic()
                    if await asyncio.to_thread(playing.others) and self.wake.following and self.wake.hush(unless_heard=True):
                        break
            elif not (at_work or on_its_way or speech.talking()):
                await asyncio.sleep(0.15)  # the last word still hangs in the room
                # A video would be taken for the next request, and its "yes" for an answer to "Should I?".
                if await asyncio.to_thread(playing.others) and not speech.talking():
                    if self.wake.capturing:
                        continue  # the name was called during that look
                    break
                if self._conversing and not speech.talking() and self.wake.listen(follow=True):
                    await self.broadcast(msg("voice.session", state="listening", text="", window_s=0, follow=True))
            await asyncio.sleep(0.1)
        if self.wake.following:
            self.wake.hush()  # nothing may stay open behind a conversation that is over
        if self._conversing:  # something plays, or the microphone or the setting was switched off meanwhile
            self._conversing = False
            await self.broadcast(msg("voice.session", state="ended", text=""))

    async def _turn_down(self) -> None:
        """Other programs are quieter while somebody speaks to Jarvis, so that it hears them and not a video."""
        try:
            await asyncio.to_thread(playing.turn_down)
            while self.wake.capturing and not self.wake.following:
                await asyncio.sleep(0.1)
        finally:
            await asyncio.to_thread(playing.turn_back)

    def _on_level(self, level: float) -> None:
        self.call_soon(lambda: self.broadcast(msg("voice.level", level=round(level, 3))))

    def _on_speaking(self, level: float | None) -> None:
        self.call_soon(lambda: self.broadcast(msg("voice.speaking", level=None if level is None else round(level, 3))))

    async def _after_wake(self, delay: float = 0.45) -> None:
        """Press the user's dictation shortcut (Wispr Flow hands-free): once to start, once more to finish."""
        keys = self._dictation_keys
        if not keys:
            return
        from .tools import computer

        await asyncio.sleep(delay)  # let the window come forward and the command bar take focus
        try:
            await computer.ui_hotkey(computer.HotkeyArgs(keys=keys))
        except Exception as exc:  # noqa: BLE001 - a failed key press must not break waking
            log.warning("could not press the dictation shortcut: %s", exc)

    # -- voice training ---------------------------------------------------------------------------------

    def _training_state(self, state: str, **extra: Any) -> dict[str, Any]:
        t = self._trainer
        return msg("voice.training", state=state, index=t.index if t else 0, total=len(voice_training.PASSAGE),
                   sentence=t.sentence() if t else "", **extra)

    async def _voice_train(self, ws: WebSocket, action: str) -> None:
        if action == "start":
            if self._trainer is not None:
                return
            self._trainer = voice_training.Trainer(name=await asyncio.to_thread(lambda: self.spoken_name))
            if not self.wake.set_training(self._training_utterance):
                self._trainer = None
                await ws.send_text(json.dumps(msg("voice.training", state="unavailable", index=0, total=0, sentence="")))
                return
            await self.broadcast(self._training_state("reading"))
        elif action == "skip" and self._trainer is not None:
            self._trainer.skip()
            await self._training_advance({})
        elif action == "cancel" and self._trainer is not None:
            self.wake.set_training(None)
            self._trainer = None
            await self.broadcast(msg("voice.training", state="cancelled", index=0, total=0, sentence=""))

    def _training_utterance(self, pcm: Any, text: str) -> None:
        """Runs on the transcriber thread for each utterance while a training run is reading."""
        trainer = self._trainer
        if trainer is None or trainer.finished:
            return
        verdict = trainer.offer(pcm, text)
        self.call_soon(lambda: self._training_advance(verdict))

    async def _training_advance(self, verdict: dict[str, Any]) -> None:
        trainer = self._trainer
        if trainer is None:
            return
        if not trainer.finished:
            await self.broadcast(self._training_state("reading", heard=verdict.get("heard", ""),
                                                      note=verdict.get("note", ""), accepted=verdict.get("accepted", True)))
            return
        self.wake.set_training(None)
        await self.broadcast(self._training_state("evaluating", heard=verdict.get("heard", "")))
        try:
            result = await asyncio.to_thread(self._training_finish, trainer)
        except Exception:
            log.exception("voice training evaluation failed")
            self._trainer = None
            await self.broadcast(msg("voice.training", state="failed", index=0, total=0, sentence=""))
            return
        self._trainer = None
        settings = await asyncio.to_thread(self.store.get_settings)
        voice = settings["voice"]
        aliases = list(dict.fromkeys([*voice.get("wake_aliases", []), *result["aliases"]]))[:12]
        merged = {**voice.get("corrections", {}), **result["corrections"]}
        patch = {"voice": {"wake_aliases": aliases, "corrections": dict(list(merged.items())[:150]),
                           "stt_model": result["model"], "trained_at": now_iso()}}
        settings = await asyncio.to_thread(self.store.update_settings, validate_settings_patch(patch))
        await asyncio.to_thread(self._apply_wake, settings)
        await self.broadcast(msg("settings", settings=settings))
        await self.broadcast(msg("voice.training", state="done", index=len(voice_training.PASSAGE),
                                 total=len(voice_training.PASSAGE), sentence="", result=result))

    def _training_finish(self, trainer: voice_training.Trainer) -> dict[str, Any]:
        """Score the run, learn from it, and try the larger model on the same audio. Blocking."""
        if not trainer.heard:
            return {"sentences": 0, "skipped": len(trainer.skipped), "model": self.wake.model_name, "models": [],
                    "aliases": [], "corrections": {}, "before": 0.0, "after": 0.0}
        current = self.wake.model_name
        scores: dict[str, float] = {}
        transcripts: dict[str, list[str]] = {current: trainer.heard}
        scores[current], _ = trainer.score(trainer.heard)
        other = next((m for m in voice_training.MODELS if m != current), None)
        free_gb = psutil.virtual_memory().available / 1073741824
        if other and free_gb >= 3.0 and (scores[current] < 0.97 or current != "base.en"):
            try:
                model = wake_mod.load_stt(other)  # downloads once (small.en is about 480 MB)
                transcripts[other] = [wake_mod.transcribe(model, pcm) for pcm in trainer.audio]
                scores[other], _ = trainer.score(transcripts[other])
                del model
            except Exception as exc:  # noqa: BLE001 - the comparison is optional; keep the current model
                log.warning("could not evaluate %s: %s", other, exc)
        # Prefer the smaller, faster model unless the larger one is clearly better for this voice.
        best = current
        for name, value in scores.items():
            margin = 0.03 if voice_training.MODELS.index(name) > voice_training.MODELS.index(best) else -0.03
            if value > scores[best] + margin:
                best = name
        before, alignments = trainer.score(transcripts[best])
        aliases, corrections = voice_training.learn(alignments, trainer.name.lower())
        after, _ = trainer.score(transcripts[best], corrections)
        names = sum(1 for s in trainer.kept_sentences() if trainer.name in s)
        heard_names = sum(1 for t in transcripts[best] if wake_mod.find_wake(t, tuple(aliases))[0])
        return {"sentences": len(trainer.heard), "skipped": len(trainer.skipped), "model": best,
                "models": [{"name": n, "accuracy": round(v, 3)} for n, v in scores.items()],
                "aliases": aliases, "corrections": corrections, "before": round(before, 3), "after": round(after, 3),
                "name_sentences": sum(1 for s in trainer.kept_sentences() if trainer.name in s),
                "name_recognised": heard_names, "name_total": names}

    async def integrations(self) -> dict[str, Any]:
        settings = await asyncio.to_thread(self.store.get_settings)
        mail = settings.get("email") or {}
        return {
            "email": {"configured": bool(mail.get("address") and mail.get("imap_host") and mail.get("smtp_host")),
                      "has_password": await asyncio.to_thread(secrets.has_key, "email")},
            "mcp": self.mcp.status(),
            "tool_count": len(REGISTRY),
            "tools": [
                {"name": t.name, "description": t.description, "tier": int(t.tier),
                 "module": (t.handler.__module__ or "").rsplit(".", 1)[-1].replace("_tools", "").replace("_", " ")}
                for t in sorted(REGISTRY.values(), key=lambda t: t.name)
            ],
            "wake": self.wake.status(),
            "game": self.game,
            "floating": self.floats(),
            "voices": await asyncio.to_thread(ack.list_voices),
            "default_voice": await asyncio.to_thread(ack.default_voice),
            "vault": sorted((await asyncio.to_thread(self.store.kv, "vault")).keys()),
            "speech": await asyncio.to_thread(speech.catalogue, settings),
        }

    async def broadcast_integrations(self) -> None:
        await self.broadcast(msg("integrations", **await self.integrations()))

    async def ready_payload(self) -> dict[str, Any]:
        return msg(
            "ready", v=PROTOCOL_VERSION, version=__version__, state=self.orchestrator.state,
            settings=await asyncio.to_thread(self.store.get_settings),
            providers=[s.to_json() for s in self.router.statuses()],
            history=await self.orchestrator.history_payload(),
            approvals=self.orchestrator.pending_approvals(),
            hotkeys=HOTKEYS, busy=self.orchestrator.busy,
            has_window=self.window_control is not None, can_background=self.can_background,
            integrations=await self.integrations(),
            avatar=await asyncio.to_thread(digital_human_tools.current_state),
        )

    async def _update(self, install: bool, quiet: bool = False) -> None:
        """Look for a newer release and, once the user has said so, fetch it and hand it over.

        `quiet` is the daily look: what it finds is fetched and waits for the next start."""
        async def tell(state: str, **more: Any) -> None:
            message = msg("update", state=state, **more)
            self._update_told = None if state == "ready" else message  # "ready" is acted on, so it is said only once
            await self.broadcast(message)

        waiting = await asyncio.to_thread(updates.waiting)
        try:
            if not install or not (self._release or waiting):
                await tell("checking")
                self._release = await asyncio.to_thread(updates.check)
                if not self._release:
                    await asyncio.to_thread(updates.forget)  # also one that has been withdrawn since
                    await tell("current")
                    return
            release = self._release or waiting
            about = {k: release[k] for k in ("version", "notes", "size")}
            if not waiting or waiting["version"] != release["version"]:
                if not (install or quiet) or quiet and release["version"] == await asyncio.to_thread(updates.failed):
                    await tell("available", **about)
                    return
                await tell("downloading", percent=0, **about)
                waiting = None  # the download takes its place
                file = await asyncio.to_thread(updates.download, release, lambda percent: self.call_soon(
                    lambda: tell("downloading", percent=percent, **about)))
                ready = await asyncio.to_thread(updates.unpack, file, release["version"])
                await asyncio.to_thread(updates.keep, release, ready)
            if quiet and not await self._updates_wanted():  # switched off meanwhile
                await asyncio.to_thread(updates.forget)
                await tell("idle")
                return
            if not install:
                await tell("waiting", **about)
                return
            if not (taken := await asyncio.to_thread(updates.take)):
                raise updates.UpdateError("The update is gone. Look for it again.")
            await tell("ready", path=str(taken), **about)  # the Mac app takes over from here
            if sys.platform == "win32":
                await asyncio.to_thread(updates.start_setup, taken)
                if self.quit_for_update:
                    await asyncio.to_thread(self.quit_for_update)
        except Exception as exc:  # whatever GitHub answers, the window must not stay at "checking"
            if not isinstance(exc, updates.UpdateError):
                log.warning("the update failed", exc_info=True)
            if isinstance(exc, updates.SignInNeeded):
                await tell("signin", error=str(exc))
            elif not quiet:
                await tell("failed", error=str(exc) if isinstance(exc, updates.UpdateError)
                           else f"The update could not be installed: {exc}")
            elif waiting:
                await tell("waiting", **{k: waiting[k] for k in ("version", "notes", "size")})
            else:
                await tell("idle")
        finally:
            self._updating = False

    async def _models(self, error: str = "") -> None:
        """What the model list in Settings and in the setup shows."""
        have = await local_models.installed()
        pc = await asyncio.to_thread(local_models.computer)
        settings = await asyncio.to_thread(self.store.get_settings)
        used = settings["models"].get("ollama") or next(
            (s.model for s in self.router.statuses() if s.id == "ollama" and s.model), None)
        await self.broadcast(msg(
            "models", ollama="ok" if have is not None else "stopped" if local_models.has_ollama() else "missing",
            computer=pc, models=local_models.listing(have or {}, pc, used), used=used if used in (have or {}) else None,
            pull=self._pulling, error=error))

    async def _models_action(self, m: protocol.ModelsAction) -> None:
        try:
            if m.action == "cancel":
                if self._pull:
                    self._pull.cancel()  # Ollama stops when nobody listens any more
                self._pulling = None
            if m.action in ("pull", "reset"):
                name = local_models.clean(m.name) if m.action == "pull" else local_models.recommended(
                    await asyncio.to_thread(local_models.computer))
                if not name:
                    raise local_models.ModelError("This computer has too little memory for a model of its own. "
                                                  "Claude or another AI in the cloud suits it better.")
                have = await local_models.installed()
                if have is None:
                    raise local_models.ModelError("Ollama is not running. It is the free program that runs the models.")
                if mine := local_models.here(name, have):
                    await self._use_model(mine)
                elif self._pull and not self._pull.done():
                    raise local_models.ModelError("One model is being downloaded already.")
                else:
                    self._pulling = {"name": name, "title": local_models.title(name), "percent": 0, "size": 0}
                    self._pull = asyncio.create_task(self._pull_model(name))
                    self._tasks.append(self._pull)  # it ends with Jarvis
            elif m.action == "delete":
                name = local_models.clean(m.name)
                await local_models.delete(name)
                if (await asyncio.to_thread(self.store.get_settings))["models"].get("ollama") == name:
                    await self._use_model(None)
                else:
                    await self.refresh_providers()
        except local_models.ModelError as exc:
            await self._models(str(exc))
        except Exception:
            log.exception("%s for a model failed", m.action)
            await self._models("That didn't work. The log says more.")
        else:
            await self._models()

    async def _use_model(self, name: str | None) -> None:
        settings = await asyncio.to_thread(self.store.update_settings, {"models": {"ollama": name}})
        await self.broadcast(msg("settings", settings=settings))
        await self.refresh_providers()

    async def _pull_model(self, name: str) -> None:
        error, told = "", 0.0
        try:
            async for percent, size in local_models.pull(name):
                self._pulling = {"name": name, "title": local_models.title(name), "percent": percent, "size": size}
                if time.monotonic() - told > 0.5:
                    told = time.monotonic()
                    await self.broadcast(msg("models", pull=self._pulling))
            if await local_models.uses_tools(name):
                await self._use_model(name)
                await self.broadcast(msg("notice", level="info", message=f"{local_models.title(name)} is ready and answers from now on."))
            else:
                error = f"{name} is here, but it cannot use tools, so Jarvis could only chat with it. Choose another one."
        except local_models.ModelError as exc:
            error = str(exc)
        except Exception:  # whatever Ollama answers, the window must not stay at "downloading"
            log.exception("downloading a model failed")
            error = f"{name} could not be downloaded."
        self._pulling = None
        await self._models(error)
        if error:
            await self.broadcast(msg("notice", level="warn", message=error))

    async def _updates_wanted(self) -> bool:
        return bool((await asyncio.to_thread(self.store.get_settings))["background"].get("auto_update", True))

    async def _update_loop(self) -> None:
        """Soon after the start and then once a day, by the clock: a computer that sleeps does not count the hours."""
        await asyncio.sleep(60)
        if not (self._updating or await asyncio.to_thread(updates.waiting) or await asyncio.to_thread(updates.failed)):
            await asyncio.to_thread(updates.forget)  # left over from the last update
        due = 0.0
        while updates.automatic():
            if time.time() >= due and not self.game and not self._updating and await self._updates_wanted():
                self._updating = True
                try:
                    await self._update(False, quiet=True)
                except Exception:
                    log.exception("looking for an update failed")
                offline = (self._update_told or {}).get("state") == "idle"
                due = time.time() + (3600 if offline else 86400)
            await asyncio.sleep(600)

    # -- message dispatch -----------------------------------------------------------------------

    async def _run_center(self, ws: WebSocket, request: protocol.RunCenter) -> None:
        detail = None
        result = None
        error = None
        try:
            if request.action == "cancel":
                if not await self.bg_runner.cancel(request.id):
                    raise ValueError("This run can no longer be cancelled.")
            else:
                detail, result = await asyncio.to_thread(
                    workflows.handle_request, request, self.bg_engine, self.store, self.scheduler
                )
        except (ValueError, OSError) as exc:
            error = str(exc)
        tasks = await asyncio.to_thread(self.bg_engine.list_tasks)
        saved = await asyncio.to_thread(self.store.kv, workflows.SAVED_KEY)
        schedules = await asyncio.to_thread(self.scheduler.list_routines, workflows.ROUTINE_TYPE)
        await ws.send_json(msg("runs.page", tasks=tasks, saved=list(saved.values()), schedules=schedules,
                               detail=detail, result=result, error=error, poll=request.poll))

    async def handle(self, ws: WebSocket, m: Any) -> None:
        orch = self.orchestrator
        match m:
            case protocol.UserMessage():
                self._user_messages += 1
                await orch.submit(m.text.strip())
                self._handed_over = 0.0
            case protocol.RunCancel():
                await self.rest()
            case protocol.WindowOpen():
                if self.summon:
                    await asyncio.to_thread(self.summon)
                await self.broadcast(msg("ui.focus", reason="hotkey"))
            case protocol.ApprovalRespond():
                if not orch.resolve_approval(m.approval_id, m.decision, m.remember):
                    await ws.send_text(json.dumps(msg("error", message="That approval has already been resolved.",
                                                      code="stale_approval")))
            case protocol.RunCenter():
                await self._run_center(ws, m)
            case protocol.ConversationNew():
                await orch.new_conversation()
            case protocol.SettingsSet():
                try:
                    patch = validate_settings_patch(m.patch)
                except ValueError as exc:
                    await ws.send_text(json.dumps(msg("error", message=f"Setting rejected: {exc}", code="settings")))
                    return
                if "assistant_name" in patch:
                    await asyncio.to_thread(self._rename, patch)
                bg_patch, voice_patch = patch.get("background") or {}, patch.get("voice") or {}
                # What starts at sign-in follows three switches: the app itself, or else the small wake listener.
                if "start_at_login" in bg_patch or (self.can_background and (
                        "wake_when_closed" in bg_patch or "wake_word" in voice_patch)):
                    try:
                        current = await asyncio.to_thread(self.store.get_settings)
                        merged = {"background": {**(current.get("background") or {}), **bg_patch},
                                  "voice": {**(current.get("voice") or {}), **voice_patch}}
                        await asyncio.to_thread(tray.set_login_entry, tray.login_mode_for(merged))
                    except OSError as exc:
                        await ws.send_text(json.dumps(msg(
                            "error", message=f"Could not change the sign-in entry: {exc}", code="settings")))
                        return
                settings = await asyncio.to_thread(self.store.update_settings, patch)
                if "pins" in (patch.get("routing") or {}):
                    # Settings merge, so an emptied or shortened list of named models has to be written whole.
                    await asyncio.to_thread(self.store.replace_setting, "routing",
                                            {**settings["routing"], "pins": patch["routing"]["pins"]})
                    settings = await asyncio.to_thread(self.store.get_settings)
                if "corrections" in voice_patch:  # the same: one that was forgotten has to go
                    await asyncio.to_thread(self.store.replace_setting, "voice",
                                            {**settings["voice"], "corrections": voice_patch["corrections"]})
                    settings = await asyncio.to_thread(self.store.get_settings)
                await self.broadcast(msg("settings", settings=settings))
                if {"voice", "privacy_mode", "assistant_name"} & patch.keys():  # first: "local only" counts at once
                    self._tasks.append(asyncio.create_task(asyncio.to_thread(self._apply_wake)))  # Stop must not wait
                    self._want_voice(settings)
                if {"privacy_mode", "routing", "models"} & patch.keys():
                    await self.refresh_providers()
                if (patch.get("background") or {}).get("auto_update") is False and not self._updating:
                    await asyncio.to_thread(updates.forget)
                    self._update_told = msg("update", state="idle")
                    await self.broadcast(self._update_told)
                if "mcp_servers" in patch:
                    # A null value removes a server; drop those keys so they do not linger in storage.
                    servers = {k: v for k, v in (settings.get("mcp_servers") or {}).items() if v}
                    if servers != settings.get("mcp_servers"):
                        await asyncio.to_thread(self.store.replace_setting, "mcp_servers", servers)
                        await self.broadcast(msg("settings", settings=await asyncio.to_thread(self.store.get_settings)))
                    await self.mcp.sync(servers)
                if "custom_providers" in patch:
                    kept = {k: v for k, v in (settings.get("custom_providers") or {}).items() if v}
                    if kept != settings.get("custom_providers"):
                        await asyncio.to_thread(self.store.replace_setting, "custom_providers", kept)
                        settings = await asyncio.to_thread(self.store.get_settings)
                        await self.broadcast(msg("settings", settings=settings))
                    self._tasks.append(asyncio.create_task(asyncio.to_thread(self._apply_wake)))
                    await self.refresh_providers()
                if "phone" in patch:
                    await self.phone.apply(settings)
                    await self._send_connections()
                if "location" in patch:
                    location.set_override(settings.get("location") or None)
                    self.desk_changed()
                if {"mcp_servers", "email", "voice"} & patch.keys():
                    await self.broadcast_integrations()
            case protocol.SecretSet():
                try:
                    await asyncio.to_thread(secrets.set_key, m.provider, m.value)
                except ValueError as exc:
                    await ws.send_text(json.dumps(msg("error", message=f"Key not saved: {exc}", code="secret")))
                    return
                except Exception as exc:  # noqa: BLE001 - keyring backends raise assorted errors
                    log.warning("keyring write failed: %s", type(exc).__name__)
                    await ws.send_text(json.dumps(msg("error", message=f"{host.KEYSTORE_NAME[0].upper()}{host.KEYSTORE_NAME[1:]} refused the key.",
                                                      code="secret")))
                    return
                await self.broadcast(msg("notice", level="info",
                                         message=("Key saved." if m.value.strip() else "Key removed.")))
                settings = await asyncio.to_thread(self.store.get_settings)
                is_provider = m.provider in PROVIDER_BY_ID or m.provider in (settings.get("custom_providers") or {})
                if m.provider != "email" and not is_provider:
                    # A free-form key for MCP servers and other integrations: track its name (never its value).
                    await asyncio.to_thread(self.store.kv_set_item, "vault", m.provider, bool(m.value.strip()))
                if is_provider:
                    await self.refresh_providers()
                else:
                    await self.broadcast_integrations()
            case protocol.WeatherGet():
                try:
                    report = await weather_tools.fetch_report(m.location.strip(), m.units, fresh=m.fresh)
                    await ws.send_text(json.dumps(msg("weather", report=report, error=""), default=str))
                except ToolError as exc:
                    await ws.send_text(json.dumps(msg("weather", report=None, error=str(exc))))
            case protocol.DeskGet():
                # In the background: building it can take seconds, and an approval or Stop must not wait behind it.
                if m.fresh:
                    self.call_soon(self._fresh_desk)
                else:
                    self.desk_changed()
            case protocol.DeskAction():
                await self._desk_action(ws, m)
            case protocol.ConnectionsGet():
                await self._send_connections(ws)
            case protocol.HealthAction():
                await self._health_action(ws, m)
            case protocol.PhoneAction():
                await self._phone_action(ws, m)
            case protocol.ProvidersRefresh():
                await self.refresh_providers(retest=m.retest)
            case protocol.AuditQuery():
                items, more = await asyncio.to_thread(
                    self.store.query_audit, limit=m.limit, before_id=m.before_id, tool=m.tool, min_tier=m.min_tier)
                await ws.send_text(json.dumps(msg("audit.page", items=items, has_more=more,
                                                  append=m.before_id is not None), default=str))
            case protocol.VoiceListen():
                if self.wake.capturing:  # the second click
                    self._conversing = False
                    self.wake.hush()
                    await self.broadcast(msg("voice.session", state="ended", text=""))
                    return
                speech.stop()
                if self.wake.listen():
                    await self.broadcast(msg("voice.session", state="listening", text="", window_s=self.wake.listen_window))
                    self.call_soon(self.converse)
                    self.call_soon(self._turn_down)
                else:
                    if self.summon and self.floats():
                        await asyncio.to_thread(self.summon)  # the floating globe has no room for a message
                    await self.broadcast(msg("notice", level="info",
                                             message=f"I can't listen yet. Turn on “Hey {self.spoken_name}” under Settings, Voice."))
            case protocol.VoicePreview():
                settings = await asyncio.to_thread(self.store.get_settings)
                if m.voice in phonon.VOICES:  # one of Jarvis's own voices, tried out before it is saved
                    settings = {**settings, "voice": {**settings["voice"], "tts_engine": "phonon", "tts_cloud_voice": m.voice}}
                own = m.voice in phonon.VOICES or not m.voice
                chosen = m.voice or str(settings["voice"].get("tts_voice") or "")
                speech.stop()
                speech.say(f"Hi, it's {self.spoken_name}. This is how I sound when we talk. So, what are we doing today?", settings if own else {},
                           lambda text, turn: ack.say(text, chosen, turn))
            case protocol.VoiceTrain():
                await self._voice_train(ws, m.action)
            case protocol.WakeCalibrate():
                def done(heard: list[str]) -> None:
                    aliases = tuple(self.wake.aliases or ())
                    items = [{"text": t[:120], "recognised": wake_mod.find_wake(t, aliases)[0],
                              "alias": " ".join(wake_mod.normalise_phrase(t).split()[:3])} for t in heard]
                    self.call_soon(lambda: self.broadcast(msg("wake.calibration", state="done", items=items)))

                if self.wake.calibrate(done):
                    await self.broadcast(msg("wake.calibration", state="listening", items=[]))
                else:
                    await ws.send_text(json.dumps(msg("wake.calibration", state="unavailable", items=[])))
            case protocol.ClientError():
                self.faults.record("DisplayError", m.message, m.stack, source="display")
            case protocol.SelfHeal():
                if m.action == "propose":
                    # Diagnosis takes a while (several model calls): run it in the background.
                    task = asyncio.create_task(self.healer.propose(m.fault_id))
                    self._tasks.append(task)
                elif m.action == "apply":
                    # Reached only from the user's button. The try on a copy takes a while too.
                    self._tasks.append(asyncio.create_task(asyncio.to_thread(self.healer.apply, m.fault_id)))
                elif m.action == "rollback":
                    await asyncio.to_thread(self.healer.rollback, m.fault_id)
                elif m.action == "dismiss":
                    self.healer.dismiss(m.fault_id)
                await ws.send_text(json.dumps(msg("selfheal", **self.faults.snapshot())))
            case protocol.ModelsAction():
                self._tasks.append(asyncio.create_task(self._models_action(m)))  # starting Ollama takes a while
            case protocol.UpdateAction():
                if m.action == "page":
                    await asyncio.to_thread(webbrowser.open, updates.PAGE)
                elif not self._updating:
                    self._updating = True
                    self.call_soon(lambda: self._update(m.action == "install"))
            case protocol.WindowControl():
                if self.window_control:
                    await asyncio.to_thread(self.window_control, m.action)


def create_app(hub: Hub, port: int = PORT) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await hub.start()
        yield
        await hub.stop()

    app = FastAPI(title="Jarvis core", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    if DEV:
        app.add_middleware(CORSMiddleware, allow_origins=sorted(DEV_ORIGINS),
                           allow_methods=["GET"], allow_headers=["Authorization"])

    @app.get("/api/health")
    async def health() -> JSONResponse:
        return JSONResponse({"ok": True, "version": __version__})

    @app.get("/api/runs/{task_id}/workbook")
    async def run_workbook(task_id: str, request: Request) -> Response:
        host = request.headers.get("host", "")
        auth = request.headers.get("authorization", "")
        if host not in allowed_hosts(port) or not hmac.compare_digest(
            auth.encode(), f"Bearer {hub.token}".encode(),
        ):
            return Response(status_code=403)
        if not re.fullmatch(r"[a-f0-9]{16}|[a-f0-9]{32}", task_id):
            return Response(status_code=404)
        workbook = await asyncio.to_thread(hub.bg_engine.get_workbook, task_id)
        if workbook is None:
            return Response(status_code=404)
        return Response(workbook, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Content-Disposition": f'attachment; filename="reconciliation-{task_id}.xlsx"'})

    @app.get("/api/pair")
    async def pair(request: Request) -> JSONResponse:
        """Return the WebSocket token for mobile pairing."""
        host = request.headers.get("host", "")
        if not LAN or host not in allowed_hosts(port):  # any program here could ask for it, so it is off by default
            return JSONResponse({"error": "forbidden"}, status_code=403)
        req_host = host.rsplit(":", 1)[0]
        return JSONResponse({"token": hub.token, "version": __version__, "ws": f"ws://{req_host}:{port}/ws"})

    @app.get("/api/map/tile/{layer}/{z}/{x}/{y}")
    async def map_tile(layer: str, z: int, x: int, y: int, request: Request) -> Response:
        """Map tiles for the HUD, fetched by the core so provider keys never reach the display."""
        host = request.headers.get("host", "")
        auth = request.headers.get("authorization", "")
        if host not in allowed_hosts(port) or not hmac.compare_digest(
            auth.encode(), f"Bearer {hub.token}".encode(),
        ):
            return Response(status_code=403)
        if layer not in ("base", "traffic"):
            return Response(status_code=404)
        try:
            body, content_type, _provider = await maps.fetch_tile(z, x, y, layer)
        except ToolError:
            return Response(status_code=404)
        except Exception:  # noqa: BLE001 - a missing tile must never take the core down
            log.debug("map tile failed", exc_info=True)
            return Response(status_code=502)
        if content_type not in ("image/png", "image/jpeg", "image/webp"):
            return Response(status_code=502)
        return Response(body, media_type=content_type,
                        headers={"Cache-Control": "private, max-age=120", "X-Content-Type-Options": "nosniff"})

    @app.get(mcp_oauth.CALLBACK_PATH)
    async def mcp_sign_in_done(request: Request) -> HTMLResponse:
        """Where the browser lands after the user approves a connector. Loopback only; one-time state required."""
        if request.headers.get("host", "") not in allowed_hosts(port):
            return HTMLResponse("Not allowed.", status_code=403)
        q = request.query_params
        state, code, error = q.get("state", "")[:512], q.get("code", "")[:4096], q.get("error", "")[:120]
        if error:
            ok = False
            hub.mcp.sign_ins.fail(state, error)
        else:
            ok = hub.mcp.sign_ins.complete(state, code, q.get("iss"))
        title = "Signed in" if ok else "Sign-in did not complete"
        body = ("You can close this tab and return to Jarvis." if ok
                else "Jarvis was not waiting for this sign-in, or it was refused. Remove the connector in Jarvis and add it again.")
        page = (f"<!doctype html><meta charset=utf-8><title>Jarvis</title><body style='font:16px system-ui;background:#06101d;"
                f"color:#d6ecff;display:grid;place-items:center;height:100vh;margin:0'><div><h1>{title}</h1><p>{body}</p></div>")
        return HTMLResponse(page, status_code=200 if ok else 400,
                            headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        # Browsers always send Origin on WebSocket handshakes, so a hostile page is rejected here even
        # before the token check; the Host check defeats DNS rebinding.
        origin = ws.headers.get("origin")
        host = ws.headers.get("host", "")
        if host not in allowed_hosts(port) or (origin is not None and origin not in allowed_origins(port)):
            await ws.close(code=4403)
            return
        await ws.accept()
        try:
            first = protocol.client_adapter.validate_json(await asyncio.wait_for(ws.receive_text(), timeout=5))
            if not isinstance(first, protocol.Hello) or not hmac.compare_digest(first.token, hub.token):
                raise ValueError("bad hello")
        except (TimeoutError, ValidationError, ValueError, WebSocketDisconnect):
            with suppress(RuntimeError):
                await ws.close(code=4401)
            return

        queued = hub.joining[ws] = [json.dumps(hub._update_told)] if hub._update_told else []
        try:
            await ws.send_text(json.dumps(await hub.ready_payload(), default=str))
            while queued:
                await ws.send_text(queued.pop(0))
            hub.clients.add(ws)  # no await since the queue was seen empty, so nothing falls between the two
            del hub.joining[ws]
            _msg_times: list[float] = []
            _MAX_MSG_PER_MIN = 60
            import time as _time
            while True:
                raw = await ws.receive_text()
                now_t = _time.monotonic()
                _msg_times = [t for t in _msg_times if now_t - t < 60]
                if len(_msg_times) >= _MAX_MSG_PER_MIN:
                    await ws.send_text(json.dumps(msg("error", message="Rate limit exceeded.", code="rate_limit")))
                    continue
                _msg_times.append(now_t)
                if len(raw) > 100_000:
                    await ws.send_text(json.dumps(msg("error", message="Message too large.", code="protocol")))
                    continue
                try:
                    parsed = protocol.client_adapter.validate_json(raw)
                except ValidationError:
                    await ws.send_text(json.dumps(msg("error", message="Malformed message.", code="protocol")))
                    continue
                try:
                    await hub.handle(ws, parsed)
                except Exception:
                    log.exception("handler failed for %s", getattr(parsed, "type", "?"))
                    await ws.send_text(json.dumps(msg("error", message="Jarvis could not process that.",
                                                      code="internal")))
        except WebSocketDisconnect:
            pass
        finally:
            hub.joining.pop(ws, None)
            hub.clients.discard(ws)

    if UI_DIST.is_dir():
        app.mount("/", _HudFiles(directory=UI_DIST, html=True), name="ui")
    else:
        @app.get("/")
        async def no_ui() -> PlainTextResponse:
            return PlainTextResponse("HUD not built. Run: npm --prefix ui install && npm --prefix ui run build",
                                     status_code=503)

    return app


__all__ = ["HOST", "Hub", "create_app"]
