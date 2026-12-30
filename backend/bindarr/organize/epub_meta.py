"""What an EPUB says it is: title, authors, language and ISBNs from its OPF.

Used to catch a download that is a different book from the one wanted
before it is filed (a Hebrew "Ready Player One" record that fetched
"Ready Player Two", an "Artemis" that is really "Project Hail Mary").
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from ..services.matching import contains_title, same_title, title_key, words

log = logging.getLogger(__name__)

_DC = "{http://purl.org/dc/elements/1.1/}"
_CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"
MAX_OPF_BYTES = 2_000_000


@dataclass
class EpubMeta:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    language: str = ""
    isbns: set[str] = field(default_factory=set)


def _isbn13(raw: str) -> str | None:
    digits = re.sub(r"[^0-9Xx]", "", raw).upper()
    if len(digits) == 13 and digits.isdigit() and digits[:3] in ("978", "979"):
        return digits
    if len(digits) == 10:
        body = "978" + digits[:9]
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body))
        return body + str((10 - total % 10) % 10)
    return None


def read(path: Path) -> EpubMeta | None:
    """The EPUB's own details, or None when it can't be read (not a zip,
    no OPF, broken XML): an unreadable file is not taken as a wrong book."""
    try:
        with zipfile.ZipFile(path) as z:
            opf_name = None
            try:
                # Capped like the OPF: a tiny EPUB can declare a container.xml
                # that unpacks to gigabytes (a zip bomb).
                if z.getinfo("META-INF/container.xml").file_size > MAX_OPF_BYTES:
                    raise KeyError("container.xml too large")
                container = ET.fromstring(z.read("META-INF/container.xml"))
                root = container.find(f".//{_CONTAINER}rootfile")
                if root is not None:
                    opf_name = root.get("full-path")
            except (KeyError, ET.ParseError):
                pass
            if not opf_name:
                opf_name = next((n for n in z.namelist() if n.lower().endswith(".opf")), None)
            if not opf_name:
                return None
            info = z.getinfo(opf_name)
            if info.file_size > MAX_OPF_BYTES:
                return None
            opf = ET.fromstring(z.read(opf_name))
    except (OSError, zipfile.BadZipFile, KeyError, ET.ParseError, ValueError):
        log.debug("could not read the OPF of %s", path, exc_info=True)
        return None

    meta = EpubMeta()
    title = opf.find(f".//{_DC}title")
    if title is not None and title.text:
        meta.title = title.text.strip()
    meta.authors = [c.text.strip() for c in opf.iter(f"{_DC}creator") if c.text and c.text.strip()]
    lang = opf.find(f".//{_DC}language")
    if lang is not None and lang.text:
        meta.language = lang.text.strip()
    for ident in opf.iter(f"{_DC}identifier"):
        isbn = _isbn13(ident.text or "") if ident.text and re.search(r"\d{9}", ident.text) else None
        if isbn:
            meta.isbns.add(isbn)
    return meta


def is_book(meta: EpubMeta, title: str | None, isbn13: str | None) -> bool:
    """Is this EPUB the wanted book? Yes when an ISBN matches, the titles are
    the same book, or the EPUB's longer title contains the wanted one (or the
    other way round, for an EPUB title of two words or more). No title inside:
    can't tell, so yes."""
    if isbn13:
        wanted = _isbn13(isbn13)
        if wanted and wanted in meta.isbns:
            return True
    if not meta.title or not title:
        return True
    if same_title(meta.title, title) or contains_title(meta.title, title):
        return True
    inner = title_key(meta.title)
    if len(inner.split()) >= 2 and all(w in set(words(title)) for w in inner.split()):
        return True
    return False
