"""The tests of the original project were written for its defaults, where cloud models are allowed and come first.
Our own defaults (local only) are tested in test_work.py."""

import pytest

from jarvis.config import DEFAULT_SETTINGS
from jarvis.providers import ollama_native

ORIGINAL_ORDER = ["anthropic", "openai", "gemini", "nvidia", "openrouter", "groq", "lmstudio", "ollama"]


@pytest.fixture(autouse=True)
def original_defaults(request, monkeypatch):
    monkeypatch.setattr(ollama_native.SERVER, "start", lambda: False)  # a test never starts a program of the owner
    if request.module.__name__ != "test_work":
        monkeypatch.setitem(DEFAULT_SETTINGS, "privacy_mode", "hybrid")
        monkeypatch.setitem(DEFAULT_SETTINGS["routing"], "order", ORIGINAL_ORDER)
