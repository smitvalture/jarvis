"""Hearing and speaking: what made Jarvis mishear, hear itself, and sound like a robot."""

import hashlib
import io
import threading
import time
import wave

import numpy as np
import pytest

from jarvis import ack, config, ears, gateway, hearing, models, playing, speech
from jarvis.models import fetch
from jarvis.wake import FRAME, SpeechSegmenter, WakeListener, find_wake, without_own_voice


# -- hearing ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("room", [30, 90, 250])
def test_a_steady_room_is_not_speech(room):
    """A fan or an open microphone was taken for one endless sentence, so requests were cut up every six seconds."""
    pytest.importorskip("faster_whisper")
    seg, rng = SpeechSegmenter(), np.random.default_rng(1)
    for _ in range(60):
        noise = rng.normal(0, room, FRAME).astype(np.int16)
        assert seg.feed(noise, float(room)) is None
        assert not seg.active


def test_the_second_opinion_only_counts_when_it_has_a_word_jarvis_can_use():
    choose = ears.choose
    assert choose("What's my thing?", "What's my ping?") == "What's my ping?"
    assert choose("Open Chrome.", "Open Crow.") == "Open Chrome."
    assert choose("Who won the match last night?", "Who won the math last night?") == "Who won the match last night?"
    assert choose("Start metro for BD.", "Start Metro for BeeDee.", ["BeeDee"]) == "Start Metro for BeeDee."
    assert choose("", "Mute it.") == "Mute it." and choose("Mute it.", "") == "Mute it."


@pytest.mark.parametrize("heard, meant", [
    ("What's my thing?", "What's my ping?"), ("what is my pink right now", "what is my ping right now"),
    ("How's my pin", "How's my ping"), ("what's my thing called", "what's my thing called"),
    ("what's my name", "what's my name"), ("is my ping high", "is my ping high")])
def test_ping_is_put_right_only_where_nothing_else_makes_sense(heard, meant):
    assert hearing.put_right(heard) == meant


def test_the_name_is_taken_off_a_request_even_when_it_was_misheard():
    from jarvis.wake import request_in

    assert request_in("Jarvis, open Chrome.") == (True, "open Chrome")
    assert request_in("Travis, open Chrome.", other="Open Chrome.") == (True, "Open Chrome.")
    # The model that expects a request leaves the name out: what it wrote is the request, not a misheard name.
    for whole in ("Open Chrome.", "Give me the news.", "Can you check my ping?", "Mute."):
        assert request_in(whole, other=whole) == (True, whole)
    assert request_in("Travis.", other="Travis.") == (False, "")


def test_jarvis_does_not_answer_its_own_voice():
    spoken = "Twenty-four milliseconds. If you lose tonight, it won't be the network's fault."
    assert hearing.is_echo("if you lose tonight it won't be the networks", spoken)
    assert not hearing.is_echo("open Spotify and play something", spoken) and not hearing.is_echo("open Chrome", "")
    assert hearing.is_stop("Stop.") and hearing.is_stop("okay, stop talking") and not hearing.is_stop("stop the music")


def test_what_was_cut_off_does_not_come_back():
    """The window closed while somebody went on talking: the same request was heard, and carried out, twice."""
    seg, sound = SpeechSegmenter(lambda samples: 1.0), np.ones(FRAME, dtype=np.int16)
    seg.MAX_FRAMES = 250
    for _ in range(200):
        assert seg.feed(sound, 1.0) is None
    assert len(seg.take()) == 200 * FRAME
    seg.MAX_FRAMES = 75
    assert seg.feed(sound, 1.0) is None and not seg.frames_so_far()


def test_a_pause_ends_the_request_but_not_before_there_is_one():
    seen = []
    w = WakeListener(lambda score, text, stage: seen.append((stage, text)))
    seg = SpeechSegmenter(lambda samples: 0.0)
    w.listen_pause, seg.silence = 1.2, 20                  # 1.6 s of quiet
    w._fire_early(0.9, "speech")
    w._fire_final(1.0, "", True, "Jarvis")
    assert not w._done_asking(seg)                         # only the name so far: keep listening
    w._fire_final(0.0, "", False, "open the calculator")
    assert w._done_asking(seg)
    seg.active = True
    assert not w._done_asking(seg)                         # already talking again: wait for the rest


async def test_local_only_and_a_forgotten_correction_count_at_once(store, monkeypatch):  # noqa: F811
    from test_core import fake, make_router

    from jarvis import protocol
    from jarvis.gateway import Hub

    hub = Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [])}))
    monkeypatch.setattr(hub.wake, "apply", lambda *a, **k: None)
    store.update_settings({"privacy_mode": "hybrid", "voice": {"stt_engine": "groq", "corrections": {"crumb": "chrome", "pink": "ping"}}})
    hub._apply_wake()
    assert hub.wake.request_stt
    await hub.handle(None, protocol.SettingsSet(type="settings.set", patch={"voice": {"corrections": {"pink": "ping"}}}))
    await hub.handle(None, protocol.SettingsSet(type="settings.set", patch={"privacy_mode": "local"}))
    for task in hub._tasks:
        await task
    assert hub.wake.request_stt is None  # nothing that is said leaves this computer any more
    assert store.get_settings()["voice"]["corrections"] == {"pink": "ping"}


def test_stop_ends_a_conversation_and_noises_ask_for_nothing():
    for word in ("Stop.", "Jarvis, stop listening", "okay that's all, thanks", "Goodbye, Jarvis.", "go to sleep",
                 "Stop. Stop.", "Uh, stop.", "No, that's all.", "That’s all. Thank you.", "Stop, Jarvis, stop"):
        assert hearing.is_stop(word), word
    for word in ("stop the music", "what's all this", "that's all wrong", "say goodbye to Riddhi", "thanks", "okay",
                 "that's all right", "stop the timer now"):
        assert not hearing.is_stop(word), word
    assert hearing.is_nothing("Thank you.") and hearing.is_nothing("Hmm") and not hearing.is_nothing("yes")


def test_a_follow_up_starts_clean_and_waits_for_what_is_still_being_written_down():
    w = WakeListener(lambda *a: None)
    w.state = w.speech = "listening"
    assert not w.listen(follow=True)                       # the speech model is not ready
    w.speech = "ready"
    w._utterances.put(("final", None, 0.0, ""))
    assert not w.listen(follow=True)                       # that may still be Jarvis's own voice
    w._utterances.get(), w._utterances.task_done()
    assert w.listen(follow=True) and w._restart and w.following
    assert w._capture_until - __import__("time").monotonic() > 200
    w.listen_pause, seg = 0, SpeechSegmenter(lambda samples: 0.0)
    seg.silence = 20
    w._fire_final(0.0, "", False, "and tomorrow")
    assert w._done_asking(seg)                             # "when the time is up" would take minutes here
    assert not w.hush(unless_heard=True) and w.hush() and not w.capturing


def test_only_what_is_said_after_the_name_goes_to_a_cloud_engine(monkeypatch):
    import threading

    from jarvis import wake

    def hear(text):
        w._restart = False                                   # the microphone thread has seen the new window
        w._queue("final", text, 0.0)
        write_down()

    sent = []
    monkeypatch.setattr(wake, "load_stt", lambda name: None)
    monkeypatch.setattr(wake, "transcribe", lambda stt, pcm, hint="": pcm)
    monkeypatch.setattr(ears, "load", lambda: None)
    w = WakeListener(lambda *a: None)
    w.state, w.request_stt = "listening", lambda pcm: sent.append(pcm) or pcm

    def write_down():
        stop, line = threading.Event(), w._utterances
        thread = threading.Thread(target=w._run_stt, args=(stop, line))
        thread.start()
        line.join()
        stop.set()
        thread.join(5)

    w.speech = "ready"
    assert w.listen(follow=True)
    hear("my bank code is on the table")
    assert not sent and w._capture_parts == ["my bank code is on the table"]  # understood here, sent nowhere
    w.hush()
    assert w.listen()
    hear("what is the weather")
    assert sent == ["what is the weather"]
    w.hush()
    assert w.listen(follow=True)
    w._queue("final", "the doctor said it is serious", 0.0)  # still waiting when a click opens another window
    w.hush()
    assert w.listen() and w._restart                         # and a sentence that is not finished is dropped
    write_down()
    assert sent == ["what is the weather"] and not w._capture_parts
    w.hush()
    hear("we should sell the house")                         # no window at all
    w._queue("final", "do not tell anybody", 0.0)
    assert w.listen()
    w._queue("final", "or the neighbours", 0.0)              # ended in the very moment of the click
    write_down()
    assert sent == ["what is the weather"] and not w._capture_parts
    w.hush()
    w._restart = False
    with monkeypatch.context() as m:                         # the click comes while the words are being written down
        m.setattr(wake, "transcribe", lambda stt, pcm, hint="": (w.listen(), pcm)[1])
        hear("she is ill again")
    assert w.capturing and sent == ["what is the weather"] and not w._capture_parts
    w.hush()
    w._last_fire = w._restart = 0
    w._queue("final", "open the calculator", 0.0)            # the request first, then only the name
    assert w._fire_early(0.9, "wake model")
    hear("Jarvis")
    assert sent[1:] == ["Jarvis"] and w._capture_parts == ["open the calculator"]


def test_what_is_said_into_jarvis_own_voice():
    spoken = "Currently thirty one degrees with light rain and the wind is low."
    assert hearing.stops_over("light rain and the wind stop", spoken)
    assert hearing.stops_over("good day to be outside. Stop.", "A good day to be outside.")
    assert not hearing.stops_over("what is the next stop on this line", spoken)     # somebody asks something
    assert not hearing.stops_over("the stop market is up", "The stock market is up.")  # a word misheard
    assert not hearing.stops_over("the bus stop is near", "The bus stop is near.") and not hearing.stops_over("stop", "")
    both = "light rain and the wind, hey Jarvis, what about tomorrow"
    assert find_wake(without_own_voice(both, spoken)) == (True, "what about tomorrow")
    assert without_own_voice("open Chrome, Jarvis", spoken) == "open Chrome, Jarvis"  # the request came first
    assert without_own_voice("light rain", spoken) == "light rain"
    assert without_own_voice("Light rain and wind. What about tomorrow?", spoken, called=True) == "What about tomorrow?"


def test_a_click_while_jarvis_talks_does_not_send_its_own_words():
    w = WakeListener(lambda *a: None)
    w.state = "listening"
    w.spoken = lambda: "Currently thirty one degrees"
    assert w.listen() and w._restart and not w.following


async def test_jarvis_listens_again_after_every_answer_until_stop(store, monkeypatch):  # noqa: F811
    import asyncio

    from test_core import fake, make_router

    from jarvis import protocol
    from jarvis.gateway import Hub

    monkeypatch.setattr(playing, "others", lambda: False)     # whatever this computer plays during the test
    hub = Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [])}))
    hub.loop = asyncio.get_running_loop()
    sent, talking, busy = [], [False], [False]
    monkeypatch.setattr(speech, "talking", lambda: talking[0])
    monkeypatch.setattr(speech, "say", lambda *a, **k: None)
    monkeypatch.setattr(ack, "chime", lambda: None)
    monkeypatch.setattr(type(hub.orchestrator), "busy", property(lambda self: busy[0]))

    async def note(m):
        sent.append((m["type"], m.get("state"), m.get("follow")))

    monkeypatch.setattr(hub, "broadcast", note)
    hub.wake.state, hub.wake.speech = "listening", "ready"
    hub.wake._fire_early(0.9, "speech")
    await asyncio.sleep(0.05)
    assert hub._conversing and not hub.wake.following
    hub.wake._fire_final(1.0, "what's my ping", True, "Jarvis, what's my ping")
    hub.wake._finish_capture()
    await asyncio.sleep(0.4)
    assert not hub.wake.capturing                          # the window has not sent the request back yet
    busy[0], hub._handed_over = True, 0.0
    await asyncio.sleep(0.4)
    assert not hub.wake.capturing                          # at work
    busy[0], talking[0] = False, True
    await asyncio.sleep(0.4)
    assert not hub.wake.capturing                          # talking
    talking[0] = False
    await asyncio.sleep(0.4)
    assert hub.wake.capturing and hub.wake.following and sent[-1] == ("voice.session", "listening", True)
    talking[0] = True                                      # a reminder: the microphone would hear it
    await asyncio.sleep(0.25)
    assert not hub.wake.capturing
    talking[0] = False
    await asyncio.sleep(0.5)
    assert hub.wake.capturing
    hub.wake.on_stop()
    await asyncio.sleep(0.5)
    assert not hub.wake.capturing and not hub._conversing  # until the name is called
    await hub.handle(None, protocol.VoiceListen(type="voice.listen"))
    assert hub.wake.capturing
    await hub.handle(None, protocol.VoiceListen(type="voice.listen"))
    await asyncio.sleep(0.4)
    assert not hub.wake.capturing and not hub._conversing  # the second click

    async def until_it_follows():
        hub.wake._last_fire = 0.0
        hub.wake._fire_early(0.9, "speech")
        await asyncio.sleep(0.05)
        hub.wake._fire_final(1.0, "hi", True, "Jarvis, hi")
        hub.wake._finish_capture()
        hub._handed_over = 0.0
        await asyncio.sleep(0.6)
        assert hub.wake.capturing and hub.wake.following

    await until_it_follows()
    hub._converse = False                                  # switched off in Settings
    await asyncio.sleep(0.3)
    assert not hub.wake.capturing and sent[-1] == ("voice.session", "ended", None)
    hub._converse = True
    await until_it_follows()
    hub.wake.hush()
    busy[0], hub._speak_reply = True, False                # a card that was never read aloud: "okay" is not for it
    monkeypatch.setattr(hub.orchestrator, "pending_approvals", lambda: [object()])
    await asyncio.sleep(0.5)
    assert not hub.wake.capturing
    hub._speak_reply = True                                # something else was said by voice since: still not asked aloud
    await asyncio.sleep(0.5)
    assert not hub.wake.capturing
    question = {"type": "approval.request", "summary": "Close Discord", "tier": 2, "can_remember": True, "by_word": True}
    hub._track_reply(question)
    await asyncio.sleep(0.5)
    assert hub.wake.capturing                              # "Should I?"
    hub.wake._mid_sentence = True                          # a "yes" just before the end is still being said
    monkeypatch.setattr(gateway, "ANSWER_S", 0.1)
    await asyncio.sleep(0.3)
    assert hub.wake.capturing
    hub.wake._mid_sentence = False
    monkeypatch.setattr(gateway, "ANSWER_S", 0.1)
    await asyncio.sleep(0.3)
    assert not hub.wake.capturing and hub._conversing      # an "okay" minutes later is meant for somebody else
    monkeypatch.setattr(gateway, "ANSWER_S", 20.0)
    hub._track_reply(question)
    await asyncio.sleep(0.5)
    assert hub.wake.capturing                              # the next question has its own time
    hub._conversing = False                                # the second click; Jarvis asks while nobody listens
    await asyncio.sleep(0.3)
    hub._track_reply(question)
    hub.wake._last_fire = 0.0
    hub.wake._fire_early(0.9, "speech")                    # only the name, much later
    await asyncio.sleep(0.05)
    hub.wake.hush()
    await asyncio.sleep(0.5)
    assert hub._conversing and not hub.wake.capturing
    hub.wake.on_stop()
    await asyncio.sleep(0.3)


async def test_a_video_is_not_taken_for_a_request(store, monkeypatch):  # noqa: F811
    import asyncio

    from test_core import fake, make_router

    from jarvis.gateway import Hub

    hub = Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [])}))
    hub.loop = asyncio.get_running_loop()
    video, volume, sent = [True], [0.6], []
    monkeypatch.setattr(playing, "others", lambda: video[0])
    monkeypatch.setattr(playing, "_volume", lambda new=None: (new is not None and volume.append(new), volume[-1])[1])
    monkeypatch.setattr(speech, "talking", lambda: False)
    monkeypatch.setattr(speech, "say", lambda *a, **k: None)
    monkeypatch.setattr(ack, "chime", lambda: None)

    async def note(m):
        sent.append((m["type"], m.get("state")))

    async def ask():
        hub.wake._last_fire = 0.0
        hub.wake._fire_early(0.9, "speech")                # the name counts, whatever plays
        await asyncio.sleep(0.15)
        assert hub.wake.capturing and not hub.wake.following
        turned_down = volume[-1]
        hub.wake._fire_final(1.0, "hi", True, "Jarvis, hi")
        hub.wake._finish_capture()
        hub._handed_over = 0.0
        await asyncio.sleep(0.6)
        return turned_down

    monkeypatch.setattr(hub, "broadcast", note)
    hub.wake.state, hub.wake.speech = "listening", "ready"
    assert await ask() == 0.15 and volume[-1] == 0.6         # quieter while one speaks, and back
    assert not hub.wake.capturing and not hub._conversing and sent[-1] == ("voice.session", "ended")
    video[0] = False
    assert await ask() == 0.6 and hub.wake.following        # quiet: one can simply go on
    video[0] = True                                        # it begins while Jarvis waits
    await asyncio.sleep(1.4)
    assert not hub.wake.capturing and not hub._conversing
    playing.turn_down()
    volume.append(0.8)                                     # the owner turns it up meanwhile
    playing.turn_back()
    assert volume[-1] == 0.8
    monkeypatch.undo()
    monkeypatch.setattr(playing, "_own", lambda: {7})
    for system in ("IS_MAC", "IS_WINDOWS"):
        monkeypatch.setattr(playing.host, "IS_MAC", system == "IS_MAC")
        monkeypatch.setattr(playing.host, "IS_WINDOWS", system == "IS_WINDOWS")
        for who, muted, heard in (({7}, False, False), ({7, 8}, False, True), ({8}, True, False), (set(), False, False)):
            monkeypatch.setattr(playing, "_on_mac" if system == "IS_MAC" else "_on_windows", lambda who=who: who)
            monkeypatch.setattr(playing, "_volume", lambda muted=muted: 0.0 if muted else 0.5)
            assert playing.others() is heard


# -- speaking ---------------------------------------------------------------------------------------------------------

def test_a_broken_voice_never_sends_the_words_to_the_internet(monkeypatch):
    tried = []

    def one(text, engine, *a, **k):
        tried.append(engine)
        raise RuntimeError("broken")

    monkeypatch.setattr(speech, "_synthesize_one", one)
    with pytest.raises(RuntimeError):
        speech.synthesize("a secret", "phonon", {**config.DEFAULT_SETTINGS, "privacy_mode": "cloud"})
    assert set(tried) <= {"phonon", "kokoro", "piper", "voicestudio"}


def _wav(seconds=1.0, rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes(b"\0\0" * int(rate * seconds))
    return buf.getvalue()


def test_stop_also_stops_an_answer_that_is_still_being_made(monkeypatch):
    played, made = [], threading.Event()

    def slow(text, *a, **k):
        made.wait(2)
        return _wav()

    monkeypatch.setattr(speech, "synthesize", slow)
    monkeypatch.setattr(speech, "_sound", lambda wav: played.append(speech.spoken_lately()))
    ours = {"voice": {"tts_engine": "phonon"}}
    speech.say("the old answer", ours, lambda text, turn: played.append("system voice"))
    speech.stop()
    made.set()
    time.sleep(0.2)
    assert not played
    speech.say("the new answer", ours, lambda text, turn: played.append("system voice"))
    time.sleep(0.2)
    assert played == ["the new answer."]  # and while it sounds, Jarvis knows these are its own words


def test_a_streamed_clip_does_not_count_as_ten_minutes():
    wav = bytearray(_wav(1.0))
    wav[40:44] = b"\xff\xff\xff\xff"
    assert abs(speech._wav_seconds(bytes(wav)) - 1) < 0.01


def test_a_download_only_counts_when_the_file_is_right(tmp_path, monkeypatch):
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"model"))
    with pytest.raises(RuntimeError):
        fetch(tmp_path, {"m": ("x", "0" * 64)})
    assert not list(tmp_path.iterdir())
    fetch(tmp_path, {"m": ("x", hashlib.sha256(b"model").hexdigest())})
    assert [f.name for f in tmp_path.iterdir()] == ["m"]


def test_the_globe_can_follow_the_voice():
    buf, rate = io.BytesIO(), 24000
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes(np.concatenate([np.zeros(rate // 2), np.sin(np.arange(rate // 2) / 9) * 9000]).astype("<i2").tobytes())
    levels = speech.loudness(buf.getvalue())
    assert max(levels[:7]) == 0 and min(levels[10:-1]) > 0.5 and max(levels) <= 1


def test_an_answer_is_spoken_while_it_is_still_being_written(monkeypatch):
    played, silent = [], []
    monkeypatch.setattr(speech, "synthesize", lambda text, *a, **k: text.encode())
    monkeypatch.setattr(speech, "_sound", lambda wav: played.append(wav.decode()))
    monkeypatch.setattr(speech, "on_level", silent.append)
    talk = speech.Talk({"voice": {"tts_engine": "phonon"}}, lambda text, turn: played.append("system: " + text))
    for part in ("Eight mill", "iseconds, all good. ", "Your conn"):
        talk.feed(part)
    time.sleep(0.15)
    assert played == ["Eight milliseconds, all good."] and not silent  # the globe goes on speaking until the end
    talk.feed("ection is fine")
    talk.end()
    time.sleep(0.15)
    assert played[1:] == ["Your connection is fine."] and silent == [None]
    talk = speech.Talk({"voice": {"tts_engine": "phonon"}}, lambda text, turn: played.append(text))
    talk.feed("This is said out loud. ")
    time.sleep(0.15)
    speech.stop()
    talk.feed("This is not said any more. ")
    talk.end()
    time.sleep(0.15)
    assert played[2:] == ["This is said out loud."]


def test_a_voice_that_breaks_halfway_does_not_say_anything_twice(monkeypatch):
    said = []

    def make(text, *a, **k):
        if "second" in text:
            raise RuntimeError("broken")
        return text.encode()

    monkeypatch.setattr(speech, "synthesize", make)
    monkeypatch.setattr(speech, "_sound", lambda wav: (time.sleep(0.1), said.append(wav.decode())))
    talk = speech.Talk({"voice": {"tts_engine": "phonon"}}, lambda text, turn: said.append("system: " + text))
    talk.feed("This is the first one. ")
    time.sleep(0.03)
    talk.feed("This is the second one. And the third one. ")
    talk.end()
    time.sleep(0.4)
    assert said == ["This is the first one.", "system: This is the second one. And the third one."]


def test_what_is_not_for_the_ear_is_left_out(monkeypatch):
    assert speech.finished("It is 5.2 ms, e.g. fast. Go") == (["It is 5.2 ms, e.g. fast."], "Go")
    assert speech.finished("Sure. Here it comes now. ```py\nprint('a. b')") == (["Sure. Here it comes now."], "```py\nprint('a. b')")
    said = []
    speech.say("## Plan\n1. **Friday**: fly in\n2. Saturday: the fort\n```sh\nls. x\n```\nThat's it", {}, lambda text, turn: said.append(text))
    time.sleep(0.1)
    assert said == ["Plan 1. Friday: fly in. 2. Saturday: the fort. That's it."]
    speech.say("42. That is six times seven.", {}, lambda text, turn: said.append(text))
    time.sleep(0.1)
    assert said[1:] == ["42. That is six times seven."]


@pytest.mark.parametrize("words,change", [("louder", 10), ("turn it up", 10), ("volume up", 10), ("quieter", -10), ("turn the volume down", -10)])
def test_louder_is_louder(words, change):
    from jarvis import fast_path
    assert fast_path.match(words).args == {"change": change}


def test_the_core_speaks_the_right_answers(monkeypatch, store):
    heard = []

    class Talk:
        def __init__(self, settings, fallback, turn=None):
            self.text, self.turn = "", turn

        def feed(self, text):
            self.text += text

        def forget(self):
            self.text = ""

        def end(self):
            if self.text and self.turn in (None, speech.turn()):
                heard.append(self.text)

    monkeypatch.setattr(speech, "Talk", Talk)
    hub = gateway.Hub.__new__(gateway.Hub)
    hub._speak_all = hub._reply_open = False
    hub._reply_turn = speech.turn()
    hub._speak_reply, hub._talk, hub._voice_settings, hub._wake_ack = True, None, {}, (True, "Yes?", "")

    def turn(text, **done):
        for m in ({"type": "assistant.start"}, {"type": "assistant.delta", "text": text}, {"type": "assistant.done", **done}):
            hub._track_reply(m)

    turn("I'll look", has_tools=True)
    turn("Here it is.")
    turn("typed, so not spoken")
    assert heard == ["Here it is."]
    hub._speak_reply = True
    hub._track_reply({"type": "approval.request", "summary": "Push BeeDee", "tier": 3, "can_remember": False, "by_word": False})
    turn("Pushed.")
    assert heard[1:] == ["Push BeeDee. Are you sure?", "Pushed."]
    hub._speak_reply = True
    hub._track_reply({"type": "notice", "message": "Say “yes, go ahead”", "say": "Read me the button."})
    assert heard[3:] == ["Read me the button."] and hub._asked == 0.0
    # What Jarvis asks may not hold the words of the answer, or the answer is taken for its own voice.
    assert not any(hearing.is_echo(a, q, True) for a in ("yes, go ahead", "yes, do it", "yes, always")
                   for q in ("Are you sure?", "Should I?", "Shall I use it?", "That one is bigger. Please read me the button on the card."))

    heard.clear()
    hub._speak_reply = True
    hub._track_reply({"type": "user.echo"})
    speech.stop()  # "Jarvis …" while the model is still thinking
    turn("Not over the user's own words.")
    hub._speak_reply = True
    hub._track_reply({"type": "user.echo"})
    speech.stop()  # "Jarvis, yes"
    hub._track_reply({"type": "approval.resolved"})
    turn("It's done.")
    assert heard == ["It's done."]
    for end in ({"type": "assistant.done", "cancelled": True}, {"type": "state", "state": "idle"}):
        hub._speak_reply = True
        hub._track_reply({"type": "user.echo"})
        hub._track_reply(end)
        turn("typed, so not spoken")
    assert heard == ["It's done."]


def test_the_tools_of_a_conversation_stay_so_the_model_need_not_read_everything_again():
    from jarvis import steady
    from jarvis.tools import relevance

    base = relevance.select("", steady.GREETING, "lean")
    for usual in ("find my resume", "commit beedee with the message fix login", "what is my ping", "open spotify"):
        assert relevance.select(usual, steady.GREETING, "lean") == base
    asked = [*steady.GREETING, {"role": "user", "content": "delete the note about milk"}]
    assert "note_delete" in relevance.select("thanks, what is my ping", asked, "lean")


def test_a_reminder_waits_for_the_answer_and_the_other_way_round(monkeypatch):
    said = []
    voice = {"voice": {"tts_engine": "phonon"}}
    monkeypatch.setattr(speech, "synthesize", lambda text, *a, **k: text.encode())
    monkeypatch.setattr(speech, "_sound", lambda wav: (speech._cancel.wait(0.05), said.append(wav.decode())))
    talk = speech.Talk(voice, lambda *a: None)
    talk.feed("This is the first one. ")
    speech.say("The pasta is done.", voice, lambda *a: None)
    talk.feed("This is the last one. ")
    talk.end()
    speech.say("And here is the next answer.", voice, lambda *a: None)
    time.sleep(0.6)
    assert said == ["This is the first one.", "This is the last one.", "The pasta is done.", "And here is the next answer."]


def test_no_sound_from_the_player_means_the_system_voice(monkeypatch):
    said, levels = [], []

    def broken(wav):
        raise RuntimeError("no output device")

    monkeypatch.setattr(speech, "synthesize", lambda text, *a, **k: text.encode())
    monkeypatch.setattr(speech, "_sound", broken)
    text = " ".join(f"This is long sentence number {n}, which goes on and on for a good while, so that it is made into "
                    "a clip of its own and not together with the others." for n in "abcdef")
    speech.say(text, {"voice": {"tts_engine": "phonon"}}, lambda text, turn: said.append(text))
    time.sleep(0.4)
    assert said == [text] and speech._queue_end.is_set()
    monkeypatch.setattr(speech, "on_level", levels.append)
    speech.stop()  # between two sentences nothing is playing, and the globe must come to rest all the same
    assert levels == [None]


def test_what_the_fixed_replies_say_is_true(tmp_path, monkeypatch):
    import asyncio

    from jarvis import fast_path, tools, vision
    from jarvis.tools import media, timer_tools, vision_tools, weather_tools

    assert fast_path.match("aqi").tool == "air_quality" and fast_path.match("what's on my clipboard") is None
    monkeypatch.setattr(vision, "capture_screen", lambda *a: b"png")
    monkeypatch.setattr(vision_tools, "_pictures", lambda: tmp_path)
    shot = fast_path.match("take a screenshot")
    asyncio.run(tools.REGISTRY[shot.tool].handler(tools.REGISTRY[shot.tool].validate(shot.args)))
    assert [p.read_bytes() for p in tmp_path.iterdir()] == [b"png"]
    asked = []
    monkeypatch.setattr(media.host, "IS_MAC", True)
    monkeypatch.setattr(media.host, "mac", type("Mac", (), {"volume": staticmethod(lambda *a: asked.append(a) or {})}), raising=False)
    for args in ({"change": 10}, {"change": -10}, {"percent": 40}, {"mute": True}):
        media._volume(media.VolumeArgs(**args))
    assert [a[2] for a in asked] == [False, None, False, True]
    monkeypatch.setitem(timer_tools._stopwatch, "running", False)
    monkeypatch.setitem(timer_tools._stopwatch, "elapsed", 83.4)
    assert asyncio.run(timer_tools.stopwatch(timer_tools.StopwatchArgs(action="stop")))["spoken"] == "Stopped at 1 minute 23 seconds."

    def weather(code, hours, day=80):
        report = {"current": {"code": code, "condition": weather_tools.describe_code(code), "temperature": 20, "feels_like": 20,
                              "time": "2026-12-25T21:00"}, "place": {"name": "Pune, India"}, "units": {"temperature": "°C"},
                  "daily": [{"precip_chance": day, "code": 61}],
                  "hourly": [{"time": f"2026-12-25T{21 + i}:00", "precip_chance": p, "code": c} for i, (p, c) in enumerate(hours)]}
        return weather_tools.spoken(report).split("°C. ")[1:] or [""]

    assert weather(0, [(0, 0), (0, 1)]) == ["It should stay dry today."]  # it rained in the morning
    assert weather(0, [(0, 0), (70, 61)]) == ["Take an umbrella, the chance of rain is 70%."]
    assert weather(95, [(5, 95)]) == weather(75, [(0, 75)]) == weather(0, [(80, 73)]) == [""]
    assert weather_tools.spoken_air({"primary": {"category": "Moderate", "value": 193, "dominant": "PM10"}}, True) == \
        "Air quality is moderate, the index is 193, mostly PM10."


def test_a_quick_command_is_remembered_as_something_done(store):
    """From bare sentences like "Opening Code now." the small model learnt to promise things instead of doing them."""
    import asyncio

    from jarvis import steady
    from jarvis.orchestrator import Orchestrator
    from jarvis.tools import relevance

    async def go():
        async def quiet(m):
            pass

        orch = Orchestrator(store, None, quiet)

        async def execute(run, call):
            return orch._tool_message(call, {"result": {"spoken": "Air quality is good."}}, is_error=False)

        orch._execute = execute
        await orch.submit("aqi")
        await orch._task
        return store.get_messages(await orch.conversation_id(), 20)

    kept = asyncio.run(go())
    assert [m["role"] for m in kept] == ["user", "assistant", "tool", "assistant"]
    assert kept[1]["tool_calls"][0]["name"] == "air_quality" and kept[3]["content"] == "Air quality is good."
    assert relevance.select("what is my ping", kept, "lean") == relevance.select("", steady.GREETING, "lean")


@pytest.mark.parametrize(("words", "kept"), [
    ("Remember that my standup is at ten thirty.", "my standup is at ten thirty"), ("hey, don't forget that I like tea", "I like tea"),
    ("remember that I have to call Ana tomorrow", None), ("remember that the oven is off in 20 minutes", None),
    ("remember that my password is hunter2", None), ("do you remember that song", None), ("remember to buy milk", None)])
def test_what_is_to_be_remembered_is_really_saved(words, kept):
    from jarvis import fast_path
    found = fast_path.match(words)
    assert (found and (found.tool, found.args)) == (("memory_remember", {"text": kept}) if kept else None)
