"""First run: a new family's first parent sets up Zizi from the browser.

The installer runs `python -m zizi_core.setup`, which prints (and the installer opens) the
address with a one-time setup code. With that code the browser creates the first parent,
chooses the family's language and country, and becomes that parent's first paired device.
The code works only while Zizi has no parent yet and for SETUP_TTL; the database keeps its
hash only. Everything else (more members, EduPage, Home Assistant...) is in Settings.

    python -m zizi_core.setup            print a fresh setup address
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from . import holidays, locale, settings
from .devices import create_pairing_code, pair_device
from .identity import Identity, add_member
from .memory import ZiziError

CODE_KEY = "setup.code"          # "<sha256>|<expires ISO>"
SETUP_TTL = timedelta(days=2)
APP_URL = "http://localhost:8770"


class SetupError(ZiziError):
    """A setup problem the app shows in the family's language: *key* names the text."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def _hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def needed(conn: sqlite3.Connection) -> bool:
    """No parent yet: the family has not set Zizi up."""
    return conn.execute("SELECT 1 FROM members WHERE role = 'parent' LIMIT 1").fetchone() is None


def new_code(conn: sqlite3.Connection, now: datetime | None = None) -> str:
    """A fresh one-time code (the previous one stops working)."""
    if not needed(conn):
        raise SetupError("done", "Zizi is already set up; a parent adds members in Settings.")
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))   # e.g. 4F2A-9C01-77BE
    expires = ((now or datetime.now(timezone.utc)) + SETUP_TTL).isoformat(timespec="seconds")
    settings.put(conn, {CODE_KEY: f"{_hash(code)}|{expires}"})
    return code


def _code_ok(conn: sqlite3.Connection, code: str, now: datetime) -> bool:
    stored = settings.get(conn, CODE_KEY) or ""
    digest, _, expires = stored.partition("|")
    if not digest or not expires or datetime.fromisoformat(expires) <= now:
        return False
    return secrets.compare_digest(digest, _hash(code))


def complete(conn: sqlite3.Connection, code: str, name: str, lang: str, country: str = "",
             region: str = "", birth_date: str | None = None, device_name: str = "",
             now: datetime | None = None) -> tuple[str, Identity]:
    """Create the first parent, set the family's language and country, pair this device.
    Returns the device token and identity, like pair_device."""
    now = now or datetime.now(timezone.utc)
    name = " ".join(str(name).split())[:40]
    if not needed(conn):
        raise SetupError("done", "Zizi is already set up.")
    if not _code_ok(conn, code, now):
        raise SetupError("code", "The setup code is wrong or has expired.")
    if not name:
        raise SetupError("name", "A name is needed.")
    if lang not in locale.LANGS:
        raise SetupError("lang", "Unknown language.")
    settings.put(conn, {CODE_KEY: ""})   # used up, whatever happens next
    member_id = add_member(conn, name, "parent")
    if birth_date:
        conn.execute("UPDATE members SET birth_date = ? WHERE id = ?", (birth_date, member_id))
    locale.set_family(conn, lang)
    if country:
        settings.put(conn, {holidays.COUNTRY: country.upper()[:2], holidays.REGION: region[:20]})
    parent = Identity(member_id, name, "parent", "high")
    pairing = create_pairing_code(conn, parent, name)
    return pair_device(conn, pairing, device_name or "Mac")


def main() -> None:
    from .db import DEFAULT_DB_PATH, connect
    conn = connect(DEFAULT_DB_PATH)
    try:
        code = new_code(conn)
    except ZiziError as exc:
        sys.exit(str(exc))
    finally:
        conn.close()
    print(f"{APP_URL}/?setup={code}")


if __name__ == "__main__":
    main()
