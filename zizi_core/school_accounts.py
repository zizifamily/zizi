"""School-system logins kept per child (Bakaláři, Librus, …): the list is a setting, each
password lives in zizi_core.credentials, never in the database.

A system module checks the login itself and then calls add(); its sync reads accounts() and
password() and stores items through zizi_core.school under school_id(system, account).

Some platforms ask for a second code (SMS, e-mail) at the first sign-in. The module then
raises CodeNeeded with the half-done sign-in kept here for a few minutes (hold()); Settings
shows a field for the code and sends the same login again with the code and the pending id
(pending()). What the platform gives to remember the device is kept next to the password
(device() / put_device()), so later syncs need no code.
"""

from __future__ import annotations

import json
import re
import secrets as random_secrets
import sqlite3
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from . import credentials, settings


class AccountError(Exception):
    """Something the parent should read."""


class CodeNeeded(Exception):
    """The platform asks for a second code; *pending* names the half-done sign-in (hold()). The
    message is only where the code went ("6** *** *12", an e-mail hint) or empty."""

    def __init__(self, message: str, pending: str):
        super().__init__(message)
        self.pending = pending


PENDING_SECONDS = 10 * 60
_pending: dict[str, tuple[float, str, object]] = {}
_pending_lock = threading.Lock()


def hold(system: str, state: object) -> str:
    """Keep a half-done sign-in (cookies, tokens) in memory only, for PENDING_SECONDS."""
    token = random_secrets.token_urlsafe(16)
    with _pending_lock:
        for old in [k for k, (until, _, _) in _pending.items() if until < time.monotonic()]:
            del _pending[old]
        _pending[token] = (time.monotonic() + PENDING_SECONDS, system, state)
    return token


def pending(system: str, token: str, drop: bool = False) -> object:
    """The half-done sign-in of *token*; AccountError when it is unknown or too old."""
    with _pending_lock:
        found = _pending.get(token or "")
        if found is None or found[1] != system or found[0] < time.monotonic():
            _pending.pop(token or "", None)
            raise AccountError("Čas na zadanie kódu vypršal. Skúste pridať účet znova.")
        if drop:
            del _pending[token]
    return found[2]


def _key(system: str) -> str:
    return f"{system}.accounts"


def password_key(system: str, account_id: str) -> str:
    return f"{system}.{account_id}.password"


def device_key(system: str, account_id: str) -> str:
    """What the platform gave to remember this Mac after a second code (a cookie, a token)."""
    return f"{system}.{account_id}.device"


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
        secrets=credentials.CREDENTIALS_PATH, device: str | None = None) -> dict:
    """Keep a login that already worked; the same login added again replaces the old one. A parent
    login that sees several children is kept once per child ("student" tells them apart)."""
    same = [a for a in accounts(conn, system)
            if a.get("url") == account.get("url") and a.get("username") == account.get("username")
            and a.get("student") == account.get("student")]
    for old in same:
        remove(conn, system, old["id"], secrets)
    account = {"id": uuid.uuid4().hex[:8], **account}
    credentials.put({password_key(system, account["id"]): password, device_key(system, account["id"]): device},
                    secrets)
    settings.put(conn, {_key(system): json.dumps(accounts(conn, system) + [account], ensure_ascii=False)})
    return account


def remove(conn: sqlite3.Connection, system: str, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    settings.put(conn, {_key(system): json.dumps([a for a in accounts(conn, system) if a["id"] != account_id],
                                                 ensure_ascii=False)})
    credentials.put({password_key(system, account_id): None, device_key(system, account_id): None}, secrets)


def password(system: str, account: dict, secrets=credentials.CREDENTIALS_PATH) -> str:
    return credentials.get(password_key(system, account["id"]), secrets) or ""


def device(system: str, account: dict, secrets=credentials.CREDENTIALS_PATH) -> str:
    return credentials.get(device_key(system, account["id"]), secrets) or ""


def put_device(system: str, account: dict, value: str | None, secrets=credentials.CREDENTIALS_PATH) -> None:
    """A platform may renew what remembers the device; keep the newest."""
    if value != (device(system, account, secrets) or None):
        credentials.put({device_key(system, account["id"]): value or None}, secrets)


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold()
    return set(re.findall(r"[a-z]{2,}", plain))


def pick_student(conn: sqlite3.Connection, member_id: int, students: list[dict]) -> dict:
    """Of the children a parent login sees ({"id", "name", …}), the one that is this child: the
    only one, or the one whose name shares a word with the child's name in Zizi."""
    if len(students) == 1:
        return students[0]
    if not students:
        raise AccountError("Účet nevidí žiadne dieťa.")
    row = conn.execute("SELECT name, COALESCE(display_name, '') FROM members WHERE id = ?", (member_id,)).fetchone()
    mine = _words(" ".join(row)) if row else set()
    found = [s for s in students if mine & _words(s.get("name") or "")]
    if len(found) == 1:
        return found[0]
    raise AccountError("Účet vidí viac detí (" + ", ".join(s.get("name") or "?" for s in students)
                       + "); meno dieťaťa v Zizi musí byť ako jedno z nich.")


_DMY_RE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?:[ T,]+(\d{1,2}):(\d{2}))?")


def parse_time(value, zone: ZoneInfo) -> datetime | None:
    """A platform's time as the local time of *zone*, naive: ISO ("2027-03-08T09:15:00Z", "2027-03-08
    09:15"), day first ("08/03/2027 09:15", "8.3.2027") or Unix seconds / milliseconds."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit() and len(value.strip()) >= 9):
        number = float(value)
        try:
            return datetime.fromtimestamp(number / 1000 if number > 1e11 else number, zone).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    found = _DMY_RE.match(text)
    if found:
        day, month, year, hour, minute = found.groups()
        try:
            return datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0))
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(zone).replace(tzinfo=None) if parsed.tzinfo else parsed


def link(conn: sqlite3.Connection, system: str, account: dict, student_id: str, class_name: str | None) -> str:
    """Tie the account's school to its child; returns the school id for zizi_core.school.store."""
    sid = school_id(system, account)
    conn.execute("""INSERT INTO school_links (member_id, school, student_id, class_name) VALUES (?, ?, ?, ?)
                    ON CONFLICT (school, student_id) DO UPDATE SET member_id = excluded.member_id,
                    class_name = excluded.class_name""", (account["member_id"], sid, student_id, class_name or None))
    return sid
