"""The wake word after Jarvis has been quit: the listener loop, the handoff, and what starts at sign-in.

No microphone and no real processes: the listener and the launcher are injected.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from jarvis import sentinel, tray
from jarvis.gateway import validate_settings_patch
from jarvis.store import Store

ON = {"voice": {"wake_word": True, "wake_ack": True, "wake_aliases": ["jar this"], "wake_sensitivity": 0.6},
      "background": {"wake_when_closed": True}, "assistant_name": "Friday"}


class FakeListener:
    def __init__(self, on_wake: Any) -> None:
        self.on_wake = on_wake
        self.state = "off"
        self.error = ""
        self.capture_enabled = True
        self.request_stt: Any = "cloud"
        self.applied: list[tuple] = []
        self.stopped = 0

    def apply(self, enabled: bool, sensitivity: float, aliases: Any = (), model: str = "", corrections: Any = None,
              name: str = "") -> None:
        self.applied.append((enabled, sensitivity, tuple(aliases), model, name))
        self.state = "listening"

    def stop(self) -> None:
        self.stopped += 1
        self.state = "off"


def build(settings: dict, tmp_path, stop: threading.Event | None = None, **extra: Any):
    made: list[FakeListener] = []
    launches: list[int] = []
    chimes: list[int] = []

    def make(on_wake: Any) -> FakeListener:
        made.append(FakeListener(on_wake))
        return made[-1]

    s = sentinel.Sentinel(settings, make_listener=make, launch=lambda: launches.append(1),
                          should_stop=(stop or threading.Event()).is_set, chime=lambda: chimes.append(1),
                          handoff_path=tmp_path / "handoff.json", sleep=lambda _s: time.sleep(0.005), **extra)
    return s, made, launches, chimes


def run_in_thread(s: sentinel.Sentinel) -> tuple[threading.Thread, list[int]]:
    codes: list[int] = []
    thread = threading.Thread(target=lambda: codes.append(s.run(poll=0.005)), daemon=True)
    thread.start()
    return thread, codes


def wait_for(condition: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert condition()


def test_the_name_starts_jarvis_once_and_the_rest_of_the_sentence_is_handed_over(tmp_path):
    s, made, launches, chimes = build(ON, tmp_path)
    thread, codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    listener = made[0]
    assert listener.capture_enabled is False and listener.request_stt is None   # one utterance, never the cloud
    assert listener.applied[0] == (True, 0.6, ("jar this",), "base.en", "friday")
    listener.on_wake(0.9, "", "early")
    listener.on_wake(0.9, "", "early")          # the same word reaching a second path must not start a second copy
    assert launches == [1] and chimes == [1]
    listener.on_wake(1.0, "open Chrome", "final")
    thread.join(3)
    assert codes == [0] and listener.stopped == 1
    assert json.loads((tmp_path / "handoff.json").read_text("utf-8"))["text"] == "open Chrome"
    assert sentinel.read_handoff(tmp_path / "handoff.json") == "open Chrome"
    assert sentinel.read_handoff(tmp_path / "handoff.json") is None             # read once, then gone


def test_a_wake_with_nothing_after_it_ends_without_a_handoff(tmp_path):
    s, made, launches, _ = build(ON, tmp_path)
    thread, codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    made[0].on_wake(0.8, "", "early")
    made[0].on_wake(0.8, "", "final")
    thread.join(3)
    assert codes == [0] and launches == [1] and not (tmp_path / "handoff.json").exists()


def test_it_stops_waiting_for_the_sentence_after_the_request_window(tmp_path):
    now = [100.0]
    s, made, launches, _ = build(ON, tmp_path, clock=lambda: now[0])
    thread, codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    made[0].on_wake(0.8, "", "early")
    time.sleep(0.05)
    assert thread.is_alive()                     # still inside the window
    now[0] += sentinel.REQUEST_WINDOW_S + 0.1
    thread.join(3)
    assert codes == [0] and launches == [1]
    made[0].on_wake(1.0, "too late", "final")    # a sentence that arrives after the window is not handed over
    assert not (tmp_path / "handoff.json").exists()


def test_speech_without_the_name_does_nothing(tmp_path):
    s, made, launches, _ = build(ON, tmp_path)
    thread, _codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    made[0].on_wake(0.0, "what a nice day", "final")
    time.sleep(0.05)
    assert thread.is_alive() and launches == [] and not (tmp_path / "handoff.json").exists()
    s.stop()
    thread.join(3)


def test_it_exits_when_jarvis_starts_or_the_user_stops_it(tmp_path):
    stop = threading.Event()
    s, made, launches, _ = build(ON, tmp_path, stop)
    thread, codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    assert thread.is_alive()
    stop.set()
    thread.join(3)
    assert codes == [0] and launches == [] and made[0].stopped == 1

    s, made, launches, _ = build(ON, tmp_path)
    thread, codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    s.stop()                                     # "Stop listening" on the icon
    thread.join(3)
    assert codes == [0] and launches == []


@pytest.mark.parametrize("settings", [
    {"voice": {"wake_word": False}, "background": {"wake_when_closed": True}},
    {"voice": {"wake_word": True}, "background": {"wake_when_closed": False}},
    {},
])
def test_it_never_listens_when_switched_off(settings, tmp_path):
    s, made, launches, _ = build(settings, tmp_path)
    assert s.run() == 0 and made == [] and launches == []
    assert not sentinel.wanted(settings)


def test_a_microphone_that_keeps_failing_ends_the_listener_with_an_error(tmp_path):
    s, made, _launches, _ = build(ON, tmp_path)

    class Broken(FakeListener):
        def apply(self, *args: Any, **kwargs: Any) -> None:
            super().apply(*args, **kwargs)
            self.state, self.error = "error", "The microphone could not be opened."

    s._make_listener = lambda on_wake: made.append(Broken(on_wake)) or made[-1]
    assert s.run(poll=0.001) == 2
    assert len(made[0].applied) == 1 + sentinel.MIC_RETRIES     # tried again, then gave up rather than spin


def test_opening_from_the_icon_starts_jarvis_and_ends_the_listener(tmp_path):
    s, made, launches, chimes = build(ON, tmp_path)
    thread, codes = run_in_thread(s)
    wait_for(lambda: made and made[0].applied)
    s.wake_now()
    s.wake_now()
    thread.join(3)
    assert codes == [0] and launches == [1] and chimes == []


def test_an_old_handoff_is_ignored(tmp_path):
    path = tmp_path / "handoff.json"
    path.write_text(json.dumps({"text": "delete everything", "at": time.time() - 61}), "utf-8")
    assert sentinel.read_handoff(path) is None and not path.exists()
    path.write_text("not json", "utf-8")
    assert sentinel.read_handoff(path) is None
    assert sentinel.wait_for_handoff(0.0, path) is None
    sentinel.write_handoff("open notepad", path)
    assert sentinel.wait_for_handoff(1.0, path) == "open notepad"


def test_what_starts_at_sign_in():
    wake_on = {"voice": {"wake_word": True}}
    assert tray.login_mode_for({"background": {"start_at_login": True}, **wake_on}) == "app"
    assert tray.login_mode_for({"background": {"start_at_login": False, "wake_when_closed": True}, **wake_on}) == "sentinel"
    assert tray.login_mode_for({"background": {}, **wake_on}) == "sentinel"            # on by default with the wake word
    assert tray.login_mode_for({"background": {"wake_when_closed": False}, **wake_on}) is None
    assert tray.login_mode_for({"background": {"wake_when_closed": True}, "voice": {"wake_word": False}}) is None
    assert tray.login_mode_for({}) is None
    assert tray.login_command("sentinel").endswith("-m jarvis --sentinel")
    assert tray.login_command("app").endswith("-m jarvis --background")


@pytest.mark.skipif(not tray.AVAILABLE, reason="the sign-in list is Windows only")
def test_sign_in_entry_switches_between_the_app_and_the_listener(monkeypatch):
    monkeypatch.setattr(tray, "_RUN_NAME", "JarvisTestSentinelEntry")  # never touch the user's real entry
    try:
        assert tray.login_entry() is None
        tray.set_login_entry("sentinel")
        assert tray.login_entry() == "sentinel" and not tray.starts_at_login()
        tray.set_login_entry("app")
        assert tray.login_entry() == "app" and tray.starts_at_login()
        tray.set_login_entry(None)
        assert tray.login_entry() is None
    finally:
        tray.set_login_entry(None)


def test_the_setting_is_a_boolean_and_on_by_default():
    assert validate_settings_patch({"background": {"wake_when_closed": False}}) == {
        "background": {"wake_when_closed": False}}
    with pytest.raises(ValueError):
        validate_settings_patch({"background": {"wake_when_closed": "yes"}})
    store = Store(":memory:")
    try:
        settings = store.get_settings()
        assert settings["background"]["wake_when_closed"] is True
        assert not sentinel.wanted(settings)     # but the wake word itself is opt-in, so nothing listens unasked
    finally:
        store.close()


@pytest.mark.skipif(not tray.AVAILABLE, reason="the notification area is Windows only")
def test_the_listeners_icon_is_not_mistaken_for_a_running_jarvis(monkeypatch):
    monkeypatch.setattr(tray, "_CLASS", "JarvisSentinelIconTest")
    monkeypatch.setattr(tray, "_TITLE", "JarvisSentinelIconTest-app")
    stopped: list[int] = []
    icon = tray.Tray("Jarvis", on_open=lambda: None, on_quit=lambda: stopped.append(1), on_toggle_wake=None,
                     status=lambda: (sentinel.STATUS_LINE, True), title="JarvisSentinelIconTest-listener",
                     quit_label="Stop listening")
    assert icon.start() and icon.active
    try:
        assert not tray.is_running() and not tray.summon_running_copy()
        assert icon._tooltip() == sentinel.STATUS_LINE
    finally:
        icon.stop()
