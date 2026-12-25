"""Updates: what is offered, what is refused, and that one version number is used everywhere."""

import asyncio
import base64
import hashlib
import json
import os
import runpy
import sys
import tomllib
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from jarvis import __version__, updates
from jarvis.config import ROOT

KEY = Ed25519PrivateKey.generate()


def sign(body, name=f"Jarvis-99.0.0{updates.ENDING}", key=KEY):
    return base64.b64encode(key.sign(updates.message(name, hashlib.sha256(body).hexdigest()))).decode()


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "PUBLIC_KEY", base64.b64encode(KEY.public_key().public_bytes_raw()).decode())
    monkeypatch.setattr(updates, "FOLDER", tmp_path / "update")
    monkeypatch.setattr(updates, "sys", SimpleNamespace(platform="win32"))  # the plain case: one file, no disk image


BODY = b"the new Jarvis" * 1000


def github(tag="v99.0.0", status=200, body=BODY, digest=None, name=None, signature=None):
    """`signature`: what the list of signatures says; "" is a release without such a list."""
    signature = sign(BODY) if signature is None else signature
    release = {"tag_name": tag, "body": "News", "assets": [
        {"name": "Jarvis-99.0.0-Signatures.json", "url": "https://api.github.com/signatures", "size": 1} if signature else {},
        {"name": name or f"Jarvis-99.0.0{updates.ENDING}", "url": "https://api.github.com/file", "size": len(BODY),
         "digest": digest or "sha256:" + hashlib.sha256(BODY).hexdigest()}]}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/file"):
            return httpx.Response(200, content=body)
        if request.url.path.endswith("/signatures"):
            return httpx.Response(200, content=json.dumps({f"Jarvis-99.0.0{updates.ENDING}": signature}))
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
def test_a_private_project_asks_for_a_sign_in(monkeypatch, status):
    monkeypatch.setattr(updates, "PUBLIC", False)
    with pytest.raises(updates.SignInNeeded):
        updates.check(github(status=status))
    monkeypatch.setattr(updates, "PUBLIC", True)  # nobody has to sign in there: it is a limit or a fault of GitHub
    with pytest.raises(updates.UpdateError, match=f"error .{status}.. Try again later") as error:
        updates.check(github(status=status))
    assert not isinstance(error.value, updates.SignInNeeded)


def test_the_public_project_never_sees_a_key(monkeypatch):
    monkeypatch.setattr(updates, "_token", lambda: "a key")
    for public in (True, False):
        monkeypatch.setattr(updates, "PUBLIC", public)
        with updates._client() as client:
            assert ("Authorization" in client.headers) is not public


def test_the_public_setup_file_holds_nothing_private():
    release = runpy.run_path(str(ROOT / "install/make-release.py"))
    names = release["files"]()
    assert {"src/jarvis/__main__.py", "install/Update-Jarvis.ps1", "pyproject.toml", "uv.lock", "LICENSE"} <= set(names)
    assert not [n for n in names if n.startswith(("tests/", "checks/", "mac/", "HANDOFF", "CONTEXT", "README", "install/signing"))]
    release["nothing_private"](names)
    with pytest.raises(SystemExit, match="BeeDee"):
        release["nothing_private"]([*names, "tests/test_updates.py"])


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


def test_only_the_owner_can_release():
    stranger, name = Ed25519PrivateKey.generate(), f"Jarvis-99.0.0{updates.ENDING}"
    for bad in ("", "no signature", 7, sign(BODY, key=stranger), sign(b"another file"), sign(BODY, name.replace("99", "98"))):
        with pytest.raises(updates.UpdateError, match="not signed by the owner"):
            updates.check(github(signature=bad))
    with pytest.raises(updates.UpdateError, match="not signed by the owner"):  # GitHub announces a file the owner never saw
        updates.check(github(digest="sha256:" + hashlib.sha256(b"evil").hexdigest()))


def test_a_broken_answer_is_an_error_like_any_other(monkeypatch):
    def answers(signatures):
        release = {"tag_name": "v99.0.0", "assets": [
            {"name": f"Jarvis-99.0.0{updates.ENDING}", "url": "https://api.github.com/f", "size": 1, "digest": "sha256:" + "0" * 64},
            {"name": "Jarvis-99.0.0-Signatures.json", "url": "https://api.github.com/s", "size": 1}]}
        return httpx.Client(transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=signatures if r.url.path == "/s" else json.dumps(release))))

    for signatures in (b"[" * 100_000, b"null", b"[]", b"\xff", b""):
        with pytest.raises(updates.UpdateError, match="not signed by the owner"):
            updates.check(answers(signatures))
    updates.FOLDER.mkdir()
    for note in ('{"version": null, "file": "x"}', '{"version": 5}', "[" * 100_000, "[]", "null"):
        (updates.FOLDER / updates.NOTE).write_text(note)
        assert updates.waiting() is None and updates.take() is None  # asked while Jarvis starts


def test_the_release_script_signs_what_the_updater_accepts(monkeypatch, tmp_path):
    release = runpy.run_path(str(ROOT / "install/make-release.py"))
    monkeypatch.syspath_prepend(str(ROOT / "install"))
    import signing

    monkeypatch.setattr(signing, "load", lambda: KEY)
    (made := tmp_path / f"Jarvis-99.0.0{updates.ENDING}").write_bytes(BODY)
    signature = json.loads(release["signatures"]([made], tmp_path / "s.json").read_text())[made.name]
    assert updates.check(github(signature=signature))["signature"] == signature
    monkeypatch.setattr(signing, "load", Ed25519PrivateKey.generate)  # not the key that the installed copies know
    with pytest.raises(SystemExit):
        release["signatures"]([made], tmp_path / "s.json")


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
    for note in (release, release | {"signature": None}, release | {"digest": "sha256:" + hashlib.sha256(b"something else").hexdigest()}):
        updates.keep(note, file)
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


def test_jarvis_keeps_its_hands_off_itself(monkeypatch, tmp_path):
    from jarvis import policy
    from jarvis.tools import ToolError, extra, files, tidy_tools

    home, other = tmp_path / "home", tmp_path / "other"
    for folder in (home / "Jarvis/data/clips", home / "Jarvis/src", home / "Pictures", other / "data/update"):
        folder.mkdir(parents=True)
    for file in (home / "Jarvis/src/a.py", home / "Jarvis/data/clips/1.png", other / "b.py", other / "Jarvis"):
        file.write_text("x")
    monkeypatch.setattr(policy, "_OWN", [home / "Jarvis", home / "Jarvis/data"])
    alias = home / "Jarvis"
    if sys.platform != "win32":  # there a link needs special rights
        (alias := tmp_path / "alias").symlink_to(home / "Jarvis", target_is_directory=True)

    def refused(call, args):
        with pytest.raises(ToolError, match="its own|off limits"):
            call(args)

    J = home / "Jarvis"
    for gone in (J, J / "data", J / "src/a.py", J / "data/clips/1.png", home, alias / "src", tmp_path):
        refused(extra._classify_delete, extra.DeleteArgs(path=str(gone)))
        refused(extra._delete, extra.DeleteArgs(path=str(gone)))
        for call in (extra._classify_move, extra._move):
            refused(call, extra.MoveArgs(source=str(gone), destination=str(other / "away")))
    for as_copy in (True, False):  # nothing gets in, neither into a folder nor under a new name
        for source, to in ((other / "b.py", J / "src"), (other / "b.py", J / "src/new.py"), (other / "data", J / "data/skills"),
                           (other / "b.py", alias / "src")):
            for call in (extra._classify_move, extra._move):
                refused(call, extra.MoveArgs(source=str(source), destination=str(to), as_copy=as_copy))
    refused(files._classify_write, files.WriteArgs(path=str(J / "src/a.py"), content="y", overwrite=True))
    refused(files._write, files.WriteArgs(path=str(alias / "data/new.json"), content="y"))
    with pytest.raises(ToolError, match="its own"):  # an empty .git would switch the automatic updates off
        asyncio.run(extra.files_mkdir(extra.MkdirArgs(path=str(J / ".git"))))
    if alias != J:
        (home / "Pictures/Other").symlink_to(J / "src", target_is_directory=True)
        refused(tidy_tools._checked, [(home / "Pictures/x.pth", home / "Pictures/Other/x.pth")])
        (home / "Pictures/Other").unlink()
    refused(tidy_tools._checked, [(J / "data/clips/1.png", J / "data/clips/2.png")])
    assert (J / "src/a.py").read_text() == "x" and [p.name for p in (J / "src").iterdir()] == ["a.py"]
    # Copies out, and everything beside Jarvis, work as before
    extra._move(extra.MoveArgs(source=str(J / "data/clips/1.png"), destination=str(home / "Pictures"), as_copy=True))
    extra._move(extra.MoveArgs(source=str(other / "b.py"), destination=str(home)))
    assert (home / "Pictures/1.png").exists() and (home / "b.py").exists()
    assert policy.is_own_path(J.parent) and not policy.is_own_path(home / "Jarvis-other") and not policy.is_own_path(home / "Pictures")


@pytest.mark.skipif(sys.platform != "darwin", reason="other names of a folder on a Mac disk")
def test_other_spellings_name_the_same_folder(tmp_path):
    from jarvis.policy import canonical, is_sensitive_path, is_system_path

    (tmp_path / ".ssh").mkdir()
    for path in (f"{tmp_path}/.\u017fsh/config", f"/.nofollow{tmp_path.resolve()}/.ssh", f"{tmp_path}/.\u00dfh/x"):
        assert is_sensitive_path(canonical(path)), path
    for path in ("/.nofollow/Applications/X.app", "/Application\u017f/X.app", "~/Library/LaunchAgents/x.plist"):
        assert is_system_path(canonical(path)), path
    (tmp_path / "Ünï code").mkdir()
    (tmp_path / "Ünï code/a").write_text("x")
    os.link(tmp_path / "Ünï code/a", tmp_path / "b")  # a second name of a file is left as it is
    for name in ("Ünï code/a", "b", "Ünï code/not there/yet", "b/below a file"):
        assert canonical(str(tmp_path / name)) == (tmp_path / name).resolve()


def test_the_real_jarvis_is_known():
    from jarvis.config import DATA_DIR
    from jarvis.policy import canonical, is_own_path

    for path in (ROOT, DATA_DIR / "update/waiting.json", ROOT / "src/jarvis/updates.py", sys.prefix, os.path.dirname(ROOT)):
        assert is_own_path(canonical(str(path)))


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
                                                   "digest": "sha256:" + hashlib.sha256(BODY).hexdigest(), "signature": sign(BODY)})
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
