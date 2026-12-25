"""Timers, stopwatch, and alarms (ideas #9-10)."""

from __future__ import annotations

import re
import time
from typing import Any

from pydantic import Field

from ..policy import Tier
from .registry import Args, ToolError, tool

_UNIT = r"(h(?:(?:ou)?rs?)?|m(?:in(?:ute)?s?)?|s(?:ec(?:ond)?s?)?)(?![a-z])"
_PART = re.compile(rf"(\d+(?:\.\d+)?)\s*{_UNIT}(?:\s*,)?(?:\s*and\b)?\s*")


def _parse_duration(text: str) -> int:
    """'5m', '1h30m', '1.5 hours', 'half an hour', 'an hour and a half' in seconds. A bare number is seconds.
    What is not understood completely is an error: a wrong timer is worse than none."""
    said = text.strip().lower()
    for pattern, plain in ((r"\b(?:a )?quarter (?:of )?(?:an )?hour\b", "15m"), (r"\bhalf an? (?=hour|minute)", "0.5 "),
                           (r"\ban?\b(?= (?:hour|minute|second))", "1"), (rf"\b(\d+) and a half {_UNIT}", r"\1.5 \2"),
                           (rf"\b(\d+)\s*{_UNIT} and a half\b", r"\1.5 \2")):
        said = re.sub(pattern, plain, said)
    parts = [(said, "s")] if said.isdecimal() else _PART.findall(said)
    total = round(sum(float(n) * {"h": 3600, "m": 60, "s": 1}[unit[0]] for n, unit in parts))
    if total <= 0 or (not said.isdecimal() and _PART.sub("", said)):
        raise ToolError(f"Could not parse duration: {text}. Write it like '90s', '5m' or '1h30m'.")
    return total


class TimerSetArgs(Args):
    duration: str = Field(..., min_length=1, max_length=50, description="Duration like '5m', '1h30m', '90s'")
    label: str = Field("Timer", max_length=100, description="Optional label for the timer")


@tool("timer_set", "Set a countdown timer. Plays a chime when done.",
      TimerSetArgs, Tier.T0, summary=lambda a: f"Timer: {a.duration} ({a.label})")
async def timer_set(a: TimerSetArgs) -> dict:
    from . import context
    secs = _parse_duration(a.duration)
    made = context._hub.timers.set_timer(secs, a.label or "Timer")  # type: ignore[attr-defined]
    return {"timer_id": made["id"], "label": made["label"], "duration_s": secs,
            "message": f"Timer set for {a.duration}. I'll notify you when it's done."}


class TimerListArgs(Args):
    pass


@tool("timer_list", "List all active timers and their remaining time.",
      TimerListArgs, Tier.T0, summary=lambda a: "List timers")
async def timer_list(a: TimerListArgs) -> dict:
    from . import context
    active = context._hub.timers.list_timers()  # type: ignore[attr-defined]
    return {"timers": active, "count": len(active)}


class TimerCancelArgs(Args):
    timer_id: str = Field(..., min_length=1, max_length=20, description="Timer ID to cancel")


@tool("timer_cancel", "Cancel an active timer.",
      TimerCancelArgs, Tier.T0, summary=lambda a: f"Cancel timer {a.timer_id}")
async def timer_cancel(a: TimerCancelArgs) -> dict:
    from . import context
    if not context._hub.timers.cancel_timer(a.timer_id):  # type: ignore[attr-defined]
        raise ToolError(f"No timer with id {a.timer_id}")
    return {"cancelled": a.timer_id}


class StopwatchArgs(Args):
    action: str = Field(..., pattern="^(start|stop|lap|reset)$", description="start, stop, lap, or reset")


_stopwatch: dict[str, Any] = {"running": False, "start_time": 0.0, "elapsed": 0.0, "laps": []}


@tool("stopwatch", "Start, stop, lap, or reset a stopwatch.",
      StopwatchArgs, Tier.T0, summary=lambda a: f"Stopwatch: {a.action}")
async def stopwatch(a: StopwatchArgs) -> dict:
    def told(seconds: float) -> str:
        minutes, rest = divmod(round(seconds), 60)
        parts = [f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in ((minutes, "minute"), (rest, "second")) if n]
        return " ".join(parts) or "no time at all"

    now = time.time()
    if a.action == "start":
        if _stopwatch["running"]:
            raise ToolError("Stopwatch already running.")
        _stopwatch["running"] = True
        _stopwatch["start_time"] = now
        return {"status": "running", "elapsed_s": _stopwatch["elapsed"]}
    elif a.action == "stop":
        if _stopwatch["running"]:
            _stopwatch["elapsed"] += now - _stopwatch["start_time"]
            _stopwatch["running"] = False
        return {"status": "stopped", "elapsed_s": round(_stopwatch["elapsed"], 2),
                "spoken": f"Stopped at {told(_stopwatch['elapsed'])}."}
    elif a.action == "lap":
        if not _stopwatch["running"]:
            raise ToolError("Stopwatch is not running.")
        elapsed = _stopwatch["elapsed"] + (now - _stopwatch["start_time"])
        _stopwatch["laps"].append(round(elapsed, 2))
        return {"lap": len(_stopwatch["laps"]), "elapsed_s": round(elapsed, 2), "laps": _stopwatch["laps"],
                "spoken": f"Lap {len(_stopwatch['laps'])}, {told(elapsed)}."}
    else:
        _stopwatch.update({"running": False, "start_time": 0.0, "elapsed": 0.0, "laps": []})
        return {"status": "reset"}


# --- Reminders (idea #9 extension) ---

from datetime import UTC, datetime, timedelta


class ReminderSetArgs(Args):
    message: str = Field(..., min_length=1, max_length=500, description="What to remind about")
    minutes: int = Field(0, ge=0, description="Minutes from now (use this OR time)")
    time: str = Field("", description="Local time: HH:MM, or with a date e.g. '2026-11-22T09:00'")


@tool("reminder_set", "Set a reminder. Specify minutes from now or an absolute time.",
      ReminderSetArgs, Tier.T1, summary=lambda a: f"Remind: {a.message[:40]}")
async def reminder_set(a: ReminderSetArgs) -> dict:
    from . import context
    hub = context._hub  # type: ignore[attr-defined]
    if a.minutes > 0:
        at = datetime.now(UTC) + timedelta(minutes=a.minutes)
    elif a.time:
        at = _local_time(a.time)
    else:
        raise ToolError("Specify either 'minutes' or 'time'")
    return _shown(hub.timers.set_reminder(a.message, at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")))


def _local_time(text: str) -> datetime:
    """A time as the user says it, by the clock of this computer. An hour that has passed today means tomorrow."""
    try:
        if len(text) <= 5 and ":" in text:
            now = datetime.now()
            at = datetime.combine(now.date(), datetime.strptime(text, "%H:%M").time())
            return (at if at > now else at + timedelta(days=1)).astimezone()
        return datetime.fromisoformat(text).astimezone()
    except (ValueError, OverflowError, OSError):
        raise ToolError(f"Could not read the time: {text}. Write HH:MM or YYYY-MM-DDTHH:MM.") from None


def _shown(reminder: dict) -> dict:
    """With the time on this computer's clock, so that is what Jarvis says."""
    return reminder | {"remind_at": datetime.fromisoformat(reminder["remind_at"]).astimezone().isoformat(timespec="minutes")}


class ReminderListArgs(Args):
    pass


@tool("reminder_list", "List upcoming reminders.", ReminderListArgs, Tier.T0,
      summary=lambda a: "List reminders")
async def reminder_list(a: ReminderListArgs) -> dict:
    from . import context
    hub = context._hub  # type: ignore[attr-defined]
    reminders = [_shown(r) for r in hub.timers.list_reminders()]
    return {"reminders": reminders, "count": len(reminders)}


class ReminderCancelArgs(Args):
    id: str = Field(..., description="Reminder ID to cancel")


@tool("reminder_cancel", "Cancel a pending reminder.", ReminderCancelArgs, Tier.T1,
      summary=lambda a: f"Cancel reminder {a.id}")
async def reminder_cancel(a: ReminderCancelArgs) -> dict:
    from . import context
    hub = context._hub  # type: ignore[attr-defined]
    if hub.timers.cancel_reminder(a.id):
        return {"cancelled": True}
    raise ToolError(f"Reminder {a.id} not found or already fired")
