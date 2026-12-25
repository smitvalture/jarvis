"""A local model server on another computer: what counts as the user's own network, and how it is used (FR-P12)."""

from __future__ import annotations

import json
import socketserver
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis import config
from jarvis.config import PROVIDER_BY_ID, ProviderSpec, custom_specs, own_network
from jarvis.gateway import Hub, validate_settings_patch
from jarvis.providers import Completion, Router
from jarvis.providers.openai_compat import OpenAICompatProvider
from jarvis.store import Store
from jarvis.tools import REGISTRY


@pytest.fixture(autouse=True)
def nothing_runs_on_this_computer(monkeypatch):
    """The owner's own Ollama may be running while the tests are."""
    monkeypatch.setattr(config, "PROVIDERS", tuple(
        replace(p, base_url="http://127.0.0.1:9/v1") if p.local else p for p in config.PROVIDERS))


@pytest.mark.parametrize("url, expected", [
    ("http://192.168.1.50:1234/v1", True), ("http://10.0.0.7:11434/v1", True), ("http://172.16.4.4:8000/v1", True),
    ("http://169.254.10.10:8080/v1", True), ("http://100.101.5.9:1234/v1", True),  # the range VPN meshes use
    ("http://gaming-pc:1234/v1", True), ("http://llm.local:8080/v1", True), ("http://box.tailnet.ts.net:1234/v1", True),
    ("http://127.0.0.1:1234/v1", True), ("http://localhost:1234/v1", True),
    ("https://api.together.xyz/v1", False), ("http://8.8.8.8/v1", False), ("http://172.32.0.1/v1", False),
    ("http://100.63.0.1/v1", False), ("http://192.168.1.50.example.com/v1", False), ("not a url", False), ("", False),
])
def test_what_counts_as_the_users_own_network(url, expected):
    assert own_network(url) is expected


def test_only_an_own_network_address_can_be_marked_local():
    ok = validate_settings_patch({"custom_providers": {"box": {
        "label": "Box", "base_url": "http://192.168.1.50:1234/v1", "needs_key": False, "local": True}}})
    assert ok["custom_providers"]["box"]["local"] is True
    for bad in ({"label": "X", "base_url": "https://api.together.xyz/v1", "local": True},
                {"label": "X", "base_url": "http://192.168.1.50:1234/v1", "local": "yes"}):
        with pytest.raises(ValueError):
            validate_settings_patch({"custom_providers": {"box": bad}})
    # Tampering with stored settings cannot turn a public service into a "local" one either.
    specs = {s.id: s for s in custom_specs({"custom_providers": {
        "mine": {"label": "Mine", "base_url": "http://192.168.1.50:1234/v1", "local": True},
        "unmarked": {"label": "U", "base_url": "http://192.168.1.50:1234/v1"},
        "liar": {"label": "L", "base_url": "https://api.together.xyz/v1", "local": True},
        "here": {"label": "H", "base_url": "http://127.0.0.1:9000/v1"}}})}
    assert (specs["mine"].local, specs["unmarked"].local, specs["liar"].local, specs["here"].local) == (True, False, False, True)


# -- a stand-in for LM Studio / Ollama on the other machine ---------------------------------------------------

class _QuietServer(ThreadingHTTPServer):
    """The standard server looks up this machine's network name when it starts; on macOS that lookup raises the
    "find devices on local networks" prompt, which then covers other apps. Nothing here needs the name."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


class _Server:
    """Answers the calls Jarvis makes to a local runtime. `flavour` decides which "what is loaded" API exists."""

    def __init__(self, flavour: str, models: list[str], loaded: list[str]):
        outer = self
        self.flavour, self.models, self.loaded, self.asked = flavour, models, loaded, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):  # keep test output quiet
                pass

            def _json(self, payload, status=200):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path == "/v1/models":
                    self._json({"object": "list", "data": [{"id": m, "object": "model"} for m in outer.models]})
                elif self.path == "/api/v0/models" and outer.flavour == "lmstudio":
                    self._json({"data": [{"id": m, "type": "llm", "state": "loaded" if m in outer.loaded else "not-loaded"}
                                         for m in outer.models]})
                elif self.path == "/api/ps" and outer.flavour == "ollama":
                    self._json({"models": [{"name": m} for m in outer.loaded]})
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):  # noqa: N802
                request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
                outer.asked.append(request.get("model"))
                chunk = {"id": "c", "object": "chat.completion.chunk", "model": request.get("model"),
                         "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hello from the other machine."},
                                      "finish_reason": None}]}
                done = {"id": "c", "object": "chat.completion.chunk", "model": request.get("model"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
                body = f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(done)}\n\ndata: [DONE]\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = _QuietServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server(request):
    flavour, models, loaded = request.param
    s = _Server(flavour, models, loaded)
    yield s
    s.close()


def _router(store, url: str) -> Router:
    store.update_settings({"custom_providers": {"box": {"label": "Box", "base_url": url, "needs_key": False, "local": True}},
                           "privacy_mode": "local"})
    return Router(store.get_settings, key_lookup=lambda pid: None)


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


@pytest.mark.parametrize("server", [("lmstudio", ["qwen-coder-7b", "gemma-26b", "llama-3b"], ["gemma-26b"]),
                                    ("ollama", ["llama3.2:3b", "qwen2.5:14b"], ["qwen2.5:14b"])], indirect=True)
async def test_the_model_already_loaded_on_the_other_machine_is_used_in_local_only_mode(store, server):
    router = _router(store, server.url)
    status = {s.id: s for s in await router.probe()}["box"]
    assert status.state == "ok" and status.local and status.model == server.loaded[0]
    assert status.bench == [] and server.asked == []  # the server's models were not swept by a speed test
    # Local-only mode refuses every cloud provider but allows this one, and a request reaches it.
    assert [r.provider for r in router.candidates()] == ["box"]
    text = ""
    async for event in router.stream("system", [{"role": "user", "content": "hi"}], []):
        if isinstance(event, Completion):
            text = event.text
    assert text == "Hello from the other machine." and server.asked == [server.loaded[0]]
    await router.aclose()


@pytest.mark.parametrize("server", [("other", ["only-model"], [])], indirect=True)
async def test_a_plain_server_with_one_model_just_works(store, server):
    router = _router(store, server.url)
    status = {s.id: s for s in await router.probe()}["box"]
    assert (status.state, status.model) == ("ok", "only-model")
    await router.aclose()


@pytest.mark.parametrize("server", [("lmstudio", ["qwen-coder-7b", "gemma-26b"], [])], indirect=True)
async def test_with_nothing_loaded_the_user_names_the_model(store, server):
    router = _router(store, server.url)
    hub = Hub("t" * 32, store=store, router=router)
    status = {s.id: s for s in await router.probe()}["box"]
    assert status.state == "no_model" and "2 models and none loaded" in status.detail and server.asked == []
    switch = REGISTRY["model_switch"]
    out = await switch.handler(switch.args_model(target="use the qwen coder model"))
    assert out["in_use"]["agent"] == {"provider": "Box", "model": "qwen-coder-7b", "for": "acting with tools"}
    assert store.get_settings()["models"]["box"] == "qwen-coder-7b"
    await router.aclose()


@pytest.mark.parametrize("server", [("lmstudio", ["a", "b"], ["b"])], indirect=True)
async def test_loaded_models_is_only_asked_of_local_servers(server):
    cloud = OpenAICompatProvider(ProviderSpec("x", "X", "openai", server.url, False, False), None)
    local = OpenAICompatProvider(ProviderSpec("y", "Y", "openai", server.url, True, False), None)
    assert await cloud.loaded_models() == [] and await local.loaded_models() == ["b"]
    await cloud.aclose()
    await local.aclose()


def test_an_unmarked_network_address_stays_a_cloud_endpoint(store):
    store.update_settings({"custom_providers": {"box": {"label": "Box", "base_url": "http://192.168.1.50:1234/v1"}},
                           "privacy_mode": "local"})
    assert PROVIDER_BY_ID.get("box") is None
    assert {s.id: s.local for s in custom_specs(store.get_settings())} == {"box": False}
