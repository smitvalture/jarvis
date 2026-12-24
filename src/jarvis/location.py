"""Where the user is: a place they set in Settings, otherwise IP geolocation (no API key needed).

Looking a place up over the network can take several seconds, so nothing on the request path waits for it:
`cached_display()` answers from memory or from the copy saved on disk and refreshes in the background.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from .config import DATA_DIR

log = logging.getLogger(__name__)

_cache: dict[str, Any] = {}
_lock = threading.Lock()
_refreshing = threading.Event()
_CACHE_TTL = 3600
_RETRY_AFTER_FAILURE = 300  # a failed lookup is not repeated on every request
_FILE = DATA_DIR / "location.json"


def _fetch() -> dict[str, str]:
    import httpx

    for url in (
        "https://ipapi.co/json/",
        "http://ip-api.com/json/?fields=city,regionName,country,lat,lon,timezone",
    ):
        try:
            with httpx.Client(timeout=5) as c:
                r = c.get(url)
                r.raise_for_status()
                data = r.json()
                city = data.get("city") or ""
                region = data.get("region") or data.get("regionName") or ""
                country = data.get("country_name") or data.get("country") or ""
                lat = data.get("latitude") or data.get("lat") or ""
                lon = data.get("longitude") or data.get("lon") or ""
                tz = data.get("timezone") or ""
                if city:
                    return {
                        "city": city,
                        "region": region,
                        "country": country,
                        "lat": str(lat),
                        "lon": str(lon),
                        "timezone": tz,
                        "display": ", ".join(p for p in (city, region, country) if p),
                        "source": "ip",
                    }
        except Exception:
            log.debug("location fetch from %s failed", url, exc_info=True)
    return {}


def _load_disk() -> dict[str, str]:
    try:
        data = json.loads(_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) and data.get("city") else {}
    except (OSError, ValueError):
        return {}


def _save_disk(loc: dict[str, str]) -> None:
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        _FILE.write_text(json.dumps(loc, ensure_ascii=False), "utf-8")
    except OSError:
        log.debug("could not save the location", exc_info=True)


def set_override(place: dict[str, Any] | None) -> None:
    """A place chosen in Settings ({"city", "lat", "lon", ...}) wins over IP geolocation. None clears it."""
    with _lock:
        if place and place.get("city"):
            parts = (place.get("city"), place.get("region"), place.get("country"))
            _cache["override"] = {
                "city": str(place["city"]), "region": str(place.get("region") or ""),
                "country": str(place.get("country") or ""), "lat": str(place.get("lat", "")),
                "lon": str(place.get("lon", "")), "timezone": str(place.get("timezone") or ""),
                "display": ", ".join(str(p) for p in parts if p), "source": "settings",
            }
        else:
            _cache.pop("override", None)


def _refresh() -> dict[str, str]:
    result = _fetch()
    with _lock:
        _cache["tried"] = time.time()
        if result:
            _cache["loc"], _cache["ts"] = result, time.time()
    if result:
        _save_disk(result)
    return result


def _refresh_in_background() -> None:
    if _refreshing.is_set():
        return
    _refreshing.set()

    def work() -> None:
        try:
            _refresh()
        finally:
            _refreshing.clear()

    threading.Thread(target=work, name="jarvis-location", daemon=True).start()


def _known() -> tuple[dict[str, str], bool]:
    """(best known place, whether it is fresh). Never touches the network."""
    with _lock:
        if _cache.get("override"):
            return _cache["override"], True
        loc, ts, tried = _cache.get("loc"), float(_cache.get("ts", 0)), float(_cache.get("tried", 0))
        if not loc:
            loc = _load_disk()  # yesterday's city is a better answer than a ten-second wait
            if loc:
                _cache["loc"] = loc
        now = time.time()
        fresh = bool(loc) and now - ts < _CACHE_TTL
        recently_failed = now - tried < _RETRY_AFTER_FAILURE
        return (loc or {}), (fresh or recently_failed)


def get() -> dict[str, str]:
    """The current place. May wait on the network: call from a worker thread, not from the event loop."""
    loc, fresh = _known()
    if fresh:
        return loc
    return _refresh() or loc


def cached() -> dict[str, str]:
    """The best known place right now, without waiting. Starts a refresh when it is stale."""
    loc, fresh = _known()
    if not fresh:
        _refresh_in_background()
    return loc


def city() -> str:
    return get().get("city", "")


def display() -> str:
    return get().get("display", "")


def known_display() -> str:
    """The place as far as it is known. Never asks the network, not even in the background."""
    return _known()[0].get("display", "")


def cached_display() -> str:
    return cached().get("display", "")
