"""The owner's projects, and the programs Jarvis started in them.

Nothing here asks for approval; the tools in tools/work_tools.py do that. A project is only ever one that was found
in the owner's own folders, and a script only one that is written in that project's package.json.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from . import host
from .errors import ToolError
from .policy import _same, canonical

DEFAULT_ROOTS = ("~/Developer", "~/Projects", "~/projects", "~/code", "~/dev", "~/source/repos")
_SKIP = {"node_modules", "ios", "android", "build", "dist", "pods", "vendor", "deriveddata", "venv", "coverage"}
MAX_DEPTH = 3
OUTPUT_LINES = 400


@dataclass(frozen=True)
class Project:
    name: str  # as people say it: the folder, with its parent when several folders have the same name
    path: Path
    kind: str  # expo | react-native | next | node | git
    scripts: dict[str, str]
    manager: str  # yarn | pnpm | bun | npm

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "path": str(self.path), "kind": self.kind, "scripts": sorted(self.scripts)}


def _read_package(folder: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((folder / "package.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _kind(package: dict[str, Any] | None) -> str:
    if package is None:
        return "git"
    deps: dict[str, Any] = {}
    for key in ("dependencies", "devDependencies"):
        if isinstance(package.get(key), dict):
            deps.update(package[key])
    for name, kind in (("expo", "expo"), ("react-native", "react-native"), ("next", "next")):
        if name in deps:
            return kind
    return "node"


def _manager(folder: Path, top: Path) -> str:
    here = folder
    while True:
        for lock, manager in (("yarn.lock", "yarn"), ("pnpm-lock.yaml", "pnpm"), ("bun.lock", "bun"),
                              ("bun.lockb", "bun"), ("package-lock.json", "npm")):
            if (here / lock).exists():
                return manager
        if here == top or here.parent == here:
            return "npm"
        here = here.parent


def project_folder(path: Path, roots: list[str] | None = None) -> Path | None:
    """The folder that makes `path` part of a project, whether it exists yet or not: what lies there can be a script,
    or something a script of the project runs. None when it is an ordinary place."""
    if path.name.casefold() in ("package.json", ".git"):
        return path.parent
    tops = [canonical(r) for r in roots or DEFAULT_ROOTS]
    if any(_same(path, p) for top in tops for p in (top, *top.parents)):
        return path  # a new folder there is searched for projects from now on
    for folder in path.parents:
        if (folder / "package.json").exists() or (folder / ".git").exists() or any(_same(folder, top) for top in tops):
            return folder
    return None


def find_projects(roots: list[str] | None = None) -> list[Project]:
    found: dict[str, tuple[Path, Path, dict[str, Any] | None]] = {}

    def look(folder: Path, top: Path, depth: int) -> None:
        package = _read_package(folder)
        if folder != top and (package is not None or (folder / ".git").exists()):
            found.setdefault(os.path.normcase(str(folder)), (folder, top, package))
        if depth >= MAX_DEPTH:
            return
        try:
            children = sorted(folder.iterdir())
        except OSError:
            return
        for child in children:
            if not child.name.startswith(".") and child.name.lower() not in _SKIP and not child.is_symlink() and child.is_dir():
                look(child, top, depth + 1)

    for raw in roots or DEFAULT_ROOTS:
        top = Path(os.path.expanduser(raw))
        if top.is_dir():
            top = top.resolve()
            look(top, top, 0)
    count: dict[str, int] = {}
    for folder, _, _ in found.values():
        count[folder.name.lower()] = count.get(folder.name.lower(), 0) + 1
    out = []
    for folder, top, package in found.values():
        double = count[folder.name.lower()] > 1 or folder.name.lower() in {"frontend", "backend", "app", "mobile", "web", "server"}
        name = f"{folder.parent.name}/{folder.name}" if double and folder.parent != top else folder.name
        scripts = (package or {}).get("scripts")
        scripts = {str(k): str(v) for k, v in scripts.items()} if isinstance(scripts, dict) else {}
        out.append(Project(name, folder, _kind(package), scripts, _manager(folder, top)))
    return sorted(out, key=lambda p: p.name.lower())


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _likeness(said: str, name: str) -> float:
    a, b = _plain(said), _plain(name)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    words = {_plain(w) for w in re.split(r"[^A-Za-z0-9]+|(?<=[a-z])(?=[A-Z])", said) if _plain(w)}
    if words and all(w in b for w in words):  # "beedee admin" for beedee-admin-panel
        return 0.8 + 0.15 * min(1.0, sum(map(len, words)) / len(b))
    return SequenceMatcher(None, a, b).ratio()


_names: tuple[float, list[str]] = (0.0, [])
NAMES_LAST_S = 600.0


def known_names() -> list[str]:
    """The names of the owner's projects. Looked up at most every ten minutes, so it costs nothing to ask."""
    global _names
    from .tools import context

    if not _names[0] or time.monotonic() - _names[0] > NAMES_LAST_S:
        roots = [str(r) for r in (context.settings().get("work") or {}).get("roots") or []]
        try:
            _names = (time.monotonic(), [p.name for p in find_projects(roots or None)])
        except OSError:
            _names = (time.monotonic(), _names[1])
    return _names[1]


_LETTERS = {"a": "ay", "b": "bee", "c": "see", "d": "dee", "e": "ee", "g": "gee", "j": "jay", "k": "kay", "p": "pee", "q": "cue",
            "r": "are", "t": "tee", "u": "you", "v": "vee", "y": "why"}


def spelled(said: str) -> str:
    """Whisper writes "BeeDee" as "BD": short names in capitals, letter by letter the way they sound."""
    return re.sub(r"\b[A-Z]{2,4}\b", lambda m: "".join(_LETTERS.get(c.lower(), c.lower()) for c in m[0]), said)


def pick_project(said: str, projects: list[Project]) -> Project:
    """The project that was meant. Speech recognition spells names its own way, so close is good enough, unless two
    are equally close: then it asks instead of guessing."""
    said = re.sub(r"(?i)\b(the|my|project|repo|repository|app)\b", " ", said).strip() or said
    ways = {said, spelled(said)}
    ranked = sorted(((max(_likeness(w, n) for w in ways for n in (p.name, p.path.name)), p) for p in projects),
                    key=lambda pair: -pair[0])
    if not ranked or ranked[0][0] < 0.62:
        names = ", ".join(p.name for _, p in ranked[:6])
        raise ToolError(f"There is no project like \"{said}\"." + (f" The closest are: {names}." if names else
                        " No projects were found; set the folders under work.roots in the settings."))
    best, project = ranked[0]
    ties = [p.name for s, p in ranked if best - s < 0.04]
    if best < 1.0 and len(ties) > 1:
        raise ToolError(f"Which one is meant: {', '.join(ties[:6])}? Ask the user.")
    return project


_SAID = {"metro": ("start",), "server": ("dev", "start"), "dev server": ("dev", "start"), "tests": ("test",), "iphone": ("ios",),
         "run": ("dev", "start"), "start": ("dev",), "dev": ("start",), "type check": ("typecheck", "tsc")}


def pick_script(said: str, project: Project) -> str:
    if not project.scripts:
        raise ToolError(f"{project.name} has no scripts in its package.json.")
    if said in project.scripts:
        return said
    for other in _SAID.get(said.lower().strip(), ()):
        if other in project.scripts:
            return other
    ranked = sorted(((_likeness(said, s), s) for s in project.scripts), reverse=True)
    if ranked[0][0] >= 0.85 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.04):
        return ranked[0][1]
    raise ToolError(f"{project.name} has no script \"{said}\". It has: {', '.join(sorted(project.scripts))}.")


_EVERYDAY = re.compile(r"^(start|dev|web|ios|android|test|lint|typecheck|type-check|tsc|check|format:check|storybook)(:(dev|local|watch|check|ios|android|web))*$")
_FAR_REACHING = re.compile(
    r"(?i)deploy|release|publish|\bprod|production|submit|upload|\bpush\b|\breset|\bclean|purge|\bdrop\b|\bseed|migrat|"
    r"\bdelete|\bremove|\brm\b|rimraf|del-cli|eas\s+(build|update|submit)|vercel|netlify|firebase|wrangler|fastlane|\baws\b|"
    r"gcloud|heroku|railway|\bssh\b|\bscp\b|rsync|npm\s+version|--force|sudo|\bcurl\b|\bwget\b")


def script_risk(name: str, project: Project) -> int:
    """1: everyday (start, test, lint). 2: anything else. 3: reaches a server, a store or other people, or removes things.

    What a script calls counts too: "ship" that runs "npm run deploy:prod" is a deploy.
    """
    seen: set[str] = set()

    def text(script: str) -> str:
        if script in seen or script not in project.scripts:
            return ""
        seen.add(script)
        body = project.scripts[script]
        parts = [script, body]
        # npm runs prestart before start by itself
        parts += [text(f"pre{script}"), text(f"post{script}")]
        parts += [text(m) for m in re.findall(r"(?:npm run|yarn run|yarn|pnpm run|pnpm|bun run)\s+([\w:.-]+)", body)]
        return "\n".join(parts)

    if _FAR_REACHING.search(text(name)):
        return 3
    return 1 if _EVERYDAY.match(name) else 2


# -- programs ---------------------------------------------------------------------------------------------------------

def _extra_paths() -> list[str]:
    home = Path.home()
    if host.IS_WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData/Local")))
        paths = [local / "Programs/cursor/resources/app/bin", home / ".local/bin", local / "Android/Sdk/platform-tools",
                 local / "Android/Sdk/emulator", Path(os.environ.get("APPDATA", "")) / "npm"]
    else:  # a program started from the Dock doesn't get the PATH of the terminal
        paths = [home / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
                 home / "Library/Android/sdk/platform-tools", home / "Library/Android/sdk/emulator",
                 Path("/Applications/Cursor.app/Contents/Resources/app/bin")]
    return [str(p) for p in paths if p.is_dir()]


def program(name: str) -> str | None:
    return shutil.which(name, path=os.pathsep.join([os.environ.get("PATH", ""), *_extra_paths()]))


def child_env(*, for_claude: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([env.get("PATH", ""), *_extra_paths()])
    venv = env.pop("VIRTUAL_ENV", None)  # Jarvis's own Python has no business in the owner's projects
    if venv:
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if not p.startswith(venv))
    env.pop("PYTHONHOME", None)
    if for_claude:
        # Claude Code uses the owner's own sign-in, never an API key that happens to be set: that would cost money.
        for key in list(env):
            if key.startswith("ANTHROPIC_") or key in {"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"}:
                env.pop(key)
    return env


def _argv(argv: list[str]) -> list[str]:
    exe = program(argv[0])
    if exe is None:
        raise ToolError(f"{argv[0]} is not installed on this computer.")
    # Windows hands a .cmd file to cmd.exe, which would act on these signs instead of passing them on
    if exe.lower().endswith((".cmd", ".bat")) and any(c in a for a in argv[1:] for c in '&|<>^%"!\r\n'):
        raise ToolError(f"{argv[0]} can't be given that text.")
    return [exe, *argv[1:]]


def run_quick(argv: list[str], cwd: Path | None = None, timeout: float = 20.0) -> tuple[int, str]:
    """Run something short and return its exit code and output. Never through a shell."""
    full = _argv(argv)
    try:
        done = subprocess.run(full, cwd=str(cwd) if cwd else None, env=child_env(), timeout=timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              creationflags=host.NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{argv[0]} took longer than {timeout:.0f} seconds.") from exc
    except OSError as exc:
        raise ToolError(f"{argv[0]} could not be started: {exc.strerror}.") from exc
    return done.returncode, done.stdout.decode("utf-8", errors="replace").strip()


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


@dataclass
class Job:
    id: str
    title: str
    project: str
    kind: str  # script | claude | emulator
    process: subprocess.Popen[bytes]
    started: float = field(default_factory=time.time)
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=OUTPUT_LINES))
    state: str = "running"  # running | done | failed | stopped
    result: str = ""  # what Claude answered
    ended: float = 0.0

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "project": self.project, "state": self.state,
                "minutes": round(((self.ended or time.time()) - self.started) / 60, 1)}


class Jobs:
    """What Jarvis itself started. It can only stop these, never a program the owner started."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._count = 0
        self._lock = threading.Lock()
        self.on_end: Callable[[Job], None] | None = None

    def start(self, title: str, project: str, kind: str, argv: list[str], cwd: Path, *, stdin: str | None = None,
              for_claude: bool = False, on_line: Callable[[Job, str], None] | None = None) -> Job:
        full = _argv(argv)
        try:
            process = subprocess.Popen(full, cwd=str(cwd), env=child_env(for_claude=for_claude),
                                       stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **host.child_kwargs())
        except OSError as exc:
            raise ToolError(f"{title} could not be started: {exc.strerror}.") from exc
        with self._lock:
            self._count += 1
            job = Job(str(self._count), title, project, kind, process)
            self._jobs[job.id] = job
        threading.Thread(target=self._follow, args=(job, stdin, on_line), name=f"jarvis-job-{job.id}", daemon=True).start()
        return job

    @staticmethod
    def open_window(argv: list[str], cwd: Path | None = None) -> None:
        """A window for the owner, such as a terminal. It isn't a job: it is theirs from then on."""
        flags = {"creationflags": subprocess.CREATE_NEW_CONSOLE} if host.IS_WINDOWS else {"start_new_session": True}
        subprocess.Popen(_argv(argv), cwd=str(cwd) if cwd else None, env=child_env(), **flags)

    def _follow(self, job: Job, stdin: str | None, on_line: Callable[[Job, str], None] | None) -> None:
        process = job.process
        if stdin is not None and process.stdin:
            try:
                process.stdin.write(stdin.encode("utf-8"))
                process.stdin.close()
            except OSError:
                pass
        assert process.stdout is not None
        for raw in process.stdout:
            line = _ANSI.sub("", raw.decode("utf-8", errors="replace")).rstrip()
            if not line:
                continue
            if on_line:
                on_line(job, line)
            else:
                job.lines.append(line[:600])
        code = process.wait()
        job.ended = time.time()
        if job.state == "running":
            job.state = "done" if code == 0 else "failed"
        if self.on_end:
            self.on_end(job)

    def get(self, job_id: str) -> Job:
        job = self._jobs.get(job_id.strip())
        if job is None:
            raise ToolError("There is no job with that number. " + self.summary())
        return job

    def all(self) -> list[Job]:
        return list(self._jobs.values())

    def running(self) -> list[Job]:
        return [j for j in self.all() if j.state == "running"]

    def summary(self) -> str:
        return "Running: " + (", ".join(f"{j.id} {j.title}" for j in self.running()) or "nothing") + "."

    def stop(self, job: Job) -> None:
        if job.state == "running":
            job.state = "stopped"
            host.kill_tree(job.process.pid)

    def stop_all(self) -> None:
        for job in self.running():
            self.stop(job)


JOBS = Jobs()


def claude_line(job: Job, line: str) -> None:
    """One line of `claude -p --output-format stream-json`: keep what it says and does, and its last answer."""
    try:
        event = json.loads(line)
    except ValueError:
        job.lines.append(line[:600])
        return
    if not isinstance(event, dict):
        return
    if event.get("type") == "assistant":
        for part in (event.get("message") or {}).get("content") or []:
            if part.get("type") == "text" and part.get("text", "").strip():
                job.lines.append(part["text"].strip()[:600])
            elif part.get("type") == "tool_use":
                given = part.get("input") or {}
                what = given.get("file_path") or given.get("pattern") or given.get("description") or ""
                job.lines.append(f"[{part.get('name')}] {str(what)[:200]}")
    elif event.get("type") == "result":
        job.result = str(event.get("result") or "")[:6000]
        if event.get("is_error"):
            job.state = "failed"

