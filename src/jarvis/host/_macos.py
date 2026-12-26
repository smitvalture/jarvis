"""macOS implementations.

Built on tools that ship with macOS (osascript, pbcopy, afplay, say, open, pmset, networksetup, mdfind,
launchctl, log) and on PyObjC, which pywebview already installs. Scripts are fed to osascript on stdin and
receive every model- or user-supplied value as an argument, never interpolated into the script text (SEC-7).

Controlling other apps needs the user's consent in System Settings → Privacy & Security; when macOS
refuses, the error says exactly which switch to turn on.
"""

from __future__ import annotations

import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ..errors import ToolError

log = logging.getLogger(__name__)

ACCESSIBILITY_HELP = (
    "macOS has not allowed Jarvis to control other apps. Open System Settings → Privacy & Security → "
    "Accessibility, switch on the app you start Jarvis from (Terminal, iTerm, …), then try again."
)
AUTOMATION_HELP = (
    "macOS blocked Jarvis from sending commands to another app. Open System Settings → Privacy & Security → "
    "Automation and allow the app you start Jarvis from to control “System Events”, then try again."
)
SCREEN_HELP = (
    "macOS has not allowed Jarvis to see the screen. Open System Settings → Privacy & Security → "
    "Screen & System Audio Recording, switch on the app you start Jarvis from, then restart Jarvis."
)


def _env() -> dict[str, str]:
    # pbcopy/pbpaste/say only treat text as UTF-8 under a UTF-8 locale.
    return {**os.environ, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}


def _run(argv: list[str], *, text_in: str | None = None, timeout: float = 15) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, input=text_in, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=False, env=_env(),
                              stdin=subprocess.DEVNULL if text_in is None else None)
    except FileNotFoundError as exc:
        raise ToolError(f"{Path(argv[0]).name} is not available on this Mac.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{Path(argv[0]).name} did not answer within {int(timeout)} s.") from exc


def osascript(script: str, *args: str, jxa: bool = False, timeout: float = 20) -> str:
    """Run AppleScript (or JavaScript for Automation) and return what it returned."""
    argv = ["/usr/bin/osascript", *(["-l", "JavaScript"] if jxa else []), "-", *args]
    done = _run(argv, text_in=script, timeout=timeout)
    if done.returncode != 0:
        err = (done.stderr or "").strip()
        low = err.lower()
        # Matched on the wording: older systems reuse -1719 ("invalid index") for the permission error.
        if "assistive access" in low or "-25211" in low or "not allowed to send keystrokes" in low:
            raise ToolError(ACCESSIBILITY_HELP)
        if "-1743" in low or "not authorized to send apple events" in low or "not authorised" in low:
            raise ToolError(AUTOMATION_HELP)
        raise ToolError(f"macOS refused the request: {err[-240:] or 'no details given'}")
    return done.stdout.rstrip("\n")


# -- permissions ------------------------------------------------------------------------------------

def accessibility_granted() -> bool | None:
    """Whether this process may post input events. None when it cannot be determined."""
    try:
        import Quartz

        check = getattr(Quartz, "CGPreflightPostEventAccess", None)
        return bool(check()) if check else None
    except Exception:  # noqa: BLE001
        return None


def screen_recording_granted() -> bool | None:
    try:
        import Quartz

        check = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
        return bool(check()) if check else None
    except Exception:  # noqa: BLE001
        return None


def _require_accessibility() -> None:
    if accessibility_granted() is False:
        raise ToolError(ACCESSIBILITY_HELP)


# -- opening, clipboard, sound ----------------------------------------------------------------------

def open_target(target: str) -> None:
    done = _run(["/usr/bin/open", target])
    if done.returncode != 0:
        raise OSError((done.stderr or "open failed").strip()[:200])


def clipboard_get() -> str | None:
    done = _run(["/usr/bin/pbpaste"], timeout=5)
    return done.stdout if done.returncode == 0 and done.stdout else None


def clipboard_set(text: str) -> None:
    done = _run(["/usr/bin/pbcopy"], text_in=text, timeout=5)
    if done.returncode != 0:
        raise ToolError("The clipboard could not be changed.")


def clipboard_change_count() -> int | None:
    try:
        from AppKit import NSPasteboard

        return int(NSPasteboard.generalPasteboard().changeCount())
    except Exception:  # noqa: BLE001
        return None


def play_wav(wav: bytes, cancel: Any = None) -> None:
    """Play a clip to its end, or until `cancel` is set. Inside this process, because afplay needs almost a second to
    start and finish, which is a long silence between two sentences."""
    try:
        import objc
        from AppKit import NSSound

        with objc.autorelease_pool():
            sound = NSSound.alloc().initWithData_(wav)
            if sound is not None and sound.play():
                # its own "finished" needs a main loop, which the core does not have; the length is known
                (cancel or threading.Event()).wait(min(600.0, sound.duration() + 0.03))
                sound.stop()
                return
    except Exception:
        log.debug("playing inside the process failed, using afplay", exc_info=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav)
        path = tmp.name
    try:
        if cancel is None:
            _run(["/usr/bin/afplay", path], timeout=180)
            return
        player = subprocess.Popen(["/usr/bin/afplay", path])
        while player.poll() is None:
            if cancel.wait(0.05):
                player.terminate()
        player.wait()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# -- speech -----------------------------------------------------------------------------------------

_MALE = {"alex", "daniel", "fred", "tom", "aaron", "arthur", "gordon", "oliver", "albert", "bruce", "junior",
         "ralph", "reed", "rocko", "eddy", "grandpa", "rishi", "evan", "nathan", "lee", "jamie"}
# "Daniel              en_GB    # Hello…"; long names such as "Eddy (English (UK))" leave a single space.
_VOICE_LINE = re.compile(r"^(?P<name>.+?)\s+(?P<lang>[a-z]{2,3}[_-][A-Z][A-Za-z0-9]{1,3})\s+#")


def list_voices() -> list[dict[str, str]]:
    done = _run(["/usr/bin/say", "-v", "?"], timeout=10)
    voices: dict[str, dict[str, str]] = {}
    for line in done.stdout.splitlines():
        m = _VOICE_LINE.match(line)
        if not m or not m["lang"].lower().startswith("en"):
            continue
        name = m["name"].strip()
        first = re.split(r"[ (]", name, maxsplit=1)[0].lower()
        voices.setdefault(name, {"name": name, "gender": "male" if first in _MALE else "", "language": m["lang"]})
    return sorted(voices.values(), key=lambda v: (v["gender"] != "male", v["name"]))


def speech(text: str, voice: str = "") -> bytes:
    """What the system voice makes of the text, as a WAV: played like every other clip, so it can be stopped."""
    with tempfile.TemporaryDirectory(prefix="jarvis-voice-") as folder:
        path = os.path.join(folder, "voice.wav")
        _run(["/usr/bin/say", "-o", path, "--data-format=LEI16@22050", *(["-v", voice] if voice else [])],
             text_in=text, timeout=60)
        with open(path, "rb") as f:
            return f.read()


# -- session ----------------------------------------------------------------------------------------

def lock_screen() -> None:
    try:
        import ctypes

        login = ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login")
        login.SACLockScreenImmediate()
        return
    except Exception:  # noqa: BLE001 - private framework: fall back to putting the display to sleep
        pass
    done = _run(["/usr/bin/pmset", "displaysleepnow"])
    if done.returncode != 0:
        raise ToolError("macOS refused to lock the screen.")


_POWER_EVENTS = {"restart": "aevtrrst", "shutdown": "aevtrsdn", "sign_out": "aevtlogo"}


def power(action: str) -> dict[str, Any]:
    if action == "sleep":
        done = _run(["/usr/bin/pmset", "sleepnow"])
        if done.returncode != 0:
            raise ToolError((done.stderr or "macOS refused to sleep.").strip()[:200])
        return {"action": action, "delay_s": 0}
    if action == "cancel":
        raise ToolError("On macOS the restart or shutdown is cancelled in the system dialog that is on screen "
                        "(press Cancel there).")
    # loginwindow shows the standard dialog with a 60-second countdown, so the user can still say no.
    osascript(f'tell application "loginwindow" to «event {_POWER_EVENTS[action]}»')
    return {"action": action, "delay_s": 60,
            "note": "macOS is showing its confirmation dialog; it proceeds after 60 seconds unless cancelled there."}


# -- windows ----------------------------------------------------------------------------------------

def visible_windows(*, panels: bool = False) -> list[dict[str, Any]]:
    """On-screen application windows, front to back, or the panels that float above them. Needs no permission;
    titles need Screen Recording."""
    import Quartz

    options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    rows: list[dict[str, Any]] = []
    for info in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []:
        layer = int(info.get("kCGWindowLayer", 1))
        if layer <= 0 if panels else layer != 0:
            continue
        bounds = info.get("kCGWindowBounds") or {}
        width, height = int(bounds.get("Width", 0)), int(bounds.get("Height", 0))
        if width < 40 or height < 40:
            continue
        rows.append({
            "id": int(info.get("kCGWindowNumber", 0)),
            "pid": int(info.get("kCGWindowOwnerPID", 0)),
            "process": str(info.get("kCGWindowOwnerName") or ""),
            "title": str(info.get("kCGWindowName") or ""),
            "rect": (int(bounds.get("X", 0)), int(bounds.get("Y", 0)), width, height),
        })
    return rows


def window_picture(window_id: int) -> bytes:
    import AppKit
    import Quartz

    # ponytail: Apple calls this one old and wants ScreenCaptureKit; when it goes, `screencapture -l<id>` does the same
    image = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, window_id,
                                           Quartz.kCGWindowImageBoundsIgnoreFraming)
    if image is None or Quartz.CGImageGetWidth(image) < 2:
        raise ToolError("That window is not open any more.")
    rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(image)
    return bytes(rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, None))


def front_app() -> dict[str, Any] | None:
    """The app macOS sends keys to. Not always the one with the top window: after a click on the desktop it is Finder."""
    import ctypes

    import psutil

    carbon = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    serial, pid = (ctypes.c_uint32 * 2)(), ctypes.c_int()
    if carbon.GetFrontProcess(serial) or carbon.GetProcessPID(serial, ctypes.byref(pid)):
        return None
    try:
        name = psutil.Process(pid.value).name()
    except psutil.Error:
        return None
    return {"title": name, "process": name, "pid": pid.value}


def apps_at(x: float, y: float) -> list[dict[str, Any]]:
    """What a click at this point can reach: the panels there and the top window under them. Without a window it is
    the desktop, which belongs to Finder."""
    def there(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in rows if r["rect"][0] <= x < r["rect"][0] + r["rect"][2]
                and r["rect"][1] <= y < r["rect"][1] + r["rect"][3]]

    return there(panel_apps()) + (there(visible_windows())[:1] or [{"title": "", "process": "Finder", "pid": -1}])


def opens_with(path: Path) -> str:
    """The app a double click starts for files of this kind. "" when there is none."""
    from AppKit import NSWorkspace
    from Foundation import NSURL

    app = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.fileURLWithPath_(str(path)))
    return Path(app.path()).stem if app else ""


def names_its_app(path: Path) -> bool:
    """The file itself says which app opens it ("Always Open With"); that can be any program, whatever its ending."""
    import ctypes

    return ctypes.CDLL(None).getxattr(os.fsencode(path), b"com.apple.LaunchServices.OpenWith", None, 0, 0, 0) >= 0


def panel_apps() -> list[dict[str, Any]]:
    """Apps with a panel above all windows. It can take the keys (Spotlight, a drop-down terminal) without its app
    being in front."""
    return visible_windows(panels=True)


def foreground_app() -> dict[str, Any] | None:
    rows = visible_windows()
    if not rows:
        return None
    top = rows[0]
    return {"title": top["title"] or top["process"], "process": top["process"], "pid": top["pid"]}


def window_rect(title: str = "") -> tuple[int, int, int, int] | None:
    """(left, top, width, height) of the front window, or of the first window whose title or app matches."""
    rows = visible_windows()
    if title:
        q = title.lower()
        rows = [r for r in rows if q in r["title"].lower() or q in r["process"].lower()]
    return rows[0]["rect"] if rows else None


_LIST_WINDOWS_JXA = r"""
function run(argv) {
  const se = Application('System Events');
  if (!se.uiElementsEnabled()) { return 'NO_AX'; }
  const out = [];
  const procs = se.applicationProcesses.whose({backgroundOnly: false})();
  for (const p of procs) {
    let wins, name, pid, front;
    try { name = p.name(); pid = p.unixId(); front = p.frontmost(); wins = p.windows(); } catch (e) { continue; }
    for (let i = 0; i < wins.length; i++) {
      const w = wins[i];
      let title = '', mini = false, pos = [0, 0], size = [0, 0];
      try { title = w.name() || ''; } catch (e) {}
      try { mini = !!w.attributes.byName('AXMinimized').value(); } catch (e) {}
      try { pos = w.position(); size = w.size(); } catch (e) {}
      out.push({pid: pid, process: name, index: i + 1, title: title, minimized: mini,
                focused: front && i === 0, rect: [pos[0], pos[1], size[0], size[1]]});
    }
  }
  return JSON.stringify(out);
}
"""

_WINDOW_ID_BASE = 1000  # id = pid * 1000 + the window's position within its app


def list_windows() -> tuple[list[dict[str, Any]], str]:
    """(rows, note). Rows carry id, title, process, pid, minimized, focused and rect."""
    raw = osascript(_LIST_WINDOWS_JXA, jxa=True, timeout=25)
    if raw.strip() == "NO_AX":
        counts: dict[int, int] = {}
        rows = []
        for n, r in enumerate(visible_windows()):
            counts[r["pid"]] = counts.get(r["pid"], 0) + 1
            rows.append({"id": r["pid"] * _WINDOW_ID_BASE + counts[r["pid"]], "title": r["title"] or r["process"],
                         "process": r["process"], "pid": r["pid"], "minimized": False, "focused": n == 0,
                         "rect": list(r["rect"])})
        return rows, ("Limited list: macOS Accessibility permission is off, so minimized windows are missing "
                      "and windows cannot be focused, resized or closed. " + ACCESSIBILITY_HELP)
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise ToolError("macOS returned an unreadable window list.") from exc
    rows = [{"id": int(d["pid"]) * _WINDOW_ID_BASE + int(d["index"]), "title": str(d.get("title") or d["process"]),
             "process": str(d["process"]), "pid": int(d["pid"]), "minimized": bool(d.get("minimized")),
             "focused": bool(d.get("focused")), "rect": [int(v) for v in d.get("rect", [0, 0, 0, 0])]}
            for d in data]
    return rows, ""


_WINDOW_ACTION = """
on run argv
  set thePid to (item 1 of argv) as integer
  set theIndex to (item 2 of argv) as integer
  set theTitle to item 3 of argv
  set theAction to item 4 of argv
  tell application "System Events"
    set p to first application process whose unix id is thePid
    set w to missing value
    if theTitle is not "" then
      try
        set w to first window of p whose name is theTitle
      end try
    end if
    if w is missing value then set w to window theIndex of p
    if theAction is "focus" then
      set value of attribute "AXMinimized" of w to false
      set frontmost of p to true
      perform action "AXRaise" of w
    else if theAction is "minimize" then
      set value of attribute "AXMinimized" of w to true
    else if theAction is "restore" then
      set value of attribute "AXMinimized" of w to false
    else if theAction is "maximize" then
      try
        click (value of attribute "AXZoomButton" of w)
      on error
        click (first button of w whose subrole is "AXZoomButton")
      end try
    else if theAction is "close" then
      try
        click (value of attribute "AXCloseButton" of w)
      on error
        click (first button of w whose subrole is "AXCloseButton")
      end try
    end if
  end tell
  return "ok"
end run
"""


def window_action(win: dict[str, Any], action: str) -> None:
    """action: focus | minimize | maximize | restore | close. `win` is a row from list_windows."""
    index = int(win["id"]) % _WINDOW_ID_BASE
    title = "" if win["title"] == win["process"] else str(win["title"])
    osascript(_WINDOW_ACTION, str(win["pid"]), str(index), title, action)


# -- apps -------------------------------------------------------------------------------------------

_APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications",
             "/System/Applications/Utilities", "/System/Library/CoreServices/Applications", "~/Applications")


def list_apps() -> list[dict[str, str]]:
    seen: dict[str, dict[str, str]] = {}
    for raw in _APP_DIRS:
        root = Path(raw).expanduser()
        try:
            entries = sorted(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            bundles = [entry] if entry.suffix == ".app" else []
            if not bundles and entry.is_dir() and not entry.name.startswith("."):
                try:  # one level of vendor folders, e.g. /Applications/Adobe Photoshop 2025/
                    bundles = [p for p in entry.iterdir() if p.suffix == ".app"]
                except OSError:
                    bundles = []
            for bundle in bundles:
                seen.setdefault(bundle.stem.lower(), {"name": bundle.stem, "app_id": str(bundle)})
    finder = Path("/System/Library/CoreServices/Finder.app")
    if finder.exists():
        seen.setdefault("finder", {"name": "Finder", "app_id": str(finder)})
    return list(seen.values())


def launch_app(app_id: str) -> None:
    done = _run(["/usr/bin/open", "-a", app_id])
    if done.returncode != 0:
        raise ToolError(f"macOS could not open that app: {(done.stderr or '').strip()[:160]}")


# -- volume and media keys --------------------------------------------------------------------------

def _volume_state() -> tuple[int | None, bool]:
    raw = osascript('set s to get volume settings\n'
                    'return ((output volume of s) as text) & "," & ((output muted of s) as text)')
    level, _, muted = raw.partition(",")
    return (int(level) if level.strip().isdigit() else None), muted.strip().lower() == "true"


def volume(percent: int | None, change: int | None, mute: bool | None) -> dict[str, Any]:
    current, _ = _volume_state()
    if current is None:
        raise ToolError("The current audio output has no volume control (for example HDMI or some USB devices).")
    target = percent if percent is not None else (current + change if change is not None else None)
    if target is not None:
        osascript(f"set volume output volume {max(0, min(100, int(target)))}")
    if mute is not None:
        osascript(f"set volume output muted {'true' if mute else 'false'}")
    level, muted = _volume_state()
    return {"volume_percent": level, "muted": muted}


_MEDIA_KEYS = {"play_pause": 16, "next": 17, "previous": 18}  # NX_KEYTYPE_PLAY / NEXT / PREVIOUS


def media_key(action: str) -> None:
    if action not in _MEDIA_KEYS:
        raise ToolError("macOS has no separate stop key; use play_pause.")
    _require_accessibility()
    try:
        import Quartz
        from AppKit import NSEvent
    except ImportError as exc:
        raise ToolError("Media keys need PyObjC, which is missing from this install.") from exc
    key = _MEDIA_KEYS[action]
    for down in (True, False):
        flags = 0xA00 if down else 0xB00
        data = (key << 16) | ((0xA if down else 0xB) << 8)
        event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), flags, 0, 0, None, 8, data, -1)  # 14 = NSEventTypeSystemDefined, subtype 8 = media key
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event.CGEvent())


# -- keyboard and mouse -----------------------------------------------------------------------------

_TYPE_SCRIPT = """
on run argv
  set doClear to item 1 of argv
  set doEnter to item 2 of argv
  set usePaste to item 3 of argv
  set theLines to rest of rest of rest of argv
  tell application "System Events"
    set p to first application process whose frontmost is true
    try
      set el to value of attribute "AXFocusedUIElement" of p
      if (value of attribute "AXSubrole" of el) is "AXSecureTextField" then return "SECURE"
    end try
    if doClear is "1" then
      keystroke "a" using {command down}
      delay 0.15
      key code 51
    end if
    if usePaste is "1" then
      keystroke "v" using {command down}
    else
      set n to count of theLines
      repeat with i from 1 to n
        if (item i of theLines) is not "" then keystroke (item i of theLines)
        if i < n then key code 36
      end repeat
    end if
    if doEnter is "1" then
      delay 0.15
      key code 36
    end if
    return name of p
  end tell
end run
"""


def type_text(text: str, *, clear: bool = False, enter: bool = False) -> str:
    """Type at the cursor of the frontmost app. Returns the app's name. Refuses password fields (SEC-11)."""
    _require_accessibility()
    # Keystrokes can only produce characters on the current keyboard layout, and are slow for long text:
    # anything else goes through the clipboard, which is put back afterwards.
    paste = (not text.isascii()) or len(text) > 400
    previous: str | None = None
    if paste:
        previous = clipboard_get()
        clipboard_set(text)
    try:
        result = osascript(_TYPE_SCRIPT, "1" if clear else "0", "1" if enter else "0", "1" if paste else "0",
                           *([] if paste else text.split("\n")), timeout=90)
        if paste:
            time.sleep(0.3)  # let the app read the clipboard before it is restored
    finally:
        if paste and previous is not None:
            try:
                clipboard_set(previous)
            except ToolError:
                pass
    if result == "SECURE":
        raise ToolError("That is a password field. Jarvis does not type passwords — enter it yourself.")
    return result


_MODIFIERS = {"cmd": "command", "command": "command", "win": "command", "meta": "command", "super": "command",
              "ctrl": "control", "control": "control", "alt": "option", "option": "option", "opt": "option",
              "shift": "shift"}
_KEY_CODES = {
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "escape": 53,
    "delete": 117, "del": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111,
}


def parse_hotkey(keys: str) -> tuple[list[str], str, str]:
    """'cmd+shift+s' → (['command', 'shift'], 'char', 's'); 'ctrl+f5' → (['control'], 'code', '96')."""
    mods: list[str] = []
    main: tuple[str, str] | None = None
    for part in keys.lower().replace(" ", "").split("+"):
        if part in _MODIFIERS:
            if _MODIFIERS[part] not in mods:
                mods.append(_MODIFIERS[part])
            continue
        if part in _KEY_CODES:
            key = ("code", str(_KEY_CODES[part]))
        elif len(part) == 1 and part.isalnum():
            key = ("char", part)
        else:
            raise ToolError(f"Unknown key “{part}”. Use names like cmd, ctrl, option, shift, enter, tab, f5 "
                            "or a letter.")
        if main is not None:
            raise ToolError("Give one key plus modifiers, for example cmd+shift+s.")
        main = key
    if main is None:
        raise ToolError("A shortcut needs a key as well as modifiers, for example cmd+s.")
    return mods, main[0], main[1]


_HOTKEY_SCRIPT = """
on run argv
  set keyKind to item 1 of argv
  set keyValue to item 2 of argv
  tell application "System Events"
    set keyMods to {}
    repeat with modName in (rest of rest of argv)
      set modName to modName as text
      if modName is "command" then set end of keyMods to command down
      if modName is "control" then set end of keyMods to control down
      if modName is "option" then set end of keyMods to option down
      if modName is "shift" then set end of keyMods to shift down
    end repeat
    if keyKind is "code" then
      if (count of keyMods) is 0 then
        key code (keyValue as integer)
      else
        key code (keyValue as integer) using keyMods
      end if
    else
      if (count of keyMods) is 0 then
        keystroke keyValue
      else
        keystroke keyValue using keyMods
      end if
    end if
  end tell
  return "ok"
end run
"""


def send_hotkey(keys: str) -> None:
    mods, kind, value = parse_hotkey(keys)
    _require_accessibility()
    osascript(_HOTKEY_SCRIPT, kind, value, *mods)


def click_at(x: float, y: float, *, right: bool = False, double: bool = False) -> None:
    _require_accessibility()
    import Quartz

    if right:
        down, up, button = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
    else:
        down, up, button = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft
    for click in range(2 if double else 1):
        for kind in (down, up):
            event = Quartz.CGEventCreateMouseEvent(None, kind, (float(x), float(y)), button)
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, click + 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.06)


_AX_KINDS = {
    "AXButton": "button", "AXMenuButton": "button", "AXDisclosureTriangle": "button", "AXTextField": "edit",
    "AXTextArea": "edit", "AXSearchField": "edit", "AXComboBox": "combo", "AXPopUpButton": "combo",
    "AXMenuItem": "menuitem", "AXMenuBarItem": "menu", "AXCheckBox": "checkbox", "AXRadioButton": "radio",
    "AXLink": "link", "AXSlider": "slider", "AXRow": "row", "AXIncrementor": "spinner",
}
_AX_READ = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXEnabled", "AXPosition", "AXSize",
            "AXChildren", "AXPlaceholderValue", "AXSelected")
_AX_POINT, _AX_SIZE = 1, 2  # kAXValueCGPointType, kAXValueCGSizeType
_AX_CANNOT_COMPLETE = -25204  # the app did not answer in time, for example because the press opened a menu
_AX_NONE = (-25212, -25205)  # it has no such thing: kAXErrorNoValue, kAXErrorAttributeUnsupported
_ax_calls: dict[str, Any] = {}


def _ax() -> dict[str, Any]:
    """The Accessibility calls of macOS itself. One message fetches everything about a control, so a window takes
    a fraction of a second; System Events needs several Apple events for each control and took 7 s for sixteen."""
    if not _ax_calls:
        import objc
        from Foundation import NSBundle

        found: dict[str, Any] = {}
        objc.loadBundleFunctions(NSBundle.bundleWithPath_(
            "/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework"), found, [
                ("AXIsProcessTrusted", b"Z"), ("AXUIElementCreateApplication", b"@i"),
                ("AXUIElementSetMessagingTimeout", b"i@f"), ("AXUIElementCopyAttributeValue", b"i@@o^@"),
                ("AXUIElementCopyMultipleAttributeValues", b"i@@Io^@"), ("AXUIElementPerformAction", b"i@@"),
                ("AXUIElementCopyActionNames", b"i@o^@")])
        found["point"] = _ax_struct(b"{CGPoint=dd}")
        found["size"] = _ax_struct(b"{CGSize=dd}")
        _ax_calls.update(found)
    return _ax_calls


def _ax_struct(encoding: bytes) -> Any:
    import objc
    from Foundation import NSBundle

    found: dict[str, Any] = {}
    objc.loadBundleFunctions(NSBundle.bundleWithPath_(
        "/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework"), found,
        [("AXValueGetValue", b"Z@Io^" + encoding)])
    return found["AXValueGetValue"]


def _ax_get(el: Any, name: str) -> Any:
    err, value = _ax()["AXUIElementCopyAttributeValue"](el, name, None)
    return value if err == 0 else None


def _ax_read(el: Any) -> dict[str, Any] | None:
    """What macOS knows about a control. An attribute it does not have is None; None for all: it is gone."""
    err, values = _ax()["AXUIElementCopyMultipleAttributeValues"](el, list(_AX_READ), 0, None)
    if err != 0 or values is None:
        return None
    got = dict(zip(_AX_READ, values, strict=True))
    if not isinstance(got["AXRole"], str):  # each value that is missing comes as an error object
        return None
    kids = got["AXChildren"]
    got["AXChildren"] = list(kids) if hasattr(kids, "objectAtIndex_") else []
    got["frame"] = None
    ok_at, at = _ax()["point"](got["AXPosition"], _AX_POINT, None)
    ok_size, size = _ax()["size"](got["AXSize"], _AX_SIZE, None)
    if ok_at and ok_size:
        got["frame"] = (float(at.x), float(at.y), float(size.width), float(size.height))
    return got


def _ax_text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _ax_name(got: dict[str, Any]) -> str:
    return _ax_text(got["AXTitle"]) or _ax_text(got["AXDescription"]) or _ax_text(got["AXPlaceholderValue"])


def _overlap(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float, float] | None:
    left, top = max(a[0], b[0]), max(a[1], b[1])
    width, height = min(a[0] + a[2], b[0] + b[2]) - left, min(a[1] + a[3], b[1] + b[3]) - top
    return (left, top, width, height) if width > 0 and height > 0 else None


def _ax_window() -> tuple[Any, Any, str]:
    """(app, its window, the app's name) for the app that gets the keys, or else the one whose window is on top."""
    for app in filter(None, (front_app(), foreground_app())):
        element = _ax()["AXUIElementCreateApplication"](app["pid"])
        _ax()["AXUIElementSetMessagingTimeout"](element, 0.5)
        window = _ax_get(element, "AXFocusedWindow") or _ax_get(element, "AXMainWindow")
        if window is not None:
            return element, window, str(app["process"])
    raise ToolError("No window is in the foreground.")


def ui_snapshot(limit: int = 140) -> dict[str, Any]:
    """The controls that can be seen in the frontmost window, each with the screen point at its centre (x, y), its size
    (w, h) and the control itself (el). The menus of the menu bar come last."""
    if not _ax()["AXIsProcessTrusted"]():
        raise ToolError(ACCESSIBILITY_HELP)
    app, window, process = _ax_window()
    top = _ax_read(window) or {}
    elements: list[dict[str, Any]] = []
    menus: list[dict[str, Any]] = []
    texts: list[str] = []
    out: dict[str, Any] = {"app": process, "window": _ax_name(top) if top else "", "elements": elements, "texts": texts,
                           "truncated": False}
    deadline = time.monotonic() + 4.0
    bar = _ax_get(app, "AXMenuBar")
    # (control, the part of the screen it can be seen in, the nameless control around it)
    waiting = [(window, top.get("frame"), None)]
    if bar is not None:
        waiting.append((bar, None, None))  # taken first, so a full window does not push it out
    seen = 0
    while waiting:
        el, view, around = waiting.pop()
        seen += 1
        if seen > 6000 or time.monotonic() > deadline or len(elements) >= 4 * limit:
            out["truncated"] = True
            break
        got = _ax_read(el)
        if got is None:
            continue
        role, frame, kids = got["AXRole"], got["frame"], got["AXChildren"]
        if role == "AXMenu":
            view = None  # an open menu reaches beyond its window
        elif frame and frame[2] > 0 and frame[3] > 0 and view:
            part = _overlap(frame, view)
            if part is None:
                if role in _AX_KINDS:
                    out["more_by_scrolling"] = True
                continue
            if role in ("AXScrollArea", "AXWebArea"):
                view = part
        if role == "AXStaticText":
            text = _ax_text(got["AXValue"]) or _ax_text(got["AXTitle"])
            if text and around is not None and not around["name"]:
                around["name"] = text  # a row or a link is called what is written in it
            if text and len(texts) < 60:
                texts.append(text[:200])
            continue
        kind = _AX_KINDS.get(role)
        if kind and frame and frame[2] > 0 and frame[3] > 0:
            shown = _overlap(frame, view) if view else frame
            left, upper, width, height = shown or frame
            item = {"type": kind, "name": _ax_name(got), "x": left + width / 2, "y": upper + height / 2,
                    "w": width, "h": height, "el": el, "title": _ax_name(got)}
            if got["AXEnabled"] is False:
                item["disabled"] = True
            if got["AXSubrole"] == "AXSecureTextField":
                item["password_field"] = True
            elif kind in ("edit", "combo") and _ax_text(got["AXValue"]):
                item["value"] = _ax_text(got["AXValue"])[:200]
            elif kind in ("checkbox", "radio") and got["AXValue"] in (0, 1):
                item["on"] = bool(got["AXValue"])
            (menus if kind == "menu" else elements).append(item)
            around = item if kind != "edit" else None
            if kind == "menu" and got["AXSelected"] is not True:
                continue  # closed: what is in it cannot be seen
        waiting.extend((kid, view, around) for kid in reversed(kids))
    named = [e for e in elements if e["name"] or "value" in e or e["type"] in ("edit", "combo")]
    out["truncated"] = out["truncated"] or len(named) > limit
    elements[:] = named[:limit] + menus
    return out


def ui_locate(item: dict[str, Any]) -> dict[str, Any]:
    """Where a control of the last snapshot is now. It may have moved, and another one may be in its place."""
    if item.get("el") is None:
        return item
    got = _ax_read(item["el"])
    if got is None or not got["frame"] or got["frame"][2] <= 0:
        raise ToolError("That control no longer exists. Take a new ui_snapshot.")
    if _ax_name(got) != item["title"]:
        raise ToolError(f"“{item['name'][:80]}” has changed into “{_ax_name(got)[:80]}”. Take a new ui_snapshot.")
    part, el = got["frame"], item["el"]
    for _ in range(80):  # what lies around it can hide it, as in ui_snapshot
        el = _ax_get(el, "AXParent")
        outer = _ax_read(el) if el is not None else None
        if outer is None or outer["AXRole"] == "AXMenu":
            break
        if outer["AXRole"] in ("AXScrollArea", "AXWebArea", "AXWindow", "AXSheet") and outer["frame"]:
            part = _overlap(part, outer["frame"])
            if part is None:
                raise ToolError(f"“{item['name'][:80]}” is out of sight now. Take a new ui_snapshot.")
    left, top, width, height = part
    return {**item, "x": left + width / 2, "y": top + height / 2, "w": width, "h": height}


def _ax_written_in(got: dict[str, Any]) -> str | None:
    """What a button is called, or else what is written in it. None: nobody can tell."""
    if name := _ax_name(got):
        return name
    words: list[str] = []
    waiting = list(reversed(got["AXChildren"]))
    seen = 0
    while waiting:
        part, seen = _ax_read(waiting.pop()), seen + 1
        if part is None or seen > 60:
            return None  # half a name could leave out the word that matters
        if part["AXRole"] == "AXStaticText":
            words.append(_ax_text(part["AXValue"]) or _ax_text(part["AXTitle"]))
        waiting.extend(reversed(part["AXChildren"]))
    return " ".join(filter(None, words)) or None


def key_targets() -> tuple[str | None, str | None]:
    """(the button that has the focus and that Space or Enter presses, the one that Enter presses anyway). "" when there
    is none, None when its name cannot be read."""
    app, window, _ = _ax_window()

    def called(of: Any, which: str, *kinds: str) -> str | None:
        err, el = _ax()["AXUIElementCopyAttributeValue"](of, which, None)
        if err in _AX_NONE or (err == 0 and el is None):
            return ""
        got = _ax_read(el) if err == 0 else None
        if got is None:
            return None  # there may be one, but the app does not say
        return _ax_written_in(got) if not kinds or _AX_KINDS.get(got["AXRole"]) in kinds else ""

    return called(app, "AXFocusedUIElement", "button", "menuitem", "link"), called(window, "AXDefaultButton")


def press(item: dict[str, Any]) -> bool:
    """Press a button without the mouse, so the user's pointer stays where it is. False: use the mouse."""
    if item.get("el") is None or item.get("type") not in ("button", "checkbox", "radio", "menuitem"):
        return False
    err, names = _ax()["AXUIElementCopyActionNames"](item["el"], None)
    if err != 0 or "AXPress" not in list(names or []):
        return False
    return _ax()["AXUIElementPerformAction"](item["el"], "AXPress") in (0, _AX_CANNOT_COMPLETE)


# -- the user's own hands ---------------------------------------------------------------------------

def idle_seconds() -> float:
    """How long ago a key or the mouse was last used, by the user or by Jarvis."""
    import Quartz

    return float(Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState, 0xFFFFFFFF))


def escape_down() -> bool:
    import Quartz

    return bool(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, 53))


def place() -> Any:
    """Which window is on top, and what its app has opened above it (a menu). Something else: look again first."""
    import Quartz

    rows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    top = next((r for r in rows if r.get("kCGWindowLayer") == 0 and (r.get("kCGWindowBounds") or {}).get("Height", 0) >= 40), None)
    if top is None:
        return None
    pid = top.get("kCGWindowOwnerPID")
    return (top.get("kCGWindowNumber"), *sorted(int(r["kCGWindowNumber"]) for r in rows
                                               if r.get("kCGWindowOwnerPID") == pid and r.get("kCGWindowLayer", 0) > 0))


# -- settings ---------------------------------------------------------------------------------------

_PANES = {
    "wifi": "com.apple.wifi-settings-extension", "network": "com.apple.Network-Settings.extension",
    "bluetooth": "com.apple.BluetoothSettings", "display": "com.apple.Displays-Settings.extension",
    "night_light": "com.apple.Displays-Settings.extension", "nightlight": "com.apple.Displays-Settings.extension",
    "sound": "com.apple.Sound-Settings.extension", "notifications": "com.apple.Notifications-Settings.extension",
    "focus": "com.apple.Focus-Settings.extension", "power": "com.apple.Battery-Settings.extension",
    "battery": "com.apple.Battery-Settings.extension", "storage": "com.apple.settings.Storage",
    "update": "com.apple.Software-Update-Settings.extension",
    "privacy": "com.apple.settings.PrivacySecurity.extension",
    "accounts": "com.apple.Users-Groups-Settings.extension", "date_time": "com.apple.Date-Time-Settings.extension",
    "language": "com.apple.Localization-Settings.extension", "mouse": "com.apple.Mouse-Settings.extension",
    "keyboard": "com.apple.Keyboard-Settings.extension",
    "personalization": "com.apple.Appearance-Settings.extension", "about": "com.apple.SystemProfiler.AboutExtension",
    "vpn": "com.apple.NetworkExtensionSettingsUI.NESettingsUIExtension",
    "printers": "com.apple.Print-Scan-Settings.extension",
    "startup_apps": "com.apple.LoginItems-Settings.extension",
}


def settings_uri(page: str) -> str:
    """The System Settings link for a page name shared with Windows; unknown pages open the main window."""
    return "x-apple.systempreferences:" + _PANES.get(page, "")


def _wifi_device() -> str:
    done = _run(["/usr/sbin/networksetup", "-listallhardwareports"])
    match = re.search(r"Hardware Port: (?:Wi-Fi|AirPort)\s*\nDevice: (\S+)", done.stdout)
    if not match:
        raise ToolError("This Mac has no Wi-Fi adapter.")
    return match.group(1)


def set_wifi(enable: bool) -> None:
    done = _run(["/usr/sbin/networksetup", "-setairportpower", _wifi_device(), "on" if enable else "off"])
    if done.returncode != 0 or "error" in done.stdout.lower():
        raise ToolError(f"Could not switch Wi-Fi: {(done.stderr or done.stdout).strip()[:200]}")


def _brew_tool(name: str, purpose: str) -> str:
    path = shutil.which(name) or next((p for p in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}")
                                       if os.path.exists(p)), None)
    if not path:
        raise ToolError(f"macOS has no built-in command for {purpose}. Install the small helper with "
                        f"“brew install {name}”, or change it in System Settings.")
    return path


def set_bluetooth(enable: bool) -> None:
    done = _run([_brew_tool("blueutil", "switching Bluetooth"), "--power", "1" if enable else "0"])
    if done.returncode != 0:
        raise ToolError(f"Could not switch Bluetooth: {(done.stderr or done.stdout).strip()[:200]}")


def set_brightness(percent: int) -> None:
    done = _run([_brew_tool("brightness", "setting display brightness"), f"{max(0, min(100, percent)) / 100:.2f}"])
    if done.returncode != 0:
        raise ToolError(f"Could not set brightness: {(done.stderr or done.stdout).strip()[:200]}")


def get_brightness() -> int:
    done = _run([_brew_tool("brightness", "reading display brightness"), "-l"])
    match = re.search(r"brightness\s+([0-9.]+)", done.stdout)
    if not match:
        raise ToolError("This display does not report its brightness.")
    return round(float(match.group(1)) * 100)


# -- search, diagnostics ----------------------------------------------------------------------------

def find_files(query: str, max_results: int, root: str = "") -> list[str]:
    """Spotlight file-name search."""
    argv = ["/usr/bin/mdfind", *(["-onlyin", root] if root else []), "-name", query]
    done = _run(argv, timeout=15)
    return [line for line in done.stdout.splitlines() if line.strip()][:max_results]


def recent_errors(count: int) -> list[str]:
    """The newest error and fault lines of the unified log."""
    try:
        done = _run(["/usr/bin/log", "show", "--last", "5m", "--style", "compact", "--predicate",
                     "messageType == 16 OR messageType == 17"], timeout=25)
    except ToolError:
        return ["(the system log did not answer in time)"]
    lines = [line.strip()[:300] for line in done.stdout.splitlines() if line.strip() and not line.startswith("Timestamp")]
    return lines[-count:]


def service_status(name: str) -> dict[str, Any]:
    """A launchd job of the current user (as shown by `launchctl list`)."""
    done = _run(["/bin/launchctl", "list", name])
    if done.returncode != 0:
        raise ToolError(f"No launchd service named '{name}' is loaded for this user.")
    pid = re.search(r'"PID"\s*=\s*(\d+)', done.stdout)
    status = re.search(r'"LastExitStatus"\s*=\s*(-?\d+)', done.stdout)
    return {"service": name, "state": "RUNNING" if pid else "LOADED_NOT_RUNNING",
            "pid": int(pid.group(1)) if pid else None,
            "last_exit_status": int(status.group(1)) if status else None, "raw": done.stdout.strip()[:1000]}


_LAUNCH_DIRS = (("~/Library/LaunchAgents", "user"), ("/Library/LaunchAgents", "machine"),
                ("/Library/LaunchDaemons", "machine"))


def startup_items() -> list[dict[str, str]]:
    """Login items plus launchd agents and daemons installed by third parties."""
    items: list[dict[str, str]] = []
    try:
        names = osascript('tell application "System Events" to get the name of every login item', timeout=10)
        items += [{"name": n.strip(), "command": "(login item)", "scope": "user"} for n in names.split(",") if n.strip()]
    except ToolError:
        pass  # Automation permission not granted: launchd entries are still listed
    for raw, scope in _LAUNCH_DIRS:
        folder = Path(raw).expanduser()
        try:
            plists = sorted(folder.glob("*.plist"))
        except OSError:
            continue
        for plist in plists:
            try:
                with plist.open("rb") as fh:
                    data = plistlib.load(fh)
            except Exception:  # noqa: BLE001 - unreadable or malformed entries are skipped
                continue
            args = data.get("ProgramArguments") or ([data["Program"]] if data.get("Program") else [])
            items.append({"name": str(data.get("Label") or plist.stem),
                          "command": " ".join(str(a) for a in args)[:300], "scope": scope})
    return items
