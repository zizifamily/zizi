"""The family's offline reference documents: store chunks, find the ones a question needs.

Crisis and household questions ("čo robiť pri výpadku prúdu?") get the best matching
chunks of the handbooks in the turn context, with title and page so Zizi can cite them.
Extraction from PDF lives in zizi_docs (it needs pypdf); this module is stdlib only.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass

from .db import now
from .memory import _DEACCENT, _WORD_RE, stems

CANDIDATES = 30
RESULTS = 3
_DOSE_RE = re.compile(r"\b(kolko|davk\w*|kolkokrat|ako casto|mozem dat|moze dostat|mozem podat)\b")
_WEIGHT_RE = re.compile(r"\b(\d{1,3})\s*(?:kg|kil)")
_KG_RE = re.compile(r"(?:(\d{1,3})\s*[–-]\s*)?(\d{1,3})\s*kg\b")


def _has_weight_row(text: str, weight: int) -> bool:
    """Whether a table names the weight: "15 kg" or a range around it ("14 – 16 kg")."""
    for low, high in _KG_RE.findall(text):
        if (int(low) if low else int(high)) <= weight <= int(high):
            return True
    return False
# "dávka", "dávkovanie" – not "dávkovač" (the syringe) or "predávkovanie".
_DOSE_WORD_RE = re.compile(r"davk(?!ovac)")
# How people say it vs how the leaflets and articles say it.
# How people ask, not what they ask about: "našiel som…, čo mám robiť?" must not need these
# words in the guide ("Našli ste dron").
_ASKING = {"robi", "rob", "mam", "mame", "mal", "mala", "mali", "treb", "moze", "mozem", "potrebuj",
           "nasi", "nasie", "nasl", "nasla", "nasli", "som", "kto", "spravi", "urobi", "povi", "vies", "viete"}
# Stems whose other forms change inside the word: "dieťa" / "deti", "deťom".
_ALTERNATIVES = {"dieta": ("dieta", "det"), "dietat": ("dietat", "det"), "die": ("diet", "det")}

_HEALTH_SYNONYMS = ((("senn",), ("alergick", "rinit")), (("teplot",), ("horuck",)), (("nadch",), ("rinit",)),
                    (("prechlad",), ("nadch", "kasel")), (("zvraca",), ("vracan", "nevoln")), (("boli hlav",), ("bolest hlav",)),
                    (("vsi", "vsu", "vsiv"), ("pediku",)), (("kiahn",), ("varicel",)))

# Words that make a message a preparedness question even without a question mark.
_TRIGGERS = ("kriz", "krizov", "vypad", "prud", "elektrin", "blackout", "povod", "zaplav", "evaku", "zasob",
             "siren", "kryt", "ukryt", "kyber", "vojn", "lekarnick", "nudz", "batozin", "priprav", "pozia",
             "hasic", "pitn", "jod", "radiac", "civiln", "agregat", "elektrocentral", "zachran", "uniku",
             "otrav", "hotovost", "dokument", "toalet", "varic", "sviec", "baterk", "powerbank",
             "teror", "strelc", "strelec", "strelb", "bomb", "vybuch", "podozriv", "dron", "munic", "granat", "nevybuch",
             "poplach", "mobiliz", "brann", "povolav", "vynimocn", "zakaz vychadz", "psychick", "panik",
             "dover", "linky pomoc", "linku pomoc", "krizova link", "trauma")


@dataclass(frozen=True)
class Chunk:
    title: str
    source: str
    page: int | None
    heading: str | None
    text: str
    file: str | None = None

    def line(self) -> str:
        where = ", ".join(p for p in (self.source, f"s. {self.page}" if self.page else None) if p)
        head = f"{self.heading}: " if self.heading else ""
        return f"- {self.title} ({where}) — {head}{self.text}"


def add_document(conn: sqlite3.Connection, title: str, source: str, file: str,
                 chunks: list[tuple[int | None, str | None, str]], category: str = "preparedness") -> int:
    """Store a document as (page, heading, text) chunks; re-importing a file replaces it."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM document_chunks WHERE document_id IN (SELECT id FROM documents WHERE file = ?)",
                     (file,))
        conn.execute("DELETE FROM documents WHERE file = ?", (file,))
        doc = conn.execute("INSERT INTO documents (title, source, file, imported_at, category) VALUES (?, ?, ?, ?, ?)",
                           (title, source, file, now(), category)).lastrowid
        conn.executemany("INSERT INTO document_chunks (document_id, page, heading, text) VALUES (?, ?, ?, ?)",
                         [(doc, page, heading, text) for page, heading, text in chunks])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return doc


def is_preparedness_question(plain_text: str) -> bool:
    """*plain_text* lower-cased without diacritics."""
    # "koľko vody mám mať doma pre 6 ľudí na 3 dni": water as a household reserve, not the weather
    reserve = re.search(r"\bvod[uyaeo]?\b", plain_text) and re.search(r"\b(doma|litr\w*|dni|dna)\b", plain_text)
    return any(trigger in plain_text for trigger in _TRIGGERS) or bool(reserve)


def search(conn: sqlite3.Connection, query: str, limit: int = RESULTS, category: str = "preparedness",
           ignore: set[str] = frozenset()) -> list[Chunk]:
    """Chunks of one category matching most of the question's word stems, best first.

    *ignore*: stems that cannot be in the documents (family names), left out of "most"."""
    plain = query.lower().translate(_DEACCENT)
    wanted = [s for s in stems(query) if s not in ignore and s not in _ASKING]
    dose = bool(_DOSE_RE.search(plain))
    found_weight = _WEIGHT_RE.search(plain)
    weight = found_weight.group(1) if found_weight else ""
    dose = dose or bool(weight)
    if dose:
        wanted.append("davk")   # "koľko môže…", "koľkokrát denne" ask for the dosage section
    if category == "health":
        wanted += [w for said, written in _HEALTH_SYNONYMS if any(x in plain for x in said) for w in written]
        wanted = list(dict.fromkeys(wanted))
    if not wanted:
        return []
    match = " OR ".join(f'"{alt}"*' for stem in wanted for alt in _ALTERNATIVES.get(stem, (stem,)))
    rows = conn.execute(
        f"""SELECT c.page, c.heading, c.text, d.title, d.source, d.file FROM document_chunks_fts f
            JOIN document_chunks c ON c.id = f.rowid JOIN documents d ON d.id = c.document_id
            WHERE document_chunks_fts MATCH ? AND d.category = ? ORDER BY bm25(document_chunks_fts)
            LIMIT {CANDIDATES}""",
        (match, category)).fetchall()
    # The documents the question names by title ("Nurofen") are candidates even where the
    # chunk itself does not repeat the name.
    named_docs = [d for d, title in conn.execute("SELECT id, title FROM documents WHERE category = ?", (category,))
                  if any(len(s) >= 4 and w.startswith(s) for s in wanted
                         for w in _WORD_RE.findall(title.lower().translate(_DEACCENT)))]
    if named_docs:
        marks = ",".join("?" * len(named_docs))
        rows = list(rows) + conn.execute(
            f"""SELECT c.page, c.heading, c.text, d.title, d.source, d.file FROM document_chunks c
                JOIN documents d ON d.id = c.document_id WHERE d.id IN ({marks}) ORDER BY c.id""",
            named_docs).fetchall()
    # bm25 alone favours a chunk repeating one common word; require most of the question.
    needed = max(1, math.ceil(len(wanted) / 2))
    scored, seen = [], set()
    for rank, row in enumerate(rows):
        if (row["title"], row["page"], row["text"]) in seen:
            continue
        seen.add((row["title"], row["page"], row["text"]))
        words = set(_WORD_RE.findall(f"{row['heading'] or ''} {row['text']}".lower().translate(_DEACCENT)))
        hits = sum(any(w.startswith(alt) for w in words for alt in _ALTERNATIVES.get(s, (s,))) for s in wanted)
        # A question naming the document itself ("koľko Nurofenu…") needs nothing more.
        title = set(_WORD_RE.findall(row["title"].lower().translate(_DEACCENT)))
        # How many of the question's words the title holds: "rehydratačného roztoku pri hnačke" names
        # the ORS label better than the one word "roztok" names every syrup.
        naming = sum(len(s) >= 4 and any(w.startswith(s) for w in title) for s in wanted)
        named = naming > 0
        hits += named and not any(w.startswith(s) for s in wanted for w in words if any(t.startswith(s) for t in title))
        if hits >= needed or (named and hits >= 2):
            # The document the question names, and for a dosage question its dosage part, come first.
            score = hits + 2 * naming + (3 if dose and any(_DOSE_WORD_RE.match(w) for w in words) else 0)
            if weight and " kg" in f" {row['text']}".lower():
                # The table by body weight; best the one with a row for the asked weight ("13 – 15 kg").
                score += 3 + 3 * _has_weight_row(row["text"], int(weight))
            scored.append((-score, rank, Chunk(row["title"], row["source"], row["page"], row["heading"], row["text"],
                                                      row["file"])))
    return [chunk for *_, chunk in sorted(scored, key=lambda s: s[:2])[:limit]]


# Words in many titles that say nothing about the topic ("písomná informácia pre používateľa").
_TITLE_NOISE = {"pisom", "infor", "pouzi", "suhrn", "chara", "vlast", "pomoc", "pripr", "prirc", "letak", "sloven"}


def names_a_title(conn: sqlite3.Connection, plain_text: str, category: str) -> bool:
    """Whether the question names a document of the category ("koľko Nurofenu…" → the Nurofen leaflet)."""
    words = {w[:5] for w in _WORD_RE.findall(plain_text) if len(w) >= 5} - _TITLE_NOISE
    if not words:
        return False
    for (title,) in conn.execute("SELECT title FROM documents WHERE category = ?", (category,)):
        if words & {w[:5] for w in _WORD_RE.findall(title.lower().translate(_DEACCENT)) if len(w) >= 5}:
            return True
    return False
