"""Seeing the screen, saving a screenshot, reading its text, and searching what was on it."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from pydantic import Field, PrivateAttr

from .. import host
from ..policy import Tier
from .computer import _is_mine
from .registry import Args, ToolError, tool


def _pictures() -> Path:
    # ponytail: the usual places; a Pictures folder that was moved elsewhere needs SHGetKnownFolderPath
    home = Path.home()
    return next((p for p in (home / "OneDrive" / "Pictures", home / "Pictures") if p.is_dir()), home)


class ScreenshotArgs(Args):
    monitor: int = Field(0, ge=0, le=4, description="Monitor number (0 = all of them)")
    region: list[int] | None = Field(None, description="[x, y, w, h] crop region")


@tool("screen_capture", "Save a screenshot of the screen or a region as a file for the user. To see the screen yourself use screen_look.",
      ScreenshotArgs, Tier.T0, summary=lambda a: "Save a screenshot")
async def screen_capture(a: ScreenshotArgs) -> dict:
    from ..vision import capture_screen
    region_tuple = tuple(a.region) if a.region and len(a.region) == 4 else None
    img = await asyncio.to_thread(capture_screen, a.monitor, region_tuple)
    path = _pictures() / f"Screenshot {datetime.now():%Y-%m-%d at %H.%M.%S}.png"
    await asyncio.to_thread(path.write_bytes, img)
    return {"path": str(path), "spoken": f"Done, the screenshot is in {path.parent.name}."}


# -- looking at the screen --------------------------------------------------------------------------

class SeeingArgs(Args):
    _away: dict[str, str] = PrivateAttr(default_factory=dict)  # who outside this computer may get it, as the card said


def _who(a: SeeingArgs) -> str:
    return " or ".join(a._away.values())


def ask_before_it_leaves(a: SeeingArgs, kept: str = "Jarvis does not keep it.") -> tuple[Tier, str]:
    """What is on the screen goes to a service outside this computer only after a yes. A model on it just looks."""
    from . import context
    router = getattr(getattr(context, "_hub", None), "router", None)
    a._away = router.away() if router else {"": "the model"}
    if a._away:
        return Tier.T2, (f"What is on it leaves this computer and goes to {_who(a)}, only to answer you. "
                         f"{kept} Allowed for the session, it counts for every window.")
    return Tier.T0, ""


def seeing(what: str, a: SeeingArgs) -> str:
    return f"{what} and send the picture to {_who(a)}" if a._away else what


def seen(image: str, a: SeeingArgs) -> dict:
    from ..vision import Picture
    return {"picture": Picture(image, frozenset(a._away)),
            "note": "The picture comes with this result, for this answer only. To see it again later, look again."}


class LookArgs(SeeingArgs):
    window: str = Field("", max_length=120, description="Part of the title or the app's name. Empty: the window the user has in front")
    whole_screen: bool = Field(False, description="Everything on the main screen instead of one window")
    _window: dict | None = PrivateAttr(None)  # found once, so that the window on the card is the one that is seen


def _find_window(a: LookArgs) -> tuple[Tier, str]:
    if host.IS_MAC and host.mac.screen_recording_granted() is False:
        raise ToolError("macOS does not let Jarvis see the screen yet. Allow Screen Recording in Jarvis's settings under "
                        "Permissions, then quit Jarvis and open it again.")
    if not a.whole_screen:
        rows = [w for w in host.visible_windows() if not _is_mine([w])]
        rows = [w for w in rows if a.window.casefold() in f"{w['title']} {w['process']}".casefold()]
        if not rows:
            raise ToolError(f"No open window is called “{a.window}”. It may be minimised." if a.window
                            else "No window is open except Jarvis itself.")
        a._window = rows[0]
    return ask_before_it_leaves(a)


def _name(a: LookArgs) -> str:
    return "the whole screen" if a._window is None else (a._window["title"] or a._window["process"])[:80]


@tool("screen_look", "See the user's screen as a real picture: the window they have in front, another window, or the whole screen. Use it "
      "when they ask what is on the screen, and also when they say “this” or “here” (this error, this page, this button) and the "
      "conversation does not say what: look instead of asking. They are asked before you see it.",
      LookArgs, Tier.T2, taints=True, sensitive=True, classify=_find_window,
      summary=lambda a: seeing(f"Look at {_name(a)}" if a._window is None else f"Look at “{_name(a)}”", a))
async def screen_look(a: LookArgs) -> dict:
    from ..vision import capture_screen, for_model

    def look() -> str:
        return for_model(capture_screen(1) if a._window is None else host.window_picture(a._window["id"]))
    return {"window": _name(a), **seen(await asyncio.to_thread(look), a)}


class OcrArgs(SeeingArgs):
    text: str = Field("", description="Unused — runs on latest screenshot")


@tool("screen_ocr", "Read only the letters on the whole screen, on this computer. screen_look sees more and is usually better.",
      OcrArgs, Tier.T2, taints=True, sensitive=True,
      classify=lambda a: ask_before_it_leaves(a, "The text stays in this conversation, so any service that answers in it later gets it too."),
      summary=lambda a: "Read the text on the screen" + (f" and send it to {_who(a)}" if a._away else ""))
async def screen_ocr(a: OcrArgs) -> dict:
    from ..vision import capture_screen, ocr_local
    img = await asyncio.to_thread(capture_screen)
    text = await asyncio.to_thread(ocr_local, img)
    return {"text": text[:5000], "truncated": len(text) > 5000}


class ScreenSearchArgs(Args):
    query: str = Field(..., min_length=1, max_length=200)
    limit: int = Field(5, ge=1, le=20)


@tool("screen_search", "Search through screen capture history (OCR text).",
      ScreenSearchArgs, Tier.T0, taints=True, summary=lambda a: f"Search screens: {a.query[:40]}")
async def screen_search(a: ScreenSearchArgs) -> dict:
    from . import context
    hub = context._hub  # type: ignore[attr-defined]
    if not hasattr(hub, 'screen_history') or hub.screen_history is None:
        return {"results": [], "note": "Screen history not running"}
    results = hub.screen_history.search(a.query, limit=a.limit)
    return {"results": results, "count": len(results)}
