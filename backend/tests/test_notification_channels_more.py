"""The fourteen extra notification channels (Telegram ... Custom Script):
what each sends, how a refusal is reported, the dispatch fan-out, the
per-channel Test endpoint and the write-only settings.

Every service is a fake (httpx.MockTransport); nothing real is reached.
"""

from __future__ import annotations

import json
import os
import sys
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import notifications, runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import NotificationLog
from bindarr.notifications import CHANNELS, message_for
from bindarr.services import notifications as service

SECRET = "tok-123-secret"


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


class Recorder:
    def __init__(self, response=None):
        self.requests: list[httpx.Request] = []
        self.response = response or (lambda r: httpx.Response(200, json={}))

    def __call__(self, request):
        self.requests.append(request)
        return self.response(request)

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    def last_json(self) -> dict:
        return json.loads(self.last.content)

    def last_form(self) -> dict:
        return {k: v if len(v) > 1 else v[0] for k, v in parse_qs(self.last.content.decode()).items()}


def _serve(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


IMPORTED = message_for("imported", {"book_title": "Dune", "book_author": "Frank Herbert", "format": "epub",
                                    "indexer": "Example", "cover_url": "http://covers.test/1.jpg"})
FAILED = message_for("import_failed", {"book_title": "Dune", "error": "No epub inside"})


def test_message_for_carries_the_embed_words():
    assert IMPORTED.title == "📥 Imported: Dune"
    assert IMPORTED.body.startswith("by Frank Herbert · epub")
    assert "Indexer: Example" in IMPORTED.body
    assert IMPORTED.image_url == "http://covers.test/1.jpg"
    assert not IMPORTED.problem and FAILED.problem
    assert IMPORTED.context["book_title"] == "Dune"


def _configure(values: dict):
    for k, v in values.items():
        runtime_config.set_(k, v)


async def test_telegram_posts_quietly_and_loud_on_failure(monkeypatch):
    rec = Recorder(lambda r: httpx.Response(200, json={"ok": True}))
    _serve(monkeypatch, rec)
    _configure({"telegram_bot_token": SECRET, "telegram_chat_id": "-100", "telegram_topic_id": "7"})
    ch = CHANNELS["telegram"].from_config()
    await ch.send(IMPORTED)
    assert rec.last.url.path == f"/bot{SECRET}/sendMessage"
    body = rec.last_json()
    assert body["chat_id"] == "-100" and body["message_thread_id"] == 7
    assert body["text"].startswith("📥 Imported: Dune\n") and body["disable_notification"] is True
    await ch.send(FAILED)
    assert rec.last_json()["disable_notification"] is False


async def test_telegram_refusal_is_reported_without_the_token(monkeypatch):
    _serve(monkeypatch, lambda r: httpx.Response(401, json={"ok": False}))
    _configure({"telegram_bot_token": SECRET, "telegram_chat_id": "-100"})
    with pytest.raises(httpx.HTTPStatusError) as e:
        await CHANNELS["telegram"].from_config().send(IMPORTED)
    words = notifications.describe_error("Telegram", e.value)
    assert "refused" in words and SECRET not in words


@pytest.mark.parametrize(
    ("name", "config", "check"),
    [
        ("gotify", {"gotify_url": "http://gotify.test/", "gotify_app_token": SECRET, "gotify_priority": "3"},
         lambda r, rec: (r.url == "http://gotify.test/message" and r.headers["x-gotify-key"] == SECRET
                         and rec.last_json()["priority"] == 8)),
        ("pushbullet", {"pushbullet_access_token": SECRET, "pushbullet_device_iden": "dev1"},
         lambda r, rec: (r.headers["access-token"] == SECRET and rec.last_json()["device_iden"] == "dev1"
                         and rec.last_json()["type"] == "note")),
        ("pushcut", {"pushcut_api_key": SECRET, "pushcut_notification_name": "My Books"},
         lambda r, rec: r.url.raw_path == b"/v1/notifications/My%20Books" and r.headers["api-key"] == SECRET),
        ("prowl", {"prowl_api_key": SECRET, "prowl_priority": "-1"},
         lambda r, rec: rec.last_form()["priority"] == "1" and rec.last_form()["application"] == "Bindarr"),
        ("pushsafer", {"pushsafer_private_key": SECRET},
         lambda r, rec: rec.last_form()["pr"] == "2" and rec.last_form()["d"] == "a"),
        ("join", {"join_api_key": SECRET, "join_device_ids": "a,b"},
         lambda r, rec: rec.last_form()["deviceIds"] == "a,b"),
        ("simplepush", {"simplepush_key": SECRET, "simplepush_event": "books"},
         lambda r, rec: rec.last_json()["event"] == "books"),
        ("notifiarr", {"notifiarr_api_key": SECRET, "notifiarr_discord_channel": "42"},
         lambda r, rec: (r.headers["x-api-key"] == SECRET and rec.last_json()["discord"]["ids"]["channel"] == 42
                         and rec.last_json()["discord"]["color"] == "E74C3C")),
        ("apprise", {"apprise_url": "http://apprise.test", "apprise_config_key": "books", "apprise_tags": "all"},
         lambda r, rec: (r.url.path == "/notify/books" and rec.last_json()["type"] == "failure"
                         and rec.last_json()["tag"] == "all")),
        ("signal", {"signal_url": "http://signal.test", "signal_sender_number": "+1555",
                    "signal_recipients": "+1666, group.abc", "signal_username": "u", "signal_password": SECRET},
         lambda r, rec: (r.url.path == "/v2/send" and rec.last_json()["recipients"] == ["+1666", "group.abc"]
                         and r.headers["authorization"].startswith("Basic "))),
        ("mailgun", {"mailgun_api_key": SECRET, "mailgun_domain": "mg.test", "mailgun_from": "b@mg.test",
                     "mailgun_to": "me@x.test", "mailgun_eu_region": "true"},
         lambda r, rec: (r.url.host == "api.eu.mailgun.net" and r.url.path == "/v3/mg.test/messages"
                         and rec.last_form()["subject"].startswith("[Bindarr] ❌"))),
        ("sendgrid", {"sendgrid_api_key": SECRET, "sendgrid_from": "b@x.test", "sendgrid_to": "a@x.test;c@x.test"},
         lambda r, rec: (r.headers["authorization"] == f"Bearer {SECRET}"
                         and [t["email"] for t in rec.last_json()["personalizations"][0]["to"]]
                         == ["a@x.test", "c@x.test"])),
    ],
)
async def test_each_channel_sends_a_failure_the_way_its_service_wants(monkeypatch, name, config, check):
    ok = {"pushsafer": {"status": 1}, "simplepush": {"status": "OK"}, "join": {"success": True}}
    def answer(r):
        if name == "prowl":
            return httpx.Response(200, text='<prowl><success code="200"/></prowl>')
        return httpx.Response(200, json=ok.get(name, {}))
    rec = Recorder(answer)
    _serve(monkeypatch, rec)
    assert CHANNELS[name].from_config() is None
    _configure(config)
    await CHANNELS[name].from_config().send(FAILED)
    assert check(rec.last, rec)


@pytest.mark.parametrize(
    ("name", "config", "answer", "words"),
    [
        ("pushsafer", {"pushsafer_private_key": "k"}, {"status": 0, "error": "invalid key"}, "invalid key"),
        ("join", {"join_api_key": "k"}, {"success": False, "errorMessage": "No device"}, "No device"),
        ("simplepush", {"simplepush_key": "k"}, {"status": "error", "message": "bad key"}, "bad key"),
    ],
)
async def test_an_error_inside_a_200_answer_counts_as_failed(monkeypatch, name, config, answer, words):
    _serve(monkeypatch, lambda r: httpx.Response(200, json=answer))
    _configure(config)
    with pytest.raises(Exception, match=words):
        await CHANNELS[name].from_config().send(IMPORTED)


async def test_apprise_needs_a_key_or_urls_and_sends_urls_when_no_key(monkeypatch):
    rec = Recorder()
    _serve(monkeypatch, rec)
    _configure({"apprise_url": "http://apprise.test"})
    assert CHANNELS["apprise"].from_config() is None
    _configure({"apprise_notify_urls": "tgram://x/y"})
    await CHANNELS["apprise"].from_config().send(IMPORTED)
    assert rec.last.url.path == "/notify" and rec.last_json()["urls"] == "tgram://x/y"
    assert rec.last_json()["type"] == "success"


@pytest.mark.skipif(sys.platform == "win32", reason="runs a shell script")
async def test_custom_script_gets_the_event_in_its_environment(tmp_path):
    out = tmp_path / "env.txt"
    script = tmp_path / "notify.sh"
    script.write_text(f"#!/bin/sh\nenv | grep ^bindarr_ > {out}\n")
    script.chmod(0o755)
    runtime_config.set_("custom_script_path", str(script))
    await CHANNELS["custom_script"].from_config().send(IMPORTED)
    env = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert env["bindarr_eventtype"] == "Imported"
    assert env["bindarr_book_title"] == "Dune"
    assert env["bindarr_title"] == "📥 Imported: Dune"


@pytest.mark.skipif(sys.platform == "win32", reason="runs a shell script")
async def test_custom_script_non_zero_exit_fails(tmp_path):
    script = tmp_path / "bad.sh"
    script.write_text("#!/bin/sh\necho nope >&2\nexit 3\n")
    script.chmod(0o755)
    ch = notifications.CustomScriptChannel(str(script))
    with pytest.raises(RuntimeError, match="exited with 3: nope"):
        await ch.send(IMPORTED)


async def test_custom_script_refuses_a_relative_or_missing_path(tmp_path):
    with pytest.raises(RuntimeError, match="absolute"):
        await notifications.CustomScriptChannel("notify.sh").send(IMPORTED)
    with pytest.raises(RuntimeError, match="No file"):
        await notifications.CustomScriptChannel(str(tmp_path / "missing.sh")).send(IMPORTED)


def test_custom_script_environment_drops_inherited_bindarr_vars(monkeypatch):
    monkeypatch.setenv("BINDARR_API_KEY", SECRET)
    env = notifications.CustomScriptChannel(os.path.abspath("x")).environment(IMPORTED)
    assert SECRET not in env.values()


async def test_dispatch_sends_to_every_extra_channel_and_logs_each(monkeypatch):
    def answer(r):
        if r.url.host == "gotify.test":
            return httpx.Response(500)
        return httpx.Response(200, json={"ok": True})
    rec = Recorder(answer)
    _serve(monkeypatch, rec)
    _configure({
        "telegram_bot_token": SECRET, "telegram_chat_id": "1",
        "gotify_url": "http://gotify.test", "gotify_app_token": SECRET,
    })
    await service._dispatch("imported", {"book_title": "Dune"})
    hosts = {r.url.host for r in rec.requests}
    assert hosts == {"api.telegram.org", "gotify.test"}
    with SessionLocal() as s:
        rows = {r.channel: r for r in s.query(NotificationLog).all()}
    assert rows["telegram"].ok is True
    assert rows["gotify"].ok is False and "HTTP 500" in rows["gotify"].error
    assert SECRET not in (rows["gotify"].error or "")


async def test_dispatch_honours_the_event_toggles(monkeypatch):
    rec = Recorder()
    _serve(monkeypatch, rec)
    _configure({"pushbullet_access_token": SECRET, "notify_on_imported": "false"})
    await service._dispatch("imported", {"book_title": "Dune"})
    assert rec.requests == []


def test_channels_listing_and_test_endpoint(monkeypatch):
    rec = Recorder(lambda r: httpx.Response(200, json={"ok": True}))
    _serve(monkeypatch, rec)
    with TestClient(app) as http:
        listing = http.get("/api/notifications/channels").json()
        names = [c["name"] for c in listing]
        for builtin in ("discord", "webhook", "ntfy", "pushover", "slack", "smtp"):
            assert builtin in names
        assert set(CHANNELS) <= set(names)
        tg = next(c for c in listing if c["name"] == "telegram")
        assert tg["configured"] is False and tg["fields"][0]["key"] == "telegram_bot_token"

        r = http.post("/api/notifications/telegram/test").json()
        assert r["ok"] is False and "not set up" in r["error"]

        _configure({"telegram_bot_token": SECRET, "telegram_chat_id": "1"})
        assert http.post("/api/notifications/telegram/test").json() == {"ok": True}
        assert rec.last_json()["text"].startswith("✓ Bindarr test notification")
        assert http.post("/api/notifications/nope/test").status_code == 404


def test_builtin_channels_get_a_test_endpoint_too(monkeypatch):
    rec = Recorder()
    _serve(monkeypatch, rec)
    with TestClient(app) as http:
        _configure({"ntfy_url": "http://ntfy.test/books"})
        assert http.post("/api/notifications/ntfy/test").json() == {"ok": True}
        assert rec.last.url.host == "ntfy.test"
        _configure({"pushover_user_key": "u", "pushover_app_token": SECRET})
        assert http.post("/api/notifications/pushover/test").json() == {"ok": True}
        _configure({"slack_webhook_url": "http://slack.test/hook"})
        assert http.post("/api/notifications/slack/test").json() == {"ok": True}
        r = http.post("/api/notifications/smtp/test").json()
        assert r["ok"] is False and "not set up" in r["error"]


def test_channel_secrets_are_write_only():
    with TestClient(app) as http:
        r = http.put("/api/settings", json={
            "gotify_url": "http://gotify.test",
            "gotify_app_token": SECRET,
            "mailgun_eu_region": True,
        })
        assert r.status_code == 200, r.text
        assert SECRET not in r.text
        body = r.json()
        assert body["gotify_url"] == "http://gotify.test"
        assert body["gotify_app_token_set"] is True and "gotify_app_token" not in body
        assert body["mailgun_eu_region"] is True
        assert runtime_config.get("mailgun_eu_region") == "true"
        assert SECRET not in http.get("/api/settings").text
