"""Timer and reminder manager (idea 9). Both are saved, so they survive a restart, and both go by the clock, so they are
right after the computer slept."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from . import host

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    message TEXT NOT NULL,
    remind_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_remind_at ON reminders(remind_at);
CREATE TABLE IF NOT EXISTS timers (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    end_ts REAL NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class TimerManager:
    SETTLE_S = 15  # after a start, before something that is late goes off: the window has to be there to show it

    def __init__(self, db_path: Path | str, on_fire: Callable[[str, str], Any] | None = None) -> None:
        self._db = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if str(db_path) != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(_SCHEMA)
        self._on_fire = on_fire
        self._running = False
        self._checker: threading.Thread | None = None
        self._wake_up = threading.Event()

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._wake_up.clear()
        self._checker = threading.Thread(target=self._check_reminders, name="jarvis-reminders", daemon=True)
        self._checker.start()

    def stop(self) -> None:
        self._running = False
        self._wake_up.set()

    def set_timer(self, seconds: float, label: str = "Timer") -> dict[str, Any]:
        tid = uuid.uuid4().hex[:8]
        self._db.execute("INSERT INTO timers(id, label, end_ts) VALUES(?,?,?)", (tid, label, time.time() + seconds))
        self._wake_up.set()  # it may be the next one
        return {"id": tid, "label": label, "seconds": seconds}

    def cancel_timer(self, tid: str) -> bool:
        return self._db.execute("DELETE FROM timers WHERE id = ?", (tid,)).rowcount > 0

    def list_timers(self) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT id, label, end_ts FROM timers ORDER BY end_ts").fetchall()
        return [{"id": r["id"], "label": r["label"], "remaining_seconds": max(0, round(r["end_ts"] - time.time()))} for r in rows]

    def set_reminder(self, message: str, remind_at: str) -> dict[str, str]:
        rid = uuid.uuid4().hex[:8]
        self._db.execute(
            "INSERT INTO reminders(id, message, remind_at, created_at) VALUES(?,?,?,?)",
            (rid, message, remind_at, _now_iso()),
        )
        return {"id": rid, "message": message, "remind_at": remind_at}

    def cancel_reminder(self, rid: str) -> bool:
        cur = self._db.execute("DELETE FROM reminders WHERE id = ? AND fired = 0", (rid,))
        return cur.rowcount > 0

    def list_reminders(self) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, message, remind_at, created_at FROM reminders WHERE fired = 0 ORDER BY remind_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def _fire_timers(self) -> float:
        """Let the timers go off that have ended. Returns how long to wait until the next look, 10 seconds at most."""
        try:
            for row in self._db.execute("SELECT id, label FROM timers WHERE end_ts <= ? ORDER BY end_ts", (time.time(),)).fetchall():
                if not self.cancel_timer(row["id"]):  # cancelled at this very moment
                    continue
                if self._on_fire:
                    self._on_fire("timer", f"Time's up: {row['label']}." if row["label"] != "Timer" else "Time's up.")
                host.beep(1000, 500)
            end = self._db.execute("SELECT min(end_ts) FROM timers").fetchone()[0]
            return 10 if end is None else min(10, max(0, end - time.time()))
        except Exception:
            log.warning("timer check failed", exc_info=True)
            return 10

    def _late(self) -> bool:
        return bool(self._db.execute("SELECT EXISTS(SELECT 1 FROM timers WHERE end_ts <= ?) OR EXISTS(SELECT 1 FROM reminders "
                                     "WHERE fired = 0 AND remind_at <= ?)", (time.time(), _now_iso())).fetchone()[0])

    def _check_reminders(self) -> None:
        end = time.time() + (self.SETTLE_S if self._late() else 0)
        while self._running and time.time() < end:
            time.sleep(0.2)
        while self._running:
            try:
                now = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
                rows = self._db.execute(
                    "SELECT id, message FROM reminders WHERE fired = 0 AND remind_at <= ?", (now,)
                ).fetchall()
                for row in rows:
                    self._db.execute("UPDATE reminders SET fired = 1 WHERE id = ?", (row["id"],))
                    host.beep(800, 300)
                    if self._on_fire:
                        self._on_fire("reminder", row["message"])
            except Exception:
                log.debug("reminder check failed", exc_info=True)
            self._wake_up.wait(self._fire_timers())
            self._wake_up.clear()

    def close(self) -> None:
        self.stop()
        if self._checker and self._checker.is_alive() and self._checker is not threading.current_thread():
            self._checker.join(timeout=5)  # closing the database under a running query crashes the whole program
        self._db.close()
