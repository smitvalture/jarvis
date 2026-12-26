"""Jarvis looks at a window. No real screen and no real model here: what counts is what is asked, what is sent, what stays."""

from __future__ import annotations

import base64
import io
import json
import os
from types import SimpleNamespace

import pytest
from PIL import Image
from test_claude_plan import CLAUDE, _delta, stand_in  # noqa: F401 - a fixture
from test_core import FakeProvider, Harness, make_router

from jarvis import host
from jarvis.config import PROVIDER_BY_ID
from jarvis.errors import ToolError
from jarvis.policy import Tier, decide
from jarvis.providers import Completion, ToolCall, claude_code, ollama_native
from jarvis.tools import REGISTRY, context
from jarvis.vision import Picture, for_model

LOOK = REGISTRY["screen_look"]


def _png(size=(3000, 1500), color="red") -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", size, color).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def screen(monkeypatch):
    """Three windows, Jarvis's own in front. Keeps the ids that were photographed."""
    rows = [{"id": 1, "pid": os.getpid(), "process": "Jarvis", "title": "Jarvis"},
            {"id": 2, "pid": -5, "process": "Notes", "title": "Shopping"},
            {"id": 3, "pid": -6, "process": "Safari", "title": "Bank"}]
    seen = SimpleNamespace(rows=rows, taken=[])
    monkeypatch.setattr(host, "visible_windows", lambda: list(seen.rows))
    monkeypatch.setattr(host, "window_picture", lambda wid: (seen.taken.append(wid), _png())[1])
    if host.IS_MAC:
        monkeypatch.setattr(host.mac, "screen_recording_granted", lambda: True)
    return seen


def _route(monkeypatch, *away: str) -> None:
    names = {name.lower(): name for name in away}
    monkeypatch.setattr(context, "_hub", SimpleNamespace(router=SimpleNamespace(away=lambda: names)), raising=False)


def test_it_asks_before_a_picture_leaves_the_computer_and_only_then(screen, monkeypatch):
    def verdict(mode, tainted=False, grants=()):
        a = LOOK.validate({})
        tier, reason = LOOK.classify_call(a)
        return LOOK.summary(a), decide("screen_look", tier, reason, tainted=tainted, session_grants=set(grants), autonomy=mode,
                                       sensitive=LOOK.sensitive)
    _route(monkeypatch, "Claude")
    for mode in ("trusted", "guarded"):
        for tainted in (False, True):  # every look counts as outside text: "for this session" has to hold after it
            said, answer = verdict(mode, tainted)
            assert answer.action == "ask" and answer.can_remember and answer.tier == Tier.T2
            assert "Shopping" in said and "Claude" in said
            assert verdict(mode, tainted, ["screen_look"])[1].action == "allow"
    _route(monkeypatch, "OpenAI", "Claude")
    assert "OpenAI or Claude" in verdict("trusted")[0]
    monkeypatch.setattr(context, "_hub", None)  # nobody knows who will answer
    assert verdict("trusted")[1].action == "ask"
    _route(monkeypatch)
    said, answer = verdict("guarded", tainted=True)
    assert answer.action == "allow" and "Claude" not in said
    assert decide("shell_run", Tier.T2, "", tainted=True, session_grants={"shell_run"}).action == "ask"  # nothing else got easier


async def test_the_window_on_the_card_is_the_one_that_is_seen(screen, monkeypatch):
    _route(monkeypatch, "Claude")
    a = LOOK.validate({})
    LOOK.classify_call(a)
    assert "Shopping" in LOOK.summary(a)
    screen.rows.reverse()  # something else comes to the front while the card waits
    shown = await LOOK.handler(a)
    assert screen.taken == [2] and shown["window"] == "Shopping" and shown["picture"].to == {"claude"}
    b = LOOK.validate({"window": "safari"})
    LOOK.classify_call(b)
    await LOOK.handler(b)
    assert screen.taken == [2, 3]
    for name in ("Jarvis", "Photoshop"):
        with pytest.raises(ToolError):
            LOOK.classify_call(LOOK.validate({"window": name}))
    if host.IS_MAC:
        monkeypatch.setattr(host.mac, "screen_recording_granted", lambda: False)
        with pytest.raises(ToolError, match="Screen Recording"):  # before the question, not after it
            LOOK.classify_call(LOOK.validate({}))


def test_a_picture_is_made_small_enough():
    image = Image.open(io.BytesIO(base64.b64decode(for_model(_png()))))
    assert image.format == "JPEG" and image.size == (1568, 784)
    assert Image.open(io.BytesIO(base64.b64decode(for_model(_png((400, 300)))))).size == (400, 300)


class Seeing(FakeProvider):
    async def sees(self, model: str) -> bool:
        return True


def _look_script():
    look = Completion("", [ToolCall("c1", "screen_look", {})], "tool_use")
    again = Completion("", [ToolCall("c2", "screen_look", {"window": "Bank"})], "tool_use")
    return [look, again, Completion("Milk and eggs.")]


async def test_the_model_gets_the_picture_and_nothing_keeps_it(store, screen, monkeypatch):
    h = Harness(store, [])
    h.provider = Seeing(PROVIDER_BY_ID["ollama"], _look_script())
    h.router = h.orch.router = make_router(store, {"ollama": h.provider})
    monkeypatch.setattr(context, "_hub", SimpleNamespace(router=h.router), raising=False)
    await h.run("what's on my screen?")
    first, second = h.provider.seen[1], h.provider.seen[2]
    assert isinstance(first[-1]["picture"], Picture) and not first[-1]["picture"].to
    assert [bool(m.get("picture")) for m in second if m["role"] == "tool"] == [False, True]  # only the newest one
    data = first[-1]["picture"].data
    kept = json.dumps(store.get_messages(store.current_conversation(), 50))
    assert "screen_look" in kept and data[:60] not in kept and data[:60] not in json.dumps(h.events, default=str)
    assert not any(e["type"] == "approval.request" for e in h.events)  # it stayed on this computer


async def test_a_model_without_eyes_is_told_so(store, screen, monkeypatch):
    h = Harness(store, _look_script())
    monkeypatch.setattr(context, "_hub", SimpleNamespace(router=h.router), raising=False)
    await h.run("what's on my screen?")
    last = h.provider.seen[1][-1]
    assert "picture" not in last and "can't see" in last["content"]


async def test_a_picture_that_was_to_stay_here_never_goes_to_claude(store):
    claude = Seeing(CLAUDE, [Completion("I see it."), Completion("I don't."), Completion("I don't.")])
    claude.models = ["sonnet", "haiku"]
    router = make_router(store, {"claude": claude})
    store.replace_setting("models", {})
    store.update_settings({"privacy_mode": "hybrid", "routing": {"order": ["claude", *store.get_settings()["routing"]["order"]]}})
    await router.probe()
    assert router.away() == {"claude": "Claude"}
    for to in ({"claude"}, {"openai"}, set()):  # a yes for one service is none for another
        told = [{"role": "tool", "name": "screen_look", "tool_call_id": "1", "content": "{}", "picture": Picture("QUJD", frozenset(to))}]
        [e async for e in router.stream("s", told, [])]
        assert ("picture" in claude.seen[-1][0]) is (to == {"claude"})
    store.update_settings({"privacy_mode": "local"})
    assert router.away() == {}


async def test_how_a_picture_reaches_claude_and_ollama(stand_in):  # noqa: F811
    told = stand_in(_delta("A cat."), {"type": "result", "is_error": False, "usage": {}})
    messages = [{"role": "user", "content": "what is it?"},
                {"role": "tool", "name": "screen_look", "tool_call_id": "1", "content": "{}", "picture": Picture("QUJD")}]
    [e async for e in claude_code.ClaudeCodeProvider(CLAUDE).stream("haiku", "Be Jarvis.", messages, [])]
    image, text = json.loads((told / "given").read_text())["message"]["content"]
    assert image["source"] == {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}
    assert "what is it?" in text["text"] and "QUJD" not in text["text"]
    args = (told / "args").read_text().split("\n")
    assert args[args.index("--input-format") + 1] == "stream-json" and args[args.index("--tools") + 1] == ""
    for asked, reminded in ((messages[:1], True), (messages, False)):  # once it has seen the screen it has to answer
        assert ("on the user's screen" in claude_code._conversation(asked, "t", {"screen_look"})) is reminded
    assert "on the user's screen" not in claude_code._conversation(messages[:1], "t", {"ping_check"})
    assert [m.get("images") for m in ollama_native.to_wire("s", messages)] == [None, None, ["QUJD"]]


def test_reading_the_screen_asks_too(monkeypatch):
    for name in ("screen_ocr", "chrome_screenshot"):
        t = REGISTRY[name]
        assert t.taints and t.sensitive
        _route(monkeypatch, "Claude")
        tier, reason = t.classify_call(t.validate({}))
        assert tier == Tier.T2 and ("does not keep it" in reason) is (name != "screen_ocr")  # that text is part of the conversation
        _route(monkeypatch)
        assert t.classify_call(t.validate({}))[0] == Tier.T0
