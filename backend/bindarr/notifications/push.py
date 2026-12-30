"""Push services: Telegram, Gotify, Pushbullet, Join, Prowl, Pushcut,
Pushsafer, Simplepush and Notifiarr.

Each posts one message per event. Problem events (failed imports and grabs,
library-audit alerts) go out louder where the service has a priority.
Ported from Arcadarr's channels and made async.
"""

from __future__ import annotations

from urllib.parse import quote

import httpx

from .base import Message, Refused, SettingField, as_int, setting
from ..words import keep

TIMEOUT = 10.0


async def _post(url: str, **kwargs) -> httpx.Response:
    async with httpx.AsyncClient(timeout=TIMEOUT) as h:
        res = await h.post(url, **kwargs)
        res.raise_for_status()
        return res


def _json(res: httpx.Response) -> dict:
    try:
        data = res.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class TelegramChannel:
    name = "telegram"
    label = "Telegram"
    note = keep("Make a bot with @BotFather, add it to the chat, and use the chat's id (groups start with -100).")
    FIELDS = (
        SettingField(key="telegram_bot_token", label=keep("Bot token"), secret=True),
        SettingField(key="telegram_chat_id", label=keep("Chat id"), placeholder="-1001234567890"),
        SettingField(key="telegram_topic_id", label=keep("Topic id (optional)"), help=keep("For a group with topics.")),
        SettingField(key="telegram_silent", label=keep("Send quietly unless something failed"), kind="bool", default="true"),
    )

    def __init__(self, bot_token: str, chat_id: str, topic_id: str | None = None, silent: bool = True):
        self.bot_token, self.chat_id, self.topic_id, self.silent = bot_token, chat_id, topic_id, silent

    @classmethod
    def from_config(cls):
        token, chat = setting("telegram_bot_token"), setting("telegram_chat_id")
        if not token or not chat:
            return None
        silent = (setting("telegram_silent") or "true").lower() in {"1", "true", "yes", "on"}
        return cls(token, chat, setting("telegram_topic_id"), silent)

    async def send(self, msg: Message) -> None:
        body: dict = {
            "chat_id": self.chat_id,
            "text": msg.text,
            "disable_notification": self.silent and not msg.problem and msg.event != "test",
        }
        if self.topic_id:
            body["message_thread_id"] = as_int(self.topic_id, 0, 0, 2**31)
        res = await _post(f"https://api.telegram.org/bot{self.bot_token}/sendMessage", json=body)
        if _json(res).get("ok") is False:
            raise Refused(f"Telegram: {_json(res).get('description', 'refused')}")


class GotifyChannel:
    name = "gotify"
    label = "Gotify"
    note = keep("Make an application in Gotify and paste its token.")
    FIELDS = (
        SettingField(key="gotify_url", label=keep("Gotify URL"), placeholder="http://localhost:8070"),
        SettingField(key="gotify_app_token", label=keep("Application token"), secret=True),
        SettingField(key="gotify_priority", label=keep("Priority (0-10)"), placeholder="5",
                     help=keep("Failures are sent at 8 or higher.")),
    )

    def __init__(self, url: str, app_token: str, priority: int = 5):
        self.url, self.app_token, self.priority = url.rstrip("/"), app_token, priority

    @classmethod
    def from_config(cls):
        url, token = setting("gotify_url"), setting("gotify_app_token")
        if not url or not token:
            return None
        return cls(url, token, as_int(setting("gotify_priority"), 5, 0, 10))

    async def send(self, msg: Message) -> None:
        body = {
            "title": msg.title,
            "message": msg.body or msg.title,
            "priority": max(self.priority, 8) if msg.problem else self.priority,
        }
        await _post(f"{self.url}/message", json=body, headers={"X-Gotify-Key": self.app_token})


class PushbulletChannel:
    name = "pushbullet"
    label = "Pushbullet"
    note = keep("Access token from Pushbullet, Settings, Account.")
    FIELDS = (
        SettingField(key="pushbullet_access_token", label=keep("Access token"), secret=True),
        SettingField(key="pushbullet_device_iden", label=keep("Device id (optional)"), help=keep("Empty sends to all your devices.")),
        SettingField(key="pushbullet_channel_tag", label=keep("Channel tag (optional)")),
    )

    def __init__(self, access_token: str, device_iden: str | None = None, channel_tag: str | None = None):
        self.access_token, self.device_iden, self.channel_tag = access_token, device_iden, channel_tag

    @classmethod
    def from_config(cls):
        token = setting("pushbullet_access_token")
        if not token:
            return None
        return cls(token, setting("pushbullet_device_iden"), setting("pushbullet_channel_tag"))

    async def send(self, msg: Message) -> None:
        body = {"type": "note", "title": msg.title, "body": msg.body}
        if self.device_iden:
            body["device_iden"] = self.device_iden
        elif self.channel_tag:
            body["channel_tag"] = self.channel_tag
        await _post("https://api.pushbullet.com/v2/pushes", json=body, headers={"Access-Token": self.access_token})


class JoinChannel:
    name = "join"
    label = "Join"
    note = keep("API key from joinjoaomgcd.appspot.com. Device ids are comma-separated; empty sends to all devices.")
    FIELDS = (
        SettingField(key="join_api_key", label=keep("API key"), secret=True),
        SettingField(key="join_device_ids", label=keep("Device ids (optional)"), placeholder="group.all"),
    )

    def __init__(self, api_key: str, device_ids: str = "group.all"):
        self.api_key, self.device_ids = api_key, device_ids or "group.all"

    @classmethod
    def from_config(cls):
        key = setting("join_api_key")
        return cls(key, setting("join_device_ids") or "group.all") if key else None

    async def send(self, msg: Message) -> None:
        form = {"apikey": self.api_key, "title": msg.title, "text": msg.body or msg.title}
        form["deviceIds" if "," in self.device_ids else "deviceId"] = self.device_ids
        res = await _post("https://joinjoaomgcd.appspot.com/_ah/api/messaging/v1/sendPush", data=form)
        data = _json(res)
        if data.get("success") is False:
            raise Refused(f"Join: {data.get('errorMessage', 'refused')}")


class ProwlChannel:
    name = "prowl"
    label = "Prowl"
    note = keep("API key from prowlapp.com, API Keys.")
    FIELDS = (
        SettingField(key="prowl_api_key", label=keep("API key"), secret=True),
        SettingField(key="prowl_priority", label=keep("Priority (-2 to 2)"), placeholder="0",
                     help=keep("Failures are sent at 1 or higher.")),
    )

    def __init__(self, api_key: str, priority: int = 0):
        self.api_key, self.priority = api_key, priority

    @classmethod
    def from_config(cls):
        key = setting("prowl_api_key")
        return cls(key, as_int(setting("prowl_priority"), 0, -2, 2)) if key else None

    async def send(self, msg: Message) -> None:
        form = {
            "apikey": self.api_key,
            "application": "Bindarr",
            "event": msg.title,
            "description": msg.body or msg.title,
            "priority": str(max(self.priority, 1) if msg.problem else self.priority),
        }
        res = await _post("https://api.prowlapp.com/publicapi/add", data=form)
        if 'code="200"' not in res.text:
            raise Refused("Prowl refused the message.")


class PushcutChannel:
    name = "pushcut"
    label = "Pushcut"
    note = keep("Make a notification in the Pushcut app and use its name; the API key is under Account.")
    FIELDS = (
        SettingField(key="pushcut_api_key", label=keep("API key"), secret=True),
        SettingField(key="pushcut_notification_name", label=keep("Notification name"), placeholder="Bindarr"),
    )

    def __init__(self, api_key: str, notification_name: str):
        self.api_key, self.notification_name = api_key, notification_name

    @classmethod
    def from_config(cls):
        key, name = setting("pushcut_api_key"), setting("pushcut_notification_name")
        return cls(key, name) if key and name else None

    async def send(self, msg: Message) -> None:
        await _post(
            f"https://api.pushcut.io/v1/notifications/{quote(self.notification_name, safe='')}",
            json={"title": msg.title, "text": msg.body or msg.title},
            headers={"API-Key": self.api_key},
        )


class PushsaferChannel:
    name = "pushsafer"
    label = "Pushsafer"
    note = keep("Private key from pushsafer.com. Device: a device id, a group id, or a for all.")
    FIELDS = (
        SettingField(key="pushsafer_private_key", label=keep("Private key"), secret=True),
        SettingField(key="pushsafer_device", label=keep("Device (optional)"), placeholder="a"),
    )

    def __init__(self, private_key: str, device: str = "a"):
        self.private_key, self.device = private_key, device or "a"

    @classmethod
    def from_config(cls):
        key = setting("pushsafer_private_key")
        return cls(key, setting("pushsafer_device") or "a") if key else None

    async def send(self, msg: Message) -> None:
        form = {
            "k": self.private_key,
            "d": self.device,
            "t": msg.title,
            "m": msg.body or msg.title,
            "pr": "2" if msg.problem else "0",
        }
        res = await _post("https://www.pushsafer.com/api", data=form)
        data = _json(res)
        if str(data.get("status")) != "1":
            raise Refused(f"Pushsafer: {data.get('error', 'refused')}")


class SimplepushChannel:
    name = "simplepush"
    label = "Simplepush"
    note = keep("The key is shown in the Simplepush app.")
    FIELDS = (
        SettingField(key="simplepush_key", label=keep("Key"), secret=True),
        SettingField(key="simplepush_event", label=keep("Event (optional)"),
                     help=keep("An event set up in the app picks its sound and vibration.")),
    )

    def __init__(self, key: str, event: str | None = None):
        self.key, self.event = key, event

    @classmethod
    def from_config(cls):
        key = setting("simplepush_key")
        return cls(key, setting("simplepush_event")) if key else None

    async def send(self, msg: Message) -> None:
        body = {"key": self.key, "title": msg.title, "msg": msg.body or msg.title}
        if self.event:
            body["event"] = self.event
        res = await _post("https://api.simplepush.io/send", json=body)
        data = _json(res)
        if data.get("status") not in (None, "OK"):
            raise Refused(f"Simplepush: {data.get('message', data.get('status'))}")


class NotifiarrChannel:
    name = "notifiarr"
    label = "Notifiarr"
    note = keep("API key from notifiarr.com (Profile, API Keys) and the Discord channel id to post in.")
    FIELDS = (
        SettingField(key="notifiarr_api_key", label=keep("API key"), secret=True),
        SettingField(key="notifiarr_discord_channel", label=keep("Discord channel id"), placeholder="123456789012345678"),
    )

    def __init__(self, api_key: str, discord_channel: str):
        self.api_key, self.discord_channel = api_key, discord_channel

    @classmethod
    def from_config(cls):
        key, channel = setting("notifiarr_api_key"), setting("notifiarr_discord_channel")
        return cls(key, channel) if key and channel else None

    async def send(self, msg: Message) -> None:
        color = "E74C3C" if msg.problem else ("14B8A6" if msg.event == "imported" else "5EEAD4")
        text: dict = {"title": msg.title, "description": msg.body}
        if msg.image_url:
            text["icon"] = msg.image_url
        body = {
            "notification": {"update": False, "name": "Bindarr", "event": msg.event},
            "discord": {
                "color": color,
                "text": text,
                "ids": {"channel": as_int(self.discord_channel, 0, 0, 2**63)},
            },
        }
        await _post(
            "https://notifiarr.com/api/v1/notification/passthrough",
            json=body,
            headers={"x-api-key": self.api_key},
        )
