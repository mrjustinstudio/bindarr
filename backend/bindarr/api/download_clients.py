import httpx
from fastapi import APIRouter, HTTPException

from .. import download
from ..download import CLIENTS, DownloadClientUnavailable
from ..services.connection_tests import record_test
from ..services.logbuffer import redact
from ..words import tr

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
                "fields": [shown_field(f) for f in download.fields_of(name)],
                "note": tr(getattr(cls, "note", "")) if getattr(cls, "note", "") else "",
            }
            for name, cls in CLIENTS.items()
        ],
    }


def shown_field(f) -> dict:
    """A settings field for the page: its label and help in the page's
    language (keep()-marked where the field is declared)."""
    return {**f.model_dump(), "label": tr(f.label), "help": tr(f.help) if f.help else ""}


async def run_test(name: str) -> dict:
    """Shared by the per-client Test buttons and the health probe. Never raises."""
    cls = CLIENTS[name]
    try:
        client = cls.from_config()
        info = await client.test()
    except DownloadClientUnavailable as e:
        # The client's own English words (words.ERRORS), in the page's language.
        return {"ok": False, "error": tr(str(e))}
    except httpx.HTTPStatusError as e:
        return {
            "ok": False,
            "error": tr("{client} returned {status}", client=cls.label, status=e.response.status_code),
        }
    except httpx.HTTPError as e:
        return {"ok": False, "error": tr("Connection failed: {reason}", reason=redact(str(e)))}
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
