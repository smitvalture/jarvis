"""Running in the background: the setting, the sign-in entry, the status line, and the real icon window."""

from __future__ import annotations

import sys
import time

import pytest

from jarvis import floating, tray
from jarvis.gateway import Hub, validate_settings_patch
from jarvis.store import Store


def test_background_settings_are_booleans_only():
    assert validate_settings_patch({"background": {"keep_running": False}}) == {"background": {"keep_running": False}}
    for bad in ({"keep_running": "yes"}, {"start_at_login": 1}, {"other": True}, "on"):
        with pytest.raises(ValueError):
            validate_settings_patch({"background": bad})


def test_closing_keeps_running_by_default_and_never_starts_at_sign_in_unasked():
    store = Store(":memory:")
    try:
        assert store.get_settings()["background"] == {"keep_running": True, "start_at_login": False, "floating_globe": True,
                                                       "wake_when_closed": True, "auto_update": True, "self_repair": True}
        assert store.update_settings({"background": {"keep_running": False}})["background"] == {
            "keep_running": False, "start_at_login": False, "floating_globe": True, "wake_when_closed": True,
            "auto_update": True, "self_repair": True}
    finally:
        store.close()


async def test_status_line_says_what_the_microphone_is_doing():
    hub = Hub("t" * 32, store=Store(":memory:"))
    hub._voice_settings = {"voice": {"wake_word": False}}
    assert hub.background_status() == ("Wake word off · microphone not in use", False)
    hub._voice_settings = {"voice": {"wake_word": True}}
    hub.wake.state = "listening"
    line, on = hub.background_status()
    assert on and line.startswith("Microphone on")
    hub.wake.state = "error"
    assert "not working" in hub.background_status()[0]


def test_sign_in_command_starts_hidden_and_without_a_console():
    command = tray.login_command()
    assert command.endswith("-m jarvis --background") and command.startswith('"')
    if sys.platform == "win32":
        assert "pythonw.exe" in command.lower()


@pytest.mark.skipif(not tray.AVAILABLE, reason="the notification area is Windows only")
def test_sign_in_entry_round_trip(monkeypatch):
    monkeypatch.setattr(tray, "_RUN_NAME", "JarvisTestEntry")  # never touch the user's real entry
    try:
        assert not tray.starts_at_login()
        tray.set_start_at_login(True)
        assert tray.starts_at_login()
        tray.set_start_at_login(False)
        assert not tray.starts_at_login()
        tray.set_start_at_login(False)  # removing twice is not an error
        monkeypatch.setattr(tray, "_RUN_KEY", r"Software\JarvisTest\MissingKey")  # a new account has no list yet
        try:
            tray.set_start_at_login(True)
            assert tray.starts_at_login()
            tray.set_start_at_login(False)
        finally:
            import winreg

            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\JarvisTest\MissingKey")
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\JarvisTest")
    finally:
        tray.set_start_at_login(False)


@pytest.mark.skipif(not tray.AVAILABLE, reason="the notification area is Windows only")
def test_a_second_copy_summons_the_running_one(monkeypatch):
    monkeypatch.setattr(tray, "_CLASS", "JarvisBackgroundTest")
    monkeypatch.setattr(tray, "_TITLE", "JarvisBackgroundTest-1")
    assert not tray.summon_running_copy()                       # nothing is running yet
    opened: list[int] = []
    icon = tray.Tray("Jarvis", on_open=lambda: opened.append(1), on_quit=lambda: None,
                     on_toggle_wake=lambda on: None, status=lambda: ("Wake word off", False))
    assert icon.start() and icon.active
    try:
        assert tray.summon_running_copy()
        deadline = time.monotonic() + 3
        while not opened and time.monotonic() < deadline:
            time.sleep(0.05)
        assert opened == [1]
        icon.notify("Jarvis is still running", "Right-click to quit.")   # must not raise
    finally:
        icon.stop()
    assert not icon.active and not tray.summon_running_copy()


class _Desktop:
    """Stands in for the Windows calls of floating.Screen."""
    def __init__(self):
        self.at, self.front, self.monitors = (floating.PARKED, floating.PARKED), False, range(1920)

    def rect(self, hwnd): return (*self.at, self.at[0] + 180, self.at[1] + 180)
    def move(self, hwnd, x, y): self.at = (x, y)
    def fit(self, x, y, size): return (x, min(y, 860)) if x in self.monitors else None
    def corner(self, size): return (1700, 800)
    def in_the_way(self, hwnd): return self.front
    def give_back_focus(self, hwnd): pass


def test_the_floating_globe_steps_aside_and_comes_back_where_it_was_left():
    desk, saved, seen = _Desktop(), [], []
    globe = floating.FloatingGlobe(desk, lambda: True, None, saved.append, lambda: seen.append(globe.visible))
    globe.step()
    assert globe.visible and desk.at == (1700, 800) and not saved  # a corner is not a choice of the user
    desk.at = (300, 200)
    globe.step()
    assert not saved  # still in the hand
    globe.step()
    assert saved == [(300, 200)]
    desk.front = True
    globe.step()
    assert desk.at[0] == floating.PARKED and not globe.visible
    desk.front = False
    globe.step()
    assert desk.at == (300, 200) and saved == [(300, 200)] and seen == [True, False, True]
    desk.front = True
    globe.step()
    desk.monitors, desk.front = range(1000, 1920), False  # that monitor was unplugged
    globe.step()
    assert desk.at == (1700, 800)
    globe = floating.FloatingGlobe(desk, lambda: True, (1500, 950), saved.append, lambda: None)
    globe.step()
    assert desk.at == (1500, 860) and saved == [(300, 200)]  # saved when the globe was smaller: not over the taskbar


@pytest.mark.skipif(sys.platform != "win32", reason="real windows")
def test_the_floating_window_is_square_whole_and_without_a_grey_backdrop():
    import ctypes

    import win32con
    import win32gui
    hwnd = win32gui.CreateWindow("STATIC", "globe test", win32con.WS_POPUP, 0, 0, 254, 220, 0, 0, 0, None)
    try:
        screen, kind = floating.Screen(), ctypes.c_int(-1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(ctypes.c_int(2)), 4)  # as pywebview leaves it
        screen.prepare(hwnd, 276)
        assert screen.rect(hwnd) == (0, 0, 276, 276)
        if sys.getwindowsversion().build >= 22621:  # older ones have no such backdrop
            assert ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 38, ctypes.byref(kind), 4) == 0 and kind.value == 1
        right, bottom = win32gui.GetWindowRect(win32gui.GetDesktopWindow())[2:]
        x, y = screen.fit(right - 150, bottom - 150, 276)
        assert x <= right - 276 and y <= bottom - 276 and screen.fit(-20000, -20000, 276) is None
    finally:
        win32gui.DestroyWindow(hwnd)
