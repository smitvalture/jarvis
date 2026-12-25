"""Updates: what is offered, what is refused, and that one version number is used everywhere."""

import hashlib
import json
import sys
import tomllib

import httpx
import pytest

from jarvis import __version__, updates
from jarvis.config import ROOT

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


async def test_the_core_tells_the_window(store, monkeypatch, tmp_path):
    from jarvis.gateway import Hub

    hub, told = Hub("t" * 32, store=store), []

    async def broadcast(message):
        told.append(message)

    hub.broadcast = broadcast
    release = {"version": "99.0.0", "notes": "News", "size": 5, "url": "u", "digest": "d"}
    monkeypatch.setattr(updates, "check", lambda: release)
    monkeypatch.setattr(updates, "download", lambda r, p: tmp_path / "file")
    monkeypatch.setattr(updates, "unpack", lambda f, v: tmp_path / "new")
    started = []
    monkeypatch.setattr(updates, "start_windows_updater", started.append)
    await hub._update(False)
    assert [m["state"] for m in told] == ["checking", "available"] and "url" not in told[-1]
    await hub._update(True)
    assert told[-1]["state"] == "ready" and told[-1]["path"] == str(tmp_path / "new")
    assert bool(started) == (sys.platform == "win32")

    def refuse():
        raise updates.SignInNeeded("sign in")

    hub._release = None
    monkeypatch.setattr(updates, "check", refuse)
    await hub._update(False)
    assert told[-1] == {"type": "update", "state": "signin", "error": "sign in"} and not hub._updating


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
