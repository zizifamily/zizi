"""The family's own country's leaflet next to a Slovak one (stdlib only: the Hermes plugin uses it).

Health questions are searched in Slovak, so they find the Slovak leaflets. For a family abroad,
zizi_leaflets imported the leaflet of the same product sold in their country, or of a local
equivalent, as "<cc>--<Slovak key stem>.<format>". This module finds it for a Slovak leaflet and
picks its sections the question is about: the dosage for a dosage question, the row for the
child's weight, otherwise the parts that share the most words with the question as asked.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from functools import lru_cache
from pathlib import Path

from . import emergency
from .documents import Chunk, _DOSE_RE, _WEIGHT_RE, _has_weight_row

# How the leaflets name the dosage part ("Wie ist … einzunehmen", "Dawkowanie", "Posología" …).
_DOSE_WORDS = ("davk", "dosier", "dosis", "einzunehm", "anzuwend", "dawk", "przyjmowa", "adag", "doz",
               "posolog", "dose", "dosag", "how to take", "how to use")
_WORD_RE = re.compile(r"\w+", re.UNICODE)
RESULTS = 2
SLOVAK_LIST = Path(__file__).resolve().parents[1] / "content" / "leaflets" / "sk.json"
_LOCAL_RE = re.compile(r"^[a-z]{2}--")


@lru_cache(maxsize=1)
def slovak_leaflets() -> frozenset[str]:
    """The file names of the Slovak leaflets (ŠÚKL and makers' instructions)."""
    try:
        return frozenset(i["item"] for i in json.loads(SLOVAK_LIST.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return frozenset()


def shown(chunk: Chunk, lang: str, cc: str) -> bool:
    """Whether a health source goes to a member speaking *lang* in country *cc*.

    Zizi's health sources are Slovak. A member who speaks another language gets none of them,
    except the Slovak leaflets while the family lives in Slovakia (the packs they buy there);
    a family abroad gets its own country's leaflets instead (local_lines)."""
    file = chunk.file or ""
    if _LOCAL_RE.match(file) or lang == "sk":
        return True
    return file in slovak_leaflets() and cc in ("SK", "")


def _plain(text: str) -> str:
    text = text.lower().replace("ł", "l").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _stems(text: str) -> set[str]:
    return {w[:5] for w in _WORD_RE.findall(_plain(text)) if len(w) >= 4 and not w.isdigit()}


def local_document(conn: sqlite3.Connection, slovak_file: str | None, cc: str) -> int | None:
    """The id of the country's leaflet standing for the Slovak one."""
    if not slovak_file or not cc or cc == "SK":
        return None
    stem = slovak_file.rsplit(".", 1)[0]
    row = conn.execute("SELECT id FROM documents WHERE category = 'health' AND file LIKE ? ESCAPE '\\' LIMIT 1",
                       (f"{cc.lower()}--{stem.replace('_', chr(92) + '_')}.%",)).fetchone()
    return row[0] if row else None


def sections(conn: sqlite3.Connection, document: int, routed: str, asked: str) -> list[Chunk]:
    """The leaflet's parts for the question: *routed* is it in Slovak, *asked* as the family said it."""
    plain = _plain(routed)
    dose = bool(_DOSE_RE.search(plain)) or bool(_WEIGHT_RE.search(plain))
    found = _WEIGHT_RE.search(plain)
    weight = int(found.group(1)) if found else 0
    wanted = _stems(asked)
    rows = conn.execute("""SELECT c.page, c.heading, c.text, d.title, d.source, d.file FROM document_chunks c
                           JOIN documents d ON d.id = c.document_id WHERE d.id = ? ORDER BY c.id""",
                        (document,)).fetchall()
    scored = []
    for order, (page, heading, text, title, source, file) in enumerate(rows):
        words = _plain(f"{heading or ''} {text}")
        # Shared words decide only among equals: a long warning repeats the medicine's name more
        # often than the dosage table does.
        score = min(len(wanted & _stems(words)), 3)
        if dose and any(w in words for w in _DOSE_WORDS):
            score += 3
        if weight and re.search(r"\d\s*kg", words):
            score += 5 + 5 * _has_weight_row(words, weight)
        if score:
            scored.append((-score, order, Chunk(title, source, page, heading, text, file)))
    best = sorted(scored, key=lambda s: s[:2])[:RESULTS]
    out = []
    for _, order, chunk in best:
        # A dosage table runs on into the next piece of the leaflet: the rows for heavier children.
        # The table can start at the end of one piece and fill the next two.
        text, last = chunk.text, chunk.text
        for following in rows[order + 1:order + 3]:
            if not (weight and re.search(r"\d\s*kg", _plain(last))):
                break
            last = following[2]
            text = f"{text} {last}"
        if text != chunk.text:
            chunk = Chunk(chunk.title, chunk.source, chunk.page, chunk.heading, text, chunk.file)
        out.append(chunk)
    return out


def local_lines(conn: sqlite3.Connection, found: list[Chunk], routed: str, asked: str) -> list[str]:
    """For the Slovak leaflets in *found*: the parts of the family's own country's leaflets."""
    cc = emergency.country(conn)
    lines, seen = [], set()
    for chunk in found:
        document = local_document(conn, chunk.file, cc)
        if document is None or document in seen:
            continue
        seen.add(document)
        lines += [part.line() for part in sections(conn, document, routed, asked)]
    if lines:
        lines.insert(0, f"Leták lieku, ako sa predáva v krajine rodiny ({emergency.where(conn)}) – "
                        "dávkovanie a upozornenia ber z neho, nie zo slovenského:")
    return lines


def local_title(conn: sqlite3.Connection, slovak_file: str | None, cc: str) -> str | None:
    """The name of the product standing for a Slovak leaflet in the family's country."""
    document = local_document(conn, slovak_file, cc)
    if document is None:
        return None
    (title,) = conn.execute("SELECT title FROM documents WHERE id = ?", (document,)).fetchone()
    return title
