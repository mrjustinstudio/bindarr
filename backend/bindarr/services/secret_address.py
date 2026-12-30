"""A saved key, token or password never follows a new address.

If someone changes only the address of a saved connection (Prowlarr, a
download client, a home server, an alert service), Bindarr would send the
saved secret to the new address, where whoever runs it can read it. So a save
that changes a connection's address (scheme, host, port, path or login name)
must carry that connection's secret again; an empty or missing secret means
"the saved one" only for the same address.

Tests only ever use saved settings, so guarding Save guards Test too.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import runtime_config


@dataclass(frozen=True)
class Group:
    name: str  # for the message
    secrets: frozenset[str]
    addresses: frozenset[str]


# The connections whose fields the Settings page draws itself. Keys for
# services at one fixed address (Google Books, ComicVine, Hardcover, Pushover)
# have no address to change.
_BUILT_IN = (
    Group("Prowlarr", frozenset({"prowlarr_api_key"}), frozenset({"prowlarr_url"})),
    Group("qBittorrent", frozenset({"qbittorrent_password"}),
          frozenset({"qbittorrent_url", "qbittorrent_username"})),
    Group("Deluge", frozenset({"deluge_password"}), frozenset({"deluge_url"})),
    Group("Transmission", frozenset({"transmission_password"}),
          frozenset({"transmission_url", "transmission_username"})),
    Group("SABnzbd", frozenset({"sabnzbd_api_key"}), frozenset({"sabnzbd_url"})),
    Group("ntfy", frozenset({"ntfy_token"}), frozenset({"ntfy_url"})),
    Group("Email", frozenset({"smtp_password"}), frozenset({"smtp_host", "smtp_port", "smtp_username"})),
    Group("Kavita", frozenset({"kavita_api_key"}), frozenset({"kavita_url"})),
    Group("Audiobookshelf", frozenset({"audiobookshelf_api_key"}), frozenset({"audiobookshelf_url"})),
)

_ADDRESS_ENDINGS = ("_url", "_host", "_port", "_username", "_server", "_user")


def _declared(name: str, fields) -> Group | None:
    secrets = frozenset(f.key for f in fields if f.secret)
    addresses = frozenset(
        f.key for f in fields if not f.secret and f.key.endswith(_ADDRESS_ENDINGS)
    )
    return Group(name, secrets, addresses) if secrets and addresses else None


def groups() -> tuple[Group, ...]:
    """Every connection with a secret and an address: built in, plus the
    download clients and alert channels that declare their own fields."""
    from .. import download, notifications

    out = list(_BUILT_IN)
    for n in download.CLIENTS:
        g = _declared(getattr(download.CLIENTS[n], "label", n), download.fields_of(n))
        if g:
            out.append(g)
    for cls in notifications.CHANNEL_CLASSES:
        g = _declared(getattr(cls, "label", cls.__name__), cls.FIELDS)
        if g:
            out.append(g)
    return tuple(out)


def same_address(old: str | None, new: str | None) -> bool:
    """Whether two values of an address field name the same place. URLs are
    compared by scheme, login name, host, port (default filled in) and path;
    anything else (a host, a port, a login name) as trimmed text, host case
    ignored."""
    a, b = (old or "").strip(), (new or "").strip()
    if a == b:
        return True
    if "://" in a or "://" in b:
        try:
            pa, pb = urlsplit(a), urlsplit(b)
            return (
                pa.scheme.lower() == pb.scheme.lower()
                and pa.username == pb.username
                and (pa.hostname or "") == (pb.hostname or "")
                and _port(pa) == _port(pb)
                and pa.path.rstrip("/") == pb.path.rstrip("/")
            )
        except ValueError:
            return False
    return a.lower() == b.lower()


def _port(p) -> int | None:
    try:
        return p.port or {"http": 80, "https": 443, "ws": 80, "wss": 443}.get(p.scheme.lower())
    except ValueError:
        return None


def _given(value) -> bool:
    """A secret typed in this save (not empty, not the page's mask)."""
    return isinstance(value, str) and bool(value.strip()) and set(value.strip()) != {"*"}


def check(data: dict) -> str | None:
    """None when this save may go ahead; else the name of the connection whose
    address changed without its secret."""
    for g in groups():
        changed = [
            k for k in g.addresses
            if k in data and not same_address(runtime_config.get_with_fallback(k), _text(data[k]))
        ]
        if not changed:
            continue
        saved = [s for s in g.secrets if runtime_config.get_with_fallback(s)]
        if not saved:
            continue
        # Each saved secret comes again, or is cleared on purpose ("").
        for s in saved:
            if s in data and (_given(data[s]) or data[s] == ""):
                continue
            return g.name
    return None


def _text(value) -> str | None:
    return None if value is None else str(value)
