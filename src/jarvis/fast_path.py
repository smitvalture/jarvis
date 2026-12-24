"""Fast-path intent matcher: skip the LLM for simple, unambiguous commands (FR-A7)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Match:
    tool: str
    args: dict[str, Any]
    spoken: str


_PATTERNS: list[tuple[re.Pattern[str], str, dict[str, Any] | None, str]] = []


def _p(pattern: str, tool: str, args: dict[str, Any] | None, spoken: str) -> None:
    _PATTERNS.append((re.compile(pattern, re.IGNORECASE), tool, args, spoken))


# Volume
_p(r"^(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})(?:\s*%)?$", "volume_set",
   None, "Setting volume to {0}%.")
_p(r"^(?:turn\s+)?(?:volume\s+)?(?:up|louder)(?:\s+(\d{1,3}))?$", "volume_set",
   None, "Turning volume up.")
_p(r"^(?:turn\s+)?(?:volume\s+)?(?:down|quieter|softer)(?:\s+(\d{1,3}))?$", "volume_set",
   None, "Turning volume down.")
_p(r"^mute$", "volume_set", {"mute": True}, "Muted.")
_p(r"^unmute$", "volume_set", {"mute": False}, "Unmuted.")

# Media playback
_p(r"^(?:play|resume|unpause)$", "media_control", {"action": "play_pause"}, "Playing.")
_p(r"^pause$", "media_control", {"action": "play_pause"}, "Paused.")
_p(r"^(?:next\s+(?:track|song)|skip)$", "media_control", {"action": "next"}, "Skipping to next track.")
_p(r"^(?:prev(?:ious)?\s+(?:track|song)|go\s+back)$", "media_control", {"action": "previous"}, "Previous track.")
_p(r"^stop\s+(?:music|playback|playing)$", "media_control", {"action": "stop"}, "Stopped playback.")

# Weather (no location = auto-detect)
_p(r"^(?:what(?:'s| is) the )?weather(?:\s+report)?$", "weather_get", {}, "Checking the weather.")
_p(r"^weather\s+(?:in|for|at)\s+(.+)$", "weather_get", None, "Checking weather for {0}.")

_p(r"^(?:how(?:'s| is) the )?(?:air quality|aqi)(?:\s+(?:today|now|outside))?\??$", "weather_get", {}, "Checking the air quality.")

# Briefing
_p(r"^(?:good (?:morning|afternoon|evening)|brief me|(?:give me )?my (?:daily )?briefing|what(?:'s| is) my day(?: look)? like)[.!?]?$",
   "briefing_generate", {}, "Preparing your briefing.")

# Desk cards ("show me my health data")
_p(r"^show(?: me)?(?: my| the)? (health|sleep|weather|to-?dos?|tasks|messages|inbox|news|headlines|traffic|"
   r"calendar|schedule|agenda|memos|desk)(?: data| card| list)?[.!?]?$", "desk_show", None, "Here it is.")

# Language models ("switch to the fastest model", "use the claude opus model", "which model are you using")
_p(r"^(?:switch|change|go back) to (?:the )?(fastest|quickest|smartest|strongest|latest|newest|best|automatic|auto|default)"
   r"(?: model| mode)?[.!?]?$", "model_switch", None, "Switching model.")
_p(r"^(?:switch to|change to|use) (?:the )?(.+?) model[.!?]?$", "model_switch", None, "Switching model.")
_p(r"^(?:which|what) (?:model|llm)(?: are you(?: using| on)?| is (?:this|in use|running))?[.!?]?$",
   "model_current", {}, "Checking the model.")
_p(r"^(?:check for|find|look for|get) (?:new|the latest|newer) models[.!?]?$|^refresh (?:the )?models[.!?]?$",
   "model_refresh", {}, "Checking providers for new models.")

# Time
_p(r"^what(?:'s| is) the time\??$", "time_now", {}, "Checking the time.")
_p(r"^what time is it\??$", "time_now", {}, "Checking the time.")

# System
_p(r"^(?:lock|lock\s+(?:the\s+)?(?:pc|computer|screen))$", "power_lock", {}, "Locking the screen.")
_p(r"^(?:sleep|go\s+to\s+sleep|sleep\s+(?:the\s+)?(?:pc|computer))$", "power_action", {"action": "sleep"},
   "Putting the computer to sleep.")

# Apps
# Only a plain name. "open beedee in cursor" or "close the app that eats my memory" is for the model to understand,
# and so is "start …": that can be a game, a script or a simulator.
_NAME = (r"((?!(?:the|my|a|an|this|that|it|all|everything)\b)[\w.+-]+"
         r"(?:\s+(?!(?:in|on|and|then|for|with|to|at|from|project|repo|file|folder|page|site|website|app|please)\b)[\w.+-]+)?)[.!]?")
_p(rf"^open\s+{_NAME}$", "apps_open", None, "Opening {0}.")
_p(rf"^close\s+{_NAME}$", "window_close", None, "Closing {0}.")

# Screenshot
_p(r"^(?:take\s+a\s+)?screenshot$", "screen_capture", {}, "Taking a screenshot.")

# Clipboard
_p(r"^(?:what(?:'s| is) (?:in|on) (?:my )?clipboard|show clipboard|paste)$",
   "clipboard_read", {}, "Reading clipboard.")

# Timers
_p(r"^(?:set\s+(?:a\s+)?)?timer\s+(?:for\s+)?(\d+\s*(?:s|m|h|sec|min|hour|second|minute)[a-z]*)[.!]?$", "timer_set", None, "Setting timer for {0}.")
_p(r"^(?:start\s+)?stopwatch$", "stopwatch", {"action": "start"}, "Stopwatch started.")
_p(r"^stop\s+stopwatch$", "stopwatch", {"action": "stop"}, "Stopwatch stopped.")
_p(r"^lap$", "stopwatch", {"action": "lap"}, "Lap recorded.")


def _build_args(pattern_args: dict[str, Any] | None, tool: str, groups: tuple[str, ...]) -> dict[str, Any]:
    if pattern_args is not None and not groups:
        return dict(pattern_args)

    if tool == "volume_set":
        if groups and groups[0]:
            val = int(groups[0])
            return {"percent": min(val, 100)}
        if pattern_args and "mute" in pattern_args:
            return dict(pattern_args)
        return {"change": 10} if "up" in str(groups) else {"change": -10}

    if tool == "model_switch":
        target = next((g for g in groups if g), "").strip()
        return {"target": {"automatic": "auto", "default": "auto"}.get(target.lower(), target)}

    if tool == "desk_show" and groups and groups[0]:
        word = groups[0].lower().replace("-", "")
        card = {"sleep": "health", "todo": "todo", "todos": "todo", "tasks": "todo", "inbox": "messages",
                "headlines": "news", "calendar": "agenda", "schedule": "agenda"}.get(word, word)
        return {"card": card}

    if tool == "weather_get" and groups and groups[0]:
        return {"location": groups[0].strip()}

    if tool in ("apps_open", "window_close") and groups and groups[0]:
        name = groups[0].strip().rstrip(".!?")
        return {"name": name} if tool == "apps_open" else {"title_contains": name}

    if tool == "timer_set" and groups and groups[0]:
        return {"duration": groups[0].strip(), "label": "Timer"}

    return dict(pattern_args) if pattern_args else {}


def _build_spoken(template: str, groups: tuple[str, ...]) -> str:
    try:
        return template.format(*groups) if groups else template
    except (IndexError, KeyError):
        return template


def match(text: str) -> Match | None:
    text = text.strip()
    if not text or len(text) > 200:
        return None
    for pattern, tool_name, args_template, spoken_template in _PATTERNS:
        m = pattern.match(text)
        if m:
            groups = m.groups()
            args = _build_args(args_template, tool_name, groups)
            spoken = _build_spoken(spoken_template, groups)
            log.debug("fast-path matched %r -> %s(%s)", text, tool_name, args)
            return Match(tool=tool_name, args=args, spoken=spoken)
    return None
