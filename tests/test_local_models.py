"""Choosing, downloading and deleting the models on this computer. A pretend Ollama answers; nothing real is touched."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis import host, local_models, protocol
from jarvis.config import PROVIDER_BY_ID
from jarvis.gateway import Hub
from jarvis.store import Store


def pc(memory, graphics=None, shared=False, free=500.0):
    return {"memory": memory * 1.0737, "graphics": graphics and graphics * 1.0737, "shared": shared, "free": free}


@pytest.mark.parametrize("mac, computer, best", [
    (True, pc(8, shared=True), None), (True, pc(16, shared=True), "qwen3.5:4b"),
    (True, pc(24, shared=True), "qwen3.5:9b"), (True, pc(64, shared=True), "qwen3.5:35b"),
    (False, pc(16, 6), "qwen3.5:4b"), (False, pc(16, 4), "qwen3.5:2b"), (False, pc(32, 8), "qwen3.5:9b"),
    (False, pc(64, 24), "qwen3.5:35b"), (False, pc(16), "qwen3.5:4b"), (False, pc(4), None),
])
def test_the_recommended_model_leaves_room_for_other_programs(monkeypatch, mac, computer, best):
    monkeypatch.setattr(host, "IS_MAC", mac)
    assert local_models.recommended(computer) == best
    rows = {m["name"]: m for m in local_models.listing({"own:1b": 1.0}, computer)}
    assert [n for n, m in rows.items() if m["best"]] == ([best] if best else [])
    assert rows["own:1b"]["installed"] and not rows["qwen4:35b-a3b"]["installed"]
    assert best is None or rows[best]["fit"] == "good"


@pytest.mark.parametrize("typed, name", [
    ("qwen3.5:9b", "qwen3.5:9b"), (" ollama run gemma4 ", "gemma4:latest"), ("https://ollama.com/library/lfm3", "lfm3:latest"),
    ("hf.co/someone/model-GGUF:Q4_K_M", "hf.co/someone/model-GGUF:Q4_K_M")])
def test_a_name_is_read_the_way_people_copy_it(typed, name):
    assert local_models.clean(typed) == name


@pytest.mark.parametrize("typed", ["", "two words", "../etc/passwd", "a;b", "gpt-oss:20b-cloud", "glm-5.4:cloud", "x" * 130])
def test_what_is_no_name_or_runs_elsewhere_is_refused(typed):
    with pytest.raises(local_models.ModelError):
        local_models.clean(typed)


class Ollama(BaseHTTPRequestHandler):
    have: dict[str, int]
    hold: threading.Event
    tools = True

    def _json(self, value, code=200):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/tags":
            self._json({"models": [{"name": n, "size": s} for n, s in self.have.items()]
                        + [{"name": "far:cloud", "size": 1, "remote_host": "https://ollama.com"}]})
        else:
            self._json({"data": [{"id": n} for n in self.have], "models": []})

    def do_DELETE(self):
        name = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        self._json({}, 200 if self.have.pop(name, None) else 404)

    def do_POST(self):
        name = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        if self.path == "/api/show":
            self._json({"capabilities": ["completion", "tools"] if self.tools else ["completion"]})
            return
        self.send_response(200)
        self.end_headers()
        say = lambda **line: (self.wfile.write(json.dumps(line).encode() + b"\n"), self.wfile.flush())
        say(status="pulling manifest")
        if name.startswith("nothing"):
            say(error="pull model manifest: file does not exist")
            return
        say(status="pulling a", digest="a", total=100, completed=50)
        self.hold.wait(5)
        say(status="pulling a", digest="a", total=100, completed=100)
        say(status="pulling b", digest="b", total=100)
        self.have[name] = 200
        say(status="success")

    def log_message(self, *a):
        pass


@pytest.fixture
async def hub(monkeypatch):
    Ollama.have, Ollama.hold, Ollama.tools = {"old:1b": 1_000_000_000}, threading.Event(), True
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setitem(PROVIDER_BY_ID, "ollama", replace(
        PROVIDER_BY_ID["ollama"], base_url=f"http://127.0.0.1:{server.server_port}/v1"))
    monkeypatch.setattr(local_models, "computer", lambda: pc(24, shared=True))
    h = Hub("t" * 32, store=Store(":memory:"))
    h.said = []

    async def note(message):
        h.said.append(message)

    async def nothing(retest=False):
        pass

    monkeypatch.setattr(h, "broadcast", note)
    monkeypatch.setattr(h, "refresh_providers", nothing)
    yield h
    Ollama.hold.set()
    server.shutdown()
    h.store.close()


async def act(hub, action, name=""):
    await hub._models_action(protocol.ModelsAction(type="models.action", action=action, name=name))
    return [m for m in hub.said if m["type"] == "models"][-1]


def notice(hub):
    """The last one; the list of models may still arrive after it."""
    return [m["message"] for m in hub.said if m["type"] == "notice"][-1]


async def test_a_download_shows_how_far_it_is_and_is_used_when_it_is_done(hub):
    seen = await act(hub, "pull", "new:2b")
    assert seen["pull"]["name"] == "new:2b" and not any("cloud" in m["name"] for m in seen["models"])
    assert "already" in (await act(hub, "pull", "other:2b"))["error"]
    Ollama.hold.set()
    await hub._pull
    assert next(m["pull"]["percent"] for m in hub.said if m["type"] == "models" and "models" not in m) == 50
    last = [m for m in hub.said if m["type"] == "models"][-1]
    assert last["pull"] is None and last["used"] == "new:2b" and hub.store.get_settings()["models"]["ollama"] == "new:2b"


async def test_a_download_can_be_stopped_and_changes_nothing(hub):
    await act(hub, "pull", "new:2b")
    await asyncio.sleep(0.1)
    after = await act(hub, "cancel")
    with pytest.raises(asyncio.CancelledError):
        await hub._pull
    assert after["pull"] is None and not hub.store.get_settings()["models"].get("ollama")


async def test_a_model_that_cannot_use_tools_is_not_chosen(hub):
    Ollama.tools = False
    Ollama.hold.set()
    await act(hub, "pull", "chat:2b")
    await hub._pull
    assert "cannot use tools" in notice(hub) and not hub.store.get_settings()["models"].get("ollama")


async def test_deleting_the_model_in_use_frees_the_choice(hub):
    hub.store.update_settings({"models": {"ollama": "old:1b"}})
    after = await act(hub, "delete", "old:1b")
    assert Ollama.have == {} and after["used"] is None and hub.store.get_settings()["models"]["ollama"] is None


async def test_reset_goes_back_to_the_recommended_model(hub):
    hub.store.update_settings({"models": {"ollama": "old:1b"}})
    assert (await act(hub, "reset"))["pull"]["name"] == "qwen3.5:9b"  # not there yet, so it is fetched
    Ollama.hold.set()
    await hub._pull
    hub.store.update_settings({"models": {"ollama": "old:1b"}})
    assert (await act(hub, "reset"))["used"] == "qwen3.5:9b"


async def test_unknown_names_a_full_disk_and_no_ollama_are_said_plainly(hub, monkeypatch):
    await act(hub, "pull", "nothing:1b")
    await hub._pull
    assert "ollama.com has no model called nothing:1b" in notice(hub)
    monkeypatch.setattr(local_models, "computer", lambda: pc(24, shared=True, free=4.0))
    await act(hub, "pull", "gpt-oss:20b")
    await hub._pull
    assert "not enough room" in notice(hub)
    monkeypatch.setitem(PROVIDER_BY_ID, "ollama", replace(PROVIDER_BY_ID["ollama"], base_url="http://127.0.0.1:9/v1"))
    assert "not running" in (await act(hub, "pull", "new:2b"))["error"]
    monkeypatch.setattr(local_models.ollama_native, "_program", lambda: None)
    assert (await act(hub, "list"))["ollama"] == "missing"


@pytest.mark.parametrize("called, size", [("qwen3.5:latest", 6.59), ("qwen3.5:latest", 7.64), ("qwen3.5:9b-q4_K_M", 6.59), ("qwen3.5:9b", 6.6)])
async def test_a_model_that_is_here_under_another_name_is_not_downloaded_again(hub, called, size):
    Ollama.have = {called: size * 1e9}
    seen = await act(hub, "pull", "qwen3.5:9b")
    assert seen["pull"] is None and seen["used"] == called == hub.store.get_settings()["models"]["ollama"]
    rows = [m for m in seen["models"] if m["installed"]]
    assert [(m["name"], m["title"], m["best"]) for m in rows] == [(called, "Qwen 3.5 9B", True)]


async def test_another_size_of_the_family_and_a_model_for_searching_do_not_count(hub, monkeypatch):
    assert local_models.here("qwen3.5:9b", {"qwen3.5:latest": 3.4, "qwen3.5:4b": 3.4, "qwen3.5:9bis": 6.6}) is None
    tags = {"models": [{"name": "nomic-embed-text:latest", "size": 3e8, "capabilities": ["embedding"]}, {"name": "old:1b", "size": 1e9}]}
    monkeypatch.setattr(Ollama, "do_GET", lambda self: self._json(tags | {"data": []}))
    assert await local_models.installed() == {"old:1b": 1.0}


def test_models_moved_in_ollamas_own_app_are_found(monkeypatch, tmp_path):
    native = local_models.ollama_native
    home = tmp_path if host.IS_WINDOWS else tmp_path / "Library/Application Support"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(native.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("OLLAMA_MODELS", "from-the-system")
    assert native.models_folder() == "from-the-system"  # Ollama's app was never opened
    (home / "Ollama").mkdir(parents=True)
    moved = tmp_path / "big disk"
    db = sqlite3.connect(home / "Ollama/db.sqlite")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE settings (models TEXT NOT NULL DEFAULT '')")
    db.execute("INSERT INTO settings VALUES (?)", (str(moved),))
    db.commit()
    assert native.models_folder() == "from-the-system"  # that disk is not connected: the same as Ollama's app does
    moved.mkdir()
    assert native.models_folder() == str(moved)
    started = []
    monkeypatch.setattr(native, "_program", lambda: "ollama")
    monkeypatch.setattr(native.subprocess, "Popen", lambda argv, env, **kw: started.append(env) or type("P", (), {"pid": 1})())
    monkeypatch.setattr(native.Server, "_bind_to_us", lambda *a: None)
    assert native.Server().start() and started[0]["OLLAMA_MODELS"] == str(moved)
    db.close()
