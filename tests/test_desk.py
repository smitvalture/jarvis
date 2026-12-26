"""Tool selection, weather report shaping, and the stores behind the Desk (to-dos, inbox, feeds, memos, fitness)."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta

import pytest

from jarvis import location, tools
from jarvis.tools import (dashboard_tools, fitness_tools, inbox_tools, relevance, situation_tools, todo_tools,
                          voice_memo_tools, weather_tools)
from jarvis.tools.registry import ToolError


# -- tool selection (FR-A8) ---------------------------------------------------------------------------

@pytest.mark.parametrize("request_text, expected", [
    ("send a whatsapp to mom saying hi", "whatsapp_send"),
    ("create an invoice for acme", "invoice_create"),
    ("what's the air quality like", "weather_get"),
    ("turn off the bedroom lights", "ha_control"),
    ("record a voice memo", "voice_memo_start"),
    ("add buy milk to my todo list", "todo_add"),
    ("what did I miss", "inbox_list"),
])
def test_selection_offers_the_tool_the_request_needs(request_text, expected):
    assert expected in relevance.select(request_text)


def test_selection_is_much_smaller_than_the_registry_and_keeps_the_core():
    offered = relevance.select("what time is it in tokyo")
    assert len(offered) <= relevance.MAX_OFFERED + relevance.TOP_MATCHES
    assert len(offered) < len(tools.REGISTRY) / 3
    assert {"tool_search", "shell_run", "files_read", "browser_open"} <= offered
    full = len(json.dumps(tools.schemas()))
    assert len(json.dumps(tools.schemas(offered))) < full / 3


def test_selection_all_mode_and_tools_in_use_stay_offered():
    assert relevance.select("hello", mode="all") == set(tools.REGISTRY)
    history = [{"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "invoice_create", "args": {}}]}]
    assert "invoice_update_status" in relevance.select("mark it as paid", history)


def test_tool_search_finds_tools_and_widens_the_offer():
    result = asyncio.run(tools.REGISTRY["tool_search"].handler(relevance.ToolSearchArgs(query="knowledge base entry")))
    assert any(t["name"].startswith("kb_") for t in result["tools"])
    assert "kb_add" in relevance.after_search("knowledge base entry")


def test_schemas_are_cached_and_stable():
    first = tools.schemas(["weather_get", "shell_run"])
    assert [s["name"] for s in first] == ["weather_get", "shell_run"]  # everyday tools first
    assert tools.schemas(["weather_get"])[0] is first[0]


# -- weather --------------------------------------------------------------------------------------------

def _forecast(now="2026-12-02T10:00"):
    hours = [f"2026-12-0{2 + h // 24}T{h % 24:02d}:00" for h in range(48)]
    return {
        "current": {"time": now, "is_day": 1, "temperature_2m": 18.0, "apparent_temperature": 18.7,
                    "relative_humidity_2m": 72, "precipitation": 0.0, "weather_code": 2, "cloud_cover": 63,
                    "pressure_msl": 1024.2, "wind_speed_10m": 6.0, "wind_direction_10m": 162, "wind_gusts_10m": 9.0},
        "hourly": {"time": hours, "temperature_2m": [12 + (h % 24) / 2 for h in range(48)],
                   "apparent_temperature": [12 + (h % 24) / 2 for h in range(48)],
                   "relative_humidity_2m": [70] * 48,
                   "precipitation_probability": [80 if h == 14 else 5 for h in range(48)],
                   "precipitation": [0.0] * 48, "weather_code": [2] * 48, "wind_speed_10m": [6.0] * 48,
                   "uv_index": [9.0 if 11 <= h % 24 <= 14 else 0.0 for h in range(48)],
                   "visibility": [6900.0] * 48, "dew_point_2m": [12.9] * 48},
        "daily": {"time": ["2026-12-02", "2026-12-03"], "weather_code": [2, 61],
                  "temperature_2m_max": [22.0, 20.0], "temperature_2m_min": [12.0, 11.0],
                  "apparent_temperature_max": [23.0, 21.0], "apparent_temperature_min": [11.0, 10.0],
                  "sunrise": ["2026-12-02T06:57", "2026-12-03T06:58"], "sunset": ["2026-12-02T17:24", "2026-12-03T17:24"],
                  "daylight_duration": [37620.0, 37560.0], "uv_index_max": [9.0, 4.0], "precipitation_sum": [0.0, 3.2],
                  "precipitation_probability_max": [80, 60], "wind_speed_10m_max": [12.0, 14.0],
                  "wind_gusts_10m_max": [22.0, 30.0], "wind_direction_10m_dominant": [160, 200]},
    }


def _air(aqi=256):
    hours = [f"2026-12-0{2 + h // 24}T{h % 24:02d}:00" for h in range(48)]
    return {"current": {"us_aqi": aqi, "european_aqi": 95, "pm2_5": 180.5, "pm10": 240.0, "nitrogen_dioxide": 41.0,
                        "ozone": 20.0, "sulphur_dioxide": 9.0, "carbon_monoxide": 900.0, "dust": 3.0,
                        "us_aqi_pm2_5": aqi, "us_aqi_pm10": 140, "us_aqi_nitrogen_dioxide": 38, "us_aqi_ozone": 10,
                        "us_aqi_sulphur_dioxide": 5, "us_aqi_carbon_monoxide": 8},
            "current_units": {"pm2_5": "μg/m³", "pm10": "μg/m³"},
            "hourly": {"time": hours, "us_aqi": [aqi - h for h in range(48)], "pm2_5": [180.0] * 48}}


PLACE = {"name": "Delhi, India", "lat": 28.6, "lon": 77.2, "source": "search"}


def test_report_has_every_panel_field():
    report = weather_tools.build_report(PLACE, "metric", _forecast(), _air())
    cur = report["current"]
    assert (cur["temperature"], cur["feels_like"], cur["humidity"], cur["pressure"]) == (18.0, 18.7, 72, 1024.2)
    assert (cur["dew_point"], cur["visibility_km"], cur["wind_compass"], cur["uv_category"]) == (12.9, 6.9, "SSE", "Low")
    assert weather_tools.uv_band(report["daily"][0]["uv_max"]) == "Very high"
    assert len(report["hourly"]) == 24 and report["hourly"][0]["time"] == "2026-12-02T10:00"
    assert len(report["today"]) == 24 and report["today"][0]["time"].endswith("T00:00")
    assert report["today"][10]["us_aqi"] == 246 and report["today"][10]["humidity"] == 70
    assert report["daily"][0]["sunrise"] == "2026-12-02T06:57" and report["daily"][0]["daylight_hours"] == 10.4
    air = report["air"]
    assert (air["us_aqi"], air["category"], air["dominant"], air["european_category"]) == (256, "Very unhealthy", "PM2.5", "Very poor")
    assert [p["label"] for p in air["pollutants"]] == ["PM2.5", "PM10", "NO₂", "O₃", "SO₂", "CO"]
    assert air["peak_24h"] == 246 and air["low_24h"] == 223
    assert "256" in report["summary"] and "Delhi" in report["summary"]
    assert "Delhi, 1" not in report["summary"] and "umbrella" in report["spoken"] and "km/h" not in report["spoken"]


def test_advisories_follow_the_numbers():
    titles = [a["title"] for a in weather_tools.build_report(PLACE, "metric", _forecast(), _air())["advisories"]]
    assert any("Air quality" in t for t in titles) and any("UV" in t for t in titles) and "Rain likely" in titles
    calm = _forecast()
    calm["hourly"]["precipitation_probability"] = [0] * 48
    calm["hourly"]["uv_index"] = [1.0] * 48
    calm["daily"]["uv_index_max"] = [2.0, 2.0]
    assert weather_tools.build_report(PLACE, "metric", calm, _air(40))["advisories"] == []


def test_report_survives_missing_air_quality_and_trims_for_the_model():
    report = weather_tools.build_report(PLACE, "imperial", _forecast(), None)
    assert report["air"] is None and report["units"]["temperature"] == "°F"
    brief = weather_tools.for_model(report, "standard")
    assert "today" not in brief and len(brief["next_hours"]) == 4 and brief["air_quality"] is None


@pytest.mark.parametrize("aqi, category", [(0, "Good"), (50, "Good"), (51, "Moderate"), (150, "Unhealthy for sensitive groups"),
                                           (151, "Unhealthy"), (201, "Very unhealthy"), (301, "Hazardous")])
def test_us_aqi_bands(aqi, category):
    assert weather_tools.us_aqi_band(aqi)[0] == category


def test_compass_points():
    assert [weather_tools.compass(d) for d in (0, 45, 90, 180, 270, 359)] == ["N", "NE", "E", "S", "W", "N"]


# -- location never blocks the request path ------------------------------------------------------------

def _settle_location():
    """A hub started by an earlier test may still be looking the place up; let that finish first."""
    deadline = time.monotonic() + 15
    while location._refreshing.is_set() and time.monotonic() < deadline:
        time.sleep(0.05)


def test_cached_location_does_not_wait_for_the_network(monkeypatch, tmp_path):
    _settle_location()
    monkeypatch.setattr(location, "_FILE", tmp_path / "location.json")
    monkeypatch.setattr(location, "_cache", {})
    monkeypatch.setattr(location, "_refreshing", threading.Event())  # another test may have left a lookup running
    started = []

    def slow():
        started.append(1)
        time.sleep(0.5)
        return {"city": "Pune", "display": "Pune, India", "lat": "18.5", "lon": "73.8"}

    monkeypatch.setattr(location, "_fetch", slow)
    began = time.perf_counter()
    assert location.cached_display() == ""  # nothing known yet, and no waiting
    assert time.perf_counter() - began < 0.2
    for _ in range(40):
        if location.cached_display():
            break
        time.sleep(0.05)
    assert location.cached_display() == "Pune, India" and len(started) == 1
    for _ in range(100):  # the copy on disk is written just after the one in memory
        if not location._refreshing.is_set():
            break
        time.sleep(0.02)
    assert json.loads((tmp_path / "location.json").read_text("utf-8"))["city"] == "Pune"


def test_saved_location_wins_and_a_failed_lookup_is_not_retried_at_once(monkeypatch, tmp_path):
    _settle_location()
    monkeypatch.setattr(location, "_FILE", tmp_path / "location.json")
    monkeypatch.setattr(location, "_cache", {})
    calls = []
    monkeypatch.setattr(location, "_fetch", lambda: calls.append(1) or {})
    assert location.get() == {} and location.get() == {}
    assert len(calls) == 1
    location.set_override({"city": "Mumbai", "country": "India", "lat": 19.07, "lon": 72.87})
    assert location.get()["display"] == "Mumbai, India" and location.get()["source"] == "settings"
    location.set_override(None)


# -- to-dos ---------------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 2, 10, 0)  # a Wednesday


@pytest.mark.parametrize("text, expected", [
    ("", ""), ("today", "2026-12-02"), ("tomorrow 9am", "2026-12-03T09:00"), ("tonight", "2026-12-02T20:00"),
    ("friday", "2026-12-04"), ("in 2 hours", "2026-12-02T12:00"), ("in 3 days", "2026-12-05"),
    ("5pm", "2026-12-02T17:00"), ("9:30", "2026-12-03T09:30"), ("2026-12-31T18:00", "2026-12-31T18:00"),
    ("wednesday 6pm", "2026-12-09T18:00"),
])
def test_due_dates_as_people_say_them(text, expected):
    assert todo_tools.parse_due(text, NOW) == expected


def test_unreadable_due_date_is_refused():
    with pytest.raises(ToolError):
        todo_tools.parse_due("when the cows come home", NOW)


def test_todo_lifecycle_orders_by_urgency_and_announces_once(monkeypatch, tmp_path):
    monkeypatch.setattr(todo_tools, "_FILE", tmp_path / "todos.json")
    later = todo_tools.add("File taxes", "2030-01-01")
    todo_tools.add("Water the plants")
    past = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="minutes")
    urgent = todo_tools.add("Call the bank", past, priority="high")
    assert [i["title"] for i in todo_tools.open_items()] == ["Call the bank", "File taxes", "Water the plants"]
    assert todo_tools.open_items()[0]["state"] == "overdue"
    assert [i["id"] for i in todo_tools.take_due()] == [urgent["id"]]
    assert todo_tools.take_due() == []
    todo_tools.complete("file taxes")
    assert later["id"] not in [i["id"] for i in todo_tools.open_items()]
    with pytest.raises(ToolError):
        todo_tools.complete("no such thing")


# -- unified inbox --------------------------------------------------------------------------------------

@pytest.fixture
def inbox(monkeypatch, tmp_path):
    monkeypatch.setattr(inbox_tools, "_DB", tmp_path / "inbox.db")
    return inbox_tools


def test_inbox_dedupes_counts_and_orders(inbox):
    first, created = inbox.upsert("email", "Bank <alerts@bank.example>", "Payment due tomorrow", "", external_id="7")
    assert created and inbox.upsert("email", "Bank", "Payment due tomorrow", "", external_id="7") == (first, False)
    inbox.upsert("slack", "Priya", "", "lunch?", external_id="a1")
    inbox.upsert("email", "Shop", "50% off — sale ends tonight, unsubscribe here", "", external_id="8")
    counts = inbox.counts()
    assert counts["total_unread"] == 3 and counts["unread_by_channel"] == {"email": 2, "slack": 1}
    assert counts["urgent_unread"] == 1
    assert [m["priority"] for m in inbox.listing()] == ["high", "normal", "low"]
    assert inbox.listing(channel="slack")[0]["sender"] == "Priya"
    assert inbox.listing(query="lunch")[0]["channel"] == "slack"
    assert inbox.mark(first, "archive") and inbox.counts()["total_unread"] == 2
    assert not inbox.mark("nope", "read")


def test_inbox_read_state_follows_the_source_but_never_goes_back_to_unread(inbox):
    msg_id, _ = inbox.upsert("email", "A", "Hello", "", external_id="1", read=False)
    inbox.upsert("email", "A", "Hello", "", external_id="1", read=True)
    assert inbox.listing()[0]["read"] is True
    inbox.upsert("email", "A", "Hello", "", external_id="1", read=False)
    assert inbox.listing()[0]["read"] is True and inbox.listing()[0]["id"] == msg_id


def test_inbox_sync_reports_an_unconfigured_account_without_raising(inbox, monkeypatch):
    import copy

    from jarvis.config import DEFAULT_SETTINGS
    from jarvis.tools import context

    monkeypatch.setattr(context, "settings", lambda: copy.deepcopy(DEFAULT_SETTINGS))
    result = inbox.sync_email()
    assert result["ok"] is False and "Email is not set up" in result["error"]


# -- feeds ----------------------------------------------------------------------------------------------

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>City</title>
<item><title>Heavy rain floods low-lying roads &amp; underpasses</title><link>https://news.example/a</link>
<description>&lt;p&gt;Several roads closed.&lt;/p&gt;</description><pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate><guid>a</guid></item>
<item><title>Local cricket league final this weekend</title><link>https://news.example/b</link><guid>b</guid></item>
</channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Metro line delayed after signal fault</title>
<link href="https://news.example/c"/><id>c</id><updated>2026-12-02T07:30:00Z</updated><summary>Expect delays.</summary></entry></feed>"""


@pytest.fixture
def feeds(monkeypatch, tmp_path):
    monkeypatch.setattr(situation_tools, "_DB", tmp_path / "situation.db")
    monkeypatch.setattr(situation_tools, "check_url", lambda url: url)
    return situation_tools


def test_feed_parsers_read_rss_atom_and_json():
    rss = situation_tools.parse_feed(RSS)
    assert [i["title"] for i in rss] == ["Heavy rain floods low-lying roads & underpasses", "Local cricket league final this weekend"]
    assert rss[0]["summary"] == "Several roads closed." and rss[0]["url"] == "https://news.example/a"
    atom = situation_tools.parse_feed(ATOM)
    assert atom[0]["url"] == "https://news.example/c" and atom[0]["summary"] == "Expect delays."
    as_json = situation_tools.parse_feed(json.dumps({"items": [{"id": 1, "title": "Power outage in sector 9", "url": "https://x.example/1"}]}).encode())
    assert as_json[0]["title"] == "Power outage in sector 9"
    with pytest.raises(ToolError):
        situation_tools.parse_feed(b"<html><body>not a feed")


def test_items_are_rated_deduped_and_alerts_fire_once(feeds, monkeypatch):
    feed = feeds.add_feed("City", "rss", "https://news.example/rss", 30, ["Local"])
    recent_rss = RSS.replace(b"Wed, 02 Dec 2026 08:00:00 GMT", datetime.now().astimezone().strftime("%a, %d %b %Y %H:%M:%S %z").encode())
    monkeypatch.setattr(feeds, "_fetch", lambda url: recent_rss)
    assert feeds.poll_feed(feed)["new"] == 2
    assert feeds.poll_feed(feed)["new"] == 0  # the same items again
    items = feeds.recent(24)
    flood = next(i for i in items if "floods" in i["title"])
    assert (flood["severity"], flood["kind"]) == ("warning", "weather")
    assert next(i for i in items if "cricket" in i["title"])["kind"] == "sport"
    assert feeds.recent(24, min_severity="warning") == [flood]
    assert feeds.recent(24, tags=["nope"]) == []
    stats = feeds.stats(items)
    assert stats["by_severity"] == {"warning": 1, "info": 1}
    asyncio.run(tools.REGISTRY["situation_alert"].handler(
        situation_tools.SitAlertArgs(name="Flooding", keywords=["flood"], min_severity="caution")))
    fired = feeds.check_alerts()
    assert fired[0]["alert"] == "Flooding" and fired[0]["matches"] == 1
    assert feeds.check_alerts() == []  # not again within the window
    with pytest.raises(ToolError):
        feeds.add_feed("Again", "rss", "https://news.example/rss", 30, [])


def test_a_broken_feed_records_its_error(feeds, monkeypatch):
    feed = feeds.add_feed("Bad", "rss", "https://bad.example/rss", 30, [])
    monkeypatch.setattr(feeds, "_fetch", lambda url: b"<html>nope")
    assert "did not return" in feeds.poll_feed(feed)["error"]
    assert feeds.feeds()[0]["last_error"]
    assert feeds.due_feeds() == []  # polled a moment ago


@pytest.mark.parametrize("url", ["http://127.0.0.1:47821/api/health", "http://localhost/feed", "http://192.168.1.1/rss",
                                 "http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "ftp://example.com/x",
                                 "http://printer.local/feed", "http://router/rss", "http://[::1]/x", "http://0.0.0.0/x",
                                 "http://[fe80::1]/x", "http://nas.lan/rss"])
def test_feeds_cannot_point_at_this_computer_or_network(url, monkeypatch):
    def no_lookup(*_args, **_kwargs):  # local addresses are refused without asking the system resolver
        raise AssertionError("the resolver was consulted for a local address")

    monkeypatch.setattr(situation_tools.socket, "getaddrinfo", no_lookup)
    with pytest.raises(ToolError):
        situation_tools.check_url(url)


def test_a_public_name_that_points_inward_is_still_refused(monkeypatch):
    monkeypatch.setattr(situation_tools.socket, "getaddrinfo",
                        lambda *_a, **_k: [(2, 1, 6, "", ("10.0.0.5", 443))])
    with pytest.raises(ToolError):
        situation_tools.check_url("https://feeds.example.com/rss")
    monkeypatch.setattr(situation_tools.socket, "getaddrinfo",
                        lambda *_a, **_k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    assert situation_tools.check_url("https://feeds.example.com/rss") == "https://feeds.example.com/rss"
    assert situation_tools.check_url("https://93.184.216.34/rss") == "https://93.184.216.34/rss"


# -- memos, fitness, dashboard --------------------------------------------------------------------------

def test_memos_save_search_and_delete_only_their_own_audio(monkeypatch, tmp_path):
    monkeypatch.setattr(voice_memo_tools, "_MEMO_DIR", tmp_path / "memos")
    outside = tmp_path / "keep.wav"
    outside.write_bytes(b"x")
    memo = voice_memo_tools.save_memo("Remember to renew the passport before March", audio_path=str(outside))
    time.sleep(0.002)
    voice_memo_tools.save_memo("Ideas for the garden: tomatoes and basil", title="Garden")
    found = asyncio.run(tools.REGISTRY["voice_memo_search"].handler(voice_memo_tools.MemoSearchArgs(query="passport renew")))
    assert found["count"] == 1 and "passport" in found["results"][0]["excerpt"]
    assert [m["title"] for m in voice_memo_tools.all_memos()][0] == "Garden"
    voice_memo_tools.delete_memo(memo["id"])
    assert outside.exists()  # audio outside the memo folder is never removed
    with pytest.raises(ToolError):
        voice_memo_tools.delete_memo("../../etc/passwd")
    with pytest.raises(ToolError):
        voice_memo_tools.recorder.stop()


def test_fitness_log_survives_a_restart(monkeypatch, tmp_path):
    monkeypatch.setattr(fitness_tools, "_FILE", tmp_path / "fitness.json")
    log = tools.REGISTRY["fitness_log"].handler
    asyncio.run(log(fitness_tools.LogArgs(activity="steps", value=2000, unit="steps")))
    asyncio.run(log(fitness_tools.LogArgs(activity="steps", value=1500, unit="steps")))
    monkeypatch.setattr(fitness_tools, "_loaded_from", None)  # as after a restart
    assert fitness_tools.today_totals() == [{"activity": "steps", "total": 3500.0, "unit": "steps"}]
    week = fitness_tools.week_series("steps")
    assert len(week) == 7 and week[-1]["total"] == 3500.0


def test_dashboard_widgets_need_to_exist_before_data_and_can_be_removed(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard_tools, "_DASH_DIR", tmp_path / "dash")
    push = tools.REGISTRY["dashboard_push"].handler
    with pytest.raises(ToolError):
        asyncio.run(push(dashboard_tools.WidgetDataArgs(widget_id="sales", value=3)))
    asyncio.run(tools.REGISTRY["dashboard_widget_add"].handler(
        dashboard_tools.WidgetAddArgs(widget_id="sales", title="Sales", widget_type="bar_chart", tab="work")))
    asyncio.run(push(dashboard_tools.WidgetDataArgs(widget_id="sales", value=42, series=[{"label": "Mon", "value": 4}])))
    shown = dashboard_tools.widgets_with_data("work")
    assert shown[0]["data"]["value"] == 42 and dashboard_tools.widgets_with_data("home") == []
    asyncio.run(tools.REGISTRY["dashboard_widget_remove"].handler(dashboard_tools.WidgetRemoveArgs(widget_id="sales")))
    assert dashboard_tools.widgets_with_data() == []


# -- what Jarvis notices by itself, and what is waiting on the user ---------------------------------------

def test_weather_and_urgent_messages_become_todos_once(monkeypatch, tmp_path):
    from jarvis import config, desk

    monkeypatch.setattr(todo_tools, "_FILE", tmp_path / "todos.json")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    report = weather_tools.build_report(PLACE, "metric", _forecast(), _air())
    messages = [{"id": "m1", "priority": "high", "read": False, "subject": "Payment due tomorrow", "channel": "email", "sender": "Bank"},
                {"id": "m2", "priority": "normal", "read": False, "subject": "Lunch?", "channel": "slack", "sender": "Priya"}]
    now = datetime(2026, 12, 2, 10, 0)
    added = desk.notice(report, messages, now)
    titles = [a["title"] for a in added]
    assert any(t.startswith("Wear sunscreen") for t in titles) and any(t.startswith("Wear a mask") for t in titles)
    assert any(t.startswith("Take an umbrella: 80%") for t in titles) and "Deal with: Payment due tomorrow" in titles
    assert not any("Lunch" in t for t in titles)
    mask = next(a for a in added if a["title"].startswith("Wear a mask"))
    assert (mask["noticed_in"], mask["source"]) == ("Weather", "jarvis") and "Delhi" in mask["noticed_detail"]
    assert desk.notice(report, messages, now) == []  # nothing twice
    todo_tools.complete("sunscreen")
    for item in [i for i in todo_tools.load() if i["title"].startswith("Take an umbrella")]:
        asyncio.run(tools.REGISTRY["todo_delete"].handler(todo_tools.TodoDeleteArgs(item=item["id"])))
    assert desk.notice(report, messages, now) == []  # a deleted or finished one is not added back the same day
    # The next day, yesterday's unfinished weather items are cleared; the message item stays.
    desk.notice(None, [], now + timedelta(days=1))
    left = [i["title"] for i in todo_tools.load() if not i.get("done")]
    assert left == ["Deal with: Payment due tomorrow"]


def test_waiting_list_puts_overdue_and_urgent_first():
    from jarvis import desk

    todos = [{"id": "t1", "title": "File taxes", "state": "overdue"}, {"id": "t2", "title": "Later", "state": "upcoming"}]
    latest = [{"id": "a", "read": False, "priority": "normal", "subject": "Hi", "preview": "", "sender": "Sam"},
              {"id": "b", "read": False, "priority": "high", "subject": "Urgent: server down", "preview": "", "sender": "Ops"},
              {"id": "c", "read": True, "priority": "high", "subject": "Old", "preview": "", "sender": "Ops"}]
    waiting = desk._waiting(todos, latest)
    assert [w["id"] for w in waiting] == ["t1", "b", "a"]


def test_news_stats_report_freshness_and_recurring_topics():
    now = datetime.now()
    items = [{"title": "Flood warning for river districts", "severity": "warning", "kind": "weather", "time": (now - timedelta(minutes=20)).isoformat(timespec="minutes")},
             {"title": "Roads closed as flood water rises", "severity": "caution", "kind": "traffic", "time": (now - timedelta(hours=2)).isoformat(timespec="minutes")},
             {"title": "Cricket final draws record crowd", "severity": "info", "kind": "sport", "time": (now - timedelta(hours=30)).isoformat(timespec="minutes")}]
    stats = situation_tools.stats(items)
    assert {f["label"]: f["count"] for f in stats["freshness"]} == {"<1h": 1, "1–3h": 1, "3–6h": 0, "6–12h": 0, "12–24h": 0, "24h+": 1}
    assert stats["recurring"] == [{"topic": "flood", "count": 2}]


def test_show_me_requests_skip_the_model():
    from jarvis import fast_path

    assert fast_path.match("show me my health data").args == {"card": "health"}
    assert fast_path.match("Close Notepad.").spoken == "Okay, closing Notepad."
    assert fast_path.match("Show my to-do list").args == {"card": "todo"}
    assert fast_path.match("show me the calendar").args == {"card": "agenda"}
    assert fast_path.match("open chrome").tool == "apps_open"


# -- requests from outside the HUD (Telegram, a paired phone) -----------------------------------------------

async def test_ask_text_returns_the_reply_and_reports_a_needed_approval():
    from test_core import Completion, ToolCall, fake, make_router

    from jarvis.gateway import Hub
    from jarvis.store import Store

    store = Store(":memory:")
    try:
        hub = Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [Completion("Hi there.")])}))
        await hub.router.probe()
        assert await hub.ask_text("hello, how are you doing today my friend") == "Hi there."
        assert hub._reply_capture is None

        broke_off = fake("lmstudio", [Completion("_call_placeholder")])  # what a phone gets is only the answer that counts
        hub3 = Hub("t" * 32, store=store, router=make_router(store, {"lmstudio": broke_off, "ollama": fake("ollama", [Completion("It is done.")])}))
        await hub3.router.probe()
        assert await hub3.ask_text("hello, how are you doing today my friend") == "It is done." and broke_off.calls == 1

        call = ToolCall("c1", "shell_run", {"command": "Remove-Item C:\\x -Recurse"})
        hub2 = Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [Completion("", [call])])}))
        await hub2.router.probe()
        reply = await hub2.ask_text("please delete that folder for me right now thanks")
        assert "needs your approval on the computer" in reply
        await hub2.orchestrator.cancel()
    finally:
        store.close()
