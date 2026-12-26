"""Rings around controls on the Windows screen, for "where do I click?". (The Mac app draws its own, Marks.swift.)

A small program of its own, because tkinter needs a main thread and the core has none to spare. The window lets every
click through and never takes the keyboard. It ends with the next click, or by itself after half a minute.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

from . import host

SHOWN_S = 30
GAP = 8  # between a control and its ring
CLEAR = "#010203"  # this colour is cut out of the window
BLUE, GOLD, TEXT, DARK = "#38B6FF", "#FFC04D", "#E3F1FF", "#04101F"

_child: subprocess.Popen[bytes] | None = None


def show(marks: list[dict[str, Any]]) -> None:
    """Draw these and take the ones before away."""
    global _child
    if _child is not None and _child.poll() is None:
        _child.kill()
    _child = None
    if marks:
        _child = subprocess.Popen([sys.executable, "-m", "jarvis.overlay"], stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=host.NO_WINDOW)
        assert _child.stdin is not None
        with _child.stdin as pipe:
            pipe.write(json.dumps(marks).encode())


def note_at(mark: dict[str, Any], size: tuple[int, int], screen: tuple[int, int, int, int]) -> tuple[int, int]:
    """Top left corner of a note: under its ring, or above it where there is no room, and always on the screen."""
    (width, height), (left, top, right, bottom) = size, screen
    x = min(max(mark["x"] + mark["w"] // 2 - width // 2, left + 8), right - width - 8)
    y = mark["y"] + mark["h"] + GAP + 10
    if y + height > bottom - 8:
        y = max(mark["y"] - GAP - 10 - height, top + 8)
    return x, y


def main() -> None:
    import ctypes
    import tkinter
    from tkinter import font as fonts

    marks = json.loads(sys.stdin.buffer.read())
    user = ctypes.windll.user32
    user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # points on the screen as the controls report them
    user.LockSetForegroundWindow(1)  # Tk makes the first window of a program the active one, even a hidden one: typing would go nowhere
    left, top, width, height = (user.GetSystemMetrics(n) for n in (76, 77, 78, 79))  # all monitors together
    root = tkinter.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.geometry(f"{width}x{height}+{left}+{top}")
    root.attributes("-topmost", True, "-transparentcolor", CLEAR)
    canvas = tkinter.Canvas(root, bg=CLEAR, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    font = fonts.Font(family="Segoe UI Semibold", size=11)
    for n, mark in enumerate(marks, start=1):
        x1, y1 = mark["x"] - left - GAP, mark["y"] - top - GAP
        x2, y2 = x1 + mark["w"] + 2 * GAP, y1 + mark["h"] + 2 * GAP
        canvas.create_rectangle(x1 - 3, y1 - 3, x2 + 3, y2 + 3, outline=GOLD, width=1)
        canvas.create_rectangle(x1, y1, x2, y2, outline=BLUE, width=4)
        text = ". ".join(filter(None, (str(n) if len(marks) > 1 else "", mark["note"])))
        if text:
            size = font.measure(text) + 24, font.metrics("linespace") + 14
            x, y = note_at(mark, size, (left, top, left + width, top + height))
            canvas.create_rectangle(x - left, y - top, x - left + size[0], y - top + size[1], fill=DARK, outline=BLUE)
            canvas.create_text(x - left + 12, y - top + 7, text=text, anchor="nw", fill=TEXT, font=font)
    root.update_idletasks()
    user.LockSetForegroundWindow(2)  # the window exists now: free again
    hwnd = user.GetParent(root.winfo_id())
    # layered, clicks go through, no taskbar button, never active
    user.SetWindowLongW(hwnd, -20, user.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20 | 0x80 | 0x08000000)
    user.ShowWindow(hwnd, 8)  # SW_SHOWNA: shown, not active

    def look() -> None:
        if any(user.GetAsyncKeyState(button) & 0x8000 for button in (1, 2)):
            root.after(150, root.destroy)
        else:
            root.after(40, look)

    root.after(40, look)
    root.after(SHOWN_S * 1000, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
