"""Desktop control through the accessibility tree (FR-T12): Windows UI Automation, macOS Accessibility.

The model sees the foreground window as a list of controls with short refs (`ui_snapshot`) and acts on a
control by ref (`ui_click`, `ui_type`). This works with any text model — no screenshots or vision needed —
and is more reliable than clicking pixels. All UIA calls run on one dedicated thread (COM apartment rule).

On macOS a button is pressed without the mouse; anything else is clicked at the centre of its frame, so the
pointer moves. The user must allow Accessibility for the app Jarvis was started from.

`ui_steps` does several of these after one question. The user always comes first: it waits while they use the mouse
or the keyboard, and stops when another window comes up. `screen_show` presses nothing: it rings a control on the
screen, for "where do I click?".
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from typing import Annotated, Any, Literal

import psutil
from pydantic import AfterValidator, Field, PrivateAttr, model_validator

from .. import host
from ..policy import AlwaysAsk, Tier
from .registry import Args, ToolError, Verbatim, tool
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
    _seen: set[int] | None = PrivateAttr(None)  # every app that could get it: pids
    _keys: tuple[bool, bool, bool] = PrivateAttr((False, False, False))  # it presses Enter, it presses Space, in a field it goes to first
    _presses: str = PrivateAttr("")  # the button these keys press that cannot be taken back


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


# What cannot be taken back: Jarvis asks before it in Trusted mode too.
# ponytail: English names; a button that only shows an icon, or one in another language, is not recognised.
_FINAL = re.compile(r"\b(send|post|publish|submit|pay|buy|purchase|place order|check ?out|transfer|delete|erase|remove|discard"
                    r"|don.t save|empty|reset|uninstall|unsubscribe)\b", re.IGNORECASE)
_PRESSED = frozenset({"button", "menuitem", "link", ""})  # a message in a list may have such a word in its title
# Programs in which Enter sends what was typed. ponytail: a chat in a browser looks like any other page.
_CHAT_APPS = frozenset({"messages", "whatsapp", "slack", "discord", "telegram", "signal", "teams", "ms-teams", "microsoft teams",
                        "msteams", "messenger", "zoom", "zoom.us", "skype", "wechat", "viber"})


def _is_final(ref: str) -> bool:
    return _kinds.get(ref, "") in _PRESSED and bool(_FINAL.search(_names.get(ref, "")))


def _key_targets() -> tuple[str | None, str | None]:
    """(the button that has the focus and that Space or Enter presses, the one that Enter presses anyway). "" when there
    is none, None when nobody can tell."""
    if host.IS_MAC:
        return host.mac.key_targets()
    if not host.IS_WINDOWS:
        return "", ""
    ctl = _uia.GetFocusedControl()
    focus = ((ctl.Name or "").strip() or None) if ctl is not None and _INTERACTIVE.get(ctl.ControlTypeName) in _PRESSED else ""
    window, end, final = _uia.GetForegroundControl(), time.monotonic() + 0.5, ""
    if window is not None and focus is not None and not _FINAL.search(focus):
        # ponytail: only near the top of the window, where dialogs have their buttons
        for n, (button, _depth) in enumerate(_uia.WalkControl(window.GetTopLevelControl() or window, includeTop=False, maxDepth=4)):
            if n > 300 or time.monotonic() > end:
                return focus, None
            if button.ControlTypeName != "ButtonControl":
                continue
            name = button.Name or ""
            if button.GetLegacyIAccessiblePattern().State & 0x100:  # STATE_SYSTEM_DEFAULT
                return focus, name.strip() or None
            final = final or (name if _FINAL.search(name) else "")
    return focus, final  # not every program says which one is the default


_UNREADABLE = "a button Jarvis cannot read"


def _would_press(a: InputArgs) -> str:
    """The button these keys would press, if that cannot be taken back. On the thread of the controls."""
    enter, space, in_field = a._keys
    if not enter and not space:
        return ""
    try:
        focus, default = _key_targets()
    except Exception:  # noqa: BLE001 - then the user decides
        return _UNREADABLE
    names = ("" if in_field else focus, default if enter else "")
    return next((_UNREADABLE if n is None else n for n in names if n is None or _FINAL.search(n)), "")


def _ask_before(a: InputArgs, what: str, ref: str | None = None, *, enter: bool = False, space: bool = False,
                click: bool = False) -> tuple[Tier, str]:
    apps = _in_front(ref)
    a._front = apps[0] if not _is_mine(apps) else None
    a._asked = _command_apps(apps, ref)
    a._seen = {app["pid"] for app in apps}
    a._keys = (enter, space, ref is not None)
    if enter or space:
        try:
            a._presses = _pool.submit(_would_press, a).result(1.5)
        except TimeoutError:
            a._presses = _UNREADABLE
        if a._presses:
            return Tier.T2, AlwaysAsk(f"{what} That presses “{a._presses[:80]}”, which may not be possible to undo.")
    if not a._asked:
        if click and ref and _is_final(ref):
            return Tier.T2, AlwaysAsk(f"{what} That may not be possible to undo.")
        if enter and any(_plain(app["process"]) in _CHAT_APPS for app in apps):
            return Tier.T2, AlwaysAsk(f"{what} Enter can send a message there.")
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
    if a is not None and a._front and apps[0]["pid"] != a._front["pid"]:  # a chat, for example, where Enter sends
        raise ToolError("Another program came to the front. Nothing was pressed. Look at the window again and repeat the step.")
    if a is not None and a._seen is not None and any(app["pid"] not in a._seen for app in apps):
        raise ToolError("Another program would get this now. Nothing was pressed. Look at the window again and repeat the step.")
    if a is not None and (pressed := _would_press(a)) and pressed != a._presses:
        raise ToolError(f"This would press “{pressed[:80]}”, and the user was not asked about that. Nothing was pressed. "
                        "Take a new ui_snapshot and use ui_click for it.")


# When Jarvis itself last pressed something. Later input than that is the user's own.
_own_input = -1e9
OWN_ECHO_S = 0.3  # the system may report Jarvis's own click a moment late


def acted() -> None:
    global _own_input
    _own_input = time.monotonic()


def own_input_lately() -> bool:
    return time.monotonic() - _own_input < OWN_ECHO_S


def _checked(fn: Any, a: InputArgs | None) -> Any:
    _ready(a)
    try:
        return fn() if a is None else fn(a)
    finally:
        if a is not None:
            acted()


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
_kinds: dict[str, str] = {}  # ref -> button, link, row…
_place: Any = None  # the window the refs belong to, see host.place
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
        _refs[ref] = {**{key: item.pop(key) for key in ("x", "y", "w", "h", "el", "title")}, "type": item["type"],
                      "name": item.get("name") or item["type"]}
        _names[ref], _kinds[ref] = str(_refs[ref]["name"]), item["type"]
        elements.append({"ref": ref, **item, "name": str(item.get("name") or "")[:120]})
    more = {"more_by_scrolling": True} if data.get("more_by_scrolling") else {}
    return {"window": str(data.get("window") or "")[:160], "class": str(data.get("app") or ""),
            "elements": elements, "visible_text": data.get("texts") or [],
            "truncated": bool(data.get("truncated")), **more}


def _snapshot() -> dict[str, Any]:
    global _snapshot_apps, _place
    _snapshot_apps = _command_apps(_in_front())
    _place = host.place()
    _names.clear()
    _kinds.clear()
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
            _names[item["ref"]], _kinds[item["ref"]] = name or short, short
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
        _refs[ref] = host.mac.ui_locate(ctl)  # where it is now also counts for what is checked at that point
        return _refs[ref]
    try:
        if not ctl.Exists(0.5):
            raise ToolError("That control no longer exists. Take a new ui_snapshot.")
        name, was = (ctl.Name or "").strip(), _names.get(ref, "")
        # A field or a document may be called after what is in it.
        if _kinds.get(ref) not in ("edit", "combo", "document") and (name or _kinds.get(ref)) != was:
            raise ToolError(f"“{was[:80]}” has changed into “{name[:80]}”. Take a new ui_snapshot.")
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
    return _ask_before(a, f"Clicks “{_names.get(a.ref, a.ref)[:80]}”.", a.ref, click=True)


def _click(a: ClickArgs) -> dict:
    ctl = _resolve(a.ref)
    if host.IS_MAC:
        if not a.right and not a.double and host.mac.press(ctl):
            return {"clicked": str(ctl["name"])[:80], "method": "press"}
        _still_as_asked(a)  # at the point where it is now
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


def _as_keys(text: str) -> str:
    """Every line end is an Enter, and no other key hides in the text."""
    text = re.sub("\r\n|[\r\v\f\x1c-\x1e\x85\u2028\u2029]", "\n", text)
    if re.search(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]", text):
        raise ValueError("the text has control characters in it")
    return text


Typed = Annotated[Verbatim, AfterValidator(_as_keys)]


class TypeArgs(InputArgs):
    text: Typed = Field(..., min_length=1, max_length=5000)
    ref: str | None = Field(None, pattern=r"^e\d{1,4}$", description="Field to type into; omit to type at the cursor")
    clear: bool = Field(False, description="Replace the field's current contents")
    enter: bool = Field(False, description="Press Enter afterwards")


def _type_macos(a: TypeArgs) -> dict:
    into = ""
    if a.ref:
        ctl = _resolve(a.ref)
        _still_as_asked(a)  # at the point where it is now
        host.mac.click_at(ctl["x"], ctl["y"])  # focus the field; the password check runs on what got focus
        time.sleep(0.2)
        a._keys = (*a._keys[:2], False)  # what really got the focus counts now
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
        a._keys = (*a._keys[:2], False)  # what really got the focus counts now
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
    text = a.text.replace("\n", " ⏎ ")  # also the last one: it presses Enter
    more = f"… and {len(text) - 300} more characters" if len(text) > 300 else ""  # nothing is hidden without saying so
    return f"Type “{text[:300]}”{more}{' and press Enter' if a.enter else ''}" + (f" into {a.ref}" if a.ref else "")


def _classify_type(a: TypeArgs) -> tuple[Tier, str]:
    if a.ref and _kinds.get(a.ref) in ("button", "menuitem", "link", "menu", "checkbox", "radio", "tab", "slider"):
        raise ToolError(f"“{_names.get(a.ref, a.ref)[:80]}” is not a field to type into. Use ui_click to press it.")
    enter = a.enter or "\n" in a.text
    tier, reason = _ask_before(a, "Types text into the active window.", a.ref, enter=enter, space=" " in a.text)
    if not isinstance(reason, AlwaysAsk) and re.search(r"\t.*[ \n]", a.text + "\n" * a.enter, re.DOTALL):
        reason = AlwaysAsk(f"{reason} A Tab in it can move to a button, which the keys after it then press.")
    return tier, reason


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
    if len([c for c in codes if c not in (0x10, 0x11, 0x12, 0x5B)]) > 1:  # Tab could move to a button and Enter press it
        raise ToolError("Give one key plus modifiers, for example ctrl+shift+s.")
    return codes


def _classify_hotkey(a: HotkeyArgs) -> tuple[Tier, str]:
    if host.IS_MAC:
        mods, _, value = host.mac.parse_hotkey(a.keys)
        if set(mods) == {"control", "command"} and value == "q":
            return Tier.T1, ""  # lock: harmless
        return _ask_before(a, "Sends a keyboard shortcut to the active window.", enter=value == "36", space=value == "49")
    codes = _parse_keys(a.keys)
    if 0x5B in codes and ord("L") in codes:
        return Tier.T1, ""  # lock: harmless
    if set(codes) >= {0x11, 0x12, 0x2E}:
        raise ToolError("Ctrl+Alt+Delete cannot be sent by software.")
    return _ask_before(a, "Sends a keyboard shortcut to the active window.", enter=0x0D in codes, space=0x20 in codes)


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


# -- several steps after one question ----------------------------------------------------------------

STILL_S = 0.8  # the user has let go of the mouse and the keyboard for this long
HANDS_S = 20.0
SETTLE_S = 0.35  # what a click opens needs a moment to appear


class Step(Args):
    do: Literal["click", "double_click", "right_click", "type", "key"]
    ref: str | None = Field(None, pattern=r"^e\d{1,4}$", description="Control from the latest ui_snapshot; for type: the field")
    text: Typed | None = Field(None, min_length=1, max_length=5000, description="For type")
    keys: str | None = Field(None, min_length=1, max_length=40, description="For key, such as 'enter' or 'tab'")
    clear: bool = Field(False, description="For type: replace what is in the field")
    enter: bool = Field(False, description="For type: press Enter afterwards")

    @model_validator(mode="after")
    def _complete(self) -> Step:
        needs = {"type": "text", "key": "keys"}.get(self.do, "ref")
        if getattr(self, needs) is None:
            raise ValueError(f"{self.do} needs {needs}")
        return self


class StepsArgs(InputArgs):
    steps: list[Step] = Field(..., min_length=1, max_length=12, description="In this order")
    _parts: list[tuple[InputArgs, Any]] = PrivateAttr(default_factory=list)  # filled when Jarvis decides
    _where: Any = PrivateAttr(None)  # the window that was in front then, see host.place
    _halted: bool = PrivateAttr(False)


def _part(step: Step) -> tuple[InputArgs, Any, Any]:
    """(arguments, what classifies them, what does them) of the tool for this one step."""
    if step.do == "type":
        return TypeArgs(text=step.text or "", ref=step.ref, clear=step.clear, enter=step.enter), _classify_type, _type
    if step.do == "key":
        return HotkeyArgs(keys=step.keys or ""), _classify_hotkey, _hotkey
    return (ClickArgs(ref=step.ref or "", double=step.do == "double_click", right=step.do == "right_click"),
            _classify_click, _click)


def _classify_steps(a: StepsArgs) -> tuple[Tier, str]:
    """As strict as its strictest step."""
    a._parts, answers = [], []
    for step in a.steps:
        args, classify, act = _part(step)
        answers.append(classify(args))
        a._parts.append((args, act))
    a._front = a._parts[0][0]._front
    a._where = host.place()
    a._asked = {pid: name for args, _ in a._parts for pid, name in args._asked.items()}
    a._seen = {pid for args, _ in a._parts for pid in args._seen or ()}
    tier = max(t for t, _ in answers)
    strict = dict.fromkeys(str(r) for _, r in answers if isinstance(r, AlwaysAsk))
    return tier, AlwaysAsk(" ".join(strict)) if strict else f"Does {len(a.steps)} steps in the window in front."


def _step_text(step: Step) -> str:
    name = f"“{_names.get(step.ref, step.ref)[:60]}”" if step.ref else ""
    if step.do == "type":
        words = _type_summary(TypeArgs(text=step.text or "", enter=step.enter))
        return words[0].lower() + words[1:] + (f" into {name}" if name else "")
    return f"press {step.keys}" if step.do == "key" else f"{step.do.replace('_', '-')} {name}"


def _steps_summary(a: StepsArgs) -> str:
    text = ", then ".join(map(_step_text, a.steps))
    return text[:1].upper() + text[1:]


_running: StepsArgs | None = None


def halt() -> None:
    """The user said or pressed something: no further step. The one that is being done now still ends."""
    if _running is not None:
        _running._halted = True


def _wait_for_hands(a: StepsArgs) -> None:
    """The mouse and the keyboard belong to the user first."""
    end = time.monotonic() + HANDS_S
    while not a._halted:
        idle = host.idle_seconds()
        if idle >= STILL_S or time.monotonic() - idle <= _own_input + OWN_ECHO_S:
            return
        if time.monotonic() > end:
            raise ToolError("The user is using the mouse or the keyboard.")
        time.sleep(0.1)


def _steps(a: StepsArgs) -> dict:
    done: list[str] = []
    out: dict[str, Any] = {"done": done}
    for i, (args, act) in enumerate(a._parts):
        try:
            if i:
                time.sleep(SETTLE_S)
                _wait_for_hands(a)
            if a._halted:
                raise ToolError("The user stopped it.")
            now = host.place()  # every step: without a ref the keys go to whatever is in front
            if now is None or now != a._where or (getattr(args, "ref", None) and now != _place):
                raise ToolError("Another window or a menu came up.")
            _still_as_asked(args)
            act(args)
        except ToolError as exc:
            if not done:
                raise
            out["stopped"] = f"{exc} The last {len(a.steps) - i} of {len(a.steps)} steps were not done."
            break
        finally:
            acted()
        done.append(_step_text(a.steps[i]))
    if not a._halted:
        time.sleep(SETTLE_S)
        try:
            out["window_now"] = _snapshot()
        except ToolError as exc:
            out["window_now"] = str(exc)
    return out


@tool("ui_steps",
      "Do several things in the window in front, one after the other: click, type, press keys. Uses refs from the latest "
      "ui_snapshot. The user is asked once for all of them, and the result shows the window as it is afterwards, with new "
      "refs. Better than ui_click and ui_type whenever there is more than one step.",
      StepsArgs, Tier.T2, taints=True, classify=_classify_steps, summary=_steps_summary)
async def ui_steps(a: StepsArgs) -> dict:
    global _running
    _running = a
    try:
        return await _run(_steps, a)
    except asyncio.CancelledError:
        a._halted = True  # the thread goes on by itself
        raise
    finally:
        _running = None


# -- showing instead of doing -------------------------------------------------------------------------

class Mark(Args):
    ref: str = Field(..., pattern=r"^e\d{1,4}$", description="Control from the latest ui_snapshot")
    note: str = Field("", max_length=90, description="A few words beside it, such as 'Click here'")


class ShowArgs(Args):
    marks: list[Mark] = Field(..., max_length=6, description="In the order the user needs them. An empty list takes the rings away")


def _spots(a: ShowArgs) -> list[dict[str, Any]]:
    if a.marks and _is_mine(_in_front()):
        raise ToolError("Jarvis's own window is in front. Bring the other window forward first.")
    spots = []
    for mark in a.marks:
        ctl = _resolve(mark.ref)
        if host.IS_MAC:
            x, y, w, h = ctl["x"] - ctl["w"] / 2, ctl["y"] - ctl["h"] / 2, ctl["w"], ctl["h"]
        else:
            box = ctl.BoundingRectangle
            x, y, w, h = box.left, box.top, box.width(), box.height()
        spots.append({"x": round(x), "y": round(y), "w": round(w), "h": round(h), "note": mark.note})
    return spots


@tool("screen_show",
      "Show the user where something is: draws a glowing ring around controls on their screen, with a short note. For "
      "“where do I click”, “show me how” and teaching. Call ui_snapshot first. It presses nothing.",
      ShowArgs, Tier.T0, summary=lambda a: "Show where to click" if a.marks else "Take the rings away")
async def screen_show(a: ShowArgs) -> dict:
    from . import context

    if not (host.IS_MAC or host.IS_WINDOWS):
        raise host.unsupported("Drawing on the screen")
    spots = await asyncio.get_running_loop().run_in_executor(_pool, _spots, a)
    if not context._hub.show_marks(spots):  # type: ignore[attr-defined]
        raise ToolError("The Jarvis app is not open, so nothing could be drawn.")
    return {"shown": [_names.get(m.ref, m.ref) for m in a.marks]}
