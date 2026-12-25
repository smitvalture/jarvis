"""Updates: what is offered, what is refused, and that one version number is used everywhere."""

import hashlib
import json
import sys
import tomllib
from types import SimpleNamespace

import httpx
import pytest

from jarvis import __version__, updates
from jarvis.config import ROOT


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "FOLDER", tmp_path / "update")
    monkeypatch.setattr(updates, "sys", SimpleNamespace(platform="win32"))  # the plain case: one file, no disk image


BODY = b"the new Jarvis" * 1000


def github(tag="v99.0.0", status=200, body=BODY, digest=None, name=None):
    release = {"tag_name": tag, "body": "News", "assets": [
        {"name": "Jarvis-other.txt", "url": "https://api.github.com/x", "size": 1},
        {"name": name or f"Jarvis-99.0.0{updates.ENDING}", "url": "https://api.github.com/file", "size": len(BODY),
         "digest": digest or "sha256:" + hashlib.sha256(BODY).hexdigest()}]}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/file"):
            return httpx.Response(200, content=body)
        return httpx.Response(status, content=json.dumps(release))

    return httpx.Client(transport=httpx.MockTransport(answer))


def test_one_version_number():
    assert tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"] == __version__


def test_versions_are_compared_as_numbers():
    assert updates.number("v1.10.0") > updates.number("1.9.9")
    assert updates.number("latest") == updates.number("1.8.0-beta") == ()


def test_only_something_newer_is_offered():
    found = updates.check(github())
    assert found and found["version"] == "99.0.0" and found["notes"] == "News"
    for tag in (f"v{__version__}", "v0.1.0", "nightly"):
        assert updates.check(github(tag)) is None
    with pytest.raises(updates.UpdateError, match="no file for this system"):
        updates.check(github(name="Jarvis.tar"))


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_private_project_asks_for_a_sign_in(status):
    with pytest.raises(updates.SignInNeeded):
        updates.check(github(status=status))


def test_the_download_is_checked():
    release = updates.check(github())
    seen = []
    file = updates.download(release, seen.append, github())
    assert file.read_bytes() == BODY and seen[-1] == 100
    for bad in (b"x" * len(BODY), BODY + b"more", BODY[:-1]):
        with pytest.raises(updates.UpdateError, match="damaged"):
            updates.download(release, client=github(body=bad))
    with pytest.raises(updates.UpdateError, match="fingerprint"):
        updates.download({**release, "digest": ""}, client=github())


def test_an_update_waits_and_is_taken_once():
    release = updates.check(github())
    updates.keep(release, updates.download(release, client=github()))
    assert updates.waiting()["version"] == "99.0.0"
    assert updates.take().read_bytes() == BODY
    assert updates.waiting() is None and updates.take() is None and updates.failed() == "99.0.0"
    updates.keep(release | {"version": __version__}, updates.download(release, client=github()))
    assert updates.waiting() is None and updates.take() is None  # installed already
    updates.forget()
    assert not updates.FOLDER.exists() and updates.waiting() is None


def test_a_planted_or_changed_update_is_not_started(monkeypatch, tmp_path):
    from jarvis import policy

    release = updates.check(github())
    file = updates.download(release, client=github())
    file.write_bytes(b"something else")
    updates.keep(release, file)
    assert updates.waiting() and updates.take() is None
    (updates.FOLDER / "evil").touch()
    for name in ("evil", "../evil", str(tmp_path / "evil")):
        (updates.FOLDER / updates.NOTE).write_text(json.dumps({"version": "99.0.0", "file": name}))
        assert updates.waiting() is None and updates.take() is None
    monkeypatch.setattr(policy, "_UPDATES", [p.lower() for p in policy.canonical(str(tmp_path / "update")).parts])
    for path in ("update", "update/waiting.json", "UPDATE/new/x"):  # Jarvis's own file tools stay out of there
        assert policy.is_sensitive_path(policy.canonical(str(tmp_path / path)))
    assert not policy.is_sensitive_path(policy.canonical(str(tmp_path / "updates.txt")))

    from jarvis.tools import ToolError, extra  # neither can a folder called "update" be moved to that place

    (tmp_path / "elsewhere" / "update").mkdir(parents=True)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(policy, "_UPDATES", [p.lower() for p in policy.canonical(str(tmp_path / "data/update")).parts])
    for check in (extra._classify_move, extra._move):
        with pytest.raises(ToolError, match="off limits"):
            check(extra.MoveArgs(source=str(tmp_path / "elsewhere/update"), destination=str(tmp_path / "data")))
    assert (tmp_path / "elsewhere/update").is_dir() and not (tmp_path / "data/update").exists()


def test_a_project_folder_is_left_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "ROOT", tmp_path)
    assert updates.automatic()
    (tmp_path / ".git").mkdir()
    assert not updates.automatic()
    (tmp_path / "Uninstall Jarvis.exe").touch()  # the setup file was used here
    assert updates.automatic()


@pytest.fixture
def hub(store, monkeypatch):
    """A hub that writes down what it tells the window, and a GitHub with version 99."""
    from jarvis.gateway import Hub

    hub = Hub("t" * 32, store=store)
    hub.told, hub.started, hub.fetched = [], [], []

    async def broadcast(message):
        hub.told.append(message)

    def download(release, progress):
        hub.fetched.append(release["version"])
        file = updates.FOLDER / f"Jarvis-99.0.0{updates.ENDING}"
        updates.FOLDER.mkdir(exist_ok=True)
        file.write_bytes(BODY)
        return file

    hub.broadcast = broadcast
    monkeypatch.setattr(updates, "check", lambda: {"version": "99.0.0", "notes": "News", "size": 5, "url": "u",
                                                   "digest": "sha256:" + hashlib.sha256(BODY).hexdigest()})
    monkeypatch.setattr(updates, "download", download)
    monkeypatch.setattr(updates, "unpack", lambda f, v: f)
    monkeypatch.setattr(updates, "start_setup", hub.started.append)
    return hub


def states(hub):
    seen, hub.told = [m["state"] for m in hub.told], []
    return seen


async def test_the_core_tells_the_window(hub, monkeypatch):
    await hub._update(False)
    assert "url" not in hub.told[-1] and states(hub) == ["checking", "available"] and not hub.fetched
    await hub._update(True)
    assert hub.told[-1]["path"] == str(updates.FOLDER / f"Jarvis-99.0.0{updates.ENDING}") and states(hub) == ["downloading", "ready"]
    assert bool(hub.started) == (sys.platform == "win32") and hub._update_told is None

    def refuse():
        raise updates.SignInNeeded("sign in")

    hub._release = None
    monkeypatch.setattr(updates, "check", refuse)
    await hub._update(False)
    assert hub.told[-1] == {"type": "update", "state": "signin", "error": "sign in"} and not hub._updating


async def test_the_daily_look_fetches_once_and_waits(hub, monkeypatch):
    await hub._update(False, quiet=True)
    assert states(hub) == ["checking", "downloading", "waiting"] and not hub.started and updates.waiting()
    await hub._update(False, quiet=True)
    assert states(hub) == ["checking", "waiting"] and hub.fetched == ["99.0.0"]

    def offline():
        raise updates.UpdateError("offline")

    monkeypatch.setattr(updates, "check", offline)
    await hub._update(False, quiet=True)
    assert states(hub) == ["checking", "waiting"]  # nobody asked, so no error is shown
    await hub._update(True)  # "Restart now" needs no internet
    assert states(hub) == ["ready"] and updates.waiting() is None
    await hub._update(False, quiet=True)
    assert states(hub) == ["checking", "idle"]


async def test_an_update_that_did_not_work_is_not_tried_again_by_itself(hub, monkeypatch):
    await hub._update(False, quiet=True)
    updates.take()
    states(hub)
    await hub._update(False, quiet=True)
    assert states(hub) == ["checking", "available"] and hub.fetched == ["99.0.0"]
    await hub._update(True)  # a click may
    assert states(hub) == ["downloading", "ready"]


async def test_the_switch_counts_while_it_downloads_and_a_withdrawn_release_goes(hub, monkeypatch):
    hub.store.update_settings({"background": {"auto_update": False}})
    await hub._update(False, quiet=True)
    assert states(hub)[-1] == "idle" and not updates.FOLDER.exists()
    hub.store.update_settings({"background": {"auto_update": True}})
    await hub._update(False, quiet=True)
    monkeypatch.setattr(updates, "check", lambda: None)
    await hub._update(False, quiet=True)
    assert states(hub)[-1] == "current" and not updates.FOLDER.exists()


async def test_jarvis_keeps_its_hands_off_its_own_window(monkeypatch):
    import os

    from jarvis import host
    from jarvis.errors import ToolError
    from jarvis.tools import computer

    monkeypatch.setattr(host, "foreground_app", lambda: {"title": "Jarvis", "process": "Jarvis", "pid": os.getppid()})
    for action in (computer.ui_snapshot(computer.NoArgs()), computer.ui_hotkey(computer.HotkeyArgs(keys="enter")),
                   computer.ui_type(computer.TypeArgs(text="yes"))):
        with pytest.raises(ToolError, match="own window"):
            await action
