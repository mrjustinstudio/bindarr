from fastapi import APIRouter

from . import (
    audiobooks,
    authors,
    blocklist,
    books,
    calendar,
    comics,
    comicvine,
    download_clients,
    ebooks,
    history,
    import_files,
    import_lists,
    indexers,
    logs,
    magazines,
    notifications,
    quality,
    queue,
    search,
    security,
    series,
    settings,
    system,
    wanted,
)

router = APIRouter()
router.include_router(system.router, tags=["system"])
router.include_router(logs.router, tags=["logs"])
router.include_router(authors.router, prefix="/authors", tags=["authors"])
router.include_router(books.router, prefix="/books", tags=["books"])
router.include_router(series.router, prefix="/series", tags=["series"])
router.include_router(ebooks.router, prefix="/ebooks", tags=["ebooks"])
router.include_router(audiobooks.router, prefix="/audiobooks", tags=["audiobooks"])
router.include_router(comics.router, prefix="/comics", tags=["comics"])
router.include_router(comicvine.router, prefix="/comicvine", tags=["comicvine"])
router.include_router(magazines.router, prefix="/magazines", tags=["magazines"])
router.include_router(search.router, prefix="/search", tags=["search"])
router.include_router(settings.router, prefix="/settings", tags=["settings"])
router.include_router(quality.router, prefix="/quality", tags=["quality"])
router.include_router(indexers.router, prefix="/indexers", tags=["indexers"])
router.include_router(
    download_clients.router, prefix="/download-clients", tags=["download-clients"]
)
router.include_router(queue.router, prefix="/queue", tags=["queue"])
router.include_router(import_files.router, prefix="/import", tags=["import"])
router.include_router(wanted.router, prefix="/wanted", tags=["wanted"])
router.include_router(import_lists.router, prefix="/import-lists", tags=["import-lists"])
router.include_router(calendar.router, prefix="/calendar", tags=["calendar"])
router.include_router(notifications.router, prefix="/notifications", tags=["notifications"])
router.include_router(history.router, prefix="/history", tags=["history"])
router.include_router(blocklist.router, prefix="/blocklist", tags=["blocklist"])
router.include_router(security.router, tags=["security"])
