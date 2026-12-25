"""The Desk: one snapshot of the user's day for the HUD and the briefing.

Every card is read from the store that owns it (weather service, to-do list, unified inbox, reminders and
schedules, followed feeds, voice memos, fitness log, dashboard widgets). A card whose source is not set up
says so instead of showing invented numbers.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from .tools import dashboard_tools, inbox_tools, situation_tools, todo_tools, voice_memo_tools
from .tools import weather_tools
from .tools.registry import ToolError

log = logging.getLogger(__name__)


async def _bootstrap_feeds() -> None:
    """Auto-subscribe every feed in the catalogue on first use.

    Subscribes all 150+ feeds — local city, national, world, every country and topic — so
    the news screen has broad global coverage from the start.
    """
    from . import location, news_sources
    try:
        loc = await asyncio.to_thread(location.get)
        city, country = loc.get("city", ""), loc.get("country", "")
        code = news_sources.country_code(country)
        local_first = await asyncio.to_thread(news_sources.catalogue, code, city, None, None,
                                               country if not code else "")
        local_urls = {e["url"] for e in local_first}
        all_feeds = [news_sources._entry(r) for r in news_sources._FEEDS]
        entries = local_first + [e for e in all_feeds if e["url"] not in local_urls]
        added = 0
        for entry in entries:
            try:
                await asyncio.to_thread(
                    situation_tools.add_feed, entry["name"], "rss", entry["url"],
                    entry["interval_minutes"], entry["topics"])
                added += 1
            except ToolError:
                continue
        if added:
            await asyncio.to_thread(situation_tools.refresh, False, 20)
        log.info("bootstrapped %d news feeds for %s, %s", added, city or "?", country or "?")
    except Exception:
        log.debug("feed bootstrap skipped", exc_info=True)


def greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 17:
        return "Good afternoon"
    if 17 <= hour < 22:
        return "Good evening"
    return "Good night"


async def _traffic(fresh: bool) -> dict[str, Any] | None:
    """The traffic report when a map provider key is stored; a short explanation when none is."""
    from . import maps

    try:
        return await asyncio.wait_for(maps.fetch_traffic(fresh=fresh), timeout=20)
    except Exception as exc:  # noqa: BLE001 - one card failing must not take the Desk down
        log.warning("desk traffic failed: %s", type(exc).__name__)
        return {"configured": False, "error": "Traffic could not be loaded just now.", "items": [], "roads": []}


async def _weather(fresh: bool) -> dict[str, Any]:
    try:
        return {"report": await weather_tools.fetch_report(fresh=fresh), "error": ""}
    except ToolError as exc:
        return {"report": None, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - one card failing must not take the Desk down
        log.warning("desk weather failed: %s", exc)
        return {"report": None, "error": "The weather could not be loaded."}


def _agenda(hub: Any, now: datetime) -> list[dict[str, Any]]:
    """Reminders and scheduled tasks due in the next 36 hours, soonest first."""
    horizon = now + timedelta(hours=36)
    out: list[dict[str, Any]] = []

    def local(stamp: str) -> datetime | None:
        try:
            when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            return None
        return when.astimezone().replace(tzinfo=None) if when.tzinfo else when

    for r in getattr(hub, "timers", None).list_reminders() if getattr(hub, "timers", None) else []:
        when = local(r.get("remind_at", ""))
        if when and when <= horizon:
            out.append({"kind": "reminder", "title": r.get("message", ""), "time": when.isoformat(timespec="minutes")})
    for t in getattr(hub, "scheduler", None).list_tasks(limit=30) if getattr(hub, "scheduler", None) else []:
        when = local(t.get("next_run_at") or "")
        if when and when <= horizon:
            out.append({"kind": t.get("type", "task"), "title": t.get("name", ""),
                        "time": when.isoformat(timespec="minutes"), "schedule": t.get("schedule", "")})
    for item in todo_tools.open_items(now):
        if "T" in (item.get("due") or "") and item["state"] in ("today", "upcoming"):
            when = local(item["due"])
            if when and when <= horizon:
                out.append({"kind": "todo", "title": item["title"], "time": item["due"]})
    try:
        from .tools import calendar_tools

        for event in calendar_tools.upcoming(36, now):
            start = str(event["start"])
            out.append({"kind": "calendar", "title": event["title"], "location": event.get("location", ""),
                        "time": start if "T" in start else f"{start}T00:00", "all_day": bool(event.get("all_day")),
                        "calendar": event.get("calendar", "")})
    except Exception:  # noqa: BLE001 - a bad calendar feed must not empty the agenda
        log.debug("calendar events unavailable", exc_info=True)
    out.sort(key=lambda e: e["time"])
    return out[:14]


def _calendar_status() -> dict[str, Any]:
    try:
        from .tools import calendar_tools

        status = calendar_tools.status()
        return {"feeds": int(status.get("feeds", 0)), "errors": list(status.get("errors", []))[:3]}
    except Exception:  # noqa: BLE001
        return {"feeds": 0, "errors": []}


def _health() -> dict[str, Any]:
    """Readings from every connected wearable route, with what each one still needs."""
    from . import health

    try:
        return health.summary(7)
    except Exception:  # noqa: BLE001 - one card failing must not take the Desk down
        log.exception("health summary failed")
        return {"connected": [], "last_sync": None, "today": {}, "last_night": {}, "week": [], "sources": []}


NOTICED_FILE_NAME = "noticed.json"


def _noticed_keys() -> dict[str, str]:
    """Things already turned into a to-do (key -> date), so one that was deleted is not added again the same day."""
    import json

    from .config import DATA_DIR

    try:
        data = json.loads((DATA_DIR / NOTICED_FILE_NAME).read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_noticed(keys: dict[str, str], now: datetime) -> None:
    import json

    from .config import DATA_DIR

    cutoff = (now - timedelta(days=21)).date().isoformat()
    kept = {k: v for k, v in keys.items() if v >= cutoff}
    try:
        (DATA_DIR / NOTICED_FILE_NAME).write_text(json.dumps(kept), "utf-8")
    except OSError:
        log.debug("could not save the noticed list", exc_info=True)


def notice(report: dict[str, Any] | None, messages: list[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    """Turn what today's weather and urgent unread messages call for into to-dos, each once.

    Returns the items added. Titles built from message subjects are outside content: they are shown and read
    back as data, never acted on.
    """
    now = now or datetime.now()
    today = now.date().isoformat()
    seen = _noticed_keys()
    wanted: list[dict[str, Any]] = []
    if report:
        day = report["daily"][0] if report["daily"] else {}
        place = report["place"]["name"].split(",")[0]
        uv = day.get("uv_max")
        if uv is not None and uv >= 8:
            wanted.append({"key": f"uv:{today}", "title": f"Wear sunscreen: UV reaches {uv:.0f} today", "due": f"{today}T11:00",
                           "in": "Weather", "detail": f"{place} forecast"})
        air = report.get("air") or {}
        if air.get("us_aqi") is not None and air["us_aqi"] > 150:
            wanted.append({"key": f"aqi:{today}", "title": f"Wear a mask outdoors: air quality index is {air['us_aqi']:.0f}",
                           "due": today, "in": "Weather", "detail": f"{place} air quality · {air.get('category', '').lower()}"})
        wet = next((h for h in report["hourly"][:14] if (h.get("precip_chance") or 0) >= 60), None)
        if wet:
            wanted.append({"key": f"rain:{today}", "title": f"Take an umbrella: {wet['precip_chance']}% chance of rain around {wet['time'][11:16]}",
                           "due": wet["time"][:16] if wet["time"][:10] == today else today, "in": "Weather",
                           "detail": f"{place} forecast"})
    for m in messages:
        if m.get("priority") == "high" and not m.get("read"):
            subject = " ".join(str(m.get("subject") or m.get("preview") or "").split())[:120]
            if subject:
                wanted.append({"key": f"msg:{m['id']}", "title": f"Deal with: {subject}", "due": "", "priority": "high",
                               "in": "Messages", "detail": f"{m.get('channel', '')} · {str(m.get('sender', ''))[:60]}"})
    todo_tools.drop_stale_noticed(today)
    added = []
    for w in wanted:
        if w["key"] in seen:
            continue
        due = w["due"]
        if "T" in due and datetime.fromisoformat(due) <= now:
            due = today  # the hour has passed: still worth doing today, but nothing to announce
        added.append(todo_tools.add(w["title"], due, w.get("priority", "normal"), source="jarvis",
                                    noticed_in=w["in"], noticed_detail=w["detail"], auto_key=w["key"]))
        seen[w["key"]] = today
    if added:
        _remember_noticed(seen, now)
    return added


def _waiting(todos: list[dict[str, Any]], latest: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What needs the user first: overdue to-dos, then urgent and other unread messages."""
    out = [{"kind": "todo", "id": t["id"], "title": t["title"], "label": "past due", "urgent": True}
           for t in todos if t["state"] == "overdue"]
    out += [{"kind": "message", "id": m["id"], "title": m["subject"] or m["preview"], "label": m["sender"][:40],
             "urgent": m["priority"] == "high"} for m in latest if not m["read"]]
    out.sort(key=lambda w: not w["urgent"])
    return out[:8]


def compose_briefing(snap: dict[str, Any]) -> str:
    """A short spoken-style briefing built only from what the snapshot actually contains."""
    lines = [f"{snap['greeting']}. It is {datetime.fromisoformat(snap['now']).strftime('%A %d %B, %H:%M')}."]
    report = snap["weather"]["report"]
    if report:
        lines.append(report["summary"])
        for note in report["advisories"][:2]:
            # The summary has already given the air-quality reading; add only what to do about it.
            lines.append(note["text"] if note["title"].startswith("Air quality") else f"{note['title']}: {note['text']}")
    todos = snap["todos"]
    if todos["overdue"] or todos["due_today"]:
        parts = []
        if todos["overdue"]:
            parts.append(f"{todos['overdue']} overdue")
        if todos["due_today"]:
            parts.append(f"{todos['due_today']} due today")
        first = todos["items"][0]["title"] if todos["items"] else ""
        lines.append(f"To-do: {' and '.join(parts)}" + (f", starting with “{first}”." if first else "."))
    elif todos["count"]:
        lines.append(f"{todos['count']} open to-do item{'s' if todos['count'] != 1 else ''}, none due today.")
    else:
        lines.append("Nothing on your to-do list.")
    if snap["agenda"]:
        nxt = snap["agenda"][0]
        day = "" if nxt["time"][:10] == snap["now"][:10] else " tomorrow" if nxt["time"][:10] == (
            datetime.fromisoformat(snap["now"]) + timedelta(days=1)).date().isoformat() else f" on {nxt['time'][:10]}"
        lines.append(f"Next up: {nxt['title']}{day} at {nxt['time'][11:16]}"
                     + (f", and {len(snap['agenda']) - 1} more in the next day and a half." if len(snap["agenda"]) > 1 else "."))
    else:
        lines.append("Nothing scheduled for the next day and a half.")
    inbox = snap["inbox"]
    unread = inbox["counts"]["total_unread"]
    if unread:
        by = ", ".join(f"{n} on {c}" for c, n in inbox["counts"]["unread_by_channel"].items())
        urgent = inbox["counts"]["urgent_unread"]
        lines.append(f"{unread} unread message{'s' if unread != 1 else ''} ({by})"
                     + (f"; {urgent} look{'s' if urgent == 1 else ''} urgent." if urgent else "."))
    elif inbox["sources"]:
        lines.append("No unread messages.")
    news = snap["news"]
    serious = [i for i in news["items"] if i["severity"] != "info"]
    if serious:
        lines.append(f"{len(serious)} headline{'s' if len(serious) != 1 else ''} worth a look, including: {serious[0]['title']}.")
    elif news["items"]:
        lines.append(f"Top headline: {news['items'][0]['title']}.")
    return " ".join(lines)


async def snapshot(hub: Any, fresh: bool = False) -> dict[str, Any]:
    now = datetime.now()
    desk_settings = (await asyncio.to_thread(hub.store.get_settings)).get("desk") or {}
    auto_todos = bool(desk_settings.get("auto_todos", True))
    weather_task = asyncio.create_task(_weather(fresh))
    traffic_task = asyncio.create_task(_traffic(fresh))
    if fresh:
        await asyncio.to_thread(situation_tools.refresh, True, 20)
    weather = await weather_task
    if auto_todos and (await asyncio.to_thread(notice, weather["report"], inbox_tools.listing(limit=20), now)):
        log.info("added to-dos noticed in the weather or messages")
    todos = todo_tools.open_items(now)
    if len(await asyncio.to_thread(situation_tools.feeds)) < 50:
        await _bootstrap_feeds()
    news_items = await asyncio.to_thread(situation_tools.recent, 24, None, 50)
    settings = await asyncio.to_thread(hub.store.get_settings)
    mail = settings.get("email") or {}
    sources = [name for name, on in (
        ("email", bool(mail.get("address") and mail.get("imap_host"))),
        ("telegram", getattr(hub, "telegram", None) is not None)) if on]
    snap: dict[str, Any] = {
        "now": now.isoformat(timespec="seconds"),
        "greeting": greeting(now),
        "weather": weather,
        "todos": {"items": todos[:14], "count": len(todos), "done": todo_tools.done_recently(6),
                  "overdue": sum(i["state"] == "overdue" for i in todos),
                  "due_today": sum(i["state"] == "today" for i in todos)},
        "agenda": await asyncio.to_thread(_agenda, hub, now),
        "inbox": {"counts": inbox_tools.counts(), "latest": inbox_tools.listing(limit=10), "sources": sources,
                  "last_sync": inbox_tools.last_sync()},
        "news": {"items": news_items, "feeds": len(situation_tools.feeds()),
                 "feed_list": [{"id": f["id"], "name": f["name"], "items": f["item_count"],
                                "error": f["last_error"]} for f in situation_tools.feeds()],
                 **situation_tools.stats(news_items)},
        "memos": {"items": [voice_memo_tools._brief(m) for m in voice_memo_tools.all_memos()[:6]],
                  **voice_memo_tools.recorder.status()},
        "health": await asyncio.to_thread(_health),
        "widgets": dashboard_tools.widgets_with_data(),
    }
    snap["waiting"] = _waiting(todos, snap["inbox"]["latest"])
    snap["calendar"] = await asyncio.to_thread(_calendar_status)
    snap["traffic"] = await traffic_task
    snap["briefing"] = compose_briefing(snap)
    return snap
