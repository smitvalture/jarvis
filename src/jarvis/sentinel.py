"""The wake word after Jarvis has been quit (Windows).

`python -m jarvis --sentinel` is a small process with no core and no window. It listens for the wake word
with the same local listener the app uses and, when it hears the name, starts Jarvis. Anything said right
after the name ("Jarvis, open Chrome") is left in a handoff file that the freshly started app acts on.

It shows its own notification-area icon for as long as it runs, so the microphone is never in use unseen,
and it only runs when both the wake word and "keep listening after Jarvis is quit" are switched on.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import tray
from .config import DATA_DIR, DB_PATH, PORT, ROOT, ensure_dirs

log = logging.getLogger("jarvis.sentinel")

AVAILABLE = sys.platform == "win32"
HANDOFF_PATH = DATA_DIR / "wake_handoff.json"
HANDOFF_MAX_AGE_S = 60.0
REQUEST_WINDOW_S = 8.0  # after the name: how long the rest of the sentence may take to arrive
MIC_RETRIES = 2
_MUTEX = f"JarvisSentinel-{PORT}"
_STOP_EVENT = f"JarvisSentinelStop-{PORT}"
_ICON_TITLE = f"JarvisSentinel-{PORT}"
STATUS_LINE = "Jarvis is closed · microphone on, listening for the wake word"


def wanted(settings: dict[str, Any]) -> bool:
    """The listener runs only when the wake word is on and the user has not turned this off."""
    return bool((settings.get("voice") or {}).get("wake_word")) and bool(
        (settings.get("background") or {}).get("wake_when_closed", True))


# -- handoff: what was said after the name, for the app that is starting ---------------------------

def write_handoff(text: str, path: Path | None = None) -> None:
    path = path or HANDOFF_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": text[:2000], "at": time.time()}, ensure_ascii=False), "utf-8")


def read_handoff(path: Path | None = None, max_age: float = HANDOFF_MAX_AGE_S) -> str | None:
    """The waiting request, or None. "" means a wake with nothing said after it. The file is removed once read."""
    path = path or HANDOFF_PATH
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    try:
        path.unlink()
    except OSError:
        pass
    if not isinstance(data, dict) or time.time() - float(data.get("at") or 0) > max_age:
        return None  # left over from an earlier day: never act on an old sentence
    return str(data.get("text") or "")


def wait_for_handoff(timeout: float = 10.0, path: Path | None = None) -> str | None:
    """Give the listener a moment to finish transcribing the sentence that woke Jarvis."""
    deadline = time.monotonic() + timeout
    while True:
        text = read_handoff(path)
        if text is not None or time.monotonic() >= deadline:
            return text
        time.sleep(0.25)


# -- starting processes ----------------------------------------------------------------------------

def _spawn(flag: str | None) -> None:
    args = [tray.windowless_python(), "-m", "jarvis"] + ([flag] if flag else [])
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, cwd=str(ROOT), creationflags=flags, close_fds=True,  # noqa: S603 - fixed arguments
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def launch_app(woke: bool = True) -> None:
    _spawn("--woke" if woke else None)


def spawn_sentinel() -> None:
    """Start the listener as its own process (called by the app as it quits)."""
    if AVAILABLE:
        _spawn("--sentinel")


def signal_stop() -> None:
    """Tell a running listener to exit: the app is starting and will listen for itself."""
    if not AVAILABLE:
        return
    import pywintypes
    import win32event

    try:
        handle = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, _STOP_EVENT)
    except pywintypes.error:
        return  # no listener is running
    try:
        win32event.SetEvent(handle)
    finally:
        handle.Close()


# -- the listener loop -----------------------------------------------------------------------------

def configure(listener: Any, settings: dict[str, Any]) -> None:
    """Tune the listener the way the app does (see Hub._apply_wake), but never send audio anywhere."""
    voice = settings.get("voice") or {}
    from .wake import answer_to

    listener.capture_enabled = False  # a wake is completed in one utterance; the app takes over from there
    listener.request_stt = None
    listener.apply(True, float(voice.get("wake_sensitivity", 0.5)), list(voice.get("wake_aliases") or []),
                   str(voice.get("stt_model") or "base.en"), voice.get("corrections") or {}, answer_to(settings))


class Sentinel:
    """Listens until the name is heard, starts Jarvis once, hands over the rest of the sentence, and ends."""

    def __init__(self, settings: dict[str, Any], *, make_listener: Callable[[Callable[[float, str, str], None]], Any],
                 launch: Callable[[], None], should_stop: Callable[[], bool],
                 chime: Callable[[], None] | None = None, handoff_path: Path | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings
        self._make_listener, self._launch, self._should_stop = make_listener, launch, should_stop
        self._chime, self._handoff_path, self._clock, self._sleep = chime, handoff_path, clock, sleep
        self._lock = threading.Lock()
        self.launched = False
        self._woke_at = 0.0
        self._done = threading.Event()
        self._stop_asked = threading.Event()

    def stop(self) -> None:
        """Ask the loop to end (the icon's "Stop listening")."""
        self._stop_asked.set()

    def wake_now(self) -> None:
        """Open Jarvis without a spoken wake (the icon's "Open")."""
        with self._lock:
            if self.launched:
                return
            self.launched = True
        self._start_app()
        self._done.set()

    def _start_app(self) -> None:
        try:
            self._launch()
        except Exception:
            log.exception("Jarvis could not be started")

    def on_wake(self, score: float, text: str, stage: str) -> None:
        """Runs on a listener thread. Stages are documented on wake.WakeHandler."""
        if stage == "early":
            with self._lock:
                if self.launched:
                    return
                self.launched = True
                self._woke_at = self._clock()
            log.info("wake word heard while Jarvis was closed (confidence %.2f): starting it", score)
            if self._chime and (self.settings.get("voice") or {}).get("wake_ack", True):
                try:
                    self._chime()
                except Exception:
                    log.debug("chime failed", exc_info=True)
            self._start_app()
        elif stage in ("final", "ended"):
            with self._lock:
                woke_at = self._woke_at
            if not woke_at:
                return
            if stage == "final" and text.strip() and self._clock() - woke_at <= REQUEST_WINDOW_S:
                try:
                    write_handoff(text.strip(), self._handoff_path)
                except OSError:
                    log.exception("the spoken request could not be handed over")
            self._done.set()

    def run(self, poll: float = 0.25) -> int:
        if not wanted(self.settings):
            log.info("the wake word or listening-while-closed is off: nothing to do")
            return 0
        listener = self._make_listener(self.on_wake)
        configure(listener, self.settings)
        retries = 0
        try:
            while True:
                if self._done.is_set():
                    return 0
                with self._lock:
                    woke_at = self._woke_at
                if woke_at:
                    # Jarvis is starting. Stay only long enough to catch the rest of the sentence.
                    if self._clock() - woke_at >= REQUEST_WINDOW_S:
                        return 0
                elif self._stop_asked.is_set() or self._should_stop():
                    return 0
                elif getattr(listener, "state", "") == "error":
                    if retries >= MIC_RETRIES:
                        log.error("the wake listener keeps failing: %s", getattr(listener, "error", ""))
                        return 2
                    retries += 1
                    log.warning("the wake listener stopped (%s); retry %d", getattr(listener, "error", ""), retries)
                    listener.stop()
                    self._sleep(2.0)
                    configure(listener, self.settings)
                self._sleep(poll)
        finally:
            try:
                listener.stop()
            except Exception:
                log.debug("stopping the listener failed", exc_info=True)


# -- entry point -----------------------------------------------------------------------------------

def _setup_logging() -> None:
    ensure_dirs()
    handler = logging.handlers.RotatingFileHandler(DATA_DIR / "sentinel.log", maxBytes=500_000, backupCount=1,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handlers: list[logging.Handler] = [handler]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)
    for noisy in ("faster_whisper", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main() -> int:
    if not AVAILABLE:
        print("Listening for the wake word while Jarvis is closed is available on Windows only.")
        return 0
    import win32api
    import win32event
    import winerror

    from .store import Store

    _setup_logging()
    mutex = win32event.CreateMutex(None, False, _MUTEX)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        log.info("a wake listener is already running")
        return 0
    stop_event = win32event.CreateEvent(None, False, False, _STOP_EVENT)
    try:
        if tray.is_running():
            log.info("Jarvis is running and listens for itself")
            return 0
        store = Store(DB_PATH)
        try:
            settings = store.get_settings()
        finally:
            store.close()
        if not wanted(settings):
            log.info("the wake word or listening-while-closed is off: exiting")
            return 0

        def should_stop() -> bool:
            signalled = win32event.WaitForSingleObject(stop_event, 0) == win32event.WAIT_OBJECT_0
            return signalled or tray.is_running()

        def make_listener(on_wake: Callable[[float, str, str], None]) -> Any:
            from .wake import WakeListener

            return WakeListener(on_wake)

        def chime() -> None:
            from . import ack

            ack.chime()

        sentinel = Sentinel(settings, make_listener=make_listener, launch=launch_app, should_stop=should_stop,
                            chime=chime)
        name = (settings.get("assistant_name") or "J.A.R.V.I.S").replace(".", "")

        def open_from_icon() -> None:
            sentinel._launch = lambda: launch_app(woke=False)  # opened by hand: there is no spoken request to wait for
            sentinel.wake_now()

        icon = tray.Tray(name, on_open=open_from_icon, on_quit=sentinel.stop, on_toggle_wake=None,
                         status=lambda: (STATUS_LINE.replace("Jarvis", name, 1), True), title=_ICON_TITLE,
                         quit_label="Stop listening")
        icon.start()
        deadline = time.monotonic() + 90  # right after sign-in the taskbar may not exist yet; the icon adds itself
        while not icon.active and time.monotonic() < deadline and not should_stop():
            time.sleep(0.5)
        if not icon.active:
            # Never listen without something on screen that says so.
            log.error("no notification-area icon could be shown, so the listener will not run")
            icon.stop()
            return 3
        log.info("listening for the wake word while Jarvis is closed")
        try:
            code = sentinel.run()
        finally:
            icon.stop()
        if sentinel.launched:
            time.sleep(0.6)  # let the chime finish before the process goes
        log.info("wake listener ended (%d)", code)
        return code
    finally:
        stop_event.Close()
        mutex.Close()
