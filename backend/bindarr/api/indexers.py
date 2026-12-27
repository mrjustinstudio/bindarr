import httpx
from fastapi import APIRouter

from ..indexers import ProwlarrIndexer, ProwlarrUnavailable
from ..services.connection_tests import record_test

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
        return record_test("prowlarr", {"ok": False, "error": str(e)})

    try:
        info = await indexer.test()
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            return record_test(
                "prowlarr",
                {"ok": False, "error": "Authentication failed — check API key"},
            )
        return record_test(
            "prowlarr",
            {"ok": False, "error": f"Prowlarr returned {e.response.status_code}"},
        )
    except httpx.HTTPError as e:
        return record_test("prowlarr", {"ok": False, "error": f"Connection failed: {e}"})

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
        return {"indexers": [], "selected": selected, "error": str(e)}
    try:
        items = await indexer.list_indexers()
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            err = "Authentication failed — check API key"
        else:
            err = f"Prowlarr returned {e.response.status_code}"
        return {"indexers": [], "selected": selected, "error": err}
    except httpx.HTTPError as e:
        return {"indexers": [], "selected": selected, "error": f"Connection failed: {e}"}
    return {"indexers": items, "selected": selected, "error": None}
