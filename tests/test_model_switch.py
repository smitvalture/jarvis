"""Choosing models by use, recency and speed across providers, and switching by name or by leaning."""

from __future__ import annotations

import asyncio
import time

import pytest
from test_selection import Down, ScriptedCloud

from jarvis import fast_path
from jarvis.config import PROVIDER_BY_ID
from jarvis.gateway import Hub, validate_settings_patch
from jarvis.providers import Router, selector
from jarvis.providers.selector import Bench
from jarvis.store import Store
from jarvis.tools import REGISTRY, model_tools
from jarvis.tools.registry import ToolError

NOW = 1_800_000_000.0  # a fixed "today" so release dates rank the same on any day
DAY = 86400


def results():
    return [Bench("big-opus-5", True, True, 5200), Bench("small-flash-5", True, True, 700),
            Bench("big-coder-pro-5", True, True, 3000), Bench("talker-ultra-9", True, False, 500),
            Bench("slow-pro-5", True, True, 16000)]


def details():
    return {"big-opus-5": {"created": NOW - 30 * DAY, "context": 200_000},
            "small-flash-5": {"created": NOW - 400 * DAY, "context": 32_000},
            "big-coder-pro-5": {"created": NOW - 200 * DAY, "context": 128_000}}


# -- ranking --------------------------------------------------------------------------------------------

def test_each_use_gets_the_model_that_suits_it():
    picked = {use: model for use, (model, _score) in selector.picks(results(), "balanced", details(), NOW).items()}
    assert picked["reasoning"] == "big-opus-5" and picked["quick"] == "small-flash-5" and picked["code"] == "big-coder-pro-5"
    assert picked["agent"] == "big-opus-5" and picked["long"] == "big-opus-5"
    assert set(picked) == set(selector.USE_CASES)


def test_models_that_cannot_call_tools_or_are_too_slow_are_never_ranked():
    ranked = [m for _s, m in selector.ranking(results(), "agent", "balanced", details(), NOW)]
    assert "talker-ultra-9" not in ranked and "slow-pro-5" not in ranked and len(ranked) == 3


def test_the_leaning_changes_the_winner():
    def top(focus):
        return selector.ranking(results(), "agent", focus, details(), NOW)[0][1]

    assert top("fastest") == "small-flash-5" and top("smartest") == "big-opus-5" and top("latest") == "big-opus-5"
    older = {"big-opus-5": {"created": NOW - 700 * DAY}, "big-coder-pro-5": {"created": NOW - 650 * DAY},
             "small-flash-5": {"created": NOW - 5 * DAY}}  # the capable ones are nearly two years old
    assert selector.ranking(results(), "agent", "latest", older, NOW)[0][1] == "small-flash-5"


def test_release_dates_come_from_the_provider_or_the_model_id():
    assert selector.released("m", 1_700_000_000) == 1_700_000_000
    assert time.strftime("%Y-%m-%d", time.gmtime(selector.released("claude-x-20260514"))) == "2026-05-14"
    assert selector.released("llama-3.1-70b") is None and selector.released("model-20261399") is None
    assert selector.recency("m", NOW - 10 * DAY, NOW) == 1.0 and selector.recency("m", NOW - 800 * DAY, NOW) == 0.0
    assert selector.recency("no-date-here", None, NOW) == 0.3


def test_an_older_generation_is_recognised_by_name_when_there_are_no_dates():
    assert selector.generation("models/gemini-3.5-flash-lite") == ("gemini-flash-lite", 3.5)
    assert selector.generation("nvidia/nemotron-3.5-super-vl-120b-a12b")[1] == 3.5
    assert selector.generation("meta/llama-70b-instruct") == ("llama-70b-instruct", None)  # 70b is a size, not a generation
    assert selector.generation("claude-opus-4-5-20261101") == ("claude-opus", 4.5)
    listed = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.1-pro", "mistral-large-4"]
    assert selector.superseded(listed) == {"gemini-3.1-flash-lite"}
    same = [Bench("gemini-3.1-flash-lite", True, True, 400), Bench("gemini-3.5-flash-lite", True, True, 900)]
    assert selector.ranking(same, "agent", "latest")[0][1] == "gemini-3.5-flash-lite"
    # A newer generation that cannot call tools does not push the working one down.
    broken = [Bench("gemini-3.1-flash-lite", True, True, 400), Bench("gemini-3.5-flash-lite", True, False, 300)]
    assert selector.ranking(broken, "agent", "latest") == [(selector.score(broken[0], "agent", "latest"), "gemini-3.1-flash-lite")]


@pytest.mark.parametrize("text, simple, expected", [
    ("mute", True, "quick"), ("open notepad and type hello", False, "agent"),
    ("fix the bug in this python function", False, "code"), ("why is my disk full? explain", False, "reasoning"),
    ("look at this screenshot and tell me what is wrong", False, "vision"), ("x" * 13000, False, "long"),
])
def test_requests_are_sorted_into_uses(text, simple, expected):
    assert selector.use_case_for(text, simple) == expected


# -- routing ----------------------------------------------------------------------------------------------

@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


async def two_providers(store):
    """nvidia has a big general model and a big code model; groq has one small one. All pass the tool test."""
    clouds = {"nvidia": ScriptedCloud(PROVIDER_BY_ID["nvidia"], ["n/tool-ultra-500b", "n/tool-coder-ultra-400b"]),
              "groq": ScriptedCloud(PROVIDER_BY_ID["groq"], ["g/tool-flash-8b"])}
    router = Router(store.get_settings, factory=lambda spec, key: clouds.get(spec.id) or Down(spec),
                    key_lookup=lambda pid: "k" if pid in clouds else None)
    await router.probe()
    await router.wait_for_tests()
    await router.probe()
    return router


async def test_auto_mode_keeps_the_provider_order_and_picks_per_use(store):
    store.update_settings({"routing": {"order": ["groq", "nvidia"]}})
    router = await two_providers(store)
    assert router.candidates("smart", "agent")[0].provider == "groq"
    nvidia = {s.id: s for s in router.statuses()}["nvidia"]
    assert nvidia.picks["code"] == "n/tool-coder-ultra-400b" and nvidia.picks["reasoning"] == "n/tool-ultra-500b"
    assert nvidia.bench and "released" in nvidia.bench[0]


async def test_best_mode_puts_the_best_model_for_the_use_first_whatever_the_order(store):
    store.update_settings({"routing": {"order": ["groq", "nvidia"], "mode": "best"}})
    router = await two_providers(store)
    assert (router.candidates("smart", "reasoning")[0].provider, router.candidates("smart", "reasoning")[0].model) == (
        "nvidia", "n/tool-ultra-500b")
    assert router.candidates("smart", "code")[0].model == "n/tool-coder-ultra-400b"
    # Every other ready model still follows, so a request is answered if the first is down.
    assert {r.model for r in router.candidates("smart", "reasoning")} == {
        "n/tool-ultra-500b", "n/tool-coder-ultra-400b", "g/tool-flash-8b"}


async def test_a_model_asked_for_by_name_goes_first_and_respects_privacy(store):
    store.update_settings({"routing": {"pins": {"*": {"provider": "groq", "model": "g/tool-flash-8b"}}}})
    router = await two_providers(store)
    for use in selector.USE_CASES:
        assert router.candidates("smart", use)[0].model == "g/tool-flash-8b"
    store.update_settings({"routing": {"pins": {"code": {"provider": "nvidia", "model": "n/tool-ultra-500b"}}}})
    assert router.candidates("smart", "code")[0].model == "n/tool-ultra-500b"  # the use's own choice beats "*"
    assert router.candidates("smart", "agent")[0].model == "g/tool-flash-8b"
    store.update_settings({"privacy_mode": "local"})
    assert router.candidates("smart", "code") == []  # cloud is not allowed, pinned or not


async def test_new_models_are_noticed_on_the_next_check(store):
    cloud = ScriptedCloud(PROVIDER_BY_ID["nvidia"], ["n/tool-ultra-500b"])
    router = Router(store.get_settings, factory=lambda spec, key: cloud if spec.id == "nvidia" else Down(spec),
                    key_lookup=lambda pid: "k" if pid == "nvidia" else None)
    first = {s.id: s for s in await router.probe()}["nvidia"]
    assert first.new_models == []  # the first look has nothing to compare with
    await router.wait_for_tests()
    cloud.models = ["n/tool-ultra-500b", "n/tool-ultra-900b"]
    second = {s.id: s for s in await router.probe()}["nvidia"]
    assert second.new_models == ["n/tool-ultra-900b"]
    await router.wait_for_tests()
    assert {s.id: s for s in await router.probe()}["nvidia"].picks["agent"] == "n/tool-ultra-900b"  # re-tested, now chosen


def test_routing_settings_are_validated():
    ok = validate_settings_patch({"routing": {"mode": "best", "focus": "fastest",
                                              "pins": {"code": {"provider": "groq", "model": "x"}}}})
    assert ok["routing"]["mode"] == "best"
    for bad in ({"mode": "wild"}, {"focus": "cheapest"}, {"pins": {"cooking": {"provider": "groq", "model": "x"}}},
                {"pins": {"code": {"provider": "groq"}}}, {"pins": {"code": {"provider": "Bad Name", "model": "x"}}}):
        with pytest.raises(ValueError):
            validate_settings_patch({"routing": bad})


# -- switching by voice or text -----------------------------------------------------------------------------

@pytest.fixture
async def hub(store):
    clouds = {"nvidia": ScriptedCloud(PROVIDER_BY_ID["nvidia"], ["n/tool-ultra-500b", "n/tool-coder-ultra-400b", "n/text-only-900b"]),
              "groq": ScriptedCloud(PROVIDER_BY_ID["groq"], ["g/tool-flash-8b"])}
    router = Router(store.get_settings, factory=lambda spec, key: clouds.get(spec.id) or Down(spec),
                    key_lookup=lambda pid: "k" if pid in clouds else None)
    h = Hub("t" * 32, store=store, router=router)
    await router.probe()
    await router.wait_for_tests()
    await router.probe()
    return h


def call(name, **args):
    tool = REGISTRY[name]
    return tool.handler(tool.args_model(**args))


async def test_switch_to_a_leaning_and_back_to_automatic(hub):
    out = await call("model_switch", target="the fastest model")
    assert (out["mode"], out["focus"]) == ("best", "fastest") and "fastest" in out["switched"]
    assert out["in_use"]["agent"] is not None  # the scripted providers all answer instantly, so speed cannot rank them
    out = await call("model_switch", target="smartest")
    assert out["in_use"]["agent"]["model"] == "n/tool-ultra-500b"
    out = await call("model_switch", target="auto")
    assert (out["mode"], out["focus"], out["asked_for_by_name"]) == ("auto", "balanced", {})


async def test_switch_to_a_model_or_provider_by_name(hub):
    out = await call("model_switch", target="use the groq flash model")
    assert out["asked_for_by_name"] == {"*": {"provider": "groq", "model": "g/tool-flash-8b"}}
    assert all(v["model"] == "g/tool-flash-8b" for v in out["in_use"].values())
    out = await call("model_switch", target="nvidia coder", use_case="code")
    assert out["in_use"]["code"]["model"] == "n/tool-coder-ultra-400b" and out["in_use"]["agent"]["model"] == "g/tool-flash-8b"
    # Naming only the provider picks its most capable tool-capable model, never one that failed the tool test.
    out = await call("model_switch", target="nvidia")
    assert out["in_use"]["agent"]["model"] == "n/tool-ultra-500b"
    with pytest.raises(ToolError, match="No ready model matches"):
        await call("model_switch", target="text only")
    with pytest.raises(ToolError, match="No ready model matches"):
        await call("model_switch", target="claude opus")
    # A leaning clears the model asked for by name.
    assert (await call("model_switch", target="best"))["asked_for_by_name"] == {}


async def test_switching_to_a_cloud_model_is_refused_in_local_only_mode(hub):
    hub.store.update_settings({"privacy_mode": "local"})
    await hub.router.probe()
    with pytest.raises(ToolError):
        await call("model_switch", target="groq flash")


async def test_list_current_and_refresh(hub):
    listed = await call("model_list", use_case="code")
    assert listed["models"][0]["model"] == "n/tool-coder-ultra-400b" and listed["listed_but_not_tested"] == 0
    assert {m["model"] for m in listed["models"]} == {"n/tool-ultra-500b", "n/tool-coder-ultra-400b", "g/tool-flash-8b"}
    assert listed["models"][0]["tested"] and listed["models"][0]["latency_ms"] is not None
    fastest = await call("model_list", use_case="agent", focus="fastest")
    assert fastest["focus"] == "fastest"
    current = await call("model_current")
    assert current["summary"].startswith("Using ") and current["in_use"]["reasoning"]["model"] == "n/tool-ultra-500b"
    refreshed = await call("model_refresh")
    assert refreshed["tests_finished"] and {p["provider"] for p in refreshed["providers"]} == {"NVIDIA NIM", "Groq"}
    assert next(p for p in refreshed["providers"] if p["provider"] == "NVIDIA NIM")["handle_tools"] == 2


def test_spoken_requests_reach_the_switch_without_a_model_call():
    assert fast_path.match("switch to the fastest model").args == {"target": "fastest"}
    assert fast_path.match("use the claude opus model").args == {"target": "claude opus"}
    assert fast_path.match("go back to automatic").args == {"target": "auto"}
    assert fast_path.match("which model are you using").tool == "model_current"
    assert fast_path.match("check for new models").tool == "model_refresh"
    assert fast_path.match("switch to chrome") is None


def test_the_matcher_reads_names_as_people_say_them():
    assert model_tools._tokens("Claude-Opus 4.5") == ["claude", "opus", "4", "5"]
    assert asyncio.iscoroutinefunction(REGISTRY["model_switch"].handler) and REGISTRY["model_switch"].tier == 1
