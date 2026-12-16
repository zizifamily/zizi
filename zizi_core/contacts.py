"""Contacts of each family member: mobiles, e-mails, the school a child goes to, where a parent works.

Parents enter them in Settings. Zizi gets them as lines only when a question asks for a
number, an e-mail, an address, a school or a workplace, and only of the members the question
names (all of them when it names nobody)."""

from __future__ import annotations

import re
import sqlite3

from .db import now
from .memory import _DEACCENT, _WORD_RE

KINDS = {"mobile": "mobil", "email": "e-mail", "school": "škola", "work": "práca", "other": "iné"}
MAX_LABEL, MAX_VALUE = 80, 200

_PHONE_RE = re.compile(r"^\+?[0-9 /()-]{6,20}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# "aké je číslo na mamu", "kde robí Andrea", "adresa Bertkinej školy", "mail na Martina"
_ASKS = ("cisl", "telefon", "mobil", "mail", "adres", "kontakt", "kde robi", "kde pracuj", "do prace", "v praci",
         "zamestnan", "firm", "kam chodi", "ktoru skol", "aku skol", "ktora skola", "aka skola")


class ContactError(ValueError):
    pass


def _clean(kind: str, label: str | None, value: str | None) -> tuple[str, str | None, str]:
    if kind not in KINDS:
        raise ContactError("Neznámy druh kontaktu.")
    value = " ".join(str(value or "").split())
    label = " ".join(str(label or "").split())[:MAX_LABEL] or None
    if not value:
        raise ContactError("Kontakt je prázdny.")
    if len(value) > MAX_VALUE:
        raise ContactError(f"Kontakt je príliš dlhý (najviac {MAX_VALUE} znakov).")
    if kind == "mobile" and not _PHONE_RE.match(value):
        raise ContactError("Telefónne číslo môže mať len číslice, medzery a + na začiatku.")
    if kind == "email":
        value = value.replace(" ", "")
        if not _EMAIL_RE.match(value):
            raise ContactError("E-mail má tvar meno@domena.sk.")
    return kind, label, value


def save(conn: sqlite3.Connection, member_id: int, kind: str, label: str | None, value: str,
         contact_id: int | None = None) -> int:
    kind, label, value = _clean(kind, label, value)
    if not conn.execute("SELECT 1 FROM members WHERE id = ?", (member_id,)).fetchone():
        raise ContactError("Neznámy člen rodiny.")
    if contact_id:
        cur = conn.execute("UPDATE member_contacts SET kind = ?, label = ?, value = ?, updated_at = ? "
                           "WHERE id = ? AND member_id = ? AND archived_at IS NULL",
                           (kind, label, value, now(), contact_id, member_id))
        if not cur.rowcount:
            raise ContactError("Taký kontakt neexistuje.")
        return contact_id
    return conn.execute("INSERT INTO member_contacts (member_id, kind, label, value, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (member_id, kind, label, value, now(), now())).lastrowid


def archive(conn: sqlite3.Connection, contact_id: int) -> bool:
    return bool(conn.execute("UPDATE member_contacts SET archived_at = ? WHERE id = ? AND archived_at IS NULL",
                             (now(), contact_id)).rowcount)


def of_members(conn: sqlite3.Connection) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for row in conn.execute("SELECT id, member_id, kind, label, value FROM member_contacts "
                            "WHERE archived_at IS NULL ORDER BY member_id, id"):
        out.setdefault(row["member_id"], []).append(dict(row))
    return out


def _plain(text: str) -> str:
    return text.lower().translate(_DEACCENT)


def asks_for_contact(plain_text: str) -> bool:
    return any(a in plain_text for a in _ASKS)


def lines(conn: sqlite3.Connection, question: str) -> list[str]:
    """The asked members' contacts, one line each, when the question asks for one."""
    plain = _plain(question)
    if not asks_for_contact(plain):
        return []
    contacts = of_members(conn)
    members = list(conn.execute("SELECT id, name, COALESCE(display_name, name) AS who, relation FROM members "
                                "ORDER BY id"))
    words = [_plain(w) for w in _WORD_RE.findall(question)]
    # "Bertkina škola", "Martinovi", "mamin mobil": a word starting like a name or relation.
    named = [m for m in members
             if any(len(n) >= 3 and any(w.startswith(n[:max(3, min(4, len(n) - 2))]) for w in words)
                    for n in {_plain(m["name"]), _plain(m["who"]), _plain(m["relation"] or "")} if n)]
    out = []
    for m in named or members:
        parts = [f"{KINDS[c['kind']]}: " + (f"{c['label']}, {c['value']}" if c["label"] else c["value"])
                 for c in contacts.get(m["id"], [])]
        if parts:
            out.append(f"Kontakty – {m['who']}: " + "; ".join(parts) + ".")
    if not out:
        return [_MISSING]
    out.append("Kontakty uvádzaj presne, ako sú napísané; iné čísla ani adresy nevymýšľaj.")
    return out


_MISSING = ("Kontakty, na ktoré sa pýta, v Zizi zadané nie sú; nevymýšľaj ich. Rodič ich zadá v appke: "
            "Nastavenia → Rodina → + Kontakt (mobil, e-mail, škola, práca).")
