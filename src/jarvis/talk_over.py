"""Hearing somebody who talks while Jarvis is talking.

The microphone hears Jarvis's own voice from the loudspeakers. What was played is known, so how the room changes it can
be learned and taken out (a Kalman filter on blocks of the spectrum, after Enzner and Vary). What is left is the room, and
whoever talks in it. Measured on a MacBook at a normal volume: 20 dB less of Jarvis after some seconds, and a second
voice 6 dB below it was noticed within 0.4 seconds. Nothing is recorded.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

import numpy as np

RATE = 16_000
BLOCK = 256
PARTS = 24  # 384 ms: how late the sound may arrive, with the echo of the room
LOUDER_DB = 8.0  # than the room, to count as somebody talking
LEARN_FRAMES = 8  # of Jarvis before anything is judged: until then its own first words look like somebody else
ABOVE_ECHO_DB = 6.0  # than what is usually left of Jarvis
DOUBT = 0.01  # about the room once it has changed: enough to learn it again in some seconds
ALIGN_FRAMES = 6  # every clip is heard some milliseconds earlier or later than the last one: how long to look for that
SHIFT = 2400  # samples, 150 ms: how far to look
LINGERS_S = 0.6  # the room goes on for a moment after the last word


class EchoCanceller:
    def __init__(self) -> None:
        size = (PARTS, BLOCK + 1)
        self._played, self._room = np.zeros(size, complex), np.zeros(size, complex)
        self._doubt, self._rest = np.full(size, 0.1), np.full(BLOCK + 1, 1e-3)
        self._before = np.zeros(BLOCK)

    def shift(self, heard: Any, played: Any) -> int | None:
        """How many samples later than expected this is heard; None if it does not sound like the known room at all.
        `played` begins PARTS blocks before `heard`."""
        room = np.fft.irfft(self._room, axis=1)[:, :BLOCK].ravel()
        size = 2 * len(played)
        echo = np.fft.irfft(np.fft.rfft(played, size) * np.fft.rfft(room, size), size)[len(room):len(played)]
        like = np.fft.irfft(np.fft.rfft(heard, size) * np.fft.rfft(echo, size).conj(), size)
        like = np.concatenate([like[-SHIFT:], like[:SHIFT]]) / (np.linalg.norm(heard) * np.linalg.norm(echo) + 1e-9)
        best = int(like.argmax())
        return best - SHIFT if like[best] > 0.5 else None

    def again(self, played: Any | None) -> None:
        """The last PARTS + 1 blocks as they really were heard. None: the room has changed."""
        if played is None:
            self._doubt = np.maximum(self._doubt, DOUBT)
            return
        blocks = played.reshape(-1, BLOCK)
        self._played = np.fft.rfft(np.concatenate([blocks[:-1], blocks[1:]], axis=1), axis=1)[::-1].copy()
        self._before = blocks[-1]

    def __call__(self, heard: Any, played: Any, learn: bool = True) -> tuple[Any, Any]:
        """One block of each, -1 to 1. Returns what is left, and how Jarvis must have sounded."""
        self._played = np.roll(self._played, 1, axis=0)
        self._played[0] = np.fft.rfft(np.concatenate([self._before, played]))
        self._before = played
        echo = np.fft.irfft((self._played * self._room).sum(axis=0))[BLOCK:]
        left = heard - echo
        if not learn:
            return left, echo
        error = np.fft.rfft(np.concatenate([np.zeros(BLOCK), left]))
        self._rest = 0.9 * self._rest + 0.1 * np.abs(error) ** 2  # loud when somebody else talks: then little is learned
        power = np.abs(self._played) ** 2
        step = self._doubt / ((power * self._doubt).sum(axis=0) + 2 * self._rest + 1e-10)
        change = np.fft.irfft(step * self._played.conj() * error, axis=1)
        change[:, BLOCK:] = 0
        self._room = 0.9995 * (self._room + np.fft.rfft(change, axis=1))
        self._doubt = 0.999 * (1 - 0.5 * step * power) * self._doubt + 0.001 * np.abs(self._room) ** 2
        return left, echo


def _loudness(sound: Any) -> float:
    """In dB, between 190 and 4000 Hz: without the hum of a fan."""
    bands = np.fft.rfft(sound.reshape(-1, BLOCK) * np.hanning(BLOCK), axis=1)[:, 3:64]
    return float(10 * np.log10(np.mean(np.abs(bands) ** 2) + 1e-12))


class TalkOver:
    """Takes Jarvis's voice out of the microphone's sound, and says whether somebody else talks."""

    def __init__(self, voice: Callable[[Any], float]) -> None:
        self._voice = voice  # how likely a frame holds a human voice
        self._cancel = EchoCanceller()
        self._learned = self._worse = 0
        self._heard = 0  # samples so far: the microphone's own clock
        self._began: float | None = None  # when that clock stood at 0
        self._lately = np.zeros(0)  # the last sound of the microphone, to line up a new clip
        self._new: Any = None  # the clip that is still to be lined up, and how much of it was heard so far
        self._new_frames = 0
        self._hits: deque[bool] = deque(maxlen=5)
        self._floor: deque[float] = deque(maxlen=60)
        self._left: deque[float] = deque(maxlen=25)  # how much of Jarvis is left, in dB: little once the room is known

    def __call__(self, samples: Any, now: float, clips: Iterable[Any], lost: bool = False) -> tuple[Any, bool]:
        size = len(samples)
        start = now - size / RATE
        if self._began is None or lost:
            self._began = start - self._heard / RATE
        # A busy computer hands the sound over late, never early: the earliest moment is the true one.
        self._began = min(self._began + 2e-5, start - self._heard / RATE)
        at, self._heard = self._heard, self._heard + size
        clips = [c for c in list(clips) if now < c.end + LINGERS_S]
        for clip in clips:
            if clip.at is None:
                clip.at = round((clip.start - self._began) * RATE)
                self._new, self._new_frames = clip, 0
        on, played = bool(clips), self._between(clips, at, at + size)
        heard = samples.astype(np.float64) / 32768
        self._lately = np.concatenate([self._lately, heard])[-(ALIGN_FRAMES + 2) * size:]
        if not on:
            self._floor.append(_loudness(heard))
            self._hits.clear()
            return samples, False
        speaks = bool(np.mean(played ** 2) > 1e-5)
        aligning = self._new is not None and self._learned > 3 * LEARN_FRAMES
        if aligning:
            self._new_frames += speaks
            if self._new_frames > ALIGN_FRAMES:
                self._line_up(clips, at + size)
                played, aligning = self._between(clips, at, at + size), False
        blocks = [self._cancel(heard[i:i + BLOCK], played[i:i + BLOCK], not aligning) for i in range(0, size, BLOCK)]
        left, echo = (np.concatenate(part) for part in zip(*blocks, strict=True))
        self._worse = 0 if np.mean(left ** 2) <= 2 * np.mean(heard ** 2) + 1e-7 else self._worse + 1
        if self._worse > 12:  # a second of making things worse, not a gap between two words: learn the room anew
            self._cancel, self._learned, self._worse = EchoCanceller(), 0, 0
            left, echo = heard, played
        self._learned += speaks
        better = np.mean(left ** 2) <= np.mean(heard ** 2)  # not so just after the volume was turned down
        clean = (np.clip(left, -1, 1) * 32767).astype(np.int16) if better else samples
        loud, of_jarvis = _loudness(left), _loudness(echo)
        self._floor.append(loud)
        room = float(np.percentile(self._floor, 15))
        usual = float(np.median(self._left)) if len(self._left) > 5 else 0.0
        somebody = self._voice(clean) > 0.6 and self._learned > LEARN_FRAMES and not aligning
        self._hits.append(somebody and loud > room + LOUDER_DB and loud - of_jarvis > usual + ABOVE_ECHO_DB)
        if of_jarvis > room + 3 and not aligning:
            self._left.append(loud - of_jarvis)
        return clean, sum(self._hits) >= 4

    @staticmethod
    def _between(clips: list[Any], start: int, end: int) -> Any:
        """What the loudspeakers played in this part of the microphone's clock."""
        out = np.zeros(end - start)
        for clip in clips:
            sound = clip.pcm if clip.end == float("inf") else clip.pcm[:max(0, int((clip.end - clip.start) * RATE))]
            a, b = max(start, clip.at), min(end, clip.at + len(sound))
            if a < b:
                out[a - start:b - start] += sound[a - clip.at:b - clip.at]
        return out

    def _line_up(self, clips: list[Any], end: int) -> None:
        """Enough of the new clip was heard to see how late it is. `end`: of the frame that is being looked at."""
        late = self._cancel.shift(self._lately, self._between(clips, end - len(self._lately) - PARTS * BLOCK, end))
        if late is None:
            self._cancel.again(None)
            self._left.clear()
        else:
            self._new.at += late
            before = end - len(self._lately) // (ALIGN_FRAMES + 2)
            self._cancel.again(self._between(clips, before - (PARTS + 1) * BLOCK, before))
        self._new = None
