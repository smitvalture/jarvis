"""Developer work by voice: projects, scripts, git, Claude Code, Cursor, simulators."""

from __future__ import annotations

import asyncio
import re
import urllib.request
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .. import host, work
from ..policy import Tier, is_sensitive_path
from . import context
from .codereview_tools import _STATUS, look
from .registry import Args, ToolError, tool

ProjectName = Field(..., min_length=1, max_length=120, description="Name of the project, exactly the words the user used for it")


def _projects() -> list[work.Project]:
    roots = [str(r) for r in (context.settings().get("work") or {}).get("roots") or []]
    return work.find_projects(roots or None)


def _project(said: str) -> work.Project:
    return work.pick_project(said, _projects())


class NoArgs(Args):
    pass


class ProjectArgs(Args):
    project: str = ProjectName


@tool("project_list", "Only when the user asks which projects there are: list the software projects on this computer.",
      NoArgs, Tier.T0, summary=lambda a: "List projects")
async def project_list(a: NoArgs) -> dict:
    found = await asyncio.to_thread(_projects)
    return {"projects": [{"name": p.name, "kind": p.kind} for p in found[:80]], "count": len(found)}


def _state(a: ProjectArgs) -> dict:
    p = _project(a.project)
    out = p.public()
    code, text, _ = look([*_STATUS, "--porcelain=v1", "-b"], p.path)
    if code == 0:
        lines = text.splitlines()
        head = lines[0].removeprefix("## ") if lines else ""
        ahead, behind = re.search(r"ahead (\d+)", head), re.search(r"behind (\d+)", head)
        out["git"] = {"branch": re.split(r"\.\.\.| ", head)[0], "changed_files": len(lines) - 1,
                      "files": [x[3:] for x in lines[1:16]], "to_push": int(ahead[1]) if ahead else 0,
                      "to_pull": int(behind[1]) if behind else 0}
        out["git"]["last_commit"] = look(["log", "-1", "--format=%s (%cr)"], p.path)[1].strip()
    out["running"] = [j.public() for j in work.JOBS.running() if j.project == p.name]
    return out


@tool("project_status", "Branch, changed files, last commit, scripts and running jobs of one of the user's projects.",
      ProjectArgs, Tier.T0, taints=True, summary=lambda a: f"Look at {a.project}")
async def project_status(a: ProjectArgs) -> dict:
    return await asyncio.to_thread(_state, a)


class OpenProjectArgs(ProjectArgs):
    where: Literal["cursor", "terminal", "folder"] = Field("cursor", description="Open it in the Cursor editor, a terminal or the file manager")
    file: str = Field("", max_length=300, description="Optional: a file inside the project to show in Cursor")
    line: int = Field(0, ge=0, le=1_000_000, description="Optional: the line in that file")


def _inside(project: work.Project, name: str) -> Path:
    path = (project.path / name).resolve()
    if not path.is_relative_to(project.path):
        raise ToolError("That file is outside of the project.")
    if is_sensitive_path(path):
        raise ToolError("That file holds keys or passwords and is off limits to Jarvis.")
    if not path.is_file():
        raise ToolError(f"{project.name} has no file {name}.")
    return path


def _open_project(a: OpenProjectArgs) -> dict:
    p = _project(a.project)
    if a.where == "folder":
        host.open_path(p.path)
    elif a.where == "terminal":
        if host.IS_MAC:
            work.run_quick(["open", "-a", "Terminal", str(p.path)])
        elif work.program("wt"):
            work.JOBS.open_window(["wt", "-d", str(p.path)])
        else:
            work.JOBS.open_window(["powershell", "-NoExit"], p.path)
    else:
        target = [str(p.path)]
        if a.file:
            path = _inside(p, a.file)
            target += ["-g", f"{path}:{a.line}" if a.line else str(path)]
        code, text = work.run_quick(["cursor", *target], timeout=40)
        if code:
            raise ToolError(f"Cursor didn't open: {text[:200]}")
    return {"opened": p.name, "in": a.where}


@tool("project_open", "Open one of the user's projects in Cursor (their code editor; 'open X and cursor' means in Cursor), a terminal or the file manager. "
      "Can show a file at a line.", OpenProjectArgs, Tier.T1, summary=lambda a: f"Open {a.project} in {a.where}")
async def project_open(a: OpenProjectArgs) -> dict:
    return await asyncio.to_thread(_open_project, a)


# -- scripts ----------------------------------------------------------------------------------------------------------

class ScriptArgs(ProjectArgs):
    script: str = Field(..., min_length=1, max_length=80, description="Script from that project's package.json, e.g. start, ios, android, test, lint")


def _classify_script(a: ScriptArgs) -> tuple[Tier, str]:
    p = _project(a.project)
    name = work.pick_script(a.script, p)
    risk = work.script_risk(name, p)
    line = f"{p.name}: {p.manager} run {name}\n{p.scripts[name]}"
    if risk == 3:
        return Tier.T3, f"This can reach a server, a store or other people, or remove things.\n{line}"
    return (Tier.T1, "") if risk == 1 else (Tier.T2, f"Runs a script of your project.\n{line}")


def _run_script(a: ScriptArgs) -> dict:
    p = _project(a.project)
    name = work.pick_script(a.script, p)
    for job in work.JOBS.running():
        if job.project == p.name and job.title == f"{name} in {p.name}":
            return {"already_running": True, **job.public()}
    job = work.JOBS.start(f"{name} in {p.name}", p.name, "script", [p.manager, "run", name], p.path)
    return {"started": True, **job.public(), "note": "It runs in the background. job_output shows what it prints."}


@tool("script_run", "Run a script of one of the user's projects in the background: start (dev server or Metro), ios, "
      "android, test, lint, build, deploy.", ScriptArgs, Tier.T2,
      classify=_classify_script, summary=lambda a: f"Run {a.script} in {a.project}")
async def script_run(a: ScriptArgs) -> dict:
    return await asyncio.to_thread(_run_script, a)


class JobArgs(Args):
    job: str = Field(..., min_length=1, max_length=8, description="Job number from job_list")


@tool("job_list", "What Jarvis is running in the user's projects: dev servers, tests, Claude Code tasks.",
      NoArgs, Tier.T0, summary=lambda a: "List running jobs")
async def job_list(a: NoArgs) -> dict:
    return {"jobs": [j.public() for j in work.JOBS.all()[-20:]]}


@tool("job_output", "The last lines a background job printed, or the answer of a Claude Code task.", JobArgs, Tier.T0,
      taints=True, summary=lambda a: f"Read job {a.job}")
async def job_output(a: JobArgs) -> dict:
    job = work.JOBS.get(a.job)
    return {**job.public(), "answer": job.result, "last_lines": list(job.lines)[-40:]}


@tool("job_stop", "Stop a job that Jarvis started, such as a dev server or a Claude Code task.", JobArgs, Tier.T1,
      summary=lambda a: f"Stop job {a.job}")
async def job_stop(a: JobArgs) -> dict:
    job = work.JOBS.get(a.job)
    await asyncio.to_thread(work.JOBS.stop, job)
    return {"stopped": job.title}


# -- git --------------------------------------------------------------------------------------------------------------

class GitActionArgs(ProjectArgs):
    action: Literal["commit", "pull", "push", "switch_branch", "new_branch", "stash", "stash_pop"]
    text: str = Field("", max_length=300, description="commit: the message. switch_branch and new_branch: the branch name")


_BRANCH = re.compile(r"^(?!-)(?!.*(\.\.|//|@\{))[\w][\w./-]{0,150}(?<![./])$")


def _git_plan(a: GitActionArgs) -> tuple[work.Project, list[list[str]]]:
    p = _project(a.project)
    if a.action == "commit":
        if not a.text:
            raise ToolError("A commit needs a message. Ask the user for one.")
        return p, [["git", "add", "-A"], ["git", "commit", "-m", a.text]]
    if a.action in ("switch_branch", "new_branch"):
        branch = re.sub(r"\s+", "-", a.text.strip())
        if not _BRANCH.match(branch):
            raise ToolError(f"\"{a.text}\" is not a branch name.")
        return p, [["git", "switch", *(["-c"] if a.action == "new_branch" else []), branch]]
    return p, {"pull": [["git", "pull", "--ff-only"]], "push": [["git", "push"]],
               "stash": [["git", "stash", "push", "-u"]], "stash_pop": [["git", "stash", "pop"]]}[a.action]


def _classify_git(a: GitActionArgs) -> tuple[Tier, str]:
    p, commands = _git_plan(a)
    lines = "\n".join(" ".join(c) for c in commands)
    detail = ""
    if a.action in ("commit", "push"):
        # every new file and the new name of a moved one, because each is checked for keys below
        ask = [*_STATUS, "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"] if a.action == "commit" else \
            ["log", "@{u}..", "--oneline", "-z"]
        code, text, err = look(ask, p.path)
        if code and a.action == "commit":
            raise ToolError(f"Git could not say what has changed in {p.name}: {err[:300]}")
        rows = [r for r in text.split("\0") if r]
        if a.action == "commit":
            if not rows:
                raise ToolError(f"There is nothing to commit in {p.name}.")
            keys = [r[3:] for r in rows if is_sensitive_path(p.path / r[3:])]
            if keys:
                raise ToolError(f"{', '.join(keys[:5])} can hold keys or passwords and would be committed. Tell the user to add "
                                "it to .gitignore or to commit by hand.")
        rows = [re.sub(r"[\x00-\x1f\x7f]", "?", r) for r in rows]  # a file name must not add lines to the question
        detail = "\n" + "\n".join(rows[:15]) + (f"\nand {len(rows) - 15} more" if len(rows) > 15 else "")
    if a.action == "push":
        branch = look(["branch", "--show-current"], p.path)[1].strip()
        return Tier.T3, f"Sends your commits of {p.name}, branch {branch}, to the server, where others can see them.\n{lines}{detail}"
    return Tier.T2, f"In {p.name}:\n{lines}{detail}"


def _git(a: GitActionArgs) -> dict:
    p, commands = _git_plan(a)
    out = ""
    for command in commands:
        code, out = work.run_quick(command, p.path, timeout=110)
        if code:
            raise ToolError(f"{' '.join(command[:2])} didn't work: {out[-600:]}")
    return {"done": a.action, "project": p.name, "output": out[-600:]}


@tool("git_action", "Git in one of the user's projects: commit changes, push them to the server, pull, switch or create a branch, stash. "
      "It never forces and never throws changes away.", GitActionArgs, Tier.T2, classify=_classify_git, sensitive=True,
      summary=lambda a: f"Git {a.action.replace('_', ' ')} in {a.project}")
async def git_action(a: GitActionArgs) -> dict:
    return await asyncio.to_thread(_git, a)


# -- Claude Code ------------------------------------------------------------------------------------------------------

class ClaudeArgs(ProjectArgs):
    task: str = Field(..., min_length=3, max_length=4000, description="The complete task or question, in the user's words, with every detail they gave")
    mode: Literal["look", "change"] = Field(..., description="change: fix, build, add, refactor or anything else that edits files. look: only explain, review or find something")
    follow_up: bool = Field(False, description="True when it continues the last Claude Code task in this project")


_LOOK = ["--permission-mode", "dontAsk", "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob"]
_CHANGE = ["--permission-mode", "acceptEdits", "--disallowedTools", "Bash(git push *)"]


def _classify_claude(a: ClaudeArgs) -> tuple[Tier, str]:
    p = _project(a.project)
    if work.program("claude") is None:
        raise ToolError("Claude Code is not installed on this computer.")
    may = "It may change files in this project." if a.mode == "change" else "It can only read."
    return (Tier.T3 if a.mode == "change" else Tier.T2), (
        f"Starts Claude Code in {p.name}. {may} It uses your Claude plan.\nTask: {a.task}")


def _claude(a: ClaudeArgs) -> dict:
    p = _project(a.project)
    for job in work.JOBS.running():
        if job.kind == "claude" and job.project == p.name:
            raise ToolError(f"Claude Code is already working in {p.name} (job {job.id}).")
    argv = ["claude", "-p", "--output-format", "stream-json", "--verbose", *(_CHANGE if a.mode == "change" else _LOOK)]
    if a.follow_up:
        argv.append("--continue")
    job = work.JOBS.start(f"Claude Code in {p.name}", p.name, "claude", argv, p.path, stdin=a.task, for_claude=True,
                          on_line=work.claude_line)
    return {"started": True, **job.public(), "note": "It works in the background; the user is told when it is done. Don't wait for it."}


@tool("claude_task", "Give a coding task or question to Claude Code (Claude CLI) in one of the user's projects: fix a "
      "bug, build a screen, explain or review code. Runs in the background.", ClaudeArgs, Tier.T3, classify=_classify_claude,
      sensitive=True, summary=lambda a: f"Claude Code in {a.project}: {a.task[:80]}")
async def claude_task(a: ClaudeArgs) -> dict:
    return await asyncio.to_thread(_claude, a)


# -- simulators and phones --------------------------------------------------------------------------------------------

def _devices() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if host.IS_MAC and work.program("xcrun"):
        import json

        code, text = work.run_quick(["xcrun", "simctl", "list", "devices", "available", "--json"], timeout=40)
        if code == 0:
            for runtime, devices in json.loads(text).get("devices", {}).items():
                system = runtime.rsplit(".", 1)[-1].replace("-", " ", 1).replace("-", ".")
                out += [{"name": d["name"], "system": system, "on": d["state"] == "Booted", "id": d["udid"], "type": "ios"}
                        for d in devices]
    if work.program("adb"):
        _, text = work.run_quick(["adb", "devices", "-l"])
        for row in text.splitlines():
            m = re.match(r"(\S+)\s+device\b(.*)", row)
            if m:
                model = re.search(r"model:(\S+)", m[2])
                out.append({"name": (model[1] if model else m[1]).replace("_", " "), "system": "Android", "on": True,
                            "id": m[1], "type": "android"})
    if work.program("emulator"):
        code, text = work.run_quick(["emulator", "-list-avds"])
        if code == 0:
            out += [{"name": row.strip(), "system": "Android", "on": False, "id": row.strip(), "type": "avd"}
                    for row in text.splitlines() if re.fullmatch(r"[\w.-]+", row.strip())]
    return out


@tool("device_list", "The iOS simulators, Android emulators and connected phones, and which of them are running.",
      NoArgs, Tier.T0, summary=lambda a: "List simulators and phones")
async def device_list(a: NoArgs) -> dict:
    found = await asyncio.to_thread(_devices)
    found.sort(key=lambda d: not d["on"])
    return {"devices": [{k: d[k] for k in ("name", "system", "on")} for d in found[:40]]}


class DeviceArgs(Args):
    name: str = Field(..., min_length=1, max_length=80, description="Simulator or emulator, e.g. 'iPhone 17 Pro' or 'Pixel'")


def _start_device(a: DeviceArgs) -> dict:
    ranked = sorted(((work._likeness(a.name, d["name"]), d["system"], i, d) for i, d in enumerate(_devices())),
                    key=lambda r: (r[0], r[1]), reverse=True)
    if not ranked or ranked[0][0] < 0.62:
        raise ToolError(f"There is no simulator like \"{a.name}\". device_list shows them.")
    d = ranked[0][3]
    if d["on"]:
        return {"already_on": d["name"]}
    if d["type"] == "ios":
        code, text = work.run_quick(["xcrun", "simctl", "boot", d["id"]], timeout=90)
        if code:
            raise ToolError(f"The simulator didn't start: {text[-300:]}")
        work.run_quick(["open", "-a", "Simulator"])
    else:
        work.JOBS.start(f"Emulator {d['name']}", "", "emulator", ["emulator", "-avd", d["id"]], Path.home())
    return {"started": d["name"], "system": d["system"]}


@tool("device_start", "Start an iOS simulator or Android emulator.", DeviceArgs, Tier.T1, summary=lambda a: f"Start {a.name}")
async def device_start(a: DeviceArgs) -> dict:
    return await asyncio.to_thread(_start_device, a)


class ReloadArgs(Args):
    port: int = Field(8081, ge=1024, le=65535, description="Metro's port; 8081 unless the user says another")


def _reload(a: ReloadArgs) -> dict:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{a.port}/status", timeout=3) as r:
            if b"packager-status:running" not in r.read(200):
                raise ToolError(f"What runs on port {a.port} isn't Metro.")
        with urllib.request.urlopen(f"http://127.0.0.1:{a.port}/reload", timeout=5):
            return {"reloaded": True}
    except OSError as exc:
        raise ToolError(f"Metro isn't answering on port {a.port}. Start the project first.") from exc


@tool("app_reload", "Reload the app on the simulator or phone while Metro is already running. To start Metro use script_run with start.", ReloadArgs, Tier.T1,
      summary=lambda a: "Reload the app")
async def app_reload(a: ReloadArgs) -> dict:
    return await asyncio.to_thread(_reload, a)


class PackageArgs(ProjectArgs):
    packages: list[str] = Field(..., min_length=1, max_length=10, description="npm package names, e.g. ['react-native-reanimated']")
    dev: bool = Field(False, description="Add as a development dependency")


_PACKAGE = re.compile(r"^(@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*(@[\w.-]+)?$")


def _package_argv(a: PackageArgs) -> tuple[work.Project, list[str]]:
    p = _project(a.project)
    bad = [n for n in a.packages if not _PACKAGE.match(n)]
    if bad:
        raise ToolError(f"\"{bad[0]}\" is not a package name.")
    if p.kind == "expo" and not a.dev:
        return p, ["npx", "expo", "install", *a.packages]  # picks the versions that fit the Expo SDK
    verb = "install" if p.manager == "npm" else "add"
    return p, [p.manager, verb, *(["--save-dev" if p.manager in ("npm", "pnpm") else "--dev"] if a.dev else []), *a.packages]


def _classify_package(a: PackageArgs) -> tuple[Tier, str]:
    p, argv = _package_argv(a)
    return Tier.T3, f"Downloads code from npm into {p.name}. Check the spelling: look-alike names can be harmful.\n{' '.join(argv)}"


def _add_package(a: PackageArgs) -> dict:
    p, argv = _package_argv(a)
    return {"started": True, **work.JOBS.start(f"Add {', '.join(a.packages)} to {p.name}", p.name, "script", argv, p.path).public()}


@tool("package_add", "Add or install a library (npm package) in one of the user's projects (uses expo install for Expo projects).", PackageArgs,
      Tier.T3, classify=_classify_package, sensitive=True, summary=lambda a: f"Add {', '.join(a.packages)} to {a.project}")
async def package_add(a: PackageArgs) -> dict:
    return await asyncio.to_thread(_add_package, a)
