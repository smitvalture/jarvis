"""Desktop control through the accessibility tree (FR-T12): Windows UI Automation, macOS Accessibility.

The model sees the foreground window as a list of controls with short refs (`ui_snapshot`) and acts on a
control by ref (`ui_click`, `ui_type`). This works with any text model — no screenshots or vision needed —
and is more reliable than clicking pixels. All UIA calls run on one dedicated thread (COM apartment rule).

On macOS the snapshot comes from System Events and a control is clicked at the centre of its frame, so the
pointer moves; the user must allow Accessibility for the app Jarvis was started from.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from typing import Any

import psutil
from pydantic import Field, PrivateAttr

from .. import host
from ..policy import AlwaysAsk, Tier
from .registry import Args, ToolError, tool
from .system import NoArgs

_uia: Any = None
_holder: Any = None


def _init_thread() -> None:
    global _uia, _holder
    if not host.IS_WINDOWS:
        return
    import uiautomation

    _uia = uiautomation
    _holder = uiautomation.UIAutomationInitializerInThread()  # keeps COM initialised for the thread's lifetime
    uiautomation.SetGlobalSearchTimeout(2)


_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-uia", initializer=_init_thread)


class InputArgs(Args):
    """A click or key press. The same object goes to the classifier, which asks, and to the handler, which acts, so it
    carries what the user was asked about."""

    _front: dict[str, Any] | None = PrivateAttr(None)  # the window that was in front when Jarvis decided
    _asked: dict[int, str] = PrivateAttr(default_factory=dict)  # what runs commands there: pid -> name


# Programs in which a key press or a click starts commands, scripts or other programs.
# ponytail: a list of names; a terminal that is not on it is still found by the shell that runs in it (_runs_commands).
_COMMAND_APPS = frozenset({
    "terminal", "iterm", "iterm2", "warp", "stable", "ghostty", "kitty", "alacritty", "wezterm", "wezterm-gui", "hyper",
    "tabby", "termius", "rio", "wave", "windowsterminal", "cmd", "powershell", "pwsh", "powershell_ise", "conhost",
    "openconsole", "mintty", "wsl", "wslhost", "bash", "putty", "mobaxterm",
    "finder", "explorer", "searchhost", "searchapp", "searchui", "startmenuexperiencehost", "shellexperiencehost",
    "taskmgr", "powertoys.powerlauncher", "spotlight", "raycast", "alfred", "script editor", "automator", "shortcuts",
})
_SHELLS = frozenset({"sh", "bash", "zsh", "fish", "dash", "ksh", "tcsh", "csh", "nu", "cmd", "powershell", "pwsh", "wsl"})
_TERMINAL_PARTS = frozenset({"login", "openconsole", "tmux", "screen"})  # only terminals have these; every console helper has conhost


def _plain(process: str) -> str:
    return re.sub(r"\.(exe|app)$", "", process.strip().casefold())


def is_command_app(name: str) -> bool:
    return _plain(name) in _COMMAND_APPS


def _does_one_job(shell: str, words: list[str]) -> bool:
    """`bash -c "make"`, `cmd /c helper.bat`: runs that and ends. Browsers and others start their helpers so. The options
    are read up to the first word that is not one; whatever is not understood counts as a shell that waits."""
    for word in words:
        if shell == "cmd":
            if not word.startswith("/") or word[1:2] in "kK":
                return False
            if word[1:2] in "cC":
                return True
        elif shell in ("powershell", "pwsh"):
            option = word[1:].lower() if word[:1] in "-/" else ""
            if "noexit".startswith(option) and len(option) > 2:
                return False
            if option and any(name.startswith(option) for name in ("command", "encodedcommand", "file", "ec")):
                return True
        elif not word.startswith("-") or (not word.startswith("--") and set(word) & set("is")):
            return False
        elif not word.startswith("--") and "c" in word:
            return True
    return False


def _waits_for_commands(process: psutil.Process) -> bool:
    try:
        name = _plain(process.name()).lstrip("-")  # a login shell can be called -zsh
        return name in _TERMINAL_PARTS or (name in _SHELLS and not _does_one_job(name, process.cmdline()[1:]))
    except psutil.NoSuchProcess:
        return False  # it has just ended; the others still count


def _runs_commands(app: dict[str, Any]) -> bool:
    """A terminal, a file manager, a search box that starts programs, or anything in which a shell waits for commands,
    such as a code editor whose terminal is open. What cannot be looked into counts as one: then the user is asked."""
    if is_command_app(app["process"]):
        return True
    try:
        return any(map(_waits_for_commands, psutil.Process(app["pid"]).children(recursive=True)))
    except (psutil.Error, OSError, ValueError):
        return True


_UNKNOWN = {"title": "", "process": "A window Jarvis cannot identify", "pid": -2}  # _runs_commands says yes to it


def _in_front(ref: str | None = None) -> list[dict[str, Any]]:
    """The apps that can get the next key press or click: the one with the top window and, on a Mac, the one macOS sends
    keys to and what lies at the point where the control `ref` was seen."""
    apps = [host.foreground_app()]
    if host.IS_MAC:
        try:
            apps.append(host.mac.front_app() or _UNKNOWN)
        except Exception:  # noqa: BLE001 - an old system call: without it nobody knows where the keys go
            apps.append(_UNKNOWN)
        if ref in _refs:
            apps += host.mac.apps_at(_refs[ref]["x"], _refs[ref]["y"])
    seen: dict[int, dict[str, Any]] = {}
    for app in filter(None, apps):
        seen.setdefault(app["pid"], app)
    return list(seen.values()) or [_UNKNOWN]


def _is_mine(apps: list[dict[str, Any]]) -> bool:
    return any(app["pid"] in (os.getpid(), os.getppid()) for app in apps)  # the parent is the Mac app


def _command_apps(apps: list[dict[str, Any]], ref: str | None = None) -> dict[int, str]:
    """pid -> name of what would run the next key press or click as a command. Empty: nothing would."""
    if _is_mine(apps):
        return {}  # nothing is pressed there at all, see _still_as_asked
    found = {app["pid"]: app["process"] for app in apps if _runs_commands(app)}
    if host.IS_MAC:
        found |= {p["pid"]: p["process"] for p in host.mac.panel_apps() if is_command_app(p["process"])}
    return found | (_snapshot_apps if ref else {})


def _ask_before(a: InputArgs, what: str, ref: str | None = None) -> tuple[Tier, str]:
    apps = _in_front(ref)
    a._front = apps[0] if not _is_mine(apps) else None
    a._asked = _command_apps(apps, ref)
    if not a._asked:
        return Tier.T2, what
    return Tier.T2, AlwaysAsk(f"{what} {' and '.join(dict.fromkeys(a._asked.values()))} can start commands or programs from that.")


def _bring_back(front: dict[str, Any]) -> None:
    """A click on Allow puts Jarvis's window in front. The user allowed something in the window before it."""
    from . import desktop

    try:
        rows = [w for w in desktop._windows() if w["process"] == front["process"] or w.get("pid") == front["pid"]]
        rows.sort(key=lambda w: w["title"] != front["title"])
        if rows:
            desktop._focus(desktop.WindowArgs(id=rows[0]["id"]))
            time.sleep(0.4)
    except ToolError:
        pass  # _still_as_asked says what to do


def _ready(a: InputArgs | None) -> None:
    """Jarvis must never answer its own questions: what waits for a click in its window waits for the user."""
    ref = getattr(a, "ref", None)
    if a is not None and a._front and _is_mine(_in_front(ref)):
        _bring_back(a._front)
    _still_as_asked(a)


def _still_as_asked(a: InputArgs | None) -> None:
    ref = getattr(a, "ref", None)
    apps = _in_front(ref)
    if _is_mine(apps):
        raise ToolError("Jarvis's own window is in front, and Jarvis does not click or type there. "
                        "Bring the other window forward first.")
    new = {pid: name for pid, name in _command_apps(apps, ref).items() if pid not in a._asked} if a else {}
    if new:
        raise ToolError(f"{' and '.join(new.values())} came to the front, where this could start commands or programs. "
                        "Nothing was pressed. Look at the window again and repeat the step, so that the user is asked.")


def _checked(fn: Any, a: InputArgs | None) -> Any:
    _ready(a)
    return fn() if a is None else fn(a)


async def _run(fn: Any, a: InputArgs | None = None) -> Any:
    return await asyncio.get_running_loop().run_in_executor(_pool, _checked, fn, a)


# Controls worth showing to the model, with the short type name used in the snapshot.
_INTERACTIVE = {
    "ButtonControl": "button", "EditControl": "edit", "MenuItemControl": "menuitem", "ListItemControl": "item",
    "TabItemControl": "tab", "CheckBoxControl": "checkbox", "ComboBoxControl": "combo", "HyperlinkControl": "link",
    "TreeItemControl": "treeitem", "RadioButtonControl": "radio", "SplitButtonControl": "button",
    "DocumentControl": "document", "DataItemControl": "row", "SliderControl": "slider", "SpinnerControl": "spinner",
}
_MAX_ELEMENTS = 140
_refs: dict[str, Any] = {}
_names: dict[str, str] = {}  # ref -> what the control is called, for the question
_snapshot_apps: dict[int, str] = {}  # what runs commands in the window the refs belong to


def _is_password(ctl: Any) -> bool:
    try:
        return bool(ctl.IsPassword)
    except Exception:  # noqa: BLE001 - COM property access can fail on dying controls
        return False


def _snapshot_macos() -> dict[str, Any]:
    data = host.mac.ui_snapshot(_MAX_ELEMENTS)
    _refs.clear()
    elements = []
    for n, item in enumerate(data.get("elements") or [], start=1):
        ref = f"e{n}"
        _refs[ref] = {"x": item.pop("x"), "y": item.pop("y"), "name": item.get("name") or item.get("type", "")}
        _names[ref] = str(_refs[ref]["name"])
        elements.append({"ref": ref, **item})
    return {"window": str(data.get("window") or "")[:160], "class": str(data.get("app") or ""),
            "elements": elements, "visible_text": data.get("texts") or [],
            "truncated": bool(data.get("truncated"))}


def _snapshot() -> dict[str, Any]:
    global _snapshot_apps
    _snapshot_apps = _command_apps(_in_front())
    _names.clear()
    if host.IS_MAC:
        return _snapshot_macos()
    if not host.IS_WINDOWS:
        raise host.unsupported("Reading window controls")
    window = _uia.GetForegroundControl()
    if window is None:
        raise ToolError("No window is in the foreground.")
    top = window.GetTopLevelControl() or window
    _refs.clear()
    elements: list[dict[str, Any]] = []
    texts: list[str] = []
    deadline = time.monotonic() + 5.0
    visited = 0
    for ctl, _depth in _uia.WalkControl(top, includeTop=False, maxDepth=14):
        visited += 1
        if visited > 4000 or time.monotonic() > deadline or len(elements) >= _MAX_ELEMENTS:
            break
        try:
            kind = ctl.ControlTypeName
            name = (ctl.Name or "").strip()
            if kind == "TextControl":
                if name and len(texts) < 60:
                    texts.append(name[:200])
                continue
            short = _INTERACTIVE.get(kind)
            if not short or ctl.IsOffscreen:
                continue
            rect = ctl.BoundingRectangle
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            item: dict[str, Any] = {"ref": f"e{len(elements) + 1}", "type": short, "name": name[:120]}
            if not ctl.IsEnabled:
                item["disabled"] = True
            if short in ("edit", "combo", "document"):
                if _is_password(ctl):
                    item["password_field"] = True
                else:
                    try:
                        value = ctl.GetValuePattern().Value
                        if value:
                            item["value"] = value[:200]
                    except Exception:  # noqa: BLE001 - not every control exposes a value
                        pass
            if not name and "value" not in item and short not in ("edit", "document", "combo"):
                continue  # unnamed, valueless controls are noise
            _refs[item["ref"]] = ctl
            _names[item["ref"]] = name or short
            elements.append(item)
        except Exception:  # noqa: BLE001 - controls disappear mid-walk; skip them
            continue
    return {
        "window": (top.Name or "")[:160], "class": top.ClassName, "elements": elements, "visible_text": texts,
        "truncated": len(elements) >= _MAX_ELEMENTS,
    }


@tool("ui_snapshot",
      "List the controls (buttons, fields, menus, links…) of the window in the foreground, each with a ref. "
      "Call this before ui_click or ui_type, and again whenever the window changes.",
      NoArgs, Tier.T0, taints=True, summary=lambda a: "Read the foreground window's controls")
async def ui_snapshot(_: NoArgs) -> dict:
    return await _run(_snapshot)


def _resolve(ref: str) -> Any:
    ctl = _refs.get(ref)
    if ctl is None:
        raise ToolError(f"Unknown ref {ref}. Call ui_snapshot first and use a ref from its result.")
    if host.IS_MAC:
        return ctl  # a screen point; the click itself reports failure
    try:
        if not ctl.Exists(0.5):
            raise ToolError("That control no longer exists. Take a new ui_snapshot.")
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("That control no longer exists. Take a new ui_snapshot.") from exc
    return ctl


class ClickArgs(InputArgs):
    ref: str = Field(..., pattern=r"^e\d{1,4}$", description="Ref from the latest ui_snapshot")
    double: bool = False
    right: bool = False


def _classify_click(a: ClickArgs) -> tuple[Tier, str]:
    return _ask_before(a, f"Clicks “{_names.get(a.ref, a.ref)[:80]}”.", a.ref)


def _click(a: ClickArgs) -> dict:
    ctl = _resolve(a.ref)
    if host.IS_MAC:
        host.mac.click_at(ctl["x"], ctl["y"], right=a.right, double=a.double)
        return {"clicked": str(ctl["name"])[:80], "method": "mouse"}
    name = (ctl.Name or ctl.ControlTypeName)[:80]
    try:
        if not a.double and not a.right:
            try:
                ctl.GetInvokePattern().Invoke()  # semantic click: no mouse movement, works when covered
                return {"clicked": name, "method": "invoke"}
            except Exception:  # noqa: BLE001 - fall back to a real mouse click
                pass
        if a.right:
            ctl.RightClick(simulateMove=False)
        elif a.double:
            ctl.DoubleClick(simulateMove=False)
        else:
            ctl.Click(simulateMove=False)
    except Exception as exc:
        raise ToolError(f"Could not click “{name}” ({type(exc).__name__}).") from exc
    return {"clicked": name, "method": "mouse"}


@tool("ui_click", "Click a control from the latest ui_snapshot.", ClickArgs, Tier.T2, classify=_classify_click,
      summary=lambda a: f"{'Right-click' if a.right else 'Double-click' if a.double else 'Click'} control {a.ref}")
async def ui_click(a: ClickArgs) -> dict:
    return await _run(_click, a)


# -- keyboard ---------------------------------------------------------------------------------------

INPUT_KEYBOARD, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 1, 0x0002, 0x0004


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MOUSEINPUT(ctypes.Structure):  # sizes the union correctly
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send(vk: int = 0, scan: int = 0, flags: int = 0) -> None:
    inp = _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, None)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _type_unicode(text: str) -> None:
    for ch in text:
        if ch == "\n":
            _send(vk=0x0D)
            _send(vk=0x0D, flags=KEYEVENTF_KEYUP)
        else:
            units = ch.encode("utf-16-le")  # characters outside the BMP are sent as a surrogate pair
            for i in range(0, len(units), 2):
                code = int.from_bytes(units[i:i + 2], "little")
                _send(scan=code, flags=KEYEVENTF_UNICODE)
                _send(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
        time.sleep(0.004)


class TypeArgs(InputArgs):
    text: str = Field(..., min_length=1, max_length=5000)
    ref: str | None = Field(None, pattern=r"^e\d{1,4}$", description="Field to type into; omit to type at the cursor")
    clear: bool = Field(False, description="Replace the field's current contents")
    enter: bool = Field(False, description="Press Enter afterwards")


def _type_macos(a: TypeArgs) -> dict:
    into = ""
    if a.ref:
        ctl = _resolve(a.ref)
        host.mac.click_at(ctl["x"], ctl["y"])  # focus the field; the password check runs on what got focus
        time.sleep(0.2)
        _still_as_asked(a)
        into = str(ctl["name"])[:80]
    app = host.mac.type_text(a.text, clear=a.clear, enter=a.enter)
    return {"typed_chars": len(a.text), "into": into or app or "focus"}


def _type(a: TypeArgs) -> dict:
    if host.IS_MAC:
        return _type_macos(a)
    if not host.IS_WINDOWS:
        raise host.unsupported("Typing into other apps")
    target = _resolve(a.ref) if a.ref else _uia.GetFocusedControl()
    if target is not None and _is_password(target):
        # SEC-11: Jarvis never enters credentials.
        raise ToolError("That is a password field. Jarvis does not type passwords — enter it yourself.")
    if a.ref:
        try:
            target.SetFocus()
        except Exception:  # noqa: BLE001 - some controls only take focus through a click
            target.Click(simulateMove=False)
        time.sleep(0.1)
        _still_as_asked(a)
    if a.clear:
        for vk in (0x11, 0x41):  # Ctrl+A
            _send(vk=vk)
        for vk in (0x41, 0x11):
            _send(vk=vk, flags=KEYEVENTF_KEYUP)
        _send(vk=0x2E)
        _send(vk=0x2E, flags=KEYEVENTF_KEYUP)
    _type_unicode(a.text)
    if a.enter:
        _send(vk=0x0D)
        _send(vk=0x0D, flags=KEYEVENTF_KEYUP)
    return {"typed_chars": len(a.text), "into": (target.Name or target.ControlTypeName)[:80] if target else "focus"}


def _type_summary(a: TypeArgs) -> str:
    text = " ⏎ ".join(a.text.splitlines())
    more = f"… and {len(text) - 300} more characters" if len(text) > 300 else ""  # nothing is hidden without saying so
    return f"Type “{text[:300]}”{more}{' and press Enter' if a.enter else ''}" + (f" into {a.ref}" if a.ref else "")


def _classify_type(a: TypeArgs) -> tuple[Tier, str]:
    return _ask_before(a, "Types text into the active window.", a.ref)


@tool("ui_type", "Type text into a control from ui_snapshot, or at the current cursor. Never use for passwords.",
      TypeArgs, Tier.T2, summary=_type_summary, classify=_classify_type)
async def ui_type(a: TypeArgs) -> dict:
    return await _run(_type, a)


_KEYS = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "enter": 0x0D, "return": 0x0D,
    "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25,
    "right": 0x27, "insert": 0x2D, "printscreen": 0x2C,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


class HotkeyArgs(InputArgs):
    keys: str = Field(..., min_length=1, max_length=40, description=(
        "Combination such as 'cmd+s', 'cmd+shift+4', 'ctrl+option+j', 'enter'" if host.IS_MAC
        else "Combination such as 'ctrl+s', 'alt+f4', 'win+d', 'enter'"))


def _parse_keys(keys: str) -> list[int]:
    codes = []
    for part in keys.lower().replace(" ", "").split("+"):
        if part in _KEYS:
            codes.append(_KEYS[part])
        elif len(part) == 1 and part.isalnum():
            codes.append(ord(part.upper()))
        else:
            raise ToolError(f"Unknown key “{part}”. Use names like ctrl, alt, shift, win, enter, tab, f5 or a letter.")
    return codes


def _classify_hotkey(a: HotkeyArgs) -> tuple[Tier, str]:
    if host.IS_MAC:
        mods, _, value = host.mac.parse_hotkey(a.keys)
        if set(mods) == {"control", "command"} and value == "q":
            return Tier.T1, ""  # lock: harmless
        return _ask_before(a, "Sends a keyboard shortcut to the active window.")
    codes = _parse_keys(a.keys)
    if 0x5B in codes and ord("L") in codes:
        return Tier.T1, ""  # lock: harmless
    if set(codes) >= {0x11, 0x12, 0x2E}:
        raise ToolError("Ctrl+Alt+Delete cannot be sent by software.")
    return _ask_before(a, "Sends a keyboard shortcut to the active window.")


def _hotkey(a: HotkeyArgs) -> dict:
    if host.IS_MAC:
        host.mac.send_hotkey(a.keys)
        return {"sent": a.keys}
    if not host.IS_WINDOWS:
        raise host.unsupported("Sending keyboard shortcuts")
    codes = _parse_keys(a.keys)
    for vk in codes:
        _send(vk=vk)
    for vk in reversed(codes):
        _send(vk=vk, flags=KEYEVENTF_KEYUP)
    return {"sent": a.keys}


@tool("ui_hotkey", "Press a key or keyboard shortcut in the active window.", HotkeyArgs, Tier.T2,
      summary=lambda a: f"Press {a.keys}", classify=_classify_hotkey)
async def ui_hotkey(a: HotkeyArgs) -> dict:
    return await _run(_hotkey, a)
