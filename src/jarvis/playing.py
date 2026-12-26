"""Sound of other programs from this computer's loudspeakers: a video or a song, which the microphone hears as well.

Jarvis knows the words of its own voice (hearing.is_echo), but not those of a video. So while something else plays,
only the name opens the microphone, and the sound is turned down until the request has been said. Measured with a second
voice: at the loudness of the speaker 2 of 19 words came out right, 18 dB below it 17 of 19.
Only which program plays, and how loud, is looked at. Nothing is recorded.
"""

from __future__ import annotations

import atexit
import ctypes
import logging
import os
import struct
import threading
from typing import Any

import psutil

from . import host

log = logging.getLogger(__name__)

SHARE = 0.25  # of the volume while somebody speaks to Jarvis: about 20 dB less
_HEADPHONES = (3, 5)  # Windows' form factors for headphones and headsets: the microphone does not hear those
_lock = threading.Lock()
_turned: tuple[float, float] | None = None  # (the owner's volume, ours), while it is turned down


def _own() -> set[int]:
    me = psutil.Process()
    return {me.pid, os.getppid(), *(p.pid for p in me.children(recursive=True))}


def _on_windows() -> set[int]:
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

    comtypes.CoInitialize()
    kinds = getattr(AudioUtilities.GetSpeakers(), "properties", None) or {}
    if any(k.upper() == "{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E} 0" and v in _HEADPHONES for k, v in kinds.items()):
        return set()
    return {s.ProcessId for s in AudioUtilities.GetAllSessions()
            if s.State == 1 and s._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue() > 0.001}


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _core(thing: int, selector: bytes, scope: bytes = b"glob", kind: Any = ctypes.c_uint32, new: float | None = None) -> list[Any]:
    """Read one property of macOS' Core Audio, or write `new` to it. Empty if there is none."""
    core = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    at, size = _Address(*(struct.unpack(">I", x)[0] for x in (selector, scope)), 0), ctypes.c_uint32()
    if new is not None:
        value = kind(new)
        core.AudioObjectSetPropertyData(thing, ctypes.byref(at), 0, None, ctypes.sizeof(value), ctypes.byref(value))
        return []
    if core.AudioObjectGetPropertyDataSize(thing, ctypes.byref(at), 0, None, ctypes.byref(size)):
        return []
    out = (kind * (size.value // ctypes.sizeof(kind)))()
    failed = core.AudioObjectGetPropertyData(thing, ctypes.byref(at), 0, None, ctypes.byref(size), out)
    return [] if failed else list(out)


def _on_mac() -> set[int]:
    """The programs macOS 14.2 or newer lists as playing. On an older one the list is empty."""
    device = _core(1, b"dOut")[0]
    source, kind = ([struct.pack(">I", x) for x in _core(device, *what)] for what in ((b"ssrc", b"outp"), (b"tran",)))
    if b"hdpn" in source or b"blue" in kind or b"blea" in kind:
        return set()  # headphones
    return {pid for one in _core(1, b"prs#") if any(_core(one, b"piro")) for pid in _core(one, b"ppid") if not _only_beeps(pid)}


def _only_beeps(pid: int) -> bool:
    """The server for alert sounds. The one of an iOS simulator keeps the loudspeakers open for hours, in silence."""
    try:
        return psutil.Process(pid).name().startswith("systemsoundserver")
    except psutil.Error:
        return False


def _volume(new: float | None = None) -> float | None:
    """The volume of the loudspeakers from 0 to 1, and 0 while muted; None if this output has none of its own."""
    if host.IS_MAC:
        device = _core(1, b"dOut")[0]
        if new is not None:
            _core(device, b"vmvc", b"outp", ctypes.c_float, new)
        level = _core(device, b"vmvc", b"outp", ctypes.c_float)
        return 0.0 if any(_core(device, b"mute", b"outp")) else level[0] if level else None
    from .tools import media

    end = media._endpoint()
    if new is not None:
        end.SetMasterVolumeLevelScalar(new, None)
    return 0.0 if end.GetMute() else end.GetMasterVolumeLevelScalar()


def others() -> bool:
    """Another program plays something through the loudspeakers right now. Takes 20-80 ms: not on the event loop."""
    try:
        return bool((_on_mac() if host.IS_MAC else _on_windows() if host.IS_WINDOWS else set()) - _own()) and _volume() != 0
    except Exception:  # no sound card, an old system: listen as before
        log.debug("could not see what is playing", exc_info=True)
        return False


def turn_down() -> None:
    """Make other programs quieter, if any plays, until `turn_back`."""
    global _turned
    with _lock:
        if _turned or not others():
            return
        try:
            if level := _volume():
                _turned = (level, level * SHARE)  # first: a failure half way is put back too
                _volume(level * SHARE)
        except Exception:  # the output was unplugged just now
            log.debug("could not turn the sound down", exc_info=True)


def turn_back() -> None:
    """The volume as it was, unless somebody has changed it since."""
    global _turned
    with _lock:
        if not _turned:
            return
        (level, low), _turned = _turned, None
        try:
            if abs((_volume() or 0) - low) < 0.02:
                _volume(level)
        except Exception:  # the output was unplugged meanwhile
            log.debug("could not turn the sound up again", exc_info=True)


atexit.register(turn_back)
