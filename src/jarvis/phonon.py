"""Phonon: the natural British voice Jarvis speaks with. It runs on this computer (65 MB, from Hugging Face)."""

from __future__ import annotations

import io
import threading
import wave
from typing import Any

from . import kokoro, models
from .config import DATA_DIR

FOLDER = DATA_DIR / "voice" / "phonon"
_MODEL = "gradium/phonon-31m-en/resolve/a924866d9e6e2ad91fc3c797d3ef28587f021026/"
_VOICE = "gradium/phonon-voices/resolve/6eb682034a8b7ddf8b0cc14664975b93f1bcb403/voices/"
VOICES = ("hugh", "edwin", "toby")
FILES: models.Files = {
    "model.q8.gguf": (_MODEL + "model.q8.gguf", "a7d9aad2cd6dc66473f24a08bc6d2939030ef4d751ef82349361fbef3272dbae"),
    "config.json": (_MODEL + "config.json", "b5d0f88353638370d94035b7d73d7d6577c0554d78f8d7ecfd40490aae39ae85"),
    "tokenizer.json": (_MODEL + "tokenizer.json", "691a00068fa7b989f2f3e5ae5daa2d1a5bb319f2d5360deafcfb19a8bb6e7936"),
    "hugh.safetensors": (_VOICE + "YyKcxPG7iIgS3jsK.safetensors", "3169d74b47a54d1eb15e4c243f56393abe9fe90c7e1c308ecf96ee67618b152a"),
    "edwin.safetensors": (_VOICE + "zUCxzrOrugTSis03.safetensors", "ff1d0735b8b45710462b1d1f846da040f970c6eb62c7c2f36dbfb8e5bde74f1e"),
    "toby.safetensors": (_VOICE + "dME3IWyZBvmh1n1q.safetensors", "09ab315c7f4b72b4d71e66cb756184cedfb1f14d222d096e115bf95bfe7b29dc"),
}

BREATH_S = 0.28

_lock = threading.Lock()
_tts: Any = None


def ready() -> bool:
    return models.ready(FOLDER, FILES)


def download() -> None:
    models.fetch(FOLDER, FILES)


def synthesize(text: str, voice: str = "hugh") -> bytes:
    global _tts
    import numpy as np

    with _lock:
        if _tts is None:
            if not ready():
                raise RuntimeError("the Phonon voice is not downloaded")
            import ptts

            ptts.set_num_threads(2)  # fast enough, and a game or a build next to it should not notice
            tts = ptts.TTS(str(FOLDER), lang="en", quant="q8", device="cpu", temperature=0.3)
            for name in VOICES:
                tts.add_voice(name, str(FOLDER / f"{name}.safetensors"))
            _tts = tts
        pieces = []
        for part in kokoro.sentences(kokoro.tidy(text)):
            sound = np.asarray(_tts.synth(part, voice=voice if voice in VOICES else "hugh")).reshape(-1)
            loud = np.flatnonzero(np.abs(sound) > 0.01)
            if loud.size:  # the model leaves almost a second of silence behind every piece; people take a short breath
                pieces.append(sound[max(0, loud[0] - int(_tts.sample_rate * 0.05)):loud[-1] + int(_tts.sample_rate * BREATH_S)])
    if not pieces:
        raise RuntimeError("there is nothing to say")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setparams((1, 2, int(_tts.sample_rate), 0, "NONE", ""))
        out.writeframes((np.clip(np.concatenate(pieces), -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()
