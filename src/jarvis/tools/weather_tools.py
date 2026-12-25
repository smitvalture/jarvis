"""Weather and air quality for a place, from whichever providers are available.

Open-Meteo needs no key and is the default; others (OpenWeather, WeatherAPI.com, Tomorrow.io, Visual Crossing,
MET Norway for the forecast; WAQI, CPCB, OpenAQ, IQAir, AirNow for measured air quality) are used when their
key is stored. See `weather_providers`. Air quality is given on the Indian, US and European scales, led by the
one used where the place is.

One report holds current conditions, the next 24 hours, seven days, air quality (US and European AQI with
each pollutant) and plain-language advisories derived from those numbers. The HUD's weather panel and the
`weather_get` tool both read the same report; it is kept for ten minutes so a repeat costs nothing.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any

from pydantic import Field

from .. import weather_providers as wp
from ..policy import Tier
from .registry import Args, ToolError, tool

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
CACHE_S = 600
_cache: dict[tuple[float, float, str], tuple[float, dict[str, Any]]] = {}

_WMO_CODES: dict[int, str] = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Slight snowfall", 73: "Moderate snowfall", 75: "Heavy snowfall",
    77: "Snow grains",
    80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with slight hail", 99: "Thunderstorm with heavy hail",
}

# US EPA bands: (upper bound, category, what it means for a person).
_US_AQI_BANDS: tuple[tuple[int, str, str], ...] = (
    (50, "Good", "Air quality is good. No precautions needed."),
    (100, "Moderate", "Acceptable. Unusually sensitive people should consider shorter outdoor exertion."),
    (150, "Unhealthy for sensitive groups",
     "Children, older adults and people with heart or lung conditions should limit prolonged outdoor exertion."),
    (200, "Unhealthy", "Everyone should limit prolonged outdoor exertion; sensitive groups should stay indoors."),
    (300, "Very unhealthy", "Avoid outdoor exertion. Keep windows closed; a well-fitted N95 mask helps outdoors."),
    (10_000, "Hazardous", "Stay indoors with windows closed and run an air purifier if you have one."),
)
_EU_AQI_BANDS: tuple[tuple[int, str], ...] = (
    (20, "Good"), (40, "Fair"), (60, "Moderate"), (80, "Poor"), (100, "Very poor"), (10_000, "Extremely poor"))
_UV_BANDS: tuple[tuple[float, str], ...] = ((3, "Low"), (6, "Moderate"), (8, "High"), (11, "Very high"), (99, "Extreme"))
_COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
_POLLUTANTS = (("pm2_5", "PM2.5"), ("pm10", "PM10"), ("nitrogen_dioxide", "NO₂"), ("ozone", "O₃"),
               ("sulphur_dioxide", "SO₂"), ("carbon_monoxide", "CO"))


def describe_code(code: int | None) -> str:
    if code is None:
        return "Unknown"
    return _WMO_CODES.get(int(code), f"WMO code {code}")


def compass(degrees: float | None) -> str:
    if degrees is None:
        return ""
    return _COMPASS[int((float(degrees) % 360) / 22.5 + 0.5) % 16]


def us_aqi_band(aqi: float | None) -> tuple[str, str]:
    if aqi is None:
        return "Unknown", ""
    for upper, category, advice in _US_AQI_BANDS:
        if aqi <= upper:
            return category, advice
    return "Hazardous", _US_AQI_BANDS[-1][2]


def eu_aqi_band(aqi: float | None) -> str:
    if aqi is None:
        return "Unknown"
    return next(label for upper, label in _EU_AQI_BANDS if aqi <= upper)


def uv_band(uv: float | None) -> str:
    if uv is None:
        return "Unknown"
    return next(label for upper, label in _UV_BANDS if uv < upper)


def _at(series: dict[str, Any], key: str, index: int) -> Any:
    values = series.get(key) or []
    return values[index] if 0 <= index < len(values) else None


def _hour_index(times: list[str], now_iso: str) -> int:
    """Index of the forecast hour that contains `now_iso` (both local, ISO-8601 without zone)."""
    hour = now_iso[:13]
    for i, stamp in enumerate(times):
        if stamp[:13] == hour:
            return i
    return 0


def advisories(report: dict[str, Any]) -> list[dict[str, str]]:
    """Plain-language notes drawn from the numbers. Each has a level: info, caution or warning."""
    notes: list[dict[str, str]] = []
    cur, air, units = report["current"], report.get("air") or {}, report["units"]
    metric = units["temperature"] == "°C"
    for alert in report.get("alerts") or []:
        notes.append({"level": "warning", "title": alert["title"],
                      "text": alert.get("description") or f"Official warning from {alert.get('source') or 'the weather service'}."})
    aqi = air.get("us_aqi")
    lead = air.get("primary") or {}
    if lead.get("id") == "in" and lead.get("value") is not None:
        if lead["value"] > 200:
            notes.append({"level": "warning" if lead["value"] > 300 else "caution",
                          "title": f"Air quality: {lead['category']}", "text": lead["advice"]})
    elif lead.get("id") == "eu" and lead.get("value") is not None:
        if lead["value"] > 60:
            notes.append({"level": "warning" if lead["value"] > 80 else "caution",
                          "title": f"Air quality: {lead['category']}", "text": air.get("advice") or ""})
    elif aqi is not None and aqi > 100:
        notes.append({"level": "warning" if aqi > 150 else "caution", "title": f"Air quality: {air['category']}",
                      "text": air["advice"]})
    uv = (report["daily"][0].get("uv_max") if report["daily"] else None) or cur.get("uv_index")
    if uv is not None and uv >= 8:
        notes.append({"level": "caution", "title": f"UV index {uv:.0f} ({uv_band(uv)})",
                      "text": "Use sunscreen and cover up between late morning and mid-afternoon."})
    feels = cur.get("feels_like")
    if feels is not None:
        hot, cold = (38, 0) if metric else (100, 32)
        if feels >= hot:
            notes.append({"level": "warning", "title": "Heat", "text": "It feels very hot. Drink water and avoid "
                          "hard exertion outdoors in the afternoon."})
        elif feels <= cold:
            notes.append({"level": "caution", "title": "Cold", "text": "At or below freezing. Dress in layers "
                          "and watch for ice."})
    wet = [h for h in report["hourly"][:12] if (h.get("precip_chance") or 0) >= 60]
    if wet:
        first = wet[0]
        notes.append({"level": "info", "title": "Rain likely",
                      "text": f"{first['precip_chance']}% chance around {first['time'][11:16]}. Take an umbrella."})
    gust = cur.get("wind_gusts")
    if gust is not None and gust >= (60 if metric else 37):
        notes.append({"level": "caution", "title": "Strong gusts",
                      "text": f"Gusts up to {gust:.0f} {units['wind']}. Secure loose items outdoors."})
    if any((d.get("code") or 0) >= 95 for d in report["daily"][:1]) or (cur.get("code") or 0) >= 95:
        notes.append({"level": "warning", "title": "Thunderstorms", "text": "Thunderstorms are forecast today. "
                      "Stay indoors while lightning is close."})
    vis = cur.get("visibility_km")
    if vis is not None and vis < 1:
        notes.append({"level": "caution", "title": "Low visibility",
                      "text": f"Visibility is about {vis * 1000:.0f} m. Allow extra time if you drive."})
    return notes


def summarise(report: dict[str, Any]) -> str:
    """Two or three sentences fit to be spoken."""
    cur, units, air = report["current"], report["units"], report.get("air") or {}
    t = units["temperature"]
    parts = [f"{cur['condition']} in {report['place']['name']}, {cur['temperature']:.0f}{t}, "
             f"feels like {cur['feels_like']:.0f}{t}."]
    if report["daily"]:
        today = report["daily"][0]
        line = f"Today {today['low']:.0f} to {today['high']:.0f}{t}"
        if today.get("precip_chance") is not None:
            line += f" with a {today['precip_chance']:.0f}% chance of rain"
        parts.append(line + ".")
    if cur["humidity"] is not None:
        parts.append(f"Humidity {cur['humidity']:.0f}%.")
    if cur["wind_speed"] is not None:
        parts.append(f"Wind {cur['wind_speed']:.0f} {units['wind']} {cur['wind_compass'] or ''}".strip() + ".")
    lead = air.get("primary") or {}
    if lead.get("id") in ("in", "eu") and lead.get("value") is not None:
        scale = "Indian" if lead["id"] == "in" else "European"
        main = lead.get("dominant") or air.get("dominant")
        parts.append(f"Air quality index {lead['value']:.0f} on the {scale} scale, {lead['category'].lower()}"
                     + (f", mainly {main}." if main else "."))
    elif air.get("us_aqi") is not None:
        parts.append(f"Air quality index {air['us_aqi']:.0f}, {air['category'].lower()}"
                     + (f", mainly {air['dominant']}." if air.get("dominant") else "."))
    return " ".join(parts)


def spoken(report: dict[str, Any]) -> str:
    """The same the way somebody would tell you. The card has the rest."""
    cur, air = report["current"], report.get("air") or {}
    text = f"{cur['condition']} in {report['place']['name'].split(',')[0]}, {cur['temperature']:.0f}{report['units']['temperature']}"
    text += f", but it feels like {cur['feels_like']:.0f}." if abs(cur["feels_like"] - cur["temperature"]) >= 2 else "."
    # What is still to come today: rain that is over needs no umbrella
    left = [h for h in report["hourly"] if h["time"][:10] == str(cur["time"])[:10]] or report["daily"][:1]
    rain = max((h["precip_chance"] for h in left if h.get("precip_chance") is not None), default=None)
    codes = [h.get("code") or 0 for h in left]
    snow = any(c in (71, 73, 75, 77, 85, 86) for c in codes)
    if (cur["code"] or 0) >= 51:  # it rains or snows now, and that has just been said
        pass
    elif rain is not None and rain >= 50 and not snow:
        text += f" Take an umbrella, the chance of rain is {rain:.0f}%."
    elif rain is not None and rain <= 20 and max(codes) < 51:
        text += " It should stay dry today."
    return f"{text} {spoken_air(air)}".strip()


def spoken_air(air: dict[str, Any], index: bool = False) -> str:
    lead = air.get("primary") or {}
    category = lead.get("category") or air.get("category") or ""
    if category.lower() in ("", "unknown"):
        return ""
    value = lead.get("value") if lead.get("value") is not None else air.get("us_aqi")
    if not index or value is None:
        return f"Air quality is {category.lower()}."
    main = lead.get("dominant") or air.get("dominant")
    return f"Air quality is {category.lower()}, the index is {value:.0f}" + (f", mostly {main}." if main else ".")


def build_report(place: dict[str, Any], units: str, forecast: dict[str, Any],
                 air: dict[str, Any] | None, *, alerts: list[dict[str, Any]] | None = None,
                 providers: dict[str, Any] | None = None) -> dict[str, Any]:
    """Shape a forecast and an air-quality answer into one report (pure: no network, so it is unit-tested directly).

    Both arrive in the Open-Meteo shapes, whichever provider they came from. `alerts` are official warnings and
    `providers` records who answered.
    """
    imperial = units == "imperial"
    unit_labels = {"temperature": "°F" if imperial else "°C", "wind": "mph" if imperial else "km/h",
                   "precipitation": "in" if imperial else "mm", "pressure": "hPa", "visibility": "km"}
    cur, hourly, daily = forecast.get("current") or {}, forecast.get("hourly") or {}, forecast.get("daily") or {}
    now_iso = str(cur.get("time") or datetime.now().isoformat(timespec="minutes"))
    hour_times: list[str] = list(hourly.get("time") or [])
    hi = _hour_index(hour_times, now_iso)
    visibility = _at(hourly, "visibility", hi)

    current = {
        "time": now_iso,
        "is_day": bool(cur.get("is_day", 1)),
        "code": cur.get("weather_code"),
        "condition": describe_code(cur.get("weather_code")),
        "temperature": cur.get("temperature_2m"),
        "feels_like": cur.get("apparent_temperature") if cur.get("apparent_temperature") is not None else cur.get("temperature_2m"),
        "humidity": cur.get("relative_humidity_2m"),
        "dew_point": _at(hourly, "dew_point_2m", hi),
        "pressure": cur.get("pressure_msl"),
        "cloud_cover": cur.get("cloud_cover"),
        "visibility_km": round(visibility / 1000, 1) if visibility is not None else None,
        "precipitation": cur.get("precipitation"),
        "wind_speed": cur.get("wind_speed_10m"),
        "wind_direction": cur.get("wind_direction_10m"),
        "wind_compass": compass(cur.get("wind_direction_10m")),
        "wind_gusts": cur.get("wind_gusts_10m"),
        "uv_index": _at(hourly, "uv_index", hi),
    }
    current["uv_category"] = uv_band(current["uv_index"])

    hours = []
    for i in range(hi, min(hi + 24, len(hour_times))):
        hours.append({
            "time": hour_times[i], "temperature": _at(hourly, "temperature_2m", i),
            "feels_like": _at(hourly, "apparent_temperature", i),
            "precip_chance": _at(hourly, "precipitation_probability", i),
            "precipitation": _at(hourly, "precipitation", i), "code": _at(hourly, "weather_code", i),
            "condition": describe_code(_at(hourly, "weather_code", i)),
            "wind_speed": _at(hourly, "wind_speed_10m", i), "uv_index": _at(hourly, "uv_index", i),
        })

    # Midnight to midnight for today, for the whole-day charts (temperature, rain, feels-like, humidity, UV, AQI).
    today = now_iso[:10]
    air_hourly = (air or {}).get("hourly") or {}
    air_by_time = {stamp: i for i, stamp in enumerate(air_hourly.get("time") or [])}
    whole_day = []
    for i, stamp in enumerate(hour_times):
        if stamp[:10] != today:
            continue
        ai = air_by_time.get(stamp, -1)
        whole_day.append({
            "time": stamp, "temperature": _at(hourly, "temperature_2m", i),
            "feels_like": _at(hourly, "apparent_temperature", i),
            "humidity": _at(hourly, "relative_humidity_2m", i),
            "precip_chance": _at(hourly, "precipitation_probability", i),
            "uv_index": _at(hourly, "uv_index", i), "us_aqi": _at(air_hourly, "us_aqi", ai),
            "pm2_5": _at(air_hourly, "pm2_5", ai),
        })

    days = []
    for i, date in enumerate(daily.get("time") or []):
        daylight = _at(daily, "daylight_duration", i)
        days.append({
            "date": date, "code": _at(daily, "weather_code", i),
            "condition": describe_code(_at(daily, "weather_code", i)),
            "high": _at(daily, "temperature_2m_max", i), "low": _at(daily, "temperature_2m_min", i),
            "feels_high": _at(daily, "apparent_temperature_max", i),
            "feels_low": _at(daily, "apparent_temperature_min", i),
            "precip_chance": _at(daily, "precipitation_probability_max", i),
            "precip_sum": _at(daily, "precipitation_sum", i),
            "sunrise": _at(daily, "sunrise", i), "sunset": _at(daily, "sunset", i),
            "daylight_hours": round(daylight / 3600, 1) if daylight is not None else None,
            "uv_max": _at(daily, "uv_index_max", i), "wind_max": _at(daily, "wind_speed_10m_max", i),
            "gust_max": _at(daily, "wind_gusts_10m_max", i),
            "wind_compass": compass(_at(daily, "wind_direction_10m_dominant", i)),
        })

    report: dict[str, Any] = {
        "place": place, "units": unit_labels, "current": current, "hourly": hours, "today": whole_day,
        "daily": days,
        "air": _air_block(air, now_iso, str(place.get("country_code") or "")) if air else None,
        "alerts": list(alerts or []),
        "providers": providers or {"forecast": "open-meteo", "air": "open-meteo-air" if air else None, "alerts": None},
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "Open-Meteo (weather: national weather services; air quality: CAMS model, not a local sensor)",
    }
    if providers:
        report["source"] = wp.source_text(str(providers.get("forecast") or ""), air)
    report["advisories"] = advisories(report)
    report["summary"], report["spoken"] = summarise(report), spoken(report)
    # Short strings for the model and for callers that predate the detailed report.
    t = unit_labels["temperature"]
    report["location"] = place["name"]
    current["text"] = {"temperature": f"{current['temperature']}{t}", "feels_like": f"{current['feels_like']}{t}",
                       "humidity": f"{current['humidity']}%",
                       "wind": f"{current['wind_speed']} {unit_labels['wind']} {current['wind_compass']}".strip()}
    return report


_IN_LABELS = {"pm2_5": "PM2.5", "pm10": "PM10", "no2": "NO₂", "o3": "O₃", "so2": "SO₂", "co": "CO",
              "nh3": "NH₃", "pb": "Pb"}
_OM_TO_ID = {field: pollutant for pollutant, field in wp.OM_FIELD.items()}


def _scales(air: dict[str, Any], now_iso: str, country: str, us: float | None, us_category: str,
            us_advice: str) -> dict[str, Any]:
    """The Indian, US and European readings, and which of them leads for this country."""
    cur = air.get("current") or {}
    derived = bool(air.get("_derived"))
    averages, approximated = wp.in_averages(air, now_iso)
    india, india_main, india_subs = wp.in_aqi(averages)
    scales: list[dict[str, Any]] = []
    if india is not None:
        category, statement = wp.in_band(india)
        scales.append({"id": "in", "label": "India NAQI", "value": india, "category": category, "advice": statement,
                       "dominant": _IN_LABELS.get(india_main, ""),
                       "estimated": approximated or derived or not wp.in_reportable(india_subs)})
    if us is not None:
        scales.append({"id": "us", "label": "US AQI", "value": us, "category": us_category, "advice": us_advice,
                       "dominant": "", "estimated": False})
    eu = cur.get("european_aqi")
    if eu is not None:
        scales.append({"id": "eu", "label": "European AQI", "value": eu, "category": eu_aqi_band(eu),
                       "advice": us_advice, "dominant": "", "estimated": derived})
    wanted = wp.primary_scale(country)
    lead = next((s for s in scales if s["id"] == wanted), None) or next((s for s in scales if s["id"] == "us"), None)
    return {"scales": [{k: s[k] for k in ("id", "label", "value", "category", "estimated")} for s in scales],
            "primary_scale": lead["id"] if lead else "us", "primary": lead, "in_sub_indices": india_subs}


def _air_block(air: dict[str, Any], now_iso: str, country: str = "") -> dict[str, Any] | None:
    cur, hourly = air.get("current") or {}, air.get("hourly") or {}
    us = cur.get("us_aqi")
    if us is None and cur.get("european_aqi") is None:
        return None
    category, advice = us_aqi_band(us)
    # The pollutant with the highest sub-index is the one driving the overall number.
    subs = {label: cur.get(f"us_aqi_{key}") for key, label in _POLLUTANTS}
    ranked = sorted(((v, k) for k, v in subs.items() if v is not None), reverse=True)
    units = air.get("current_units") or {}
    scales = _scales(air, now_iso, country, us, category, advice)
    india_subs = scales.pop("in_sub_indices")
    pollutants = [{"key": key, "label": label, "value": cur.get(key), "unit": units.get(key, "μg/m³"),
                   "us_aqi": subs.get(label), "in_aqi": india_subs.get(_OM_TO_ID.get(key, ""))}
                  for key, label in _POLLUTANTS if cur.get(key) is not None]
    if cur.get("ammonia") is not None:
        pollutants.append({"key": "ammonia", "label": "NH₃", "value": cur["ammonia"],
                           "unit": units.get("ammonia", "μg/m³"), "us_aqi": None, "in_aqi": india_subs.get("nh3")})
    source = air.get("_source") or {"provider": "open-meteo-air", "kind": "model", "station": "",
                                    "distance_km": None, "observed_at": str(cur.get("time") or "")}
    times: list[str] = list(hourly.get("time") or [])
    hi = _hour_index(times, now_iso)
    trend = [{"time": times[i], "us_aqi": _at(hourly, "us_aqi", i), "pm2_5": _at(hourly, "pm2_5", i)}
             for i in range(hi, min(hi + 24, len(times)))]
    known = [p["us_aqi"] for p in trend if p["us_aqi"] is not None]
    return {
        "us_aqi": us, "category": category, "advice": advice,
        "european_aqi": cur.get("european_aqi"), "european_category": eu_aqi_band(cur.get("european_aqi")),
        "dominant": ranked[0][1] if ranked else "", "pollutants": pollutants, "dust": cur.get("dust"),
        "next_24h": trend, "peak_24h": max(known) if known else None, "low_24h": min(known) if known else None,
        **scales, "source": source,
    }


async def _geocode(client: Any, name: str) -> dict[str, Any]:
    r = await client.get(GEOCODE_URL, params={"name": name, "count": 1, "language": "en"})
    r.raise_for_status()
    results = r.json().get("results")
    if not results:
        raise ToolError(f"Location not found: {name}")
    hit = results[0]
    label = ", ".join(str(p) for p in (hit.get("name"), hit.get("admin1"), hit.get("country")) if p)
    return {"name": label, "lat": hit["latitude"], "lon": hit["longitude"], "timezone": hit.get("timezone", ""),
            "source": "search", "city": str(hit.get("name") or ""),
            "country_code": wp.country_code(hit.get("country_code") or hit.get("country"))}


async def _own_place() -> dict[str, Any] | None:
    from .. import location

    loc = await asyncio.to_thread(location.get)
    if not loc or not loc.get("city"):
        return None
    code = wp.country_code(loc.get("country_code") or loc.get("country"))
    try:
        return {"name": loc.get("display") or loc["city"], "lat": float(loc["lat"]), "lon": float(loc["lon"]),
                "timezone": loc.get("timezone", ""), "source": loc.get("source", "ip"), "city": loc["city"],
                "country_code": code}
    except (KeyError, ValueError):
        return {"name": loc["city"], "lat": None, "lon": None, "timezone": "", "source": "ip", "city": loc["city"],
                "country_code": code}


async def fetch_report(location_name: str = "", units: str = "metric", *, fresh: bool = False,
                       order: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """The full report for a named place, or for where the user is when no name is given.

    `order` may name provider ids to try first: {"forecast": [...], "air": [...]}. Without it the order follows
    the place's country, and keyless providers are always available as the fallback.
    """
    import httpx

    place = None if location_name else await _own_place()
    if place is None or place.get("lat") is None:
        name = location_name or (place or {}).get("name", "")
        if not name:
            raise ToolError("Could not work out where you are. Name a city, or set your location in Settings.")
        own = place or {}
        try:
            async with httpx.AsyncClient(timeout=10, transport=wp._TRANSPORT) as client:
                place = await _geocode(client, name)
        except httpx.HTTPError as exc:
            raise ToolError(f"The place could not be looked up ({type(exc).__name__}).") from exc
        if not location_name and own.get("country_code") and not place.get("country_code"):
            place["country_code"] = own["country_code"]
    key = (round(float(place["lat"]), 2), round(float(place["lon"]), 2), units)
    cached = _cache.get(key)
    if cached and not fresh and not order and time.monotonic() - cached[0] < CACHE_S:
        return cached[1]
    order = order or {}
    # Air quality is a separate service: the forecast is still worth showing when it is down.
    (forecast, forecast_id), (air, air_id) = await asyncio.gather(
        wp.fetch_forecast(place, units, order.get("forecast")), wp.fetch_air(place, order.get("air")))
    alerts, alerts_id = await wp.fetch_alerts(place, list(forecast.pop("alerts", None) or []), forecast_id)
    report = build_report(place, units, forecast, air, alerts=alerts,
                          providers={"forecast": forecast_id, "air": air_id or None, "alerts": alerts_id})
    _cache[key] = (time.monotonic(), report)
    return report


def for_model(report: dict[str, Any], detail: str) -> dict[str, Any]:
    """What the model is given: everything needed to answer, without 48 rows it would only repeat."""
    hourly = report["hourly"][:12:3]  # every third hour for the next twelve
    if detail == "full":
        return {k: v for k, v in report.items() if k != "today"}
    return {"location": report["location"], "summary": report["summary"], "spoken": report["spoken"], "units": report["units"],
            "current": report["current"], "next_hours": hourly, "daily": report["daily"],
            "air_quality": {k: v for k, v in (report.get("air") or {}).items() if k != "next_24h"} or None,
            "advisories": report["advisories"], "source": report["source"]}


class WeatherArgs(Args):
    location: str = Field("", max_length=200, description="City name, e.g. 'New York' or 'London'. Leave empty to use the user's own location.")
    units: str = Field("metric", pattern="^(metric|imperial)$", description="metric (°C, km/h) or imperial (°F, mph)")
    detail: str = Field("standard", pattern="^(standard|full)$",
                        description="standard: current, next hours, 7 days, air quality. full: adds every hour for 24 h.")


@tool("weather_get",
      "Weather now, the next hours and a 7-day forecast, air quality and official warnings, for any city or where the user is.",
      WeatherArgs, Tier.T0, summary=lambda a: f"Weather for {a.location or 'current location'}")
async def weather_get(a: WeatherArgs) -> dict:
    report = await fetch_report(a.location, a.units)
    _publish(report)
    return for_model(report, a.detail)


def _publish(report: dict[str, Any]) -> None:
    """Show the report in the HUD's weather panel as well as answering."""
    try:
        from . import context

        hub = getattr(context, "_hub", None)
        if hub is not None and hasattr(hub, "publish_weather"):
            hub.publish_weather(report)
    except Exception:  # noqa: BLE001 - the panel is a convenience; the answer must not depend on it
        pass


class AirQualityArgs(Args):
    location: str = Field("", max_length=200, description="City name. Leave empty to use the user's own location.")


@tool("air_quality",
      "Air quality for a place on every scale (India NAQI, US AQI, European AQI): the index and category on "
      "each, the main pollutant, each pollutant's level, whether it was measured at a station or modelled, and "
      "the next 24 hours.",
      AirQualityArgs, Tier.T0, summary=lambda a: f"Air quality for {a.location or 'current location'}")
async def air_quality(a: AirQualityArgs) -> dict:
    report = await fetch_report(a.location)
    _publish(report)
    air = report.get("air")
    if not air:
        raise ToolError("No air-quality reading is available for that place right now.")
    return {"location": report["location"], **{k: v for k, v in air.items() if k != "next_24h"},
            "next_24h_range": [air.get("low_24h"), air.get("peak_24h")], "spoken": spoken_air(air, index=True)}


class WeatherProvidersArgs(Args):
    pass


@tool("weather_providers",
      "Which weather, air-quality and weather-alert services Jarvis can use, which are connected, and the name "
      "to store each key under in Settings → Keys. Never ask for a key in chat.",
      WeatherProvidersArgs, Tier.T0, summary=lambda a: "Weather providers")
async def weather_providers(a: WeatherProvidersArgs) -> dict:
    rows = wp.status()
    return {"providers": rows, "connected": [r["id"] for r in rows if r["configured"]],
            "how_to_add": "Open Settings → Keys and store the key under the provider's key_name. "
                          "Providers without a key_name need nothing."}
