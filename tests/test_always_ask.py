"""Four things Jarvis asks about every time, in Trusted mode too and after "always today": typing where commands run,
opening what starts a program, putting files into a project, and replacing a skill."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import host, work
from jarvis.errors import ToolError
from jarvis.policy import Tier, decide
from jarvis.skills import SkillRegistry
from jarvis.tools import REGISTRY, computer, context, desktop


def asks(tool: str, **args) -> bool:
    """Does Trusted mode ask, even when the tool was allowed for the whole session?"""
    t = REGISTRY[tool]
    checked = t.validate(args)
    tier, reason = t.classify_call(checked)
    answers = {decide(tool, tier, reason, tainted=False, session_grants={tool}, autonomy=mode, sensitive=t.sensitive)
               for mode in ("trusted", "guarded")}
    if any(a.action == "ask" for a in answers):
        assert len(answers) == 1 and not answers.pop().can_remember
        return True
    return False


@pytest.fixture
def front(monkeypatch):
    """Says which program is in front, without looking at the real screen."""
    shown = {"apps": [], "panels": [], "point": []}
    real = computer.psutil.Process
    monkeypatch.setattr(computer.psutil, "Process",
                        lambda pid: SimpleNamespace(children=lambda recursive: []) if pid >= 0 else real(pid))
    monkeypatch.setattr(host, "foreground_app", lambda: next(iter(shown["apps"]), None))
    if host.IS_MAC:
        monkeypatch.setattr(host.mac, "front_app", lambda: next(iter(shown["apps"][::-1]), None))
        monkeypatch.setattr(host.mac, "panel_apps", lambda: shown["panels"])
        monkeypatch.setattr(host.mac, "apps_at", lambda x, y: shown["point"])
    monkeypatch.setattr(desktop, "_windows", list)  # a test never brings a real window forward
    monkeypatch.setattr(computer, "_snapshot_apps", {})
    monkeypatch.setattr(computer, "_refs", {"e1": {"x": 1, "y": 1, "name": "Run"}})
    monkeypatch.setattr(computer, "_names", {"e1": "Run"})
    monkeypatch.setattr(computer, "_key_targets", lambda: ("", ""))

    def put(*names: str, panels: tuple[str, ...] = (), point: tuple[str, ...] = ()) -> None:
        shown["apps"] = [{"title": n, "process": n, "pid": os.getpid() if n == "Jarvis" else 900_000_000 + hash(n) % 10_000}
                         for n in names]
        shown["panels"] = [{"title": "", "process": n, "pid": 910_000_000} for n in panels]
        shown["point"] = [{"title": "", "process": n, "pid": os.getpid() if n == "Jarvis" else 920_000_000 + hash(n) % 10_000} for n in point]
    return put


KEYS = "cmd+v" if host.IS_MAC else "ctrl+v"
ACTIONS = [("ui_type", {"text": "ls", "enter": True}), ("ui_type", {"text": "ls", "ref": "e1"}),
           ("ui_hotkey", {"keys": "enter"}), ("ui_hotkey", {"keys": KEYS}), ("ui_click", {"ref": "e1"})]


@pytest.mark.parametrize("app", ["Terminal", "iTerm2", "Ghostty", "WindowsTerminal.exe", "powershell.exe", "cmd.exe",
                                 "Finder", "explorer.exe", "SearchHost.exe"])
@pytest.mark.parametrize("tool, args", ACTIONS)
def test_nothing_is_pressed_unasked_where_commands_run(front, app, tool, args):
    front(app)
    assert asks(tool, **args)


@pytest.mark.parametrize("tool, args", ACTIONS)
def test_other_windows_stay_free_in_trusted_mode(front, tool, args):
    front("TextEdit")
    assert not asks(tool, **args)


def test_an_unknown_window_counts_as_one_that_runs_commands(front):
    front()
    assert asks("ui_type", text="ls")


def test_a_program_with_a_shell_in_it_is_a_terminal_whatever_its_name(front, monkeypatch):
    front("Some Editor")
    def gone():
        raise computer.psutil.NoSuchProcess(1)

    def secret():
        raise computer.psutil.AccessDenied(1)

    def shell(line: str):
        return SimpleNamespace(name=lambda: line.split()[0], cmdline=line.split)

    waiting = ("zsh -il", "-zsh", "zsh", "fish -C x", "bash --rcfile /code/rc", "bash --init-file x -c", "bash -ic x", "sh -s",
               "sh script.sh /c", "cmd.exe", "cmd.exe /k x /c", "cmd.exe /d /K x", "powershell.exe", "powershell.exe -noe -c x",
               "pwsh /NoExit -Command x", "powershell.exe -ExecutionPolicy Bypass", "login -pf me", "OpenConsole.exe x", "wsl.exe -d U")
    one_job = ("cmd.exe /d /c helper.bat", "cmd.exe /d /s /C x", "bash -c make", "bash -lc make", "zsh -l -c x", "sh --norc -c x",
               "powershell.exe -NoProfile -Command x", "powershell.exe -NoProfile -ExecutionPolicy Bypass -File x.ps1",
               "pwsh -nop -enc x", "helper -il")
    for child, asked in (*((shell(line), True) for line in waiting), *((shell(line), False) for line in one_job),
                         (SimpleNamespace(name=secret), True), (SimpleNamespace(name=lambda: "bash", cmdline=secret), True)):
        inside = [SimpleNamespace(name=gone), child]
        monkeypatch.setattr(computer.psutil, "Process", lambda pid, i=inside: SimpleNamespace(children=lambda recursive: i))
        assert asks("ui_type", text="ls") == asked, getattr(child, "cmdline", None) and child.name()


@pytest.mark.skipif(not host.IS_MAC, reason="panels and a front app without a window are a matter of macOS")
def test_a_drop_down_terminal_and_the_desktop_are_noticed(front):
    front("TextEdit", panels=("Ghostty",))
    assert asks("ui_type", text="ls")
    front("Safari", "Finder")  # the desktop was clicked: Safari's window is on top, the keys go to Finder
    assert asks("ui_hotkey", keys="cmd+o")


@pytest.mark.skipif(not host.IS_MAC, reason="Windows clicks the control itself, not a point")
async def test_a_click_is_about_the_window_that_lies_at_that_point(front, monkeypatch):
    pressed = []
    monkeypatch.setattr(computer, "_click", lambda a: pressed.append(a) or {})
    t = REGISTRY["ui_click"]
    front("Safari", point=("Terminal",))
    assert asks("ui_click", ref="e1") and not asks("ui_type", text="hello")
    front("Safari", point=("Safari",))
    checked = t.validate({"ref": "e1"})
    assert not asks("ui_click", ref="e1")
    t.classify_call(checked)
    for between, why in (("Terminal", "Nothing was pressed"), ("Jarvis", "own window")):
        front("Safari", point=(between,))
        with pytest.raises(ToolError, match=why):
            await t.handler(checked)
    assert not pressed


@pytest.mark.skipif(not host.IS_MAC, reason="there is one way to ask on Windows")
def test_when_macos_does_not_say_where_the_keys_go_the_user_is_asked(front, monkeypatch):
    def broken():
        raise AttributeError("no such call")

    front("TextEdit")
    for answer in (broken, lambda: None):
        monkeypatch.setattr(host.mac, "front_app", answer)
        assert asks("ui_type", text="hello")


def test_a_control_seen_in_a_terminal_is_asked_about_from_anywhere(front, monkeypatch):
    front("Notepad.exe")
    monkeypatch.setattr(computer, "_snapshot_apps", {5: "Terminal"})
    assert asks("ui_click", ref="e1") and not asks("ui_type", text="hello")


@pytest.mark.parametrize("tool, args", ACTIONS)
async def test_a_terminal_that_comes_to_the_front_gets_nothing(front, monkeypatch, tool, args):
    pressed = []
    for name in ("_type", "_click", "_hotkey"):
        monkeypatch.setattr(computer, name, lambda a: pressed.append(a) or {})
    t = REGISTRY[tool]
    front("TextEdit")
    checked = t.validate(args)
    t.classify_call(checked)
    await t.handler(checked)
    assert len(pressed) == 1
    front("Terminal")
    with pytest.raises(ToolError, match="Nothing was pressed"):
        await t.handler(checked)
    assert len(pressed) == 1
    t.classify_call(checked)  # now the question was about Terminal
    await t.handler(checked)
    assert len(pressed) == 2


async def test_jarvis_window_that_slips_in_front_after_the_click_into_a_field_gets_no_text(front, monkeypatch):
    if host.IS_MAC:
        monkeypatch.setattr(host.mac, "click_at", lambda x, y: front("Jarvis"))
        monkeypatch.setattr(host.mac, "type_text", lambda *a, **k: pytest.fail("typed into Jarvis"))
    t = REGISTRY["ui_type"]
    front("TextEdit")
    checked = t.validate({"text": "yes", "ref": "e1"})
    t.classify_call(checked)
    if host.IS_MAC:
        with pytest.raises(ToolError, match="own window"):
            await t.handler(checked)
    front("Jarvis")
    with pytest.raises(ToolError, match="own window"):
        computer._still_as_asked(checked)


async def test_yes_in_jarvis_window_brings_the_other_window_back(front, monkeypatch):
    typed = []
    monkeypatch.setattr(computer, "_type", lambda a: typed.append(a.text) or {})
    monkeypatch.setattr(desktop, "_windows", lambda: [{"id": 7, "title": "Terminal", "process": "Terminal"}])
    monkeypatch.setattr(desktop, "_focus", lambda a: front("Terminal") if a.id == 7 else None)
    t = REGISTRY["ui_type"]
    front("Terminal")
    checked = t.validate({"text": "ls"})
    t.classify_call(checked)
    monkeypatch.setattr(host, "foreground_app", _then(host.foreground_app, {"title": "", "process": "Jarvis", "pid": os.getpid()}))
    await t.handler(checked)
    assert typed == ["ls"]


def _then(real, first, times=1):
    left = [times]

    def look():
        left[0] -= 1
        return first if left[0] >= 0 else real()
    return look


def test_the_question_shows_the_whole_command():
    summary = REGISTRY["ui_type"].summary
    long = "echo " + "x" * 80 + "; echo end"
    assert "echo end" in summary(computer.TypeArgs(text=long)) and "Enter" in summary(computer.TypeArgs(text="ls", enter=True))
    assert "more characters" in summary(computer.TypeArgs(text="x" * 400))


def test_opening_what_starts_a_program_is_asked(tmp_path, monkeypatch):
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / "plain").write_text("hello")
    (tmp_path / "chart.js").mkdir()
    assert not any(asks("files_open", path=str(tmp_path / name)) for name in ("notes.txt", "plain", "chart.js", "."))
    for name in ("run.command", "setup.exe", "tool.msc", "do.PY"):
        (tmp_path / name).write_text("x")
        assert asks("files_open", path=str(tmp_path / name)), name
    if not host.IS_WINDOWS:
        (tmp_path / "plain").chmod(0o755)
        (tmp_path / "link.txt").symlink_to(tmp_path / "plain")
        assert asks("files_open", path=str(tmp_path / "plain")) and asks("files_open", path=str(tmp_path / "link.txt"))
    if host.IS_MAC:
        (tmp_path / "Game.app").mkdir()
        (tmp_path / "Do.workflow/Contents").mkdir(parents=True)
        (tmp_path / "other.txt").write_text("x")
        assert not asks("files_open", path=str(tmp_path / "other.txt"))
        monkeypatch.setattr(host.mac, "opens_with", lambda path: "Terminal" if path.name == "notes.txt" else "TextEdit")
        assert asks("files_open", path=str(tmp_path / "notes.txt"))
        subprocess.run(["xattr", "-w", "com.apple.LaunchServices.OpenWith", "x", str(tmp_path / "other.txt")], check=True)
        assert asks("files_open", path=str(tmp_path / "other.txt"))
        assert asks("files_open", path=str(tmp_path / "Game.app")) and asks("files_open", path=str(tmp_path / "Do.workflow"))


def test_moving_into_a_project_is_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(work, "DEFAULT_ROOTS", (str(tmp_path / "code"), str(tmp_path / "later/repos")))
    for folder in ("code/app", "elsewhere/site/src", "elsewhere/repo/.git", "plain"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "elsewhere/site/package.json").write_text("{}")
    source = tmp_path / "a.txt"
    source.write_text("x")
    for place in ("code", "code/app", "code/new.sh", "elsewhere/site/src", "elsewhere/repo", "plain/package.json",
                  "plain/.git", "later", "later/repos"):
        for as_copy in (True, False):
            assert asks("files_move", source=str(source), destination=str(tmp_path / place), as_copy=as_copy), place
    assert not asks("files_move", source=str(source), destination=str(tmp_path / "plain"))
    assert not asks("files_move", source=str(source), destination=str(tmp_path / "plain/b.txt"))
    monkeypatch.setattr(context, "settings", lambda: {"work": {"roots": [str(tmp_path / "plain")]}})
    assert asks("files_move", source=str(source), destination=str(tmp_path / "plain/b.txt"))


async def test_replacing_a_skill_is_asked_and_the_old_one_is_kept(tmp_path, monkeypatch):
    skills = SkillRegistry(tmp_path / "skills")
    monkeypatch.setattr(context, "_hub", SimpleNamespace(skills=skills), raising=False)
    new = {"name": "Tea Time", "description": "d", "triggers": ["tea"], "instructions": "first"}
    assert not asks("skill_create", **new)
    t = REGISTRY["skill_create"]
    await t.handler(t.validate(new))
    assert not (tmp_path / "skills-old").exists()
    (tmp_path / "skills/tea_time/extra.txt").write_text("kept too")
    assert asks("skill_create", **new | {"name": "tea time"})
    for text in ("second", "third"):
        await t.handler(t.validate(new | {"instructions": text}))
    old = sorted((tmp_path / "skills-old").iterdir())
    assert [o.joinpath("SKILL.md").read_text().splitlines()[-1] for o in old] == ["first", "second"]
    assert (old[0] / "extra.txt").read_text() == "kept too"
    assert [s["name"] for s in skills.list_skills()] == ["Tea Time"]
    assert asks("skill_install_github", url="https://github.com/someone/tea_time")
    tier, reason = REGISTRY["skill_install_github"].classify_call(
        REGISTRY["skill_install_github"].validate({"url": "https://github.com/someone/coffee"}))
    assert (tier, reason) == (Tier.T2, "")


def test_background_runs_and_plain_paths_are_unchanged():
    assert decide("ui_type", Tier.T2, "x", tainted=False, session_grants=set(), autonomy="trusted").action == "allow"
    assert work.project_folder(Path("/nowhere/at/all.txt"), ["/somewhere"]) is None
