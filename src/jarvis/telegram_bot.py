"""Telegram bot: remote access to Jarvis from the phone.

Uses python-telegram-bot (async, polling mode — no public URL needed).
The bot accepts commands and messages from the owner only (by Telegram user ID or username).
Responses are sent back as Telegram messages.

Setup: save a Telegram bot token (from @BotFather) in the key vault as 'telegram',
and set your Telegram username or user ID in settings.telegram.allowed_users.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

Handler = Callable[[str, str], Awaitable[str]]

HELP = (
    "Commands answered straight from your data (no model):\n"
    "/brief - your briefing\n"
    "/weather - weather and air quality\n"
    "/todo - list to-dos; /todo <text> adds one (end with '@ tomorrow 9am' for a due time)\n"
    "/done <words> - tick off the to-do that matches\n"
    "/inbox - unread counts and the latest subjects\n"
    "/next - what is coming up\n\n"
    "Sent to Jarvis itself:\n"
    "/ask <question>, /status, /remember <fact>, /tasks, or any plain message."
)
DATA_COMMANDS = ("brief", "weather", "todo", "done", "inbox", "next", "help")


def _day(stamp: str) -> str:
    """'2026-12-03T09:00' -> '03 Dec 09:00'; a bare date keeps only the day."""
    from datetime import datetime

    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return str(stamp or "")
    return when.strftime("%d %b %H:%M") if "T" in stamp else when.strftime("%d %b")


def weather_text(weather: dict[str, Any]) -> str:
    report = (weather or {}).get("report")
    if not report:
        return (weather or {}).get("error") or "The weather is not available right now."
    lines = [report.get("summary", "")]
    air = report.get("air") or {}
    if air.get("advice") and (air.get("us_aqi") or 0) > 100:
        lines.append(air["advice"])
    for note in (report.get("advisories") or [])[:3]:
        if not str(note.get("title", "")).startswith("Air quality"):
            lines.append(f"{note.get('title', '')}: {note.get('text', '')}")
    return "\n".join(line for line in lines if line)


def todo_text(todos: dict[str, Any]) -> str:
    items = (todos or {}).get("items") or []
    if not items:
        return "Nothing on your to-do list. Add one with /todo <text>."
    marks = {"overdue": "(past due) ", "today": "(today) "}
    lines = [f"{todos.get('count', len(items))} open"
             + (f", {todos['overdue']} past due" if todos.get("overdue") else "")
             + (f", {todos['due_today']} due today" if todos.get("due_today") else "") + ":"]
    for item in items[:20]:
        due = f" - {_day(item['due'])}" if item.get("due") else ""
        flag = "! " if item.get("priority") == "high" else ""
        lines.append(f"- {flag}{marks.get(item.get('state', ''), '')}{item.get('title', '')}{due}")
    return "\n".join(lines)


def inbox_text(inbox: dict[str, Any]) -> str:
    counts = (inbox or {}).get("counts") or {}
    unread = counts.get("total_unread", 0)
    if not unread and not (inbox or {}).get("latest"):
        return "No messages." if (inbox or {}).get("sources") else "No message channel is connected yet."
    by = ", ".join(f"{n} {channel}" for channel, n in (counts.get("unread_by_channel") or {}).items())
    lines = [f"{unread} unread" + (f" ({by})" if by else "")
             + (f", {counts['urgent_unread']} urgent" if counts.get("urgent_unread") else "")]
    for m in ((inbox or {}).get("latest") or [])[:8]:
        if m.get("read"):
            continue
        # Subjects only: message text stays on the computer.
        lines.append(f"- [{m.get('channel', '')}] {m.get('sender', '')}: {m.get('subject') or '(no subject)'}")
    return "\n".join(lines)


def agenda_text(agenda: list[dict[str, Any]]) -> str:
    if not agenda:
        return "Nothing scheduled for the next day and a half."
    return "\n".join(["Coming up:"] + [f"- {_day(e.get('time', ''))}  {e.get('title', '')}" for e in agenda[:12]])


def _desk_changed(hub: Any) -> None:
    if hasattr(hub, "desk_changed"):
        hub.desk_changed()


async def command_reply(hub: Any, command: str, arg: str = "") -> str:
    """The answer to one of the data commands, built from the stores (never from a model)."""
    from . import desk
    from .errors import ToolError
    from .tools import todo_tools

    command = command.lower().lstrip("/")
    if command == "help":
        return HELP
    if hub is None:
        return "Jarvis is still starting. Try again in a moment."
    try:
        if command == "todo" and arg.strip():
            title, _, due = arg.strip()[:300].partition("@")
            if not title.strip():
                return "Tell me what needs doing: /todo Call the bank @ tomorrow 10am"
            item = await asyncio.to_thread(todo_tools.add, title, due, "normal", "", "telegram")
            _desk_changed(hub)
            return f"Added: {item['title']}" + (f" (due {_day(item['due'])})" if item.get("due") else "")
        if command == "done":
            if not arg.strip():
                return "Say which one: /done call the bank"
            item = await asyncio.to_thread(todo_tools.complete, arg.strip()[:200])
            _desk_changed(hub)
            return f"Done: {item['title']}"
    except ToolError as exc:
        return str(exc)
    snap = await desk.snapshot(hub)
    if command == "brief":
        return snap.get("briefing") or "There is nothing to report."
    if command == "weather":
        return weather_text(snap.get("weather") or {})
    if command == "todo":
        return todo_text(snap.get("todos") or {})
    if command == "inbox":
        return inbox_text(snap.get("inbox") or {})
    if command == "next":
        return agenda_text(snap.get("agenda") or [])
    return HELP


class TelegramBot:
    """Wraps python-telegram-bot to relay messages to Jarvis and back."""

    def __init__(self, token: str, allowed_users: list[str], on_message: Handler, hub: Any = None) -> None:
        self._token = token
        self._hub = hub  # for the data commands; found through the tool context when not given
        self._allowed = {u.lower().lstrip("@") for u in allowed_users}
        self._allowed_ids: set[int] = set()
        for u in allowed_users:
            try:
                self._allowed_ids.add(int(u))
            except ValueError:
                pass
        self._on_message = on_message
        self._app: Any = None
        self._task: asyncio.Task[None] | None = None

    def _is_allowed(self, user: Any) -> bool:
        if user is None:
            return False
        if user.id in self._allowed_ids:
            return True
        if user.username and user.username.lower() in self._allowed:
            return True
        return False

    def _the_hub(self) -> Any:
        if self._hub is not None:
            return self._hub
        from .tools import context

        return getattr(context, "_hub", None)

    async def data_command(self, update: Any, command: str) -> None:
        """One of the data commands. Like every handler, it answers the owner only."""
        if not update.effective_user or not self._is_allowed(update.effective_user):
            return
        if not update.message:
            return
        parts = (update.message.text or "").split(None, 1)
        arg = parts[1] if len(parts) > 1 else ""
        try:
            reply = await command_reply(self._the_hub(), command, arg)
        except Exception:
            log.exception("telegram /%s failed", command)
            reply = "That could not be loaded. Details are in the log on the computer."
        # Plain text on purpose: subjects, headlines and to-do titles come from outside and must not be
        # read as formatting.
        await update.message.reply_text(reply[:4096])

    async def start(self) -> None:
        try:
            from telegram import Update
            from telegram.ext import Application, CommandHandler, MessageHandler, filters
        except ImportError:
            log.warning("python-telegram-bot not installed; Telegram integration disabled")
            return

        self._app = Application.builder().token(self._token).build()

        async def handle_start(update: Update, context: Any) -> None:
            if not update.effective_user or not self._is_allowed(update.effective_user):
                if update.message:
                    await update.message.reply_text("Not authorised.")
                return
            if update.message:
                await update.message.reply_text(
                    "Jarvis is connected. Send me any message or command.\n\n"
                    "Commands:\n/ask <question> — ask Jarvis\n/status — system status\n"
                    "/remember <fact> — save to memory\n/tasks — list scheduled tasks\n"
                    "/screenshot — capture screen (if vision is enabled)\n\n"
                    "From your data, instantly: /brief /weather /todo /done /inbox /next — see /help"
                )

        async def handle_message(update: Update, context: Any) -> None:
            if not update.effective_user or not self._is_allowed(update.effective_user):
                return
            if not update.message or not update.message.text:
                return
            text = update.message.text.strip()
            if not text:
                return
            chat_id = str(update.message.chat_id)
            try:
                reply = await self._on_message(text, chat_id)
                await update.message.reply_text(reply[:4096], parse_mode="Markdown")
            except Exception as exc:
                log.exception("telegram handler error")
                await update.message.reply_text(f"Error: {str(exc)[:200]}")

        async def handle_status(update: Update, context: Any) -> None:
            if not update.effective_user or not self._is_allowed(update.effective_user):
                return
            if update.message:
                reply = await self._on_message("/status", str(update.message.chat_id))
                await update.message.reply_text(reply[:4096])

        async def handle_remember(update: Update, context: Any) -> None:
            if not update.effective_user or not self._is_allowed(update.effective_user):
                return
            if update.message and update.message.text:
                text = update.message.text.replace("/remember", "", 1).strip()
                if text:
                    reply = await self._on_message(f"remember that {text}", str(update.message.chat_id))
                    await update.message.reply_text(reply[:4096])

        async def handle_tasks(update: Update, context: Any) -> None:
            if not update.effective_user or not self._is_allowed(update.effective_user):
                return
            if update.message:
                reply = await self._on_message("/tasks", str(update.message.chat_id))
                await update.message.reply_text(reply[:4096])

        self._app.add_handler(CommandHandler("start", handle_start))
        self._app.add_handler(CommandHandler("status", handle_status))
        self._app.add_handler(CommandHandler("remember", handle_remember))
        self._app.add_handler(CommandHandler("tasks", handle_tasks))

        def data_handler(name: str) -> Any:
            async def handle(update: Update, context: Any) -> None:
                await self.data_command(update, name)
            return handle

        for name in DATA_COMMANDS:
            self._app.add_handler(CommandHandler(name, data_handler(name)))
        self._app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

        await self._app.initialize()
        await self._app.start()
        self._task = asyncio.create_task(self._poll())
        log.info("Telegram bot started (polling)")

    async def _poll(self) -> None:
        if not self._app:
            return
        try:
            updater = self._app.updater
            if updater:
                await updater.start_polling(drop_pending_updates=True)
                while True:
                    await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("telegram polling error")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._app:
            try:
                if self._app.updater and self._app.updater.running:
                    await self._app.updater.stop()
                await self._app.stop()
                await self._app.shutdown()
            except Exception:
                log.debug("telegram shutdown error", exc_info=True)

    async def send(self, chat_id: str, text: str) -> None:
        """Send a proactive message to a specific chat."""
        if not self._app or not self._app.bot:
            return
        try:
            await self._app.bot.send_message(chat_id=int(chat_id), text=text[:4096], parse_mode="Markdown")
        except Exception:
            log.warning("failed to send telegram message to %s", chat_id)
