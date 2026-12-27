from fastapi.testclient import TestClient

from bindarr.main import app


def test_status() -> None:
    with TestClient(app) as client:
        r = client.get("/api/system/status")
        assert r.status_code == 200
        assert r.json()["app"] == "bindarr"


def test_supported_formats() -> None:
    with TestClient(app) as client:
        r = client.get("/api/ebooks/formats")
        assert r.status_code == 200
        assert "ebook" in r.json()["active"]


def test_system_health_unconfigured_returns_not_configured() -> None:
    """With no Prowlarr/qBittorrent URL set in runtime_config or env,
    health reports configured=false rather than attempting (and timing
    out) a probe — important so the Dashboard doesn't hang on first
    load for fresh installs."""
    with TestClient(app) as client:
        r = client.get("/api/system/health")
        assert r.status_code == 200
        body = r.json()
        for key in ("prowlarr", "qbittorrent"):
            assert key in body
            assert body[key]["configured"] is False
            assert body[key]["ok"] is False
            assert body[key]["error"] is None
