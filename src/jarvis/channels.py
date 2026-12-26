"""Message channels that feed the unified inbox.

Slack, Discord, Microsoft Teams, Matrix, Mattermost, Rocket.Chat and Zulip are pulled with a token the user
stores in Settings → Keys ("sync"). The others (WhatsApp, SMS, LINE, Signal, Messenger, Instagram, Viber, Google Chat,
iMessage, WeChat, KakaoTalk, JioChat) only push messages to a public web address, live on the phone or have no way in.
They are listed as a "slot" that says so plainly instead of pretending to sync.

None of these could be exercised against a real account when they were written. `verified` records whether
the request and response shapes were checked against the service's published reference at the time.
Message text is outside content: it is stored for the inbox and never treated as instructions.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import secrets
from .config import DATA_DIR
from .tools import inbox_tools

log = logging.getLogger(__name__)

_STATE = DATA_DIR / "channels.json"
_lock = threading.Lock()
MAX_CALLS = 40  # per sync and connector: a ceiling on requests however many conversations there are
MAX_CONVERSATIONS = 25
FIRST_SYNC_LOOKBACK_S = 3 * 86400
TIMEOUT_S = 12.0

Result = dict[str, Any]
ClientFactory = Callable[[str, dict[str, str]], Any]


def _default_client(base_url: str, headers: dict[str, str]) -> Any:
    import httpx

    return httpx.Client(base_url=base_url, headers=headers, timeout=TIMEOUT_S)


client_factory: ClientFactory = _default_client  # tests replace this with a mocked transport


def _load_state() -> dict[str, Any]:
    try:
        data = json.loads(_STATE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict[str, Any]) -> None:
    _STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
    os.replace(tmp, _STATE)


def _result(channel: str, ok: bool, new: int = 0, checked: int = 0, error: str = "") -> Result:
    return {"channel": channel, "ok": ok, "new": new, "checked": checked, "error": error}


class RateLimited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rate limited for {retry_after:.0f} s")
        self.retry_after = retry_after


class _Budget:
    """Counts requests so one sync can never turn into hundreds of calls."""

    def __init__(self) -> None:
        self.left = MAX_CALLS

    def spend(self) -> bool:
        self.left -= 1
        return self.left >= 0


class Connector:
    id = ""
    label = ""
    key_names: tuple[str, ...] = ()
    needs = ""
    verified = False
    pulls = False  # False: a slot that only says why it can't be synced

    @property
    def kind(self) -> str:
        return "sync" if self.pulls else "slot"

    def configured(self) -> bool:
        return self.pulls and bool(self.key_names) and all(secrets.get_key(k) for k in self.key_names)

    def sync(self, limit: int = 30) -> Result:
        return _result(self.id, False, error=self.needs)


class SlackConnector(Connector):
    """Slack Web API with a user token.

    Reference checked: https://docs.slack.dev/reference/methods/conversations.history (GET, `channel`, `oldest`,
    `limit`; user-token scopes channels:history, groups:history, im:history, mpim:history; `ok` / `messages` /
    `error`; HTTP 429 with Retry-After). conversations.list, users.info and auth.test follow the same envelope.
    """

    id, label = "slack", "Slack"
    key_names = ("slack_token",)
    pulls = True
    verified = True
    needs = ("Create a Slack app for your workspace, give its user token the scopes channels:history, "
             "groups:history, im:history, mpim:history, channels:read, groups:read, im:read, mpim:read and "
             "users:read, install it, and paste the User OAuth Token (starts with xoxp-) into Settings → Keys "
             "as slack_token.")

    def _call(self, client: Any, method: str, budget: _Budget, **params: Any) -> dict[str, Any]:
        if not budget.spend():
            raise RuntimeError("request budget used up")
        response = client.get(f"/{method}", params={k: v for k, v in params.items() if v is not None})
        if response.status_code == 429:
            raise RateLimited(float(response.headers.get("Retry-After", "30") or 30))
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Slack said: {str(data.get('error', 'unknown error'))[:80]}")
        return data

    def sync(self, limit: int = 30) -> Result:
        token = secrets.get_key("slack_token")
        if not token:
            return _result(self.id, False, error=self.needs)
        state = _load_state()
        mine = state.setdefault("slack", {"cursors": {}, "users": {}})
        cursors, names = mine.setdefault("cursors", {}), mine.setdefault("users", {})
        budget, new, checked, error = _Budget(), 0, 0, ""
        client = client_factory("https://slack.com/api", {"Authorization": f"Bearer {token}"})
        try:
            me = self._call(client, "auth.test", budget).get("user_id", "")
            listed = self._call(client, "conversations.list", budget, types="im,mpim,public_channel,private_channel",
                                exclude_archived="true", limit=200).get("channels", [])
            # Direct messages first, then group messages, then channels the user has joined.
            wanted = [c for c in listed if c.get("is_im") or c.get("is_mpim") or c.get("is_member")]
            wanted.sort(key=lambda c: (not c.get("is_im"), not c.get("is_mpim")))
            for conv in wanted[:MAX_CONVERSATIONS]:
                cid = conv["id"]
                oldest = cursors.get(cid) or f"{time.time() - FIRST_SYNC_LOOKBACK_S:.6f}"
                try:
                    history = self._call(client, "conversations.history", budget, channel=cid, oldest=oldest,
                                         limit=min(limit, 100))
                except RuntimeError as exc:
                    if "budget" in str(exc):
                        break
                    error = error or str(exc)
                    continue
                latest = oldest
                for message in history.get("messages", []):
                    ts = str(message.get("ts", ""))
                    if not ts or message.get("subtype") in ("channel_join", "channel_leave", "bot_add"):
                        continue
                    checked += 1
                    latest = max(latest, ts, key=float)
                    author = str(message.get("user") or message.get("bot_id") or "")
                    if author == me:
                        continue
                    if author and author not in names and budget.left > 2:
                        try:
                            profile = self._call(client, "users.info", budget, user=author).get("user", {})
                            names[author] = profile.get("real_name") or profile.get("name") or author
                        except (RuntimeError, RateLimited):
                            names[author] = author
                    text = str(message.get("text", ""))
                    direct = bool(conv.get("is_im")) or (bool(me) and f"<@{me}>" in text)
                    where = "direct message" if conv.get("is_im") else f"#{conv.get('name', cid)}"
                    sender = names.get(author, author or "Slack")
                    mentioned = bool(me) and f"<@{me}>" in text  # being named outranks what the words say
                    _, created = inbox_tools.upsert(
                        "slack", sender, where, text, external_id=f"{cid}:{ts}",
                        priority="high" if mentioned else inbox_tools.classify(sender, where, text),
                        ts=float(ts), meta={"conversation": cid, "direct": direct})
                    new += created
                cursors[cid] = latest
        except RateLimited as exc:
            error = f"Slack asked Jarvis to wait {exc.retry_after:.0f} seconds; it will try again on the next sync."
        except Exception as exc:  # noqa: BLE001 - network and API errors become the connector's status
            error = _safe(exc)
        finally:
            _close(client)
        mine["last_sync"], mine["error"] = time.time(), error
        _save_state(state)
        return _result(self.id, not error, new, checked, error)


class DiscordConnector(Connector):
    """Discord HTTP API v10 with a bot token.

    Reference checked for the message object (id, channel_id, author, content, timestamp, mentions; `content`
    is empty without the Message Content intent): https://discord.com/developers/docs/resources/message.
    The list endpoints used here (GET /users/@me/guilds, /guilds/{id}/channels, /channels/{id}/messages?after=)
    were written from the published API and not re-read at the time, so the connector is marked unverified.
    """

    id, label = "discord", "Discord"
    key_names = ("discord_token",)
    pulls = True
    verified = False
    needs = ("Create a Discord application with a bot, turn on the Message Content intent, add the bot to the "
             "servers you want read, and paste the bot token into Settings → Keys as discord_token. Only "
             "servers the bot was added to can be read; your personal direct messages cannot.")
    _TEXT_CHANNELS = (0, 5)  # guild text and announcement channels

    def _call(self, client: Any, path: str, budget: _Budget, **params: Any) -> Any:
        if not budget.spend():
            raise RuntimeError("request budget used up")
        response = client.get(path, params=params or None)
        if response.status_code == 429:
            try:
                wait = float(response.json().get("retry_after", 30))
            except (ValueError, AttributeError):
                wait = float(response.headers.get("Retry-After", "30") or 30)
            raise RateLimited(wait)
        if response.status_code in (401, 403):
            raise PermissionError(path)
        response.raise_for_status()
        return response.json()

    def sync(self, limit: int = 30) -> Result:
        token = secrets.get_key("discord_token")
        if not token:
            return _result(self.id, False, error=self.needs)
        state = _load_state()
        mine = state.setdefault("discord", {"last_ids": {}})
        last_ids = mine.setdefault("last_ids", {})
        budget, new, checked, error = _Budget(), 0, 0, ""
        client = client_factory("https://discord.com/api/v10", {"Authorization": f"Bot {token}"})
        try:
            me = str(self._call(client, "/users/@me", budget).get("id", ""))
            channels: list[tuple[str, str, str]] = []
            for guild in self._call(client, "/users/@me/guilds", budget)[:10]:
                try:
                    listed = self._call(client, f"/guilds/{guild['id']}/channels", budget)
                except PermissionError:
                    continue
                channels += [(str(c["id"]), str(c.get("name", "")), str(guild.get("name", "")))
                             for c in listed if c.get("type") in self._TEXT_CHANNELS]
            for cid, name, guild_name in channels[:MAX_CONVERSATIONS]:
                params: dict[str, Any] = {"limit": min(limit, 100)}
                if last_ids.get(cid):
                    params["after"] = last_ids[cid]
                try:
                    messages = self._call(client, f"/channels/{cid}/messages", budget, **params)
                except PermissionError:
                    continue  # a channel the bot cannot read
                except RuntimeError:
                    break
                newest = int(last_ids.get(cid) or 0)
                for message in messages:
                    mid = str(message.get("id", ""))
                    if not mid.isdigit():
                        continue
                    checked += 1
                    newest = max(newest, int(mid))
                    author = message.get("author") or {}
                    if str(author.get("id", "")) == me:
                        continue
                    text = str(message.get("content", ""))
                    mentioned = any(str(m.get("id")) == me for m in message.get("mentions") or [])
                    sender = str(author.get("global_name") or author.get("username") or "Discord")
                    where = f"{guild_name} #{name}".strip()
                    _, created = inbox_tools.upsert(
                        "discord", sender, where, text, external_id=mid,
                        priority="high" if mentioned else inbox_tools.classify(sender, where, text),
                        ts=_iso_ts(message.get("timestamp")), meta={"channel": cid, "mentioned": mentioned})
                    new += created
                if newest:
                    last_ids[cid] = str(newest)
        except RateLimited as exc:
            error = f"Discord asked Jarvis to wait {exc.retry_after:.0f} seconds; it will try again on the next sync."
        except PermissionError:
            error = "Discord rejected the bot token. Check discord_token in Settings → Keys."
        except Exception as exc:  # noqa: BLE001
            error = _safe(exc)
        finally:
            _close(client)
        mine["last_sync"], mine["error"] = time.time(), error
        _save_state(state)
        return _result(self.id, not error, new, checked, error)


def _plain(html_text: Any) -> str:
    """Message bodies that arrive as HTML (Teams) → text."""
    import html as html_mod
    import re

    return " ".join(html_mod.unescape(re.sub(r"(?s)<[^>]+>", " ", str(html_text or ""))).split())


def check_server(url: str) -> str:
    """A self-hosted server's address from the key vault: https only, and a public host.

    A stored address must not be a way to make Jarvis call services on this computer or the home network.
    """
    from urllib.parse import urlparse

    from .errors import ToolError
    from .tools import situation_tools

    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ToolError("The server address must start with https://.")
    situation_tools.check_url(f"https://{parsed.netloc}")
    return f"https://{parsed.netloc}{parsed.path.rstrip('/')}"


class _Pull(Connector):
    """Shared plumbing for token-based pulls: a request budget, rate-limit handling and saved cursors."""

    pulls = True
    service = ""  # the name used in messages to the user
    url_key = ""  # vault name holding a self-hosted server's address, when the service has one

    def _get(self, client: Any, path: str, budget: _Budget, **params: Any) -> Any:
        if not budget.spend():
            raise RuntimeError("request budget used up")
        response = client.get(path, params={k: v for k, v in params.items() if v is not None} or None)
        if response.status_code == 429:
            raise RateLimited(float(response.headers.get("Retry-After", "30") or 30))
        if response.status_code in (401, 403):
            raise PermissionError(path)
        response.raise_for_status()
        return response.json()

    def _base(self) -> str:
        return check_server(secrets.get_key(self.url_key) or "")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {secrets.get_key(self.key_names[0]) or ''}"}

    def _pull(self, client: Any, mine: dict[str, Any], budget: _Budget, limit: int) -> tuple[int, int]:
        raise NotImplementedError

    def sync(self, limit: int = 30) -> Result:
        if not all(secrets.get_key(k) for k in self.key_names):
            return _result(self.id, False, error=self.needs)
        state = _load_state()
        mine = state.setdefault(self.id, {})
        new = checked = 0
        error = base = ""
        client = None
        try:
            base = self._base() if self.url_key else self.BASE  # type: ignore[attr-defined]
            client = client_factory(base, self._headers())
            new, checked = self._pull(client, mine, _Budget(), limit)
        except RateLimited as exc:
            error = f"{self.service} asked Jarvis to wait {exc.retry_after:.0f} seconds; it will try again on the next sync."
        except PermissionError:
            error = f"{self.service} rejected the token. Check {self.key_names[0]} in Settings → Keys."
        except Exception as exc:  # noqa: BLE001 - network, address and API errors become the connector's status
            error = _safe(exc)
        finally:
            if client is not None:
                _close(client)
        if self.url_key:  # a self-hosted server's address is the user's own business: keep it out of statuses
            for private in {base, base.split("://")[-1].split("/")[0], secrets.get_key(self.url_key) or ""} - {""}:
                error = error.replace(private, "[server]")
        mine["last_sync"], mine["error"] = time.time(), error
        _save_state(state)
        return _result(self.id, not error, new, checked, error)

    def _file(self, sender: str, where: str, text: str, external_id: str, ts: float, *, mentioned: bool = False,
              meta: dict[str, Any] | None = None) -> bool:
        _, created = inbox_tools.upsert(
            self.id, sender or self.service, where, text, external_id=external_id,
            priority="high" if mentioned else inbox_tools.classify(sender, where, text), ts=ts, meta=meta or {})
        return created


class TeamsConnector(_Pull):
    """Microsoft Teams chats through Microsoft Graph.

    Reference checked for messages: https://learn.microsoft.com/en-us/graph/api/chat-list-messages
    (GET /chats/{id}/messages, `$top` up to 50, delegated permission Chat.Read, work or school accounts only;
    personal Microsoft accounts are not supported). GET /me and GET /me/chats were written from the same reference
    and not re-read, so the connector is marked unverified.
    """

    id, label, service = "teams", "Microsoft Teams", "Microsoft Teams"
    key_names = ("msgraph_token",)
    BASE = "https://graph.microsoft.com/v1.0"
    needs = ("A Microsoft Graph access token for your work or school account with the delegated permissions "
             "Chat.Read and User.Read, pasted into Settings → Keys as msgraph_token. Graph tokens last about an "
             "hour, so this suits occasional catch-up unless something refreshes the token. Personal Microsoft "
             "accounts cannot read Teams chats.")

    def _pull(self, client: Any, mine: dict[str, Any], budget: _Budget, limit: int) -> tuple[int, int]:
        cursors = mine.setdefault("cursors", {})
        me = str(self._get(client, "/me", budget).get("id", ""))
        chats = self._get(client, "/me/chats", budget, **{"$top": MAX_CONVERSATIONS}).get("value", [])
        new = checked = 0
        for chat in chats[:MAX_CONVERSATIONS]:
            cid = str(chat.get("id", ""))
            if not cid:
                continue
            try:
                messages = self._get(client, f"/chats/{cid}/messages", budget, **{"$top": min(limit, 50)}).get("value", [])
            except RuntimeError:
                break
            seen = cursors.get(cid, "")
            newest = seen
            for message in messages:
                stamp = str(message.get("createdDateTime", ""))
                if not message.get("id") or message.get("messageType", "message") != "message" or (seen and stamp <= seen):
                    continue
                checked += 1
                newest = max(newest, stamp)
                author = ((message.get("from") or {}).get("user") or {})
                if str(author.get("id", "")) == me:
                    continue
                text = _plain((message.get("body") or {}).get("content"))
                mentioned = any(str(((m.get("mentioned") or {}).get("user") or {}).get("id")) == me
                                for m in message.get("mentions") or [])
                where = str(chat.get("topic") or ("direct message" if chat.get("chatType") == "oneOnOne" else "group chat"))
                new += self._file(str(author.get("displayName") or "Teams"), where, text, f"{cid}:{message['id']}",
                                  _iso_ts(stamp), mentioned=mentioned, meta={"chat": cid})
            if newest:
                cursors[cid] = newest
        return new, checked


class MatrixConnector(_Pull):
    """Matrix (Element and other clients) through the client-server API.

    Written from https://spec.matrix.org/latest/client-server-api/ (GET /_matrix/client/v3/sync with `since`,
    `timeout` and a timeline-limiting `filter`; GET /_matrix/client/v3/account/whoami). The endpoint list was
    opened, the response fields were not re-read. End-to-end encrypted rooms cannot be read this way.
    """

    id, label, service = "matrix", "Matrix / Element", "The Matrix server"
    key_names = ("matrix_token", "matrix_homeserver")
    url_key = "matrix_homeserver"
    needs = ("Your homeserver address (for example https://matrix.org) saved in Settings → Keys as "
             "matrix_homeserver, and an access token (Element → Settings → Help & About → Access Token) saved as "
             "matrix_token. Encrypted rooms cannot be read; only https servers on the public internet are allowed.")

    def _pull(self, client: Any, mine: dict[str, Any], budget: _Budget, limit: int) -> tuple[int, int]:
        names = mine.setdefault("rooms", {})
        me = str(self._get(client, "/_matrix/client/v3/account/whoami", budget).get("user_id", ""))
        timeline = json.dumps({"room": {"timeline": {"limit": min(limit, 50)}}, "presence": {"types": []}})
        data = self._get(client, "/_matrix/client/v3/sync", budget, since=mine.get("since"), timeout=0, filter=timeline)
        new = checked = 0
        for room_id, room in ((data.get("rooms") or {}).get("join") or {}).items():
            events = ((room.get("state") or {}).get("events") or []) + ((room.get("timeline") or {}).get("events") or [])
            for event in events:
                if event.get("type") == "m.room.name" and (event.get("content") or {}).get("name"):
                    names[room_id] = str(event["content"]["name"])[:80]
            for event in (room.get("timeline") or {}).get("events") or []:
                if event.get("type") != "m.room.message" or not event.get("event_id"):
                    continue
                checked += 1
                sender = str(event.get("sender", ""))
                if sender == me:
                    continue
                text = str((event.get("content") or {}).get("body") or "")
                local = me.split(":")[0].lstrip("@") if me else ""
                mentioned = bool(local) and local.lower() in text.lower()
                new += self._file(sender, names.get(room_id, "room"), text, str(event["event_id"]),
                                  float(event.get("origin_server_ts") or time.time() * 1000) / 1000, mentioned=mentioned,
                                  meta={"room": room_id})
        if data.get("next_batch"):
            mine["since"] = str(data["next_batch"])
        return new, checked


class MattermostConnector(_Pull):
    """Mattermost with a personal access token. Written from https://api.mattermost.com/ (API v4: users/me,
    users/{id}/teams, users/{id}/teams/{team}/channels, channels/{id}/posts?since=); not re-read when written."""

    id, label, service = "mattermost", "Mattermost", "Mattermost"
    key_names = ("mattermost_token", "mattermost_url")
    url_key = "mattermost_url"
    needs = ("Your server's address saved in Settings → Keys as mattermost_url, and a personal access token "
             "(Profile → Security → Personal Access Tokens; an admin may need to enable them) saved as mattermost_token.")

    def _pull(self, client: Any, mine: dict[str, Any], budget: _Budget, limit: int) -> tuple[int, int]:
        cursors, users = mine.setdefault("cursors", {}), mine.setdefault("users", {})
        me_obj = self._get(client, "/api/v4/users/me", budget)
        me, handle = str(me_obj.get("id", "")), str(me_obj.get("username", ""))
        channels: list[dict[str, Any]] = []
        for team in self._get(client, f"/api/v4/users/{me}/teams", budget)[:5]:
            channels += self._get(client, f"/api/v4/users/{me}/teams/{team['id']}/channels", budget)
        channels.sort(key=lambda c: c.get("type") not in ("D", "G"))  # direct and group messages first
        new = checked = 0
        first = int((time.time() - FIRST_SYNC_LOOKBACK_S) * 1000)
        seen_ids: set[str] = set()
        for channel in channels[:MAX_CONVERSATIONS]:
            cid = str(channel.get("id", ""))
            if not cid or cid in seen_ids:
                continue
            seen_ids.add(cid)
            since = int(cursors.get(cid) or first)
            try:
                page = self._get(client, f"/api/v4/channels/{cid}/posts", budget, since=since)
            except RuntimeError:
                break
            newest = since
            for post in (page.get("posts") or {}).values():
                created = int(post.get("create_at") or 0)
                if not post.get("id") or created <= since or post.get("type"):
                    continue  # system posts (joins, header changes) carry a type
                checked += 1
                newest = max(newest, created)
                author = str(post.get("user_id", ""))
                if author == me:
                    continue
                if author and author not in users and budget.left > 2:
                    try:
                        users[author] = str(self._get(client, f"/api/v4/users/{author}", budget).get("username") or author)
                    except (RuntimeError, PermissionError):
                        users[author] = author
                text = str(post.get("message", ""))
                direct = channel.get("type") == "D"
                where = "direct message" if direct else f"~{channel.get('display_name') or channel.get('name') or cid}"
                new += self._file(users.get(author, author), where, text, str(post["id"]), created / 1000,
                                  mentioned=bool(handle) and f"@{handle}" in text, meta={"channel": cid, "direct": direct})
            cursors[cid] = newest
        return new, checked


class RocketChatConnector(_Pull):
    """Rocket.Chat with a personal access token. Written from https://developer.rocket.chat/apidocs
    (subscriptions.get, im.history / groups.history / channels.history with `oldest`); not re-read when written."""

    id, label, service = "rocketchat", "Rocket.Chat", "Rocket.Chat"
    key_names = ("rocketchat_token", "rocketchat_user_id", "rocketchat_url")
    url_key = "rocketchat_url"
    needs = ("Your server's address saved in Settings → Keys as rocketchat_url, and a personal access token from "
             "My Account → Personal Access Tokens: save the token as rocketchat_token and the user id shown with "
             "it as rocketchat_user_id.")
    _HISTORY = {"d": "im.history", "p": "groups.history", "c": "channels.history"}

    def _headers(self) -> dict[str, str]:
        return {"X-Auth-Token": secrets.get_key("rocketchat_token") or "", "X-User-Id": secrets.get_key("rocketchat_user_id") or ""}

    def _pull(self, client: Any, mine: dict[str, Any], budget: _Budget, limit: int) -> tuple[int, int]:
        cursors = mine.setdefault("cursors", {})
        me = secrets.get_key("rocketchat_user_id") or ""
        rooms = self._get(client, "/api/v1/subscriptions.get", budget).get("update", [])
        rooms.sort(key=lambda r: r.get("t") != "d")
        first = datetime.fromtimestamp(time.time() - FIRST_SYNC_LOOKBACK_S).astimezone().isoformat()
        new = checked = 0
        for room in rooms[:MAX_CONVERSATIONS]:
            rid, method = str(room.get("rid", "")), self._HISTORY.get(str(room.get("t", "")))
            if not rid or not method:
                continue
            try:
                page = self._get(client, f"/api/v1/{method}", budget, roomId=rid, oldest=cursors.get(rid) or first,
                                 count=min(limit, 100))
            except RuntimeError:
                break
            newest = cursors.get(rid, "")
            for message in page.get("messages", []):
                stamp = str(message.get("ts", ""))
                if not message.get("_id") or message.get("t"):
                    continue  # system messages carry a type
                checked += 1
                newest = max(newest, stamp)
                author = message.get("u") or {}
                if str(author.get("_id", "")) == me:
                    continue
                text = str(message.get("msg", ""))
                mentioned = any(str(m.get("_id")) == me for m in message.get("mentions") or [])
                where = "direct message" if room.get("t") == "d" else f"#{room.get('fname') or room.get('name') or rid}"
                new += self._file(str(author.get("name") or author.get("username") or ""), where, text,
                                  str(message["_id"]), _iso_ts(stamp), mentioned=mentioned, meta={"room": rid})
            if newest:
                cursors[rid] = newest
        return new, checked


class ZulipConnector(_Pull):
    """Zulip with an API key. Written from https://zulip.com/api/get-messages (GET /api/v1/messages with `anchor`,
    `num_before`, `num_after`, `apply_markdown`; HTTP basic auth with the account's email and API key); the page
    was opened but its parameter table was not read through."""

    id, label, service = "zulip", "Zulip", "Zulip"
    key_names = ("zulip_key", "zulip_email", "zulip_url")
    url_key = "zulip_url"
    needs = ("Your organisation's address saved in Settings → Keys as zulip_url, your account email as zulip_email "
             "and your API key (Personal settings → Account & privacy → API key) as zulip_key.")

    def _headers(self) -> dict[str, str]:
        import base64

        pair = f"{secrets.get_key('zulip_email') or ''}:{secrets.get_key('zulip_key') or ''}"
        return {"Authorization": "Basic " + base64.b64encode(pair.encode()).decode()}

    def _pull(self, client: Any, mine: dict[str, Any], budget: _Budget, limit: int) -> tuple[int, int]:
        me = (secrets.get_key("zulip_email") or "").lower()
        last = mine.get("last_id")
        params: dict[str, Any] = {"apply_markdown": "false", "narrow": "[]"}
        if last:
            params.update(anchor=last, num_before=0, num_after=min(limit, 100), include_anchor="false")
        else:
            params.update(anchor="newest", num_before=min(limit, 100), num_after=0)
        data = self._get(client, "/api/v1/messages", budget, **params)
        if data.get("result") not in (None, "success"):
            raise RuntimeError(f"Zulip said: {str(data.get('msg', 'unknown error'))[:80]}")
        new = checked = 0
        newest = int(last or 0)
        for message in data.get("messages", []):
            mid = message.get("id")
            if not isinstance(mid, int):
                continue
            checked += 1
            newest = max(newest, mid)
            if str(message.get("sender_email", "")).lower() == me:
                continue
            private = message.get("type") == "private"
            where = "direct message" if private else f"#{message.get('display_recipient')} > {message.get('subject', '')}"
            flags = message.get("flags") or []
            new += self._file(str(message.get("sender_full_name") or ""), where, str(message.get("content", "")),
                              str(mid), float(message.get("timestamp") or time.time()),
                              mentioned="mentioned" in flags, meta={"direct": private})
        if newest:
            mine["last_id"] = newest
        return new, checked


class WhatsAppSlot(Connector):
    id, label = "whatsapp", "WhatsApp"
    needs = ("WhatsApp only delivers incoming messages to a public https address (a webhook), which Jarvis does "
             "not have, so it cannot be synced from this computer. Writing a message still works.")


class SmsSlot(Connector):
    id, label = "sms", "SMS / RCS"
    needs = ("Text and RCS messages live on the phone. They appear here only when a connected tool files them.")


class LineSlot(Connector):
    id, label = "line", "LINE"
    needs = ("LINE only delivers messages to a public https address (a webhook) for an Official Account, which "
             "Jarvis does not have, so it cannot be synced from this computer.")


class SignalSlot(Connector):
    id, label = "signal", "Signal"
    needs = "Signal has no official API, so it cannot be synced. It stays on the phone."


class MetaSlot(Connector):
    needs = ("Meta only delivers these messages to a public https address (a webhook) for a Page or professional "
             "account, which Jarvis does not have, so they cannot be synced.")


class MessengerSlot(MetaSlot):
    id, label = "messenger", "Facebook Messenger"


class InstagramSlot(MetaSlot):
    id, label = "instagram", "Instagram direct messages"


class ViberSlot(Connector):
    id, label = "viber", "Viber"
    needs = ("Viber delivers messages only to a bot's public https webhook, which Jarvis does not have, "
             "so it cannot be synced.")


class GoogleChatSlot(Connector):
    id, label = "googlechat", "Google Chat"
    needs = ("Reading Google Chat needs a Google Cloud project with the Chat API configured and a sign-in flow "
             "Jarvis does not have yet, so it cannot be synced. Messages can be filed by a connected tool.")


class IMessageSlot(Connector):
    id, label = "imessage", "iMessage"
    needs = "iMessage can only be read on Apple devices; there is no service to sync from. On Windows it stays on the phone."


class WeChatSlot(Connector):
    id, label = "wechat", "WeChat"
    needs = "WeChat offers no API for personal accounts, so it cannot be synced."


class KakaoSlot(Connector):
    id, label = "kakaotalk", "KakaoTalk"
    needs = "KakaoTalk offers no API for reading personal chats, so it cannot be synced."


class JioChatSlot(Connector):
    id, label = "jiochat", "JioChat"
    needs = "JioChat offers no API for reading personal chats, so it cannot be synced."


_CONNECTORS: tuple[Connector, ...] = (
    SlackConnector(), DiscordConnector(), TeamsConnector(), MatrixConnector(), MattermostConnector(),
    RocketChatConnector(), ZulipConnector(),
    WhatsAppSlot(), SmsSlot(), LineSlot(), SignalSlot(), MessengerSlot(), InstagramSlot(), ViberSlot(),
    GoogleChatSlot(), IMessageSlot(), WeChatSlot(), KakaoSlot(), JioChatSlot())


def _safe(exc: Exception) -> str:
    """An error fit to show: the kind of failure, with any secret masked."""
    return secrets.redact(f"{type(exc).__name__}: {str(exc)[:160]}")


def _close(client: Any) -> None:
    try:
        client.close()
    except Exception:  # noqa: BLE001
        pass


def _iso_ts(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def connectors() -> list[dict[str, Any]]:
    """Every channel with whether it is set up, for Settings and the Desk."""
    state = _load_state()
    out = []
    for c in _CONNECTORS:
        mine = state.get(c.id) or {}
        at = mine.get("last_sync")
        out.append({"id": c.id, "label": c.label, "kind": c.kind, "configured": c.configured(), "verified": c.verified,
                    "needs": c.needs,
                    "last_sync": datetime.fromtimestamp(at).isoformat(timespec="seconds") if at else None,
                    "error": str(mine.get("error", ""))})
    rank = {"sync": 0, "slot": 1}
    out.sort(key=lambda row: (not row["configured"], rank[row["kind"]]))  # stable: each group keeps the order above
    return out


def sync_configured(limit: int = 30) -> list[Result]:
    """Pull every channel that has its token. Blocking: call from a worker thread."""
    results = []
    with _lock:  # one sync at a time, so cursors are never written by two runs at once
        for c in _CONNECTORS:
            if not c.configured():
                continue
            try:
                results.append(c.sync(limit))
            except Exception as exc:  # noqa: BLE001 - one channel failing must not stop the others
                log.warning("%s sync failed: %s", c.id, type(exc).__name__)
                results.append(_result(c.id, False, error=_safe(exc)))
    return results


def state_path() -> Path:
    return _STATE
