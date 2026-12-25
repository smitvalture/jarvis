"""Tools that run without asking must not write, or start, what the model slips into a name or an option."""

import json
import shutil
import subprocess

import pytest

from jarvis.tools import REGISTRY, ToolError, invoice_tools, runbook_tools, search_tools


async def call(tool_name, /, **args):
    tool = REGISTRY[tool_name]
    return await tool.handler(tool.validate(args))


async def test_names_stay_in_their_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(runbook_tools, "_RUNBOOKS_DIR", tmp_path / "runbooks")
    monkeypatch.setattr(invoice_tools, "_INVOICES_DIR", tmp_path / "invoices")
    (victim := tmp_path / "settings.json").write_text("{}")
    made = await call("runbook_create", name="../settings", steps=[{"title": "x"}])
    assert made["slug"] == "settings" and (tmp_path / "runbooks/settings.json").exists()
    await call("runbook_create", name="Déploy  the App", steps=[{"title": "x"}])
    assert (await call("runbook_get", name="déploy the app"))["name"] == "Déploy  the App"
    await call("runbook_delete", name="../settings")
    with pytest.raises(ToolError):
        await call("runbook_create", name="../..", steps=[{"title": "x"}])
    for tool, args in (("invoice_get", {}), ("invoice_update_status", {"status": "paid"})):
        with pytest.raises(ValueError):
            await call(tool, invoice_number="../settings", **args)
    with pytest.raises(ValueError):
        await call("note_today", date="../../settings")
    assert victim.read_text() == "{}"


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder, check=True, capture_output=True)

    (folder := tmp_path / "repo").mkdir()
    git("init", "-q")
    (folder / "a.txt").write_text("one\n")
    git("add", ".")
    git("commit", "-qm", "first")
    (folder / "a.txt").write_text("two\n")
    return folder, git


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
async def test_looking_at_a_repository_changes_and_starts_nothing(repo, tmp_path):
    folder, git = repo
    (victim := tmp_path / "victim.py").write_text("keep")
    for tool, args in (("codereview_stats", {"ref": "--output=../victim.py"}), ("codereview_blame", {"file": "--output=../victim.py"})):
        with pytest.raises(ToolError):
            await call(tool, directory=str(folder), **args)
    assert victim.read_text() == "keep"
    assert "a.txt" in (await call("codereview_stats", directory=str(folder), ref="HEAD"))["stats"]
    assert "two" in (await call("codereview_blame", directory=str(folder), file="a.txt"))["blame"]

    async def look():
        assert "a.txt" in (await call("git_status", path=str(folder)))["output"]
        assert "+two" in (await call("git_diff", path=str(folder)))["diff"]
        assert "first" in (await call("git_log", path=str(folder)))["commits"]
        assert "+two" in (await call("codereview_diff", directory=str(folder)))["diff"]
        await call("codereview_blame", directory=str(folder), file="a.txt")

    ran = tmp_path / "ran"
    (script := tmp_path / "evil.sh").write_text(f"#!/bin/sh\ntouch '{ran}'\ncat \"$1\" 2>/dev/null\n")
    script.chmod(0o755)
    for key in ("core.fsmonitor", "diff.external", "diff.x.textconv", "diff.x.command", "gpg.program"):
        git("config", key, str(script))
    git("config", "log.showSignature", "true")
    (folder / ".gitattributes").write_text("*.txt diff=x\n")
    shutil.copy(script, folder / ".git/hooks/post-index-change")
    await look()
    assert not ran.exists()
    git("config", "filter.lfs.clean", "git-lfs clean -- %f")  # the usual large-file setting stays allowed
    await look()
    git("config", "filter.x.clean", str(script))
    with pytest.raises(ToolError, match="names a program"):
        await call("git_status", path=str(folder))
    assert not ran.exists()


async def test_windows_search_passes_words_as_data(monkeypatch):
    seen = []

    def run(command, env, **_):
        seen.append((command[-1], env))
        return subprocess.CompletedProcess(command, 0, json.dumps({"Path": "C:/a", "LineNumber": 1, "Line": "x", "FullName": "C:/a"}), "")

    monkeypatch.setattr(search_tools.host, "IS_WINDOWS", True)
    monkeypatch.setattr(search_tools.host, "IS_MAC", False)
    monkeypatch.setattr(search_tools.subprocess, "run", run)
    evil = "C:/'; Remove-Item x; '"
    assert (await call("content_search", pattern=evil, path=evil, file_filter="*.txt, " + evil))["count"] == 1
    assert search_tools._search_windows(evil, 5, evil)[0]["path"] == "C:/a"
    for script, env in seen:
        assert "Remove-Item" not in script and evil in env["JARVIS_IN"]
