"""Is this the same book? Title and author matching shared by discovery,
reading lists, the grab sweep, the import pipeline and the library scan.

Kept free of database access so every rule is unit-testable on its own.
"""

from __future__ import annotations

import re
import unicodedata

# Languages written in the Latin alphabet. A library limited to these never
# wants a title that has no Latin letters in it (a Hebrew or Korean edition
# record that a metadata provider lists among an author's works).
LATIN_LANGUAGES = {
    "en", "fr", "de", "es", "it", "pt", "nl", "sv", "da", "no", "nb", "nn", "fi",
    "pl", "cs", "sk", "hu", "ro", "hr", "sl", "et", "lv", "lt", "tr", "id", "ms",
    "ca", "eu", "gl", "ga", "cy", "is", "af", "sw", "tl", "vi", "sq", "mt", "la",
}
_ISO3 = {
    "eng": "en", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "spa": "es",
    "ita": "it", "por": "pt", "dut": "nl", "nld": "nl", "swe": "sv", "dan": "da",
    "nor": "no", "fin": "fi", "pol": "pl", "heb": "he", "kor": "ko", "jpn": "ja",
    "chi": "zh", "zho": "zh", "rus": "ru", "ara": "ar", "gre": "el", "ell": "el",
}

_ARTICLES = ("the", "a", "an")
_BRACKETS = re.compile(r"\(([^)]*)\)|\[([^\]]*)\]")
_A_NOVEL = re.compile(r"[\s:,.\-–—]*\ba novel\s*$")
# "Book 2 - ", "02 - ", "2. ", "Vol. 3 - " in front of a folder name.
_FOLDER_NUMBER = re.compile(
    r"^\s*(?:(?:book|vol(?:ume)?\.?|part|#)\s*)?\d+(?:\.\d+)?\s*(?:-|\.|:)\s+", re.I
)


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text)
    return "".join(c for c in t if not unicodedata.combining(c)).lower().replace("&", " and ")


def words(text: str | None) -> list[str]:
    """Lower-case Latin words and numbers, accents dropped."""
    if not text:
        return []
    return re.findall(r"[a-z0-9]+", _fold(text))


def _key(text: str) -> str:
    ws = words(text)
    if len(ws) > 1 and ws[0] in _ARTICLES:
        ws = ws[1:]
    return " ".join(ws)


def normalize_title(title: str | None) -> str:
    """Main title only: lower case, no accents, punctuation, subtitle or
    leading article. Loose on purpose (reading-list matching, which then
    checks the author). A title with no Latin letters normalizes to ""."""
    if not title:
        return ""
    t = re.split(r"\s*[:(\[]", _fold(title), maxsplit=1)[0]
    return _key(t)


def _parts(title: str) -> tuple[str, list[str], list[str]]:
    """(full key, shorter keys, bracket keys) for a title.

    Brackets without a colon are dropped as noise: a series name, an ISBN,
    "(Forward collection)", "(Spanish)". A bracket with a colon names the book
    ("(Book III: Lesser Evil)"), so it stays, and its tail is a bracket key.
    A trailing "A Novel" goes. Shorter keys are the parts before and after the
    first colon; only ones of two words or more are kept.
    """
    t = _fold(title)
    tails: list[str] = []

    def bracket(m: re.Match) -> str:
        inner = m.group(1) if m.group(1) is not None else m.group(2)
        if ":" in inner:
            tail = _key(inner.split(":", 1)[1])
            if len(tail.split()) >= 2:
                tails.append(tail)
            return f" {inner.replace(':', ' ')} "
        return " "

    body = _BRACKETS.sub(bracket, t)
    body = _A_NOVEL.sub("", body.strip())
    full = _key(body)
    shorter: list[str] = []
    if ":" in body:
        before, after = body.split(":", 1)
        for part in (_key(before), _key(after)):
            if len(part.split()) >= 2 and part != full:
                shorter.append(part)
    return full, shorter, tails


def title_key(title: str | None) -> str:
    """The title as compared: "Ready Player Two (9781524761356)" -> "ready player two"."""
    return _parts(title)[0] if title else ""


def same_title(a: str | None, b: str | None) -> bool:
    """Same book by title.

    Equal keys, or one title equal to a two-word-or-longer part of the other
    ("Cosmic Queries" ~ "Cosmic Queries: StarTalk's Guide ..."; "Lesser Evil" ~
    "Star Wars: Thrawn Ascendancy (Book III: Lesser Evil)"). Never two parts of
    each other, so "Thrawn: Alliances" is not "Thrawn: Treason", nor "Thrawn".
    A title with no Latin letters has to be written the same.
    """
    if not a or not b:
        return False
    fa, sa, ta = _parts(a)
    fb, sb, tb = _parts(b)
    if not fa or not fb:
        return a.strip().casefold() == b.strip().casefold()
    return fa == fb or fa in sb or fa in tb or fb in sa or fb in ta


def author_key(name: str | None) -> str:
    """Family name, normalized: "J.R.R. Tolkien" and "Tolkien, J. R. R." -> "tolkien"."""
    if not name:
        return ""
    n = _fold(name)
    if "," in n:  # "Cline, Ernest": the family name comes first
        n = n.split(",", 1)[0]
    n = re.sub(r"\b(jr|sr|ii|iii|iv|phd|md)\b\.?", " ", n)
    found = re.findall(r"[a-z0-9]+", n)
    return found[-1] if found else ""


def release_matches(release_title: str, book_title: str, author: str | None = None) -> bool:
    """Could this indexer release be this book?

    Every word of the book's title has to be in the release's name, in any
    order. "Star Wars: Thrawn Ascendancy (Book III: Lesser Evil)" also matches
    on "Lesser Evil" alone. A one-word title needs the author's family name
    too, so "Contact" doesn't pick up "First Contact" by someone else. A title
    with no Latin letters has to appear as written.
    """
    if not book_title:
        return False
    full, shorter, tails = _parts(book_title)
    if not full:
        return book_title.strip().casefold() in (release_title or "").casefold()
    have = set(words(release_title))
    forms = [full] + (tails or shorter)
    for form in forms:
        wanted = form.split()
        if wanted and all(w in have for w in wanted):
            if len(wanted) > 1:
                return True
            family = author_key(author)
            if not family or family in have:
                return True
    return False


def contains_title(text: str | None, book_title: str | None) -> bool:
    """Is the book's title inside this longer title? "Dunk and Egg 1 - The
    Hedge Knight" contains "The Hedge Knight"; "Quidditch Through the Ages by
    Kennilworthy Whisp" contains "Quidditch Through the Ages"."""
    if not text or not book_title:
        return False
    full = title_key(book_title)
    if not full:
        return book_title.strip().casefold() in text.casefold()
    have = set(words(text))
    return all(w in have for w in full.split())


def folder_title(name: str) -> str:
    """The book title a library folder is named after: "Book 2 - Ready Player
    Two" -> "Ready Player Two"."""
    return _FOLDER_NUMBER.sub("", name).strip()


def display_name(name: str | None) -> str:
    """"Cline, Ernest" -> "Ernest Cline"; anything else unchanged."""
    if not name:
        return ""
    n = name.strip()
    if n.count(",") == 1 and ";" not in n:
        last, first = (p.strip() for p in n.split(","))
        if first and last and len(first.split()) <= 3:
            return f"{first} {last}"
    return n


def file_as(name: str | None) -> str:
    """"Ernest Cline" -> "Cline, Ernest", for sorting."""
    n = display_name(name)
    parts = n.split()
    if len(parts) < 2:
        return n
    return f"{parts[-1]}, {' '.join(parts[:-1])}"


def language_code(language: str | None) -> str:
    """ "en", "en-US", "eng" -> "en"."""
    lang = (language or "").strip().lower().replace("_", "-").split("-")[0]
    return _ISO3.get(lang, lang)


def wanted_language(title: str | None, language: str | None, allowed: set[str]) -> bool:
    """Should a metadata record in this language (and script) be added?

    `allowed` is the library's languages; empty means every language. A known
    language outside it is refused; an unknown one is judged by its script.
    """
    if not allowed:
        return True
    lang = language_code(language)
    if lang:
        return lang in allowed
    if allowed <= LATIN_LANGUAGES and title and not title_key(title):
        return False
    return True
