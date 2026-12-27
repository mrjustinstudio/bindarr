import httpx
from fastapi import APIRouter, HTTPException

from .. import download
from ..download import CLIENTS, DownloadClientUnavailable
from ..services.connection_tests import record_test

router = APIRouter()


@router.get("")
def list_download_clients() -> dict:
    """Every supported client: whether it's set up, its protocol, and which
    one Bindarr is using now."""
    configured = set(download.configured_names())
    active = download.active_name()
    return {
        "choice": download.primary_choice(),
        "active": active,
        "clients": [
            {
                "name": name,
                "label": cls.label,
                "protocol": cls.protocol,
                "configured": name in configured,
                "active": name == active,
                # Newer clients describe their own settings; the Settings page
                # draws a section from these. Values come from GET /api/settings.
                "fields": [f.model_dump() for f in download.fields_of(name)],
                "note": getattr(cls, "note", ""),
            }
            for name, cls in CLIENTS.items()
        ],
    }


async def run_test(name: str) -> dict:
    """Shared by the per-client Test buttons and the health probe. Never raises."""
    cls = CLIENTS[name]
    try:
        client = cls.from_config()
        info = await client.test()
    except DownloadClientUnavailable as e:
        return {"ok": False, "error": str(e)}
    except httpx.HTTPStatusError as e:
        return {"ok": False, "error": f"{cls.label} returned {e.response.status_code}"}
    except httpx.HTTPError as e:
        return {"ok": False, "error": f"Connection failed: {e}"}
    return {"ok": True, **info}


@router.post("/{name}/test")
async def test_download_client(name: str) -> dict:
    """Verify a download client is reachable and its login / API key works
    (any name in `GET /api/download-clients`).

    Always 200 with `ok: bool` so the UI can render the result inline.
    Outcome is persisted via record_test so Settings can show "tested
    X ago" across page reloads.
    """
    if name not in CLIENTS:
        raise HTTPException(status_code=404, detail="unknown download client")
    return record_test(name, await run_test(name))
