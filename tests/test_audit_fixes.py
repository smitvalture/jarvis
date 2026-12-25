"""What the audit of 25 December 2026 found: memory that was not found again."""

import pytest

from jarvis.memory import MemoryStore


# -- memory ---------------------------------------------------------------------------------------

@pytest.fixture
def memory():
    m = MemoryStore(":memory:")
    m.remember("My broker is Rahul", "entity")
    m.remember("I prefer tea over coffee")
    m.remember("The car insurance ends in March")
    m.remember("Riya lives in flat 402")
    m.remember("ब्रोकर का नाम राहुल है")
    yield m
    m.close()


@pytest.mark.parametrize("question, found", [
    ("who is my broker?", "My broker is Rahul"),
    ("what's my broker's name", "My broker is Rahul"),
    ("do you know my brokers", "My broker is Rahul"),
    ("Do I like tea or coffee?", "I prefer tea over coffee"),
    ("when does the insurance for my car end", "The car insurance ends in March"),
    ("who lives in 402?", "Riya lives in flat 402"),
    ("मेरा ब्रोकर कौन है", "ब्रोकर का नाम राहुल है"),
])
def test_a_question_finds_the_memory(memory, question, found):
    assert [m["content"] for m in memory.search(question)][0] == found
    assert found in memory.context_for_model(question)


@pytest.mark.parametrize("question", ["what is it", "who are you?", "open the calculator", '"* OR (', "??"])
def test_other_words_bring_up_nothing(memory, question):
    assert memory.search(question) == []


def test_the_best_match_comes_first(memory):
    memory.remember("Tea shop on Main Street", importance=0.9)
    assert memory.search("tea or coffee")[0]["content"] == "I prefer tea over coffee"
