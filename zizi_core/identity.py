"""Who is talking: channel identities -> family members, with an assurance level.

The identity always comes from the channel (CLI user, WhatsApp number, voice/face
recogniser), never from what the model or the speaker claims.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .db import now


@dataclass(frozen=True)
class Identity:
    member_id: int
    name: str
    role: str        # 'parent' | 'child'
    assurance: str   # 'high' | 'medium'

    @property
    def label(self) -> str:
        return f"{self.name} ({'rodič' if self.role == 'parent' else 'dieťa'})"


def resolve(conn: sqlite3.Connection, source: str, external_id: str | None) -> Identity | None:
    """The member behind a channel identity, or None when unknown (no access at all)."""
    if not external_id:
        return None
    row = conn.execute(
        """SELECT m.id, COALESCE(m.display_name, m.name) AS name, m.role, i.assurance
           FROM identities i JOIN members m ON m.id = i.member_id
           WHERE i.source = ? AND i.external_id = ?""",
        (source, str(external_id)),
    ).fetchone()
    return Identity(row["id"], row["name"], row["role"], row["assurance"]) if row else None


def add_member(conn: sqlite3.Connection, name: str, role: str, display_name: str | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO members (name, display_name, role, created_at) VALUES (?, ?, ?, ?)",
        (name, display_name, role, now()),
    )
    return cur.lastrowid


def link_identity(conn: sqlite3.Connection, member_id: int, source: str, external_id: str,
                  assurance: str = "high") -> None:
    conn.execute(
        """INSERT INTO identities (member_id, source, external_id, assurance, created_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT (source, external_id) DO UPDATE
           SET member_id = excluded.member_id, assurance = excluded.assurance""",
        (member_id, source, str(external_id), assurance, now()),
    )
