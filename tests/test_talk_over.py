"""Talking while Jarvis talks: its own voice is taken out of the microphone, and what somebody else says counts."""

from __future__ import annotations

import io
import threading
import time
import wave

import numpy as np
import pytest

from jarvis import hearing, playing, speech, wake
from jarvis.gateway import Hub
from jarvis.talk_over import TalkOver


RATE, FRAME = 16000, 1280


def voice(seconds: float, seed: int, level: float = 0.1):
    """Noise that comes and goes like syllables."""
    rng, n = np.random.default_rng(seed), int(seconds * RATE)
    bands = np.fft.rfft(rng.normal(size=n))
    hz = np.fft.rfftfreq(n, 1 / RATE)
    sound = np.fft.irfft(bands * ((hz > 200) & (hz < 3500)), n)
    return level * sound / sound.std() * (0.6 + 0.4 * np.sin(np.arange(n) / RATE * 2 * np.pi * 3 + seed))


def room(sound, delay_s: float = 0.1):
    """A loudspeaker, some way through the air, and an echo that dies away."""
    n = int(0.15 * RATE)
    answer = np.random.default_rng(9).normal(size=n) * np.exp(-np.arange(n) / 500) * 0.2
    size = len(sound) + n
    wet = np.fft.irfft(np.fft.rfft(sound, size) * np.fft.rfft(answer, size), size)[:len(sound)]
    late = int(delay_s * RATE)
    return np.concatenate([np.zeros(late), wet])[:len(sound)]


def listen(heard, clip, over=None, late=lambda i: 0.0):
    """Feed the microphone's sound frame by frame. Returns what is left, and the seconds in which somebody talks."""
    over = over or TalkOver(lambda frame: 1.0)
    pcm = (np.clip(heard, -1, 1) * 32767).astype(np.int16)
    out, when = [], []
    for i in range(len(pcm) // FRAME):
        clean, somebody = over(pcm[i * FRAME:(i + 1) * FRAME], 100 + (i + 1) * 0.08 + late(i), [clip])
        out.append(clean)
        when += [i * 0.08] if somebody else []
    return np.concatenate(out) / 32767, when


@pytest.mark.parametrize("late", [lambda i: 0.0, lambda i: 0.05 * (i % 7 == 0)], ids=["steady", "busy computer"])
def test_jarvis_is_taken_out_and_somebody_else_is_noticed(late):
    jarvis, other = voice(12, 1), voice(1.5, 2, 0.05)
    hum = np.random.default_rng(3).normal(size=len(jarvis)) * 0.0005
    alone = room(jarvis) + hum
    clip = speech.Clip(jarvis, 100.0)
    left, when = listen(alone, clip, late=late)
    last = slice(8 * RATE, 11 * RATE)
    assert np.std(alone[last]) > 8 * np.std(left[last]) and when == []  # 18 dB less, and nobody is imagined
    both = alone.copy()
    both[8 * RATE:int(9.5 * RATE)] += other
    left, when = listen(both, speech.Clip(jarvis, 100.0), late=late)
    assert when and 8 < when[0] < 8.7 and when[-1] < 10
    talk = slice(8 * RATE, int(9.5 * RATE))
    assert np.corrcoef(left[talk], other)[0, 1] > 0.9  # and their words come through


def test_every_sentence_is_heard_a_little_earlier_or_later():
    over = TalkOver(lambda frame: 1.0)
    less = []
    for i, delay in enumerate((0.1, 0.1, 0.106, 0.093, 0.18, 0.101)):
        start = 100 + i * 4
        jarvis = voice(3, 10 + i)
        heard = room(np.concatenate([jarvis, np.zeros(RATE)]), delay) + np.random.default_rng(i).normal(size=4 * RATE) * 0.0005
        clip = speech.Clip(jarvis, float(start))
        out = []
        for k in range(4 * RATE // FRAME):
            clean, somebody = over((heard[k * FRAME:(k + 1) * FRAME] * 32767).astype(np.int16), start + (k + 1) * 0.08, [clip])
            out.append(clean)
            assert not somebody, (i, k)
        clip.end = start + 3.0
        part = slice(RATE, 3 * RATE)
        less.append(20 * np.log10(np.std(heard[part]) / np.std(np.concatenate(out)[part] / 32767)))
    assert min(less[2:]) > 15, less  # known at once, however late it comes


def test_without_jarvis_the_sound_stays_as_it_is():
    heard = voice(2, 4)
    clip = speech.Clip(voice(1, 5), 50.0)
    clip.end = 51.0
    left, when = listen(heard, clip)
    assert when == [] and np.abs(left - heard[:len(left)]).max() < 1e-3


@pytest.mark.parametrize("text, wants", [
    ("Wait, what about Berlin?", True), ("no", True), ("What about Sunday?", True), ("Stop that and open Chrome", True),
    ("mhm", False), ("Yeah, okay.", False), ("I see", False), ("", False), ("Thank you.", False),
    ("sunny on Sunday afternoon", False), ("the weekend stays worm", False), ("Sunday", False)])
def test_what_counts_as_an_interruption(text, wants):
    assert hearing.interrupts(text, "The weekend stays warm, and it is sunny on Sunday afternoon.") is wants


def _wav(seconds, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"\1\0" * int(seconds * rate))
    return out.getvalue()


@pytest.fixture
def player(monkeypatch):
    """A loudspeaker that only counts the seconds."""
    played = []

    def sound(wav):
        began = time.monotonic()
        speech._cancel.wait(speech._wav_seconds(wav))
        played.append((round(speech._wav_seconds(wav), 1), time.monotonic() - began))

    monkeypatch.setattr(speech, "_sound", sound)
    monkeypatch.setattr(speech, "on_level", None)
    yield played
    speech.stop()


def test_a_pause_goes_on_where_it_was_and_a_stop_does_not(player):
    speaking = threading.Thread(target=speech.play, args=(_wav(1.5), "a long sentence"))
    assert not speech.hold()  # nothing is being said
    speaking.start()
    time.sleep(0.8)
    assert speech.hold()
    time.sleep(0.2)
    assert len(player) == 1 and speech.talking() and speech.clips[-1].end < time.monotonic()
    speech.go_on()
    speaking.join(3)
    assert [p[0] for p in player] == [1.5, pytest.approx(1.1, abs=0.11)] and not speech.talking()

    player.clear()
    speaking = threading.Thread(target=speech.play, args=(_wav(1.5), "another"))
    speaking.start()
    time.sleep(0.3)
    assert speech.hold()
    speech.go_on()  # at once, before the player has noticed: the rest is still said
    time.sleep(0.2)
    assert speech.hold()
    speech.stop()
    speaking.join(1)
    assert not speaking.is_alive() and len(player) == 2 and not speech._held


def test_what_is_played_is_known_as_the_microphone_hears_it(player):
    speech.play(_wav(0.5), "short")
    clip = speech.clips[-1]
    assert len(clip.pcm) == 8000 and 0.4 < clip.end - clip.start < 0.8


def test_an_open_ios_simulator_is_not_a_video(monkeypatch):
    names = {11: "systemsoundserver-simd", 12: "Music"}
    core = {b"dOut": [1], b"prs#": [5, 6], b"piro": [1]}
    monkeypatch.setattr(playing, "_core", lambda thing, what, *a: [thing + 6] if what == b"ppid" else core.get(what, []))
    monkeypatch.setattr(playing.psutil, "Process", lambda pid: type("P", (), {"name": lambda self: names[pid]})())
    assert playing._on_mac() == {12}


class Ears:
    """The transcriber's side of a listener, without a microphone or a model."""

    def __init__(self, monkeypatch, others=False):
        monkeypatch.setattr(playing, "others", lambda: others)
        self.told, self.held, self.stopped = [], [], []
        self.w = w = wake.WakeListener(lambda score, text, stage: self.told.append((stage, text)))
        w.state, w.speech, w._cut = "listening", "ready", "hearing"
        w.may_cut_in, w.on_stop = lambda: True, lambda: self.stopped.append(1)
        w.on_hold = lambda on: self.held.append(on) or True

    def hears(self, text, over):
        self.w._second = lambda pcm: text
        self.w._weigh(None, None, "It is sunny on Sunday afternoon.", over)


def test_words_become_the_request_and_a_cough_lets_jarvis_go_on(monkeypatch):
    e = Ears(monkeypatch)
    e.hears("Wait", over=False)  # one word may still become anything
    assert e.w._cut and not e.told
    e.hears("Wait what about", over=False)
    assert e.told == [("over", "")] and e.w.capturing and e.w.following and not e.held
    assert not e.w.hush(unless_heard=True)  # the answer that is still being written does not close it

    e = Ears(monkeypatch)
    e.hears("What about Monday?", over=True)
    e.w._finish_capture()
    assert e.told == [("over", ""), ("partial", "What about Monday?"), ("final", "What about Monday")]

    for text in ("mhm", "sunny on Sunday afternoon", ""):
        e = Ears(monkeypatch)
        e.hears(text, over=True)
        assert e.held == [False] and not e.told and not e.w.capturing and not e.w._cut

    e = Ears(monkeypatch)
    e.hears("okay stop", over=False)
    assert e.stopped and not e.told and not e.w.capturing


@pytest.mark.parametrize("whole, wants", [("mhm yeah okay", False), ("MHN, yeah, okay", False), ("sunny on Sunday", False), ("make it Berlin instead", True)])
def test_the_whole_sentence_decides(monkeypatch, whole, wants):
    e = Ears(monkeypatch)
    e.hears("make it", over=False)  # the first impression can be wrong
    assert e.w.capturing and not e.held
    monkeypatch.setattr(wake, "load_stt", lambda name: None)
    monkeypatch.setattr(wake.ears, "load", lambda: None)
    monkeypatch.setattr(wake.Voiceprint, "load", lambda path: wake.Voiceprint())
    monkeypatch.setattr(wake, "transcribe", lambda stt, pcm, hint="": whole)
    e.w._second = None
    e.w.spoken = lambda: "It is sunny on Sunday afternoon."
    e.w._queue("final", np.zeros(RATE, np.int16), 0.0)
    thread = threading.Thread(target=e.w._run_stt, args=(e.w._stop, e.w._utterances))
    thread.start()
    e.w.drain(5)
    e.w._finish_capture()
    e.w._stop.set()
    thread.join(5)
    assert e.told[-1] == (("final", whole) if wants else ("nothing", "")) and e.held == ([] if wants else [False])


def test_a_scrap_of_its_own_voice_is_neither_bye_nor_its_name():
    saying = "By noon the sun comes out, with about twenty four degrees."
    assert wake.says_stop("Bye.") and not wake.says_stop("Bye.", saying)
    assert hearing.is_echo("Bye Nick!", saying, True) and not hearing.is_echo("Bye Nick!", saying)
    assert wake.says_stop("Stop.", "The top of the hill") and wake.says_stop("Jarvis, bye", saying)
    assert not hearing.is_echo("what about Berlin", saying, True)


def test_a_video_and_a_question_are_left_alone(monkeypatch):
    e = Ears(monkeypatch, others=True)
    e.hears("buy it now for only", over=False)
    assert e.held == [False] and not e.told and e.w._no_cut_until > time.monotonic() + 20
    e = Ears(monkeypatch)
    e.w.may_cut_in = lambda: False  # "Should I?" has come up meanwhile
    e.hears("yes do it", over=True)
    assert e.held == [False] and not e.told


def test_talking_over_jarvis_from_the_microphone_to_the_request(monkeypatch):
    """The real microphone loop, with a pretend microphone, model and transcriber."""
    sd = pytest.importorskip("sounddevice")
    jarvis = voice(14, 1)
    sound = room(jarvis) + np.random.default_rng(3).normal(size=len(jarvis)) * 0.0005
    sound[8 * RATE:int(9.6 * RATE)] += voice(1.6, 2, 0.06)
    pcm = (np.clip(np.concatenate([sound, np.zeros(3 * RATE)]), -1, 1) * 32767).astype(np.int16)
    clock, clip = [500.0], speech.Clip(jarvis, 500.0)
    done = threading.Event()

    class Microphone:
        at = 0

        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *exc): return False

        def read(self, n):
            if self.at + n > len(pcm):
                done.set()
                time.sleep(0.01)
                return np.zeros((n, 1), np.int16), False
            time.sleep(0.004)  # twenty times as fast as in life
            self.at += n
            clock[0] += 0.08
            return pcm[self.at - n:self.at].reshape(-1, 1), False

    class Model:
        def predict(self, samples): return {"hey": 0.0}
        def reset(self): pass

    class Clock:
        monotonic = staticmethod(lambda: clock[0])
        sleep = staticmethod(time.sleep)

    loud = lambda: lambda frame: float(np.abs(frame.astype(float)).mean() > 200)
    monkeypatch.setattr(sd, "InputStream", Microphone)
    monkeypatch.setattr(sd, "query_devices", lambda kind=None: {"name": "Test"})
    monkeypatch.setattr(wake, "load_model", Model)
    monkeypatch.setattr(wake, "load_stt", lambda name: None)
    monkeypatch.setattr(wake, "SpeechDetector", loud)
    monkeypatch.setattr(wake, "transcribe", lambda stt, pcm, hint="": "wait what about Berlin")
    monkeypatch.setattr(wake.ears, "load", lambda: None)
    monkeypatch.setattr(wake, "time", Clock)
    monkeypatch.setattr(playing, "others", lambda: False)
    told, held = [], []
    w = wake.WakeListener(lambda score, text, stage: told.append((stage, text, round(clock[0] - 500, 1))))

    def hold(on):
        held.append((on, round(clock[0] - 500, 1)))
        if len(held) == 1:
            clip.end = clock[0]
            sound_left = int((clock[0] - 500) * RATE)
            pcm[sound_left + 3200:] = 0
            pcm[sound_left:int(9.6 * RATE)] = (voice(1.6, 2, 0.06)[-(int(9.6 * RATE) - sound_left):] * 32767).astype(np.int16)
        return True

    w.clips, w.may_cut_in, w.on_hold = lambda: [clip], lambda: True, hold
    w.spoken = lambda: "Tomorrow looks mild and mostly dry."
    w.apply(True, 0.5)
    try:
        assert done.wait(30)
        w.drain(10)
    finally:
        w.stop()
    assert all(on for on, _ in held) and 8 < held[0][1] < 9, (held, told)  # it keeps waiting while they talk
    assert told[0][0] == "over" and told[-1][:2] == ("final", "wait what about Berlin"), told


async def test_the_gateway_lets_one_talk_over_an_answer_but_not_over_a_question(store, monkeypatch):  # noqa: F811
    hub = Hub("t" * 32, store=store)
    sent = []

    async def note(message):
        sent.append((message["type"], message.get("state")))

    monkeypatch.setattr(hub, "broadcast", note)
    monkeypatch.setattr(hub, "call_soon", lambda what: what() if what != hub.orchestrator.warm_up else None)
    assert not hub.wake.may_cut_in()  # no conversation: people in the room are talking to each other
    hub._conversing = True
    assert hub.wake.may_cut_in()
    hub.orchestrator._pending["x"] = type("P", (), {"payload": {}})()
    assert not hub.wake.may_cut_in()
    turn = speech.turn()
    monkeypatch.setattr(hub, "call_soon", lambda what: None)
    hub._on_wake(1.0, "", "over")
    hub._on_wake(0.0, "", "nothing")
    assert speech.turn() == turn and hub._conversing  # it only waits, and goes on
    monkeypatch.setattr(speech, "_held", 1.0)
    hub._on_wake(1.0, "what about Berlin", "final")
    assert speech.turn() == turn + 1 and not speech.waiting()


def test_what_was_just_stopped_cannot_be_put_on_hold(monkeypatch):
    monkeypatch.setattr(speech, "_said", ("It is sunny", 0.0))  # the clip has not ended yet
    speech._cancel.clear()
    assert speech.hold() and speech.hold()  # still waiting: longer
    speech.stop()
    assert not speech.hold() and not speech.waiting()


def test_a_go_ahead_said_before_the_question_is_no_answer_to_it(monkeypatch):
    e = Ears(monkeypatch)
    e.hears("go ahead", over=False)
    e.w._capture_parts = ["go ahead"]
    e.w.may_cut_in = lambda: False  # "Should I?" has come up meanwhile
    e.w._finish_capture()
    assert e.told[-1] == ("nothing", "") and e.held == [False]
