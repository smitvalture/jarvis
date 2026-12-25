"""Health data from any wearable, behind one store (data/health.db).

No watch or ring can be read directly from this computer, so readings arrive by one of four routes:

  live    a cloud account synced with a token kept in the key vault (Oura, Fitbit, Whoop, Withings, Ultrahuman,
          Polar, Strava, Google Fit)
  push    a phone posts JSON to the core — the route for watches whose data lives in Health Connect
          (Samsung Galaxy Watch, Pixel Watch, Wear OS) or in an automation app
  import  an export file: Samsung Health, Apple Health, Fitbit / Google Takeout, Garmin Connect, Google Fit,
          Zepp Life / Mi Fitness, Whoop, Strava, Oura or a plain CSV
  manual  what the user tells Jarvis

Each reading is one daily value for (date, metric, source). When several sources report the same metric for a
day, the most direct route wins (live > push > import > manual), then the newest. Values outside a plausible
range are refused on the way in. Recovery and sleep scores are estimated only when no source supplied one, and
an estimate is always flagged as such.
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import math
import shutil
import sqlite3
import statistics
import tempfile
import threading
import time
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import date as Date
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import secrets
from .config import DATA_DIR
from .errors import ToolError
from .policy import canonical, is_sensitive_path

_log = logging.getLogger(__name__)

_DB = DATA_DIR / "health.db"
_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_conn_path: Path | None = None

TRANSPORT: Any = None  # tests swap in an httpx.MockTransport; None means the real network
MAX_UNZIPPED_BYTES = 4 * 1024**3
MAX_PUSH_RECORDS = 5000
HTTP_TIMEOUT_S = 15.0

# metric -> (unit, lowest plausible, highest plausible)
METRICS: dict[str, tuple[str, float, float]] = {
    "sleep_minutes": ("min", 0, 1200), "sleep_score": ("/100", 0, 100), "sleep_efficiency": ("%", 0, 100),
    "deep_minutes": ("min", 0, 720), "rem_minutes": ("min", 0, 720), "light_minutes": ("min", 0, 1000),
    "awake_minutes": ("min", 0, 720), "resting_hr": ("bpm", 25, 150), "hrv_ms": ("ms", 3, 350),
    "vo2_max": ("ml/kg/min", 10, 100), "spo2": ("%", 60, 100), "steps": ("steps", 0, 150_000),
    "active_minutes": ("min", 0, 1440), "calories": ("kcal", 0, 15_000), "distance_km": ("km", 0, 300),
    "weight_kg": ("kg", 20, 400), "body_temp_delta": ("°C", -5, 5), "recovery": ("/100", 0, 100),
    "stress": ("/100", 0, 100),
}
SLEEP_METRICS = ("sleep_minutes", "sleep_score", "sleep_efficiency", "deep_minutes", "rem_minutes",
                 "light_minutes", "awake_minutes")
_PRIORITY = {"live": 3, "push": 2, "import": 1, "manual": 0}
Row = tuple[str, str, float]  # (ISO date, metric, value)


# -- store ----------------------------------------------------------------------------------------------

def _db() -> sqlite3.Connection:
    global _conn, _conn_path
    if _conn is None or _conn_path != _DB:
        _DB.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(_DB, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.executescript("""
            CREATE TABLE IF NOT EXISTS readings (
                date TEXT NOT NULL, metric TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
                value REAL NOT NULL, updated REAL NOT NULL, PRIMARY KEY (date, metric, source));
            CREATE INDEX IF NOT EXISTS readings_date ON readings(date);
            CREATE TABLE IF NOT EXISTS sync (source TEXT PRIMARY KEY, at REAL NOT NULL, error TEXT NOT NULL DEFAULT '',
                                             stored INTEGER NOT NULL DEFAULT 0);
        """)
        _conn_path = _DB
    return _conn


def _valid_date(text: Any) -> str | None:
    try:
        day = Date.fromisoformat(str(text)[:10])
    except ValueError:
        return None
    return day.isoformat() if Date(2000, 1, 1) <= day <= Date.today() + timedelta(days=1) else None


def put(rows: Iterable[Row], source: str, kind: str) -> dict[str, int]:
    """Store daily readings from one source. Unknown metrics, bad dates and implausible values are dropped."""
    if kind not in _PRIORITY:
        raise ValueError(f"unknown source kind: {kind}")
    stored = rejected = 0
    now = time.time()
    clean: list[tuple[str, str, str, str, float, float]] = []
    for day, metric, value in rows:
        spec = METRICS.get(metric)
        iso = _valid_date(day)
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = float("nan")
        if spec is None or iso is None or math.isnan(number) or not spec[1] <= number <= spec[2]:
            rejected += 1
            continue
        clean.append((iso, metric, source, kind, round(number, 2), now))
        stored += 1
    if clean:
        with _lock:
            db = _db()
            db.executemany("INSERT INTO readings (date, metric, source, kind, value, updated) VALUES (?,?,?,?,?,?) "
                           "ON CONFLICT(date, metric, source) DO UPDATE SET value=excluded.value, "
                           "kind=excluded.kind, updated=excluded.updated", clean)
            db.commit()
    return {"stored": stored, "rejected": rejected}


def _mark_sync(source: str, stored: int, error: str = "") -> None:
    with _lock:
        _db().execute("INSERT INTO sync (source, at, error, stored) VALUES (?,?,?,?) ON CONFLICT(source) DO UPDATE "
                      "SET at=excluded.at, error=excluded.error, stored=excluded.stored",
                      (source, time.time(), error[:300], stored))
        _db().commit()


def daily(start: Date, end: Date) -> dict[str, dict[str, dict[str, Any]]]:
    """{date: {metric: {"value", "source", "kind"}}} with the best source chosen for each metric."""
    with _lock:
        rows = _db().execute("SELECT * FROM readings WHERE date BETWEEN ? AND ?",
                             (start.isoformat(), end.isoformat())).fetchall()
    best: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in rows:
        held = best[r["date"]].get(r["metric"])
        rank = (_PRIORITY.get(r["kind"], 0), r["updated"])
        if held is None or rank > held["_rank"]:
            best[r["date"]][r["metric"]] = {"value": r["value"], "source": r["source"], "kind": r["kind"],
                                             "_rank": rank}
    for metrics in best.values():
        for entry in metrics.values():
            entry.pop("_rank")
    return dict(best)


class Acc:
    """Collects intraday records into one value per day and metric."""

    def __init__(self) -> None:
        self._sum: dict[tuple[str, str], float] = defaultdict(float)
        self._last: dict[tuple[str, str], float] = {}
        self._mean: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
        self._by_origin: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))

    def add(self, day: str, metric: str, value: float) -> None:
        self._sum[(day, metric)] += value

    def add_from(self, day: str, metric: str, value: float, origin: str) -> None:
        """Sum per recording device, then keep the largest: a phone and a watch both count the same steps."""
        self._by_origin[(day, metric)][origin] += value

    def set(self, day: str, metric: str, value: float) -> None:
        self._last[(day, metric)] = value

    def mean(self, day: str, metric: str, value: float) -> None:
        pair = self._mean[(day, metric)]
        pair[0] += value
        pair[1] += 1

    def rows(self) -> list[Row]:
        out: dict[tuple[str, str], float] = {}
        out.update(self._sum)
        out.update({k: max(v.values()) for k, v in self._by_origin.items()})
        out.update({k: v[0] / v[1] for k, v in self._mean.items() if v[1]})
        out.update(self._last)
        return [(day, metric, value) for (day, metric), value in sorted(out.items())]

    def finish_sleep(self) -> None:
        """Total sleep and efficiency from the stage sums, where the source gave stages but no totals."""
        days = {day for (day, metric) in list(self._sum) if metric in ("deep_minutes", "rem_minutes", "light_minutes",
                                                                       "_asleep", "_in_bed", "awake_minutes")}
        for day in days:
            asleep = sum(self._sum.get((day, m), 0.0) for m in ("deep_minutes", "rem_minutes", "light_minutes", "_asleep"))
            awake = self._sum.get((day, "awake_minutes"), 0.0)
            in_bed = self._sum.pop((day, "_in_bed"), 0.0)
            self._sum.pop((day, "_asleep"), None)
            if asleep <= 0:
                continue
            if (day, "sleep_minutes") not in self._last:
                self._last[(day, "sleep_minutes")] = asleep
            span = in_bed if in_bed >= asleep else asleep + awake
            if span > 0 and (day, "sleep_efficiency") not in self._last:
                self._last[(day, "sleep_efficiency")] = min(100.0, asleep / span * 100)


# -- file importers ---------------------------------------------------------------------------------------

def _num(text: Any) -> float | None:
    try:
        return float(str(text).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _col(row: dict[str, str], *names: str) -> str:
    """A column by its short name: Samsung prefixes some headers with the data type's full name."""
    for name in names:
        if row.get(name) not in (None, ""):
            return row[name]
        for key, value in row.items():
            if key and key.endswith("." + name) and value not in (None, ""):
                return value
    return ""


def _samsung_time(stamp: str, offset: str) -> datetime | None:
    """'2026-12-01 18:40:00.000' in UTC plus an offset such as 'UTC+0530' → local time."""
    try:
        when = datetime.strptime(stamp.strip()[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    text = offset.strip().upper().replace("UTC", "")
    if len(text) == 5 and text[0] in "+-" and text[1:].isdigit():
        delta = timedelta(hours=int(text[1:3]), minutes=int(text[3:5]))
        when += delta if text[0] == "+" else -delta
    return when


def _samsung_rows(path: Path) -> Iterator[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as fh:
        first = fh.readline()
        if "," in first and not first.lower().startswith("com.samsung"):
            fh.seek(0)  # no metadata line in this file: the first line is the header
        yield from csv.DictReader(fh)


_SAMSUNG_STAGES = {"40001": "awake_minutes", "40002": "light_minutes", "40003": "deep_minutes", "40004": "rem_minutes"}


def import_samsung(folder: Path) -> list[Row]:
    """Samsung Health → Settings → Download personal data. Covers Galaxy Watch sleep, stages, steps, stress, SpO2."""
    acc = Acc()
    exercise: dict[str, float] = defaultdict(float)
    for path in sorted(folder.rglob("com.samsung.*.csv")):
        name = path.name.lower()
        kind = name.split(".csv")[0]
        try:
            for row in _samsung_rows(path):
                offset = _col(row, "time_offset")
                if ".sleep_stage." in name:
                    start, end = _samsung_time(_col(row, "start_time"), offset), _samsung_time(_col(row, "end_time"), offset)
                    metric = _SAMSUNG_STAGES.get(_col(row, "stage").strip())
                    if start and end and metric and end > start:
                        acc.add(end.date().isoformat(), metric, (end - start).total_seconds() / 60)
                elif ".shealth.sleep." in name or ".health.sleep." in name:
                    start, end = _samsung_time(_col(row, "start_time"), offset), _samsung_time(_col(row, "end_time"), offset)
                    if not (start and end and end > start):
                        continue
                    day = end.date().isoformat()
                    duration = _num(_col(row, "sleep_duration")) or (end - start).total_seconds() / 60
                    acc.add(day, "_night_total", duration)
                    for column, metric in (("sleep_score", "sleep_score"), ("efficiency", "sleep_efficiency")):
                        value = _num(_col(row, column))
                        if value:
                            acc.set(day, metric, value)
                elif "step_daily_trend" in name or "pedometer_day_summary" in name:
                    stamp = _num(_col(row, "day_time"))
                    if stamp is None:
                        continue
                    day = datetime.fromtimestamp(stamp / 1000, tz=UTC).date().isoformat()
                    origin = f"{kind}:{_col(row, 'source_type', 'deviceuuid') or 'all'}"
                    for column, metric, scale in (("count", "steps", 1.0), ("step_count", "steps", 1.0),
                                                  ("distance", "distance_km", 0.001),
                                                  ("active_time", "active_minutes", 1 / 60000)):
                        value = _num(_col(row, column))
                        if value is not None:
                            acc.add_from(day, metric, value * scale, origin)
                elif ".exercise." in name:
                    start = _samsung_time(_col(row, "start_time"), offset)
                    duration = _num(_col(row, "duration"))
                    if start and duration:
                        exercise[start.date().isoformat()] += duration / 60000
                elif ".stress." in name:
                    start, score = _samsung_time(_col(row, "start_time"), offset), _num(_col(row, "score"))
                    if start and score is not None:
                        acc.mean(start.date().isoformat(), "stress", score)
                elif "oxygen_saturation" in name:
                    start, value = _samsung_time(_col(row, "start_time"), offset), _num(_col(row, "spo2"))
                    if start and value:
                        acc.mean(start.date().isoformat(), "spo2", value)
                elif ".weight." in name:
                    start, value = _samsung_time(_col(row, "start_time"), offset), _num(_col(row, "weight"))
                    if start and value:
                        acc.set(start.date().isoformat(), "weight_kg", value)
        except (OSError, csv.Error) as exc:
            _log.warning("skipped %s: %s", path.name, exc)
    acc.finish_sleep()
    rows = [r for r in acc.rows() if not r[1].startswith("_")]
    have = {(day, metric) for day, metric, _ in rows}
    for day, metric, value in acc.rows():
        if metric == "_night_total" and (day, "sleep_minutes") not in have:
            rows.append((day, "sleep_minutes", value))
    rows += [(day, "active_minutes", minutes) for day, minutes in exercise.items() if (day, "active_minutes") not in have]
    return rows


_APPLE_QUANTITIES: dict[str, tuple[str, str]] = {
    "HKQuantityTypeIdentifierStepCount": ("steps", "sum"),
    "HKQuantityTypeIdentifierDistanceWalkingRunning": ("distance_km", "sum"),
    "HKQuantityTypeIdentifierActiveEnergyBurned": ("calories", "sum"),
    "HKQuantityTypeIdentifierAppleExerciseTime": ("active_minutes", "sum"),
    "HKQuantityTypeIdentifierRestingHeartRate": ("resting_hr", "mean"),
    "HKQuantityTypeIdentifierHeartRateVariabilitySDNN": ("hrv_ms", "mean"),
    "HKQuantityTypeIdentifierVO2Max": ("vo2_max", "last"),
    "HKQuantityTypeIdentifierOxygenSaturation": ("spo2", "mean"),
    "HKQuantityTypeIdentifierBodyMass": ("weight_kg", "last"),
}
_APPLE_SLEEP = {"AsleepCore": "light_minutes", "AsleepDeep": "deep_minutes", "AsleepREM": "rem_minutes",
                "Awake": "awake_minutes", "InBed": "_in_bed", "AsleepUnspecified": "_asleep", "Asleep": "_asleep"}


def _apple_time(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S %z").replace(tzinfo=None)
    except ValueError:
        return None


def _no_entities(*_args: Any) -> None:
    raise ToolError("This file declares XML entities, which a health export never needs. It was not read.")


def import_apple(path: Path) -> list[Row]:
    """Apple Health → profile → Export All Health Data (export.xml).

    Read with a streaming parser that builds no tree, so a 1 GB export uses almost no memory. A file that
    declares XML entities is refused: a health export never needs them and they are how XML bombs are built.
    """
    from xml.parsers import expat

    acc = Acc()

    def record(tag: str, attrs: dict[str, str]) -> None:
        if tag != "Record":
            return
        kind = attrs.get("type", "")
        spec = _APPLE_QUANTITIES.get(kind)
        start, end = _apple_time(attrs.get("startDate", "")), _apple_time(attrs.get("endDate", ""))
        if spec and start:
            value, unit = _num(attrs.get("value")), (attrs.get("unit") or "").lower()
            if value is None:
                return
            metric, how = spec
            if metric == "distance_km" and unit == "mi":
                value *= 1.609344
            elif metric == "distance_km" and unit == "m":
                value /= 1000
            elif metric == "weight_kg" and unit == "lb":
                value *= 0.45359237
            elif metric == "spo2" and value <= 1.0:
                value *= 100
            elif metric == "calories" and unit == "kj":
                value /= 4.184
            day = start.date().isoformat()
            if how == "sum":
                acc.add_from(day, metric, value, attrs.get("sourceName", ""))
            elif how == "mean":
                acc.mean(day, metric, value)
            else:
                acc.set(day, metric, value)
        elif kind == "HKCategoryTypeIdentifierSleepAnalysis" and start and end and end > start:
            stage = _APPLE_SLEEP.get((attrs.get("value") or "").replace("HKCategoryValueSleepAnalysis", ""))
            if stage:
                # A night belongs to the day the person woke up on.
                acc.add(end.date().isoformat(), stage, (end - start).total_seconds() / 60)

    parser = expat.ParserCreate()
    parser.EntityDeclHandler = _no_entities
    parser.StartElementHandler = record
    try:
        with path.open("rb") as fh:
            parser.ParseFile(fh)
    except expat.ExpatError as exc:
        raise ToolError(f"The Apple Health export could not be read ({exc}).") from exc
    acc.finish_sleep()
    return [r for r in acc.rows() if not r[1].startswith("_")]


def _fitbit_day(text: str) -> str | None:
    for fmt in ("%m/%d/%y %H:%M:%S", "%m/%d/%y", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip()[:26], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def import_fitbit(folder: Path) -> list[Row]:
    """Fitbit data from Google Takeout (or the older Fitbit export): per-day and per-month JSON and CSV files."""
    acc = Acc()
    for path in sorted(folder.rglob("*")):
        name = path.name.lower()
        try:
            if name.startswith("sleep-") and name.endswith(".json"):
                for entry in json.loads(path.read_text("utf-8")):
                    day = _fitbit_day(str(entry.get("dateOfSleep", "")))
                    if not day or entry.get("isMainSleep") is False:
                        continue
                    acc.set(day, "sleep_minutes", float(entry.get("minutesAsleep") or 0))
                    if entry.get("efficiency") is not None:
                        acc.set(day, "sleep_efficiency", float(entry["efficiency"]))
                    stages = (entry.get("levels") or {}).get("summary") or {}
                    for key, metric in (("deep", "deep_minutes"), ("rem", "rem_minutes"), ("light", "light_minutes"),
                                        ("wake", "awake_minutes")):
                        if isinstance(stages.get(key), dict) and stages[key].get("minutes") is not None:
                            acc.set(day, metric, float(stages[key]["minutes"]))
            elif name.startswith("steps-") and name.endswith(".json"):
                for entry in json.loads(path.read_text("utf-8")):
                    day, value = _fitbit_day(str(entry.get("dateTime", ""))), _num(entry.get("value"))
                    if day and value is not None:
                        acc.add(day, "steps", value)
            elif name.startswith("resting_heart_rate-") and name.endswith(".json"):
                for entry in json.loads(path.read_text("utf-8")):
                    inner = entry.get("value") or {}
                    day, value = _fitbit_day(str(inner.get("date") or entry.get("dateTime", ""))), _num(inner.get("value"))
                    if day and value:
                        acc.set(day, "resting_hr", value)
            elif name.endswith(".csv") and "heart rate variability summary" in name:
                with path.open("r", encoding="utf-8-sig", newline="") as fh:
                    for row in csv.DictReader(fh):
                        day, value = _fitbit_day(row.get("timestamp", "")), _num(row.get("rmssd"))
                        if day and value:
                            acc.set(day, "hrv_ms", value)
            elif name == "sleep_score.csv":
                with path.open("r", encoding="utf-8-sig", newline="") as fh:
                    for row in csv.DictReader(fh):
                        day, value = _fitbit_day(row.get("timestamp", "")), _num(row.get("overall_score"))
                        if day and value:
                            acc.set(day, "sleep_score", value)
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            _log.warning("skipped %s: %s", path.name, exc)
    return acc.rows()


# Column headings other apps use for our metrics (Garmin Connect exports and common trackers), lower-cased.
_CSV_ALIASES: dict[str, str] = {
    "steps": "steps", "step count": "steps", "total steps": "steps", "sleep score": "sleep_score",
    "score": "sleep_score", "resting heart rate": "resting_hr", "resting hr": "resting_hr", "rhr": "resting_hr",
    "avg hrv": "hrv_ms", "hrv": "hrv_ms", "overnight hrv": "hrv_ms", "vo2 max": "vo2_max", "vo2max": "vo2_max",
    "weight": "weight_kg", "weight (kg)": "weight_kg", "calories": "calories", "active calories": "calories",
    "distance": "distance_km", "distance (km)": "distance_km", "spo2": "spo2", "avg spo2": "spo2",
    "stress": "stress", "avg stress": "stress", "active minutes": "active_minutes", "intensity minutes": "active_minutes",
    "sleep minutes": "sleep_minutes", "deep sleep": "deep_minutes", "rem sleep": "rem_minutes",
    "light sleep": "light_minutes", "awake": "awake_minutes", "recovery": "recovery", "body battery": "recovery",
}
_DURATION_METRICS = {"sleep_minutes", "deep_minutes", "rem_minutes", "light_minutes", "awake_minutes", "active_minutes"}


def _minutes(text: str) -> float | None:
    """'7h 32min', '7:32', '452' → minutes."""
    raw = text.strip().lower()
    if not raw or raw == "--":
        return None
    if "h" in raw or "min" in raw:
        hours = raw.split("h")[0].strip() if "h" in raw else "0"
        rest = raw.split("h")[1] if "h" in raw else raw
        mins = "".join(ch for ch in rest if ch.isdigit() or ch == ".")
        try:
            return float(hours or 0) * 60 + float(mins or 0)
        except ValueError:
            return None
    if ":" in raw:
        parts = raw.split(":")
        try:
            return float(parts[0]) * 60 + float(parts[1])
        except (ValueError, IndexError):
            return None
    return _num(raw)


def import_csv(path: Path) -> list[Row]:
    """A table with a date column and one column per metric (our names, or the headings Garmin Connect uses)."""
    rows: list[Row] = []
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as fh:
        reader = csv.DictReader(fh)
        fields = [f for f in (reader.fieldnames or []) if f]
        date_col = next((f for f in fields if f.strip().lower() in ("date", "day", "calendar date", "sleep score 7 days",
                                                                   "datetime", "timestamp")), None)
        if date_col is None:
            raise ToolError("This CSV has no 'date' column, so the days cannot be told apart.")
        mapping = {}
        for f in fields:
            key = f.strip().lower()
            metric = key if key in METRICS else _CSV_ALIASES.get(key)
            if key in ("duration", "sleep duration", "total sleep", "sleep time"):
                metric = "sleep_minutes"
            if metric:
                mapping[f] = metric
        if not mapping:
            raise ToolError("None of this CSV's columns is a health metric Jarvis knows. Use column names such as "
                            "steps, sleep_minutes, resting_hr, hrv_ms, vo2_max, weight_kg.")
        for row in reader:
            day = _fitbit_day(row.get(date_col) or "")
            if not day:
                continue
            for column, metric in mapping.items():
                text = row.get(column) or ""
                value = _minutes(text) if metric in _DURATION_METRICS else _num(text)
                if value is not None:
                    rows.append((day, metric, value))
    return rows


def _files(root: Path, pattern: str) -> list[Path]:
    """The files an importer reads: just the one file it was given, or every match under a folder."""
    return [root] if root.is_file() else sorted(root.rglob(pattern))


def _json_rows(path: Path) -> list[dict[str, Any]]:
    """The objects of a JSON export file that holds one array (Garmin splits its history into such files)."""
    if path.stat().st_size > 200 * 1024**2:
        raise ValueError("file too large")
    data = json.loads(path.read_text("utf-8", errors="replace"))
    return [d for d in (data if isinstance(data, list) else [data]) if isinstance(d, dict)]


def import_garmin(folder: Path) -> list[Row]:
    """Garmin's account export (DI_CONNECT): nightly sleepData files and UDSFile daily summaries."""
    acc = Acc()
    for path in _files(folder, "*.json"):
        name = path.name.lower()
        try:
            if "sleepdata" in name:
                for night in _json_rows(path):
                    day = _valid_date(night.get("calendarDate"))
                    if not day:
                        continue
                    stages = {m: (night.get(f) or 0) / 60 for f, m in (("deepSleepSeconds", "deep_minutes"),
                              ("lightSleepSeconds", "light_minutes"), ("remSleepSeconds", "rem_minutes"),
                              ("awakeSleepSeconds", "awake_minutes"))}
                    for metric, minutes in stages.items():
                        if minutes:
                            acc.set(day, metric, minutes)
                    asleep = stages["deep_minutes"] + stages["light_minutes"] + stages["rem_minutes"]
                    if asleep:
                        acc.set(day, "sleep_minutes", asleep)
                        acc.set(day, "sleep_efficiency", min(100.0, asleep / (asleep + stages["awake_minutes"]) * 100))
                    score = (night.get("sleepScores") or {}).get("overallScore")
                    if isinstance(score, (int, float)):
                        acc.set(day, "sleep_score", float(score))
                    for field, metric in (("averageSpO2", "spo2"), ("restingHeartRate", "resting_hr"), ("avgOvernightHrv", "hrv_ms")):
                        if isinstance(night.get(field), (int, float)):
                            acc.set(day, metric, float(night[field]))
            elif name.startswith("udsfile"):
                for d in _json_rows(path):
                    day = _valid_date(d.get("calendarDate"))
                    if not day:
                        continue
                    for field, metric, scale in (("totalSteps", "steps", 1), ("restingHeartRate", "resting_hr", 1),
                                                 ("activeKilocalories", "calories", 1), ("totalDistanceMeters", "distance_km", 0.001)):
                        if isinstance(d.get(field), (int, float)):
                            acc.set(day, metric, d[field] * scale)
                    active = (d.get("moderateIntensityMinutes") or 0) + (d.get("vigorousIntensityMinutes") or 0)
                    if active:
                        acc.set(day, "active_minutes", float(active))
                    for block in (d.get("allDayStress") or {}).get("aggregatorList") or []:
                        if isinstance(block, dict) and block.get("type") == "TOTAL" and isinstance(block.get("averageStressLevel"), (int, float)):
                            acc.set(day, "stress", float(block["averageStressLevel"]))
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            _log.warning("skipped %s: %s", path.name, type(exc).__name__)
    rows = acc.rows()
    for path in sorted(folder.rglob("*.csv")) if folder.is_dir() else []:  # the simpler report exports, when present
        try:
            rows += import_csv(path)
        except ToolError:
            continue
    return rows


def _table(path: Path) -> Iterator[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as fh:
        for row in csv.DictReader(fh):
            yield {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}


def import_googlefit(folder: Path) -> list[Row]:
    """Google Takeout → Fit → 'Daily activity metrics.csv': one row per day."""
    rows: list[Row] = []
    columns = (("step count", "steps", 1.0), ("move minutes count", "active_minutes", 1.0), ("distance (m)", "distance_km", 0.001),
               ("average weight (kg)", "weight_kg", 1.0), ("sleep duration (ms)", "sleep_minutes", 1 / 60000),
               ("deep sleeping duration (ms)", "deep_minutes", 1 / 60000), ("rem sleeping duration (ms)", "rem_minutes", 1 / 60000),
               ("light sleeping duration (ms)", "light_minutes", 1 / 60000))
    for path in _files(folder, "Daily activity metrics.csv"):
        for row in _table(path):
            day = _fitbit_day(row.get("date", ""))
            if not day:
                continue
            for column, metric, scale in columns:
                value = _num(row.get(column, ""))
                if value:
                    rows.append((day, metric, value * scale))
    return rows


def import_zepp(folder: Path) -> list[Row]:
    """Zepp Life / Mi Fitness export (Amazfit, Mi Band): ACTIVITY and SLEEP tables. The heart-rate table holds
    spot readings, not a resting value, so it is left alone rather than guessed from."""
    acc = Acc()
    for path in _files(folder, "*.csv"):
        name = path.name.upper()
        try:
            if name.startswith("ACTIVITY_") and "MINUTE" not in name and "STAGE" not in name:
                for row in _table(path):
                    day = _valid_date(row.get("date"))
                    if day:
                        for column, metric, scale in (("steps", "steps", 1.0), ("distance", "distance_km", 0.001), ("calories", "calories", 1.0)):
                            value = _num(row.get(column, ""))
                            if value:
                                acc.set(day, metric, value * scale)
            elif name.startswith("SLEEP_"):
                for row in _table(path):
                    day = _valid_date(row.get("date"))
                    if not day:
                        continue
                    deep, light = _num(row.get("deepsleeptime", "")) or 0, _num(row.get("shallowsleeptime", "")) or 0
                    rem, awake = _num(row.get("remtime", "")) or 0, _num(row.get("waketime", "")) or 0
                    if deep + light + rem <= 0:
                        continue
                    for metric, minutes in (("deep_minutes", deep), ("light_minutes", light), ("rem_minutes", rem), ("awake_minutes", awake)):
                        if minutes:
                            acc.set(day, metric, minutes)
                    acc.set(day, "sleep_minutes", deep + light + rem)
        except (OSError, ValueError) as exc:
            _log.warning("skipped %s: %s", path.name, type(exc).__name__)
    return acc.rows()


def _long_date(text: str) -> str | None:
    """'Dec 1, 2026, 6:30:00 AM' (Strava) or '2026-12-01 06:30:00' (Whoop) → the day."""
    raw = text.strip()
    for fmt, part in (("%b %d, %Y, %I:%M:%S %p", raw), ("%b %d, %Y, %H:%M:%S", raw), ("%Y-%m-%d %H:%M:%S", raw[:19]),
                      ("%Y-%m-%dT%H:%M:%S", raw[:19]), ("%Y-%m-%d", raw[:10])):
        try:
            return datetime.strptime(part, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def import_strava(folder: Path) -> list[Row]:
    """Strava's bulk export, activities.csv. 'Distance' appears twice in its header; the first is kilometres."""
    acc = Acc()
    for path in _files(folder, "activities.csv"):
        with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as fh:
            reader = csv.reader(fh)
            header = [h.strip().lower() for h in next(reader, [])]

            def col(name: str) -> int:
                return header.index(name) if name in header else -1

            i_date, i_move, i_elapsed, i_dist, i_cal = (col("activity date"), col("moving time"), col("elapsed time"),
                                                         col("distance"), col("calories"))
            for row in reader:
                def cell(i: int) -> float | None:
                    return _num(row[i]) if 0 <= i < len(row) else None

                day = _long_date(row[i_date]) if 0 <= i_date < len(row) else None
                if not day:
                    continue
                seconds = cell(i_move) or cell(i_elapsed)
                if seconds:
                    acc.add(day, "active_minutes", seconds / 60)
                if cell(i_dist):
                    acc.add(day, "distance_km", cell(i_dist) or 0)
                if cell(i_cal):
                    acc.add(day, "calories", cell(i_cal) or 0)
    return acc.rows()


def import_oura(folder: Path) -> list[Row]:
    """Oura's CSV export (cloud.ouraring.com → My Account → Export Data): one row per day, durations in seconds."""
    columns = (("sleep score", "sleep_score", 1.0), ("total sleep duration", "sleep_minutes", 1 / 60),
               ("deep sleep duration", "deep_minutes", 1 / 60), ("rem sleep duration", "rem_minutes", 1 / 60),
               ("light sleep duration", "light_minutes", 1 / 60), ("awake time", "awake_minutes", 1 / 60),
               ("sleep efficiency", "sleep_efficiency", 1.0), ("average hrv", "hrv_ms", 1.0),
               ("lowest resting heart rate", "resting_hr", 1.0), ("average resting heart rate", "resting_hr", 1.0),
               ("readiness score", "recovery", 1.0), ("steps", "steps", 1.0), ("activity burn", "calories", 1.0),
               ("temperature deviation (°c)", "body_temp_delta", 1.0))
    rows: list[Row] = []
    for path in _files(folder, "*.csv"):
        for row in _table(path):
            day = _valid_date(row.get("date"))
            if not day:
                continue
            for column, metric, scale in columns:
                value = _num(row.get(column, ""))
                if value is not None and (value or metric == "body_temp_delta"):
                    rows.append((day, metric, value * scale))
    return rows


def import_whoop(folder: Path) -> list[Row]:
    """Whoop's data export: sleeps.csv (one row per sleep) and physiological_cycles.csv (one per day)."""
    acc = Acc()
    for path in _files(folder, "*.csv"):
        name = path.name.lower()
        if name == "sleeps.csv":
            for row in _table(path):
                day = _long_date(row.get("wake onset", "") or row.get("cycle start time", ""))
                if not day or row.get("nap", "").lower() == "true":
                    continue
                for column, metric in (("asleep duration (min)", "sleep_minutes"), ("light sleep duration (min)", "light_minutes"),
                                       ("deep (sws) duration (min)", "deep_minutes"), ("rem duration (min)", "rem_minutes"),
                                       ("awake duration (min)", "awake_minutes"), ("sleep performance %", "sleep_score"),
                                       ("sleep efficiency %", "sleep_efficiency")):
                    value = _num(row.get(column, ""))
                    if value:
                        acc.set(day, metric, value)
        elif name == "physiological_cycles.csv":
            for row in _table(path):
                day = _long_date(row.get("cycle start time", ""))
                if not day:
                    continue
                for column, metric in (("recovery score %", "recovery"), ("resting heart rate (bpm)", "resting_hr"),
                                       ("heart rate variability (ms)", "hrv_ms"), ("blood oxygen %", "spo2"),
                                       ("energy burned (cal)", "_total_calories")):
                    value = _num(row.get(column, ""))
                    if value:
                        acc.set(day, metric, value)
    return [r for r in acc.rows() if not r[1].startswith("_")]


def _csv_kind(path: Path) -> str:
    """Which service wrote a CSV, from its first line."""
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
            head = fh.readline(4000).lower()
    except OSError:
        return "csv"
    if "readiness score" in head and "sleep score" in head:
        return "oura"
    if "activity date" in head and "activity type" in head:
        return "strava"
    if "cycle start time" in head:
        return "whoop"
    if "move minutes count" in head or "heart points" in head:
        return "googlefit"
    if "deepsleeptime" in head or "shallowsleeptime" in head:
        return "zepp"
    return "csv"


def _safe_extract(archive: Path, target: Path) -> None:
    """Unpack only what an importer reads, inside `target`, and never more than the size limit."""
    root = target.resolve()
    total = 0
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = info.filename
            low = name.lower()
            if info.is_dir() or not low.endswith((".csv", ".json", ".xml")):
                continue
            dest = (root / name).resolve()
            if root != dest and root not in dest.parents:
                raise ToolError("This archive contains a file that would be written outside its folder. It was not opened.")
            total += info.file_size
            if total > MAX_UNZIPPED_BYTES:
                raise ToolError("This archive unpacks to more than the size limit. Unzip it yourself and import the folder.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with zf.open(info) as src, dest.open("wb") as out:
                while chunk := src.read(1 << 20):
                    written += len(chunk)
                    if written > info.file_size + (1 << 20) or total - info.file_size + written > MAX_UNZIPPED_BYTES:
                        raise ToolError("This archive is larger than it claims to be. It was not read.")  # a zip bomb
                    out.write(chunk)


def detect_format(path: Path) -> str:
    if path.is_file():
        low = path.name.lower()
        if low.endswith(".zip"):
            return "zip"
        if low.endswith(".xml"):
            return "apple"
        if low.startswith("com.samsung."):
            return "samsung"
        if low.endswith(".csv"):
            return _csv_kind(path)
        if low.endswith(".json") and ("sleepdata" in low or low.startswith("udsfile")):
            return "garmin"
        raise ToolError("Give a health export: a folder, a .zip, Apple's export.xml, a Garmin .json or a .csv file.")
    if next(path.rglob("com.samsung.*.csv"), None):
        return "samsung"
    if next(path.rglob("export.xml"), None):
        return "apple"
    if next(path.rglob("sleep-*.json"), None) or next(path.rglob("steps-*.json"), None):
        return "fitbit"
    if next(path.rglob("*sleepData.json"), None) or next(path.rglob("UDSFile*.json"), None):
        return "garmin"
    if next(path.rglob("Daily activity metrics.csv"), None):
        return "googlefit"
    if next(path.rglob("SLEEP_*.csv"), None) or next(path.rglob("ACTIVITY_*.csv"), None):
        return "zepp"
    if next(path.rglob("physiological_cycles.csv"), None) or next(path.rglob("sleeps.csv"), None):
        return "whoop"
    if next(path.rglob("activities.csv"), None):
        return "strava"
    first = next(iter(sorted(path.rglob("*.csv"))), None)
    if first is not None:
        kind = _csv_kind(first)
        return kind if kind == "oura" else "csv"
    raise ToolError("No health export was recognised in that folder.")


_FORMAT_LABEL = {"samsung": "Samsung Health", "apple": "Apple Health", "fitbit": "Fitbit / Google Takeout", "csv": "CSV",
                 "garmin": "Garmin Connect", "googlefit": "Google Fit Takeout", "zepp": "Zepp Life / Mi Fitness",
                 "whoop": "Whoop", "strava": "Strava", "oura": "Oura"}
_FOLDER_IMPORTERS = {"fitbit": import_fitbit, "garmin": import_garmin, "googlefit": import_googlefit, "zepp": import_zepp,
                     "whoop": import_whoop, "strava": import_strava, "oura": import_oura}


def _import_dir(path: Path, fmt: str) -> list[Row]:
    if fmt == "samsung":
        return import_samsung(path if path.is_dir() else path.parent)
    if fmt == "apple":
        return import_apple(path if path.is_file() else next(path.rglob("export.xml")))
    if fmt == "fitbit":
        return import_fitbit(path)
    if fmt in _FOLDER_IMPORTERS:
        return _FOLDER_IMPORTERS[fmt](path)  # a single file is read alone, never with its neighbours
    files = [path] if path.is_file() else sorted(path.rglob("*.csv"))
    rows: list[Row] = []
    errors: list[str] = []
    for f in files:
        try:
            rows += import_csv(f)
        except ToolError as exc:
            errors.append(str(exc))
    if not rows and errors:
        raise ToolError(errors[0])
    return rows


def import_path(path: str | Path) -> dict[str, Any]:
    """Read a health export (folder, zip, export.xml or CSV) into the store. Blocking: run in a worker thread."""
    target = canonical(str(path))
    if is_sensitive_path(target):
        raise ToolError("That location is protected and cannot be read.")
    if not target.exists():
        raise ToolError(f"{target} does not exist.")
    fmt = detect_format(target)
    scratch: Path | None = None
    try:
        if fmt == "zip":
            scratch = Path(tempfile.mkdtemp(prefix="jarvis-health-"))
            try:
                _safe_extract(target, scratch)
            except zipfile.BadZipFile as exc:
                raise ToolError("That file is not a readable zip archive.") from exc
            fmt = detect_format(scratch)
            rows = _import_dir(scratch, fmt)
        else:
            rows = _import_dir(target, fmt)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    source = f"import:{fmt}"
    counts = put(rows, source, "import")
    _mark_sync(source, counts["stored"])
    days = sorted({r[0] for r in rows if _valid_date(r[0])})
    return {"format": _FORMAT_LABEL[fmt], **counts, "days": len(days), "first_day": days[0] if days else None,
            "last_day": days[-1] if days else None, "metrics": sorted({r[1] for r in rows if r[1] in METRICS})}


# -- live cloud connectors ------------------------------------------------------------------------------

class Connector:
    """One wearable's cloud account. `fetch` returns daily rows; it may raise — `sync_all` turns that into a status."""

    id = ""
    label = ""
    key = ""
    needs = ""
    verified = False  # the endpoints and sign-in were checked against the vendor's documentation
    docs = ""

    def configured(self) -> bool:
        return bool(secrets.get_key(self.key))

    def _client(self, headers: dict[str, str]) -> Any:
        import httpx

        return httpx.Client(timeout=HTTP_TIMEOUT_S, headers=headers, transport=TRANSPORT)

    def _bearer(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {secrets.get_key(self.key) or ''}", "Accept": "application/json"}

    def fetch(self, days: int) -> list[Row]:
        raise NotImplementedError


def _span(days: int) -> tuple[Date, Date]:
    end = Date.today()
    return end - timedelta(days=max(1, days) - 1), end


class Oura(Connector):
    """Oura ring. Follows https://cloud.ouraring.com/v2/docs (usercollection: daily_sleep, sleep, daily_activity,
    daily_readiness, daily_spo2), signed in with a personal access token."""

    id, label, key, verified = "oura", "Oura Ring", "oura_token", True
    docs = "https://cloud.ouraring.com/v2/docs"
    needs = "A personal access token from cloud.ouraring.com → Personal Access Tokens, saved as the key 'oura_token'."
    BASE = "https://api.ouraring.com/v2/usercollection"

    def fetch(self, days: int) -> list[Row]:
        start, end = _span(days)
        params = {"start_date": start.isoformat(), "end_date": (end + timedelta(days=1)).isoformat()}
        rows: list[Row] = []
        with self._client(self._bearer()) as client:
            def get(name: str) -> list[dict[str, Any]]:
                r = client.get(f"{self.BASE}/{name}", params=params)
                r.raise_for_status()
                return [d for d in r.json().get("data", []) if isinstance(d, dict) and d.get("day")]

            for d in get("daily_sleep"):
                rows.append((d["day"], "sleep_score", d.get("score")))
            for d in get("sleep"):
                if d.get("type") not in (None, "long_sleep"):
                    continue
                day = d["day"]
                for field, metric, scale in (("total_sleep_duration", "sleep_minutes", 1 / 60),
                                             ("deep_sleep_duration", "deep_minutes", 1 / 60),
                                             ("rem_sleep_duration", "rem_minutes", 1 / 60),
                                             ("light_sleep_duration", "light_minutes", 1 / 60),
                                             ("awake_time", "awake_minutes", 1 / 60), ("efficiency", "sleep_efficiency", 1),
                                             ("average_hrv", "hrv_ms", 1), ("lowest_heart_rate", "resting_hr", 1)):
                    if d.get(field) is not None:
                        rows.append((day, metric, d[field] * scale))
            for d in get("daily_activity"):
                rows.append((d["day"], "steps", d.get("steps")))
                rows.append((d["day"], "calories", d.get("active_calories")))
                active = (d.get("high_activity_time") or 0) + (d.get("medium_activity_time") or 0)
                rows.append((d["day"], "active_minutes", active / 60))
            for d in get("daily_readiness"):
                rows.append((d["day"], "recovery", d.get("score")))
                rows.append((d["day"], "body_temp_delta", d.get("temperature_deviation")))
            for d in get("daily_spo2"):
                rows.append((d["day"], "spo2", (d.get("spo2_percentage") or {}).get("average")))
        return rows


class Fitbit(Connector):
    """Fitbit and Pixel Watch. Follows https://dev.fitbit.com/build/reference/web-api/ (sleep log by date range,
    activity, heart-rate, HRV, SpO2 and cardio-score time series), signed in with an OAuth access token."""

    id, label, key, verified = "fitbit", "Fitbit / Pixel Watch", "fitbit_token", True
    docs = "https://dev.fitbit.com/build/reference/web-api/"
    needs = ("An access token from a personal app at dev.fitbit.com (scopes: sleep, activity, heartrate, "
             "oxygen_saturation, cardio_fitness), saved as the key 'fitbit_token'. Fitbit tokens expire after 8 hours.")
    BASE = "https://api.fitbit.com"

    def fetch(self, days: int) -> list[Row]:
        start, end = _span(min(days, 30))
        span = f"{start.isoformat()}/{end.isoformat()}"
        rows: list[Row] = []
        with self._client(self._bearer()) as client:
            def get(path: str, required: bool = False) -> dict[str, Any]:
                r = client.get(f"{self.BASE}{path}")
                if not required and r.status_code in (403, 404):
                    return {}  # a scope the token was not given, or a feature this device lacks
                r.raise_for_status()
                data = r.json()
                return data if isinstance(data, dict) else {"_list": data}

            for entry in get(f"/1.2/user/-/sleep/date/{span}.json", required=True).get("sleep", []):
                if entry.get("isMainSleep") is False or not entry.get("dateOfSleep"):
                    continue
                day = entry["dateOfSleep"]
                rows.append((day, "sleep_minutes", entry.get("minutesAsleep")))
                rows.append((day, "sleep_efficiency", entry.get("efficiency")))
                stages = (entry.get("levels") or {}).get("summary") or {}
                for name, metric in (("deep", "deep_minutes"), ("rem", "rem_minutes"), ("light", "light_minutes"),
                                     ("wake", "awake_minutes")):
                    rows.append((day, metric, (stages.get(name) or {}).get("minutes")))
            for entry in get(f"/1/user/-/activities/steps/date/{span}.json").get("activities-steps", []):
                rows.append((entry.get("dateTime"), "steps", _num(entry.get("value"))))
            for entry in get(f"/1/user/-/activities/heart/date/{span}.json").get("activities-heart", []):
                rows.append((entry.get("dateTime"), "resting_hr", (entry.get("value") or {}).get("restingHeartRate")))
            for entry in get(f"/1/user/-/hrv/date/{span}.json").get("hrv", []):
                rows.append((entry.get("dateTime"), "hrv_ms", (entry.get("value") or {}).get("dailyRmssd")))
            for entry in get(f"/1/user/-/spo2/date/{span}.json").get("_list", []):
                rows.append((entry.get("dateTime"), "spo2", (entry.get("value") or {}).get("avg")))
            for entry in get(f"/1/user/-/cardioscore/date/{span}.json").get("cardioScore", []):
                text = str((entry.get("value") or {}).get("vo2Max", ""))
                parts = [p for p in (_num(x) for x in text.split("-")) if p is not None]
                rows.append((entry.get("dateTime"), "vo2_max", sum(parts) / len(parts) if parts else None))
        return [r for r in rows if r[0]]


class Whoop(Connector):
    """Whoop strap. Written from https://developer.whoop.com/api/ (v2 recovery, sleep and cycle collections); the
    page lists those collections and the OAuth scopes, but the field names below were not checked line by line."""

    id, label, key, verified = "whoop", "Whoop", "whoop_token", False
    docs = "https://developer.whoop.com/api/"
    needs = ("An OAuth access token from an app at developer.whoop.com (scopes: read:recovery, read:sleep, "
             "read:cycles), saved as the key 'whoop_token'.")
    BASE = "https://api.prod.whoop.com/developer/v2"

    def fetch(self, days: int) -> list[Row]:
        start, _end = _span(days)
        params = {"start": f"{start.isoformat()}T00:00:00.000Z", "limit": 25}
        rows: list[Row] = []
        with self._client(self._bearer()) as client:
            def records(path: str) -> list[dict[str, Any]]:
                r = client.get(f"{self.BASE}{path}", params=params)
                r.raise_for_status()
                return [x for x in r.json().get("records", []) if isinstance(x, dict)]

            for rec in records("/recovery"):
                score, day = rec.get("score") or {}, str(rec.get("created_at", ""))[:10]
                for field, metric in (("recovery_score", "recovery"), ("resting_heart_rate", "resting_hr"),
                                      ("hrv_rmssd_milli", "hrv_ms"), ("spo2_percentage", "spo2")):
                    rows.append((day, metric, score.get(field)))
            for rec in records("/activity/sleep"):
                if rec.get("nap"):
                    continue
                score, day = rec.get("score") or {}, str(rec.get("end", ""))[:10]
                stages = score.get("stage_summary") or {}
                parts = {m: (stages.get(f) or 0) / 60000 for f, m in (
                    ("total_light_sleep_time_milli", "light_minutes"), ("total_slow_wave_sleep_time_milli", "deep_minutes"),
                    ("total_rem_sleep_time_milli", "rem_minutes"), ("total_awake_time_milli", "awake_minutes"))}
                if stages:
                    rows += [(day, m, v) for m, v in parts.items()]
                    rows.append((day, "sleep_minutes", parts["light_minutes"] + parts["deep_minutes"] + parts["rem_minutes"]))
                rows.append((day, "sleep_score", score.get("sleep_performance_percentage")))
                rows.append((day, "sleep_efficiency", score.get("sleep_efficiency_percentage")))
        return [r for r in rows if r[0]]


class Withings(Connector):
    """Withings watches and scales. Written from the public Withings API reference (v2/sleep getsummary,
    v2/measure getactivity, measure getmeas); the documentation could not be opened while this was written."""

    id, label, key, verified = "withings", "Withings", "withings_token", False
    docs = "https://developer.withings.com/api-reference/"
    needs = "An OAuth access token from an app at developer.withings.com, saved as the key 'withings_token'."
    BASE = "https://wbsapi.withings.net"

    def fetch(self, days: int) -> list[Row]:
        start, end = _span(days)
        ymd = {"startdateymd": start.isoformat(), "enddateymd": end.isoformat()}
        rows: list[Row] = []
        with self._client(self._bearer()) as client:
            def post(path: str, data: dict[str, Any]) -> dict[str, Any]:
                r = client.post(f"{self.BASE}{path}", data=data)
                r.raise_for_status()
                body = r.json()
                if body.get("status") != 0:
                    raise RuntimeError(f"Withings refused the request (status {body.get('status')}).")
                return body.get("body") or {}

            fields = "total_sleep_time,deepsleepduration,remsleepduration,lightsleepduration,wakeupduration,sleep_score,hr_min,sleep_efficiency"
            for night in post("/v2/sleep", {"action": "getsummary", "data_fields": fields, **ymd}).get("series", []):
                day, d = night.get("date"), night.get("data") or {}
                for field, metric, scale in (("total_sleep_time", "sleep_minutes", 1 / 60), ("deepsleepduration", "deep_minutes", 1 / 60),
                                             ("remsleepduration", "rem_minutes", 1 / 60), ("lightsleepduration", "light_minutes", 1 / 60),
                                             ("wakeupduration", "awake_minutes", 1 / 60), ("sleep_score", "sleep_score", 1),
                                             ("hr_min", "resting_hr", 1)):
                    if d.get(field) is not None:
                        rows.append((day, metric, d[field] * scale))
                if d.get("sleep_efficiency") is not None:
                    eff = d["sleep_efficiency"]
                    rows.append((day, "sleep_efficiency", eff * 100 if eff <= 1 else eff))
            for a in post("/v2/measure", {"action": "getactivity", "data_fields": "steps,distance,calories,moderate,intense", **ymd}).get("activities", []):
                day = a.get("date")
                rows.append((day, "steps", a.get("steps")))
                rows.append((day, "distance_km", (a.get("distance") or 0) / 1000))
                rows.append((day, "calories", a.get("calories")))
                rows.append((day, "active_minutes", ((a.get("moderate") or 0) + (a.get("intense") or 0)) / 60))
            since = int(datetime.combine(start, datetime.min.time()).timestamp())
            for grp in post("/measure", {"action": "getmeas", "meastypes": "1", "category": 1, "startdate": since}).get("measuregrps", []):
                day = datetime.fromtimestamp(grp.get("date", 0)).date().isoformat()
                for m in grp.get("measures", []):
                    if m.get("type") == 1:
                        rows.append((day, "weight_kg", m["value"] * 10 ** m.get("unit", 0)))
        return [r for r in rows if r[0]]


class Ultrahuman(Connector):
    """Ultrahuman ring. The address (partner/daily_metrics) is the one named in the vendor's developer docs at
    https://vision.ultrahuman.com/developer/docs; the shape of the answer was not available, so it is read loosely."""

    id, label, key, verified = "ultrahuman", "Ultrahuman Ring", "ultrahuman_token", False
    docs = "https://vision.ultrahuman.com/developer/docs"
    needs = "Your API token from the Ultrahuman developer portal, saved as the key 'ultrahuman_token'."
    URL = "https://partner.ultrahuman.com/api/v1/partner/daily_metrics"
    _TYPES = {"hrv": "hrv_ms", "avg_sleep_hrv": "hrv_ms", "night_rhr": "resting_hr", "resting_hr": "resting_hr",
              "steps": "steps", "vo2_max": "vo2_max", "recovery_index": "recovery", "recovery": "recovery",
              "sleep_score": "sleep_score", "spo2": "spo2", "active_minutes": "active_minutes"}

    def fetch(self, days: int) -> list[Row]:
        start, end = _span(min(days, 14))
        rows: list[Row] = []
        headers = {"Authorization": secrets.get_key(self.key) or "", "Accept": "application/json"}
        with self._client(headers) as client:
            day = start
            while day <= end:
                r = client.get(self.URL, params={"date": day.isoformat()})
                r.raise_for_status()
                rows += [(day.isoformat(), metric, value) for metric, value in self._read(r.json())]
                day += timedelta(days=1)
        return rows

    def _read(self, payload: Any) -> list[tuple[str, float]]:
        found: list[tuple[str, float]] = []

        def walk(node: Any) -> None:
            if isinstance(node, list):
                for item in node:
                    walk(item)
            elif isinstance(node, dict):
                metric = self._TYPES.get(str(node.get("type", "")).lower())
                obj = node.get("object") if isinstance(node.get("object"), dict) else node
                if metric:
                    for field in ("avg", "value", "total", "score", "day_avg"):
                        number = _num(obj.get(field)) if obj.get(field) is not None else None
                        if number is not None:
                            found.append((metric, number))
                            break
                if str(node.get("type", "")).lower() == "sleep" and isinstance(node.get("object"), dict):
                    quick = {str(q.get("type", "")).lower(): q.get("value") for q in obj.get("quick_metrics", []) if isinstance(q, dict)}
                    for name, target, scale in (("total_sleep", "sleep_minutes", 1 / 60), ("sleep_index", "sleep_score", 1),
                                                ("sleep_efficiency", "sleep_efficiency", 1)):
                        number = _num(quick.get(name)) if quick.get(name) is not None else None
                        if number is not None:
                            found.append((target, number * scale))
                for value in node.values():
                    if isinstance(value, (dict, list)):
                        walk(value)

        walk(payload)
        return found


def _iso_minutes(text: Any) -> float | None:
    """An ISO-8601 duration such as 'PT1H32M10S' → minutes."""
    raw = str(text or "").upper()
    if not raw.startswith("PT"):
        return None
    total, number = 0.0, ""
    for ch in raw[2:]:
        if ch.isdigit() or ch == ".":
            number += ch
        elif ch in "HMS" and number:
            total += float(number) * {"H": 60, "M": 1, "S": 1 / 60}[ch]
            number = ""
        else:
            return None
    return total


class Polar(Connector):
    """Polar watches. Written from the AccessLink v3 reference at https://www.polar.com/accesslink-api/ — the page
    lists Nightly Recharge, Sleep, Daily activity and Cardio load; the field names below were not read line by line."""

    id, label, key, verified = "polar", "Polar", "polar_token", False
    docs = "https://www.polar.com/accesslink-api/"
    needs = ("An AccessLink access token from a client you create at admin.polaraccesslink.com (authorise it for "
             "your own account), saved as the key 'polar_token'.")
    BASE = "https://www.polaraccesslink.com/v3/users"

    def fetch(self, days: int) -> list[Row]:
        start, end = _span(min(days, 28))
        rows: list[Row] = []
        with self._client(self._bearer()) as client:
            def get(path: str, **params: Any) -> Any:
                r = client.get(f"{self.BASE}{path}", params=params or None)
                if r.status_code in (204, 403, 404):
                    return {}  # nothing recorded, or a product this watch does not have
                r.raise_for_status()
                return r.json()

            for night in (get("/nightly-recharge") or {}).get("recharges", []):
                day = night.get("date")
                rows.append((day, "hrv_ms", night.get("heart_rate_variability_avg")))
                rows.append((day, "resting_hr", night.get("heart_rate_avg")))
            for night in (get("/sleep") or {}).get("nights", []):
                day = night.get("date")
                parts = {m: (night.get(f) or 0) / 60 for f, m in (("light_sleep", "light_minutes"),
                                                                  ("deep_sleep", "deep_minutes"), ("rem_sleep", "rem_minutes"))}
                if any(parts.values()):
                    rows += [(day, m, v) for m, v in parts.items()]
                    rows.append((day, "sleep_minutes", sum(parts.values())))
                rows.append((day, "sleep_score", night.get("sleep_score")))
                if night.get("total_interruption_duration") is not None:
                    rows.append((day, "awake_minutes", night["total_interruption_duration"] / 60))
            listed = get("/activities", **{"from": start.isoformat(), "to": end.isoformat()})
            for a in listed if isinstance(listed, list) else (listed or {}).get("activities", []):
                day = str(a.get("start_time") or a.get("date") or "")[:10]
                rows.append((day, "steps", a.get("steps")))
                rows.append((day, "calories", a.get("active_calories")))
                rows.append((day, "active_minutes", _iso_minutes(a.get("active_duration"))))
        return [r for r in rows if r[0] and start.isoformat() <= str(r[0])[:10] <= end.isoformat() and r[2] is not None]


class Strava(Connector):
    """Strava activities (runs, rides, swims). Written from https://developers.strava.com/docs/reference/
    (GET /athlete/activities with `after` and `per_page`); the reference page could not be read past its
    cookie notice when this was written. Strava holds workouts only: no sleep, resting heart rate or steps."""

    id, label, key, verified = "strava", "Strava", "strava_token", False
    docs = "https://developers.strava.com/docs/reference/"
    needs = ("An access token from an API application at strava.com/settings/api with the activity:read scope, "
             "saved as the key 'strava_token'. Strava tokens expire after 6 hours. It adds workouts only.")
    URL = "https://www.strava.com/api/v3/athlete/activities"

    def fetch(self, days: int) -> list[Row]:
        start, _end = _span(days)
        after = int(datetime.combine(start, datetime.min.time()).timestamp())
        acc = Acc()
        with self._client(self._bearer()) as client:
            for page in (1, 2, 3):
                r = client.get(self.URL, params={"after": after, "per_page": 100, "page": page})
                r.raise_for_status()
                items = r.json()
                if not isinstance(items, list) or not items:
                    break
                for a in items:
                    day = str(a.get("start_date_local") or a.get("start_date") or "")[:10]
                    if not day:
                        continue
                    acc.add(day, "active_minutes", (a.get("moving_time") or 0) / 60)
                    acc.add(day, "distance_km", (a.get("distance") or 0) / 1000)
                    energy = a.get("calories") if a.get("calories") is not None else a.get("kilojoules")
                    if energy:  # for cycling, work in kilojoules is close to kilocalories burned
                        acc.add(day, "calories", float(energy))
                if len(items) < 100:
                    break
        return acc.rows()


class GoogleFit(Connector):
    """Google Fit REST API. Written from https://developers.google.com/fit/rest/v1/reference (users.dataset.aggregate
    and users.sessions.list); not re-read when this was written. Google is retiring this API in favour of Health
    Connect, so the phone push route is the one that will keep working."""

    id, label, key, verified = "googlefit", "Google Fit", "googlefit_token", False
    docs = "https://developers.google.com/fit/rest/v1/reference"
    needs = ("An OAuth access token with the fitness.activity.read, fitness.body.read and fitness.sleep.read scopes, "
             "saved as the key 'googlefit_token'. Google is retiring the Fit API in favour of Health Connect, and "
             "tokens last an hour: prefer the phone push route.")
    BASE = "https://www.googleapis.com/fitness/v1/users/me"
    _TYPES = {"com.google.step_count.delta": ("steps", 1.0), "com.google.calories.expended": ("_total_calories", 1.0),
              "com.google.active_minutes": ("active_minutes", 1.0), "com.google.distance.delta": ("distance_km", 0.001)}

    def fetch(self, days: int) -> list[Row]:
        start, end = _span(min(days, 30))
        begin = datetime.combine(start, datetime.min.time())
        finish = datetime.combine(end + timedelta(days=1), datetime.min.time())
        acc = Acc()
        with self._client(self._bearer()) as client:
            r = client.post(f"{self.BASE}/dataset:aggregate", json={
                "aggregateBy": [{"dataTypeName": name} for name in self._TYPES],
                "bucketByTime": {"durationMillis": 86_400_000},
                "startTimeMillis": int(begin.timestamp() * 1000), "endTimeMillis": int(finish.timestamp() * 1000)})
            r.raise_for_status()
            for bucket in r.json().get("bucket", []):
                day = datetime.fromtimestamp(int(bucket.get("startTimeMillis", 0)) / 1000).date().isoformat()
                for dataset in bucket.get("dataset", []):
                    for point in dataset.get("point", []):
                        target = self._TYPES.get(str(point.get("dataTypeName", "")))
                        if not target:
                            continue
                        for value in point.get("value", []):
                            number = value.get("intVal", value.get("fpVal"))
                            if isinstance(number, (int, float)):
                                acc.add(day, target[0], number * target[1])
            s = client.get(f"{self.BASE}/sessions", params={
                "activityType": 72, "startTime": begin.astimezone().isoformat(), "endTime": finish.astimezone().isoformat()})
            if s.status_code == 200:
                for session in s.json().get("session", []):
                    try:
                        a, b = int(session["startTimeMillis"]), int(session["endTimeMillis"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    if b > a:
                        acc.add(datetime.fromtimestamp(b / 1000).date().isoformat(), "_asleep", (b - a) / 60000)
        acc.finish_sleep()
        return [r for r in acc.rows() if not r[1].startswith("_")]


CONNECTORS: tuple[Connector, ...] = (Oura(), Fitbit(), Whoop(), Withings(), Ultrahuman(), Polar(), Strava(), GoogleFit())

_PUSH_STEPS = ("On the phone: open the watch's own app and turn on sharing with Health Connect; in Jarvis open "
               "Desk → More → Connections, turn on phone access and create a health token; then set an automation "
               "app that can read Health Connect to post the readings to the address shown, with the token as a "
               "Bearer header. Ask Jarvis 'what should the phone send' for the exact format.")

# Devices that have no cloud account Jarvis can read with a personal token: each row says which route works.
# (id, label, kind, sync row that proves it is in use, what to do, region note)
DEVICE_ROUTES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("galaxy_watch", "Samsung Galaxy Watch", "push", "import:samsung",
     "Two routes. Import: Samsung Health → Settings → Download personal data, then import the folder or zip "
     "(sleep, stages, steps, stress, SpO2). Keep it current, including resting heart rate and HRV: " + _PUSH_STEPS, ""),
    ("healthconnect_watches", "Noise, boAt, Fire-Boltt, Titan / Fastrack, Realme and OnePlus watches", "push", "",
     "These brands have no account Jarvis can read and no export file. Their apps (NoiseFit, boAt Crest / Wave, "
     "Fire-Boltt, Titan Smart, Realme Link, OHealth) can share with Health Connect on Android. " + _PUSH_STEPS,
     "popular in India"),
    ("garmin", "Garmin", "import", "import:garmin",
     "Garmin's Health API is for companies, not individuals, so there is no token to paste. Either request your "
     "data at garmin.com → Account → Data Management → Export Your Data and import the zip, or share Garmin "
     "Connect with Health Connect and use the phone push route.", ""),
    ("zepp", "Amazfit / Zepp, Xiaomi Mi Band", "import", "import:zepp",
     "No personal API. Export from Zepp Life / Mi Fitness (Profile → Settings → Account → Export data) and import "
     "the folder or zip, or share with Health Connect and use the phone push route.", "popular in India"),
    ("suunto", "Suunto", "push", "", "No personal API. Share the Suunto app with Health Connect and use the phone "
     "push route, or connect Suunto to Strava and add a Strava token for workouts.", ""),
    ("coros", "COROS", "push", "", "No personal API. Connect COROS to Strava and add a Strava token for workouts, "
     "or share with Health Connect / Apple Health and use the phone push or Apple Health import route.", ""),
)


def _friendly(exc: Exception) -> str:
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        return "The account refused the token. It may have expired: paste a new one in Settings → Keys."
    if status == 429:
        return "The service asked to slow down. Try again later."
    if status:
        return f"The service answered with an error ({status})."
    return f"Could not reach the service ({type(exc).__name__})."


def sync_one(connector: Connector, days: int = 7) -> dict[str, Any]:
    try:
        counts = put(connector.fetch(days), connector.id, "live")
    except Exception as exc:  # noqa: BLE001 - one account failing must not stop the others, or leak a token in a trace
        message = _friendly(exc)
        _mark_sync(connector.id, 0, message)
        return {"source": connector.id, "ok": False, "error": message, "stored": 0}
    _mark_sync(connector.id, counts["stored"])
    return {"source": connector.id, "ok": True, "error": "", **counts}


async def sync_all(days: int = 7) -> list[dict[str, Any]]:
    """Pull recent days from every wearable account that has a token. Accounts without one are skipped."""
    ready = [c for c in CONNECTORS if c.configured()]
    return list(await asyncio.gather(*(asyncio.to_thread(sync_one, c, days) for c in ready)))


# -- phone push ----------------------------------------------------------------------------------------

def push_help() -> str:
    return (
        "Post JSON to the core's health endpoint from the phone. Either daily totals:\n"
        '  {"date": "2026-12-02", "metrics": {"steps": 8421, "sleep_minutes": 412, "resting_hr": 58, "hrv_ms": 62}}\n'
        "(a list of those is fine), or Health Connect records:\n"
        '  {"records": [{"type": "Steps", "count": 512, "startTime": "2026-12-02T08:00:00+05:30"},\n'
        '               {"type": "SleepSession", "startTime": "...", "endTime": "...", "stages": [{"stage": "DEEP", '
        '"startTime": "...", "endTime": "..."}]},\n'
        '               {"type": "RestingHeartRate", "beatsPerMinute": 57, "time": "..."},\n'
        '               {"type": "HeartRateVariabilityRmssd", "heartRateVariabilityMillis": 61.5, "time": "..."}]}\n'
        "Record types read: Steps, SleepSession, RestingHeartRate, HeartRateVariabilityRmssd, Vo2Max, "
        "OxygenSaturation, Weight, ActiveCaloriesBurned, TotalCaloriesBurned, Distance, ExerciseSession.\n"
        f"Metric names for daily totals: {', '.join(METRICS)}."
    )


def _when(text: Any) -> datetime | None:
    """An ISO timestamp → local wall-clock time (the sender's own offset is kept when it gives one)."""
    if isinstance(text, (int, float)) and text > 1e9:
        return datetime.fromtimestamp(text / 1000 if text > 1e11 else text)
    raw = str(text).strip()
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if raw.endswith("Z"):
        when = when.astimezone()  # plain UTC: show it in this computer's time zone
    return when.replace(tzinfo=None)  # otherwise keep the wall-clock time where it was recorded


def _field(rec: dict[str, Any], *names: str) -> float | None:
    """A number that may be plain or wrapped the way Health Connect wraps units ({"inKilograms": 71.2})."""
    for name in names:
        value = rec.get(name)
        if isinstance(value, dict):
            value = next((v for v in value.values() if isinstance(v, (int, float))), None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


_HC_STAGE = {"DEEP": "deep_minutes", "REM": "rem_minutes", "LIGHT": "light_minutes", "AWAKE": "awake_minutes",
             "AWAKE_IN_BED": "awake_minutes", "SLEEPING": "_asleep", "OUT_OF_BED": "awake_minutes",
             "5": "deep_minutes", "6": "rem_minutes", "4": "light_minutes", "1": "awake_minutes", "7": "awake_minutes",
             "2": "_asleep", "3": "awake_minutes"}


def _health_connect(records: list[Any], acc: Acc) -> int:
    skipped = 0
    for rec in records:
        if not isinstance(rec, dict):
            skipped += 1
            continue
        kind = str(rec.get("type") or rec.get("recordType") or "").replace("Record", "")
        start = _when(rec.get("startTime") or rec.get("time"))
        end = _when(rec.get("endTime")) or start
        if start is None:
            skipped += 1
            continue
        day = start.date().isoformat()
        if kind == "Steps":
            value = _field(rec, "count", "steps")
            if value is not None:
                acc.add(day, "steps", value)
        elif kind == "SleepSession":
            night = (end or start).date().isoformat()
            stages = rec.get("stages") if isinstance(rec.get("stages"), list) else []
            used = False
            for stage in stages:
                if not isinstance(stage, dict):
                    continue
                s, e = _when(stage.get("startTime")), _when(stage.get("endTime"))
                metric = _HC_STAGE.get(str(stage.get("stage", "")).upper().replace("STAGE_TYPE_", ""))
                if s and e and e > s and metric:
                    acc.add(night, metric, (e - s).total_seconds() / 60)
                    used = True
            if not used and end and end > start:
                acc.add(night, "_asleep", (end - start).total_seconds() / 60)
        elif kind == "RestingHeartRate":
            value = _field(rec, "beatsPerMinute", "bpm")
            if value is not None:
                acc.mean(day, "resting_hr", value)
        elif kind == "HeartRateVariabilityRmssd":
            value = _field(rec, "heartRateVariabilityMillis", "rmssd")
            if value is not None:
                acc.mean(day, "hrv_ms", value)
        elif kind == "Vo2Max":
            value = _field(rec, "vo2MillilitersPerMinuteKilogram", "vo2Max")
            if value is not None:
                acc.set(day, "vo2_max", value)
        elif kind == "OxygenSaturation":
            value = _field(rec, "percentage")
            if value is not None:
                acc.mean(day, "spo2", value * 100 if value <= 1 else value)
        elif kind == "Weight":
            value = _field(rec, "weight", "kilograms")
            if value is not None:
                acc.set(day, "weight_kg", value)
        elif kind in ("ActiveCaloriesBurned", "TotalCaloriesBurned"):
            value = _field(rec, "energy", "kilocalories")
            if value is not None:  # only active energy is kept as "calories"; totals include resting burn
                acc.add(day, "calories" if kind == "ActiveCaloriesBurned" else "_total_calories", value)
        elif kind == "Distance":
            value = _field(rec, "distance", "meters")
            if value is not None:
                acc.add(day, "distance_km", value / 1000)
        elif kind == "ExerciseSession":
            if end and end > start:
                acc.add(day, "active_minutes", (end - start).total_seconds() / 60)
        else:
            skipped += 1
    return skipped


def ingest_push(payload: Any, source: str = "phone") -> dict[str, Any]:
    """Readings posted by a phone. Accepts daily totals, a list of them, or Health Connect records."""
    acc = Acc()
    skipped = 0
    items = payload if isinstance(payload, list) else [payload]
    if not items or len(items) > MAX_PUSH_RECORDS:
        raise ToolError(f"Send between 1 and {MAX_PUSH_RECORDS} entries at a time.")
    for item in items:
        if not isinstance(item, dict):
            raise ToolError("Each entry must be a JSON object.")
        if isinstance(item.get("records"), list):
            if len(item["records"]) > MAX_PUSH_RECORDS:
                raise ToolError(f"Send at most {MAX_PUSH_RECORDS} records at a time.")
            skipped += _health_connect(item["records"], acc)
        elif "type" in item or "recordType" in item:
            skipped += _health_connect([item], acc)
        elif isinstance(item.get("metrics"), dict):
            day = _valid_date(item.get("date"))
            if day is None:
                raise ToolError("Each daily entry needs a date such as 2026-12-02.")
            for metric, value in item["metrics"].items():
                if isinstance(value, (int, float)) and not isinstance(value, bool) and metric in METRICS:
                    acc.set(day, str(metric), float(value))
                else:
                    skipped += 1
        else:
            raise ToolError("An entry was neither daily totals ({date, metrics}) nor Health Connect records.")
    acc.finish_sleep()
    counts = put([r for r in acc.rows() if not r[1].startswith("_")], source, "push")
    _mark_sync(source, counts["stored"])
    return {**counts, "skipped": skipped}


# -- manual --------------------------------------------------------------------------------------------

def log(metric: str, value: float, date: str | None = None) -> dict[str, Any]:
    """Record one reading the user gave by hand."""
    if metric not in METRICS:
        raise ToolError(f"'{metric}' is not a health metric. Known ones: {', '.join(METRICS)}.")
    day = _valid_date(date) if date else Date.today().isoformat()
    if day is None:
        raise ToolError("The date must look like 2026-12-02 and not be in the future.")
    unit, low, high = METRICS[metric]
    if not low <= float(value) <= high:
        raise ToolError(f"{value} is outside the plausible range for {metric} ({low:g}–{high:g} {unit}).")
    put([(day, metric, float(value))], "manual", "manual")
    return {"date": day, "metric": metric, "value": float(value), "unit": unit}


def _fitness_log(days: list[Date]) -> dict[str, dict[str, float]]:
    """Steps and sleep from the older fitness log, as a manual source of last resort."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    try:
        from .tools import fitness_tools

        wanted = {d.isoformat() for d in days}
        for point in fitness_tools.week_series("steps"):
            if point["date"] in wanted and point["total"] > 0:
                out[point["date"]]["steps"] = point["total"]
        unit = next((t["unit"] for t in fitness_tools.today_totals() if t["activity"] == "sleep"), "hours")
        scale = 1.0 if "min" in str(unit).lower() else 60.0
        for point in fitness_tools.week_series("sleep"):
            if point["date"] in wanted and point["total"] > 0:
                out[point["date"]]["sleep_minutes"] = point["total"] * scale
    except Exception:  # noqa: BLE001 - the old log is optional
        _log.debug("fitness log not readable", exc_info=True)
    return out


# -- estimates and summary -------------------------------------------------------------------------------

def _clamp(x: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, x))


def estimate_sleep_score(night: dict[str, float]) -> float | None:
    """A rough 0–100 from duration (half the score, 8 h is full marks), efficiency (a quarter) and the share of
    deep plus REM sleep (a quarter, 40 % is full marks). Parts that are unknown are left out and the rest reweighted."""
    minutes = night.get("sleep_minutes")
    if not minutes:
        return None
    parts = [(0.5, min(1.0, minutes / 480))]
    if night.get("sleep_efficiency") is not None:
        parts.append((0.25, _clamp(night["sleep_efficiency"] / 95, 0, 1)))
    if night.get("deep_minutes") is not None and night.get("rem_minutes") is not None:
        parts.append((0.25, min(1.0, (night["deep_minutes"] + night["rem_minutes"]) / minutes / 0.4)))
    return round(100 * sum(w * v for w, v in parts) / sum(w for w, _ in parts), 0)


def estimate_recovery(today: dict[str, float], baseline: dict[str, float]) -> float | None:
    """A rough 0–100: heart-rate variability against the person's own 14-day average (45 %), resting heart rate
    against it (25 %) and last night's sleep against 8 hours (30 %). Needs HRV or resting HR with a baseline."""
    parts: list[tuple[float, float]] = []
    if today.get("hrv_ms") and baseline.get("hrv_ms"):
        parts.append((0.45, 50 + 50 * _clamp((today["hrv_ms"] / baseline["hrv_ms"] - 1) / 0.25)))
    if today.get("resting_hr") and baseline.get("resting_hr"):
        parts.append((0.25, 50 + 50 * _clamp((baseline["resting_hr"] - today["resting_hr"]) / baseline["resting_hr"] / 0.10)))
    if not parts:
        return None
    if today.get("sleep_minutes"):
        parts.append((0.30, min(100.0, today["sleep_minutes"] / 480 * 100)))
    return round(sum(w * v for w, v in parts) / sum(w for w, _ in parts), 0)


def _sources_status() -> list[dict[str, Any]]:
    with _lock:
        synced = {r["source"]: r for r in _db().execute("SELECT * FROM sync").fetchall()}
        kinds = {r["kind"]: r["n"] for r in _db().execute("SELECT kind, COUNT(*) AS n FROM readings GROUP BY kind").fetchall()}

    def stamp(name: str) -> str | None:
        row = synced.get(name)
        return datetime.fromtimestamp(row["at"]).isoformat(timespec="minutes") if row else None

    out = [{"id": c.id, "label": c.label, "kind": "live", "connected": c.configured(), "verified": c.verified,
            "needs": c.needs, "last_sync": stamp(c.id), "error": synced[c.id]["error"] if c.id in synced else ""}
           for c in CONNECTORS]
    imports = [name for name in synced if name.startswith("import:")]
    out.append({"id": "phone", "label": "Phone push (Galaxy Watch, Pixel Watch, Wear OS via Health Connect)", "kind": "push",
                "connected": bool(kinds.get("push")), "verified": True, "last_sync": stamp("phone"), "error": "",
                "needs": "An automation app on the phone that posts Health Connect data to Jarvis. Ask Jarvis "
                         "'how do I connect my watch' for the steps."})
    out.append({"id": "import", "label": "File import (Samsung Health, Apple Health, Fitbit, Garmin, Google Fit, Zepp / Mi, "
                                          "Whoop, Strava, Oura, CSV)",
                "kind": "import", "connected": bool(kinds.get("import")), "verified": True, "error": "",
                "last_sync": max((stamp(n) for n in imports), default=None),
                "needs": "Export your data from the watch's phone app, then say 'import my health data from <folder or zip>'."})
    for ident, label, kind, proof, needs, note in DEVICE_ROUTES:
        row = {"id": ident, "label": label, "kind": kind, "connected": bool(proof) and proof in synced, "verified": True,
               "needs": needs, "last_sync": stamp(proof) if proof else None, "error": ""}
        if note:
            row["region_note"] = note
        out.append(row)
    for row in out:
        if row["id"] == "ultrahuman":
            row["region_note"] = "made in India"
    out.append({"id": "manual", "label": "Told to Jarvis", "kind": "manual", "connected": True, "verified": True,
                "needs": "", "last_sync": stamp("manual"), "error": ""})
    order = {"live": 0, "push": 1, "import": 2, "manual": 3}
    # In use first; then by how direct the route is. The sort is stable, so each group keeps the order above.
    out.sort(key=lambda s: (s["kind"] == "manual", not s["connected"] and s["kind"] != "manual", order[s["kind"]]))
    return out


_GUIDE_WORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("galaxy", "samsung"), "galaxy_watch"), (("noise", "boat", "fire-boltt", "fire boltt", "fireboltt", "titan", "fastrack",
                                               "realme", "oneplus", "wear os", "health connect"), "healthconnect_watches"),
    (("garmin", "fenix", "forerunner", "venu"), "garmin"), (("amazfit", "zepp", "mi band", "xiaomi", "mi fitness", "redmi"), "zepp"),
    (("suunto",), "suunto"), (("coros",), "coros"), (("oura",), "oura"), (("fitbit", "pixel"), "fitbit"),
    (("whoop",), "whoop"), (("withings",), "withings"), (("ultrahuman",), "ultrahuman"), (("polar",), "polar"),
    (("strava",), "strava"), (("google fit", "googlefit"), "googlefit"), (("apple", "iphone"), "apple"),
    (("huawei", "honor"), "huawei"),
)
_EXTRA_GUIDES = {
    "apple": ("Apple Watch", "On the iPhone open Health → your picture → Export All Health Data, copy export.zip to "
              "this computer and import it. There is no live sync from Windows."),
    "huawei": ("Huawei / Honor", "Huawei Health's export format is not documented well enough to read reliably. Share "
               "Huawei Health with Health Connect and use the phone push route: " + _PUSH_STEPS),
}


def sources_help(device: str = "") -> str:
    """Step-by-step instructions for connecting one brand of wearable, or a short list of every route."""
    rows = {s["id"]: s for s in _sources_status()}
    wanted = device.strip().lower()
    if wanted:
        for words, ident in _GUIDE_WORDS:
            if any(w in wanted for w in words):
                if ident in _EXTRA_GUIDES:
                    label, text = _EXTRA_GUIDES[ident]
                    return f"{label}: {text}"
                row = rows[ident]
                state = " (already providing data)" if row["connected"] else ""
                unsure = "" if row["verified"] else " This connector was written from the vendor's documentation and has not been confirmed against a live account."
                return f"{row['label']}{state}: {row['needs']}{unsure}"
        return (f"There is no specific route for '{device.strip()[:60]}'. If its phone app can share with Health Connect "
                f"(Android) use the phone push route: {_PUSH_STEPS} If it can export a CSV with a date column, import that. "
                "On an iPhone, export Apple Health and import export.zip.")
    lines = [f"- {s['label']} [{s['kind']}]: {s['needs']}" for s in rows.values() if s["id"] != "manual"]
    lines += [f"- {label}: {text}" for label, text in _EXTRA_GUIDES.values()]
    return "\n".join(lines)


def summary(days: int = 7) -> dict[str, Any]:
    """Everything the Health card shows. Only metrics that some source actually reported are present."""
    days = max(1, min(int(days), 90))
    today = Date.today()
    span = [today - timedelta(days=n) for n in range(days - 1, -1, -1)]
    table = daily(today - timedelta(days=max(days, 15)), today)
    legacy = _fitness_log(span)

    def flat(day: Date) -> dict[str, float]:
        values = {m: e["value"] for m, e in table.get(day.isoformat(), {}).items()}
        for metric, value in legacy.get(day.isoformat(), {}).items():
            values.setdefault(metric, value)
        return values

    before = [flat(today - timedelta(days=n)) for n in range(1, 15)]
    baseline = {}
    for metric in ("hrv_ms", "resting_hr", "sleep_minutes", "steps"):
        seen = [d[metric] for d in before if metric in d]
        if len(seen) >= 3:
            baseline[metric] = round(statistics.fmean(seen), 1)

    def detailed(day: Date) -> dict[str, dict[str, Any]]:
        entries = table.get(day.isoformat(), {})
        out = {m: {"value": e["value"], "unit": METRICS[m][0], "source": e["source"], "estimated": False}
               for m, e in entries.items()}
        for metric, value in legacy.get(day.isoformat(), {}).items():
            out.setdefault(metric, {"value": value, "unit": METRICS[metric][0], "source": "manual", "estimated": False})
        values = {m: e["value"] for m, e in out.items()}
        if "sleep_score" not in out and (score := estimate_sleep_score(values)) is not None:
            out["sleep_score"] = {"value": score, "unit": "/100", "source": "estimate", "estimated": True}
        if "recovery" not in out and (rec := estimate_recovery(values, baseline)) is not None:
            out["recovery"] = {"value": rec, "unit": "/100", "source": "estimate", "estimated": True}
        return out

    now = detailed(today)
    night_day = next((d for d in reversed(span) if "sleep_minutes" in flat(d)), None)
    last_night: dict[str, Any] = {}
    if night_day is not None:
        night = detailed(night_day)
        last_night = {"date": night_day.isoformat(), **{m: night[m] for m in SLEEP_METRICS if m in night}}
        for extra in ("resting_hr", "hrv_ms", "recovery"):
            if extra in night:
                last_night[extra] = night[extra]
    week = []
    for day in span:
        values = detailed(day)
        week.append({"date": day.isoformat(), **{m: e["value"] for m, e in values.items()},
                     "estimated": sorted(m for m, e in values.items() if e["estimated"])})
    sources = _sources_status()
    stamps = [s["last_sync"] for s in sources if s["last_sync"] and s["kind"] != "manual"]
    return {"connected": [s["id"] for s in sources if s["connected"] and s["id"] != "manual"],
            "last_sync": max(stamps) if stamps else None, "today": now, "last_night": last_night, "week": week,
            "baseline": baseline, "sources": sources}


def trend(metric: str, days: int = 14) -> dict[str, Any]:
    if metric not in METRICS:
        raise ToolError(f"'{metric}' is not a health metric. Known ones: {', '.join(METRICS)}.")
    days = max(2, min(int(days), 90))
    today = Date.today()
    table = daily(today - timedelta(days=days - 1), today)
    points = [{"date": (today - timedelta(days=n)).isoformat(),
               "value": table.get((today - timedelta(days=n)).isoformat(), {}).get(metric, {}).get("value")}
              for n in range(days - 1, -1, -1)]
    known = [p["value"] for p in points if p["value"] is not None]
    if not known:
        return {"metric": metric, "unit": METRICS[metric][0], "days": days, "points": points, "readings": 0,
                "note": "No source has reported this metric in that period."}
    half = max(1, len(known) // 2)
    early, late = statistics.fmean(known[:half]), statistics.fmean(known[-half:])
    change = (late - early) / early * 100 if early else 0.0
    return {"metric": metric, "unit": METRICS[metric][0], "days": days, "readings": len(known),
            "min": min(known), "max": max(known), "average": round(statistics.fmean(known), 1),
            "latest": known[-1], "change_percent": round(change, 1),
            "direction": "steady" if abs(change) < 3 or len(known) < 4 else "rising" if change > 0 else "falling",
            "points": points}

