import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_session

from ..indexers import ProwlarrIndexer, ProwlarrUnavailable
from ..services import indexer_status
from ..services.connection_tests import record_test
from ..services.logbuffer import error_text
from ..words import tr

router = APIRouter()


@router.post("/prowlarr/test")
async def test_prowlarr() -> dict:
    """Verify Prowlarr is reachable and the API key is valid.

    Always returns 200 with `ok: bool` so the UI can render the result inline
    rather than handling an error status. The exception flow is for unexpected
    failures only. The outcome is persisted via record_test so Settings can
    show "tested X ago" across page reloads.
    """
    try:
        indexer = ProwlarrIndexer.from_config()
    except ProwlarrUnavailable as e:
        return record_test("prowlarr", {"ok": False, "error": tr(str(e))})

    try:
        info = await indexer.test()
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            return record_test(
                "prowlarr",
                {"ok": False, "error": tr("Authentication failed — check API key")},
            )
        return record_test(
            "prowlarr",
            {"ok": False, "error": tr("Prowlarr returned {status}", status=e.response.status_code)},
        )
    except httpx.HTTPError as e:
        return record_test(
            "prowlarr", {"ok": False, "error": tr("Connection failed: {reason}", reason=error_text(e))}
        )

    return record_test("prowlarr", {"ok": True, **info})


@router.get("/prowlarr/indexers")
async def prowlarr_indexers() -> dict:
    """Prowlarr's indexers and which ones Bindarr searches (Settings).

    `selected` empty means Bindarr searches all of them. Always 200, with
    `error` set when Prowlarr can't be asked, so the page can say why.
    """
    from ..indexers.prowlarr import configured_indexer_ids

    selected = configured_indexer_ids()
    try:
        indexer = ProwlarrIndexer.from_config()
    except ProwlarrUnavailable as e:
        return {"indexers": [], "selected": selected, "error": tr(str(e))}
    try:
        items = await indexer.list_indexers()
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            err = tr("Authentication failed — check API key")
        else:
            err = tr("Prowlarr returned {status}", status=e.response.status_code)
        return {"indexers": [], "selected": selected, "error": err}
    except httpx.HTTPError as e:
        return {
            "indexers": [],
            "selected": selected,
            "error": tr("Connection failed: {reason}", reason=error_text(e)),
        }
    return {"indexers": items, "selected": selected, "error": None}


@router.get("/status")
def indexer_status_list(session: Session = Depends(get_session)) -> dict:
    """Indexers that refused grabs, and which are paused right now."""
    return {"indexers": indexer_status.describe(session)}


@router.post("/status/{name}/resume")
def indexer_status_resume(name: str, session: Session = Depends(get_session)) -> dict:
    """Lift a pause by hand; the next grab may use the indexer at once."""
    if not indexer_status.resume(session, name):
        raise HTTPException(status_code=404, detail=tr("{name} isn't paused.", name=name))
    session.commit()
    return {"indexers": indexer_status.describe(session)}
