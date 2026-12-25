"""Each computer has its own name: it answers to that one only, and leaves what is said to the other one alone."""

import pytest

from jarvis import wake
from jarvis.gateway import validate_settings_patch
from jarvis.voice_training import Trainer


@pytest.fixture
def named(monkeypatch):
    return lambda name: monkeypatch.setattr(wake, "_called", wake.called(name))


def test_only_the_own_name_wakes(named):
    named("Friday")
    for heard, request in (("Hey Friday, open Chrome.", "open Chrome"), ("Friday, what's my ping?", "what's my ping"),
                           ("What's the weather, Friday?", "What's the weather"), ("Fri day, open Chrome", "open Chrome"),
                           ("Fridey, open Chrome", "open Chrome"), ("Okay Friday", "")):
        assert wake.find_wake(heard) == (True, request), heard
    for heard in ("Hey Jarvis, open Chrome.", "Jarvis", "Remind me on Friday to call", "See you Friday", "a Friday off"):
        assert wake.find_wake(heard) == (False, ""), heard
    assert wake.says_stop("Friday, stop.") and not wake.says_stop("Friday, stop the music")
    assert not wake.match_wake("Hey Charles, open notepad", (), 0.0)[0]


def test_two_jarvises_are_told_apart(named):
    named("Jarvis Mac")
    assert wake.find_wake("Hey Jarvis Mac, open Chrome") == (True, "open Chrome")
    assert wake.find_wake("Jervis Mac, mute") == (True, "mute")
    for heard in ("Hey Jarvis, mute", "Hey Jarvis Windows, mute", "Hey Mac, mute"):
        assert not wake.find_wake(heard)[0], heard


def test_a_conversation_ends_when_the_other_one_is_called(named):
    named("Jarvis")
    assert wake.for_somebody_else("Hey Friday, open Chrome.") and wake.for_somebody_else("Hi Edith.")
    for mine in ("Hey Jarvis, open Chrome.", "Open Chrome.", "Hey, what about tomorrow?", "hey what about tomorrow", "Hey I'm back", ""):
        assert not wake.for_somebody_else(mine), mine
    named("Friday")
    assert wake.for_somebody_else("Jarvis, open Chrome.") and not wake.for_somebody_else("Friday, open Chrome.")


def test_which_names_can_be_listened_for():
    assert [wake.called(n) for n in ("J.A.R.V.I.S", "Miss Minutes", "Zoë", "HAL")] == ["jarvis", "miss minutes", "zoe", "hal"]
    for bad in ("Jarvis 2", "Al", "Hey", "Stop", "जार्विस", "one two three four", "<b>"):
        assert wake.called(bad) == "", bad
        with pytest.raises(ValueError):
            validate_settings_patch({"assistant_name": bad})
    assert wake.answer_to({}) == wake.answer_to({"assistant_name": "R2D2"}) == "jarvis"


def test_learned_spellings_stay_with_their_name(store):
    from jarvis.gateway import Hub

    hub = Hub("t" * 32, store=store)
    store.update_settings({"voice": {"wake_aliases": ["jar this"]}})
    for name, expected in (("Friday", []), ("Jarvis", ["jar this"])):
        patch = {"assistant_name": name}
        hub._rename(patch)
        assert patch["voice"]["wake_aliases"] == expected
        store.update_settings(patch)
    same = {"assistant_name": "J.A.R.V.I.S"}
    hub._rename(same)
    assert "voice" not in same


def test_training_uses_the_name():
    t = Trainer(name="Friday")
    assert t.sentence() == "Friday, good morning."
    t.offer(None, "Friday good morning")
    assert t.kept_sentences() == ["Friday, good morning."]
