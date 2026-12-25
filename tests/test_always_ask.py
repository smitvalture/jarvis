"""Four things Jarvis asks about every time, in Trusted mode too and after "always today": typing where commands run,
opening what starts a program, putting files into a project, and replacing a skill."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import host, work
from jarvis.errors import ToolError
from jarvis.policy import Tier, decide
from jarvis.skills import SkillRegistry
from jarvis.tools import REGISTRY, computer, context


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


KEYS = "cmd+v" if host.IS_MAC else "ctrl+v"
ACTIONS = [("ui_type", {"text": "ls", "enter": True}), ("ui_type", {"text": "ls", "ref": "e1"}),
           ("ui_hotkey", {"keys": "enter"}), ("ui_hotkey", {"keys": KEYS}), ("ui_click", {"ref": "e1"})]


def test_opening_what_starts_a_program_is_asked(tmp_path):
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
