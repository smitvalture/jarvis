"""Provider selection, health probing, privacy enforcement, model auto-selection and fallback (FR-P4 … FR-P8)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from .. import secrets
from ..config import PROVIDER_BY_ID, ProviderSpec, all_specs
from . import selector
from .anthropic_native import AnthropicProvider
from .base import Completion, Message, Provider, ProviderError, StreamEvent, TextDelta, ToolSchema
from .claude_code import ClaudeCodeProvider
from .ollama_native import OllamaProvider
from .openai_compat import OpenAICompatProvider

log = logging.getLogger(__name__)

Role = Literal["smart", "fast"]

FIRST_EVENT_TIMEOUT_S = 25.0
FIRST_EVENT_TIMEOUT_LOCAL_S = 180.0
MAX_ALTERNATES = 3
_BLIND = "\n(But you can't see this picture: this model only reads text. Tell the user that, and don't guess what is on it.)"


@dataclass
class ProviderStatus:
    id: str
    label: str
    local: bool
    needs_key: bool
    has_key: bool
    key_help: str
    state: str = "unknown"  # ok | no_key | unreachable | error | no_model | blocked | testing | unknown
    detail: str = ""
    latency_ms: int | None = None
    models: list[str] = field(default_factory=list)
    model: str | None = None  # model used for demanding requests
    fast_model: str | None = None  # model used for short, simple requests
    auto: bool = False  # True when Jarvis chose the models from live tests
    alternates: list[str] = field(default_factory=list)  # other tested models, best first (fallbacks)
    bench: list[dict[str, Any]] = field(default_factory=list)
    bench_at: float | None = None  # unix seconds of the last model test
    picks: dict[str, str] = field(default_factory=dict)  # use case -> the model chosen for it
    pick_scores: dict[str, float] = field(default_factory=dict)  # use case -> that model's score (to compare providers)
    new_models: list[str] = field(default_factory=list)  # ids that appeared since the previous check

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Route:
    provider: str
    model: str


def _bench(row: dict[str, Any]) -> selector.Bench:
    """A saved test result as a Bench, ignoring fields added for display."""
    return selector.Bench(row["model"], bool(row["ok"]), bool(row["tool_ok"]), int(row["latency_ms"]), str(row.get("error", "")))


ProviderFactory = Callable[[ProviderSpec, str | None], Provider]
BenchStore = Callable[[dict[str, Any] | None], dict[str, Any]]  # call with a patch to save, None to load


def _default_factory(spec: ProviderSpec, key: str | None) -> Provider:
    if spec.id == "ollama":
        return OllamaProvider(spec, key)
    if spec.kind == "claude":
        return ClaudeCodeProvider(spec)
    return AnthropicProvider(spec, key) if spec.kind == "anthropic" else OpenAICompatProvider(spec, key)


# What Claude's small model wrote instead of an answer: "_call_placeholder" over and over, or a tool call as plain text.
_NO_ANSWER = re.compile(r'\s*(?:_\w*placeholder|<(?:invoke|function_call|tool_call|parameter)|name="\w+" args=|{"name": ?"\w+", ?"args")',
                        re.IGNORECASE)


def _repeats(text: str, times: int) -> bool:
    """Whether this is no answer: one of those, or it ends with the same few words this many times in a row."""
    return bool(_NO_ANSWER.match(text)) or any(
        text.endswith(piece * times) and any(c.isalpha() for c in piece) for piece in (text[-n:] for n in range(4, 81)))


class Router:
    def __init__(self, get_settings: Callable[[], dict[str, Any]], factory: ProviderFactory = _default_factory,
                 key_lookup: Callable[[str], str | None] = secrets.get_key,
                 bench_store: BenchStore | None = None) -> None:
        self._get_settings = get_settings
        self._factory = factory
        self._key_lookup = key_lookup
        self._clients: dict[str, tuple[str | None, Provider]] = {}
        self._status: dict[str, ProviderStatus] = {}
        self._bench_store = bench_store
        self._bench: dict[str, dict[str, Any]] = dict(bench_store(None)) if bench_store else {}
        self._bench_tasks: dict[str, asyncio.Task[None]] = {}
        self._details: dict[str, dict[str, dict[str, Any]]] = {}  # provider -> model -> {created, context}
        self._seen: dict[str, set[str]] = {}  # provider -> model ids at the previous check
        self.on_change: Callable[[], Awaitable[None]] | None = None

    # -- clients --------------------------------------------------------------------------------

    def _client(self, spec: ProviderSpec) -> Provider:
        key = self._key_lookup(spec.id) if spec.needs_key else None
        cached = self._clients.get(spec.id)
        if cached and cached[0] == key:
            return cached[1]
        client = self._factory(spec, key)
        self._clients[spec.id] = (key, client)
        return client

    async def aclose(self) -> None:
        for task in self._bench_tasks.values():
            task.cancel()
        for _, client in self._clients.values():
            try:
                await client.aclose()
            except Exception:
                log.debug("provider close failed", exc_info=True)

    # -- health ---------------------------------------------------------------------------------

    def specs(self) -> list[ProviderSpec]:
        """Built-in providers plus the user's custom endpoints."""
        return all_specs(self._get_settings())

    def spec(self, provider_id: str) -> ProviderSpec | None:
        return next((s for s in self.specs() if s.id == provider_id), None)

    def client(self, provider_id: str) -> Provider:
        return self._client(self.spec(provider_id) or PROVIDER_BY_ID[provider_id])

    def label(self, provider_id: str) -> str:
        spec = self.spec(provider_id)
        return spec.label if spec else provider_id

    def away(self) -> dict[str, str]:
        """Everyone outside this computer who may get the next request, id -> name. Empty when only models on it can answer."""
        specs = [self.spec(r.provider) for use_case in selector.USE_CASES for r in self.candidates(use_case=use_case)]
        return {s.id: s.label.removesuffix(" subscription") for s in specs if s and not s.local}

    @staticmethod
    async def _with_eyes(client: Any, spec: ProviderSpec, model: str, messages: list[Message]) -> list[Message]:
        """The messages as this model can take them: a picture only for one that sees, and outside this computer only
        to those the user agreed to."""
        pictures = [m["picture"] for m in messages if m.get("picture")]
        if not pictures or ((spec.local or all(spec.id in p.to for p in pictures)) and hasattr(client, "sees") and await client.sees(model)):
            return messages
        return [{**{k: v for k, v in m.items() if k != "picture"}, "content": m["content"] + _BLIND} if m.get("picture") else m
                for m in messages]

    def statuses(self) -> list[ProviderStatus]:
        return [self._status[p.id] for p in self.specs() if p.id in self._status]

    async def probe(self, retest: bool = False) -> list[ProviderStatus]:
        """Check every provider. `retest` discards saved model tests so they run again."""
        if retest:
            self._bench.clear()
        settings = self._get_settings()
        results = await asyncio.gather(*(self._probe_one(p, settings) for p in all_specs(settings)))
        self._status = {s.id: s for s in results}
        return results

    async def wait_for_tests(self) -> None:
        """Block until running model tests finish (used by tests and first-run flows)."""
        while self._bench_tasks:
            await asyncio.gather(*list(self._bench_tasks.values()), return_exceptions=True)

    async def _probe_one(self, spec: ProviderSpec, settings: dict[str, Any]) -> ProviderStatus:
        has_key = bool(self._key_lookup(spec.id)) if spec.needs_key else True
        st = ProviderStatus(spec.id, spec.label, spec.local, spec.needs_key, has_key, spec.key_help)
        if settings["privacy_mode"] == "local" and not spec.local:
            st.state, st.detail = "blocked", "Blocked by Local-only privacy mode."
            return st
        if spec.kind == "claude" and spec.id not in settings["routing"]["order"]:
            st.state, st.detail = "blocked", "Not chosen in Settings."
            return st
        if spec.needs_key and not has_key:
            st.state, st.detail = "no_key", "No API key."
            return st
        client = self._client(spec)
        started = time.perf_counter()
        try:
            st.models = await client.list_models()
        except ProviderError as exc:
            st.state = "unreachable" if exc.kind in ("unreachable", "timeout") else "error"
            st.detail = "Not running." if spec.local and st.state == "unreachable" else str(exc)
            return st
        except Exception as exc:  # noqa: BLE001 - a probe must never take the core down
            log.warning("probe of %s failed: %s", spec.id, type(exc).__name__)
            st.state, st.detail = "error", f"Probe failed ({type(exc).__name__})."
            return st
        st.latency_ms = int((time.perf_counter() - started) * 1000)
        self._details[spec.id] = dict(getattr(client, "details", None) or {})
        before = self._seen.get(spec.id)
        st.new_models = sorted(set(st.models) - before)[:20] if before is not None else []
        self._seen[spec.id] = set(st.models)
        focus = str((settings.get("routing") or {}).get("focus") or "balanced")

        pinned = settings["models"].get(spec.id)
        if pinned:
            st.model = st.fast_model = pinned  # an explicit choice in Settings always wins
            self._plain_picks(st)
        elif spec.kind == "claude":  # never tested with sample questions: they would count against the plan
            st.model, st.fast_model, *_ = st.models
            self._plain_picks(st)
            st.picks["quick"] = st.fast_model
        elif spec.local:
            loaded = await client.loaded_models() if isinstance(client, OpenAICompatProvider) else []
            loaded = [m for m in loaded if m in st.models] or loaded
            if loaded:
                st.model = loaded[0]  # already in memory: no waiting, and nothing new is loaded on the server
            elif len(st.models) == 1:
                st.model = st.models[0]
            st.fast_model = st.model
            self._plain_picks(st)
        else:
            self._auto_select(spec, client, st, focus)

        if st.model:
            st.state = "ok"
        elif st.state != "testing":
            st.state = "no_model"
            st.detail = st.detail or (
                "No model loaded — load one in LM Studio or choose one in Settings." if spec.id == "lmstudio"
                else f"{len(st.models)} models and none loaded — load one on that machine, or say “use the … model”."
                if spec.local and st.models else "Choose a model in Settings.")
        return st

    # -- automatic model selection ----------------------------------------------------------------

    def _plain_picks(self, st: ProviderStatus) -> None:
        """A provider with one model (a local runtime, or a model fixed in Settings) uses it for everything."""
        if not st.model:
            return
        info = self._details.get(st.id, {}).get(st.model)
        for use_case in selector.USE_CASES:
            st.picks[use_case] = st.model
            # No measured speed: assume a middling four seconds so tested cloud models can still be compared with it.
            st.pick_scores[use_case] = selector.score(selector.Bench(st.model, True, True, 4000), use_case,
                                                      "balanced", info)

    def model_details(self, provider_id: str) -> dict[str, dict[str, Any]]:
        return self._details.get(provider_id, {})

    def bench_results(self, provider_id: str) -> list[selector.Bench]:
        saved = self._bench.get(provider_id) or {}
        return [_bench(r) for r in saved.get("results", [])]

    def _auto_select(self, spec: ProviderSpec, client: Provider, st: ProviderStatus, focus: str = "balanced") -> None:
        st.auto = True
        sig = selector.signature(st.models)
        saved = self._bench.get(spec.id)
        fresh = bool(saved and saved.get("sig") == sig and time.time() - saved.get("at", 0) < selector.BENCH_TTL_S)
        if saved and saved.get("sig") == sig:
            results = [_bench(r) for r in saved.get("results", [])]
            # Copies: the rows are annotated for display below and must not change what is saved.
            st.bench = sorted((dict(r) for r in saved.get("results", [])), key=lambda r: (not r["tool_ok"], r["latency_ms"]))
            st.bench_at = saved.get("at")
            st.model, st.fast_model = selector.choose(results)
            details = self._details.get(spec.id, {})
            for use_case, (model, value) in selector.picks(results, focus, details).items():
                st.picks[use_case], st.pick_scores[use_case] = model, value
            for row in st.bench:  # shown in Settings and by model_list
                when = selector.released(row["model"], (details.get(row["model"]) or {}).get("created"))
                row["released"] = time.strftime("%Y-%m-%d", time.gmtime(when)) if when else None
                row["context"] = (details.get(row["model"]) or {}).get("context")
            st.alternates = [m for m in selector.ranked(results) if m not in (st.model, st.fast_model)][:MAX_ALTERNATES]
            if not st.model and fresh:
                st.detail = "None of this provider's models handled a tool call. Choose one manually in Settings."
        if fresh:
            return
        if spec.id not in self._bench_tasks:
            self._bench_tasks[spec.id] = asyncio.create_task(self._run_bench(spec, client, st.models, sig))
        if not st.model:  # nothing usable yet: say so; otherwise keep serving with the previous choice
            st.state = "testing"
            st.detail = f"Testing {len(selector.shortlist(st.models))} models for tool use and speed…"

    async def _run_bench(self, spec: ProviderSpec, client: Provider, models: list[str], sig: str) -> None:
        try:
            results = await selector.benchmark(client, models)
            entry = {"sig": sig, "at": time.time(), "results": [r.to_json() for r in results]}
            self._bench[spec.id] = entry
            if self._bench_store:
                await asyncio.to_thread(self._bench_store, {spec.id: entry})
            log.info("model test for %s: %d of %d handle tools", spec.id, sum(r.tool_ok for r in results), len(results))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("model test for %s failed", spec.id)
        finally:
            self._bench_tasks.pop(spec.id, None)
        if self.on_change:
            await self.on_change()

    # -- routing --------------------------------------------------------------------------------

    def candidates(self, role: Role = "smart", use_case: str | None = None) -> list[Route]:
        """Ordered routes permitted by privacy mode and routing mode. Enforced here, not in the UI.

        `use_case` (agent, quick, code, reasoning, vision, long) selects each provider's model for that kind of
        request. A model the user asked for by name (routing.pins) comes first; the usual routes follow, so a
        request still gets answered if that model is down.
        """
        settings = self._get_settings()
        routing = settings["routing"]
        mode = settings["privacy_mode"]  # local: local runtimes only · cloud: cloud only · hybrid: both
        use_case = use_case or ("quick" if role == "fast" else "agent")
        if routing["mode"] == "manual" and routing.get("manual_provider"):
            order = [routing["manual_provider"]]
        else:
            known = {s.id: s for s in all_specs(settings)}
            order = [p for p in routing["order"] if p in known]
            order += [pid for pid in known if pid not in order]
            if routing["mode"] == "best":
                # The provider whose model scores highest for this kind of request goes first; the saved order
                # only breaks ties.
                position = {pid: i for i, pid in enumerate(order)}
                order.sort(key=lambda pid: (-(self._status[pid].pick_scores.get(use_case, -1e9)
                                              if pid in self._status else -1e9), position[pid]))
        by_id = {s.id: s for s in all_specs(settings)}
        if routing["mode"] == "auto" and routing["order"][:1] == ["claude"]:
            # "My Claude subscription" in Settings: only a model on this computer may stand in, no other cloud service
            order = [p for p in order if p == "claude" or by_id[p].local]
        routes: list[Route] = []
        pins = routing.get("pins") or {}
        pin = pins.get(use_case) or pins.get("*")
        if pin and pin.get("provider") in by_id:
            spec, st = by_id[pin["provider"]], self._status.get(pin["provider"])
            allowed = not ((mode == "local" and not spec.local) or (mode == "cloud" and spec.local))
            if allowed and st and st.state == "ok":
                routes.append(Route(pin["provider"], pin["model"]))
        for pid in order:
            spec = by_id.get(pid)
            st = self._status.get(pid)
            if not spec or not st or st.state != "ok" or not st.model:
                continue
            if (mode == "local" and not spec.local) or (mode == "cloud" and spec.local):
                continue
            first = st.picks.get(use_case) or ((st.fast_model or st.model) if role == "fast" else st.model)
            if all(r.model != first or r.provider != pid for r in routes):
                routes.append(Route(pid, first))
            # The provider's other tested models are the next fallbacks before moving to another provider.
            for other in (st.model, st.fast_model, *st.alternates):
                if other and all(r.model != other or r.provider != pid for r in routes):
                    routes.append(Route(pid, other))
        return routes

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSchema], role: Role = "smart",
        use_case: str | None = None, few: list[ToolSchema] | None = None,
    ) -> AsyncIterator[Route | StreamEvent]:
        """Yield the chosen Route, then stream events. Falls back before any output is produced, and when an answer only
        repeats itself: then another Route comes, and what came after the one before it is void.
        `few` is a shorter list of tools for the models on this computer, which read slowly."""
        routes = self.candidates(role, use_case)
        if not routes:
            await self.probe()
            routes = self.candidates(role, use_case)
        if not routes:
            if any(s.state == "testing" for s in self._status.values()):
                raise ProviderError("Still testing which models work — try again in a few seconds.",
                                    retryable=False, kind="unreachable")
            mode = self._get_settings()["privacy_mode"]
            hint = (" Local-only mode is on and no local runtime has a model ready." if mode == "local"
                    else " Add an API key or start a local runtime in Settings.")
            raise ProviderError("No model provider is available." + hint, retryable=False, kind="unreachable")

        errors: list[str] = []
        stuck = False
        plan_failed = False  # a limit or a missing sign-in counts for all of Claude's models: go straight on
        for n, route in enumerate(routes, start=1):
            spec = self.spec(route.provider)
            if spec is None or (plan_failed and spec.kind == "claude"):
                continue
            client = self._client(spec)
            produced = False
            readable = await self._with_eyes(client, spec, route.model, messages)
            stream = client.stream(route.model, system, readable, few if few is not None and spec.local else tools)
            try:
                # A hosted model that sends nothing for this long has stalled: move on rather than hang the run.
                # Local models get much longer because they may still be loading into memory.
                wait = FIRST_EVENT_TIMEOUT_LOCAL_S if spec.local else FIRST_EVENT_TIMEOUT_S
                try:
                    first = await asyncio.wait_for(anext(stream), timeout=wait)
                except TimeoutError as exc:
                    raise ProviderError(f"{spec.label} did not respond within {wait:.0f} s.", retryable=True,
                                        kind="timeout") from exc
                except StopAsyncIteration:
                    errors.append(f"{route.provider}: empty response")
                    continue
                produced = True
                yield route
                said, event = "", first
                while event is not None:
                    said += event.text if isinstance(event, TextDelta) or not said else ""
                    if _repeats(said, 12 if n < len(routes) else 40):  # the last one may have been asked to repeat something
                        break
                    yield event
                    if isinstance(event, Completion):
                        return
                    event = await anext(stream, None)
                else:
                    return
                log.warning("%s/%s only repeated itself; trying next", route.provider, route.model)
                stuck, produced = True, False
                yield route  # takes the nonsense off the screen at once
            except ProviderError as exc:
                if produced or not exc.retryable:
                    raise
                log.warning("%s/%s failed (%s); trying next", route.provider, route.model, exc.kind)
                errors.append(str(exc))
                plan_failed = plan_failed or spec.kind == "claude"
                st = self._status.get(route.provider)
                if st and exc.kind in ("unreachable", "auth"):
                    st.state, st.detail = ("error" if exc.kind == "auth" else "unreachable"), str(exc)
            finally:
                if not produced:
                    aclose = getattr(stream, "aclose", None)
                    if aclose:
                        try:
                            await aclose()
                        except Exception:
                            log.debug("closing a stalled stream failed", exc_info=True)
        if stuck and not errors:
            raise ProviderError("The answer got stuck repeating itself, so I stopped it. Please ask again.", retryable=False)
        raise ProviderError("All providers failed. " + " ".join(dict.fromkeys(errors)), retryable=False,
                            kind="unreachable")


__all__ = ["ProviderStatus", "Role", "Route", "Router", "TextDelta"]
