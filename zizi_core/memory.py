"""Family memory: remember / find / update / forget with permissions enforced in SQL.

Visibility rules (applied before the model ever sees a fact):
  * shared facts      — every recognised member
  * private facts     — the owner; parents also see their children's private facts
  * 'medium' assurance (voice/face only) sees shared facts only
Changing or deleting a fact needs 'high' assurance and authorship, ownership or the
parent role. Every operation is written to audit_log.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from .db import now
from .identity import Identity

MAX_TEXT = 500

# Inflection-heavy Slovak: match on word stems, skip words that carry no meaning.
_STOPWORDS = frozenset("""
    a aj ako aky aka ake akeho ale alebo by co ci do este i je ja ju k kde kedy kto ktory ktora
    ma mam mas me mi mne moj moja moje na nad nas nase nasa nasej nasho nie o od po pod pre pri
    s sa si so su ta tak tam ten to tu ty u uz v vo z za ze zo
""".split())
_WORD_RE = re.compile(r"\w+", re.UNICODE)


class ZiziError(Exception):
    """A refused or failed memory operation; the message is safe to show the user."""


@dataclass(frozen=True)
class Fact:
    id: int
    text: str
    scope: str
    owner: str | None
    author: str
    created_at: str

    def line(self) -> str:
        where = "zdieľané" if self.scope == "shared" else f"súkromné: {self.owner}"
        return f"[#{self.id}] {self.text} ({where}; zadal {self.author}, {self.created_at[:10]})"

    def as_dict(self) -> dict:
        return {"id": self.id, "text": self.text, "scope": self.scope, "owner": self.owner,
                "author": self.author, "created_at": self.created_at}


_FACT_SELECT = """
    SELECT f.id, f.text, f.scope, f.created_at, f.author_id, f.owner_id,
           COALESCE(o.display_name, o.name) AS owner, COALESCE(a.display_name, a.name) AS author
    FROM facts f
    JOIN members a ON a.id = f.author_id
    LEFT JOIN members o ON o.id = f.owner_id
"""


def _visible_sql(who: Identity, t: str = "f") -> tuple[str, list]:
    """WHERE fragment selecting the live rows of table alias *t* that *who* may read."""
    if who.assurance != "high":
        return f"{t}.deleted_at IS NULL AND {t}.scope = 'shared'", []
    if who.role == "parent":
        return (f"{t}.deleted_at IS NULL AND ({t}.scope = 'shared' OR {t}.owner_id = ? "
                f"OR {t}.owner_id IN (SELECT id FROM members WHERE role = 'child'))", [who.member_id])
    return f"{t}.deleted_at IS NULL AND ({t}.scope = 'shared' OR {t}.owner_id = ?)", [who.member_id]


def _row_to_fact(row: sqlite3.Row) -> Fact:
    return Fact(row["id"], row["text"], row["scope"], row["owner"], row["author"], row["created_at"])


def _audit(conn: sqlite3.Connection, who: Identity, action: str, fact_id: int | None, detail: str = "") -> None:
    conn.execute("INSERT INTO audit_log (ts, member_id, action, fact_id, detail) VALUES (?, ?, ?, ?, ?)",
                 (now(), who.member_id, action, fact_id, detail))


# Models copy fact lines back verbatim: "[#3] Pes sa volá Bimbo. (zdieľané; zadal Martin, 2026-10-20)".
_LINE_PREFIX_RE = re.compile(r"^\[#\d+\]\s*")
_LINE_SUFFIX_RE = re.compile(r"\s*\((?:zdieľané|súkromné: [^;()]*); zadal [^()]*\)\s*$")


def _clean_text(text: str) -> str:
    text = " ".join((text or "").split())
    text = _LINE_SUFFIX_RE.sub("", _LINE_PREFIX_RE.sub("", text))
    if not text:
        raise ZiziError("Text faktu je prázdny.")
    if len(text) > MAX_TEXT:
        raise ZiziError(f"Fakt je príliš dlhý (max {MAX_TEXT} znakov). Rozdeľ ho na viac faktov.")
    return text


# Long case endings (unaccented): cutting two letters leaves "rehydratacne" from "rehydratačného",
# which no longer finds "rehydratačný".
_LONG_ENDINGS = ("ieho", "iemu", "iach", "iami", "eho", "emu", "ymi", "ych", "ich", "ach", "ami", "ovi", "och")


def _stem(plain: str) -> str:
    if len(plain) <= 4:
        return plain
    stem = plain[:max(3, len(plain) - 2)]
    for ending in _LONG_ENDINGS:
        if plain.endswith(ending) and len(plain) - len(ending) >= 4:
            return min(stem, plain[:-len(ending)], key=len)
    return stem


def stems(text: str) -> list[str]:
    """Unaccented word stems of the meaningful words: 'farbu' -> 'farb', so inflections match."""
    out = []
    for word in _WORD_RE.findall(text.lower()):
        plain = word.translate(_DEACCENT)
        if len(plain) < 3 or plain in _STOPWORDS or plain.isdigit():
            continue
        out.append(_stem(plain))
    return list(dict.fromkeys(out))


def _fts_query(text: str) -> str | None:
    """OR of word-stem prefixes, e.g. '"farb"*', for an FTS5 MATCH."""
    return " OR ".join(f'"{stem}"*' for stem in stems(text)) or None


_DEACCENT = str.maketrans("áäčďéíĺľňóôŕšťúýž", "aacdeillnoorstuyz")


def _get_visible(conn: sqlite3.Connection, who: Identity, fact_id: int) -> sqlite3.Row:
    where, params = _visible_sql(who)
    row = conn.execute(f"{_FACT_SELECT} WHERE f.id = ? AND {where}", [fact_id, *params]).fetchone()
    if row is None:
        raise ZiziError(f"Fakt #{fact_id} neexistuje alebo k nemu nemáš prístup.")
    return row


def _require_change_right(who: Identity, row: sqlite3.Row) -> None:
    if who.assurance != "high":
        raise ZiziError("Na zmenu alebo zmazanie faktu ťa musím spoľahlivo overiť (napr. cez telefón).")
    if who.role == "parent" or row["author_id"] == who.member_id or row["owner_id"] == who.member_id:
        return
    raise ZiziError(f"Fakt #{row['id']} môže zmeniť iba ten, kto ho zadal, alebo rodič.")


def remember(conn: sqlite3.Connection, who: Identity, text: str, scope: str = "shared") -> tuple[Fact, list[Fact]]:
    """Store a fact. Returns it plus visible facts that may say the same or contradict it."""
    text = _clean_text(text)
    if scope not in ("shared", "private"):
        raise ZiziError("scope musí byť 'shared' alebo 'private'.")
    similar = find(conn, who, text, limit=3)
    # The app may store an explicit command before the model calls the tool too: no duplicates.
    for fact in similar:
        if fact.text.casefold() == text.casefold() and fact.scope == scope:
            return fact, []
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT INTO facts (text, scope, owner_id, author_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (text, scope, who.member_id if scope == "private" else None, who.member_id, now()),
        )
        _audit(conn, who, "remember", cur.lastrowid)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    fact = _row_to_fact(conn.execute(f"{_FACT_SELECT} WHERE f.id = ?", (cur.lastrowid,)).fetchone())
    return fact, similar


def find(conn: sqlite3.Connection, who: Identity, query: str = "", limit: int = 8) -> list[Fact]:
    """Visible facts matching *query* best-first; the newest visible facts for an empty query."""
    where, params = _visible_sql(who)
    match = _fts_query(query)
    if match:
        rows = conn.execute(
            f"""{_FACT_SELECT} JOIN facts_fts ON facts_fts.rowid = f.id
                WHERE facts_fts MATCH ? AND {where} ORDER BY bm25(facts_fts) LIMIT ?""",
            [match, *params, limit],
        ).fetchall()
    else:
        rows = conn.execute(f"{_FACT_SELECT} WHERE {where} ORDER BY f.id DESC LIMIT ?",
                            [*params, limit]).fetchall()
    return [_row_to_fact(r) for r in rows]


def unique_match(conn: sqlite3.Connection, who: Identity, description: str) -> Fact | None:
    """The one visible fact *description* unambiguously points at, else None.

    A fact qualifies when some word of the description matches it and no other visible
    fact ("Bimbo" in "fakt o psovi Bimbo"); words shared by several facts don't count,
    and two facts each owning a unique word make it ambiguous.
    """
    where, params = _visible_sql(who)
    hits: set[int] = set()
    for term in (_fts_query(description) or "").split(" OR "):
        if not term:
            continue
        ids = [r[0] for r in conn.execute(
            f"SELECT f.id FROM facts f JOIN facts_fts ON facts_fts.rowid = f.id "
            f"WHERE facts_fts MATCH ? AND {where} LIMIT 2", [term, *params])]
        if len(ids) == 1:
            hits.add(ids[0])
    if len(hits) != 1:
        return None
    return _row_to_fact(conn.execute(f"{_FACT_SELECT} WHERE f.id = ?", (hits.pop(),)).fetchone())


def visible_count(conn: sqlite3.Connection, who: Identity) -> int:
    where, params = _visible_sql(who)
    return conn.execute(f"SELECT COUNT(*) FROM facts f WHERE {where}", params).fetchone()[0]


def update(conn: sqlite3.Connection, who: Identity, fact_id: int, new_text: str) -> Fact:
    """Replace a fact's text; the old version stays in history (deleted, linked by replaces_id)."""
    new_text = _clean_text(new_text)
    conn.execute("BEGIN IMMEDIATE")
    try:
        old = _get_visible(conn, who, fact_id)
        _require_change_right(who, old)
        conn.execute("UPDATE facts SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now(), who.member_id, fact_id))
        cur = conn.execute(
            """INSERT INTO facts (text, scope, owner_id, author_id, created_at, replaces_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (new_text, old["scope"], old["owner_id"], who.member_id, now(), fact_id),
        )
        _audit(conn, who, "update", cur.lastrowid, f"replaces #{fact_id}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return _row_to_fact(conn.execute(f"{_FACT_SELECT} WHERE f.id = ?", (cur.lastrowid,)).fetchone())


def forget(conn: sqlite3.Connection, who: Identity, fact_id: int) -> Fact:
    """Soft-delete a fact (recoverable from the database by an admin)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _get_visible(conn, who, fact_id)
        _require_change_right(who, row)
        conn.execute("UPDATE facts SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now(), who.member_id, fact_id))
        _audit(conn, who, "forget", fact_id)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return _row_to_fact(row)
