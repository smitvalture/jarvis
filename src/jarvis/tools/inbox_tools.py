"""Unified inbox: messages from every channel in one prioritised stream (data/inbox.db).

Two channels are synced by Jarvis itself: email (the IMAP account from Settings) and Telegram (messages
sent to the connected bot). Anything else — Slack, Discord, WhatsApp, SMS — arrives through `inbox_ingest`,
which a connected tool server or the model can call. Message text is outside content: tools that
return it are marked as tainted so it is never treated as instructions.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from ..config import DATA_DIR
from ..policy import Tier
from .registry import Args, ToolError, tool

CHANNELS = ("email", "telegram", "slack", "discord", "teams", "matrix", "mattermost", "rocketchat", "zulip",
            "googlechat", "whatsapp", "sms", "line", "signal", "messenger", "instagram", "viber", "imessage",
            "wechat", "kakaotalk", "jiochat", "other")
Channel = Literal["email", "telegram", "slack", "discord", "teams", "matrix", "mattermost", "rocketchat", "zulip",
                  "googlechat", "whatsapp", "sms", "line", "signal", "messenger", "instagram", "viber", "imessage",
                  "wechat", "kakaotalk", "jiochat", "other"]
_DB = DATA_DIR / "inbox.db"
_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_conn_path: Path | None = None
_URGENT = re.compile(r"(?i)\b(urgent|asap|immediately|action required|overdue|final notice|deadline|"
                     r"payment (due|failed)|security alert|verify your|suspended|emergency)\b")
_BULK = re.compile(r"(?i)\b(unsubscribe|newsletter|no-?reply|noreply|digest|promotion|% off|sale ends)\b")


def _db() -> sqlite3.Connection:
    global _conn, _conn_path
    if _conn is None or _conn_path != _DB:
        _DB.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(_DB, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.executescript("""
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY, channel TEXT NOT NULL, external_id TEXT NOT NULL DEFAULT '',
                sender TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
                priority TEXT NOT NULL DEFAULT 'normal', read INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0, ts REAL NOT NULL, meta TEXT NOT NULL DEFAULT '{}');
            CREATE UNIQUE INDEX IF NOT EXISTS messages_external ON messages(channel, external_id)
                WHERE external_id != '';
            CREATE INDEX IF NOT EXISTS messages_ts ON messages(archived, ts DESC);
        """)
        _conn_path = _DB
    return _conn


def classify(sender: str, subject: str, body: str) -> str:
    """high, normal or low from the words alone; the user or the model can override it."""
    text = f"{subject}\n{body[:600]}"
    if _URGENT.search(text):
        return "high"
    if _BULK.search(f"{sender}\n{text}"):
        return "low"
    return "normal"


def upsert(channel: str, sender: str, subject: str = "", body: str = "", *, external_id: str = "",
           priority: str = "", read: bool | None = None, ts: float | None = None,
           meta: dict[str, Any] | None = None) -> tuple[str, bool]:
    """Store a message. Returns (id, whether it is new). A message seen before keeps its read state unless given."""
    priority = priority or classify(sender, subject, body)
    with _lock:
        db = _db()
        if external_id:
            row = db.execute("SELECT id FROM messages WHERE channel=? AND external_id=?",
                             (channel, external_id)).fetchone()
            if row:
                if read is not None:
                    db.execute("UPDATE messages SET read=? WHERE id=? AND read<?", (int(read), row["id"], int(read)))
                    db.commit()
                return row["id"], False
        msg_id = uuid.uuid4().hex[:10]
        db.execute("INSERT INTO messages (id, channel, external_id, sender, subject, body, priority, read, ts, meta) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (msg_id, channel, external_id, sender[:200], subject[:300], body[:8000], priority,
                    int(bool(read)), ts or time.time(), json.dumps(meta or {}, ensure_ascii=False)))
        db.commit()
    return msg_id, True


def _row(r: sqlite3.Row, with_body: bool = False) -> dict[str, Any]:
    out = {"id": r["id"], "channel": r["channel"], "sender": r["sender"], "subject": r["subject"],
           "preview": " ".join(r["body"].split())[:140], "priority": r["priority"], "read": bool(r["read"]),
           "time": datetime.fromtimestamp(r["ts"]).isoformat(timespec="minutes")}
    if with_body:
        out["body"], out["meta"] = r["body"], json.loads(r["meta"] or "{}")
    return out


def listing(channel: str | None = None, unread_only: bool = False, priority: str | None = None,
            query: str = "", limit: int = 20, archived: bool = False) -> list[dict[str, Any]]:
    sql, args = "SELECT * FROM messages WHERE archived=?", [int(archived)]
    for clause, value in (("channel=?", channel), ("priority=?", priority)):
        if value:
            sql += f" AND {clause}"
            args.append(value)
    if unread_only:
        sql += " AND read=0"
    if query:
        like = f"%{query}%"
        sql += " AND (sender LIKE ? OR subject LIKE ? OR body LIKE ?)"
        args += [like, like, like]
    # Unread and urgent first, then newest.
    sql += " ORDER BY read ASC, CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, ts DESC LIMIT ?"
    args.append(limit)
    with _lock:
        return [_row(r) for r in _db().execute(sql, args).fetchall()]


def counts() -> dict[str, Any]:
    with _lock:
        rows = _db().execute("SELECT channel, COUNT(*) AS n, SUM(priority='high') AS high FROM messages "
                             "WHERE archived=0 AND read=0 GROUP BY channel").fetchall()
        total = _db().execute("SELECT COUNT(*) FROM messages WHERE archived=0").fetchone()[0]
    by_channel = {r["channel"]: r["n"] for r in rows}
    return {"unread_by_channel": by_channel, "total_unread": sum(by_channel.values()),
            "urgent_unread": sum(int(r["high"] or 0) for r in rows), "total_messages": total}


def mark(msg_id: str, action: str) -> bool:
    column, value = {"read": ("read", 1), "unread": ("read", 0), "archive": ("archived", 1),
                     "unarchive": ("archived", 0)}[action]
    with _lock:
        db = _db()
        if action == "archive":
            done = db.execute("UPDATE messages SET archived=1, read=1 WHERE id=?", (msg_id,)).rowcount
        else:
            done = db.execute(f"UPDATE messages SET {column}=? WHERE id=?", (value, msg_id)).rowcount
        db.commit()
    return bool(done)


def _email_ts(date_header: str) -> float:
    try:
        return parsedate_to_datetime(date_header).timestamp()
    except (TypeError, ValueError):
        return time.time()


def sync_email(limit: int = 25) -> dict[str, Any]:
    """Pull the newest mail headers from the configured account. Blocking: run in a worker thread."""
    from . import comms

    try:
        found = comms._list(comms.ListArgs(limit=min(limit, 30)))
    except ToolError as exc:
        return {"channel": "email", "ok": False, "error": str(exc), "new": 0}
    new = 0
    for m in found["messages"]:
        _, created = upsert("email", m["from"], m["subject"], "", external_id=str(m["id"]),
                            read=not m["unread"], ts=_email_ts(m["date"]), meta={"folder": found["folder"]})
        new += created
    return {"channel": "email", "ok": True, "new": new, "checked": len(found["messages"])}


_last_sync: dict[str, Any] = {"at": 0.0, "results": []}


async def sync_all() -> dict[str, Any]:
    """Refresh every channel Jarvis can read by itself: email, plus each chat service that has its token.

    Telegram arrives as it is received, so it is not pulled here.
    """
    from .. import channels

    results = [await asyncio.to_thread(sync_email)]
    results += await asyncio.to_thread(channels.sync_configured)
    _last_sync.update(at=time.time(), results=results)
    return {"results": results, "counts": counts()}


def last_sync() -> dict[str, Any]:
    return dict(_last_sync)


def _notify() -> None:
    from . import context

    hub = getattr(context, "_hub", None)
    if hub is not None and hasattr(hub, "desk_changed"):
        hub.desk_changed()


class InboxSyncArgs(Args):
    pass


@tool("inbox_sync", "Fetch new messages into the unified inbox: email from the configured account, and Slack "
      "and Discord when their tokens are stored. Telegram messages arrive on their own.", InboxSyncArgs, Tier.T0, summary=lambda a: "Sync inbox")
async def inbox_sync(a: InboxSyncArgs) -> dict:
    result = await sync_all()
    _notify()
    return result


class InboxIngestArgs(Args):
    channel: Channel = Field(..., description=f"Source channel: {', '.join(CHANNELS)}")
    sender: str = Field(..., min_length=1, max_length=200, description="Sender name or identifier")
    subject: str = Field("", max_length=300, description="Subject or first line")
    body: str = Field("", max_length=8000, description="Message text")
    priority: Literal["high", "normal", "low", ""] = Field("", description="Leave empty to let Jarvis judge")
    external_id: str = Field("", max_length=200, description="The message's id in its own system, to avoid duplicates")


@tool("inbox_ingest", "Add a message to the unified inbox from a channel Jarvis does not sync itself "
      "(Slack, Discord, WhatsApp, SMS, LINE).", InboxIngestArgs, Tier.T1,
      summary=lambda a: f"Inbox: {a.channel} message from {a.sender[:40]}")
async def inbox_ingest(a: InboxIngestArgs) -> dict:
    msg_id, created = upsert(a.channel, a.sender, a.subject, a.body, external_id=a.external_id, priority=a.priority)
    _notify()
    return {"id": msg_id, "new": created, "channel": a.channel}


class InboxListArgs(Args):
    channel: Channel | None = Field(None, description="Only this channel")
    unread_only: bool = False
    priority: Literal["high", "normal", "low"] | None = None
    query: str = Field("", max_length=120, description="Words to look for in sender, subject or text")
    limit: int = Field(20, ge=1, le=100)


@tool("inbox_list", "List messages across all channels — unread and urgent first — with optional filters.",
      InboxListArgs, Tier.T0, taints=True,
      summary=lambda a: f"Inbox: {a.channel or 'all channels'}{' (unread)' if a.unread_only else ''}")
async def inbox_list(a: InboxListArgs) -> dict:
    messages = listing(a.channel, a.unread_only, a.priority, a.query, a.limit)
    return {"messages": messages, "count": len(messages), "counts": counts()}


class InboxReadArgs(Args):
    msg_id: str = Field(..., min_length=4, max_length=40)
    mark_read: bool = True


@tool("inbox_read", "Read one inbox message in full.", InboxReadArgs, Tier.T0, taints=True,
      summary=lambda a: f"Read inbox message {a.msg_id}")
async def inbox_read(a: InboxReadArgs) -> dict:
    with _lock:
        row = _db().execute("SELECT * FROM messages WHERE id=?", (a.msg_id,)).fetchone()
    if row is None:
        raise ToolError(f"No inbox message has the id {a.msg_id}.")
    message = _row(row, with_body=True)
    if row["channel"] == "email" and not row["body"]:
        # Only headers are synced; the text is fetched when someone actually opens the message.
        from . import comms

        try:
            full = await asyncio.to_thread(comms._read, comms.ReadArgs(id=row["external_id"]))
            message["body"] = str(full.get("body") or full.get("text") or "")
        except Exception as exc:  # noqa: BLE001 - offline or the message was moved: the headers are still useful
            message["body_error"] = str(exc)[:200]
    if a.mark_read:
        mark(a.msg_id, "read")
        _notify()
    return message


class InboxMarkArgs(Args):
    msg_id: str = Field(..., min_length=4, max_length=40, description="Message id")
    action: Literal["read", "unread", "archive", "unarchive"] = "read"


@tool("inbox_mark", "Mark an inbox message read or unread, or archive it (this does not change the message "
      "in its own app).", InboxMarkArgs, Tier.T1, summary=lambda a: f"Inbox {a.action}: {a.msg_id}")
async def inbox_mark(a: InboxMarkArgs) -> dict:
    if not mark(a.msg_id, a.action):
        raise ToolError(f"No inbox message has the id {a.msg_id}.")
    _notify()
    return {"id": a.msg_id, "action": a.action, "counts": counts()}


class InboxCountArgs(Args):
    pass


@tool("inbox_counts", "Unread message counts per channel, and how many are urgent.",
      InboxCountArgs, Tier.T0, summary=lambda a: "Inbox unread counts")
async def inbox_counts(a: InboxCountArgs) -> dict:
    return counts()
