"""The floating globe on Windows: a small round window on top of everything while the main window is not in front.
(The Mac app has its own, mac/Sources/Jarvis/FloatingGlobe.swift.)

The window is never hidden, only parked beside the screens. Showing it again would make it the active window and take
the keyboard away from whatever the user is typing in, and showing it with raw Win32 calls leaves WebView2 unpainted.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

SIZE = 184  # logical pixels
OPACITY = 175  # of 255. The desktop shows through; a web view cannot be cut out point by point like the globe on the Mac.
PARKED = -20000  # physical pixels; no monitor is this far out
TITLE = "Jarvis floating globe"


class Screen:
    """The few Windows calls it needs, so the rest can be tested anywhere."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        self.ct, self.w = ctypes, w
        # Our own handles: ctypes.windll is shared, and the types set here would break the calls pywebview makes.
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        self.shell, self.kernel, self.dwm = ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("dwmapi")
        self.before = 0  # the last window in front that was not ours
        self.user.GetForegroundWindow.restype = w.HWND
        self.user.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        self.user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        self.user.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
        self.user.MonitorFromRect.argtypes, self.user.MonitorFromRect.restype = [ctypes.POINTER(w.RECT), w.DWORD], w.HANDLE
        self.user.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.c_void_p]
        self.user.SetForegroundWindow.argtypes = self.user.IsWindowVisible.argtypes = [w.HWND]
        self.user.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
        self.user.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int, w.LONG]
        self.user.SetLayeredWindowAttributes.argtypes = [w.HWND, w.DWORD, w.BYTE, w.DWORD]
        self.gdi.CreateEllipticRgn.restype = w.HRGN
        self.user.SetWindowRgn.argtypes = [w.HWND, w.HRGN, w.BOOL]
        self.dwm.DwmSetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]

    def rect(self, hwnd: int) -> tuple[int, int, int, int]:
        r = self.w.RECT()
        if not self.user.GetWindowRect(hwnd, self.ct.byref(r)):
            raise OSError("the floating window is gone")
        return r.left, r.top, r.right, r.bottom

    def move(self, hwnd: int, x: int, y: int) -> None:
        self.user.SetWindowPos(hwnd, -1, x, y, 0, 0, 0x0001 | 0x0010)  # on top, same size, never activated

    def fit(self, x: int, y: int, size: int) -> tuple[int, int] | None:
        """The nearest place where all of it can be seen, beside the taskbar. None: that monitor is gone."""
        middle = self.w.RECT(x + size // 2, y + size // 2, x + size // 2 + 1, y + size // 2 + 1)
        info = (self.w.DWORD * 10)(40)  # MONITORINFO: its size, the monitor, the part without the taskbar, flags
        if not self.user.GetMonitorInfoW(self.user.MonitorFromRect(self.ct.byref(middle), 0), info):
            return None
        left, top, right, bottom = (self.ct.c_long(n).value for n in info[5:9])
        return max(left, min(x, right - size)), max(top, min(y, bottom - size))

    def corner(self, size: int) -> tuple[int, int]:
        r = self.w.RECT()
        self.user.SystemParametersInfoW(0x0030, 0, self.ct.byref(r), 0)  # the main monitor without the taskbar
        return r.right - size - 24, r.bottom - size - 24

    def in_the_way(self, hwnd: int) -> bool:
        """Jarvis's own window is in front, or something fills the whole screen (a film, a game, a presentation)."""
        state = self.ct.c_int(0)
        if self.shell.SHQueryUserNotificationState(self.ct.byref(state)) == 0 and state.value in (2, 3, 4):
            return True
        front = self.user.GetForegroundWindow()
        pid = self.w.DWORD(0)
        self.user.GetWindowThreadProcessId(front, self.ct.byref(pid))
        # The tray menu has a window too, which nobody sees.
        return front != hwnd and pid.value == self.kernel.GetCurrentProcessId() and bool(self.user.IsWindowVisible(front))

    def prepare(self, hwnd: int, size: int) -> None:
        """Before it is shown for the first time: no taskbar button, no place in Alt+Tab, no focus when clicked, see-through."""
        # pywebview takes the title bar off after setting the size, which leaves the window smaller and not square.
        self.user.SetWindowPos(hwnd, None, 0, 0, size, size, 0x0002 | 0x0004 | 0x0010)
        # It also asks for Windows 11's grey backdrop (Mica), which fills the corners outside the round shape.
        self.dwm.DwmSetWindowAttribute(hwnd, 38, self.ct.byref(self.ct.c_int(1)), 4)
        style = self.user.GetWindowLongW(hwnd, -20)
        self.user.SetWindowLongW(hwnd, -20, self.ct.c_long((style | 0x80 | 0x80000 | 0x08000000) & ~0x40000).value)
        self.user.SetLayeredWindowAttributes(hwnd, 0, OPACITY, 2)
        self.before = self.user.GetForegroundWindow() or 0

    def make_round(self, hwnd: int) -> None:
        left, top, right, bottom = self.rect(hwnd)
        self.user.SetWindowRgn(hwnd, self.gdi.CreateEllipticRgn(0, 0, right - left + 1, bottom - top + 1), True)

    def give_back_focus(self, hwnd: int) -> None:
        """The globe never keeps the keyboard. A new window takes it once, and pywebview focuses it a moment later."""
        front = self.user.GetForegroundWindow()
        if front == hwnd and self.before:
            self.user.SetForegroundWindow(self.before)
        elif front and front != hwnd:
            self.before = front


class FloatingGlobe:
    def __init__(self, screen: Any, wanted: Callable[[], bool], place: tuple[int, int] | None,
                 moved: Callable[[tuple[int, int]], None], changed: Callable[[], None]) -> None:
        self.screen, self.wanted, self.place, self.moved, self.changed = screen, wanted, place, moved, changed
        self.hwnd = 0
        self.visible = False
        self._last: tuple[int, int] | None = None

    def step(self) -> None:
        left, top, right, _ = self.screen.rect(self.hwnd)
        size = right - left
        self.screen.give_back_focus(self.hwnd)
        want = self.wanted() and not self.screen.in_the_way(self.hwnd)
        if self.visible:
            here = (left, top)
            if here != self.place and here == self._last:  # dragged, and let go of
                self.place = here
                self.moved(here)
            self._last = here
        if want == self.visible:
            return
        if want:
            self.place = (self.place and self.screen.fit(*self.place, size)) or self.screen.corner(size)
            self._last = self.place
            self.screen.move(self.hwnd, *self.place)
        else:
            self.screen.move(self.hwnd, PARKED, PARKED)
        self.visible = want
        self.changed()

    def run(self) -> None:
        while True:
            try:
                self.step()
            except OSError:
                self.visible = False
                return  # Jarvis is quitting
            except Exception:
                log.exception("the floating globe could not be updated")
                time.sleep(5)
            time.sleep(0.3)


def attach(url: str, main: Any, wanted: Callable[[], bool], place: Any, moved: Callable[[tuple[int, int]], None],
           changed: Callable[[], None]) -> FloatingGlobe | None:
    """Add the floating window to the main one, before the web view starts. Windows only."""
    if sys.platform != "win32":
        return None
    import webview

    known = tuple(place) if isinstance(place, list) and len(place) == 2 and all(type(n) is int for n in place) else None
    globe = FloatingGlobe(Screen(), wanted, known, moved, changed)
    # Far out in logical pixels, which Windows' scaling multiplies: still outside every monitor, and still a valid place.
    window = webview.create_window(TITLE, url, width=SIZE, height=SIZE, x=-10000, y=-10000, min_size=(100, 100),
                                   resizable=False, frameless=True, easy_drag=True, shadow=False, focus=False,
                                   on_top=True, background_color="#05080D")

    def before_show() -> None:
        form = window.native
        globe.hwnd = form.Handle.ToInt32()
        globe.screen.prepare(globe.hwnd, int(SIZE * form._scale))
        form.update_title_bar_theme = lambda: None  # brings the backdrop back when Windows changes between light and dark
        # Dragging: pywebview's own way of moving a window also makes it the active one.
        form.move = lambda x, y: globe.screen.move(globe.hwnd, int(x * form._scale), int(y * form._scale))

    def shown() -> None:
        globe.screen.make_round(globe.hwnd)
        threading.Thread(target=globe.run, name="jarvis-floating", daemon=True).start()

    window.events.before_show += before_show
    window.events.shown += shown
    main.events.closed += window.destroy  # the web view ends with its last window
    return globe
