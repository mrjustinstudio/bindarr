"""The notification channels added after Discord, ntfy, Pushover, Slack,
email and the generic webhook (those six live in services/notifications.py).

``CHANNELS`` maps a name to its class; ``configured()`` builds the ones that
are set up. Each declares its own settings (``FIELDS``), which api/settings.py
adds to its allowlist (secrets write-only), and the Settings page draws from
``GET /api/notifications/channels``.
"""

from __future__ import annotations

from .base import Message, describe_error, message_for
from .custom_script import CustomScriptChannel
from .push import (
    GotifyChannel,
    JoinChannel,
    NotifiarrChannel,
    ProwlChannel,
    PushbulletChannel,
    PushcutChannel,
    PushsaferChannel,
    SimplepushChannel,
    TelegramChannel,
)
from .relays import AppriseChannel, MailgunChannel, SendGridChannel, SignalChannel

CHANNEL_CLASSES: tuple[type, ...] = (
    TelegramChannel,
    GotifyChannel,
    AppriseChannel,
    PushbulletChannel,
    SignalChannel,
    NotifiarrChannel,
    JoinChannel,
    ProwlChannel,
    PushcutChannel,
    PushsaferChannel,
    SimplepushChannel,
    MailgunChannel,
    SendGridChannel,
    CustomScriptChannel,
)

CHANNELS: dict[str, type] = {cls.name: cls for cls in CHANNEL_CLASSES}

SETTING_KEYS: frozenset[str] = frozenset(f.key for cls in CHANNEL_CLASSES for f in cls.FIELDS)
SECRET_KEYS: frozenset[str] = frozenset(f.key for cls in CHANNEL_CLASSES for f in cls.FIELDS if f.secret)
BOOL_KEYS: frozenset[str] = frozenset(f.key for cls in CHANNEL_CLASSES for f in cls.FIELDS if f.kind == "bool")


def configured() -> list:
    """Instances of every channel whose settings are filled in."""
    out = []
    for cls in CHANNEL_CLASSES:
        try:
            inst = cls.from_config()
        except Exception:  # noqa: BLE001 - a bad setting must not stop the others
            inst = None
        if inst is not None:
            out.append(inst)
    return out


__all__ = [
    "BOOL_KEYS",
    "CHANNELS",
    "CHANNEL_CLASSES",
    "Message",
    "SECRET_KEYS",
    "SETTING_KEYS",
    "configured",
    "describe_error",
    "message_for",
]
