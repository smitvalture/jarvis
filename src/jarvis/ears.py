"""A second, stronger pair of ears for the request that follows the name. Everything stays on this computer.

Whisper base.en is good at catching "Jarvis", but on its own it got only half of 385 noisy test commands right. Cohere
Transcribe Nano (Apache-2.0, 528 MB) gets more right and is faster, and the two rarely make the same mistake: when they
agree they were right 214 times out of 221. So both listen, and when they differ, the words Jarvis can act on decide.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterable
from typing import Any

from . import models
from .config import DATA_DIR

log = logging.getLogger(__name__)

FOLDER = DATA_DIR / "stt"
FILES: models.Files = {"cohere-transcribe-2.0-nano-q8.gguf": (
    "handy-computer/cohere-transcribe-2.0-nano-gguf/resolve/e964315c3683c5c767418452ccce0819f455ac11/"
    "cohere-transcribe-2.0-nano-Q8_0.gguf",
    "2afb16bce03e75f2c25aefc3dbc0eaba8734a98a6ddb3bba50147d6b6fcbcd89")}

# What Whisper is told to expect in a request. Never used for the name: a hint makes it drop a leading "Jarvis".
HINT = ("Check my ping. Open Chrome. Play a song on Spotify. Set a timer. Remind me at five. Add a to-do. Take a screenshot. "
        "Mute the volume. Lock my Mac. What's the weather? Open WhatsApp. Start Valorant. Close Discord. Ask Claude about {0}. "
        "Run {1} in Cursor.")

# Words that make a request one Jarvis can carry out: they settle it when the two pairs of ears disagree.
_KNOWN = frozenset("""ping chrome safari spotify timer remind reminder to-do do list screenshot mute volume lock mac weather whatsapp
valorant discord steam minecraft rocket league claude cursor calendar mail inbox message messages memory processor disk battery wifi
network download upload speed ip address open close start stop launch quit play pause skip song music news headlines app
folder downloads file window screen brightness metro umbrella rain temperature code commit tests""".split())


def ready() -> bool:
    return models.ready(FOLDER, FILES)


def download() -> None:
    models.fetch(FOLDER, FILES)


def load() -> Callable[[Any], str] | None:
    """int16 mono 16 kHz → text, or None when the model is missing or this computer refuses to run it."""
    if not ready():
        return None
    try:
        import numpy as np
        import transcribe_cpp

        transcribe_cpp.set_log_callback(None)
        # "cpu" on purpose: it is fast enough, and the graphics card belongs to the language model and to games.
        session = transcribe_cpp.Model(str(FOLDER / next(iter(FILES))), backend="cpu").session(n_threads=4)
    except Exception as exc:  # noqa: BLE001 - Whisper alone still works
        log.warning("the second speech model could not be used: %s", exc)
        return None
    lock = threading.Lock()

    def hear(pcm: Any) -> str:
        audio = pcm.astype(np.float32)
        audio = audio / max(1.0, float(np.abs(audio).max())) * 0.6  # laptop microphones are very quiet
        with lock:
            return " ".join(session.run(audio, language="en").text.split())

    return hear


def hint(names: Iterable[str] = ()) -> str:
    first, second, *_ = [*names, "my project", "the tests"]
    return HINT.format(first, second)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9'-]*", text.lower())


def known(text: str) -> bool:
    return any(w in _KNOWN for w in _words(text))


def choose(first: str, second: str, names: Iterable[str] = ()) -> str:
    """The first text, unless the second has more words Jarvis knows where the two differ."""
    a, b = _words(first), _words(second)
    if not a or not b:
        return first or second
    known = _KNOWN | {w for name in names for w in _words(name)}
    score = [sum(w in known for w in mine if w not in other) for mine, other in ((a, b), (b, a))]
    return second if score[1] > score[0] else first
