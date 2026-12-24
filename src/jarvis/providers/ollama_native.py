"""Ollama through its own interface.

Its OpenAI-compatible one has no way to set the size of the context (Ollama then silently cuts a long request, and
the list of tools is long) or to switch off the thinking of models such as Qwen, which makes a short command take
many seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2 as httpx

from .. import host
from .base import Completion, Message, ProviderError, StreamEvent, TextDelta, ToolCall, ToolSchema
from .openai_compat import OpenAICompatProvider

log = logging.getLogger(__name__)

CONTEXT = 16_384
KEEP_ALIVE = "30m"


def _program() -> str | None:
    if host.IS_WINDOWS:
        places = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"]
    else:
        places = [Path("/Applications/Ollama.app/Contents/Resources/ollama"), Path("/opt/homebrew/bin/ollama"),
                  Path("/usr/local/bin/ollama")]
    return next((str(p) for p in places if p.is_file()), None)


class Server:
    """Starts Ollama when nobody else did, without a window, and stops it again with Jarvis."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._tried = 0.0

    def start(self) -> bool:
        if self._process and self._process.poll() is None:
            return True
        if time.monotonic() - self._tried < 60 and self._tried:  # don't try again and again
            return False
        self._tried = time.monotonic()
        program = _program()
        if program is None:
            return False
        env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_FLASH_ATTENTION": "1",
               "OLLAMA_NO_CLOUD": "1"}  # Ollama can also send requests to its own servers; this one never does
        try:
            self._process = subprocess.Popen([program, "serve"], env=env, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **host.child_kwargs())
        except OSError:
            log.warning("Ollama could not be started", exc_info=True)
            return False
        log.info("started Ollama")
        return True

    def stop(self) -> None:
        if self._process and self._process.poll() is None:
            host.kill_tree(self._process.pid)
        self._process = None


SERVER = Server()


_NOISE = frozenset({"title", "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                    "minItems", "maxItems", "pattern", "default", "additionalProperties", "format"})


def slim(schema: Any) -> Any:
    """A tool's parameters without what only a checker needs. Every value is checked by Jarvis afterwards anyway, and
    a third less to read is a third less to wait."""
    if isinstance(schema, list):
        return [slim(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    kinds = [x for x in schema.get("anyOf") or [] if x != {"type": "null"}]
    if len(kinds) == 1:  # "a number or nothing" is a number that isn't required
        schema = {**kinds[0], **{k: v for k, v in schema.items() if k != "anyOf"}}
    # A property may itself be called "title": only the words of the schema are dropped, never names of properties
    return {k: ({name: slim(p) for name, p in v.items()} if k == "properties" and isinstance(v, dict) else slim(v))
            for k, v in schema.items() if k not in _NOISE}


_CLOCK = re.compile(r"Local time ([^.]{5,80})\. ")


def to_wire(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    # The clock goes to the end. In the instructions it would change them every minute, and the model would have to
    # read everything again.
    clock = _CLOCK.search(system)
    if clock and messages and any(m["role"] == "user" for m in messages):
        system = _CLOCK.sub("", system)
        last = max(i for i, m in enumerate(messages) if m["role"] == "user")
        messages = [{**m, "content": f"{m['content']}\n\n(It is {clock[1]}.)"} if i == last else m for i, m in enumerate(messages)]
    wire: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "tool":
            wire.append({"role": "tool", "tool_name": m.get("name", ""), "content": m["content"]})
        else:
            item: dict[str, Any] = {"role": m["role"], "content": m.get("content") or ""}
            if m.get("tool_calls"):
                item["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["args"]}} for c in m["tool_calls"]]
            wire.append(item)
    return wire


class OllamaProvider(OpenAICompatProvider):
    @property
    def _root(self) -> str:
        return (self.spec.base_url or "").rstrip("/").removesuffix("/v1")

    async def list_models(self) -> list[str]:
        try:
            return await super().list_models()
        except ProviderError as exc:
            if exc.kind != "unreachable" or not await asyncio.to_thread(SERVER.start):
                raise
        for _ in range(20):
            await asyncio.sleep(0.5)
            try:
                return await super().list_models()
            except ProviderError as exc:
                last = exc
        raise last

    async def stream(self, model: str, system: str, messages: list[Message],
                     tools: list[ToolSchema]) -> AsyncIterator[StreamEvent]:
        body: dict[str, Any] = {"model": model, "messages": to_wire(system, messages), "stream": True, "think": False,
                                "keep_alive": KEEP_ALIVE, "options": {"num_ctx": CONTEXT, "temperature": 0.2}}
        if tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": slim(t["parameters"])}} for t in tools]
        text: list[str] = []
        calls: list[ToolCall] = []
        last: dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=3.0)) as http:
                for attempt in (1, 2):
                    async with http.stream("POST", f"{self._root}/api/chat", json=body) as answer:
                        if answer.status_code == 400 and attempt == 1:  # a model without thinking refuses the switch
                            await answer.aread()
                            body.pop("think", None)
                            continue
                        if answer.status_code != 200:
                            detail = (await answer.aread()).decode("utf-8", "replace")[:300]
                            raise ProviderError(f"Ollama: {detail}", retryable=answer.status_code != 400,
                                                kind="bad_request" if answer.status_code in (400, 404) else "server")
                        async for line in answer.aiter_lines():
                            if not line.strip():
                                continue
                            part = json.loads(line)
                            if part.get("error"):
                                raise ProviderError(f"Ollama: {str(part['error'])[:300]}", retryable=True, kind="server")
                            said = part.get("message") or {}
                            if said.get("content"):
                                text.append(said["content"])
                                yield TextDelta(said["content"])
                            for c in said.get("tool_calls") or []:
                                fn = c.get("function") or {}
                                args = fn.get("arguments")
                                if fn.get("name"):
                                    calls.append(ToolCall(f"call_{uuid.uuid4().hex[:10]}", fn["name"],
                                                          args if isinstance(args, dict) else {},
                                                          None if isinstance(args, dict) else "arguments must be a JSON object"))
                            if part.get("done"):
                                last = part
                    break
        except httpx.ConnectError as exc:
            raise ProviderError("Ollama is not reachable.", retryable=True, kind="unreachable") from exc
        except httpx.TimeoutException as exc:
            raise ProviderError("Ollama timed out.", retryable=True, kind="timeout") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("The connection to Ollama broke.", retryable=True, kind="unreachable") from exc
        log.debug("Ollama read %.1f s, wrote %.1f s", (last.get("prompt_eval_duration") or 0) / 1e9,
                  (last.get("eval_duration") or 0) / 1e9)
        stop = "tool_use" if calls else "max_tokens" if last.get("done_reason") == "length" else "end"
        yield Completion("".join(text), calls, stop, None, int(last.get("prompt_eval_count") or 0),
                         int(last.get("eval_count") or 0))
