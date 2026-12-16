"""Chat history kept by the app: each person sees their own conversations on every device.

A shared room device sees only the conversations held on it, since anyone in the room
can read its screen. A parent on their own device can also read the children's
conversations (not change them or write into them); the children are told so in the app.
"""

from __future__ import annotations

import sqlite3

from zizi_core.db import now
from zizi_core.identity import Identity

TITLE_CHARS = 60
LIST_LIMIT = 200


def _shared(who: Identity) -> bool:
    return who.assurance != "high"


def _title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= TITLE_CHARS else line[:TITLE_CHARS - 1].rstrip() + "…"


def owns(conn: sqlite3.Connection, session_id: str, who: Identity, device_id: str) -> bool | None:
    """True/False for a recorded chat, None when the app has no record of it."""
    row = conn.execute("SELECT member_id, device_id, hidden_at FROM app_chats WHERE session_id = ?",
                       (session_id,)).fetchone()
    if row is None:
        return None
    if row["hidden_at"] or row["member_id"] != who.member_id:
        return False
    return not _shared(who) or row["device_id"] == device_id


def _parent(who: Identity) -> bool:
    return who.role == "parent" and not _shared(who)


def readable(conn: sqlite3.Connection, session_id: str, who: Identity, device_id: str) -> str | None:
    """"own" for one's own chat, "child" for a child's chat a parent reads, else None."""
    if owns(conn, session_id, who, device_id):
        return "own"
    if not _parent(who):
        return None
    row = conn.execute("SELECT 1 FROM app_chats c JOIN members m ON m.id = c.member_id WHERE c.session_id = ? "
                       "AND c.hidden_at IS NULL AND m.role = 'child'", (session_id,)).fetchone()
    return "child" if row else None


def children_listing(conn: sqlite3.Connection, who: Identity) -> list[dict]:
    """For a parent: each child with their conversations, newest first."""
    if not _parent(who):
        return []
    out = []
    for m in conn.execute("SELECT id, COALESCE(display_name, name) AS who FROM members WHERE role = 'child' "
                          "ORDER BY birth_date IS NULL, birth_date, id"):
        rows = conn.execute("SELECT session_id, title, updated_at FROM app_chats WHERE hidden_at IS NULL "
                            "AND member_id = ? ORDER BY updated_at DESC LIMIT ?", (m["id"], LIST_LIMIT)).fetchall()
        if rows:
            out.append({"name": m["who"], "chats": [{"id": r["session_id"], "title": r["title"],
                                                     "updated": r["updated_at"]} for r in rows]})
    return out


def record(conn: sqlite3.Connection, session_id: str, who: Identity, device_id: str, role: str, text: str) -> None:
    if not text:
        return
    stamp = now()
    conn.execute("INSERT INTO app_chats (session_id, member_id, device_id, title, created_at, updated_at) "
                 "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (session_id) DO UPDATE SET updated_at = excluded.updated_at",
                 (session_id, who.member_id, device_id, _title(text), stamp, stamp))
    conn.execute("INSERT INTO app_messages (session_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                 (session_id, role, text, stamp))


def listing(conn: sqlite3.Connection, who: Identity, device_id: str) -> list[dict]:
    sql = "SELECT session_id, title, updated_at FROM app_chats WHERE hidden_at IS NULL AND member_id = ?"
    args: list = [who.member_id]
    if _shared(who):
        sql += " AND device_id = ?"
        args.append(device_id)
    rows = conn.execute(sql + " ORDER BY updated_at DESC LIMIT ?", (*args, LIST_LIMIT)).fetchall()
    return [{"id": r["session_id"], "title": r["title"], "updated": r["updated_at"]} for r in rows]


def messages(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    rows = conn.execute("SELECT role, text FROM app_messages WHERE session_id = ? ORDER BY id", (session_id,))
    return [{"role": r["role"], "text": r["text"]} for r in rows]


def hide(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute("UPDATE app_chats SET hidden_at = ? WHERE session_id = ?", (now(), session_id))


def adopt(conn: sqlite3.Connection, session_id: str, who: Identity, device_id: str, history: list[dict]) -> bool:
    """Take over a conversation the device kept only in its browser (before history moved
    here); only once, and only one of this device's own Hermes sessions."""
    if conn.execute("SELECT 1 FROM app_chats WHERE session_id = ?", (session_id,)).fetchone():
        return False
    for item in history:
        if isinstance(item, dict) and item.get("role") in ("me", "zizi") and isinstance(item.get("text"), str):
            record(conn, session_id, who, device_id, item["role"], item["text"][:8000])
    return True
