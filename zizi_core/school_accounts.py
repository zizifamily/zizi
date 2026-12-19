"""School-system logins kept per child (Bakaláři, Librus, …): the list is a setting, each
password lives in zizi_core.credentials, never in the database.

A system module checks the login itself and then calls add(); its sync reads accounts() and
password() and stores items through zizi_core.school under school_id(system, account).
"""

from __future__ import annotations

import json
import sqlite3
import uuid

from . import credentials, settings


class AccountError(Exception):
    """Something the parent should read."""


def _key(system: str) -> str:
    return f"{system}.accounts"


def password_key(system: str, account_id: str) -> str:
    return f"{system}.{account_id}.password"


def school_id(system: str, account: dict) -> str:
    """One "school" per account: a parent login belongs to one child."""
    return f"{system}:{account['id']}"


def accounts(conn: sqlite3.Connection, system: str) -> list[dict]:
    try:
        found = json.loads(settings.get(conn, _key(system)) or "[]")
    except ValueError:
        return []
    return [a for a in found if isinstance(a, dict) and a.get("id")]


def check_child(conn: sqlite3.Connection, member_id: int) -> None:
    if conn.execute("SELECT 1 FROM members WHERE id = ? AND role = 'child'", (member_id,)).fetchone() is None:
        raise AccountError("Vyber dieťa, ku ktorému účet patrí.")


def add(conn: sqlite3.Connection, system: str, account: dict, password: str,
        secrets=credentials.CREDENTIALS_PATH) -> dict:
    """Keep a login that already worked; the same login added again replaces the old one."""
    same = [a for a in accounts(conn, system)
            if a.get("url") == account.get("url") and a.get("username") == account.get("username")]
    for old in same:
        remove(conn, system, old["id"], secrets)
    account = {"id": uuid.uuid4().hex[:8], **account}
    credentials.put({password_key(system, account["id"]): password}, secrets)
    settings.put(conn, {_key(system): json.dumps(accounts(conn, system) + [account], ensure_ascii=False)})
    return account


def remove(conn: sqlite3.Connection, system: str, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    settings.put(conn, {_key(system): json.dumps([a for a in accounts(conn, system) if a["id"] != account_id],
                                                 ensure_ascii=False)})
    credentials.put({password_key(system, account_id): None}, secrets)


def password(system: str, account: dict, secrets=credentials.CREDENTIALS_PATH) -> str:
    return credentials.get(password_key(system, account["id"]), secrets) or ""


def link(conn: sqlite3.Connection, system: str, account: dict, student_id: str, class_name: str | None) -> str:
    """Tie the account's school to its child; returns the school id for zizi_core.school.store."""
    sid = school_id(system, account)
    conn.execute("""INSERT INTO school_links (member_id, school, student_id, class_name) VALUES (?, ?, ?, ?)
                    ON CONFLICT (school, student_id) DO UPDATE SET member_id = excluded.member_id,
                    class_name = excluded.class_name""", (account["member_id"], sid, student_id, class_name or None))
    return sid
