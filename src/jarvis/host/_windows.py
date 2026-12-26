"""Windows implementations of the simple host primitives (pywin32, winsound, user32)."""

from __future__ import annotations

import ctypes
import io
import os
import time
from typing import Any

from ..errors import ToolError


def open_target(target: str) -> None:
    os.startfile(target)  # the caller validated the target


def _clip_open() -> Any:
    import win32clipboard

    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            return win32clipboard
        except win32clipboard.error:
            time.sleep(0.05)
    raise ToolError("The clipboard is busy. Try again.")


def clipboard_get() -> str | None:
    clip = _clip_open()
    try:
        if not clip.IsClipboardFormatAvailable(clip.CF_UNICODETEXT):
            return None
        return str(clip.GetClipboardData(clip.CF_UNICODETEXT))
    finally:
        clip.CloseClipboard()


def clipboard_set(text: str) -> None:
    clip = _clip_open()
    try:
        clip.EmptyClipboard()
        clip.SetClipboardData(clip.CF_UNICODETEXT, text)
    finally:
        clip.CloseClipboard()


def play_wav(wav: bytes) -> None:
    import winsound

    winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_NODEFAULT)


def beep(freq: int, ms: int) -> None:
    import winsound

    winsound.Beep(freq, ms)


def lock_screen() -> None:
    if not ctypes.windll.user32.LockWorkStation():
        raise ToolError("Windows refused to lock the workstation.")


def foreground_app() -> dict[str, Any] | None:
    import psutil

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    pid = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        process = psutil.Process(pid.value).name()
    except (psutil.Error, OSError):
        process = ""
    return {"title": buf.value, "process": process, "pid": int(pid.value)}


def visible_windows() -> list[dict[str, Any]]:
    import psutil
    import win32con
    import win32gui
    import win32process

    rows: list[dict[str, Any]] = []

    def look(hwnd: int, _: Any) -> bool:
        title = win32gui.GetWindowText(hwnd)
        if not title or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd) or win32gui.GetClassName(hwnd) == "Progman":
            return True
        if win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & (win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TRANSPARENT):
            return True  # helpers and overlays
        hidden = ctypes.c_int(0)  # apps that Windows keeps ready, and windows on another desktop
        ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(hidden), 4)
        if hidden.value:
            return True
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        try:
            process = psutil.Process(pid).name()
        except psutil.Error:
            process = ""
        rows.append({"id": hwnd, "pid": pid, "process": process, "title": title})
        return True

    win32gui.EnumWindows(look, None)  # it goes from front to back
    return rows


def window_picture(window_id: int) -> bytes:
    import win32gui
    import win32ui
    from PIL import Image

    if not win32gui.IsWindow(window_id) or win32gui.IsIconic(window_id):
        raise ToolError("That window is not open any more.")
    user32 = ctypes.windll.user32
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    before = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, whatever the scaling of the screen
    source = target = bitmap = None
    window_dc = win32gui.GetWindowDC(window_id)
    try:
        left, top, right, bottom = win32gui.GetWindowRect(window_id)
        source = win32ui.CreateDCFromHandle(window_dc)
        target, bitmap = source.CreateCompatibleDC(), win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, right - left, bottom - top)
        target.SelectObject(bitmap)
        drawn = user32.PrintWindow(ctypes.c_void_p(window_id), ctypes.c_void_p(target.GetSafeHdc()), 2)  # 2: also what the GPU draws
        image = Image.frombuffer("RGB", (right - left, bottom - top), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1)
        if not drawn or image.getbbox() is None:  # all black
            raise ToolError("That window does not let itself be looked at.")
        out = io.BytesIO()
        image.save(out, "PNG", compress_level=1)
        return out.getvalue()
    except (win32ui.error, win32gui.error) as exc:
        raise ToolError("Windows did not give a picture of that window.") from exc
    finally:
        if target:
            target.DeleteDC()
        if source:
            source.DeleteDC()
        win32gui.ReleaseDC(window_id, window_dc)
        if bitmap:
            win32gui.DeleteObject(bitmap.GetHandle())
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(before))


def idle_seconds() -> float:
    """How long ago a key or the mouse was last used, by the user or by Jarvis."""
    class LastInput(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("tick", ctypes.c_uint)]

    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 1e9
    return ((ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000  # the counter starts again after 49 days


def escape_down() -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)


def place() -> Any:
    """Which window is in front."""
    return ctypes.windll.user32.GetForegroundWindow()
