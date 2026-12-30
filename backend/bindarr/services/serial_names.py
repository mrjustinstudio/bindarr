"""Reading manga volumes and chapters, and magazine issue dates, out of
release and file names. Pure functions, used by the grab sweep (which
release is which volume or issue), the import (which file in a pack is
which volume) and magazine discovery (which issues exist).

Names look like:

  [Group] One Piece v01-v10 (Digital)       volumes 1-10
  One.Piece.Vol.105.(2023).(Digital)        volume 105
  Chainsaw Man c150-160                     chapters 150-160
  Wired - January 2027                      issue 2027-01
  The Economist 2027-01-03                  issue 2027-01-03
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

Range = tuple[float, float]

_NUM = r"(\d{1,4}(?:\.\d{1,2})?)"
_TO = r"\s*(?:-|–|~|to)\s*"
# "v01", "v01-v10", "v01-10": a bare v right before the number.
_V_BARE = re.compile(rf"(?<![a-z0-9])v{_NUM}(?:{_TO}v?{_NUM})?(?![0-9a-z])", re.I)
# "Vol. 1", "Volume 01", "Vols 1-5", "Volumes 1 to 10".
_V_WORD = re.compile(
    rf"(?<![a-z0-9])(?:vol|vols|volume|volumes|tome|tomo)\.?\s*{_NUM}(?:{_TO}(?:v|vol\.?\s*)?{_NUM})?(?![0-9])",
    re.I,
)
# "c001", "c001-050" ("c2c", a scan tag, isn't one: a letter follows).
_C_BARE = re.compile(rf"(?<![a-z0-9])c{_NUM}(?:{_TO}c?{_NUM})?(?![0-9a-z])", re.I)
_C_WORD = re.compile(
    rf"(?<![a-z0-9])(?:ch|chs|chap|chapter|chapters)\.?\s*{_NUM}(?:{_TO}(?:c|ch\.?\s*)?{_NUM})?(?![0-9])",
    re.I,
)


def _range(m: re.Match) -> Range:
    lo = float(m.group(1))
    hi = float(m.group(2)) if m.group(2) else lo
    return (lo, hi) if hi >= lo else (hi, lo)


def _first(patterns, text: str) -> Range | None:
    best = None
    for pat in patterns:
        m = pat.search(text)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), _range(m))
    return best[1] if best else None


def volumes(text: str) -> Range | None:
    """The volume or volume range a name says, or None."""
    return _first((_V_BARE, _V_WORD), text or "")


def chapters(text: str) -> Range | None:
    """The chapter or chapter range a name says, or None."""
    return _first((_C_BARE, _C_WORD), text or "")


def covers(rng: Range | None, number: float) -> bool:
    return rng is not None and rng[0] <= number <= rng[1]


def width(rng: Range | None) -> float:
    return 0.0 if rng is None else rng[1] - rng[0]


# ---- Names -------------------------------------------------------------

_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}")


def tokens(text: str) -> list[str]:
    t = (text or "").casefold().replace("'", "").replace("’", "")
    return re.findall(r"[^\W_]+", t)


def _rest_after(name: str, title: str) -> list[str] | None:
    """The words of a release name after the title's name, or None when the
    release doesn't start with the name. Bracketed parts ("[Group]",
    "(Digital)") are left out."""
    want = tokens(name)
    if not want:
        return None
    if want[0] == "the":
        want = want[1:] or want
    got = tokens(_BRACKETS.sub(" ", title or ""))
    if got and got[0] == "the" and want[0] != "the":
        got = got[1:]
    if got[: len(want)] != want:
        return None
    return got[len(want):]


_MARKER = re.compile(
    r"^(?:v\d+(?:\d|\.)*|c\d+|\d+|vol|vols|volume|volumes|ch|chs|chap|chapter|chapters|tome|tomo)$"
)
_MANGA_OK_WORDS = {"complete", "digital", "manga", "en", "eng", "english", "colored", "color", "official"}


def manga_name_matches(title: str, names: list[str]) -> bool:
    """The release is this manga: it starts with one of its names, and what
    follows is a volume or chapter, a number, a few tags like "Complete", or
    nothing (the rest in brackets). "Naruto Shippuden v01" is not Naruto."""
    for name in names:
        rest = _rest_after(name, title)
        if rest is None:
            continue
        if not rest or _MARKER.match(rest[0]) or rest[0] in _MANGA_OK_WORDS:
            return True
    return False


# ---- Magazine issue dates ------------------------------------------------

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
SEASONS = {"spring": 3, "summer": 6, "autumn": 9, "fall": 9, "winter": 12}


@dataclass(frozen=True)
class IssueDate:
    day: date
    # "day" for a weekly ("2027-01-03"), "month" for a monthly ("2027-01").
    precision: str

    @property
    def key(self) -> str:
        return self.day.isoformat() if self.precision == "day" else self.day.strftime("%Y-%m")

    def same_issue(self, other: IssueDate) -> bool:
        """Same issue: the same day, or the same month when either only
        names a month."""
        if self.precision == "day" and other.precision == "day":
            return self.day == other.day
        return (self.day.year, self.day.month) == (other.day.year, other.day.month)


def _year(tok: str) -> int | None:
    if len(tok) == 4 and tok.isdigit() and 1900 <= int(tok) <= 2100:
        return int(tok)
    return None


def _small(tok: str, hi: int) -> int | None:
    if tok.isdigit() and 1 <= len(tok) <= 2 and 1 <= int(tok) <= hi:
        return int(tok)
    return None


def _mk(y: int, m: int, d: int | None) -> IssueDate | None:
    try:
        return IssueDate(date(y, m, d or 1), "day" if d else "month")
    except ValueError:
        return None


def _date_in(words: list[str]) -> IssueDate | None:
    n = len(words)
    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < n else ""
        nxt2 = words[i + 2] if i + 2 < n else ""
        prev = words[i - 1] if i > 0 else ""
        y = _year(w)
        if y is not None:
            # 2027 01 03 / 2027 01
            m = _small(nxt, 12)
            if m is not None:
                d = _small(nxt2, 31)
                return _mk(y, m, d)
            # 2027 January
            if nxt in MONTHS:
                return _mk(y, MONTHS[nxt], None)
            continue
        if w in MONTHS:
            # January 2027, January 03 2027, January-February 2027
            if _year(nxt):
                return _mk(_year(nxt), MONTHS[w], None)
            d = _small(nxt, 31)
            if d is not None and _year(nxt2):
                return _mk(_year(nxt2), MONTHS[w], d)
            if nxt in MONTHS and _year(nxt2):
                return _mk(_year(nxt2), MONTHS[w], None)
            continue
        if w in SEASONS and _year(nxt):
            return _mk(_year(nxt), SEASONS[w], None)
        d = _small(w, 31)
        if d is not None and prev not in ("issue", "no", "nr", "number", "vol", "volume"):
            # 03 January 2027
            if nxt in MONTHS and _year(nxt2):
                return _mk(_year(nxt2), MONTHS[nxt], d)
            # 01 2027 (month first)
            if _small(w, 12) is not None and _year(nxt):
                return _mk(_year(nxt), int(w), None)
    return None


def issue_date(title: str) -> IssueDate | None:
    """The issue date a name says ("January 2027", "2027-01-03", "01.2027",
    "Winter 2026"), or None."""
    return _date_in(tokens(title))


_MAG_OK_FIRST = set(MONTHS) | set(SEASONS) | {"issue", "no", "nr", "number", "vol", "volume", "edition"}


def magazine_issue(title: str, name: str) -> IssueDate | None:
    """The issue of this magazine a release is, or None: the release starts
    with the magazine's name, the next word is a date (or "Issue", "No."),
    and a date can be read from what follows. "Wired UK - January 2027" is
    not Wired."""
    rest = _rest_after(name, title)
    if not rest:
        return None
    first = rest[0]
    if not (first in _MAG_OK_FIRST or first.isdigit()):
        return None
    return _date_in(rest)


def parse_issue_key(key: str) -> IssueDate | None:
    """"2027-01" or "2027-01-03" back to an IssueDate."""
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", key or "")
    if not m:
        return None
    return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None)
