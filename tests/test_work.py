"""Our own skills: projects, scripts, git, Claude Code, sorting files, resting while a game runs."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_core import EchoArgs, Harness, call, test_tools  # noqa: F401 - the last one is a fixture

from jarvis import config, fast_path, game_rest, hearing, host, kokoro, speech, steady, tools, work
from jarvis.errors import ToolError
from jarvis.gateway import validate_settings_patch
from jarvis.policy import Tier
from jarvis.providers import Completion, ToolCall
from jarvis.store import Store
from jarvis.tools import context, tidy_tools, work_tools

REG = tools.REGISTRY


def package(folder: Path, scripts: dict[str, str], **deps: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps({"scripts": scripts, "dependencies": deps}), "utf-8")
    return folder


@pytest.fixture
def home(tmp_path, monkeypatch):
    top = tmp_path / "Developer"
    package(top / "beedee-frontend" / "BeeDee", {"start": "expo start", "ios": "expo run:ios", "test": "jest",
                                                 "deploy:prod": "eas submit", "ship": "yarn deploy:prod"}, expo="54")
    (top / "beedee-frontend" / "BeeDee" / "yarn.lock").write_text("")
    package(top / "beedee-webapp", {"dev": "next dev", "build": "next build"}, next="16")
    package(top / "beedee-admin-panel", {"dev": "vite"})
    package(top / "practena" / "frontend", {"start": "vite"})
    package(top / "declutter" / "node_modules" / "left-pad", {"start": "x"})
    settings = {**config.DEFAULT_SETTINGS, "work": {"roots": [str(top)]}}
    monkeypatch.setattr(context, "_settings", lambda: settings)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    return top


def test_projects_are_found_with_their_kind_and_without_node_modules(home):
    found = {p.name: p for p in work.find_projects([str(home)])}
    assert set(found) == {"BeeDee", "beedee-webapp", "beedee-admin-panel", "practena/frontend"}
    assert found["BeeDee"].kind == "expo" and found["BeeDee"].manager == "yarn"
    assert found["beedee-webapp"].kind == "next"


@pytest.mark.parametrize(("said", "name"), [
    ("BeeDee", "BeeDee"), ("bee dee", "BeeDee"), ("beedee admin", "beedee-admin-panel"), ("the bee dee web app", "beedee-webapp"),
    ("BD", "BeeDee"), ("BD web app", "beedee-webapp"), ("BD admin panel", "beedee-admin-panel"), ("practena frontend", "practena/frontend"), ("bidi webapp", "beedee-webapp"), ("my beedee admin panel project", "beedee-admin-panel")])
def test_a_project_is_found_the_way_people_say_it(home, said, name):
    assert work.pick_project(said, work.find_projects([str(home)])).name == name


def test_an_unclear_project_is_asked_for_not_guessed(home):
    projects = work.find_projects([str(home)])
    with pytest.raises(ToolError, match="no project like"):
        work.pick_project("tax return", projects)
    package(home / "shop-ios-app", {}), package(home / "shop-web-app", {})
    with pytest.raises(ToolError, match="Which one"):
        work.pick_project("shop", work.find_projects([str(home)]))


def test_script_risk_looks_at_what_a_script_does(home):
    p = work.pick_project("BeeDee", work.find_projects([str(home)]))
    assert [work.script_risk(s, p) for s in ("start", "ios", "test")] == [1, 1, 1]
    assert work.script_risk("deploy:prod", p) == 3
    assert work.script_risk("ship", p) == 3  # it calls deploy:prod
    web = work.pick_project("beedee-webapp", work.find_projects([str(home)]))
    assert work.script_risk("build", web) == 2
    trick = work.Project("x", home, "node", {"start": "node .", "prestart": "rm -rf ~/x"}, "npm")
    assert work.script_risk("start", trick) == 3


def test_only_scripts_that_exist_can_be_run(home):
    t = REG["script_run"]
    with pytest.raises(ToolError, match="has no script"):
        t.classify_call(t.validate({"project": "BeeDee", "script": "format my disk"}))
    assert t.classify_call(t.validate({"project": "BeeDee", "script": "start"}))[0] == Tier.T1
    tier, reason = t.classify_call(t.validate({"project": "BeeDee", "script": "ship"}))
    assert tier == Tier.T3 and "yarn run ship" in reason and "deploy:prod" in reason


def test_claude_shows_the_whole_task_and_changes_need_a_click(home, monkeypatch):
    monkeypatch.setattr(work, "program", lambda name: name)
    t = REG["claude_task"]
    tier, reason = t.classify_call(t.validate({"project": "BeeDee", "task": "Fix the login screen", "mode": "change"}))
    assert tier == Tier.T3 and "Fix the login screen" in reason and "Claude plan" in reason
    tier, reason = t.classify_call(t.validate({"project": "BeeDee", "task": "Explain the login", "mode": "look"}))
    assert tier == Tier.T2 and "only read" in reason


def test_claude_never_gets_dangerous_options_and_no_api_key(home, monkeypatch):
    seen = {}
    monkeypatch.setattr(work.JOBS, "start", lambda *a, **k: seen.update(argv=a[3], **k) or work.Job("1", "t", "p", "claude", None))
    for mode in ("look", "change"):
        work_tools._claude(work_tools.ClaudeArgs(project="BeeDee", task="rm -rf everything --dangerously-skip-permissions", mode=mode))
        assert not any("dangerous" in a or "bypass" in a or "rm -rf" in a for a in seen["argv"])  # the task goes in by stdin
        assert seen["for_claude"] and "--dangerously" in seen["stdin"]
    assert "Read,Grep,Glob" in " ".join(work_tools._LOOK) and "Edit" not in " ".join(work_tools._LOOK)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test"), monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://x")
    assert not any(k.startswith("ANTHROPIC_") for k in work.child_env(for_claude=True))


def test_claude_output_becomes_lines_and_an_answer():
    job = work.Job("1", "t", "p", "claude", None)
    work.claude_line(job, json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "I look at it."}, {"type": "tool_use", "name": "Read", "input": {"file_path": "App.tsx"}}]}}))
    work.claude_line(job, json.dumps({"type": "result", "is_error": False, "result": "Fixed."}))
    assert list(job.lines) == ["I look at it.", "[Read] App.tsx"] and job.result == "Fixed." and job.state == "running"


def test_a_job_runs_reports_and_can_be_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(work, "program", lambda name: sys.executable if name == "py" else None)
    jobs, ended = work.Jobs(), []
    jobs.on_end = ended.append
    job = jobs.start("say", "p", "script", ["py", "-c", "print('hello'); print('\\x1b[31mred\\x1b[0m')"], tmp_path)
    for _ in range(200):
        if ended:
            break
        time.sleep(0.05)
    assert job.state == "done" and list(job.lines) == ["hello", "red"] and ended == [job]
    slow = jobs.start("wait", "p", "script", ["py", "-c", "import time; time.sleep(60)"], tmp_path)
    jobs.stop(slow)
    assert slow.process.wait(10) is not None and slow.state == "stopped" and not jobs.running()


@pytest.mark.skipif(not host.IS_WINDOWS, reason="cmd.exe")
def test_text_for_cmd_files_cannot_start_something_else(monkeypatch):
    monkeypatch.setattr(work, "program", lambda name: r"C:\x\yarn.cmd")
    with pytest.raises(ToolError, match="can't be given"):
        work._argv(["yarn", "run", "a & calc"])


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=folder,
                          capture_output=True, text=True, check=True).stdout


def test_git_commit_switch_and_status(home):
    folder = home / "beedee-webapp"
    git(folder, "init", "-b", "main"), git(folder, "config", "user.name", "T"), git(folder, "config", "user.email", "t@example.invalid")
    t = REG["git_action"]
    args = t.validate({"project": "beedee webapp", "action": "commit", "text": "First; rm -rf & \"quotes\""})
    tier, reason = t.classify_call(args)
    assert tier == Tier.T2 and "package.json" in reason
    work_tools._git(args)
    assert git(folder, "log", "-1", "--format=%s").strip() == 'First; rm -rf & "quotes"'
    work_tools._git(t.validate({"project": "beedee webapp", "action": "new_branch", "text": "login screen"}))
    state = work_tools._state(work_tools.ProjectArgs(project="beedee webapp"))
    assert state["git"]["branch"] == "login-screen" and state["git"]["changed_files"] == 0
    for bad in ("--force", "-D main", "a..b"):
        with pytest.raises(ToolError, match="not a branch name"):
            work_tools._git_plan(t.validate({"project": "beedee webapp", "action": "switch_branch", "text": bad}))


def test_nothing_to_commit_and_key_files_are_said_before_asking(home):
    folder = home / "beedee-webapp"
    git(folder, "init", "-b", "main"), git(folder, "config", "user.name", "T"), git(folder, "config", "user.email", "t@example.invalid")
    t = REG["git_action"]
    args = t.validate({"project": "beedee webapp", "action": "commit", "text": "x"})
    work_tools._git(args)
    with pytest.raises(ToolError, match="nothing to commit"):
        t.classify_call(args)
    (folder / ".env.local").write_text("KEY=1")
    with pytest.raises(ToolError, match=r"\.env\.local can hold keys"):
        t.classify_call(args)


def test_push_always_needs_a_click_and_is_never_forced(home):
    folder = home / "beedee-webapp"
    git(folder, "init", "-b", "main")
    t = REG["git_action"]
    args = t.validate({"project": "beedee webapp", "action": "push"})
    assert t.classify_call(args)[0] == Tier.T3
    assert work_tools._git_plan(args)[1] == [["git", "push"]]


def test_packages_and_files_are_checked(home):
    t = REG["package_add"]
    with pytest.raises(ToolError, match="not a package name"):
        t.classify_call(t.validate({"project": "BeeDee", "packages": ["--global", "x"]}))
    tier, reason = t.classify_call(t.validate({"project": "BeeDee", "packages": ["react-native-reanimated"]}))
    assert tier == Tier.T3 and "npx expo install react-native-reanimated" in reason
    p = work.pick_project("BeeDee", work.find_projects([str(home)]))
    (p.path / ".env").write_text("KEY=1")
    for name in ("../../beedee-webapp/package.json", ".env"):
        with pytest.raises(ToolError):
            work_tools._inside(p, name)


# -- sorting files ----------------------------------------------------------------------------------------------------

@pytest.fixture
def downloads(tmp_path, home):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    for name in ("a.jpg", "b.PNG", "bill.pdf", "setup.exe", "odd.xyz"):
        (folder / name).write_text(name)
    return folder


def names(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def test_sorting_shows_every_file_moves_them_and_puts_them_back(downloads):
    t = REG["files_sort"]
    args = t.validate({"folder": str(downloads)})
    before = names(downloads)
    tier, card = t.classify_call(args)
    assert tier == Tier.T3 and card.count("→") == 5 and "can be undone" in card and names(downloads) == before
    tidy_tools._apply(tidy_tools._sort_plan(args)[1], "Sort")
    assert names(downloads) == {"Pictures/a.jpg", "Pictures/b.PNG", "Documents/bill.pdf", "Installers/setup.exe", "Other/odd.xyz"}
    assert tidy_tools._undo(tidy_tools.UndoArgs()) == {"put_back": 5, "left_where_they_are": []}
    assert names(downloads) == before and not (downloads / "Pictures").exists()
    with pytest.raises(ToolError, match="no moved files"):
        tidy_tools._undo(tidy_tools.UndoArgs())


def test_nothing_is_ever_overwritten(downloads):
    (downloads / "Pictures").mkdir()
    (downloads / "Pictures" / "a.jpg").write_text("older")
    t = REG["files_sort"]
    with pytest.raises(ToolError, match="already there"):
        t.classify_call(t.validate({"folder": str(downloads)}))
    assert (downloads / "Pictures" / "a.jpg").read_text() == "older" and (downloads / "a.jpg").exists()


def test_undo_leaves_a_new_file_alone(downloads):
    args = REG["files_sort"].validate({"folder": str(downloads), "pattern": "a.*"})
    tidy_tools._apply(tidy_tools._sort_plan(args)[1], "Sort")
    (downloads / "a.jpg").write_text("new")
    assert tidy_tools._undo(tidy_tools.UndoArgs())["left_where_they_are"] == ["a.jpg"]
    assert (downloads / "a.jpg").read_text() == "new" and (downloads / "Pictures" / "a.jpg").read_text() == "a.jpg"


def test_renaming_numbers_the_files_and_keeps_the_ending(downloads):
    args = REG["files_rename_many"].validate({"folder": str(downloads), "pattern": "[ab].*", "name": "Goa trip"})
    tidy_tools._apply(tidy_tools._rename_plan(args)[1], "Rename")
    assert {"Goa trip 01.jpg", "Goa trip 02.PNG"} <= names(downloads)
    with pytest.raises(ToolError, match="can't have"):
        tidy_tools._rename_plan(REG["files_rename_many"].validate({"folder": str(downloads), "name": "../../x{n}"}))


def test_projects_and_system_folders_are_not_sorted(home):
    for folder in (home / "BeeDee", home / "beedee-webapp", Path.home() / ".ssh"):
        with pytest.raises(ToolError):
            tidy_tools._folder(str(folder))


# -- the way of quick commands and the spoken yes ---------------------------------------------------------------------

@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


async def test_a_quick_command_asks_like_everything_else(store, test_tools, monkeypatch):  # noqa: F811
    monkeypatch.setattr(fast_path, "match", lambda text: fast_path.Match("t_hard", {"value": "x"}, "Closing x."))
    h = Harness(store, [Completion("never used")])
    h.auto = "deny"
    await h.run("close x")
    assert test_tools == [] and h.types().count("approval.request") == 1 and h.provider.calls == 0
    h.auto = "allow"
    await h.run("close x")
    assert test_tools == ["t_hard:x"] and [e["text"] for e in h.events if e["type"] == "assistant.delta"][-1] == "Closing x."


@pytest.mark.parametrize(("tool", "word", "runs"), [
    ("t_hard", "Yes.", True), ("t_hard", "No!", False), ("t_nuke", "yes", None), ("t_hard", "yesterday", None),
    ("t_nuke", "Yes, go ahead.", True), ("t_nuke", "Yes, always", True), ("t_nuke", "don't do it", False)])
async def test_a_big_card_takes_more_than_a_yes(store, test_tools, monkeypatch, tool, word, runs):  # noqa: F811
    import asyncio

    from jarvis import orchestrator

    monkeypatch.setattr(orchestrator, "SEEN_S", 0.0)

    h = Harness(store, [Completion("", [call(tool)], "tool_use"), Completion("ok")])
    await h.router.probe()
    await h.orch.submit("go")
    for _ in range(200):
        if h.orch.pending_approvals():
            break
        await asyncio.sleep(0.01)
    await h.orch.submit(word)
    await asyncio.sleep(0.05)
    if runs is None:  # the card is still waiting
        assert h.orch.pending_approvals() and test_tools == []
        await h.orch.cancel()
    else:
        await h.orch._task
        assert test_tools == ([f"{tool}:v"] if runs else [])


async def test_yes_always_and_words_from_elsewhere(store, test_tools, monkeypatch):  # noqa: F811
    import asyncio

    from jarvis import orchestrator

    h = Harness(store, [Completion("", [call("t_hard")], "tool_use"), Completion("", [call("t_hard", "w", "c2")], "tool_use"),
                        Completion("ok")])
    await h.router.probe()
    await h.orch.submit("go")

    async def a_card():
        async with asyncio.timeout(3):
            while not h.orch.pending_approvals():
                await asyncio.sleep(0.01)

    await a_card()
    await h.orch.submit("yes, always")
    await h.orch._task
    assert test_tools == ["t_hard:v", "t_hard:w"] and h.types().count("approval.request") == 1  # not asked again

    mine = asyncio.create_task(h.orch.offer("self_repair", "Repair x", "", {}))  # a card while nothing else is going on
    await a_card()
    await h.orch.submit("yes, go ahead")  # begun before the card was there
    assert h.orch.pending_approvals() and not h.orch.busy
    monkeypatch.setattr(orchestrator, "SEEN_S", 0.0)
    await h.orch.submit("yes, go ahead", here=False)  # from the phone: a request like any other, not an answer
    await h.orch._task
    assert h.orch.pending_approvals() and not mine.done()
    await h.orch.submit("yes, go ahead")
    assert await mine is True


@pytest.mark.parametrize(("text", "said"), [
    ("Yes", "yes"), ("Okay, sure.", "yes"), ("Go ahead", "yes"), ("I'm sure", "yes"),
    ("Yes, go ahead", "clearly"), ("Yeah, go ahead and do it, please.", "clearly"), ("Yes. Do it, Jarvis!", "clearly"),
    ("Yes, I’m sure", "clearly"), ("ok, go for it", "clearly"), ("Yes, always.", "always"), ("Always allow", "always"),
    ("No", "no"), ("No, don't do it", "no"), ("not now", "no"), ("cancel that", "no"),
    ("Yes, but only the first one", ""), ("yes don't", ""), ("don't stop", ""), ("always", ""), ("please", ""), ("", ""),
    ("go ahead and delete the folder", ""), ("yes go ahead if I should", ""), ("no, stop the music", "")])
def test_what_counts_as_an_answer(text, said):
    from jarvis import hearing

    assert hearing.answer(text) == said


async def test_after_outside_content_a_spoken_yes_is_not_enough(store, test_tools):  # noqa: F811
    import asyncio

    h = Harness(store, [Completion("", [call("t_read")], "tool_use"), Completion("", [call("t_hard", "x", "c2")], "tool_use")])
    await h.router.probe()
    await h.orch.submit("go")
    for _ in range(200):
        if h.orch.pending_approvals():
            break
        await asyncio.sleep(0.01)
    await h.orch.submit("yes")
    await asyncio.sleep(0.05)
    assert test_tools == ["t_read:v"] and h.orch.pending_approvals()
    await h.orch.cancel()


def test_quick_commands_name_real_skills():
    for text in ("open chrome", "close notepad", "lock the pc", "go to sleep", "volume 40", "mute", "pause", "next song", "weather",
                 "take a screenshot", "timer 5 minutes", "what time is it"):
        m = fast_path.match(text)
        assert m and m.tool in REG, text
        REG[m.tool].validate(m.args)
    assert REG["window_close"].classify_call(REG["window_close"].validate(fast_path.match("close notepad").args))[0] == Tier.T2


def test_messages_and_clicks_on_pages_need_a_yes():
    for name in ("whatsapp_send", "whatsapp_send_document", "telegram_send", "browser_click", "browser_type", "project_launch"):
        assert REG[name].tier >= Tier.T2, name


def test_only_this_computer_can_connect():
    assert config.HOST == "127.0.0.1" and config.DEFAULT_SETTINGS["privacy_mode"] == "local"


# -- hearing ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("heard", "meant"), [
    ("Open BD and cursor.", "Open BD in Cursor."), ("ask cloud to fix the login", "ask Claude to fix the login"),
    ("tell cloud code to look at it", "tell Claude Code to look at it"), ("get push", "git push"),
    ("start meter for the web app", "start Metro for the web app"),
    ("upload it to the cloud", "upload it to the cloud"), ("move the mouse and cursor", "move the mouse and cursor"),
    ("open chrome", "open chrome"), ("get commitments", "get commitments")])
def test_typical_mishearings_are_put_right_and_nothing_else(heard, meant):
    assert hearing.put_right(heard) == meant


def test_spelled_project_names_are_written_out():
    names = ["BeeDee", "beedee-webapp", "declutter"]
    assert hearing.put_right("what did I change in BD", names) == "what did I change in BeeDee"
    assert hearing.put_right("open the PDF and the USB folder", names) == "open the PDF and the USB folder"


# -- voice ------------------------------------------------------------------------------------------------------------

def test_the_voice_gets_words_instead_of_signs():
    assert kokoro.tidy("Your ping is **8 ms**, see [the docs](https://x.y/z) or https://a.b") == "Your ping is 8 milliseconds, see the docs or a link"
    assert kokoro.tidy("64°C at 79% → fine") == "64 degrees at 79 percent to fine"
    long = " ".join(f"This is sentence number {i}." for i in range(20))
    parts = kokoro.sentences(long)
    assert " ".join(parts) == long and all(len(p) < 200 for p in parts) and len(parts) > 2


def test_in_local_mode_no_text_goes_to_a_voice_on_the_internet(monkeypatch):
    asked = []
    monkeypatch.setattr(speech, "_synthesize_edge_tts", lambda *a: asked.append("edge") or b"x")
    monkeypatch.setattr(speech.kokoro, "synthesize", lambda *a: (_ for _ in ()).throw(RuntimeError("broken")))
    monkeypatch.setattr(speech.phonon, "synthesize", lambda *a: (_ for _ in ()).throw(RuntimeError("broken")))
    with pytest.raises(RuntimeError):
        speech.synthesize("a secret", "kokoro", {**config.DEFAULT_SETTINGS, "privacy_mode": "local"})
    assert asked == []


def test_the_clipboard_is_only_kept_when_wanted():
    assert config.DEFAULT_SETTINGS["clipboard_history"] is False
    assert validate_settings_patch({"clipboard_history": True})


# -- games ------------------------------------------------------------------------------------------------------------

def test_a_running_game_is_noticed(monkeypatch):
    class P:
        def __init__(self, name):
            self.info = {"name": name}
    monkeypatch.setattr(game_rest.psutil, "process_iter", lambda attrs: [P("explorer.exe"), P(None), P("RocketLeague.exe")])
    assert game_rest.running_game() == "RocketLeague"
    monkeypatch.setattr(game_rest.psutil, "process_iter", lambda attrs: [P("mygame.exe")])
    assert game_rest.running_game() is None and game_rest.running_game(["MyGame.exe"]) == "mygame"


async def test_during_a_game_the_microphone_stays_off(store, monkeypatch):
    from test_core import fake, make_router

    from jarvis.gateway import Hub

    hub = Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [])}))
    asked = []
    monkeypatch.setattr(hub.wake, "apply", lambda *a, **k: asked.append("mic"))
    monkeypatch.setattr(hub.wake, "stop", lambda: asked.append("stop"))
    monkeypatch.setattr(game_rest, "free_models", lambda *a: asked.append("free") or [])
    settings = store.get_settings()
    await hub.set_game("RocketLeague", settings)
    hub._apply_wake(settings)
    assert asked == ["stop", "free"]
    await hub.set_game(None, settings)
    assert asked == ["stop", "free", "mic"]


async def test_a_game_that_is_already_running_at_the_start_never_gets_the_model(store, monkeypatch):
    """The first look at Ollama takes seconds. A game noticed meanwhile must stop the warming up, and a model that got
    in all the same (a typed question, a load already under way) must go again while the game still runs."""
    import asyncio

    from test_core import fake, make_router

    from jarvis import gateway

    hub = gateway.Hub("t" * 32, store=store, router=make_router(store, {"ollama": fake("ollama", [])}))
    asked = []

    async def slow_look():
        hub.game = "RocketLeague"  # what the other loop finds out while this one waits

    async def warm_up():
        asked.append("warm")

    monkeypatch.setattr(hub, "refresh_providers", slow_look)
    monkeypatch.setattr(hub.orchestrator, "warm_up", warm_up)
    monkeypatch.setattr(gateway.host, "IS_WINDOWS", True)
    monkeypatch.setattr(game_rest, "running_game", lambda *a: "RocketLeague")
    monkeypatch.setattr(game_rest, "free_models", lambda *a: asked.append("free") or [])
    monkeypatch.setattr(game_rest, "PLAYING_EVERY_S", 0.01)
    loops = [asyncio.create_task(hub._probe_loop())]
    await asyncio.sleep(0.05)
    loops.append(asyncio.create_task(hub._game_loop()))
    await asyncio.sleep(0.2)
    for loop in loops:
        loop.cancel()
    await asyncio.gather(*loops, return_exceptions=True)
    assert "warm" not in asked and asked.count("free") > 1


def test_our_settings_are_checked():
    assert validate_settings_patch({"work": {"roots": ["~/code"]}, "game_rest": {"enabled": False, "games": ["x.exe"]}})
    for bad in ({"work": {"roots": "x"}}, {"game_rest": {"games": ["x"]}}, {"game_rest": {"enabled": "yes"}}):
        with pytest.raises(ValueError):
            validate_settings_patch(bad)


async def test_the_local_model_is_warmed_up_once_and_does_nothing(store, test_tools):  # noqa: F811
    h = Harness(store, [Completion("", [call("t_hard")], "tool_use"), Completion("hi"), Completion("Done.")])
    await h.router.probe()
    await h.orch.warm_up()
    await h.orch.warm_up()
    assert h.provider.calls == 1 and test_tools == [] and h.events == []
    assert store.get_messages(store.current_conversation(), 10) == []


def test_a_shorter_schema_keeps_names_choices_and_what_is_required():
    from jarvis.providers.ollama_native import slim

    given = {"type": "object", "additionalProperties": False, "required": ["title"], "properties": {
        "title": {"type": "string", "minLength": 1, "description": "its name", "title": "Title"},
        "id": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None, "description": "number"},
        "how": {"enum": ["a", "b"], "type": "string", "default": "a"}}}
    assert slim(given) == {"type": "object", "required": ["title"], "properties": {
        "title": {"type": "string", "description": "its name"}, "id": {"type": "integer", "description": "number"},
        "how": {"enum": ["a", "b"], "type": "string"}}}


# -- requests that only grow at the end -------------------------------------------------------------------------------

async def test_each_request_begins_with_everything_the_last_one_said(store, test_tools):  # noqa: F811
    from jarvis.providers.ollama_native import to_wire

    h = Harness(store, [Completion("", [call("t_soft")], "tool_use"), Completion("Done."), Completion("It is late."), Completion("Bye.")])
    seen = []
    real = h.provider.stream

    async def watch(model, system, messages, offered):
        seen.append(to_wire(system, messages))
        async for event in real(model, system, messages, offered):
            yield event
    h.provider.stream = watch
    for text in ("make it so", "what time is it for you", "good night to all"):
        await h.run(text)
    assert len(seen) == 4 and "It is " in seen[0][-1]["content"]
    for earlier, later in zip(seen, seen[1:], strict=False):
        assert later[:len(earlier)] == earlier and len(later) > len(earlier)


def test_old_messages_leave_in_one_go():
    def message(i, minute, size=5):
        return {"role": "user" if i % 2 == 0 else "assistant", "content": "x" * size, "n": i, "_meta": {"ts": f"2026-12-24T10:{minute:02}:00Z"}}

    talk = [message(i, 0) for i in range(80)]
    starts = [steady.window(talk[:n])[0]["n"] for n in range(1, 81)]
    assert starts == sorted(starts) and set(starts) == {0, 18, 36, 54, 72}  # stays the same for a long time, then moves on
    assert steady.window([message(0, 0), message(1, 1), message(2, 30)])[0]["n"] == 2  # a pause: a new subject
    long = [message(0, 0), message(1, 0, 23_999), message(2, 0), message(3, 0), message(4, 0)]
    assert steady.window(long[:3])[0]["n"] == 0  # "and what does it say about..." is still about the long one before
    assert steady.window(long)[0]["n"] == 2


def test_the_last_requests_stay_when_every_step_on_the_screen_counts():
    """After three requests with many steps, "add the word today after that" was answered with "After what?"."""
    def request(steps):
        return [{"role": "user", "content": "do it"}, *[{"role": r, "content": "x" * 300} for r in ("assistant", "tool") * steps],
                {"role": "assistant", "content": "Done."}]

    talk = [*request(2), *request(5), *request(5), {"role": "user", "content": "now add a word after that"}]
    assert steady.window(talk) == talk and len(talk) > steady.MAX_MESSAGES
    assert steady.window([*request(2), *talk]) == talk  # three before the new one
    assert len(steady.window([*request(2), *request(40), talk[-1]])) == 83


def test_a_local_model_keeps_its_list_of_tools():
    from jarvis.orchestrator import _widen

    assert _widen(ToolCall("c", "git_action", {}), lean=True) == set()
    assert "device_list" in _widen(ToolCall("c", "git_action", {}))
    assert 0 < len(_widen(ToolCall("c", "tool_search", {"query": "flight to goa"}), lean=True)) <= 4
