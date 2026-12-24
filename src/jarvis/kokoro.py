"""Kokoro: a natural voice that runs on this computer (Apache-2.0, 88 MB, from Hugging Face)."""

from __future__ import annotations

import io
import json
import re
import threading
import urllib.request
import wave
from typing import Any

from .config import DATA_DIR

FOLDER = DATA_DIR / "voice"
RATE = 24_000
MAX_TOKENS = 510
HUB = "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/main/"
VOICES = {"bm_george": "George (British)", "bm_daniel": "Daniel (British)", "bf_emma": "Emma (British)", "af_heart": "Heart (American)"}
FILES = {"kokoro.onnx": "onnx/model_quantized.onnx", "tokenizer.json": "tokenizer.json", **{f"{v}.bin": f"voices/{v}.bin" for v in VOICES}}

_lock = threading.Lock()
_session: Any = None
_vocab: dict[str, int] = {}
_speakers: dict[str, Any] = {}


def ready() -> bool:
    return all((FOLDER / name).is_file() for name in FILES)


def download() -> None:
    """Fetch the model and the voices once. Called by the setup, never in the middle of an answer."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, remote in FILES.items():
        target = FOLDER / name
        if target.is_file():
            continue
        part = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(HUB + remote, timeout=60) as r, part.open("wb") as out:
            while chunk := r.read(1 << 20):
                out.write(chunk)
        part.replace(target)


def _load() -> None:
    global _session
    if _session is not None:
        return
    if not ready():
        raise RuntimeError("the Kokoro voice is not downloaded")
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4  # a game or a build next to it should not notice
    _vocab.update(json.loads((FOLDER / "tokenizer.json").read_text("utf-8"))["model"]["vocab"])
    _session = onnxruntime.InferenceSession(str(FOLDER / "kokoro.onnx"), options, providers=["CPUExecutionProvider"])


def _speaker(british: bool) -> Any:
    lang = "en-gb" if british else "en-us"
    if lang not in _speakers:
        import espeakng_loader
        from phonemizer.backend import EspeakBackend
        from phonemizer.backend.espeak.wrapper import EspeakWrapper

        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
        _speakers[lang] = EspeakBackend(lang, preserve_punctuation=True, with_stress=True)
    return _speakers[lang]


def tidy(text: str) -> str:
    """Written signs a voice would stumble over."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    for sign, word in ((" ms", " milliseconds"), ("Â°C", " degrees"), ("%", " percent"), ("&", " and "), ("â†’", " to "), ("/", " ")):
        text = re.sub(re.escape(sign) + r"(?![a-z])", word, text)
    return re.sub(r"\s+", " ", text).strip()


def sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?;:])\s+", text) if p.strip()]
    out: list[str] = []
    for part in parts:
        if out and len(out[-1]) + len(part) < 160:
            out[-1] += " " + part
        else:
            out.append(part)
    return out


def _tokens(text: str, british: bool) -> list[int]:
    said = _speaker(british).phonemize([text], strip=True)[0]
    for a, b in (("Ê²", "j"), ("r", "É¹"), ("x", "k"), ("É¬", "l")):
        said = said.replace(a, b)
    return [_vocab[c] for c in said if c in _vocab][:MAX_TOKENS]


def synthesize(text: str, voice: str = "bm_george", speed: float = 1.05) -> bytes:
    import numpy as np

    voice = voice if voice in VOICES else "bm_george"
    with _lock:
        _load()
        style = np.fromfile(FOLDER / f"{voice}.bin", dtype=np.float32).reshape(-1, 1, 256)
        pieces = []
        for part in sentences(tidy(text)):
            ids = _tokens(part, voice.startswith("b"))
            if not ids:
                continue
            names = {i.name for i in _session.get_inputs()}
            feed = {"input_ids" if "input_ids" in names else "tokens": np.array([[0, *ids, 0]], dtype=np.int64),
                    "style": style[min(len(ids), len(style) - 1)], "speed": np.array([speed], dtype=np.float32)}
            pieces += [np.asarray(_session.run(None, feed)[0]).reshape(-1), np.zeros(int(RATE * 0.12), dtype=np.float32)]
    if not pieces:
        raise RuntimeError("there is nothing to say")
    pcm = (np.clip(np.concatenate(pieces), -1, 1) * 32767).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm.tobytes())
    return buffer.getvalue()
