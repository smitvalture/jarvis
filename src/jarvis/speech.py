"""Speech engines with universal fallback chains (FR-V8, expanded).

Every STT and TTS engine falls back to the next in the chain if it fails. Free engines (edge-tts,
Groq free tier, Google Cloud free tier, Azure free tier) are preferred over paid ones.

STT fallback chain: chosen engine → Groq (free 2000 req/day) → AssemblyAI → Google Cloud (60 min/mo free)
                    → Azure (5 hr/mo free) → local Whisper (always works).
TTS fallback chain: chosen engine → edge-tts (free, no key, 400+ voices) → Piper (local, neural)
                    → Groq PlayAI → Windows voice (always works).

Keys: model providers reuse their existing keys. Deepgram and ElevenLabs keys are in the vault.
edge-tts needs NO key. Piper needs no key (local ONNX models).
"""

from __future__ import annotations

import io
import logging
import os
import queue
import re
import threading
import time
import wave
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2 as httpx

from . import kokoro, phonon, secrets
from .config import all_specs

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
TIMEOUT_S = 20.0
VOICESTUDIO_URL = os.environ.get("VOICESTUDIO_URL", "http://127.0.0.1:3900")


@dataclass(frozen=True)
class Engine:
    id: str
    label: str
    kind: str  # local | openai | deepgram | elevenlabs | riva | voicestudio | unavailable
    model: str = ""
    voice: str = ""
    note: str = ""


STT_ENGINES: tuple[Engine, ...] = (
    Engine("local", "On this computer", "local", note="Private. Two models listen together."),
    Engine("groq", "Groq · Whisper large v3 turbo", "openai", "whisper-large-v3-turbo",
           note="FREE: 2,000 req/day. Fast and accurate."),
    Engine("openai", "OpenAI · GPT-4o mini transcribe", "openai", "gpt-4o-mini-transcribe"),
    Engine("deepgram", "Deepgram · Nova 3", "deepgram", "nova-3",
           note="$200 free credit on signup. Key: deepgram"),
    Engine("elevenlabs", "ElevenLabs · Scribe", "elevenlabs", "scribe_v1",
           note="Key: elevenlabs"),
    Engine("assemblyai", "AssemblyAI · Best", "assemblyai", "best",
           note="Free tier available. Key: assemblyai"),
    Engine("google_cloud", "Google Cloud Speech", "google_cloud", "latest_long",
           note="FREE: 60 min/month. Key: google_cloud"),
    Engine("azure", "Azure Speech", "azure", "",
           note="FREE: 5 hours/month. Key: azure_speech"),
    Engine("nvidia", "NVIDIA · Parakeet TDT 0.6B v2", "riva", "parakeet-tdt-0.6b-v2",
           note="Uses your NVIDIA key. English, with punctuation; about half a second per request."),
    Engine("fish_audio", "Fish Audio · Transcribe 2 Pro", "fish", "transcribe-2-pro",
           note="Key: fish_audio"),
    Engine("voicestudio", "VoiceStudio · OmniVoice (local, 646 languages)", "voicestudio", "",
           note="FREE: fully local, multilingual. No key needed. Install VoiceStudio separately."),
)
# NVIDIA hosts speech models behind gRPC (Riva), each addressed by a function id rather than a model name.
# Another hosted NVIDIA speech model can be used by putting its function id in the engine's model field.
NVIDIA_SPEECH_HOST = "grpc.nvcf.nvidia.com:443"
NVIDIA_STT_FUNCTIONS = {"parakeet-tdt-0.6b-v2": "d3fe9151-442b-4204-a70d-5fcc597fd610"}
TTS_ENGINES: tuple[Engine, ...] = (
    Engine("phonon", "Phonon (natural British voice, on this computer)", "phonon", "", "hugh",
           note="Private and free. Voices: hugh, edwin, toby."),
    Engine("kokoro", "Kokoro (natural voice, on this computer)", "kokoro", "", "bm_george",
           note="Private and free. Voices: bm_george, bm_daniel, bf_emma, af_heart."),
    Engine("system", "Windows voice (on this computer)", "local", note="Private and instant."),
    Engine("edge_tts", "Microsoft Edge TTS (free, no key)", "edge_tts", "", "en-US-GuyNeural",
           note="FREE: no key needed, 400+ voices, natural quality."),
    Engine("piper", "Piper TTS (local neural voice)", "piper", "en_US-lessac-medium", "",
           note="FREE: local ONNX, fast, natural. No key needed."),
    Engine("openai", "OpenAI · GPT-4o mini TTS", "openai", "gpt-4o-mini-tts", "onyx"),
    Engine("groq", "Groq · PlayAI TTS (free tier)", "openai", "playai-tts", "Fritz-PlayAI",
           note="FREE: same limits as STT."),
    Engine("deepgram", "Deepgram · Aura 2", "deepgram", "aura-2-orion-en",
           note="$200 free credit. Key: deepgram"),
    Engine("elevenlabs", "ElevenLabs · Flash v2.5", "elevenlabs", "eleven_flash_v2_5", "JBFqnCBsd6RMkjVDRZzb",
           note="Key: elevenlabs"),
    Engine("fish_audio", "Fish Audio · S3 Pro TTS", "fish", "s3-pro", "",
           note="High quality, multilingual. Key: fish_audio"),
    Engine("nvidia", "NVIDIA Magpie TTS (gRPC only, not HTTP)", "unavailable"),
    Engine("voicestudio", "VoiceStudio · OmniVoice TTS (local, voice cloning)", "voicestudio", "",
           note="FREE: fully local. No key needed. Install VoiceStudio separately."),
)

STT_FALLBACK_ORDER = ["groq", "nvidia", "voicestudio", "deepgram", "openai", "fish_audio", "assemblyai", "google_cloud", "azure", "elevenlabs", "local"]
# Only voices on this computer: when one fails, the words must not go to a company nobody chose.
TTS_FALLBACK_ORDER = ["phonon", "kokoro", "piper", "voicestudio", "system"]


def _engine(engines: tuple[Engine, ...], engine_id: str, settings: dict[str, Any]) -> tuple[Engine, str] | None:
    """The engine and its base URL. Custom OpenAI-compatible endpoints are accepted by their provider id."""
    for engine in engines:
        if engine.id == engine_id:
            base = next((s.base_url or "" for s in all_specs(settings) if s.id == engine_id), "")
            return engine, base
    for spec in all_specs(settings):
        if spec.id == engine_id and spec.kind == "openai" and spec.base_url:
            return Engine(spec.id, spec.label, "openai"), spec.base_url
    return None


def catalogue(settings: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """What the Settings screen offers, and which engines have a key saved."""
    cloud_ok = settings.get("privacy_mode") != "local"

    def rows(engines: tuple[Engine, ...]) -> list[dict[str, Any]]:
        out = [{"id": e.id, "label": e.label, "note": e.note, "model": e.model, "voice": e.voice,
                "ready": e.kind in ("local", "voicestudio") or (e.kind == "kokoro" and kokoro.ready()) or (e.kind == "phonon" and phonon.ready()) or (e.kind != "unavailable" and cloud_ok and secrets.has_key(e.id)),
                "selectable": e.kind != "unavailable"} for e in engines]
        known = {e.id for e in engines}
        for spec in all_specs(settings):
            if spec.id not in known and spec.id in (settings.get("custom_providers") or {}):
                out.append({"id": spec.id, "label": f"{spec.label} (custom endpoint)", "note": "OpenAI-compatible audio API",
                            "model": "", "voice": "", "selectable": True,
                            "ready": (spec.local or cloud_ok) and (not spec.needs_key or secrets.has_key(spec.id))})
        return out

    return {"stt": rows(STT_ENGINES), "tts": rows(TTS_ENGINES)}


def to_wav(pcm: Any, rate: int = SAMPLE_RATE) -> bytes:
    """int16 mono samples (numpy array or bytes) → a WAV file in memory."""
    data = pcm if isinstance(pcm, bytes | bytearray) else pcm.astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data)
    return buf.getvalue()


def _check(response: Any, what: str) -> Any:
    if response.status_code >= 400:
        raise RuntimeError(f"{what} failed ({response.status_code}): {secrets.redact(response.text[:200])}")
    return response


_riva_lock = threading.Lock()
_riva_services: dict[tuple[str, str], Any] = {}  # (function id, key) -> a connected service, kept warm


def _transcribe_riva(pcm: Any, key: str, model: str) -> str:
    """One utterance through NVIDIA's hosted speech service (gRPC)."""
    if not key:
        raise RuntimeError("no key saved for nvidia")
    function_id = NVIDIA_STT_FUNCTIONS.get(model, model)
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", function_id):
        raise RuntimeError(f"unknown NVIDIA speech model: {model}")
    try:
        import riva.client
        from riva.client.proto import riva_asr_pb2
    except ImportError as exc:
        raise RuntimeError("the NVIDIA speech client is not installed (uv sync)") from exc
    with _riva_lock:
        service = _riva_services.get((function_id, key))
        if service is None:
            auth = riva.client.Auth(uri=NVIDIA_SPEECH_HOST, use_ssl=True, metadata_args=[
                ["function-id", function_id], ["authorization", f"Bearer {key}"]])
            service = _riva_services[(function_id, key)] = riva.client.ASRService(auth)
    config = riva.client.RecognitionConfig(
        encoding=riva.client.AudioEncoding.LINEAR_PCM, sample_rate_hertz=SAMPLE_RATE, audio_channel_count=1,
        language_code="en-US", max_alternatives=1, enable_automatic_punctuation=True)
    audio = pcm if isinstance(pcm, bytes | bytearray) else pcm.astype("<i2").tobytes()
    try:
        response = service.stub.Recognize(riva_asr_pb2.RecognizeRequest(config=config, audio=bytes(audio)),
                                          metadata=service.auth.get_auth_metadata(), timeout=TIMEOUT_S)
    except Exception as exc:
        with _riva_lock:
            _riva_services.pop((function_id, key), None)  # reconnect next time
        details = getattr(exc, "details", None)  # gRPC errors carry the server's own message here
        detail = (details() if callable(details) else "") or str(exc)
        raise RuntimeError(f"NVIDIA transcription failed: {secrets.redact(str(detail))[:200]}") from exc
    return " ".join(r.alternatives[0].transcript.strip() for r in response.results if r.alternatives).strip()


def _transcribe_voicestudio(pcm: Any, model: str = "", client: Any = None) -> str:
    """Local VoiceStudio transcription — OpenAI-compatible endpoint, no auth on loopback."""
    wav = to_wav(pcm)
    url = VOICESTUDIO_URL.rstrip("/") + "/v1/audio/transcriptions"
    http = client or httpx.Client(timeout=TIMEOUT_S)
    try:
        data: dict[str, Any] = {"response_format": "json"}
        if model:
            data["model"] = model
        r = _check(http.post(url, files={"file": ("request.wav", wav, "audio/wav")}, data=data),
                   "VoiceStudio transcription")
        return str(r.json().get("text", "")).strip()
    finally:
        if client is None:
            http.close()


def _synthesize_voicestudio(text: str, model: str = "", voice: str = "", client: Any = None) -> bytes:
    """Local VoiceStudio speech synthesis — OpenAI-compatible endpoint, no auth on loopback."""
    url = VOICESTUDIO_URL.rstrip("/") + "/v1/audio/speech"
    body: dict[str, Any] = {"input": text, "response_format": "wav"}
    if model:
        body["model"] = model
    if voice:
        body["voice"] = voice
    http = client or httpx.Client(timeout=TIMEOUT_S)
    try:
        r = _check(http.post(url, json=body), "VoiceStudio speech")
        return bytes(r.content)
    finally:
        if client is None:
            http.close()


def _transcribe_one(pcm: Any, engine_id: str, settings: dict[str, Any], model: str = "",
                    client: Any = None) -> str:
    """Send one utterance to a single engine. Raises on any failure."""
    found = _engine(STT_ENGINES, engine_id, settings)
    if found is None or found[0].kind in ("local", "unavailable"):
        raise RuntimeError(f"{engine_id} is not a cloud speech-to-text engine")
    engine, base = found
    model = model or engine.model
    if engine.kind == "voicestudio":
        return _transcribe_voicestudio(pcm, model, client)
    if settings.get("privacy_mode") == "local":
        raise RuntimeError("privacy mode is local-only")
    key = secrets.get_key(engine.id)
    if engine.kind == "riva":
        return _transcribe_riva(pcm, key or "", model)
    wav = to_wav(pcm)
    http = client or httpx.Client(timeout=TIMEOUT_S)
    try:
        if engine.kind == "openai":
            if not key and engine.id not in ("groq",):
                raise RuntimeError(f"no key saved for {engine.id}")
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            r = _check(http.post(base.rstrip("/") + "/audio/transcriptions", headers=headers,
                                 files={"file": ("request.wav", wav, "audio/wav")},
                                 data={"model": model or "whisper-1", "language": "en", "response_format": "json"}),
                       "transcription")
            return str(r.json().get("text", "")).strip()
        if engine.kind == "deepgram":
            if not key:
                raise RuntimeError("no key saved for deepgram")
            r = _check(http.post("https://api.deepgram.com/v1/listen", headers={"Authorization": f"Token {key}",
                                 "Content-Type": "audio/wav"}, params={"model": model, "smart_format": "true",
                                                                         "language": "en"}, content=wav),
                       "transcription")
            return str(r.json()["results"]["channels"][0]["alternatives"][0].get("transcript", "")).strip()
        if engine.kind == "elevenlabs":
            if not key:
                raise RuntimeError("no key saved for elevenlabs")
            r = _check(http.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key},
                                 files={"file": ("request.wav", wav, "audio/wav")},
                                 data={"model_id": model, "language_code": "en"}), "transcription")
            return str(r.json().get("text", "")).strip()
        if engine.kind == "fish":
            if not key:
                raise RuntimeError("no key saved for fish_audio")
            r = _check(http.post("https://api.fish.audio/v1/asr",
                                 headers={"Authorization": f"Bearer {key}", "model": model or "transcribe-2-pro"},
                                 files={"audio": ("request.wav", wav, "audio/wav")},
                                 data={"language": "en", "ignore_timestamps": "true"}), "transcription")
            return str(r.json().get("text", "")).strip()
        if engine.kind == "assemblyai":
            if not key:
                raise RuntimeError("no key saved for assemblyai")
            upload_r = _check(http.post("https://api.assemblyai.com/v2/upload",
                                        headers={"Authorization": key, "Content-Type": "application/octet-stream"},
                                        content=wav), "upload")
            upload_url = upload_r.json()["upload_url"]
            r = _check(http.post("https://api.assemblyai.com/v2/transcript",
                                 headers={"Authorization": key},
                                 json={"audio_url": upload_url, "language_code": "en"}), "transcription")
            tid = r.json()["id"]
            import time
            for _ in range(60):
                time.sleep(1)
                poll = http.get(f"https://api.assemblyai.com/v2/transcript/{tid}",
                                headers={"Authorization": key})
                data = poll.json()
                if data.get("status") == "completed":
                    return str(data.get("text", "")).strip()
                if data.get("status") == "error":
                    raise RuntimeError(f"AssemblyAI error: {data.get('error', 'unknown')}")
            raise RuntimeError("AssemblyAI transcription timed out")
        if engine.kind == "google_cloud":
            raise RuntimeError("Google Cloud Speech requires the google-cloud-speech SDK (install separately)")
        if engine.kind == "azure":
            raise RuntimeError("Azure Speech requires the azure-cognitiveservices-speech SDK (install separately)")
        raise RuntimeError(f"unsupported STT engine kind: {engine.kind}")
    finally:
        if client is None:
            http.close()


def transcribe(pcm: Any, engine_id: str, settings: dict[str, Any], model: str = "",
               client: Any = None) -> str:
    """Transcribe with automatic fallback through the chain."""
    if settings.get("privacy_mode") == "local":
        found = _engine(STT_ENGINES, engine_id, settings)
        if found and found[0].kind not in ("local", "voicestudio"):
            raise RuntimeError("privacy mode is local-only")
    errors = []
    engines_to_try = [engine_id] + [e for e in STT_FALLBACK_ORDER if e != engine_id]
    for eid in engines_to_try:
        is_primary = eid == engine_id
        if eid == "local":
            continue
        found = _engine(STT_ENGINES, eid, settings)
        if found is None or found[0].kind in ("unavailable",):
            if is_primary:
                raise RuntimeError(f"{eid} is not a cloud speech-to-text engine")
            continue
        if found[0].kind not in ("local", "voicestudio") and settings.get("privacy_mode") == "local":
            continue
        if not is_primary:
            key = secrets.get_key(eid)
            if found[0].kind not in ("local", "edge_tts", "piper", "voicestudio") and not key and eid not in ("groq",):
                continue
        try:
            result = _transcribe_one(pcm, eid, settings, model if is_primary else "", client)
            if result:
                if not is_primary:
                    log.info("STT fallback: %s → %s succeeded", engine_id, eid)
                return result
        except Exception as exc:
            if is_primary:
                raise
            errors.append(f"{eid}: {exc}")
            log.debug("STT %s failed, trying next: %s", eid, exc)
    raise RuntimeError(f"all STT engines failed: {'; '.join(errors)}")


def _synthesize_edge_tts(text: str, voice: str = "en-US-GuyNeural") -> bytes:
    """Free Microsoft Edge TTS — no key needed, 400+ voices."""
    import asyncio
    import tempfile

    async def _gen() -> bytes:
        import edge_tts
        comm = edge_tts.Communicate(text, voice or "en-US-GuyNeural")
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            tmp = f.name
        await comm.save(tmp)
        import subprocess
        wav_tmp = tmp.replace(".mp3", ".wav")
        try:
            subprocess.run(["ffmpeg", "-y", "-i", tmp, "-ar", "24000", "-ac", "1", wav_tmp],
                           capture_output=True, timeout=10)
            data = Path(wav_tmp).read_bytes()
        except (FileNotFoundError, subprocess.TimeoutExpired):
            data = Path(tmp).read_bytes()
        finally:
            Path(tmp).unlink(missing_ok=True)
            Path(wav_tmp).unlink(missing_ok=True)
        return data

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as pool:
            return pool.submit(lambda: asyncio.run(_gen())).result(timeout=30)
    return asyncio.run(_gen())


def _synthesize_piper(text: str, model: str = "en_US-lessac-medium") -> bytes:
    """Local neural TTS using Piper (ONNX). No key needed."""
    try:
        from piper import PiperVoice
        voice = PiperVoice.load(model)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(voice.config.sample_rate)
            for audio_bytes in voice.synthesize_stream_raw(text):
                out.writeframes(audio_bytes)
        return buf.getvalue()
    except ImportError:
        raise RuntimeError("piper-tts not installed")
    except Exception as exc:
        raise RuntimeError(f"piper failed: {exc}")


def _synthesize_one(text: str, engine_id: str, settings: dict[str, Any], model: str = "", voice: str = "",
                    client: Any = None) -> bytes:
    """Synthesize with a single engine. Raises on failure."""
    found = _engine(TTS_ENGINES, engine_id, settings)
    if found is None or found[0].kind in ("unavailable",):
        raise RuntimeError(f"{engine_id} is not available")
    engine, base = found

    if engine.kind == "phonon":
        return phonon.synthesize(text, voice or engine.voice)
    if engine.kind == "kokoro":
        return kokoro.synthesize(text, voice or engine.voice)
    if engine.kind == "edge_tts":
        if settings.get("privacy_mode") == "local":  # it is free, but the text goes to Microsoft
            raise RuntimeError("privacy mode is local-only")
        return _synthesize_edge_tts(text, voice or engine.voice)
    if engine.kind == "piper":
        return _synthesize_piper(text, model or engine.model)
    if engine.kind == "voicestudio":
        return _synthesize_voicestudio(text, model, voice, client)
    if engine.kind == "local":
        raise RuntimeError("use the system fallback for local voice")

    if settings.get("privacy_mode") == "local":
        raise RuntimeError("privacy mode is local-only")
    key = secrets.get_key(engine.id)
    model, voice = model or engine.model, voice or engine.voice
    http = client or httpx.Client(timeout=TIMEOUT_S)
    try:
        if engine.kind == "openai":
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            r = _check(http.post(base.rstrip("/") + "/audio/speech", headers=headers,
                                 json={"model": model, "voice": voice or "alloy", "input": text,
                                       "response_format": "wav"}), "speech")
            return bytes(r.content)
        if engine.kind == "deepgram":
            if not key:
                raise RuntimeError("no key saved for deepgram")
            r = _check(http.post("https://api.deepgram.com/v1/speak", headers={"Authorization": f"Token {key}"},
                                 params={"model": voice or model, "encoding": "linear16", "container": "wav",
                                         "sample_rate": "24000"}, json={"text": text}), "speech")
            return bytes(r.content)
        if engine.kind == "fish":
            if not key:
                raise RuntimeError("no key saved for fish_audio")
            body: dict[str, Any] = {"text": text, "format": "wav", "sample_rate": 24000}
            if voice:
                body["reference_id"] = voice
            r = _check(http.post("https://api.fish.audio/v1/tts",
                                 headers={"Authorization": f"Bearer {key}", "model": model or "s3-pro",
                                          "Content-Type": "application/json"},
                                 json=body), "speech")
            return bytes(r.content)
        if engine.kind == "elevenlabs":
            if not key:
                raise RuntimeError("no key saved for elevenlabs")
            r = _check(http.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                                 headers={"xi-api-key": key}, params={"output_format": "pcm_16000"},
                                 json={"text": text, "model_id": model}), "speech")
            return to_wav(bytes(r.content), 16000)
        raise RuntimeError(f"unsupported TTS engine kind: {engine.kind}")
    finally:
        if client is None:
            http.close()


def synthesize(text: str, engine_id: str, settings: dict[str, Any], model: str = "", voice: str = "",
               client: Any = None) -> bytes:
    """Synthesize with automatic fallback through the chain."""
    errors = []
    engines_to_try = [engine_id] + [e for e in TTS_FALLBACK_ORDER if e != engine_id]
    for eid in engines_to_try:
        if eid == "system":
            continue
        found = _engine(TTS_ENGINES, eid, settings)
        if found is None or found[0].kind in ("unavailable",):
            continue
        if found[0].kind not in ("local", "phonon", "kokoro", "piper", "voicestudio") and settings.get("privacy_mode") == "local":
            continue
        try:
            result = _synthesize_one(text, eid, settings, model if eid == engine_id else "",
                                     voice if eid == engine_id else "", client)
            if result:
                if eid != engine_id:
                    log.warning("the voice %s did not work, %s spoke instead: %s", engine_id, eid, "; ".join(errors)[:300])
                return result
        except Exception as exc:
            errors.append(f"{eid}: {exc}")
            log.debug("TTS %s failed, trying next: %s", eid, exc)
    raise RuntimeError(f"all TTS engines failed: {'; '.join(errors)}")


# One gate for every voice output, so two voices can never talk over each other. Every stop() starts a new turn, and a
# clip only plays in the turn it was made for: an answer that was still being turned into sound stays silent too.
_output_lock = threading.Lock()
_turn_lock = threading.Lock()
_cancel = threading.Event()
_turn = 0
_held = 0.0  # since when Jarvis is silent in the middle of a sentence; 0 = it is not
HOLD_S = 9.0  # then it goes on, whatever happened to the one who wanted to know


@dataclass(eq=False)
class Clip:
    """What the loudspeakers were given, as the microphone would hear it (16 kHz), and when."""

    pcm: Any
    start: float
    end: float = float("inf")
    at: int | None = None  # its place on the microphone's own clock (see talk_over.py)


clips: deque[Clip] = deque(maxlen=4)


def hold() -> bool:
    """Fall silent for a moment, because somebody may be saying something. False if nothing is being said, or if it was
    just stopped: the end of the word "stop" would hold up the next answer."""
    global _held
    with _turn_lock:
        if not talking() or _cancel.is_set() and not _held:
            return False
        _held = time.monotonic()
        _cancel.set()
    if on_level:
        on_level(None)
    return True


def waiting() -> bool:
    return _held > 0


def go_on() -> None:
    """It was nothing: say the rest."""
    global _held
    _held = 0.0


def stop() -> int:
    """End the clip now playing and any still on its way. Returns the new turn at once; safe from any thread."""
    global _turn, _held
    with _turn_lock:
        _turn += 1
        _held = 0.0
        _cancel.set()
        turn = _turn
    if on_level:
        on_level(None)  # also between two sentences, when no clip is there to say so at its end
    return turn


def turn() -> int:
    return _turn


_said: tuple[str, float] = ("", 0.0)  # the last thing spoken and when it ended (0 = it is being said now)


on_level: Callable[[float | None], None] | None = None  # how loud Jarvis is right now, for the globe; None when it falls silent
METER_S = 0.06


def loudness(wav: bytes) -> list[float]:
    """How loud each moment of a clip is, 0 to 1."""
    import numpy as np

    with wave.open(io.BytesIO(wav)) as f:
        pcm = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32) / 32768
        step = max(1, int(f.getframerate() * f.getnchannels() * METER_S))
    return [min(1.0, float(np.sqrt(np.mean(pcm[i:i + step] ** 2))) * 5) for i in range(0, len(pcm), step)]


def _meter(wav: bytes, silent: threading.Event) -> None:
    try:
        levels = loudness(wav)
    except Exception:  # noqa: BLE001 - some cloud voices send another format: no movement, but the voice is heard
        return
    began = time.monotonic() + 0.05  # the player needs a moment to start
    while on_level and not silent.wait(METER_S):
        at = int((time.monotonic() - began) / METER_S)
        if at >= len(levels):
            break
        if at >= 0:
            on_level(levels[at])


def spoken_lately() -> str:
    """What is being said, or was until a moment ago: the microphone hears it too."""
    text, ended = _said
    return text if text and (ended == 0.0 or time.monotonic() - ended < 1.5) else ""


def talking() -> bool:
    """Something is being said, or is about to be."""
    return not _queue_end.is_set() or bool(_said[0] and _said[1] == 0.0)


def _wav_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav)) as f:  # counted, because a streamed file may claim any length in its header
            sound = len(f.readframes(f.getnframes()))
            return min(600.0, sound / float(f.getframerate() * f.getnchannels() * f.getsampwidth()))
    except Exception:  # noqa: BLE001 - not a WAV; PlaySound will not play it, so do not wait on it
        return 0.0


def play(wav: bytes, text: str = "", turn: int | None = None, more: bool = False) -> None:
    """Play a WAV through the default output. `text` is what it says; a `turn` that is over means it comes too late;
    `more` means that another clip of the same answer follows."""
    global _said, _held
    if not wav:
        return
    if turn is None:
        turn = stop()  # end the clip before this one, so the gate frees within milliseconds
    with _output_lock:
        with _turn_lock:
            if turn != _turn:
                return
        mine = _said = (text, 0.0)
        try:
            while wav:
                while _held and turn == _turn and time.monotonic() - _held < HOLD_S:
                    time.sleep(0.03)
                with _turn_lock:
                    if turn != _turn:
                        break
                    _held = 0.0
                    _cancel.clear()
                began = time.monotonic()
                _metered(wav)
                if turn != _turn or not _cancel.is_set():
                    break
                wav = _after(wav, time.monotonic() - began - 0.4)  # held: the rest, from a little before the last word
        finally:
            if _said is mine:
                _said = (text, time.monotonic())
            if on_level and (not more or turn != _turn):
                on_level(None)


def _metered(wav: bytes) -> None:
    """Play it, and let the globe and the microphone know what is heard."""
    silent = threading.Event()
    meter = threading.Thread(target=_meter, args=(wav, silent), name="jarvis-meter", daemon=True)
    try:
        clip = Clip(_as_heard(wav), 0.0)
    except Exception:  # noqa: BLE001 - some cloud voices send another format: it plays, but is not taken out
        clip = None
    meter.start()
    if clip:
        clip.start = time.monotonic()
        clips.append(clip)
    try:
        _sound(wav)
    finally:
        if clip:
            clip.end = time.monotonic()
        silent.set()
        meter.join(1)


def _as_heard(wav: bytes) -> Any:
    import numpy as np

    with wave.open(io.BytesIO(wav)) as f:
        rate, channels = f.getframerate(), f.getnchannels()
        pcm = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").reshape(-1, channels).mean(axis=1) / 32768
    size = int(len(pcm) * 16000 / rate)
    bands = np.fft.rfft(pcm)[:size // 2 + 1]
    return np.fft.irfft(bands, size) * (size / len(pcm))


def _after(wav: bytes, seconds: float) -> bytes:
    """What is left of a clip after so many seconds."""
    try:
        with wave.open(io.BytesIO(wav)) as f:
            params, step = f.getparams(), f.getnchannels() * f.getsampwidth()
            pcm = f.readframes(f.getnframes())
    except Exception:  # noqa: BLE001 - it cannot be cut: rather silent than the same sentence again
        return b""
    pcm = pcm[max(0, int(seconds * params.framerate)) * step:]
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setparams(params)
        f.writeframes(pcm)
    return out.getvalue() if pcm else b""


def _sound(wav: bytes) -> None:
    from . import host

    if not host.IS_WINDOWS:
        host.play_wav(wav, _cancel)
        return
    import os
    import tempfile
    import winsound

    # Synchronous PlaySound cannot be interrupted from another thread (the purge call just
    # blocks behind it), and SND_MEMORY|SND_ASYNC is refused outright - so play a temp file
    # asynchronously and wait on the cancel gate instead.
    fd, path = tempfile.mkstemp(prefix="jarvis-voice-", suffix=".wav")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(wav)
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT | winsound.SND_ASYNC)
        if _cancel.wait(_wav_seconds(wav) + 0.25):
            winsound.PlaySound(None, winsound.SND_ASYNC)  # barge-in: silence it now
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


MAX_SPOKEN = 900  # letters, about a minute; the rest of a long answer is there to be read
_END = re.compile(r"[.!?…]+[\"')\]*_]*\s+|\s*\n\s*")
_NOT_AN_END = re.compile(r"(?:^|\s)(?:\d+|[A-Za-z]|e\.g|i\.e|Mr|Mrs|Ms|Dr|St|vs|approx|No)\.$")


def finished(text: str) -> tuple[list[str], str]:
    """The sentences that are complete in a text that is still being written, and what is left of it. Code is not read out."""
    text = re.sub(r"```.*?```", "\n", text, flags=re.DOTALL)
    text, fence, code = text.partition("```")
    out, start = [], 0
    for m in _END.finditer(text):
        piece = text[start:m.end()].strip()
        if len(piece) < 12 or _NOT_AN_END.search(piece):  # "Sure." alone sounds clipped: it goes with the next sentence
            continue
        out.append(piece)
        start = m.end()
    return out, text[start:] + fence + code


Fallback = Callable[[str, int], None]  # says a text with the system voice, in the given turn, and returns when it has
_queue_end = threading.Event()  # set when the last answer or announcement that was begun has been said
_queue_end.set()


class Talk:
    """An answer that is spoken while it is still being written: one piece is heard while the next is made. It waits for
    what is being said before it, so a reminder does not cut off an answer. After a stop() its turn is over for good."""

    def __init__(self, settings: dict[str, Any], fallback: Fallback, turn: int | None = None) -> None:
        global _queue_end
        self._settings, self._voice, self._fallback = settings, settings.get("voice") or {}, fallback
        self._engine = str(self._voice.get("tts_engine") or "system")
        self._turn = _turn if turn is None else turn
        self._text, self._length = "", 0
        self._pieces: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._clips: queue.Queue[tuple[bytes, str] | None] = queue.Queue(maxsize=2)
        self._running = False
        self._before, self._done = _queue_end, threading.Event()
        _queue_end = self._done

    def feed(self, text: str) -> None:
        self._text += text
        if self._engine != "system":  # the system voice takes its time to start, so it says everything in one go
            ready, self._text = finished(self._text)
            for piece in ready:
                self._put(piece)

    def forget(self) -> None:
        """Leave out what is not a whole sentence yet: the text before a tool call, or of a stream that broke off."""
        self._text = ""

    def end(self) -> None:
        ready, rest = finished(self._text)
        self._text = ""
        for piece in [*ready, rest.partition("```")[0].strip()]:
            self._put(piece)
        if self._running:
            self._pieces.put(None)
        else:
            self._done.set()

    def _put(self, piece: str) -> None:
        piece = kokoro.tidy(re.sub(r"^[-•*]\s+", "", piece))  # without the mark of a list
        if not re.search(r"\w", piece) or self._length >= MAX_SPOKEN:
            return
        self._length += len(piece)
        self._pieces.put(piece + ("." if piece[-1].isalnum() else ""))  # a line without a full stop still ends there
        if not self._running:
            self._running = True
            threading.Thread(target=self._make, name="jarvis-voice-make", daemon=True).start()
            threading.Thread(target=self._play, name="jarvis-voice-play", daemon=True).start()

    def _make(self) -> None:
        """Turn the pieces into sound. What has piled up is made in one go, because that sounds more natural."""
        broken = self._engine == "system"
        piece = self._pieces.get()
        while piece is not None and self._turn == _turn:
            following: str | None = ""
            while following == "":
                try:
                    following = self._pieces.get_nowait()
                except queue.Empty:
                    break
                if following and len(piece) + len(following) < 160:
                    piece, following = f"{piece} {following}", ""
            wav = b""  # no sound: the system voice says it
            try:
                if not broken:
                    wav = synthesize(piece, self._engine, self._settings, str(self._voice.get("tts_cloud_model") or ""),
                                     str(self._voice.get("tts_cloud_voice") or ""))
            except Exception as exc:  # noqa: BLE001 - never leave the user without an answer
                log.warning("the chosen voice failed, using the system voice: %s", secrets.redact(str(exc))[:200])
                broken = True
            self._clips.put((wav, piece))
            piece = following if following != "" else self._pieces.get()
        self._clips.put(None)

    def _play(self) -> None:
        while self._turn == _turn and not self._before.wait(0.05):
            pass
        before = left = ""
        while clip := self._clips.get():
            wav, text = clip
            if self._turn != _turn:
                continue  # stopped: only empty the queue, so the maker is not left waiting
            if wav and not left:
                try:
                    play(wav, f"{before} {text}".strip(), self._turn, more=True)
                    before = text
                    continue
                except Exception as exc:  # noqa: BLE001 - no output device, or a sound the player does not know
                    log.warning("playing the voice failed, using the system voice: %s", secrets.redact(str(exc))[:200])
            left = f"{left} {text}".strip()  # from here on the system voice says all of it, in one go
        try:
            if left and self._turn == _turn:
                self._fallback(left, self._turn)
            elif before and on_level and self._turn == _turn:
                on_level(None)
        finally:
            self._done.set()  # whatever waits for silence must not wait for ever


def say(text: str, settings: dict[str, Any], fallback: Fallback) -> None:
    """Speak with the chosen engine without blocking; any failure falls back to the system voice."""
    talk = Talk(settings, fallback)
    talk.feed(text)
    talk.end()
