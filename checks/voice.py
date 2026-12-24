"""Lets Jarvis hear its own voice, as files: the voice speaks, the listener looks for "Hey Jarvis", Whisper writes down
the words. No sound is played and no microphone is used.

    uv run python checks/voice.py
"""

import io
import time
import wave

import numpy as np

from jarvis import kokoro, wake

LINES = ["Hey Jarvis, open BeeDee in Cursor.", "Hey Jarvis, start metro for the beedee web app.", "Hey Jarvis, ask Claude to fix the crash on the login screen.",
         "Hey Jarvis, what is my ping?", "Close Discord and start Valorant.", "The weather is nice today, let us go outside."]


def at_16k(wav: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav)) as f:
        pcm = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32)
        rate = f.getframerate()
    n = int(len(pcm) * 16000 / rate)
    return np.interp(np.arange(n) * rate / 16000, np.arange(len(pcm)), pcm).astype(np.int16)


kokoro.download()
listener = wake.load_model()
began = time.perf_counter()
whisper = wake.load_stt()
print(f"Whisper ready after {time.perf_counter() - began:.1f} s")
for voice in ("bm_george", "bf_emma"):
    for line in LINES:
        began = time.perf_counter()
        wav = kokoro.synthesize(line, voice)
        spoke = time.perf_counter() - began
        pcm = at_16k(wav)
        padded = np.concatenate([np.zeros(16000, np.int16), pcm, np.zeros(16000, np.int16)])
        listener.reset()
        best = max(max(listener.predict(padded[i:i + wake.FRAME]).values()) for i in range(0, len(padded) - wake.FRAME, wake.FRAME))
        began = time.perf_counter()
        heard = wake.transcribe(whisper, padded.astype(np.float32) / 32768)
        print(f"{voice} {len(pcm) / 16000:.1f} s of speech in {spoke:.1f} s | name {best:.2f} | heard in {time.perf_counter() - began:.1f} s: {heard}  <- {line}")
