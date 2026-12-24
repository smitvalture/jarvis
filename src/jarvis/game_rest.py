"""Step aside while a game runs: no microphone, no speech model at work, no language model in graphics memory.

Only the names of the running programs are read. Nothing touches a game: no handle to it, no look at its window.
"""

from __future__ import annotations

import json
import logging
import urllib.request

import psutil

log = logging.getLogger(__name__)

IDLE_EVERY_S = 5.0
PLAYING_EVERY_S = 15.0  # a look at the program list costs little, and even less this way

GAMES = frozenset(n.lower() for n in (
    "VALORANT-Win64-Shipping.exe", "RocketLeague.exe", "cs2.exe", "csgo.exe", "FortniteClient-Win64-Shipping.exe",
    "r5apex.exe", "r5apex_dx12.exe", "League of Legends.exe", "dota2.exe", "GTA5.exe", "GTA5_Enhanced.exe", "RDR2.exe",
    "Overwatch.exe", "cod.exe", "TslGame.exe", "eldenring.exe", "Cyberpunk2077.exe", "FC26.exe", "FC25.exe",
    "ForzaHorizon5.exe", "ForzaHorizon6.exe", "destiny2.exe", "RainbowSix.exe", "helldivers2.exe", "Marvel-Win64-Shipping.exe",
    "Minecraft.Windows.exe", "RobloxPlayerBeta.exe", "bf6.exe", "Discovery.exe", "PioneerGame.exe"))


def running_game(extra: list[str] | None = None) -> str | None:
    """The name of a game that is running, or None."""
    wanted = GAMES | {n.lower() for n in extra or []}
    try:
        for proc in psutil.process_iter(["name"]):
            name = proc.info.get("name") or ""
            if name.lower() in wanted:
                return name.removesuffix(".exe")
    except (OSError, psutil.Error):
        log.debug("could not read the program list", exc_info=True)
    return None


def free_models(base: str = "http://127.0.0.1:11434") -> list[str]:
    """Ask Ollama to take its models out of memory. They come back by themselves with the next question."""
    freed: list[str] = []
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=3) as r:
            loaded = [m["name"] for m in json.load(r).get("models", [])]
        for name in loaded:
            body = json.dumps({"model": name, "keep_alive": 0}).encode()
            request = urllib.request.Request(f"{base}/api/generate", body, {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=10) as r:
                r.read()
            freed.append(name)
    except (OSError, ValueError, KeyError):
        log.debug("Ollama didn't answer", exc_info=True)
    return freed
