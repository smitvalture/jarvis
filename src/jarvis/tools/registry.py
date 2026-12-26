"""Tool registry: every tool has a pydantic args model, a base tier and an async handler."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints

from ..errors import ToolError
from ..policy import Tier


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Verbatim = Annotated[str, StringConstraints(strip_whitespace=False)]  # typed, copied or saved: spaces and line ends count


Classifier = Callable[[Any], tuple[Tier, str]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[Args]
    tier: Tier
    handler: Callable[[Any], Awaitable[Any]]
    summary: Callable[[Any], str]
    taints: bool = False  # result is untrusted content (SEC-1)
    classify: Classifier | None = None  # argument-dependent tier/refusal
    sensitive: bool = False  # acts outside the machine or cannot be undone: always needs approval
    raw_schema: dict[str, Any] | None = None  # JSON Schema for tools defined elsewhere (MCP servers)

    def validate(self, raw: dict[str, Any]) -> Any:
        """Parse model-supplied arguments. Raises pydantic.ValidationError for native tools."""
        if self.raw_schema is not None:
            if not isinstance(raw, dict):
                raise ToolError("arguments must be a JSON object")
            return raw  # the owning server validates against its own schema
        return self.args_model.model_validate(raw)

    @staticmethod
    def dump(args: Any) -> dict[str, Any]:
        return args if isinstance(args, dict) else args.model_dump()

    def schema(self) -> dict[str, Any]:
        if self.raw_schema is not None:
            return {"name": self.name, "description": self.description, "parameters": self.raw_schema}
        params = self.args_model.model_json_schema()
        params.pop("title", None)
        for prop in params.get("properties", {}).values():
            prop.pop("title", None)
        return {"name": self.name, "description": self.description, "parameters": params}

    def classify_call(self, args: Any) -> tuple[Tier, str]:
        """May raise ToolError to refuse outright."""
        if self.classify:
            return self.classify(args)
        return self.tier, ""


REGISTRY: dict[str, Tool] = {}


def tool(
    name: str, description: str, args: type[Args], tier: Tier, *, summary: Callable[[Any], str],
    taints: bool = False, classify: Classifier | None = None, sensitive: bool = False,
    platforms: tuple[str, ...] | None = None,
) -> Callable[[Callable[[Any], Awaitable[Any]]], Callable[[Any], Awaitable[Any]]]:
    """`platforms` limits a tool to those `sys.platform` values; elsewhere it is not offered to the model."""
    def register(fn: Callable[[Any], Awaitable[Any]]) -> Callable[[Any], Awaitable[Any]]:
        if platforms is not None and sys.platform not in platforms:
            return fn
        if name in REGISTRY:
            raise RuntimeError(f"duplicate tool: {name}")
        REGISTRY[name] = Tool(name, description, args, tier, fn, summary, taints, classify, sensitive)
        return fn
    return register


_SCHEMA_CACHE: dict[str, tuple[Tool, dict[str, Any]]] = {}


def schema_of(t: Tool) -> dict[str, Any]:
    """A tool's JSON schema, built once: pydantic regenerates it on every call otherwise (~0.2 ms per tool)."""
    cached = _SCHEMA_CACHE.get(t.name)
    if cached is not None and cached[0] is t:
        return cached[1]
    built = t.schema()
    _SCHEMA_CACHE[t.name] = (t, built)
    return built


# Tools that are offered with nearly every request stand first, always in the same order: a model on this computer
# then remembers having read them and starts to answer much sooner.
ALWAYS_FIRST: set[str] = set()


def schemas(names: Any = None) -> list[dict[str, Any]]:
    """Schemas in a stable order. `names` limits them to those tools; None means every tool."""
    chosen = REGISTRY.values() if names is None else [REGISTRY[n] for n in names if n in REGISTRY]
    return [schema_of(t) for t in sorted(chosen, key=lambda t: (t.name not in ALWAYS_FIRST, t.name))]
