"""Wake word: say "Jarvis" and the HUD comes forward (FR-V5), optionally with a command ("Jarvis, open Chrome").

Two local stages listen to the default microphone. Nothing is recorded to disk or sent anywhere.

1. Fast path — openWakeWord (ONNX) scores every 80 ms frame. It was trained on "hey Jarvis" and fires
   almost instantly on that phrase, but measurements showed plain "Jarvis" is unreliable in room noise.
2. Speech path — a small voice detector cuts the audio into utterances and a small local Whisper model
   transcribes each one. If the text contains "Jarvis" anywhere, Jarvis wakes and the rest of what
   was said becomes the request. Measured on synthesized speech at 0, -30 and -40 dB with noise: "Jarvis" and
   "Jarvis, open Chrome" recognised every time; "Travis…", "service", "harvest" never matched.

The request after the name is heard by two models (see ears.py). While Jarvis itself is talking, what the microphone
picks up of its own voice is taken out (see talk_over.py). In a conversation somebody can then simply talk over it: Jarvis
falls silent, listens to what it was, and either takes it as the next request or goes on where it was.

Transcripts of speech that does not contain the wake word are discarded immediately and never logged.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import sys
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import ears, hearing, playing
from .config import DATA_DIR
from .talk_over import TalkOver
from .voice_training import apply_corrections
from .voiceprint import Voiceprint, path_for, trim

log = logging.getLogger(__name__)

MODELS_DIR = DATA_DIR / "wake"
STT_DIR = DATA_DIR / "stt"
STT_MODEL = "base.en"  # tiny.en missed an accented "Jarvis" about 40 times in a row in real use
SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms, the frame size the wake model expects
COOLDOWN_S = 2.0  # after a wake, ignore further triggers for this long (the same word reaching another path)
FINAL_WINDOW_S = 12.0  # how long after an early wake the end of that utterance may still arrive
VERIFY_SCORE = 0.10  # a faint match on the wake model: check the last moments of audio right away
BACKED_SCORE = 0.12  # the wake model half-heard "hey Jarvis": the words then only need to look roughly right
# Set JARVIS_WAKE_DEBUG=1 to log what short phrases were heard as (for diagnosing a missed wake). Off by default:
# normally no words are ever logged.
DEBUG_HEARD = os.environ.get("JARVIS_WAKE_DEBUG") == "1"
EARLY_FRAMES = 9  # ~0.7 s into an utterance, transcribe what there is so the name is caught before it ends
RING_FRAMES = 24  # ~1.9 s of recent audio kept in memory for those checks
LISTEN_WINDOW_S = 10.0  # default: how long Jarvis keeps listening after its name (Settings: 5-30 s)
LISTEN_PAUSE_S = 1.2  # default: act sooner once the user has been quiet this long (0 = always use the full window)
LOOKBACK_S = 6.0  # "open the calculator… Jarvis": a sentence finished this recently before the name is the request
FOLLOW_WINDOW_S = 300.0  # in a conversation: go back to sleep after this long without a word
LISTEN_OVERRUN_S = 6.0  # if the user is mid-sentence when the window ends, let them finish (up to this long)
PARTIAL_EVERY_FRAMES = 11  # refresh the live transcript about every 0.9 s
SILENCE_PEAK = 3  # of 32767: only true digital silence (a muted or blocked device) counts
SILENCE_AFTER_S = 8.0
STATS_EVERY_S = 20.0
_REQUIRED = ("melspectrogram.onnx", "embedding_model.onnx")

# (confidence, text, stage):
#   "early"   — the name was just heard: acknowledge at once and start listening for the request.
#   "over"    — somebody talks over Jarvis, which waits in the middle of its sentence: the request is being heard.
#   "nothing" — it was no request after all: Jarvis goes on.
#   "partial" — words recognised so far while the user is still speaking (for the live display).
#   "final"   — the request is complete; `text` is the command ("" only when listening mode is off).
#   "ended"   — listening closed without a request (the user said the name and then nothing).
WakeHandler = Callable[[float, str, str], None]


def _model_files() -> tuple[Path, Path, Path] | None:
    word = sorted(MODELS_DIR.glob("hey_jarvis*.onnx"))
    if not word or not all((MODELS_DIR / n).is_file() for n in _REQUIRED):
        return None
    return word[-1], MODELS_DIR / _REQUIRED[0], MODELS_DIR / _REQUIRED[1]


def ensure_models() -> tuple[Path, Path, Path]:
    """Fetch the three small wake-model files (about 4 MB) on first use."""
    files = _model_files()
    if files:
        return files
    from openwakeword import utils

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    utils.download_models(["hey_jarvis"], target_directory=str(MODELS_DIR))
    files = _model_files()
    if not files:
        raise RuntimeError("the wake-word model could not be downloaded")
    return files


def load_model() -> Any:
    from openwakeword.model import Model

    word, melspec, embedding = ensure_models()
    return Model(wakeword_models=[str(word)], inference_framework="onnx",
                 melspec_model_path=str(melspec), embedding_model_path=str(embedding))


def load_stt(name: str = STT_MODEL) -> Any:
    """English speech model (about 145 MB, downloaded once into data/stt)."""
    from faster_whisper import WhisperModel

    STT_DIR.mkdir(parents=True, exist_ok=True)
    return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4, download_root=str(STT_DIR))


# How speech models spell "Jarvis" for different voices and accents. Anything within one letter of
# "jarvis" is also accepted (see _is_name), and the user can teach further spellings by calibrating.
NAME_SPELLINGS = frozenset({
    "jarvis", "jervis", "jarvus", "jarves", "jarvas", "jarviss", "jarvish", "jarviz", "jarwis", "javis",
    "jarvice", "jarvys", "jarvies", "jarbis", "jarfis", "jorvis", "jurvis", "charvis", "djarvis", "zarvis",
})
_NOT_NAMES = frozenset({"travis", "jarvik", "marvin", "service", "nervous", "harvest", "jars", "jarring",
                        "jeeves", "chafes", "chavez", "javas", "jobs", "jabs"})
# The sound of the name rather than its spelling: j/ch, an open vowel, an optional r/n/l, v/b/f, a vowel, s.
# Covers what speech models write for accented voices ("Janvas", "Jarbis", "Charvis", "Jaavis", "Jalvis").
_NAME_SOUND = re.compile(r"^(?:j|dj|zh|ch)[aeou]+h?[rnl]{0,2}[vbf]+[aeiouy]+(?:s|ss|z|sh|ce|se|x)$")
# The name written as two words ("jar this", "jar vis"), keyed by the first word.
_SPLIT_NAMES = {"jar": {"vis", "this", "viss", "vice", "wis", "bis", "fis", "us"},
                "char": {"vis", "this", "vice"}, "ja": {"vis", "vice"}, "jah": {"vis", "vice"},
                "jarv": {"is", "us"}, "jarve": {"is", "us"}}
_GREETINGS = frozenset({"hey", "hi", "hello", "ok", "okay", "yo", "hay", "a", "eh", "oh"})
_WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")


def _within_one_edit(word: str, target: str = "jarvis") -> bool:
    if word == target:
        return True
    if abs(len(word) - len(target)) > 1:
        return False
    if len(word) == len(target):
        return sum(a != b for a, b in zip(word, target, strict=True)) == 1
    short, long = (word, target) if len(word) < len(target) else (target, word)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _is_name(word: str) -> bool:
    word = word.lower()
    word = word.removesuffix("'s")
    if word in _NOT_NAMES:
        return False
    if word in NAME_SPELLINGS or (len(word) >= 5 and word[0] in "jgc" and _within_one_edit(word)):
        return True
    return 5 <= len(word) <= 9 and _NAME_SOUND.match(word) is not None


def normalise_phrase(text: str) -> str:
    """Lower-case words only, single-spaced: the form aliases are stored and compared in."""
    return " ".join(m.group(0).lower() for m in _WORD_RE.finditer(text))


JARVIS = "jarvis"
# What this assistant is called, in the form of `normalise_phrase`. With two computers in one room each has its own name.
# ponytail: one assistant per program, so one name for the module; pass it along if that ever changes.
_called = JARVIS


def called(name: str) -> str:
    """The spoken form of the name in the settings, or "" for one that cannot be listened for (digits, other scripts)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name.replace(".", "")) if not unicodedata.combining(c))
    if not re.fullmatch(r"[A-Za-z' -]+", plain):
        return ""
    phrase = normalise_phrase(plain)
    words = phrase.split()
    if len(phrase.replace(" ", "")) < 3 or len(words) > 3 or set(words) <= _GREETINGS or hearing.is_stop(phrase) and phrase != JARVIS:
        return ""
    return phrase


def answer_to(settings: dict[str, Any]) -> str:
    return called(str(settings.get("assistant_name") or "")) or JARVIS


def _like(word: str, target: str) -> bool:
    if target == JARVIS:
        return _is_name(word)
    return word == target or len(target) >= 5 and word[:1] == target[0] and _within_one_edit(word, target)


def _own_name(lowered: list[str], i: int) -> int:
    """How many words the chosen name takes up here, 0 if it is not here. Speech models split and join names freely."""
    target = _called.split()
    for span in (len(target), len(target) + 1, len(target) - 1):
        part = lowered[i:i + span]
        if not part or len(part) < span:
            continue
        part[-1] = part[-1].removesuffix("'s")
        if "".join(part) == "".join(target) or span == len(target) and all(map(_like, part, target)):
            return span
    return 0


def _addressed(text: str, words: list[re.Match[str]], i: int) -> bool:
    """A chosen name can be an everyday word ("remind me on Friday"): it counts where one calls somebody."""
    return i == 0 or words[i - 1].group(0).lower() in _GREETINGS - {"a", "eh", "oh"} or \
        any(c in ",.!?;:" for c in text[words[i - 1].end():words[i].start()])


def for_somebody_else(text: str) -> bool:
    """"Hey Friday, …" while this one is not called Friday: the other computer in the room is meant."""
    if _name_at(text):
        return False
    first = _WORD_RE.search(text)
    return re.match(r"\W*(?:[Hh]ey|[Hh]i|[Hh]ello),? (?!I\b)[A-Z][a-z]", text) is not None or \
        _called != JARVIS and first is not None and _is_name(first.group(0))


def _name_at(text: str, aliases: tuple[str, ...] = ()) -> tuple[int, int] | None:
    """Where the name stands in the text, with a greeting before it: (start, end)."""
    words = list(_WORD_RE.finditer(text))
    lowered = [w.group(0).lower() for w in words]
    if _called != JARVIS:
        for i in range(len(lowered)):
            learned = [len(a.split()) for a in aliases if lowered[i:i + len(a.split())] == a.split()]
            span = _own_name(lowered, i) or (learned[0] if learned else 0)
            if span and _addressed(text, words, i):
                return words[i - 1 if i >= 1 and lowered[i - 1] in _GREETINGS else i].start(), words[i + span - 1].end()
        return None
    for i, word in enumerate(lowered):
        spans = [len(a.split()) for a in aliases if a.split() and lowered[i:i + len(a.split())] == a.split()]
        span = spans[0] if spans else 1 if _is_name(word) else 0
        if not span and i + 1 < len(lowered) and lowered[i + 1] in _SPLIT_NAMES.get(word, ()):
            span = 2
        if span:
            return words[i - 1 if i >= 1 and lowered[i - 1] in _GREETINGS else i].start(), words[i + span - 1].end()
    return None


def without_own_voice(text: str, saying: str, aliases: tuple[str, ...] = (), called: bool = False) -> str:
    """Jarvis was talking when its name was called, and the microphone heard both: keep what begins with the name.
    `called`: the name was heard by its sound, so its own sentences go even if the name is not among the words."""
    at = _name_at(text, aliases)
    if at is None and called:
        sentences = re.split(r"(?<=[.?!]) +", text)
        while sentences and hearing.is_echo(sentences[0], saying):
            sentences.pop(0)
        return " ".join(sentences)
    return text[at[0]:] if at and hearing.is_echo(text[:at[0]], saying) else text


def find_wake(text: str, aliases: tuple[str, ...] = ()) -> tuple[bool, str]:
    """Does the transcript contain the wake word, and what is being asked?

    The name may come anywhere: "Jarvis, open Chrome", "open Chrome, Jarvis" and "can you, Jarvis, open
    Chrome" all give the request "open Chrome" (the name and a greeting before it are taken out).
    `aliases` are extra spellings learned from the user's own voice (normalised phrases of 1-3 words).
    """
    at = _name_at(text, aliases)
    if at is None:
        return False, ""
    before, after = text[:at[0]], text[at[1]:].removeprefix("'s")
    before, after = before.strip(" .,!?;:-"), after.strip(" .,!?;:-")
    command = f"{before} {after}" if before and after else before or after
    return True, re.sub(r"\s+", " ", command).strip(" .,!?;:-")


def says_stop(text: str, saying: str = "") -> bool:
    """`saying`: what Jarvis is saying meanwhile. Its own "By noon" is no "bye"; the word "stop" always counts."""
    woke, rest = find_wake(text)
    return (hearing.is_stop(text) and ("stop" in text.lower() or not hearing.is_echo(text, saying, True))
            or woke and hearing.is_stop(rest))


def loose_wake(text: str) -> tuple[bool, str]:
    """A forgiving match, used only when the wake model itself half-recognised "hey Jarvis" in the same audio.

    Idle speech scores about 0.00-0.02 on that model and an accented "hey Jarvis" 0.14-0.45, so the score is
    most of the evidence; the words only have to be compatible: a short phrase, or a j/ch/g/y/z word near the start.
    """
    words = list(_WORD_RE.finditer(text))
    lowered = [w.group(0).lower() for w in words]
    if not lowered:
        return False, ""
    for i, word in enumerate(lowered[:3]):
        near = word[0] == _called[0] if _called != JARVIS else word[0] in "jgyz" or word.startswith(("ch", "dj"))
        if len(word) >= 4 and word not in _NOT_NAMES and near:
            return True, re.sub(r"\s+", " ", text[words[i].end():]).strip(" .,!?;:-")
    return (True, "") if len(lowered) <= 3 else (False, "")


def match_wake(text: str, aliases: tuple[str, ...], hint: float) -> tuple[bool, str]:
    """The name by its words; failing that, by the wake model's score plus roughly compatible words."""
    woke, command = find_wake(text, aliases)
    if not woke and hint >= BACKED_SCORE:
        return loose_wake(text)
    return woke, command


def request_in(text: str, aliases: tuple[str, ...] = (), other: str = "") -> tuple[bool, str]:
    """The same for a sentence that is known to begin with the name, which may be misheard ("Travis, open Chrome").

    `other` is a second transcript of the same audio that may have left the name out."""
    woke, command = find_wake(text, aliases)
    if woke:
        return True, command
    words, rest = normalise_phrase(text).split(), normalise_phrase(other).split()
    if rest and len(words) - len(rest) in (1, 2) and words[-len(rest):] == rest:
        return True, other
    # The model that knows what to expect writes the request without the name ("Jarvis, open Chrome" -> "Open Chrome").
    if words == rest and (len(words) > 2 or ears.known(text)):
        return True, text
    return loose_wake(text) if len(words) > 3 else (False, "")


def transcribe(stt: Any, pcm: Any, hint: str = "") -> str:
    """int16 mono 16 kHz → text. The level is normalised first because laptop array mics are very quiet."""
    import numpy as np

    audio = pcm.astype(np.float32)
    audio = audio / max(1.0, float(np.abs(audio).max())) * 0.6
    # No hint while listening for the name: measured on base.en, either one makes the model treat a leading "Jarvis" as
    # already said and drop it ("Jarvis, good morning" -> "Good morning"), which defeats the wake word.
    beam = 5 if len(audio) < SAMPLE_RATE * 3 else 2  # short clips are cheap: search harder for the right words
    segments, _info = stt.transcribe(audio, language="en", beam_size=beam, vad_filter=False,
                                     condition_on_previous_text=False, without_timestamps=True,
                                     initial_prompt=hint or None)
    return " ".join(s.text.strip() for s in segments).strip()


class SpeechDetector:
    """How likely it is that a frame holds a human voice: Silero, the tiny model that comes with faster-whisper.

    It replaced a loudness test, which took a fan or an open microphone for one endless sentence."""

    WINDOW, CONTEXT = 512, 64  # samples: the sizes the model was made for

    def __init__(self) -> None:
        import numpy as np
        from faster_whisper.vad import get_vad_model

        self._np = np
        self._session = get_vad_model().session
        self._h = self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._rest = np.zeros(self.CONTEXT, dtype=np.float32)
        self._peak = 0.0
        self._last = 0.0

    def __call__(self, samples: Any) -> float:
        np = self._np
        self._peak = max(float(np.abs(samples.astype(np.float32)).max()), self._peak * 0.98)
        gain = min(4.0, max(1.0, 8000.0 / max(self._peak, 1.0)))  # a soft voice on a quiet laptop microphone
        audio = np.concatenate([self._rest, samples.astype(np.float32) / 32768.0 * gain])
        at, best = 0, 0.0
        while at + self.CONTEXT + self.WINDOW <= len(audio):
            out, self._h, self._c = self._session.run(
                None, {"input": audio[None, at:at + self.CONTEXT + self.WINDOW], "h": self._h, "c": self._c})
            best = max(best, float(np.asarray(out).reshape(-1)[0]))
            at += self.WINDOW
        self._rest = audio[at:]
        self._last = best if at else self._last
        return self._last


class SpeechSegmenter:
    """Cuts a stream of 80 ms frames into utterances: from the first frames with a voice until it has been quiet."""

    START_FRAMES = 2      # consecutive frames with a voice that begin an utterance
    END_FRAMES = 8        # 640 ms of quiet ends it
    MAX_FRAMES = 75       # 6 s cap
    MIN_SPEECH_FRAMES = 3
    PRE_ROLL = 5          # frames kept from before the start so the first consonant is not clipped
    BEGIN, GO_ON = 0.5, 0.35  # how sure the detector must be: a little less once somebody is talking

    def __init__(self, detector: Callable[[Any], float] | None = None) -> None:
        self._voice = detector or SpeechDetector()
        self.noise = 12.0  # the room's own level: for the log, and left out of the live level
        self._pre: deque[Any] = deque(maxlen=self.PRE_ROLL)
        self._frames: list[Any] = []
        self._loud = 0
        self._quiet = 0
        self._speech = 0
        self.silence = 0  # frames since a voice was last heard
        self.active = False

    def frames_so_far(self) -> int:
        return len(self._frames) if self.active else 0

    def partial(self) -> Any | None:
        """The utterance in progress, for an early look before the speaker has finished."""
        import numpy as np

        return np.concatenate(self._frames) if self.active and self._frames else None

    def take(self) -> Any | None:
        """The same, and the utterance ends here: its words must not come back in a later one."""
        so_far = self.partial()
        self.active, self._frames, self._speech, self._quiet = False, [], 0, 0
        return so_far

    def begin(self, frames: list[Any]) -> None:
        """Somebody is known to be talking, since these frames."""
        self.active, self._frames, self._speech, self._quiet = True, list(frames), self.MIN_SPEECH_FRAMES, 0

    def feed(self, samples: Any, rms: float) -> Any | None:
        """Returns a finished utterance (int16 array) or None."""
        import numpy as np

        loud = self._voice(samples) > (self.GO_ON if self.active else self.BEGIN)
        self.silence = 0 if loud else self.silence + 1
        if not self.active:
            if loud:
                self._loud += 1
            else:
                self._loud = 0
                self.noise += (rms - self.noise) * 0.05
            self._pre.append(samples.copy())
            if self._loud >= self.START_FRAMES:
                self.active = True
                self._frames = list(self._pre)
                self._speech, self._quiet = self._loud, 0
                self._pre.clear()
                self._loud = 0
            return None
        self._frames.append(samples.copy())
        if loud:
            self._speech += 1
            self._quiet = 0
        else:
            self._quiet += 1
        if self._quiet >= self.END_FRAMES or len(self._frames) >= self.MAX_FRAMES:
            frames, speech = self._frames, self._speech
            self.active, self._frames, self._speech, self._quiet = False, [], 0, 0
            if speech >= self.MIN_SPEECH_FRAMES:
                return np.concatenate(frames)
        return None


class WakeListener:
    """Owns the microphone thread and the transcriber thread. `apply` starts, stops or retunes them."""

    def __init__(self, on_wake: WakeHandler, on_status: Callable[[], None] | None = None) -> None:
        self._on_wake = on_wake
        self._on_status = on_status
        self._thread: threading.Thread | None = None
        self._stt_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._utterances: queue.Queue[Any] = queue.Queue(maxsize=8)
        self._last_fire = 0.0
        self._fire_lock = threading.Lock()
        self.threshold = 0.5
        self.state = "off"  # off | starting | listening | error
        self.error = ""
        self.device = ""
        self.speech = "off"  # off | loading | ready | unavailable — the speech path that hears plain "Jarvis"
        self.last_score = 0.0
        self.peak_score = 0.0  # best fast-path match in the last few seconds (shown in Settings for tuning)
        self.level = 0.0  # microphone input level, 0..1
        self.silent = False  # the microphone has delivered digital silence for a while: muted or blocked
        self.wakes = 0
        self.utterances = 0  # how many utterances the speech path has examined this session
        self.aliases: tuple[str, ...] = ()  # extra spellings of the name learned from the user's voice
        self.model_name = STT_MODEL  # the speech model that suits this user's voice (chosen by voice training)
        self.corrections: dict[str, str] = {}  # words this voice is misheard as → the intended word
        self._training: Callable[[Any, str], None] | None = None  # set while a training run is reading
        self._calibration: dict[str, Any] | None = None
        self._early_at = 0.0  # when the current utterance's early wake fired (0 = none pending)
        self._over = ""  # what Jarvis was saying when its name was called
        self.capture_enabled = True  # after the name, keep listening for the whole request (like a phone assistant)
        self.listen_window = LISTEN_WINDOW_S
        self.listen_pause = LISTEN_PAUSE_S
        self._capture_until = 0.0  # when the listening window closes; 0 = not listening for a request
        self._capture_parts: list[str] = []  # everything said since the name, one entry per utterance
        self.following = False  # this window was opened by a conversation, not by the name
        self._restart = False  # the microphone thread is to forget the sound so far: it was not meant for Jarvis
        self._mid_sentence = False  # somebody is talking right now
        self._window = 0  # counts the listening windows: what was said before one opened is not part of the request
        self._capture_closing = False  # a "close" marker is already queued behind the pending utterances
        self.on_level: Callable[[float], None] | None = None  # microphone level while listening for a request
        self.near_misses: deque[str] = deque(maxlen=6)  # phrases the wake model half-recognised (memory only)
        self.request_stt: Callable[[Any], str] | None = None  # a cloud engine for the request (never for the name)
        self._recent: tuple[float, str] = (0.0, "")  # the last thing said before the name (memory only, a few seconds)
        self.voiceprint = Voiceprint()  # the owner's own way of saying the name, matched by sound (see voiceprint.py)
        self.names: Callable[[], list[str]] = list  # the owner's projects: words to expect in a request
        self.spoken: Callable[[], str] = str  # what Jarvis is saying right now, or was a moment ago
        self.on_stop: Callable[[], None] | None = None  # "stop" was said to Jarvis
        self.engaged: Callable[[], bool] = bool  # a conversation is on, so a "stop" without the name is meant for Jarvis
        self.clips: Callable[[], Any] = tuple  # what the loudspeakers were given lately (speech.Clip)
        self.may_cut_in: Callable[[], bool] = bool  # a conversation is on, and no question is open that a "yes" would answer
        self.on_hold: Callable[[bool], bool] | None = None  # Jarvis is to fall silent for a moment, or to go on
        self._cut = ""  # somebody talks over Jarvis: "hearing" | "weighing" what it was; "" = nobody
        self._cut_in = False  # this window was opened by that
        self._no_cut_until = 0.0
        self._second: Callable[[Any], str] | None = None  # the stronger model for the request (see ears.py)

    def live(self) -> dict[str, float] | None:
        """Mic level and recent best match while listening; None otherwise."""
        if self.state != "listening":
            return None
        return {"level": round(self.level, 3), "score": round(self.peak_score, 3)}

    def status(self) -> dict[str, Any]:
        return {"state": self.state, "error": self.error, "device": self.device, "wakes": self.wakes,
                "silent": self.silent and self.state == "listening", "speech": self.speech,
                "utterances": self.utterances, "near_misses": list(self.near_misses),
                "voiceprint": len(self.voiceprint.templates)}

    def apply(self, enabled: bool, sensitivity: float, aliases: tuple[str, ...] | list[str] = (),
              model: str = STT_MODEL, corrections: dict[str, str] | None = None, name: str = JARVIS) -> None:
        global _called
        if name != _called:
            _called = name
            self.near_misses.clear()
            if self.speech == "ready":  # otherwise it is loaded with the speech model
                self.voiceprint = Voiceprint.load(path_for(name))
        self.aliases = tuple(a for a in (normalise_phrase(x) for x in aliases) if a)
        self.corrections = dict(corrections or {})
        if model != self.model_name:
            self.model_name = model
            if self._thread is not None and self._thread.is_alive():
                self.stop()  # restart below with the new speech model
        # Sensitivity 0..1 from Settings maps to the fast path's score threshold: higher sensitivity, lower bar.
        self.threshold = min(0.9, max(0.15, 1.0 - float(sensitivity)))
        running = self._thread is not None and self._thread.is_alive()
        if enabled and not running:
            self.hush()  # a window left behind by a microphone that failed
            self._stop = threading.Event()
            self._utterances = queue.Queue(maxsize=8)
            self._set("starting")
            self._thread = threading.Thread(target=self._run, args=(self._stop,), name="jarvis-wake", daemon=True)
            self._stt_thread = threading.Thread(target=self._run_stt, args=(self._stop, self._utterances),
                                                name="jarvis-wake-stt", daemon=True)
            self._thread.start()
            self._stt_thread.start()
        elif not enabled and running:
            self.stop()

    def stop(self) -> None:
        self._stop.set()  # first, so that no new listening window opens behind it
        self.hush()
        threads = [self._thread, self._stt_thread]
        self._thread = self._stt_thread = None
        for thread in threads:
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=4)
        self.speech = "off"
        self._second = None  # half a gigabyte: a game or the language model can use it better
        self._set("off")

    def set_training(self, handler: Callable[[Any, str], None] | None) -> bool:
        """Route utterances to a voice-training run instead of wake detection (None restores normal listening)."""
        if handler is not None and (self.state != "listening" or self.speech != "ready"):
            return False
        self._training = handler
        return True

    def calibrate(self, on_done: Callable[[list[str]], None], count: int = 5, timeout: float = 30.0) -> bool:
        """Collect what the recognizer hears for the next few phrases, at the user's explicit request.

        While calibrating, phrases do not wake Jarvis; their transcripts are handed to `on_done` so the user can
        see how their "Jarvis" is being spelled and accept those spellings as aliases.
        """
        if self.state != "listening" or self.speech != "ready" or self._calibration is not None:
            return False
        self._calibration = {"heard": [], "clips": [], "left": count, "until": time.monotonic() + timeout,
                             "done": on_done}
        return True

    def _learn_voice(self, clips: list[Any]) -> None:
        """Turn the recordings from "Teach Jarvis your voice" into sound templates (kept as vectors, not audio)."""
        try:
            learned = Voiceprint.enrol(clips, keep=self.voiceprint.templates)
            if len(learned.templates) >= 2:
                learned.save(path_for(_called))
                self.voiceprint = learned
                log.info("voiceprint: %d templates, threshold %.3f", len(learned.templates), learned.threshold)
        except Exception:
            log.exception("voiceprint enrolment failed")

    def forget_voice(self) -> None:
        Voiceprint.clear(path_for(_called))
        self.voiceprint = Voiceprint()
        self._notify()

    def _by_sound(self, stt: Any, pcm: Any) -> tuple[bool, str]:
        """The owner's name by sound. Returns (matched, the rest of what was said)."""
        found = self.voiceprint.match(pcm) if self.voiceprint else None
        if DEBUG_HEARD and self.voiceprint:
            log.info("debug voiceprint: distance %.3f (limit %.3f) -> %s", self.voiceprint.distance(pcm),
                     self.voiceprint.threshold, found is not None)
        if found is None:
            return False, ""
        _distance, start_s, end_s = found
        parts = []
        for piece in (pcm[:int(start_s * SAMPLE_RATE)], pcm[int(end_s * SAMPLE_RATE):]):
            piece = trim(piece)
            if len(piece) >= 0.45 * SAMPLE_RATE:  # more than a stray syllable: words said around the name
                parts.append(apply_corrections(transcribe(stt, piece), self.corrections).strip(" .,!?;:-"))
        return True, " ".join(p for p in parts if p)

    def _calibration_step(self, text: str | None, pcm: Any = None) -> bool:
        """Feed one transcript (or None for a timer tick). Returns True while calibration is consuming phrases."""
        cal = self._calibration
        if cal is None:
            return False
        if text:
            cal["heard"].append(text)
            if pcm is not None:
                cal["clips"].append(pcm)
            cal["left"] -= 1
        if cal["left"] <= 0 or time.monotonic() >= cal["until"]:
            self._calibration = None
            self._learn_voice(cal["clips"])
            try:
                cal["done"](cal["heard"])
            except Exception:
                log.exception("calibration callback failed")
        return True

    def drain(self, timeout: float = 30.0) -> None:
        """Wait until queued utterances have been transcribed (tests and orderly shutdown)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and (self._utterances.unfinished_tasks or self.speech == "loading"):
            time.sleep(0.05)

    def _notify(self) -> None:
        if self._on_status:
            try:
                self._on_status()
            except Exception:
                log.debug("wake status callback failed", exc_info=True)

    def _set(self, state: str, error: str = "") -> None:
        changed = (state, error) != (self.state, self.error)
        self.state, self.error = state, error
        if changed:
            self._notify()

    def _deliver(self, score: float, text: str, stage: str) -> None:
        try:
            self._on_wake(score, text, stage)
        except Exception:
            log.exception("wake handler failed")

    @property
    def capturing(self) -> bool:
        return self._capture_until > 0

    def _fire_early(self, score: float, source: str) -> bool:
        """The name was just heard. Wake at once and, in listening mode, open the window for the request."""
        with self._fire_lock:
            now = time.monotonic()
            if now - self._last_fire <= COOLDOWN_S or self._capture_until > 0:
                return False  # another path already woke Jarvis for this word, or it is already listening
            self._last_fire = self._early_at = now
            self._cut = ""
            self._over = self.spoken()
            self.wakes += 1
            if self.capture_enabled:
                if source == "wake model":  # else the sentence with the name may be waiting in the queue already
                    self._window += 1
                self._open_capture(now)
        log.info("wake word heard via %s (confidence %.2f)", source, score)
        self._deliver(score, "", "early")
        return True

    def _open_capture(self, now: float) -> None:
        """Start a listening window (caller holds the lock)."""
        self._capture_until = now + self.listen_window
        self._capture_parts = []
        self._capture_closing = False
        self.following = self._cut_in = False

    def listen(self, follow: bool = False) -> bool:
        """Listen for a request without the name: after a click, or to `follow` up on an answer."""
        with self._fire_lock:
            if self.state != "listening" or self._stop.is_set() or not self.capture_enabled or self._capture_until > 0:
                return False
            if follow and (self.speech != "ready" or self._utterances.unfinished_tasks):
                return False  # what was heard before is still being written down: it must not count as the request
            self._restart = True  # before the window opens: the sound so far was Jarvis, or talk in the room
            self._window += 1
            self._open_capture(time.monotonic())
            if follow:
                self.following = True
                self._capture_until += FOLLOW_WINDOW_S - self.listen_window
            return True

    @property
    def answering(self) -> bool:
        """Something said in a follow-up is not finished or not written down yet."""
        return self.capturing and self.following and (self._mid_sentence or self._utterances.unfinished_tasks > 0)

    def hush(self, unless_heard: bool = False) -> bool:
        """Close the listening window and drop what was said. `unless_heard`: only if nothing was said yet."""
        with self._fire_lock:
            if self._capture_until == 0 or unless_heard and (
                    self._capture_parts or self._capture_closing or self._cut_in):
                return False
            self._capture_until = 0.0
            self._capture_parts = []
            self._capture_closing = False
            return True

    def _let_go(self, rest: float = 1.0) -> None:
        """It was nothing for Jarvis: let it go on, and don't fall silent again for `rest` seconds."""
        self._cut, self._no_cut_until = "", time.monotonic() + rest
        if self.on_hold:
            self.on_hold(False)

    def _weigh(self, stt: Any, pcm: Any, saying: str, over: bool) -> None:
        """Jarvis has fallen silent because somebody talks. Do they want something? `over`: they have finished. Before
        that it is only a first impression, which opens the window; the whole sentence decides (see `_never_mind`)."""
        if not self._cut:
            return  # decided meanwhile
        if playing.others():
            self._let_go(30.0)  # most likely the voice in a video
            return
        if not self.may_cut_in():
            self._let_go()  # a question has come up: these words are no answer to it
            return
        text = apply_corrections((self._second or (lambda p: transcribe(stt, p)))(pcm), self.corrections)
        if self.on_stop and says_stop(text):
            self._cut = ""
            self.on_stop()
        elif hearing.interrupts(text, saying) and (over or len(text.split()) >= 2):
            with self._fire_lock:
                if not self._cut:
                    return  # the name was called meanwhile
                self._cut = ""
                self._open_capture(time.monotonic())
                self.following = self._cut_in = True
            self._deliver(1.0, "", "over")
            if over:
                self._fire_final(1.0, "", False, find_wake(text, self.aliases)[1] or text)
        elif over:
            self._let_go()

    def _never_mind(self) -> None:
        """The whole of it was an "mhm", or Jarvis's own words: close the window and let it go on."""
        if self.hush():
            self._let_go()
            self._deliver(0.0, "", "nothing")

    def _done_asking(self, segmenter: SpeechSegmenter) -> bool:
        """The user has been quiet for a moment, and what they said was more than the name."""
        pause = self.listen_pause or (LISTEN_PAUSE_S if self.following else 0)  # nobody waits for the end of minutes
        return (pause > 0 and bool(self._capture_parts) and not segmenter.active
                and segmenter.silence * FRAME >= pause * SAMPLE_RATE)

    def _fire_final(self, score: float, command: str, heard_name: bool, text: str = "", window: int | None = None) -> None:
        """An utterance ended. `command` is what followed the name in it; `text` is everything that was said.

        In listening mode nothing is acted on here: each utterance is added to the request being gathered, and
        the request is delivered when the listening window closes (see `_finish_capture`).
        """
        deliver: list[tuple[str, str]] = []
        with self._fire_lock:
            now = time.monotonic()
            if self._capture_until > 0 and window not in (None, self._window) and not heard_name:
                # Said before this window opened, perhaps while it was being written down: not part of what is asked now,
                # unless only the name follows it.
                self._recent = (now, text.strip()) if len(text.split()) >= 2 else (0.0, "")
                return
            pending = self._early_at > 0 and now - self._early_at <= FINAL_WINDOW_S
            self._early_at = 0.0
            listening = self._capture_until > 0
            if not listening:
                # Already acknowledged for this utterance (pending): never a second wake, however slow the transcription was.
                fresh = heard_name and not pending and now - self._last_fire > COOLDOWN_S
                if not pending and not fresh:
                    # Ordinary speech. Remember it for a few seconds only, in case the name follows it.
                    self._recent = (now, text.strip()) if len(text.split()) >= 2 else (0.0, "")
                    return
                if fresh:
                    self._last_fire = now
                    self.wakes += 1
                    deliver.append(("early", ""))
                    if self.capture_enabled:
                        self._open_capture(now)
                        listening = True
                if not listening:
                    deliver.append(("final", command))  # listening mode off: complete the wake right here
            if listening:
                said_at, said = self._recent
                self._recent = (0.0, "")
                if heard_name and not command and not self._capture_parts and said and now - said_at <= LOOKBACK_S:
                    piece = said  # the request came first and the name after a pause: act on that sentence
                elif heard_name:
                    piece = command  # "Jarvis, open Chrome": keep what followed the name
                elif pending and len(text.split()) <= 2:
                    piece = ""  # the wake model heard the name but the words came out as something else: not a request
                else:
                    piece = text
                piece = " ".join(piece.split()).strip(" ,;:-")
                if piece:
                    self._capture_parts.append(piece)
                    deliver.append(("partial", " ".join(self._capture_parts)))
        for stage, payload in deliver:
            if stage == "early":
                log.info("wake word heard via speech at end of utterance (confidence %.2f)", score)
            self._deliver(score, payload, stage)

    def _finish_capture(self) -> None:
        """The listening window is over: act on everything that was said, or close quietly if nothing was."""
        with self._fire_lock:
            if self._capture_until == 0:
                return
            request, cut_in = " ".join(self._capture_parts).strip(" .,!?;:-"), self._cut_in
            self._capture_until = 0.0
            self._capture_parts = []
            self._capture_closing = False
        if cut_in and not self.may_cut_in():
            request = ""  # a question has come up meanwhile: a "go ahead" said before it is no answer to it
        if cut_in and not request:
            self._let_go()
        self._deliver(1.0 if request else 0.0, request, "final" if request else "nothing" if cut_in else "ended")

    _close_capture = _finish_capture  # kept for callers that close a window that gathered nothing

    def _hear_request(self, stt: Any, pcm: Any, called: bool = True) -> tuple[str, str]:
        """What was asked, as well as this computer can hear it: (the text, what the hinted model wrote).
        Not `called`: a follow-up without the name, which can be anybody in the room, so it stays on this computer."""
        if self.request_stt is not None and called:
            try:
                return self.request_stt(pcm), ""  # the user has addressed Jarvis: use the engine they chose
            except Exception as exc:  # noqa: BLE001 - offline, bad key, rate limit: fall back to local
                log.warning("cloud speech-to-text failed, using the local model: %s", str(exc)[:160])
        names = self.names()
        hinted = transcribe(stt, pcm, ears.hint(names))
        second = self._second or (lambda p: transcribe(stt, p))  # without a hint, which keeps the name in
        return ears.choose(second(pcm), hinted, names), hinted

    def load_second(self, stop: threading.Event | None = None) -> None:
        """Get the stronger model ready, also while already listening (it has just been downloaded)."""
        stop = stop or self._stop
        if self.capture_enabled and self._second is None and self.speech == "ready":
            second = ears.load()
            if not stop.is_set():
                self._second = second

    # -- speech path ---------------------------------------------------------------------------------

    def _run_stt(self, stop: threading.Event, utterances: queue.Queue[Any]) -> None:
        self.speech = "loading"
        try:
            stt = load_stt(self.model_name)
        except Exception as exc:  # noqa: BLE001 - the fast path keeps working without the speech model
            log.warning("speech path unavailable: %s", exc)
            self.speech = "unavailable"
            self._notify()
            while not stop.is_set():  # keep the queue from blocking the microphone thread
                try:
                    utterances.get(timeout=0.5)
                    utterances.task_done()
                except queue.Empty:
                    pass
            return
        self.voiceprint = Voiceprint.load(path_for(_called))
        self.speech = "ready"
        self._notify()
        self.load_second(stop)  # after "ready": the name can be heard meanwhile
        while not stop.is_set():
            try:
                kind, pcm, hint, saying, window = utterances.get(timeout=0.3)
            except queue.Empty:
                self._calibration_step(None)  # lets a calibration time out when nobody speaks
                continue
            try:
                training = self._training
                if kind == "early":
                    # A quick look at the start of an utterance (or at the last moments of audio after a faint
                    # wake-model match). Skipped while training, calibrating, listening, or right after a wake.
                    if (training is None and self._calibration is None and not self.capturing
                            and time.monotonic() - self._last_fire > COOLDOWN_S):
                        hear = self._second if saying and self._second else lambda p: transcribe(stt, p)
                        text = apply_corrections(hear(pcm), self.corrections)  # the stronger model hears "stop" in a pause
                        if saying and self.on_stop and (says_stop(text, saying) or hearing.stops_over(text, saying)):
                            self.on_stop()
                            continue
                        hit = (match_wake(text, self.aliases, hint)[0]
                               and not hearing.is_echo(without_own_voice(text, saying, self.aliases), saying,
                                                       not _name_at(text, self.aliases)))
                        if DEBUG_HEARD:
                            log.info("debug early look: score %.2f heard %r -> %s", hint, text[:80], hit)
                        if hit:
                            self._fire_early(max(hint, 0.9), "speech")
                    continue
                if kind in ("cut", "cut end"):
                    self._weigh(stt, pcm, saying, kind == "cut end")
                    continue
                if kind == "close":
                    # Queued by the microphone thread when the window ended; arriving here means every utterance
                    # spoken before it has already been transcribed and gathered.
                    self._finish_capture()
                    continue
                if kind == "partial":
                    # Words so far, for the live display. Only while Jarvis is listening for a request.
                    if self.capturing and utterances.qsize() == 0:
                        text = apply_corrections((self._second or (lambda p: transcribe(stt, p)))(pcm), self.corrections)
                        if self._early_at:
                            text = without_own_voice(text, self._over, self.aliases, True)
                        if self.following and hearing.is_nothing(text):
                            continue
                        woke, rest = find_wake(text, self.aliases)
                        so_far = " ".join([*self._capture_parts, (rest if woke else text).strip()]).strip()
                        self._deliver(0.0, so_far, "partial")
                        if self._cut_in and self.on_hold:
                            self.on_hold(True)  # still waiting: they are still talking
                    continue
                # In this order: a window is counted before it opens. What was said before it opened stays here.
                asked = self.capturing and window == self._window and training is None and self._calibration is None
                text, other = self._hear_request(stt, pcm, called=kind != "follow") if asked else (transcribe(stt, pcm), "")
                self.utterances += 1
                if training is not None:
                    training(pcm, text)  # a training run is reading: nothing wakes, nothing is corrected
                    continue
                if self._calibration_step(text, pcm):
                    continue
                text = apply_corrections(text, self.corrections)
                saying = saying or (self._over if self._early_at else "")
                text = without_own_voice(text, saying, self.aliases, asked and self._early_at > 0)
                if self.on_stop and ((saying or self.capturing or self.engaged()) and says_stop(text, saying)
                                     or hearing.stops_over(text, saying)):
                    self._early_at = 0.0
                    self.on_stop()
                    continue
                called = _name_at(text, self.aliases) and not _name_at(saying, self.aliases)
                if asked and self._cut_in:
                    if not self._capture_parts and not called and not hearing.interrupts(text, saying):
                        self._never_mind()
                        continue
                elif not called and hearing.is_echo(text, saying, True):
                    continue  # Jarvis hears itself
                if self.capturing and self.following and hearing.is_nothing(text):
                    continue
                if self.following and for_somebody_else(text):
                    self._finish_capture()  # the conversation has moved to the other computer
                    continue
                if asked and self._early_at:  # this is the sentence the name was heard in
                    woke, command = request_in(text, self.aliases, other)
                else:
                    woke, command = match_wake(text, self.aliases, 0.0 if self.capturing else hint)
                    if woke and command and not self.capturing and self.capture_enabled:
                        # The name was only noticed now. Listen to the sentence again with the better ears.
                        again, other = self._hear_request(stt, pcm)
                        command = request_in(apply_corrections(again, self.corrections), self.aliases, other)[1] or command
                if not woke and not self.capturing and time.monotonic() - self._last_fire > COOLDOWN_S:
                    woke, command = self._by_sound(stt, pcm)
                if DEBUG_HEARD and (woke or len(text.split()) <= 6):
                    log.info("debug utterance: score %.2f heard %r -> %s", hint, text[:80], woke)
                short = 0 < len(text.split()) <= 2 and len(text.strip(" .,!?")) >= 4
                if not woke and not self.capturing and text.strip() and (hint >= VERIFY_SCORE or short):
                    # The wake model thought it might be the name, or one or two words were said on their own,
                    # but the words did not match: keep the phrase (in memory only) so Settings can offer it as
                    # "is this how you say Jarvis?".
                    phrase = " ".join(text.split())[:60]
                    if phrase not in self.near_misses:
                        self.near_misses.append(phrase)
                        self._notify()
                self._fire_final(1.0 if woke else hint, command, woke, text, window)
                # A transcript that is neither addressed to Jarvis nor a request it is waiting for is dropped
                # here: it is not stored on disk, logged or sent anywhere.
            except Exception:
                log.exception("transcription failed")
            finally:
                utterances.task_done()

    # -- microphone ------------------------------------------------------------------------------------

    def _queue_close(self) -> None:
        """Ask the transcriber to end the listening window once it has caught up. Must not be dropped."""
        try:
            self._utterances.put(("close", None, 0.0, "", self._window), timeout=2.0)
        except queue.Full:
            self._finish_capture()  # the transcriber is stuck: close directly rather than listen forever

    def _queue(self, kind: str, pcm: Any, hint: float) -> bool:
        if kind == "final" and self.capturing and self.following:
            kind = "follow"  # noted now: when it is written down, the name or a click may have opened another window
        try:
            window = self._window - self._restart  # the microphone thread has not noticed the new window yet
            self._utterances.put_nowait((kind, pcm, hint, self.spoken(), window))
            return True
        except queue.Full:
            return False  # the transcriber is behind (continuous speech nearby): skip, never block the microphone

    def _run(self, stop: threading.Event) -> None:
        try:
            import numpy as np
            import sounddevice as sd

            model = load_model()
            try:
                self.device = str(sd.query_devices(kind="input")["name"])[:80]
            except Exception as exc:
                raise RuntimeError("No microphone was found.") from exc
            segmenter = SpeechSegmenter()
            over = TalkOver(SpeechDetector())
            self._cut = ""
            ring: deque[Any] = deque(maxlen=RING_FRAMES)
            peak_at = 0.0
            loud_at = time.monotonic()
            verify_at = 0.0  # last time a faint match was sent for checking
            utt_peak = 0.0  # best wake-model score during the utterance in progress
            peeked = False  # whether the utterance in progress has had its early look
            partial_at = 0  # frame count at the last live-transcript refresh
            lost = 0  # blocks of sound the computer was too busy to deliver: words go missing when this grows
            stats_at, win_peak, win_score, win_utts = time.monotonic(), 0, 0.0, self.utterances
            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME) as stream:
                self._set("listening")
                log.info("wake word listening on %s", self.device)
                while not stop.is_set():
                    frame, overflowed = stream.read(FRAME)
                    lost += bool(overflowed)
                    samples, somebody = over(np.squeeze(frame), time.monotonic(), self.clips(), bool(overflowed))
                    ring.append(samples.copy())
                    # The wake model knows "hey Jarvis" only. Another name is heard by its words.
                    score = float(max(model.predict(samples).values())) if _called == JARVIS else 0.0
                    self.last_score = score
                    now = time.monotonic()
                    rms_raw = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
                    self.level = max(min(1.0, rms_raw / 32768.0 * 12), self.level * 0.85)  # fast attack, slow release
                    raw_peak = int(np.abs(samples).max())
                    win_peak, win_score = max(win_peak, raw_peak), max(win_score, score)
                    if now - stats_at >= STATS_EVERY_S:
                        # Numbers only — never audio or words. Lets a missed wake be diagnosed from the log.
                        log.info("wake stats: loudest %d/32767, noise floor %.0f, best match %.2f, "
                                 "utterances checked %d, wakes %d, sound lost %d", win_peak, segmenter.noise, win_score,
                                 self.utterances - win_utts, self.wakes, lost)
                        stats_at, win_peak, win_score, win_utts, lost = now, 0, 0.0, self.utterances, 0
                    if raw_peak > SILENCE_PEAK:
                        loud_at = now
                    silent = now - loud_at > SILENCE_AFTER_S
                    if silent != self.silent:
                        self.silent = silent
                        self._notify()
                    if score >= self.peak_score or now - peak_at > 3.0:
                        self.peak_score, peak_at = score, now
                    busy = self._training is not None or self._calibration is not None
                    if self._restart:
                        self._restart = False
                        segmenter.take()
                        utt_peak, peeked, partial_at = 0.0, False, 0
                    capturing = self.capturing
                    if capturing:
                        if self.on_level:
                            # A snappier meter than the status level: the live display follows the voice.
                            # Without the hum of the room, so that it rests while nobody talks.
                            self.on_level(min(1.0, max(0.0, rms_raw - 1.5 * segmenter.noise) / 32768.0 * 14))
                        window_over = now >= self._capture_until
                        # Mid-sentence when the window ends: let the speaker finish, within reason.
                        overrun = segmenter.active and now < self._capture_until + LISTEN_OVERRUN_S
                        if not self._capture_closing and ((window_over and not overrun) or self._done_asking(segmenter)):
                            if segmenter.active:  # past the overrun allowance: take what has been said so far
                                cut = segmenter.take()
                                utt_peak, peeked, partial_at = 0.0, False, 0
                                if cut is not None:
                                    self._queue("final", cut, 0.0)
                            self._capture_closing = True
                            self._queue_close()
                    if score >= self.threshold and not busy and not capturing:
                        model.reset()  # clear the model's audio buffer so one utterance fires once
                        self._fire_early(score, "wake model")
                    elif ((score >= VERIFY_SCORE or segmenter.active and self.spoken()) and not busy and not capturing
                          and now - verify_at > 1.2 and now - self._last_fire > COOLDOWN_S):
                        # Not confident enough to wake on its own (accents score low on this model), but worth an
                        # immediate check of the last couple of seconds rather than waiting for the speaker to stop.
                        # The same while Jarvis talks: "stop" must not wait for the end of its sentence.
                        verify_at = now
                        self._queue("early", np.concatenate(list(ring)), score)
                    if (somebody and not (busy or capturing or self._cut) and now > self._no_cut_until
                            and self.may_cut_in() and self.on_hold and self.on_hold(True)):
                        self._cut = "hearing"
                        segmenter.begin(list(ring)[-11:-1])
                        utt_peak, peeked, partial_at = 0.0, True, 8
                    # How long a pause ends an utterance: longest when reading for training, shortest when just
                    # listening for the name. A request is kept in one piece until the pause that ends it, because
                    # the models hear a whole sentence far better than its parts.
                    if self._training is not None:
                        segmenter.END_FRAMES, segmenter.MAX_FRAMES = 16, 190
                    elif self.capturing:
                        segmenter.END_FRAMES = round((self.listen_pause or 0.64) * SAMPLE_RATE / FRAME)
                        segmenter.MAX_FRAMES = 250  # 20 s
                    else:
                        segmenter.END_FRAMES, segmenter.MAX_FRAMES = 7, 75
                    utterance = segmenter.feed(samples, rms_raw)
                    if self._cut == "hearing" and not self.capturing:
                        if utterance is not None:
                            self._cut, whole, utterance = "weighing", utterance, None
                            if not self._queue("cut end", whole, 0.0):
                                self._let_go()
                        elif not segmenter.active:
                            self._let_go()
                        elif segmenter.frames_so_far() - partial_at >= 8:
                            partial_at = segmenter.frames_so_far()
                            self._queue("cut", segmenter.partial(), 0.0)
                    if segmenter.active:
                        utt_peak = max(utt_peak, score)
                        frames = segmenter.frames_so_far()
                        if not peeked and not busy and not self.capturing and frames >= EARLY_FRAMES:
                            peeked = True
                            partial = segmenter.partial()
                            if partial is not None:
                                self._queue("early", partial, utt_peak)
                        if self.capturing and frames - partial_at >= PARTIAL_EVERY_FRAMES:
                            partial_at = frames
                            partial = segmenter.partial()
                            if partial is not None:
                                self._queue("partial", partial, 0.0)
                    if utterance is not None:
                        self._queue("final", utterance, max(utt_peak, score))
                        utt_peak, peeked, partial_at = 0.0, False, 0
                    self._mid_sentence = segmenter.active  # after the queue has it, so that `answering` has no gap
        except Exception as exc:  # noqa: BLE001 - audio and model errors are surfaced as a status
            if not stop.is_set():
                log.warning("wake word stopped: %s", exc)
                text = str(exc) or type(exc).__name__
                if isinstance(exc, MemoryError):
                    text = "The computer is out of memory, so the wake word could not run. Close some apps and turn it on again."
                if "Invalid" in text or "PortAudio" in type(exc).__name__ or "device" in text.lower():
                    text = ("The microphone could not be opened. Allow the app you start Jarvis from under "
                            "System Settings → Privacy & Security → Microphone." if sys.platform == "darwin" else
                            "The microphone could not be opened. Check Windows microphone privacy settings.")
                self._set("error", text[:200])
            return
        if not stop.is_set():
            self._set("off")
