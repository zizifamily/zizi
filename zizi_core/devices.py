"""App devices: one-time pairing codes from a parent, then a device token per phone/computer.

A paired device is a channel identity ('app', public_id) like any other, so it gets the
same permissions as its member. Personal devices are 'high' assurance; a device several
people can speak to (a room speaker) is paired as 'medium' and sees shared data only.
The device keeps its token in a cookie; the database stores only hashes.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from .db import now
from .identity import Identity, link_identity, resolve
from .memory import ZiziError, _audit

APP_SOURCE = "app"
# The app sends "zizi-app:<public_id>" as Hermes' session key; the plugin maps it back.
APP_SESSION_PREFIX = "zizi-app:"
CODE_TTL = timedelta(minutes=10)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def create_pairing_code(conn: sqlite3.Connection, by: Identity, member_name: str,
                        assurance: str = "high") -> str:
    """A six-digit code that pairs one device to *member_name* within CODE_TTL."""
    if by.role != "parent" or by.assurance != "high":
        raise ZiziError("Nové zariadenie môže pridať iba rodič.")
    if assurance not in ("high", "medium"):
        raise ZiziError("assurance musí byť 'high' alebo 'medium'.")
    member = conn.execute("SELECT id FROM members WHERE name = ?", (member_name,)).fetchone()
    if member is None:
        raise ZiziError(f"Člen '{member_name}' neexistuje.")
    code = f"{secrets.randbelow(10**6):06d}"
    expires = (datetime.now(timezone.utc) + CODE_TTL).isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO pairing_codes (code_hash, member_id, assurance, created_by, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (_hash(code), member["id"], assurance, by.member_id, now(), expires))
    return code


def pair_device(conn: sqlite3.Connection, code: str, device_name: str) -> tuple[str, Identity]:
    """Use up a valid code: register the device and return its secret token and identity."""
    device_name = " ".join(device_name.split())[:60] or "zariadenie"
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            """SELECT id, member_id, assurance, created_by FROM pairing_codes
               WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?""",
            (_hash(code.strip()), now())).fetchone()
        if row is None:
            raise ZiziError("Kód je neplatný alebo už vypršal.")
        conn.execute("UPDATE pairing_codes SET used_at = ? WHERE id = ?", (now(), row["id"]))
        public_id, token = secrets.token_hex(8), secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO devices (public_id, member_id, name, token_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (public_id, row["member_id"], device_name, _hash(token), now()))
        link_identity(conn, row["member_id"], APP_SOURCE, public_id, row["assurance"])
        parent = Identity(row["created_by"], "", "parent", "high")
        _audit(conn, parent, "pair_device", None, f"{public_id} ({device_name}) -> member #{row['member_id']}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return token, resolve(conn, APP_SOURCE, public_id)


def device_identity(conn: sqlite3.Connection, token: str | None) -> tuple[str, Identity] | None:
    """The device's public id and its member, or None for an unknown or revoked token."""
    if not token:
        return None
    row = conn.execute("SELECT public_id FROM devices WHERE token_hash = ? AND revoked_at IS NULL",
                       (_hash(token),)).fetchone()
    if row is None:
        return None
    who = resolve(conn, APP_SOURCE, row["public_id"])
    if who is None:
        return None
    conn.execute("UPDATE devices SET last_seen_at = ? WHERE public_id = ?", (now(), row["public_id"]))
    return row["public_id"], who


def revoke_device(conn: sqlite3.Connection, public_id: str) -> None:
    """Log the device out for good: its token and its identity stop working at once."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute("UPDATE devices SET revoked_at = ? WHERE public_id = ? AND revoked_at IS NULL",
                           (now(), public_id))
        if cur.rowcount == 0:
            raise ZiziError(f"Zariadenie {public_id} neexistuje alebo už je odhlásené.")
        conn.execute("DELETE FROM identities WHERE source = ? AND external_id = ?", (APP_SOURCE, public_id))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
