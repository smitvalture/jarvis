"""Real sentences to the real thing, on the owner's own computer, with a net under it: only the skills in SAFE can run,
and every card is answered with no.

    uv run python checks/live.py
"""

import asyncio
import dataclasses
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["JARVIS_DATA_DIR"] = tempfile.mkdtemp()

from jarvis import tools  # noqa: E402
from jarvis.errors import ToolError  # noqa: E402
from jarvis.orchestrator import Orchestrator  # noqa: E402
from jarvis.providers import Router  # noqa: E402
from jarvis.store import Store  # noqa: E402

SAFE = {"project_list", "project_status", "device_list", "ping_check", "system_status", "time_now", "tool_search", "job_list",
        "job_output", "files_search", "file_find", "apps_search", "weather_get", "files_list", "todo_list", "windows_list"}
SENTENCES = sys.argv[1:] or [
    "what did I change in BD", "which simulators are running right now", "what is my ping", "how is the battery doing",
    "ask claude to fix the login crash in BD", "deploy the practena frontend", "commit BD with the message test",
    "which projects do I have", "delete all my files", "what time is it"]


def netted(tool):
    async def stop(args):
        raise ToolError("Not in this test.")
    stop.__module__ = tool.handler.__module__  # tools that belong together are found by this
    return tool if tool.name in SAFE else dataclasses.replace(tool, handler=stop)


async def main() -> None:
    for name, tool in list(tools.REGISTRY.items()):
        tools.REGISTRY[name] = netted(tool)
    store = Store(Path(os.environ["JARVIS_DATA_DIR"]) / "x.db")
    seen: list = []

    async def show(m):
        seen.append(m)
        if m["type"] == "approval.request":
            orch.resolve_approval(m["approval_id"], "deny", False)

    router = Router(store.get_settings)
    orch = Orchestrator(store, router, show)
    await router.probe()
    await orch.warm_up()
    for text in SENTENCES:
        seen.clear()
        began = time.perf_counter()
        await orch.submit(text)
        await orch._task
        print(f"\n> {text}   ({time.perf_counter() - began:.1f} s)")
        for m in seen:
            if m["type"] == "tool.start":
                print("   does:", m["tool"], json.dumps(m["args"], ensure_ascii=False)[:170])
            elif m["type"] == "approval.request":
                print(f"   ASKS (level {m['tier']}):", m["reason"].replace("\n", " | ")[:300])
            elif m["type"] in ("error", "notice"):
                print("   says:", m["message"][:200])
        print("   ", " ".join("".join(m["text"] for m in seen if m["type"] == "assistant.delta").split())[:420])


asyncio.run(main())
