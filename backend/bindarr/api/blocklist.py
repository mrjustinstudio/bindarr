"""Blocklist API (Activity page) and the Kavita connection test."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import BlocklistEntry
from ..services import audiobookshelf, kavita

router = APIRouter()


class BlocklistOut(BaseModel):
    id: int
    book_id: int
    book_title: str | None
    author_name: str | None
    format: str
    release_title: str
    indexer: str | None
    reason: str | None
    created_at: datetime | None


@router.get("")
def list_blocklist(limit: int = 500, session: Session = Depends(get_session)) -> list[BlocklistOut]:
    rows = (
        session.query(BlocklistEntry)
        .order_by(BlocklistEntry.created_at.desc(), BlocklistEntry.id.desc())
        .limit(max(1, min(limit, 5000)))
        .all()
    )
    return [
        BlocklistOut(
            id=r.id,
            book_id=r.book_id,
            book_title=r.book.title if r.book else None,
            author_name=r.book.author.name if r.book and r.book.author else None,
            format=r.format.value if r.format else "",
            release_title=r.release_title,
            indexer=r.indexer,
            reason=r.reason,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.delete("/{entry_id}")
def delete_blocklist_entry(entry_id: int, session: Session = Depends(get_session)) -> dict:
    row = session.get(BlocklistEntry, entry_id)
    if row is None:
        raise HTTPException(status_code=404, detail="blocklist entry not found")
    session.delete(row)
    session.commit()
    return {"deleted": True}


@router.post("/kavita-test")
async def kavita_test() -> dict:
    return await kavita.test()


@router.post("/audiobookshelf-test")
async def audiobookshelf_test() -> dict:
    return await audiobookshelf.test()
