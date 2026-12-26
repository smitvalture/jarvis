"""Channel connectors: Slack and Discord pulls against canned API answers, and the parsers for push-only services."""

from __future__ import annotations

import asyncio
import logging
import time

import httpx
import pytest

from jarvis import channels
from jarvis.tools import inbox_tools

SLACK_TOKEN = "slack-user-token-not-real-0000"
DISCORD_TOKEN = "discord-bot-token-secretsecretsecret"


@pytest.fixture
def box(monkeypatch, tmp_path):
    """An empty inbox, an empty key store and a recorder for every request the connectors make."""
    state = {"keys": {}, "calls": [], "handler": None}
    monkeypatch.setattr(inbox_tools, "_DB", tmp_path / "inbox.db")
    monkeypatch.setattr(channels, "_STATE", tmp_path / "channels.json")
    monkeypatch.setattr(channels.secrets, "get_key", lambda name: state["keys"].get(name))

    def factory(base_url, headers):
        def handle(request: httpx.Request) -> httpx.Response:
            state["calls"].append((request.url.path, dict(request.url.params), request.headers.get("authorization", "")))
            return state["handler"](request)

        return httpx.Client(base_url=base_url, headers=headers, transport=httpx.MockTransport(handle))

    monkeypatch.setattr(channels, "client_factory", factory)
    return state


def test_every_channel_is_listed_and_none_is_configured_without_tokens(box):
    listed = channels.connectors()
    assert [c["id"] for c in listed][:2] == ["slack", "discord"] and {"whatsapp", "sms", "line"} <= {c["id"] for c in listed}
    assert all(set(c) == {"id", "label", "kind", "configured", "verified", "needs", "last_sync", "error"} for c in listed)
    assert not any(c["configured"] for c in listed) and all(c["needs"] for c in listed)
    assert channels.sync_configured() == [] and box["calls"] == []
    box["keys"] = {"slack_token": SLACK_TOKEN}
    assert [c["id"] for c in channels.connectors() if c["configured"]] == ["slack"]


def test_push_only_channels_can_never_be_configured_and_say_why(box):
    box["keys"] = {"whatsapp_token": "x" * 20, "line_token": "y" * 20}
    slots = {c["id"]: c for c in channels.connectors()}
    assert not slots["whatsapp"]["configured"] and "webhook" in slots["whatsapp"]["needs"]
    assert not slots["line"]["configured"] and not slots["sms"]["configured"]


# -- Slack --------------------------------------------------------------------------------------------

def slack_api(history: dict[str, list[dict]], limited: set[str] | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if limited and method in limited:
            return httpx.Response(429, headers={"Retry-After": "17"}, json={"ok": False, "error": "ratelimited"})
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "user_id": "UME"})
        if method == "conversations.list":
            return httpx.Response(200, json={"ok": True, "channels": [
                {"id": "C1", "name": "general", "is_member": True},
                {"id": "C9", "name": "random", "is_member": False},
                {"id": "D1", "is_im": True}]})
        if method == "conversations.history":
            oldest = float(request.url.params.get("oldest", "0"))
            rows = [m for m in history.get(request.url.params["channel"], []) if float(m["ts"]) > oldest]
            return httpx.Response(200, json={"ok": True, "messages": rows})
        if method == "users.info":
            return httpx.Response(200, json={"ok": True, "user": {"real_name": {"U1": "Priya Shah", "U2": "Dev Rao"}[request.url.params["user"]]}})
        return httpx.Response(404)

    return handle


def test_slack_files_new_messages_keeps_cursors_and_does_not_duplicate(box):
    now = time.time()
    history = {
        "D1": [{"ts": f"{now - 60:.6f}", "user": "U1", "text": "lunch at one?"},
               {"ts": f"{now - 50:.6f}", "user": "UME", "text": "sure"}],
        "C1": [{"ts": f"{now - 40:.6f}", "user": "U2", "text": "<@UME> can you review the deck"},
               {"ts": f"{now - 30:.6f}", "user": "U2", "subtype": "channel_join", "text": "joined"}],
        "C9": [{"ts": f"{now - 20:.6f}", "user": "U2", "text": "not a member here"}],
    }
    box["keys"] = {"slack_token": SLACK_TOKEN}
    box["handler"] = slack_api(history)
    first = channels.sync_configured()
    assert first == [{"channel": "slack", "ok": True, "new": 2, "checked": 3, "error": ""}]
    rows = {m["sender"]: m for m in inbox_tools.listing(channel="slack")}
    assert rows["Priya Shah"]["subject"] == "direct message" and rows["Priya Shah"]["priority"] == "normal"
    assert rows["Dev Rao"]["subject"] == "#general" and rows["Dev Rao"]["priority"] == "high"  # named directly
    assert all(auth == f"Bearer {SLACK_TOKEN}" for _path, _params, auth in box["calls"])
    asked = [params["channel"] for path, params, _ in box["calls"] if path.endswith("conversations.history")]
    assert asked == ["D1", "C1"]  # direct messages first; channels the user has not joined are skipped

    box["calls"].clear()
    history["D1"].append({"ts": f"{now - 5:.6f}", "user": "U1", "text": "booked the table"})
    second = channels.sync_configured()
    assert (second[0]["new"], second[0]["checked"]) == (1, 1)  # only what arrived after the saved cursor
    assert not any(path.endswith("users.info") for path, _p, _a in box["calls"])  # names are remembered
    assert inbox_tools.counts()["unread_by_channel"] == {"slack": 3}
    assert channels.connectors()[0]["last_sync"] and channels.connectors()[0]["error"] == ""


def test_slack_rate_limit_and_api_errors_are_reported_without_the_token(box, caplog):
    box["keys"] = {"slack_token": SLACK_TOKEN}
    box["handler"] = slack_api({}, limited={"conversations.list"})
    with caplog.at_level(logging.DEBUG):
        result = channels.sync_configured()[0]
    assert result["ok"] is False and "17 seconds" in result["error"]
    box["handler"] = lambda request: httpx.Response(200, json={"ok": False, "error": "invalid_auth"})
    with caplog.at_level(logging.DEBUG):
        result = channels.sync_configured()[0]
    assert "invalid_auth" in result["error"]
    assert SLACK_TOKEN not in caplog.text and SLACK_TOKEN not in str(channels.connectors())
    assert SLACK_TOKEN not in channels.state_path().read_text("utf-8")


def test_a_sync_never_makes_more_than_its_budget_of_requests(box, monkeypatch):
    monkeypatch.setattr(channels, "MAX_CALLS", 6)
    many = [{"id": f"C{n}", "name": f"c{n}", "is_member": True} for n in range(50)]

    def handle(request):
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "user_id": "UME"})
        if method == "conversations.list":
            return httpx.Response(200, json={"ok": True, "channels": many})
        return httpx.Response(200, json={"ok": True, "messages": []})

    box["keys"] = {"slack_token": SLACK_TOKEN}
    box["handler"] = handle
    channels.sync_configured()
    assert len(box["calls"]) <= 6


# -- Discord ------------------------------------------------------------------------------------------

def discord_api(messages: dict[str, list[dict]], forbidden: set[str] = frozenset()):
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v10")
        if path == "/users/@me":
            return httpx.Response(200, json={"id": "999", "username": "jarvis-bot"})
        if path == "/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "1", "name": "Makers"}])
        if path == "/guilds/1/channels":
            return httpx.Response(200, json=[{"id": "11", "name": "general", "type": 0},
                                             {"id": "12", "name": "voice", "type": 2},
                                             {"id": "13", "name": "mods", "type": 0}])
        if path.endswith("/messages"):
            cid = path.split("/")[2]
            if cid in forbidden:
                return httpx.Response(403, json={"message": "Missing Access"})
            after = int(request.url.params.get("after", "0"))
            return httpx.Response(200, json=[m for m in messages.get(cid, []) if int(m["id"]) > after])
        return httpx.Response(404)

    return handle


def test_discord_reads_text_channels_skips_unreadable_ones_and_remembers_where_it_got_to(box):
    messages = {"11": [
        {"id": "1002", "content": "<@999> build is red", "timestamp": "2026-12-02T08:00:00+00:00",
         "author": {"id": "5", "username": "sam", "global_name": "Sam"}, "mentions": [{"id": "999"}]},
        {"id": "1001", "content": "morning all", "timestamp": "2026-12-02T07:00:00+00:00",
         "author": {"id": "6", "username": "lee"}, "mentions": []},
        {"id": "1000", "content": "I am the bot", "timestamp": "2026-12-02T06:00:00+00:00",
         "author": {"id": "999", "username": "jarvis-bot"}, "mentions": []}]}
    box["keys"] = {"discord_token": DISCORD_TOKEN}
    box["handler"] = discord_api(messages, forbidden={"13"})
    result = channels.sync_configured()[0]
    assert result == {"channel": "discord", "ok": True, "new": 2, "checked": 3, "error": ""}
    rows = {m["sender"]: m for m in inbox_tools.listing(channel="discord")}
    assert rows["Sam"]["priority"] == "high" and rows["Sam"]["subject"] == "Makers #general"
    assert rows["lee"]["preview"] == "morning all"
    assert all(auth == f"Bot {DISCORD_TOKEN}" for _p, _q, auth in box["calls"])
    assert not any("/channels/12/" in path for path, _q, _a in box["calls"])  # voice channels are not read

    box["calls"].clear()
    messages["11"].insert(0, {"id": "1003", "content": "fixed", "timestamp": "2026-12-02T09:00:00+00:00",
                              "author": {"id": "5", "username": "sam"}, "mentions": []})
    again = channels.sync_configured()[0]
    assert (again["new"], again["checked"]) == (1, 1)
    assert [q.get("after") for path, q, _a in box["calls"] if "/channels/11/" in path] == ["1002"]


def test_discord_bad_token_and_rate_limit(box):
    box["keys"] = {"discord_token": DISCORD_TOKEN}
    box["handler"] = lambda request: httpx.Response(401, json={"message": "401: Unauthorized"})
    assert "rejected the bot token" in channels.sync_configured()[0]["error"]
    box["handler"] = lambda request: httpx.Response(429, json={"retry_after": 4.2, "message": "rate limited"})
    result = channels.sync_configured()[0]
    assert result["ok"] is False and "4 seconds" in result["error"]
    assert DISCORD_TOKEN not in str(channels.connectors())


def test_one_failing_channel_does_not_stop_the_other(box):
    box["keys"] = {"slack_token": SLACK_TOKEN, "discord_token": DISCORD_TOKEN}

    def handle(request):
        if "slack.com" in request.url.host:
            raise httpx.ConnectError("no route")
        return discord_api({})(request)

    box["handler"] = handle
    results = {r["channel"]: r for r in channels.sync_configured()}
    assert results["slack"]["ok"] is False and "ConnectError" in results["slack"]["error"]
    assert results["discord"]["ok"] is True


# -- the inbox sync includes the channels -------------------------------------------------------------

def test_inbox_sync_all_reports_email_and_every_configured_channel(box, monkeypatch):
    import copy

    from jarvis.config import DEFAULT_SETTINGS
    from jarvis.tools import context

    monkeypatch.setattr(context, "settings", lambda: copy.deepcopy(DEFAULT_SETTINGS))
    box["keys"] = {"discord_token": DISCORD_TOKEN}
    box["handler"] = discord_api({"11": [{"id": "1", "content": "hello", "timestamp": "2026-12-02T08:00:00+00:00",
                                          "author": {"id": "5", "username": "sam"}, "mentions": []}]})
    result = asyncio.run(inbox_tools.sync_all())
    by_channel = {r["channel"]: r for r in result["results"]}
    assert set(by_channel) == {"email", "discord"}
    assert by_channel["email"]["ok"] is False and by_channel["discord"]["new"] == 1
    assert result["counts"]["unread_by_channel"] == {"discord": 1}
    assert inbox_tools.last_sync()["results"] == result["results"]


# -- more services: Teams, Matrix, Mattermost, Rocket.Chat, Zulip -----------------------------------------

SERVER = "https://chat.corp-example.org"


@pytest.fixture
def servers(box, monkeypatch):
    """Self-hosted addresses pass the public-address check without a DNS lookup."""
    checked = []
    import jarvis.tools.situation_tools as situation

    monkeypatch.setattr(situation, "check_url", lambda url: checked.append(url) or url)
    box["checked"] = checked
    return box


def test_listing_groups_sync_and_slot_and_puts_configured_first(box):
    rows = channels.connectors()
    kinds = [r["kind"] for r in rows]
    assert kinds == sorted(kinds, key=["sync", "slot"].index)
    by_id = {r["id"]: r for r in rows}
    assert {r["id"] for r in rows if r["kind"] == "sync"} == {"slack", "discord", "teams", "matrix", "mattermost", "rocketchat", "zulip"}
    assert {r["id"] for r in rows if r["kind"] == "slot"} == {"whatsapp", "sms", "line", "signal", "messenger", "instagram", "viber",
                                                               "googlechat", "imessage", "wechat", "kakaotalk", "jiochat"}
    assert all(r["needs"] for r in rows) and "work or school" in by_id["teams"]["needs"] and "RCS" in by_id["sms"]["label"]
    assert {r["id"] for r in rows} - {"sms"} <= set(inbox_tools.CHANNELS)
    box["keys"] = {"zulip_key": "k" * 20, "zulip_email": "me@example.org", "zulip_url": SERVER}
    assert channels.connectors()[0]["id"] == "zulip" and channels.connectors()[0]["configured"]
    box["keys"] = {"matrix_token": "t" * 20}  # the homeserver address is missing
    assert not {r["id"]: r for r in channels.connectors()}["matrix"]["configured"]


def test_teams_reads_chats_strips_html_and_does_not_repeat(box):
    box["keys"] = {"msgraph_token": "graph-token-secret-0123456789"}
    messages = [
        {"id": "m2", "messageType": "message", "createdDateTime": "2026-12-02T08:05:00Z", "from": {"user": {"id": "U2", "displayName": "Priya"}},
         "body": {"contentType": "html", "content": "<p>Can you <b>review</b> the deck?</p>"},
         "mentions": [{"mentioned": {"user": {"id": "ME"}}}]},
        {"id": "m1", "messageType": "message", "createdDateTime": "2026-12-02T08:00:00Z", "from": {"user": {"id": "ME", "displayName": "Me"}},
         "body": {"content": "my own message"}},
        {"id": "sys", "messageType": "systemEventMessage", "createdDateTime": "2026-12-02T07:00:00Z", "from": None, "body": {"content": "<systemEventMessage/>"}}]

    def handle(request):
        path = request.url.path
        if path.endswith("/me"):
            return httpx.Response(200, json={"id": "ME"})
        if path.endswith("/me/chats"):
            return httpx.Response(200, json={"value": [{"id": "19:abc@thread.v2", "chatType": "oneOnOne", "topic": None}]})
        return httpx.Response(200, json={"value": messages})

    box["handler"] = handle
    first = channels.sync_configured()[0]
    assert (first["channel"], first["ok"], first["new"], first["checked"]) == ("teams", True, 1, 2)
    row = inbox_tools.listing(channel="teams")[0]
    assert (row["sender"], row["preview"], row["priority"], row["subject"]) == ("Priya", "Can you review the deck?", "high", "direct message")
    assert all(auth == "Bearer graph-token-secret-0123456789" for _, _, auth in box["calls"])
    again = channels.sync_configured()[0]
    assert (again["new"], again["checked"]) == (0, 0)


def test_matrix_syncs_from_the_saved_position_and_names_rooms(servers):
    servers["keys"] = {"matrix_token": "syt_secret_matrix_token_000", "matrix_homeserver": SERVER}
    batches = {None: ("s1", [{"type": "m.room.message", "event_id": "$1", "sender": "@asha:example.org", "origin_server_ts": 1796200000000,
                             "content": {"msgtype": "m.text", "body": "ankit are you joining?"}},
                            {"type": "m.room.message", "event_id": "$2", "sender": "@ankit:example.org", "origin_server_ts": 1796200001000,
                             "content": {"body": "yes"}},
                            {"type": "m.room.member", "event_id": "$3", "sender": "@x:example.org", "content": {}}]),
               "s1": ("s2", [])}

    def handle(request):
        if request.url.path.endswith("/whoami"):
            return httpx.Response(200, json={"user_id": "@ankit:example.org"})
        nxt, events = batches[request.url.params.get("since")]
        return httpx.Response(200, json={"next_batch": nxt, "rooms": {"join": {"!r:example.org": {
            "state": {"events": [{"type": "m.room.name", "content": {"name": "Family"}}]}, "timeline": {"events": events}}}}})

    servers["handler"] = handle
    first = channels.sync_configured()[0]
    assert (first["ok"], first["new"], first["checked"]) == (True, 1, 2)
    row = inbox_tools.listing(channel="matrix")[0]
    assert (row["sender"], row["subject"], row["priority"]) == ("@asha:example.org", "Family", "high")  # named in the text
    assert channels.sync_configured()[0]["new"] == 0
    assert [p.get("since") for path, p, _ in servers["calls"] if path.endswith("/sync")] == [None, "s1"]
    assert servers["checked"] and all(u.startswith("https://") for u in servers["checked"])


def test_mattermost_rocketchat_and_zulip_parse_and_keep_cursors(servers):
    now_ms = int(time.time() * 1000)
    servers["keys"] = {"mattermost_token": "mm-token-secret-0000000000", "mattermost_url": SERVER}

    def mattermost(request):
        path = request.url.path
        if path.endswith("/users/me"):
            return httpx.Response(200, json={"id": "me", "username": "ankit"})
        if path.endswith("/teams"):
            return httpx.Response(200, json=[{"id": "t1"}])
        if path.endswith("/channels"):
            return httpx.Response(200, json=[{"id": "c1", "type": "O", "display_name": "Town Square"}, {"id": "d1", "type": "D"}])
        if path.endswith("/users/u2"):
            return httpx.Response(200, json={"username": "priya"})
        if "/channels/c1/posts" in path:
            since = int(request.url.params["since"])
            posts = {"p1": {"id": "p1", "user_id": "u2", "message": "@ankit build is red", "create_at": now_ms - 5000},
                     "p0": {"id": "p0", "user_id": "u2", "message": "joined", "create_at": now_ms - 6000, "type": "system_join_channel"},
                     "pm": {"id": "pm", "user_id": "me", "message": "mine", "create_at": now_ms - 4000}}
            return httpx.Response(200, json={"order": list(posts), "posts": {k: v for k, v in posts.items() if v["create_at"] > since}})
        return httpx.Response(200, json={"order": [], "posts": {}})

    servers["handler"] = mattermost
    first = channels.sync_configured()[0]
    assert (first["channel"], first["ok"], first["new"], first["checked"]) == ("mattermost", True, 1, 2)
    row = inbox_tools.listing(channel="mattermost")[0]
    assert (row["sender"], row["subject"], row["priority"]) == ("priya", "~Town Square", "high")
    assert channels.sync_configured()[0]["checked"] == 0

    servers["keys"] = {"rocketchat_token": "rc-token-secret-00000000", "rocketchat_user_id": "ME1", "rocketchat_url": SERVER}

    def rocket(request):
        assert request.headers["x-auth-token"] == "rc-token-secret-00000000" and request.headers["x-user-id"] == "ME1"
        if request.url.path.endswith("subscriptions.get"):
            return httpx.Response(200, json={"update": [{"rid": "GENERAL", "t": "c", "name": "general"}, {"rid": "dm1", "t": "d", "name": "sam"}, {"rid": "x", "t": "l"}]})
        if request.url.path.endswith("im.history"):
            return httpx.Response(200, json={"messages": [
                {"_id": "r1", "msg": "lunch?", "ts": "2026-12-02T08:00:00.000Z", "u": {"_id": "u9", "username": "sam", "name": "Sam"}},
                {"_id": "r2", "msg": "", "t": "uj", "ts": "2026-12-02T07:00:00.000Z", "u": {"_id": "u9"}}]})
        return httpx.Response(200, json={"messages": []})

    servers["handler"] = rocket
    result = channels.sync_configured()[0]
    assert (result["channel"], result["ok"], result["new"]) == ("rocketchat", True, 1)
    assert inbox_tools.listing(channel="rocketchat")[0]["subject"] == "direct message"
    paths = [path.rsplit("/", 1)[-1] for path, _, _ in servers["calls"] if "rocket" not in path and path.startswith("/api/v1")]
    assert paths[:3] == ["subscriptions.get", "im.history", "channels.history"]  # direct messages first; type "l" skipped

    servers["keys"] = {"zulip_key": "zulip-api-key-secret-000", "zulip_email": "me@example.org", "zulip_url": SERVER}
    servers["calls"].clear()

    def zulip(request):
        assert request.headers["authorization"].startswith("Basic ")
        if request.url.params.get("anchor") == "newest":
            return httpx.Response(200, json={"result": "success", "messages": [
                {"id": 41, "sender_full_name": "Dev Bot", "sender_email": "bot@example.org", "type": "stream", "display_recipient": "eng",
                 "subject": "deploys", "content": "deploy finished", "timestamp": 1796200000, "flags": []},
                {"id": 42, "sender_full_name": "Me", "sender_email": "ME@example.org", "type": "private", "content": "note", "timestamp": 1796200001, "flags": []}]})
        return httpx.Response(200, json={"result": "success", "messages": []})

    servers["handler"] = zulip
    result = channels.sync_configured()[0]
    assert (result["channel"], result["new"], result["checked"]) == ("zulip", 1, 2)
    assert inbox_tools.listing(channel="zulip")[0]["subject"] == "#eng > deploys"
    channels.sync_configured()
    assert servers["calls"][-1][1]["anchor"] == "42" and servers["calls"][-1][1]["num_before"] == "0"


def test_server_addresses_must_be_https_and_public_and_never_leak(box, caplog):
    secret, private = "mm-token-secret-0000000000", "https://chat.internal-secret-host.example"
    box["keys"] = {"mattermost_token": secret, "mattermost_url": "http://chat.example.org"}
    assert "https://" in channels.sync_configured()[0]["error"]
    box["keys"]["mattermost_url"] = "https://127.0.0.1:8065"
    refused = channels.sync_configured()[0]
    assert refused["ok"] is False and "local network" in refused["error"] and box["calls"] == []

    import jarvis.tools.situation_tools as situation

    original = situation.check_url
    situation.check_url = lambda url: url
    try:
        box["keys"]["mattermost_url"] = private
        box["handler"] = lambda request: httpx.Response(500, text=f"boom {secret}")
        with caplog.at_level(logging.DEBUG, logger="jarvis"):
            failed = channels.sync_configured()[0]
        box["handler"] = lambda request: httpx.Response(401)
        denied = channels.sync_configured()[0]
    finally:
        situation.check_url = original
    listing = str(channels.connectors())
    for text in (str(failed), str(denied), listing, caplog.text):
        assert secret not in text and "internal-secret-host" not in text
    assert failed["ok"] is False and "mattermost_token" in denied["error"]
