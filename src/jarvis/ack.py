"""Audible acknowledgement when Jarvis wakes: a short two-note chime, and a spoken reply in a chosen voice."""

from __future__ import annotations

import io
import logging
import math
import struct
import threading
import wave
from typing import Any

from . import host

log = logging.getLogger(__name__)

# Windows keeps its newer voices (George, Ravi, …) in a second registry category that classic SAPI
# does not list by default; both are searched.
_CATEGORIES = (
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices",
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices",
)
# Windows names first, then the macOS ones; a system only ever has one family installed.
PREFERRED_MALE = ("George", "Ravi", "David", "Mark", "James", "Guy", "Ryan",
                  "Daniel", "Alex", "Oliver", "Arthur", "Aaron", "Tom", "Fred")

_chime_lock = threading.Lock()
_speak_lock = threading.Lock()
_chime: bytes | None = None
_voices_cache: list[dict[str, str]] | None = None


def _stream_to_wav(pcm: bytes, rate: int) -> bytes:
    """Raw PCM samples → a valid WAV file for speech.play()."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buf.getvalue()


def _build_chime() -> bytes:
    """Two rising sine notes with a soft envelope, rendered once as an in-memory WAV."""
    rate = 22050
    samples: list[int] = []
    for freq, seconds in ((880.0, 0.07), (1318.5, 0.13)):
        n = int(rate * seconds)
        for i in range(n):
            envelope = min(1.0, i / (rate * 0.008)) * (1.0 - i / n) ** 1.5
            samples.append(int(32767 * 0.35 * envelope * math.sin(2 * math.pi * freq * i / rate)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buffer.getvalue()


def _tokens() -> list[Any]:
    import win32com.client

    found = []
    for category_id in _CATEGORIES:
        try:
            category = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
            category.SetId(category_id, False)
            tokens = category.EnumerateTokens()
            found.extend(tokens.Item(i) for i in range(tokens.Count))
        except Exception:
            log.debug("voice category unavailable: %s", category_id, exc_info=True)
    return found


def _describe(token: Any) -> dict[str, str]:
    def attr(name: str) -> str:
        try:
            return str(token.GetAttribute(name))
        except Exception:  # noqa: BLE001 - voices omit attributes freely; a missing one is not an error
            return ""

    return {"name": str(token.GetDescription()), "gender": attr("Gender").lower(), "language": attr("Language")}


def list_voices() -> list[dict[str, str]]:
    """Installed English voices, de-duplicated by name. Blocking (COM); cached after the first call."""
    global _voices_cache
    if _voices_cache is not None:
        return _voices_cache
    if not host.IS_WINDOWS:
        try:
            _voices_cache = host.mac.list_voices() if host.IS_MAC else []
        except Exception:
            log.debug("could not list voices", exc_info=True)
            _voices_cache = []
        return _voices_cache
    import pythoncom

    pythoncom.CoInitialize()
    try:
        seen: dict[str, dict[str, str]] = {}
        for token in _tokens():
            info = _describe(token)
            # Language is a hex LCID; the low byte 0x09 is English.
            codes = [c for c in info["language"].split(";") if c]
            if codes and not any(int(c, 16) & 0xFF == 0x09 for c in codes):
                continue
            seen.setdefault(info["name"], info)
        _voices_cache = sorted(seen.values(), key=lambda v: (v["gender"] != "male", v["name"]))
    except Exception:
        log.debug("could not list voices", exc_info=True)
        _voices_cache = []
    finally:
        pythoncom.CoUninitialize()
    return _voices_cache


def default_voice() -> str:
    """The first installed male English voice, by preference order; otherwise whatever exists."""
    voices = list_voices()
    males = [v["name"] for v in voices if v["gender"] == "male"]
    for wanted in PREFERRED_MALE:
        for name in males:
            if wanted.lower() in name.lower():
                return name
    return males[0] if males else (voices[0]["name"] if voices else "")


def _say(text: str, voice_name: str, turn: int) -> None:
    from . import speech

    try:
        if host.IS_WINDOWS:
            with _speak_lock:
                _say_win(text, voice_name, turn)
        elif host.IS_MAC:
            speech.play(host.mac.speech(text, voice_name or default_voice()), text, turn)
    except Exception:
        log.debug("spoken reply failed", exc_info=True)


def _say_win(text: str, voice_name: str, turn: int) -> None:
    """Render SAPI speech to WAV and play through the unified gate."""
    from . import speech

    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            stream = win32com.client.Dispatch("SAPI.SpMemoryStream")
            stream.Format.Type = 22  # SAFT22kHz16BitMono
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.AudioOutputStream = stream
            wanted = voice_name or default_voice()
            if wanted:
                for token in _tokens():
                    if str(token.GetDescription()) == wanted:
                        voice.Voice = token
                        break
            voice.Speak(text)
            raw = stream.GetData()
            pcm = bytes(raw) if raw is not None else b""
            if not pcm:
                log.debug("SAPI rendered empty audio, falling back to direct output")
                raise RuntimeError("empty SpMemoryStream")
            wav_data = _stream_to_wav(pcm, 22050)
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        log.debug("SpMemoryStream path failed, falling back to direct SAPI", exc_info=True)
        _say_win_direct(text, voice_name)
        return

    speech.play(wav_data, text, turn)


def _say_win_direct(text: str, voice_name: str) -> None:
    """Fallback: speak directly through SAPI to the default audio output."""
    from . import speech

    speech.stop()
    if not speech._output_lock.acquire(timeout=5.0):
        return
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            wanted = voice_name or default_voice()
            if wanted:
                for token in _tokens():
                    if str(token.GetDescription()) == wanted:
                        voice.Voice = token
                        break
            voice.Speak(text)
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        log.debug("direct SAPI fallback also failed", exc_info=True)
    finally:
        speech._output_lock.release()


def _ring() -> None:
    global _chime
    if not _chime_lock.acquire(blocking=False):
        return
    try:
        if _chime is None:
            _chime = _build_chime()
        host.play_wav(_chime)
    except Exception:
        log.debug("chime failed", exc_info=True)
    finally:
        _chime_lock.release()


def chime() -> None:
    """Play the wake chime without blocking the caller."""
    threading.Thread(target=_ring, name="jarvis-chime", daemon=True).start()


def say(text: str, voice_name: str, turn: int) -> None:
    """The same for an answer that already has its turn (see speech.Talk): returns when it has been said."""
    _say(text[:900], voice_name, turn)


def speak(text: str, voice_name: str = "") -> None:
    """Say a short phrase in the chosen (or default male) voice without blocking the caller."""
    from . import speech

    if text.strip():
        threading.Thread(target=_say, args=(text[:900], voice_name, speech.stop()), name="jarvis-speak", daemon=True).start()
