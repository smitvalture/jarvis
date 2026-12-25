"""Code Review Copilot: git diff analysis, blame, log, and change stats."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import Field

from .. import host, work
from ..policy import Tier
from .registry import Args, ToolError, tool

# Looking at a repository must not run what its own settings name: hooks, a file watcher, a signature or diff program,
# a filter, something that fetches missing files, or anything set up in a repository inside it (a submodule).
_LOOK = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "log.showSignature=false",
         "-c", "color.ui=false", "-c", "color.status=false", "-c", "color.diff=false")
_LOOK_ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}
_STATUS = ("status", "--ignore-submodules=dirty")
_DIFF = ("diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", "--submodule=short")


def look(args: Sequence[str], cwd: str | Path) -> tuple[int, str, str]:
    """Read-only git: exit code, output, errors. Every filter is off, so a large file (LFS) that git has to read again
    can be listed as changed although it isn't."""
    git = work.program("git")
    if git is None or git.lower().endswith((".cmd", ".bat")):  # cmd.exe would act on signs in the arguments
        raise ToolError("Git is not installed.")

    def run(*argv: str) -> tuple[int, bytes, bytes]:
        done = subprocess.run([git, *_LOOK, *argv], cwd=cwd, env={**work.child_env(), **_LOOK_ENV}, timeout=30,
                              stdin=subprocess.DEVNULL, capture_output=True, check=False, creationflags=host.NO_WINDOW)
        return done.returncode, done.stdout, done.stderr

    def filters(*off: str) -> set[bytes]:
        """The filter settings that name a program. The last one counts when a setting is there twice."""
        code, out, err = run(*off, "config", "-z", "--list")
        if code:
            raise ToolError(f"The settings of this repository can't be read: {err.decode('utf-8', 'replace')[:300]}")
        values = dict(entry.partition(b"\n")[::2] for entry in out.split(b"\0"))
        return {k for k, v in values.items() if v and k.startswith(b"filter.") and k.endswith((b".clean", b".smudge", b".process"))}

    try:
        names = {k.rpartition(b".")[0].decode("utf-8", "replace") for k in filters()}
        off = [x for name in sorted(names) for end in ("clean=", "smudge=", "process=", "required=false") for x in ("-c", f"{name}.{end}")]
        if names and filters(*off):  # a name that can't be passed on as it is, with "=" or broken letters
            raise ToolError("This repository has a filter that Jarvis can't switch off, so it does not look into it.")
        code, out, err = run(*off, *args)
        return code, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"git {args[0]} took too long.") from exc
    except OSError as exc:
        raise ToolError(f"Git could not be started: {exc.strerror}.") from exc


async def _git(args: Sequence[str], cwd: str) -> str:
    code, out, err = await asyncio.to_thread(look, args, cwd)
    if code != 0:
        raise ToolError(f"git {args[0]} failed: {err[:400]}")
    return out


def _resolve_cwd(directory: str) -> str:
    d = directory or os.getcwd()
    if not os.path.isdir(d):
        raise ToolError(f"Directory does not exist: {d}")
    return d


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------

class DiffArgs(Args):
    directory: str = Field("", max_length=500, description="Repo path (default: cwd)")
    staged: bool = Field(False, description="Show staged changes only")
    path: str = Field("", max_length=500, description="Limit diff to a specific file or directory")


@tool("codereview_diff", "Show git diff (working tree or staged) for a repository.",
      DiffArgs, Tier.T0, summary=lambda a: f"Git diff{'(staged)' if a.staged else ''}")
async def codereview_diff(a: DiffArgs) -> dict:
    cwd = _resolve_cwd(a.directory)
    cmd = [*_DIFF]
    if a.staged:
        cmd.append("--staged")
    if a.path:
        cmd += ["--", a.path]
    text = await _git(cmd, cwd)
    if not text.strip():
        return {"diff": "", "message": "No changes."}
    capped = text[:15000]
    return {"diff": capped, "truncated": len(text) > 15000}


# ---------------------------------------------------------------------------
# Log
# ---------------------------------------------------------------------------

class LogArgs(Args):
    directory: str = Field("", max_length=500, description="Repo path (default: cwd)")
    count: int = Field(15, ge=1, le=100, description="Number of commits")
    author: str = Field("", max_length=100, description="Filter by author")


@tool("codereview_log", "Show recent git commit log.",
      LogArgs, Tier.T0, summary=lambda a: f"Git log (last {a.count})")
async def codereview_log(a: LogArgs) -> dict:
    cwd = _resolve_cwd(a.directory)
    cmd = ["log", f"--oneline", f"-n{a.count}", "--format=%h %as %an | %s"]
    if a.author:
        cmd.append(f"--author={a.author}")
    text = await _git(cmd, cwd)
    lines = [l for l in text.strip().splitlines() if l.strip()]
    return {"commits": lines, "count": len(lines)}


# ---------------------------------------------------------------------------
# Blame
# ---------------------------------------------------------------------------

class BlameArgs(Args):
    file: str = Field(..., min_length=1, max_length=500, description="File path relative to repo root")
    directory: str = Field("", max_length=500, description="Repo path (default: cwd)")
    start_line: int = Field(0, ge=0, description="Start line (0 = from beginning)")
    end_line: int = Field(0, ge=0, description="End line (0 = to end)")


@tool("codereview_blame", "Run git blame on a file, optionally for a line range.",
      BlameArgs, Tier.T0, summary=lambda a: f"Blame: {a.file}")
async def codereview_blame(a: BlameArgs) -> dict:
    cwd = _resolve_cwd(a.directory)
    cmd = ["blame", "--no-textconv", "--porcelain"]
    if a.start_line and a.end_line:
        cmd += [f"-L{a.start_line},{a.end_line}"]
    elif a.start_line:
        cmd += [f"-L{a.start_line},+50"]
    cmd += ["--", a.file]
    text = await _git(cmd, cwd)
    return {"blame": text[:12000], "truncated": len(text) > 12000}


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

class StatsArgs(Args):
    directory: str = Field("", max_length=500, description="Repo path (default: cwd)")
    staged: bool = Field(False, description="Stats for staged changes only")
    ref: str = Field("", max_length=100, description="Compare against a ref (branch, tag, commit)")


@tool("codereview_stats", "Show file-level change statistics (git diff --stat).",
      StatsArgs, Tier.T0, summary=lambda a: "Git diff stats")
async def codereview_stats(a: StatsArgs) -> dict:
    cwd = _resolve_cwd(a.directory)
    cmd = [*_DIFF, "--stat"]
    if a.staged:
        cmd.append("--staged")
    if a.ref:
        cmd += ["--end-of-options", a.ref]
    cmd.append("--")
    text = await _git(cmd, cwd)
    return {"stats": text.strip() or "No changes.", "truncated": False}
