"""Games and connection: start an installed game, and measure the ping."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import Field

from .. import host, work
from ..policy import Tier
from .registry import Args, ToolError, tool

NICKNAMES = {"valo": "valorant", "rl": "rocket league", "cs": "counter-strike 2", "cs2": "counter-strike 2",
             "csgo": "counter-strike 2", "gta": "grand theft auto v", "apex": "apex legends", "lol": "league of legends"}


def _steam_folders() -> list[Path]:
    root = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"
    folders = [root]
    try:
        text = (root / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace")
        folders += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text)]
    except OSError:
        pass
    return list(dict.fromkeys(folders))


def installed_games() -> list[dict[str, Any]]:
    """Steam, Epic and Riot games on this computer, from the lists those programs keep. Nothing is started."""
    found: dict[str, dict[str, Any]] = {}
    for folder in _steam_folders():
        for file in (folder / "steamapps").glob("appmanifest_*.acf"):
            try:
                text = file.read_text("utf-8", "replace")
            except OSError:
                continue
            app, name = re.search(r'"appid"\s+"(\d+)"', text), re.search(r'"name"\s+"([^"]+)"', text)
            if app and name and not re.search(r"(?i)redistributable|proton|steamworks|runtime", name[1]):
                found[name[1].lower()] = {"name": name[1], "uri": f"steam://rungameid/{app[1]}"}
    epic = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    for file in epic.glob("*.item"):
        try:
            data = json.loads(file.read_text("utf-8", "replace"))
            name, parts = data["DisplayName"], [data["CatalogNamespace"], data["CatalogItemId"], data["AppName"]]
        except (OSError, ValueError, KeyError):
            continue
        if "games" in (data.get("AppCategories") or ["games"]):
            name = re.sub(r"[®™]", "", name).strip()
            found[name.lower()] = {"name": name, "uri": f"com.epicgames.launcher://apps/{quote(':'.join(parts), safe='')}?action=launch&silent=true"}
    riot = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Riot Games"
    try:
        client = json.loads((riot / "RiotClientInstalls.json").read_text("utf-8")).get("rc_default", "")
    except (OSError, ValueError):
        client = ""
    if client and Path(client).is_file():
        for product, name in (("valorant", "Valorant"), ("league_of_legends", "League of Legends")):
            if (riot / f"Metadata/{product}.live").is_dir():
                found[name.lower()] = {"name": name, "argv": [client, f"--launch-product={product}", "--launch-patchline=live"]}
    return sorted(found.values(), key=lambda g: g["name"].lower())


def pick_game(said: str, games: list[dict[str, Any]]) -> dict[str, Any]:
    said = NICKNAMES.get(said.lower().strip(), said)
    ranked = sorted(((work._likeness(said, g["name"]), i, g) for i, g in enumerate(games)), key=lambda r: -r[0])
    if not ranked or ranked[0][0] < 0.6:
        raise ToolError(f"No installed game is called \"{said}\". Installed: {', '.join(g['name'] for g in games) or 'none'}.")
    return ranked[0][2]


class NoArgs(Args):
    pass


@tool("game_list", "List the installed games (Steam, Epic, Riot).", NoArgs, Tier.T0, summary=lambda a: "List games",
      platforms=("win32",))
async def game_list(a: NoArgs) -> dict:
    return {"games": [g["name"] for g in await asyncio.to_thread(installed_games)]}


class GameArgs(Args):
    name: str = Field(..., min_length=1, max_length=80, description="Game, as the user said it, e.g. 'valorant', 'rocket league'")


def _start(a: GameArgs) -> dict:
    game = pick_game(a.name, installed_games())
    if "uri" in game:
        host.open_uri(game["uri"])
    else:
        subprocess.Popen(game["argv"], creationflags=host.NO_WINDOW)
    return {"starting": game["name"], "note": "Jarvis rests while the game runs."}


@tool("game_start", "Start (play) a game such as Valorant, Apex or Rocket League. Call it directly with the name the user said; it finds the game.", GameArgs, Tier.T1,
      summary=lambda a: f"Start {a.name}", platforms=("win32",))
async def game_start(a: GameArgs) -> dict:
    return await asyncio.to_thread(_start, a)


@tool("time_now", "The time and date right now.", NoArgs, Tier.T0, summary=lambda a: "Look at the clock")
async def time_now(a: NoArgs) -> dict:
    now = datetime.now()
    clock = now.strftime("%I:%M %p").lstrip("0")
    return {"time": clock, "date": now.strftime("%A, %d %B %Y"), "spoken": f"It's {clock}."}


def _ping() -> dict:
    argv = ["ping", "-n", "4", "1.1.1.1"] if host.IS_WINDOWS else ["/sbin/ping", "-c", "4", "-i", "0.3", "1.1.1.1"]
    try:
        done = subprocess.run(argv, capture_output=True, timeout=15, check=False, creationflags=host.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError("The ping could not be measured.") from exc
    times = [float(t) for t in re.findall(r"(?:time|Zeit|temps)[=<]\s*([\d.]+)\s*ms", done.stdout.decode("utf-8", "replace"))]
    if not times:
        raise ToolError("No answer from the internet.")
    return {"ping_ms": round(sum(times) / len(times)), "worst_ms": round(max(times)), "lost_of_4": 4 - len(times),
            "measured_to": "Cloudflare (1.1.1.1). A game server can be further away."}


@tool("ping_check", "Measure the internet ping (latency) and lost packets right now.", NoArgs, Tier.T0, summary=lambda a: "Measure the ping")
async def ping_check(a: NoArgs) -> dict:
    return await asyncio.to_thread(_ping)
