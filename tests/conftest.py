"""The tests of the original project were written for its defaults, where cloud models are allowed and come first.
Our own defaults (local only) are tested in test_work.py."""

import pytest

from jarvis import models, work
from jarvis.config import DEFAULT_SETTINGS
from jarvis.orchestrator import Orchestrator
from jarvis.providers import ollama_native
from jarvis.store import Store

ORIGINAL_ORDER = ["anthropic", "openai", "gemini", "nvidia", "openrouter", "groq", "lmstudio", "ollama"]


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


async def _nothing(self):
    pass


@pytest.fixture(autouse=True)
def original_defaults(request, monkeypatch):
    monkeypatch.setattr(ollama_native.SERVER, "start", lambda: False)  # a test never starts a program of the owner
    monkeypatch.setattr(models, "fetch", lambda *a: None)  # or downloads 600 MB because it turned the voice on
    monkeypatch.setattr(work, "known_names", list)  # and never looks through the owner's projects
    if request.module.__name__ != "test_work":
        monkeypatch.setattr(Orchestrator, "warm_up", _nothing)  # their prepared answers are for the requests
        monkeypatch.setitem(DEFAULT_SETTINGS["background"], "wake_when_closed", True)
        monkeypatch.setitem(DEFAULT_SETTINGS, "tool_selection", "auto")
        monkeypatch.setitem(DEFAULT_SETTINGS, "privacy_mode", "hybrid")
        monkeypatch.setitem(DEFAULT_SETTINGS["routing"], "order", ORIGINAL_ORDER)
