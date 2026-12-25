"""Runbook executor: create, list, and run named operational playbooks.

A runbook is a saved sequence of diagnostic or remediation steps that Jarvis
can execute by name.  Each step is a tool call specification (tool name + args)
that runs in order, collecting results.  Useful for incident response,
deployment checklists, and recurring ops tasks.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from pydantic import Field

from ..config import DATA_DIR
from ..policy import Tier
from .registry import Args, ToolError, tool

log = logging.getLogger(__name__)

_RUNBOOKS_DIR = DATA_DIR / "runbooks"


def _dir() -> Path:
    _RUNBOOKS_DIR.mkdir(parents=True, exist_ok=True)
    return _RUNBOOKS_DIR


def _file(name: str) -> Path:
    """Always a file in the folder of the runbooks: the name comes from the model."""
    slug = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", name.lower().replace(" ", "-")).lstrip(".-")
    if not slug:
        raise ToolError("That name has no letters or digits.")
    return _dir() / f"{slug}.json"


def _load(name: str) -> dict[str, Any]:
    path = _file(name)
    if not path.exists():
        raise ToolError(f"Runbook '{name}' not found. Use runbook_list to see available runbooks.")
    return json.loads(path.read_text("utf-8"))


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------

class RunbookStep(Args):
    title: str = Field(..., min_length=1, max_length=200, description="Step title / what it does")
    tool_name: str = Field("", max_length=100, description="Tool to call (empty for manual step)")
    tool_args: dict[str, Any] = Field(default_factory=dict, description="Arguments for the tool")
    on_failure: str = Field("continue", description="'continue' or 'abort' on failure")


class RunbookCreateArgs(Args):
    name: str = Field(..., min_length=1, max_length=100, description="Runbook name")
    description: str = Field("", max_length=500, description="What this runbook does")
    tags: list[str] = Field(default_factory=list, description="Tags (e.g. incident, deploy, maintenance)")
    steps: list[RunbookStep] = Field(..., min_length=1, max_length=50, description="Ordered steps")


@tool("runbook_create", "Create a named operational runbook (playbook) with ordered steps.",
      RunbookCreateArgs, Tier.T0,
      summary=lambda a: f"Create runbook: {a.name}")
async def runbook_create(a: RunbookCreateArgs) -> dict:
    path = _file(a.name)
    slug = path.stem
    runbook: dict[str, Any] = {
        "name": a.name,
        "slug": slug,
        "description": a.description,
        "tags": a.tags,
        "steps": [{"title": s.title, "tool_name": s.tool_name,
                    "tool_args": s.tool_args, "on_failure": s.on_failure}
                   for s in a.steps],
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "last_run": None,
        "run_count": 0,
    }
    path.write_text(json.dumps(runbook, ensure_ascii=False, indent=2), "utf-8")
    return {"created": a.name, "slug": slug, "steps": len(a.steps)}


# ---------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------

class RunbookListArgs(Args):
    tag: str | None = Field(None, description="Filter by tag")


@tool("runbook_list", "List all saved runbooks.",
      RunbookListArgs, Tier.T0, summary=lambda a: "List runbooks")
async def runbook_list(a: RunbookListArgs) -> dict:
    runbooks = []
    for f in sorted(_dir().glob("*.json")):
        try:
            rb = json.loads(f.read_text("utf-8"))
            if a.tag and a.tag not in rb.get("tags", []):
                continue
            runbooks.append({
                "name": rb["name"],
                "slug": rb["slug"],
                "description": rb.get("description", ""),
                "tags": rb.get("tags", []),
                "steps": len(rb.get("steps", [])),
                "run_count": rb.get("run_count", 0),
                "last_run": rb.get("last_run"),
            })
        except Exception:
            continue
    return {"runbooks": runbooks, "count": len(runbooks)}


# ---------------------------------------------------------------------------
# Get
# ---------------------------------------------------------------------------

class RunbookGetArgs(Args):
    name: str = Field(..., description="Runbook name or slug")


@tool("runbook_get", "Show full details and steps of a runbook.",
      RunbookGetArgs, Tier.T0, summary=lambda a: f"Get runbook: {a.name}")
async def runbook_get(a: RunbookGetArgs) -> dict:
    return _load(a.name)


# ---------------------------------------------------------------------------
# Execute
# ---------------------------------------------------------------------------

class RunbookRunArgs(Args):
    name: str = Field(..., description="Runbook name or slug to execute")
    dry_run: bool = Field(False, description="If true, list steps without executing")


@tool("runbook_run", "Execute a saved runbook step by step, collecting results.",
      RunbookRunArgs, Tier.T2, sensitive=True,
      summary=lambda a: f"{'Dry-run' if a.dry_run else 'Run'} runbook: {a.name}")
async def runbook_run(a: RunbookRunArgs) -> dict:
    from . import context
    hub = context._hub  # type: ignore[attr-defined]
    rb = _load(a.name)

    if a.dry_run:
        return {
            "runbook": rb["name"],
            "mode": "dry_run",
            "steps": [{"step": i + 1, "title": s["title"], "tool": s.get("tool_name", ""),
                        "on_failure": s.get("on_failure", "continue")}
                       for i, s in enumerate(rb["steps"])],
        }

    from .registry import REGISTRY
    results: list[dict[str, Any]] = []
    for i, step in enumerate(rb["steps"]):
        entry: dict[str, Any] = {"step": i + 1, "title": step["title"]}
        tool_name = step.get("tool_name", "")
        if not tool_name:
            entry["status"] = "skipped"
            entry["reason"] = "manual step"
            results.append(entry)
            continue
        t = REGISTRY.get(tool_name)
        if not t:
            entry["status"] = "error"
            entry["error"] = f"Tool '{tool_name}' not found"
            results.append(entry)
            if step.get("on_failure") == "abort":
                break
            continue
        try:
            args = t.args_type(**step.get("tool_args", {}))
            result = await t.fn(args)
            entry["status"] = "ok"
            entry["result"] = result
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)[:200]
            if step.get("on_failure") == "abort":
                results.append(entry)
                break
        results.append(entry)

    rb["run_count"] = rb.get("run_count", 0) + 1
    rb["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _file(a.name).write_text(json.dumps(rb, ensure_ascii=False, indent=2), "utf-8")

    ok = sum(1 for r in results if r["status"] == "ok")
    return {"runbook": rb["name"], "executed": len(results), "succeeded": ok,
            "failed": len(results) - ok, "results": results}


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------

class RunbookDeleteArgs(Args):
    name: str = Field(..., description="Runbook name or slug to delete")


@tool("runbook_delete", "Delete a saved runbook.",
      RunbookDeleteArgs, Tier.T1, sensitive=True,
      summary=lambda a: f"Delete runbook: {a.name}")
async def runbook_delete(a: RunbookDeleteArgs) -> dict:
    path = _file(a.name)
    if not path.exists():
        raise ToolError(f"Runbook '{a.name}' not found.")
    path.unlink()
    return {"deleted": a.name}
