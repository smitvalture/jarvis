"""A WhatsApp message is filled in, in the user's own app; nothing is sent by Jarvis."""

import pytest

from jarvis import host
from jarvis.tools import whatsapp_tools as wa
from jarvis.tools.registry import ToolError


async def test_the_chat_and_the_text_are_filled_in(monkeypatch):
    opened = []
    monkeypatch.setattr(host, "open_uri", opened.append)
    done = await wa.whatsapp_send(wa.WhatsAppSendArgs(to="+91 98765-43210", text="Hi Mom & Dad?\nसब ठीक"))
    assert opened[0].startswith("whatsapp://send?phone=919876543210&text=Hi%20Mom%20%26%20Dad%3F%0A") and not done["sent"]
    await wa.whatsapp_send(wa.WhatsAppSendArgs(text="hi"))  # only a name is known: the user picks the chat
    await wa.whatsapp_send_document(wa.WhatsAppDocArgs(document_url="https://example.com/a.pdf?x=1&phone=2", caption="Bill"))
    assert opened[1:] == ["whatsapp://send?text=hi", "whatsapp://send?text=Bill%0Ahttps%3A%2F%2Fexample.com%2Fa.pdf%3Fx%3D1%26phone%3D2"]
    with pytest.raises(ToolError, match="country code"):
        await wa.whatsapp_send(wa.WhatsAppSendArgs(to="Mom", text="hi"))

    def missing(uri):
        raise OSError("no app")

    monkeypatch.setattr(host, "open_uri", missing)
    with pytest.raises(ToolError, match="installed"):
        await wa.whatsapp_send(wa.WhatsAppSendArgs(text="hi"))
