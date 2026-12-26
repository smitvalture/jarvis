"""The morning digest is personal."""

from types import SimpleNamespace

from jarvis import digest


async def test_the_digest_goes_to_telegram_only_when_it_is_clear_whose_it_is(monkeypatch):
    async def text(hub):
        return "Good morning"

    sent = []

    async def send(chat, words):
        sent.append((chat, words))

    monkeypatch.setattr(digest, "build_digest", text)
    for people in ({7}, {7, 8}, set()):
        await digest.deliver_digest(SimpleNamespace(telegram=SimpleNamespace(_allowed_ids=people, send=send)))
    assert sent == [("7", "Good morning")]
