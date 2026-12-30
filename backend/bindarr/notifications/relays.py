"""Relays you run yourself: Apprise API and Signal (signal-cli REST API);
and email through Mailgun or SendGrid."""

from __future__ import annotations

import httpx

from .base import Message, SettingField, is_on, setting
from .push import TIMEOUT, _post
from ..words import keep


def _addresses(raw: str) -> list[str]:
    return [a.strip() for a in raw.replace(";", ",").split(",") if a.strip()]


class AppriseChannel:
    name = "apprise"
    label = "Apprise"
    note = (keep("Needs an Apprise API server. Name a saved configuration key, or give Apprise URLs "
            "(space or comma separated) for a one-off send."))
    FIELDS = (
        SettingField(key="apprise_url", label=keep("Apprise API URL"), placeholder="http://localhost:8000"),
        SettingField(key="apprise_config_key", label=keep("Configuration key (optional)")),
        SettingField(key="apprise_notify_urls", label=keep("Apprise URLs (optional)"), secret=True,
                     help=keep("Used when no configuration key is set. They often hold tokens, so they are write-only.")),
        SettingField(key="apprise_tags", label=keep("Tags (optional)"), help=keep("Only saved services with these tags get it.")),
    )

    def __init__(self, url: str, config_key: str | None = None, notify_urls: str | None = None,
                 tags: str | None = None):
        self.url, self.config_key, self.notify_urls, self.tags = url.rstrip("/"), config_key, notify_urls, tags

    @classmethod
    def from_config(cls):
        url = setting("apprise_url")
        key, urls = setting("apprise_config_key"), setting("apprise_notify_urls")
        if not url or not (key or urls):
            return None
        return cls(url, key, urls, setting("apprise_tags"))

    async def send(self, msg: Message) -> None:
        body: dict = {
            "title": msg.title,
            "body": msg.body or msg.title,
            "type": "failure" if msg.problem else ("success" if msg.event == "imported" else "info"),
        }
        if self.tags:
            body["tag"] = self.tags
        if self.config_key:
            target = f"{self.url}/notify/{self.config_key}"
        else:
            target = f"{self.url}/notify"
            body["urls"] = self.notify_urls
        await _post(target, json=body)


class SignalChannel:
    name = "signal"
    label = "Signal"
    note = keep("Needs signal-cli-rest-api with a registered or linked number.")
    FIELDS = (
        SettingField(key="signal_url", label=keep("signal-cli REST API URL"), placeholder="http://localhost:8080"),
        SettingField(key="signal_sender_number", label=keep("Sender number"), placeholder="+15551234567"),
        SettingField(key="signal_recipients", label=keep("Recipients"),
                     help=keep("Numbers or group ids, comma-separated.")),
        SettingField(key="signal_username", label=keep("Username (optional)"), help=keep("For a login in front of the API.")),
        SettingField(key="signal_password", label=keep("Password (optional)"), secret=True),
    )

    def __init__(self, url: str, sender: str, recipients: list[str], username: str | None = None,
                 password: str | None = None):
        self.url, self.sender, self.recipients = url.rstrip("/"), sender, recipients
        self.auth = (username, password or "") if username else None

    @classmethod
    def from_config(cls):
        url, sender, recipients = setting("signal_url"), setting("signal_sender_number"), setting("signal_recipients")
        if not url or not sender or not recipients:
            return None
        return cls(url, sender, _addresses(recipients), setting("signal_username"), setting("signal_password"))

    async def send(self, msg: Message) -> None:
        body = {"message": msg.text, "number": self.sender, "recipients": self.recipients}
        async with httpx.AsyncClient(timeout=TIMEOUT, auth=self.auth) as h:
            res = await h.post(f"{self.url}/v2/send", json=body)
            res.raise_for_status()


class MailgunChannel:
    name = "mailgun"
    label = "Mailgun"
    note = keep("API key and sending domain from Mailgun. Tick EU region for a domain made in Mailgun's EU.")
    FIELDS = (
        SettingField(key="mailgun_api_key", label=keep("API key"), secret=True),
        SettingField(key="mailgun_domain", label=keep("Sending domain"), placeholder="mg.example.com"),
        SettingField(key="mailgun_from", label=keep("From address"), placeholder="Bindarr <bindarr@mg.example.com>"),
        SettingField(key="mailgun_to", label=keep("To address(es)"), help=keep("Comma-separated.")),
        SettingField(key="mailgun_eu_region", label=keep("EU region"), kind="bool"),
    )

    def __init__(self, api_key: str, domain: str, from_addr: str, to_addr: str, eu: bool = False):
        self.api_key, self.domain, self.from_addr, self.to = api_key, domain, from_addr, _addresses(to_addr)
        self.base = "https://api.eu.mailgun.net" if eu else "https://api.mailgun.net"

    @classmethod
    def from_config(cls):
        vals = [setting(k) for k in ("mailgun_api_key", "mailgun_domain", "mailgun_from", "mailgun_to")]
        if not all(vals):
            return None
        return cls(*vals, eu=is_on(setting("mailgun_eu_region")))

    async def send(self, msg: Message) -> None:
        form = {"from": self.from_addr, "to": self.to, "subject": f"[Bindarr] {msg.title}", "text": msg.body}
        async with httpx.AsyncClient(timeout=TIMEOUT, auth=("api", self.api_key)) as h:
            res = await h.post(f"{self.base}/v3/{self.domain}/messages", data=form)
            res.raise_for_status()


class SendGridChannel:
    name = "sendgrid"
    label = "SendGrid"
    note = keep("An API key with Mail Send permission, and a verified sender address.")
    FIELDS = (
        SettingField(key="sendgrid_api_key", label=keep("API key"), secret=True),
        SettingField(key="sendgrid_from", label=keep("From address (verified sender)")),
        SettingField(key="sendgrid_to", label=keep("To address(es)"), help=keep("Comma-separated.")),
    )

    def __init__(self, api_key: str, from_addr: str, to_addr: str):
        self.api_key, self.from_addr, self.to = api_key, from_addr, _addresses(to_addr)

    @classmethod
    def from_config(cls):
        vals = [setting(k) for k in ("sendgrid_api_key", "sendgrid_from", "sendgrid_to")]
        return cls(*vals) if all(vals) else None

    async def send(self, msg: Message) -> None:
        body = {
            "personalizations": [{"to": [{"email": a} for a in self.to]}],
            "from": {"email": self.from_addr, "name": "Bindarr"},
            "subject": f"[Bindarr] {msg.title}",
            "content": [{"type": "text/plain", "value": msg.body or msg.title}],
        }
        await _post("https://api.sendgrid.com/v3/mail/send", json=body,
                    headers={"Authorization": f"Bearer {self.api_key}"})
