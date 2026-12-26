"""Schedules go by the clock of this computer."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest

from jarvis.scheduler import Scheduler, _parse_schedule


@pytest.fixture
def zone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("Windows has one time zone for the whole computer")

    def use(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def scheduler():
    s = Scheduler(":memory:")
    yield s
    s.close()


def _next(schedule: str, now: str) -> str:
    due = _parse_schedule(schedule, datetime.fromisoformat(now).astimezone(UTC))
    return due.astimezone(UTC).strftime("%Y-%m-%dT%H:%M") if due else ""


@pytest.mark.parametrize(("place", "schedule", "now", "due"), [
    ("Asia/Kolkata", "daily 09:00", "2026-12-26T08:59+05:30", "2026-12-26T03:30"),
    ("Asia/Kolkata", "daily 09:00", "2026-12-26T09:00+05:30", "2026-12-27T03:30"),
    ("Asia/Kolkata", "at 9:00", "2026-12-26T08:00+05:30", "2026-12-26T03:30"),
    ("Asia/Kolkata", "daily 02:00", "2026-12-26T01:00+05:30", "2026-12-25T20:30"),  # still yesterday in UTC
    ("America/New_York", "daily 09:00", "2026-03-07T10:00-05:00", "2026-03-08T13:00"),  # the clocks go forward
    ("America/New_York", "daily 02:30", "2026-03-07T10:00-05:00", "2026-03-08T07:30"),  # 02:30 does not exist that day
    ("America/New_York", "daily 09:00", "2026-10-31T10:00-04:00", "2026-11-01T14:00"),  # and back
    ("America/New_York", "daily 01:30", "2026-11-01T01:30-04:00", "2026-11-02T06:30"),  # 01:30 twice: told once
    ("Asia/Kolkata", "in 5m", "2026-12-26T09:00+05:30", "2026-12-26T03:35"),
    ("Asia/Kolkata", "every 1h30m", "2026-12-26T09:00+05:30", "2026-12-26T05:00"),
    ("Asia/Kolkata", "every 2 hours", "2026-12-26T09:00+05:30", "2026-12-26T05:30"),
])
def test_a_time_means_the_clock_on_the_wall(zone, place, schedule, now, due):
    zone(place)
    assert _next(schedule, now) == due


def test_a_daily_time_is_that_time_here():
    """On any computer, Windows too."""
    due = _parse_schedule("daily 09:00").astimezone()
    assert (due.hour, due.minute) == (9, 0)


@pytest.mark.parametrize("schedule", ["", "daily 9am", "daily 25:00", "every month", "every 1 month", "every 0m", "in 99999999999d", "someday"])
def test_what_cannot_be_read_is_refused_not_forgotten(scheduler, schedule):
    with pytest.raises(ValueError, match="daily 09:00"):
        scheduler.add("x", "reminder", schedule)
    assert scheduler.list_tasks() == []


async def test_only_every_and_daily_come_back(scheduler):
    for schedule in ("in 5m", "at 09:00", "every 30m", "daily 09:00"):
        scheduler.add(schedule, "reminder", schedule)
    for task in scheduler.list_tasks():
        await scheduler._fire(task)
    assert {t["name"] for t in scheduler.list_tasks()} == {"every 30m", "daily 09:00"}


async def test_a_paused_schedule_does_not_run_at_once_when_it_goes_on(scheduler):
    tid = scheduler.add("x", "reminder", "daily 09:00")
    scheduler.pause(tid)
    scheduler._db.execute("UPDATE scheduled_tasks SET next_run_at = '2020-01-01T00:00:00.000Z'")
    assert scheduler.resume(tid) and await scheduler.tick() == 0
    assert scheduler.list_tasks()[0]["next_run_at"] > "2026"
    assert not scheduler.resume("nothing")
