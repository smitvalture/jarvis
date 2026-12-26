"""Requests that only ever grow at the end, for a model on this computer.

Such a model keeps what it has read, but it can only go on from the end of it. If anything earlier changes (the clock in
the instructions, a memory that fits this question), it reads everything again, and a short command takes seconds. So:
- the instructions stay the same; the time and fitting memories are a note on the message they belong to, and stay there;
- every conversation begins with the same greeting, which is read while Jarvis starts;
- old messages leave in one go, after a pause or when it gets long, and not one by one. The last few requests stay, so that
  "after that" still means something.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

GREETING: list[dict[str, Any]] = [{"role": "user", "content": "Hello Jarvis."},
                                  {"role": "assistant", "content": "Hey. What do you need?"}]
PAUSE_S = 15 * 60  # after a quarter of an hour it is a new subject
MAX_MESSAGES = 24  # about six commands; on a MacBook with full memory Ollama forgets what it read soon after that
MAX_LETTERS = 24_000  # about 7000 tokens; the skills and the answer need the rest of the context
KEEP = 3  # requests that stay then, if they fill no more than half of that; the last one always does


def note(now: datetime, memories: str = "") -> str:
    clock = f"It is {now:%A %d %B %Y, %H:%M}."
    return f"{clock} You remember:\n{memories}" if memories else clock


def _when(message: dict[str, Any]) -> float | None:
    try:
        return datetime.fromisoformat(str(message["_meta"]["ts"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


def window(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The part of a conversation that is sent. It begins at the same message until there is a reason to move on."""
    start = letters = 0
    asked: list[tuple[int, int]] = []  # the requests since the start, and the letters before each
    before: float | None = None
    for i, m in enumerate(history):
        at = _when(m)
        size = len(str(m.get("content") or "")) + len(str(m.get("tool_calls") or ""))
        if m["role"] == "user":
            if at is not None and before is not None and at - before > PAUSE_S:
                start, asked = i, []
            elif asked and (i - start >= MAX_MESSAGES or letters + size - asked[0][1] > MAX_LETTERS):
                asked = [a for a in asked[-KEEP:] if letters - a[1] <= MAX_LETTERS // 2] or asked[-1:]
                start = asked[0][0]
            asked.append((i, letters))
        letters += size
        before = at if at is not None else before
    return history[start:]
