"""Offer the model only the tools a request is likely to need.

Sending every tool definition with every request costs about 27 000 tokens per model call, which is most of
the wait before a reply starts. A request is matched against tool names and descriptions; the matches, their
sibling tools, a small always-on set and anything already used in the conversation are offered. `tool_search`
is always offered, so a tool that was left out can still be found and used in the same run.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import Field

from ..policy import Tier
from .registry import ALWAYS_FIRST, REGISTRY, Args, Tool, tool

SMALL_REGISTRY = 60  # at or below this many tools, selection is not worth the risk of leaving one out
MAX_OFFERED = 70
TOP_MATCHES = 12

CORE: frozenset[str] = frozenset({
    "tool_search", "shell_run", "system_status",
    "files_list", "files_read", "files_write", "files_search", "files_open",
    "apps_open", "apps_search", "windows_list", "window_focus", "window_close", "web_open",
    "clipboard_read", "clipboard_write", "volume_set", "media_control", "screen_capture", "screen_look",
    "ui_snapshot", "ui_steps", "ui_click", "ui_type", "ui_hotkey", "screen_show",
    "browser_open", "browser_snapshot", "browser_read", "browser_click", "browser_type",
    "weather_get", "timer_set", "reminder_set", "memory_remember", "memory_recall", "note_add",
    "model_switch", "model_current",
    "project_open", "project_status", "script_run", "claude_task", "job_list",
})

# For models on this computer: always the same short list. They choose better from it, and as long as it stays the same
# they don't have to read it again, which is most of the wait. Anything else is added only when the words clearly ask
# for it, or found with tool_search.
LEAN_CORE: frozenset[str] = frozenset({
    "tool_search", "system_status", "apps_open", "window_close", "web_open", "files_search", "files_open",
    "volume_set", "media_control", "timer_set", "reminder_set", "memory_remember", "memory_recall", "weather_get",
    "game_start", "project_open", "project_status", "script_run", "claude_task", "git_action", "job_list",
    "job_output", "job_stop", "project_list", "package_add", "app_reload", "device_list", "device_start", "ping_check",
    "files_sort", "files_rename_many", "files_undo_moves", "music_play", "youtube_play", "todo_add", "power_action",
    "brightness_set", "window_focus", "time_now", "todo_list", "calendar_events", "inbox_list", "files_delete",
    "clipboard_read", "screen_look", "ui_snapshot", "ui_click", "ui_type",
})
LEAN_EXTRAS = 5
LEAN_CLEAR = 6.0  # two words of the request are in the tool's name
ALWAYS_FIRST.update(LEAN_CORE)
# Older doubles that want a path instead of a project's name; project_status, git_action and script_run do it better
# (files_search finds what file_find and its like do, weather_get knows the air), and "commit … with the message …" is not about the inbox.
LEAN_HIDDEN = frozenset({"git_status", "project_launch", "quick_volume_set", "security_lock", "error_explain",
                         "file_find", "file_name_search", "file_search", "inbox_ingest", "air_quality"})

_STOP = frozenset("""a an the to of in on at for from with by and or is are was be it this that these those my me
i you your we our can could would should will please do does did have has had what which who how when where
why some any all get set make show tell give want need like just now up out about into over there here then
jarvis hey hi ok okay""".split())

# What people say → words that appear in tool names and descriptions.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "mail": ("email",), "inbox": ("email", "inbox"), "song": ("music",), "track": ("music", "media"),
    "playlist": ("music",), "alarm": ("timer", "reminder"), "remind": ("reminder",), "meeting": ("schedule",),
    "calendar": ("schedule",), "light": ("ha", "brightness"), "lamp": ("ha",), "thermostat": ("ha", "temperature"),
    "photo": ("image", "screenshot"), "picture": ("image", "screenshot"), "draw": ("image",),
    "pdf": ("file", "extract", "document"), "message": ("telegram", "whatsapp", "inbox"),
    "text": ("whatsapp", "telegram"), "news": ("situation", "research", "briefing"),
    "morning": ("briefing",), "aqi": ("weather", "air"), "air": ("weather",), "pollution": ("weather", "air"),
    "rain": ("weather",), "forecast": ("weather",), "temperature": ("weather",), "humidity": ("weather",),
    "video": ("youtube",), "watch": ("youtube",), "fly": ("flight",), "repo": ("git",), "commit": ("git",),
    "branch": ("git",), "password": ("credential",), "bill": ("invoice",), "phone": ("call", "voice"),
    "ring": ("call",), "todo": ("note", "reminder"), "task": ("bg", "note", "reminder"), "memo": ("voice", "memo", "note"),
    "record": ("memo", "workflow", "clip"), "feed": ("situation",), "alert": ("situation", "sentinel"),
    "avatar": ("avatar",), "dashboard": ("dashboard",), "widget": ("dashboard",), "wifi": ("wifi",),
    "bluetooth": ("bluetooth",), "bright": ("brightness",), "dim": ("brightness",), "kill": ("process", "security"),
    "site": ("browser", "web"), "website": ("browser", "web"), "page": ("browser",), "tab": ("browser",),
    "google": ("browser", "web", "research"), "search": ("search", "research"), "find": ("search", "file"),
    "remember": ("memory",), "forget": ("memory",), "focus": ("focus",), "pomodoro": ("focus",),
    "screen": ("screen", "screenshot"), "summarise": ("research", "digest"), "summarize": ("research", "digest"),
    "miss": ("inbox", "briefing"), "unread": ("inbox", "email"), "brief": ("briefing",), "day": ("briefing", "todo"),
    "llm": ("model",), "faster": ("model", "switch"), "smarter": ("model", "switch"), "opus": ("model",),
    "claude": ("model", "claude", "project"), "cursor": ("project", "open"), "code": ("project", "claude"),
    "play": ("game", "music"), "valo": ("game",), "valorant": ("game",), "ping": ("ping",), "latency": ("ping",), "lag": ("ping",),
    "hot": ("system", "status", "temperature"), "battery": ("system", "status"),
    "metro": ("script", "app", "reload"), "simulator": ("device",), "emulator": ("device",), "iphone": ("device",),
    "android": ("device", "script"), "ios": ("device", "script"), "deploy": ("script",), "lint": ("script",),
    "server": ("script", "job"), "bug": ("claude",), "push": ("git",), "pull": ("git",), "tidy": ("sort", "files"),
    "sort": ("sort", "files"), "rename": ("rename", "files"), "downloads": ("sort", "files"), "npm": ("package", "script"), "gpt": ("model",), "gemini": ("model",), "llama": ("model",), "groq": ("model",),
    "home": ("ha",), "post": ("buffer",), "tweet": ("buffer",), "skill": ("skill", "community"),
    "undo": ("undo",), "schedule": ("schedule", "routine"), "every": ("schedule", "routine"),
    "daily": ("routine", "schedule", "note"), "health": ("fitness",), "water": ("fitness",), "steps": ("fitness",),
}

_WORD = re.compile(r"[a-z][a-z0-9]+")
_PATH = re.compile(r"(?<!\S)[\"']?(?:~?/|[A-Za-z]:\\)\S*")  # what a file is called says nothing about what to do with it


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _tokens(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP}


def family(t: Tool) -> str:
    """Tools that are used together: one connected server, or one tool module."""
    if t.name.startswith("mcp__"):
        return "__".join(t.name.split("__")[:2])
    return getattr(t.handler, "__module__", "") or t.name


_INDEX: dict[str, tuple[Tool, set[str], set[str]]] = {}


def _indexed(t: Tool) -> tuple[set[str], set[str]]:
    cached = _INDEX.get(t.name)
    if cached is not None and cached[0] is t:
        return cached[1], cached[2]
    module = family(t).rsplit(".", 1)[-1].replace("_tools", "")
    name_words = _tokens(t.name.replace("_", " ") + " " + module.replace("_", " "))
    desc_words = _tokens(t.description)
    _INDEX[t.name] = (t, name_words, desc_words)
    return name_words, desc_words


def _query_words(text: str) -> set[str]:
    text = _PATH.sub(" ", text)
    words = _tokens(text)
    for raw in _WORD.findall(text.lower()):
        for key in (raw, _stem(raw)):
            words.update(_stem(s) for s in _SYNONYMS.get(key, ()))
    return words


def score(query: str) -> list[tuple[float, Tool]]:
    """Every tool with a non-zero match for the query, best first."""
    words = _query_words(query)
    if not words:
        return []
    out: list[tuple[float, Tool]] = []
    for t in REGISTRY.values():
        name_words, desc_words = _indexed(t)
        value = 3.0 * len(words & name_words) + 1.0 * len(words & desc_words)
        if value:
            out.append((value, t))
    out.sort(key=lambda pair: (-pair[0], pair[1].name))
    return out


def _used_in(messages: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for m in messages[-24:]:
        for call in m.get("tool_calls") or ():
            if not str(call.get("id", "")).startswith("fp-"):  # a quick command needs no model, so nothing to offer
                names.add(str(call.get("name", "")))
    return names


def with_family(names: set[str]) -> set[str]:
    families = {family(REGISTRY[n]) for n in names if n in REGISTRY}
    return {t.name for t in REGISTRY.values() if family(t) in families}


def select(text: str, messages: list[dict[str, Any]] | None = None, mode: str = "auto") -> set[str]:
    """Names of the tools to offer for this request."""
    if mode == "all" or len(REGISTRY) <= SMALL_REGISTRY:
        return set(REGISTRY)
    # Earlier user turns matter too: "do the same for tomorrow" names nothing by itself.
    recent_user = [str(m.get("content") or "") for m in (messages or [])[-8:] if m.get("role") == "user"][-3:]
    ranked = score(" ".join([*recent_user, text]))
    matched = [t.name for _, t in ranked[:TOP_MATCHES]]
    if mode == "lean":
        # Within a conversation the list only grows: a tool that left again would cost as long a wait as one that came.
        offered = {n for n in LEAN_CORE | _used_in(messages or []) if n in REGISTRY}
        for asked in [text, *(str(m.get("content") or "") for m in messages or [] if m.get("role") == "user")]:
            clear = [t.name for value, t in score(asked) if value >= LEAN_CLEAR and t.name not in LEAN_CORE | LEAN_HIDDEN
                     and not t.name.startswith("browser_")]  # Jarvis's own browser: a small model takes it for the user's
            offered |= set(clear[:LEAN_EXTRAS])
        return offered
    chosen = {n for n in CORE if n in REGISTRY}
    for group in (with_family(_used_in(messages or [])), with_family(set(matched))):
        for name in sorted(group):
            if len(chosen) >= MAX_OFFERED:
                break
            chosen.add(name)
    chosen.update(matched)  # a direct match is offered even when its siblings did not fit
    return chosen


class ToolSearchArgs(Args):
    query: str = Field(..., min_length=2, max_length=200,
                       description="What you need to do, in a few words, e.g. 'send whatsapp message' or 'create invoice'.")


@tool("tool_search",
      "Find tools that are not currently listed. Call this before saying something cannot be done: only the "
      "tools likely to be needed are listed for each request. Matching tools become available on the next step.",
      ToolSearchArgs, Tier.T0, summary=lambda a: f"Find tools: {a.query[:60]}")
async def tool_search(a: ToolSearchArgs) -> dict:
    found = score(a.query)[:10]
    return {"tools": [{"name": t.name, "description": t.description[:200]} for _, t in found],
            "count": len(found), "note": "These tools can be called from the next step." if found else
            "No tool matches. Try other words, or use shell_run or the browser."}


def after_search(query: str) -> set[str]:
    """The tools a `tool_search` call makes available: its matches and their siblings."""
    return with_family({t.name for _, t in score(query)[:10]})
