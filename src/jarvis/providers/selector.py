"""Automatic model selection for cloud providers.

Provider model lists cannot be trusted on their own: they include embedding, safety and retired models,
and many chat models reject tool calls. So each candidate is *probed* with a real one-tool request, and the
choice is made from what actually worked:

  smart — highest capability estimate among models that returned a correct tool call in reasonable time
  fast  — the most capable model whose measured latency is close to the fastest one

Capability is estimated from the model id (parameter count, tier words, version); the probe supplies the
ground truth for "works with tools" and "how fast".
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from dataclasses import asdict, dataclass
from typing import Any

from .base import Completion, Provider, ProviderError

PROBE_TIMEOUT_S = 20.0
PROBE_CONCURRENCY = 4
MAX_CANDIDATES = 16
BENCH_TTL_S = 24 * 3600
SLOW_MS = 6000  # above this a model is penalised for interactive use
TOO_SLOW_MS = 15000  # above this it is never auto-selected

_PROBE_SYSTEM = "You control a computer by calling tools. Call a tool when one fits the request."
_PROBE_USER = "Set the volume to 30 percent."
_PROBE_TOOL = {
    "name": "volume_set",
    "description": "Set the system output volume.",
    "parameters": {
        "type": "object",
        "properties": {"percent": {"type": "integer", "description": "Level from 0 to 100"}},
        "required": ["percent"],
    },
}

# Ids that are never general chat models, whatever the provider's list says.
_NOT_CHAT = re.compile(
    r"(?i)embed|rerank|retriev|whisper|tts|speech|audio|dall-?e|imagen|image-|-image|video|clip|moderat|guard|"
    r"safety|pii|parse|ocr|translate|detector|calibration|diffusion|realtime|transcri|starcoder|codestral-embed"
)

_TIER_WORDS: list[tuple[str, float]] = [
    (r"ultra|opus|fable|mythos", 3.0),
    (r"\bpro\b|large|\bmax\b|super|sonnet|\bplus\b|heavy", 2.0),
    (r"flash|lightning|turbo|\bfast\b|instant", -1.0),
    (r"nano|mini|bolt|\bxs\b|lite|small|haiku|tiny|\be\d+b\b", -2.0),
]


@dataclass
class Bench:
    model: str
    ok: bool
    tool_ok: bool
    latency_ms: int
    error: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def is_chat_candidate(model_id: str) -> bool:
    return not _NOT_CHAT.search(model_id)


def quality(model_id: str) -> float:
    """Capability estimate from the id alone. Higher is better; only the ordering matters."""
    name = model_id.lower().split("/")[-1]
    score = 0.0
    sizes = [float(n) * (1000 if unit == "t" else 1) for n, unit in re.findall(r"(?<![a-z\d.])(\d+(?:\.\d+)?)([bt])\b", name)]
    if sizes:
        score += 2.0 * math.log10(max(sizes))  # total parameters, in billions
    else:
        score += 3.0  # unknown size: assume a mid-sized hosted model
    words = re.sub(r"[-_.]", " ", name)
    for pattern, weight in _TIER_WORDS:
        if re.search(pattern, words) or re.search(pattern, name):
            score += weight
            break
    version = re.search(r"(?<![\d.])(\d{1,2})(?:[.-](\d{1,2}))?(?![\d.]*[bt]\b)", name)
    if version:  # newer generations of a family rank higher ("5-5" and "5.5" both read as 5.5)
        minor = int(version.group(2) or 0)
        number = int(version.group(1)) + (minor / 10 if minor < 10 else minor / 100)
        score += min(number, 10.0) * 0.2
    if "preview" in name or "beta" in name or "exp" in words.split():
        score -= 0.3
    return round(score, 3)


def shortlist(models: list[str], limit: int = MAX_CANDIDATES) -> list[str]:
    """Which models to spend a probe on: the most capable, plus the ones most likely to be fast."""
    chat = [m for m in models if is_chat_candidate(m)]
    if len(chat) <= limit:
        return chat
    ranked = sorted(chat, key=quality, reverse=True)
    top = ranked[: limit * 2 // 3]
    speedy = [m for m in chat if m not in top and re.search(_TIER_WORDS[2][0] + "|" + _TIER_WORDS[3][0], m.lower())]
    speedy.sort(key=quality, reverse=True)
    return top + speedy[: limit - len(top)]


def signature(models: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(models)).encode()).hexdigest()[:16]


async def probe(provider: Provider, model: str) -> Bench:
    """One real request: does the model answer, does it call the tool correctly, how long does it take."""
    started = time.perf_counter()

    async def run() -> bool:
        async for event in provider.stream(model, _PROBE_SYSTEM, [{"role": "user", "content": _PROBE_USER}],
                                           [_PROBE_TOOL]):
            if isinstance(event, Completion):
                return any(c.name == "volume_set" and not c.parse_error and c.args.get("percent") == 30
                           for c in event.tool_calls)
        return False

    try:
        tool_ok = await asyncio.wait_for(run(), timeout=PROBE_TIMEOUT_S)
        return Bench(model, True, tool_ok, int((time.perf_counter() - started) * 1000))
    except TimeoutError:
        return Bench(model, False, False, int(PROBE_TIMEOUT_S * 1000), "timed out")
    except ProviderError as exc:
        return Bench(model, False, False, int((time.perf_counter() - started) * 1000), exc.kind)
    except Exception as exc:  # noqa: BLE001 - a probe must never raise into the router
        return Bench(model, False, False, int((time.perf_counter() - started) * 1000), type(exc).__name__)


async def benchmark(provider: Provider, models: list[str]) -> list[Bench]:
    sem = asyncio.Semaphore(PROBE_CONCURRENCY)

    async def one(model: str) -> Bench:
        async with sem:
            first = await probe(provider, model)
            if not first.tool_ok:
                return first
            second = await probe(provider, model)  # a second sample steadies the latency figure
            if second.tool_ok:
                first.latency_ms = (first.latency_ms + second.latency_ms) // 2
            return first

    return list(await asyncio.gather(*(one(m) for m in shortlist(models))))


def ranked(results: list[Bench]) -> list[str]:
    """Every usable model, best first — the fallback order when the chosen model stalls."""
    usable = [b for b in results if b.tool_ok and b.latency_ms <= TOO_SLOW_MS]
    return [b.model for b in sorted(usable, key=lambda b: quality(b.model) - max(0, b.latency_ms - SLOW_MS) / 2000,
                                    reverse=True)]


def choose(results: list[Bench]) -> tuple[str | None, str | None]:
    """(smart, fast) from benchmark results; (None, None) when nothing handled tools."""
    usable = [b for b in results if b.tool_ok and b.latency_ms <= TOO_SLOW_MS]
    if not usable:
        return None, None

    def smart_score(b: Bench) -> float:
        return quality(b.model) - max(0, b.latency_ms - SLOW_MS) / 2000

    smart = max(usable, key=smart_score)
    quickest = min(b.latency_ms for b in usable)
    window = max(quickest * 2, 1500)
    fast = max((b for b in usable if b.latency_ms <= window), key=lambda b: (quality(b.model), -b.latency_ms))
    return smart.model, fast.model


# ---------------------------------------------------------------------------------------------
# Choosing by what the request is for
# ---------------------------------------------------------------------------------------------

USE_CASES = ("agent", "quick", "code", "reasoning", "vision", "long")
USE_CASE_LABEL = {"agent": "acting with tools", "quick": "short commands", "code": "writing and reviewing code",
                  "reasoning": "analysis and planning", "vision": "reading images and screens",
                  "long": "long documents"}
FOCUSES = ("balanced", "fastest", "smartest", "latest")

_DATE_IN_ID = re.compile(r"(?<!\d)(20[2-3]\d)[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])(?!\d)")
_FIT: dict[str, list[tuple[str, float]]] = {
    "code": [(r"coder|codex|\bcode\b|devstral|codestral|starcoder|deepseek", 3.0)],
    "reasoning": [(r"opus|fable|mythos|\bo[134]\b|reason|think|\br1\b|\bpro\b|ultra|deep", 1.5),
                  (r"nano|mini|flash|lite|haiku|instant|\b[1-8]b\b", -1.0)],
    "quick": [(r"flash|mini|nano|haiku|instant|lite|small|turbo|\bfast\b|\b[1-8]b\b", 1.5)],
    "vision": [(r"vision|\bvl\b|llava|pixtral|multimodal|gpt-?4o|gpt-?[5-9]|gemini|claude|\bvlm\b|qwen.*vl", 1.5)],
    "long": [(r"gemini|claude|\b1m\b|200k|128k|long", 1.0)],
    "agent": [],
}


def released(model_id: str, created: float | None = None) -> float | None:
    """When a model came out, as unix seconds: the provider's own date when it gives one, else a date in the id."""
    if created:
        return float(created)
    found = _DATE_IN_ID.search(model_id)
    if not found:
        return None
    year, month, day = (int(g) for g in found.groups())
    try:
        import datetime as _dt

        return _dt.datetime(year, month, day, tzinfo=_dt.timezone.utc).timestamp()
    except ValueError:
        return None


def recency(model_id: str, created: float | None = None, now: float | None = None) -> float:
    """0..1: 1 for a model out in the last two months, falling to 0 at two years. Unknown dates sit at 0.3."""
    when = released(model_id, created)
    if when is None:
        return 0.3
    age_days = max(0.0, ((now or time.time()) - when) / 86400)
    return round(max(0.0, min(1.0, 1 - (age_days - 60) / 670)), 3)


def fit(model_id: str, use_case: str, context: int | None = None) -> float:
    """How well a model's kind suits a use, from its name (and its context size for long documents)."""
    name = model_id.lower().split("/")[-1]
    bonus = 0.0
    for pattern, weight in _FIT.get(use_case, ()):
        if re.search(pattern, name):
            bonus += weight
    if use_case == "vision" and bonus == 0:
        bonus -= 1.0  # nothing says it can see
    if use_case == "long" and context:
        bonus += min(2.0, math.log10(max(context, 1000) / 8000))
    return bonus


def score(bench: Bench, use_case: str = "agent", focus: str = "balanced", details: dict[str, Any] | None = None,
          now: float | None = None) -> float:
    """One number per model for a use: capability, suitability and recency, minus what its slowness costs."""
    info = details or {}
    capability = quality(bench.model)
    seconds = bench.latency_ms / 1000
    if use_case == "quick":
        value = 0.5 * capability - 1.2 * seconds
    elif use_case == "reasoning":
        value = 1.3 * capability - max(0.0, seconds - 8) / 3
    else:
        value = capability - max(0.0, seconds - SLOW_MS / 1000) / 2
    fresh = recency(bench.model, info.get("created"), now)
    suited = fit(bench.model, use_case, info.get("context"))
    if focus == "fastest":  # speed decides; capability only separates models of similar speed
        return round(0.35 * capability + 0.5 * suited + 0.3 * fresh - 2.0 * seconds, 3)
    value += suited + 1.5 * fresh
    if focus == "smartest":
        value += 0.6 * capability
    elif focus == "latest":
        value += 6.0 * fresh  # enough for a new model to beat an older one a tier above it
    return round(value, 3)


_GENERATION = re.compile(r"(?<![a-z\d.])(\d{1,2})(?:[.-](\d{1,2}))?(?![\d.]*[bkmt]\b)(?!\d)")


def generation(model_id: str) -> tuple[str, float | None]:
    """('gemini-flash-lite', 3.5) for 'models/gemini-3.5-flash-lite': the family, and which generation of it."""
    name = model_id.lower().split("/")[-1]
    name = _DATE_IN_ID.sub("", name)
    found = _GENERATION.search(name)
    if not found:
        return name, None
    minor = int(found.group(2) or 0)
    number = int(found.group(1)) + (minor / 10 if minor < 10 else minor / 100)
    family = re.sub(r"[-_.]{2,}", "-", name[:found.start()] + name[found.end():]).strip("-_.")
    return family, number


def superseded(models: list[str]) -> set[str]:
    """Models with a newer generation of the same family in the list (gemini-3.1-flash when 3.5-flash is there)."""
    newest: dict[str, float] = {}
    parsed = {m: generation(m) for m in models}
    for family, number in parsed.values():
        if number is not None:
            newest[family] = max(newest.get(family, 0.0), number)
    return {m for m, (family, number) in parsed.items() if number is not None and number < newest[family]}


def ranking(results: list[Bench], use_case: str = "agent", focus: str = "balanced",
            details: dict[str, dict[str, Any]] | None = None, now: float | None = None) -> list[tuple[float, str]]:
    """Models that handled a tool call in reasonable time, best first for this use."""
    usable = [b for b in results if b.tool_ok and b.latency_ms <= TOO_SLOW_MS]
    # Many providers give no release dates, so an older generation is also recognised by its name. Only working
    # models count: a newer one that cannot call tools does not make the older one worse.
    old = superseded([b.model for b in usable])
    penalty = 4.0 if focus == "latest" else 0.75
    scored = [(round(score(b, use_case, focus, (details or {}).get(b.model), now) - (penalty if b.model in old else 0), 3),
               b.model) for b in usable]
    return sorted(scored, key=lambda pair: (-pair[0], pair[1]))


def picks(results: list[Bench], focus: str = "balanced", details: dict[str, dict[str, Any]] | None = None,
          now: float | None = None) -> dict[str, tuple[str, float]]:
    """use case -> (model, score) for one provider."""
    out: dict[str, tuple[str, float]] = {}
    for use_case in USE_CASES:
        ranked = ranking(results, use_case, focus, details, now)
        if ranked:
            out[use_case] = (ranked[0][1], ranked[0][0])
    return out


_CODE = re.compile(r"(?i)\b(code|function|class|bug|debug|refactor|compile|stack ?trace|exception|regex|sql|script|"
                   r"python|javascript|typescript|rust|java|c\+\+|unit tests?|pull request|commit|diff|repo)\b")
_REASON = re.compile(r"(?i)\b(why|explain|analy[sz]e|compare|plan|strategy|trade-?offs?|evaluate|assess|research|"
                     r"prove|derive|reason|pros and cons|step by step|figure out|investigate|decide)\b")
_VISION = re.compile(r"(?i)\b(screenshot|screen|image|picture|photo|diagram|chart|what do you see|look at)\b")


def use_case_for(text: str, simple: bool = False) -> str:
    """Which kind of model a request wants. Order matters: code beats reasoning beats the rest."""
    if len(text) > 12000:
        return "long"
    if _CODE.search(text):
        return "code"
    if _VISION.search(text):
        return "vision"
    if _REASON.search(text):
        return "reasoning"
    return "quick" if simple else "agent"
