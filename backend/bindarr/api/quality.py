from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services.quality import (
    ALL_AUDIOBOOK_FORMATS,
    ALL_COMIC_FORMATS,
    ALL_EBOOK_FORMATS,
    ALL_FORMATS,
    ALL_MAGAZINE_FORMATS,
    ALL_MANGA_FORMATS,
    QualityProfile,
    get_profile,
    set_profile,
)
from ..words import tr

router = APIRouter()


class QualityView(BaseModel):
    ebook: QualityProfile
    audiobook: QualityProfile
    comic: QualityProfile
    magazine: QualityProfile
    manga: QualityProfile
    all_formats: dict[str, list[str]]


@router.get("", response_model=QualityView)
def read_quality() -> QualityView:
    return QualityView(
        ebook=get_profile("ebook"),
        audiobook=get_profile("audiobook"),
        comic=get_profile("comic"),
        magazine=get_profile("magazine"),
        manga=get_profile("manga"),
        all_formats={
            "ebook": ALL_EBOOK_FORMATS,
            "audiobook": ALL_AUDIOBOOK_FORMATS,
            "comic": ALL_COMIC_FORMATS,
            "magazine": ALL_MAGAZINE_FORMATS,
            "manga": ALL_MANGA_FORMATS,
        },
    )


@router.put("/{format_kind}", response_model=QualityProfile)
def update_quality(format_kind: str, payload: QualityProfile) -> QualityProfile:
    if format_kind not in ALL_FORMATS:
        raise HTTPException(status_code=400, detail=tr("unknown format kind: {format_kind}", format_kind=format_kind))

    allowed = set(ALL_FORMATS[format_kind])
    bad = [f for f in payload.format_order if f not in allowed]
    if bad:
        raise HTTPException(
            status_code=400,
            detail=tr(
                "unknown formats for {format_kind}: {formats}",
                format_kind=format_kind,
                formats=", ".join(bad),
            ),
        )
    if payload.min_size_mb < 0 or payload.max_size_mb <= payload.min_size_mb:
        raise HTTPException(status_code=400, detail="invalid size bounds")
    if payload.cutoff is not None and payload.cutoff not in payload.format_order:
        raise HTTPException(
            status_code=400,
            detail=tr(
                "cutoff must be one of the allowed formats: {formats}",
                formats=payload.format_order,
            ),
        )

    set_profile(format_kind, payload)
    return get_profile(format_kind)
