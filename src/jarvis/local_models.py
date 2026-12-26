"""The models that run on this computer: which ones there are, which suit it, and getting or deleting them with Ollama.

Ollama has no official list of its library that a program can read, so the models worth offering are listed here (sizes
from ollama.com, December 2026). Any other name from there works too.
"""

from __future__ import annotations

import json
import platform
import re
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2 as httpx
import psutil

from . import host, telemetry
from .config import PROVIDER_BY_ID
from .providers import ollama_native
from .providers.base import ProviderError

DOWNLOAD_PAGE = "https://ollama.com/download"
WORK_GB = 0.9  # what a model needs on top of its own size while it works; measured with qwen3.5:4b: 4.2 GB in all
SPARE_GB = 3.0  # stays free on the disk

# name, title, maker, GB to download (Windows, Mac: Ollama picks another build there), what it is good for
CATALOGUE: tuple[tuple[str, str, str, float, float, str], ...] = (
    ("bonsai-2:4b", "Bonsai 2 4B", "PrismML", 1.6, 1.6, "Tiny. For computers with little memory."),
    ("qwen3.5:2b", "Qwen 3.5 2B", "Alibaba", 2.7, 3.1, "Small and quick. Fine for simple commands."),
    ("ministral-3:3b", "Ministral 3 3B", "Mistral", 3.0, 3.0, "Small, good with European languages."),
    ("bonsai-2:9b", "Bonsai 2 9B", "PrismML", 3.2, 3.2, "A larger model squeezed into little memory."),
    ("qwen3.5:4b", "Qwen 3.5 4B", "Alibaba", 3.4, 4.0, "Quick and dependable with Jarvis's tools."),
    ("lfm2.5:8b", "LFM 2.5 8B", "Liquid AI", 5.2, 5.2, "Built for speed and for using tools."),
    ("ministral-3:8b", "Ministral 3 8B", "Mistral", 6.0, 6.0, "All-round, good with European languages."),
    ("qwen3.5:9b", "Qwen 3.5 9B", "Alibaba", 6.6, 7.6, "Smarter answers and still quick."),
    ("mimo-v2.6:9b", "MiMo 2.6 9B", "Xiaomi", 6.6, 8.7, "A good all-rounder."),
    ("gemma4:e4b", "Gemma 4 E4B", "Google", 6.6, 9.5, "Natural conversation, many languages."),
    ("gemma4:12b", "Gemma 4 12B", "Google", 7.7, 8.0, "Writes well, many languages."),
    ("gpt-oss:20b", "gpt-oss 20B", "OpenAI", 14.0, 14.0, "Strong at thinking things through."),
    ("gemma4:26b", "Gemma 4 26B", "Google", 16.0, 18.0, "Clever, and quick for its size."),
    ("qwen3.8:27b", "Qwen 3.8 27B", "Alibaba", 18.0, 19.0, "Very capable, slower to answer."),
    ("muse-glimmer-1.5:30b", "Muse Glimmer 1.5", "Meta", 19.0, 19.0, "Made for long tasks and code."),
    ("qwen3.5:35b", "Qwen 3.5 35B", "Alibaba", 22.0, 22.0, "The largest of its family, quick for its size."),
    ("qwen4:35b-a3b", "Qwen 4 35B", "Alibaba", 37.0, 37.0, "The newest. For computers with a lot of memory."),
)
# Recommended is always one of the family Jarvis was built and tried with (the 4B and the 9B); the largest that fits well.
LADDER = ("qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b", "qwen3.5:35b")

NAME = re.compile(r"[A-Za-z0-9][\w.-]*(?:/[A-Za-z0-9][\w.-]*){0,2}(?::[\w.-]+)?")


class ModelError(Exception):
    """Something the user can read."""


def clean(name: str) -> str:
    """The name as Ollama wants it, also from a copied "ollama run …" or a link to its library."""
    name = re.sub(r"^(?:ollama\s+(?:run|pull)\s+|(?:https?://)?(?:www\.)?ollama\.com/(?:library/)?)", "", name.strip()).strip("/ ")
    if len(name) > 120 or not NAME.fullmatch(name):
        raise ModelError("That is not the name of a model. On ollama.com it looks like qwen3.5:9b.")
    if name.endswith(("-cloud", ":cloud")):
        raise ModelError("That model runs on Ollama's servers and not on this computer, so it is not private.")
    return name if ":" in name else f"{name}:latest"


def computer() -> dict[str, Any]:
    """Memory in GB as the makers of models count it (10^9). `graphics` is None without a card that can help."""
    gpu = None if host.IS_MAC else telemetry._gpu()
    try:
        free = shutil.disk_usage(_folder()).free / 1e9
    except OSError:
        free = None
    return {"memory": psutil.virtual_memory().total / 1e9, "graphics": gpu["vram_total_gb"] * 1.0737 if gpu else None,
            "shared": host.IS_MAC and platform.machine() == "arm64", "free": free}


def _folder() -> Path:
    place = Path(ollama_native.models_folder() or Path.home() / ".ollama")
    return place if place.exists() else Path.home()


def fit(size: float, pc: dict[str, Any]) -> str:
    """good: fast, with room for other programs. tight: it works, but slowly or at their cost. no: too big."""
    need = size + WORK_GB
    if pc["shared"]:  # Apple: programs and models share the memory, and models get at most about two thirds
        good, most = pc["memory"] * 0.4, pc["memory"] * 0.66
    elif pc["graphics"]:  # what doesn't fit on the card is worked out by the processor, which is slow
        good, most = pc["graphics"] * 0.92, pc["graphics"] * 0.92 + pc["memory"] * 0.4
    else:
        good, most = min(pc["memory"] / 3, 6), pc["memory"] * 0.6
    return "good" if need <= good else "tight" if need <= most else "no"


def size_of(row: tuple[Any, ...]) -> float:
    return float(row[4] if host.IS_MAC else row[3])


def recommended(pc: dict[str, Any]) -> str | None:
    """None when even the smallest would be a burden: then an AI in the cloud suits this computer better."""
    fitting = [r[0] for r in CATALOGUE if r[0] in LADDER and fit(size_of(r), pc) == "good"]
    return max(fitting, key=LADDER.index, default=None)


def title(name: str) -> str:
    return next((r[1] for r in CATALOGUE if r[0] == name), name)


def here(name: str, installed: dict[str, float]) -> str | None:
    """What this model is called on this computer, if it is here. The same one has several names: "ollama pull qwen3.5"
    saves qwen3.5:latest, which is qwen3.5:9b, and qwen3.5:9b-q4_K_M is that too."""
    if name in installed:
        return name
    row = next((r for r in CATALOGUE if r[0] == name), None)
    if row is None:
        return None
    latest = f"{name.partition(':')[0]}:latest"
    if any(abs(installed.get(latest, 0) - size) < size * 0.03 for size in row[3:5]):
        return latest
    return next((n for n in installed if n.startswith(f"{name}-")), None)


def listing(installed: dict[str, float], pc: dict[str, Any], used: str | None = None) -> list[dict[str, Any]]:
    """In the order to show them: in use, recommended, here already, then what fits, the most capable first."""
    best = recommended(pc)
    rows = []
    for r in CATALOGUE:
        mine = here(r[0], installed)
        size = installed[mine] if mine else size_of(r)
        rows.append({"name": mine or r[0], "title": r[1], "maker": r[2], "size": size, "about": r[5],
                     "fit": fit(size, pc), "best": r[0] == best, "installed": mine is not None})
    known = {m["name"] for m in rows}
    rows += [{"name": n, "title": n, "maker": "", "size": s, "about": "", "fit": fit(s, pc),
              "best": False, "installed": True} for n, s in installed.items() if n not in known]
    return sorted(rows, key=lambda m: (m["name"] != used, not m["best"], not m["installed"], ("good", "tight", "no").index(m["fit"]), -m["size"]))


# -- Ollama -------------------------------------------------------------------------------------


def _root() -> str:
    return (PROVIDER_BY_ID["ollama"].base_url or "").removesuffix("/v1")


async def installed() -> dict[str, float] | None:
    """name -> GB on disk. None when Ollama is missing or doesn't answer; it is started when nobody else did."""
    try:
        await ollama_native.OllamaProvider(PROVIDER_BY_ID["ollama"], None).list_models()
        async with httpx.AsyncClient(timeout=10) as http:
            answer = await http.get(f"{_root()}/api/tags")
            return {m["name"]: m.get("size", 0) / 1e9 for m in answer.json()["models"] if not m.get("remote_host")
                    and "completion" in (m.get("capabilities") or ["completion"])}  # one for searching cannot answer
    except (ProviderError, httpx.HTTPError, ValueError, KeyError):
        return None


def has_ollama() -> bool:
    return ollama_native._program() is not None


async def pull(name: str) -> AsyncIterator[tuple[int, float]]:
    """Downloads a model and yields (percent, GB in all). Stopping keeps what is there; the next try goes on from it."""
    row = next((r for r in CATALOGUE if r[0] == name), None)
    size, room = size_of(row) if row else 0.0, computer()["free"]
    if room is not None and room < size + SPARE_GB:
        raise ModelError(f"There is not enough room on the disk: {size:.1f} GB are needed and {room:.0f} GB are free.")
    parts: dict[str, tuple[int, int]] = {}
    percent, done = 0, False
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5)) as http, \
                http.stream("POST", f"{_root()}/api/pull", json={"model": name}) as answer:
            async for line in answer.aiter_lines():
                if not line.strip():
                    continue
                part = json.loads(line)
                if part.get("error"):
                    raise ModelError(_plain(str(part["error"]), name))
                if part.get("digest") and part.get("total"):
                    parts[part["digest"]] = (int(part.get("completed") or 0), int(part["total"]))
                    # The parts become known one by one, so for a listed model its size is the better measure.
                    total = max(sum(t for _, t in parts.values()), size * 1e9)
                    percent = max(percent, min(99, int(100 * sum(c for c, _ in parts.values()) / total)))
                    yield percent, total / 1e9
                done = part.get("status") == "success"
            if answer.status_code != 200 or not done:
                raise ModelError(f"Ollama could not download {name}.")
    except (httpx.HTTPError, ValueError) as exc:
        raise ModelError("The download broke off. Try again: it goes on from where it stopped.") from exc


def _plain(error: str, name: str) -> str:
    if "file does not exist" in error or "not found" in error:
        return f"ollama.com has no model called {name}."
    if "newer version" in error:
        return f"{name} needs a newer Ollama. Update Ollama and try again."
    return f"Ollama could not download {name}: {error[:200]}"


async def uses_tools(name: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            answer = await http.post(f"{_root()}/api/show", json={"model": name})
            return "tools" in answer.json().get("capabilities", ["tools"])  # an old Ollama doesn't say
    except (httpx.HTTPError, ValueError):
        return True


async def delete(name: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=60) as http:
            answer = await http.request("DELETE", f"{_root()}/api/delete", json={"model": name})
    except httpx.HTTPError as exc:
        raise ModelError("Ollama doesn't answer.") from exc
    if answer.status_code not in (200, 404):
        raise ModelError(f"Ollama could not delete {name}.")
