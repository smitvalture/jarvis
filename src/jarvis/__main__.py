"""Entry point: start the core (uvicorn on a background thread) and the HUD window (main thread)."""

from __future__ import annotations

from . import crash  # first, so that an error while the rest is loaded is written down too

# isort: split
import argparse
import logging
import logging.handlers
import os
import secrets as pysecrets
import sys
import threading
import time
from typing import Any

import uvicorn

from . import __version__, floating, sentinel, tray, updates, work
from .config import DB_PATH, HOST, LOG_PATH, PORT, ensure_dirs
from .gateway import Hub, create_app
from .hotkeys import HotkeyThread
from .store import Store
from .protocol import msg
from .providers import ollama_native
from .secrets import redact


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.getMessage()))
        record.args = ()
        return True


def _setup_logging(verbose: bool) -> None:
    ensure_dirs()
    handler: logging.Handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fmt = logging.Formatter('{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":%(message)r}')
    handlers = [handler]
    if sys.stderr is not None:  # there is no console when Windows starts Jarvis at sign-in
        handlers.append(logging.StreamHandler(sys.stderr))
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(_RedactFilter())
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers, force=True)
    for noisy in ("httpx", "httpx2", "httpcore", "openai", "anthropic", "uvicorn.access", "pywebview"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis", description="Jarvis desktop assistant")
    parser.add_argument("--no-window", action="store_true", help="run the core only and print the HUD URL")
    parser.add_argument("--exit-with-parent", action="store_true",
                        help="with --no-window: stop when the program that started this one is gone (the Mac app)")
    parser.add_argument("--background", action="store_true",
                        help="start without showing the window (used when starting at sign-in)")
    parser.add_argument("--sentinel", action="store_true",
                        help="listen for the wake word only, and start Jarvis when it is heard (Windows)")
    parser.add_argument("--woke", action="store_true",
                        help="started by the wake word while closed: show the window and act on what was said")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--doctor", action="store_true",
                        help="check what works on this computer and print a report, then exit")
    parser.add_argument("--json", action="store_true", help="with --doctor: print the report as JSON")
    args = parser.parse_args()
    parent = os.getppid()
    if args.doctor:
        from . import doctor

        sys.exit(doctor.main(as_json=args.json))
    if args.sentinel:
        sys.exit(sentinel.main())
    if not args.no_window and tray.summon_running_copy():
        crash.write("INFO", "Jarvis is already running: its window, perhaps hidden, has been asked to come forward")
        return
    try:
        sentinel.signal_stop()  # the listener that runs while Jarvis is closed steps aside: Jarvis listens itself
    except Exception:  # noqa: BLE001 - never a reason not to start
        pass
    _setup_logging(args.verbose)
    log = logging.getLogger("jarvis")
    log.info("Jarvis %s starts as process %d%s", __version__, os.getpid(), ", in the background" if args.background else "")
    if not args.no_window and _setup_takes_over(hidden=args.background, install=not args.woke):
        log.info("the setup is at work and starts Jarvis when it is done")
        return

    # A fixed token is honoured only for development so the Vite dev server can reconnect across restarts.
    token = os.environ.get("JARVIS_TOKEN") or pysecrets.token_urlsafe(32)
    hud_host = "127.0.0.1" if HOST == "0.0.0.0" else HOST
    url = f"http://{hud_host}:{PORT}/#t={token}"

    window_ref: dict[str, Any] = {}
    background: dict[str, Any] = {"quitting": False, "told": False, "icon": None}

    def window_control(action: str) -> None:
        win = window_ref.get("win")
        if not win:
            return
        if action == "minimize":
            win.minimize()
        elif action == "toggle_maximize":
            _toggle_max(win, window_ref)
        elif action == "close":
            win.destroy()  # asks closing() below, which hides the window instead when Jarvis is to keep running

    def closing() -> bool:
        """Called for every way of closing the window. False keeps it: Jarvis hides and stays running."""
        icon = background["icon"]
        if background["quitting"] or icon is None or not icon.active:
            return True
        try:
            keep = bool((hub.store.get_settings().get("background") or {}).get("keep_running", True))
        except Exception:
            log.exception("could not read the background setting; closing normally")
            return True
        if not keep:
            return True
        # Hiding must not happen inside the close event itself, so it is done a moment later.
        threading.Timer(0.05, hide_window).start()
        return False

    def hide_window() -> None:
        win = window_ref.get("win")
        if not win:
            return
        try:
            win.hide()
        except Exception:
            log.exception("hiding the window failed")
            return
        icon = background["icon"]
        if icon is not None and not background["told"]:
            background["told"] = True
            line, _ = hub.background_status()
            icon.notify(f"{icon.name} is still running",
                        f"{line}. Click this icon to open it, or right-click it to quit.")

    def quit_app() -> None:
        background["quitting"] = True
        win = window_ref.get("win")
        if win:
            win.destroy()

    hub = Hub(token, window_control=None if args.no_window else window_control)
    server = uvicorn.Server(uvicorn.Config(create_app(hub), host=HOST, port=PORT, log_config=None,
                                           ws_max_size=200_000, access_log=False))
    server_thread = threading.Thread(target=server.run, name="jarvis-core", daemon=True)
    server_thread.start()
    deadline = time.monotonic() + 15
    while not server.started and server_thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        log.error("core failed to start on %s:%s (is another Jarvis running?)", HOST, PORT)
        sys.exit(1)

    def bring_forward() -> None:  # used by the wake word; it sends its own ui.focus with the reason
        win = window_ref.get("win")
        if not win:
            return
        from .shell import force_foreground

        try:
            # Restore through pywebview so the WebView2 control is resized and repainted with the window;
            # then raise and focus it with Win32, which pywebview cannot do from a background process.
            win.restore()
            win.show()
            if not force_foreground():
                log.warning("could not bring the Jarvis window to the front")
        except Exception:
            log.exception("bringing the window forward failed")

    def summon() -> None:
        bring_forward()
        hub.call_soon(lambda: hub.broadcast(msg("ui.focus", reason="hotkey")))

    def kill() -> None:
        hub.call_soon(hub.rest)

    def add_floating(main_window: Any) -> None:
        def wanted() -> bool:
            s = hub.store.get_settings()
            return bool(s["background"].get("floating_globe", True) and s.get("onboarding_complete") and not hub.game)

        globe = floating.attach(
            url.replace("/#", "/?float=1#"), main_window, wanted, hub.store.get_settings()["background"].get("floating_at"),
            moved=lambda at: hub.store.update_settings({"background": {"floating_at": list(at)}}),
            changed=lambda: hub.call_soon(hub.broadcast_integrations))
        if globe:
            hub.floats = lambda: globe.visible

    def quit_for_update() -> None:
        background["updating"] = True
        quit_app()

    hub.summon, hub.quit_for_update = bring_forward, quit_for_update
    hotkeys = HotkeyThread(summon, kill)
    if not args.exit_with_parent:  # the Mac app has its own
        hotkeys.start()
    if not args.no_window and tray.AVAILABLE:
        stored = hub.store.get_settings()
        name = (stored.get("assistant_name") or "J.A.R.V.I.S").replace(".", "")
        icon = tray.Tray(name, on_open=summon, on_quit=quit_app,
                         on_toggle_wake=lambda on: hub.call_soon(lambda: hub.set_wake_word(on)),
                         status=hub.background_status)
        icon.on_setup = quit_for_update
        if icon.start():
            background["icon"] = icon
            hub.can_background = True
        else:
            log.warning("no notification-area icon, so closing the window will quit Jarvis")
        try:  # keep the sign-in entry pointing at this copy if it was moved, and the setting honest if removed
            if tray.login_mode_for(stored) != tray.login_entry():
                tray.set_login_entry(tray.login_mode_for(stored))
        except OSError:
            log.warning("could not update the sign-in entry", exc_info=True)
    if args.woke:
        threading.Thread(target=_hand_over_wake, args=(hub, log), name="jarvis-woke", daemon=True).start()
    log.info("Jarvis %s core listening on %s:%s", __version__, HOST, PORT)

    try:
        if args.no_window:
            print(f"HUD: {url}", flush=True)
            while server_thread.is_alive() and not (args.exit_with_parent and os.getppid() != parent):
                time.sleep(0.5)
        else:
            from .shell import run_window

            settings = Store(DB_PATH).get_settings()
            title = (settings.get("assistant_name") or "J.A.R.V.I.S").replace(".", "")
            # Never hidden with no way to reach it, and never hidden when the user has just called it by name.
            hidden = args.background and not args.woke and background["icon"] is not None
            run_window(url, window_ref, title=title, hidden=hidden, on_closing=closing, add=add_floating)
    except KeyboardInterrupt:
        pass
    finally:
        listen_after = False
        if not args.no_window:
            try:  # read before the core closes the store
                listen_after = sentinel.AVAILABLE and sentinel.wanted(hub.store.get_settings())
            except Exception:
                log.debug("could not read the settings while quitting", exc_info=True)
        if background["icon"] is not None:
            background["icon"].stop()
        hotkeys.stop()
        server.should_exit = True
        server_thread.join(timeout=8)
        # The core does this too, but an open window can keep it from finishing in time
        ollama_native.SERVER.stop()
        work.JOBS.stop_all()
        if listen_after and not background.get("updating"):  # it would hold on to the files that are to be replaced
            try:  # Jarvis is quitting for real: a small listener stays so its name still brings it back
                sentinel.spawn_sentinel()
            except OSError:
                log.warning("could not start the wake listener", exc_info=True)


def _setup_takes_over(hidden: bool, install: bool) -> bool:
    """Windows: files are being replaced right now, or an update has been waiting for this start.

    The setup starts Jarvis when it is done."""
    if sys.platform != "win32":
        return False  # the Mac app does this itself, before it starts the core
    import pywintypes
    import win32con
    import win32event

    try:
        win32event.OpenMutex(win32con.SYNCHRONIZE, False, updates.SETUP_MUTEX)
        return True
    except pywintypes.error:
        pass  # no setup is at work
    try:
        if install and (setup := updates.take()):
            updates.start_setup(setup, hidden)
            return True
    except OSError:  # for example Smart App Control: then this version simply goes on
        logging.getLogger("jarvis").exception("the waiting update could not be started")
    return False


def _hand_over_wake(hub: Hub, log: logging.Logger) -> None:
    """Jarvis was started by its name: bring the HUD forward and act on what was said after the name."""
    text = sentinel.wait_for_handoff(10.0) or ""
    deadline = time.monotonic() + 45
    while not hub.clients and time.monotonic() < deadline:
        time.sleep(0.2)  # the HUD has not connected yet
    if not hub.clients:
        log.warning("the display never connected, so the spoken request was dropped")
        return
    time.sleep(0.5)  # let the HUD finish loading its first state before a request arrives

    async def deliver() -> None:
        await hub.broadcast(msg("ui.focus", reason="wake", text=""))
        if text:
            hub._speak_reply = True
            hub._handed_over = time.monotonic()
            hub.call_soon(hub.converse)
            await hub.broadcast(msg("voice.session", state="final", text=text[:2000]))

    hub.call_soon(deliver)


def _toggle_max(win: Any, ref: dict[str, Any]) -> None:
    if ref.get("maximized"):
        win.restore()
    else:
        win.maximize()
    ref["maximized"] = not ref.get("maximized")


if __name__ == "__main__":
    main()
