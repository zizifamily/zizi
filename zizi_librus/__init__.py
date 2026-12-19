"""Librus Synergia (Polish schools) for Zizi: a parent's account per child, read only.

Uses the community library librus-apix (it reads the same pages a parent sees on
synergia.librus.pl), so it lives in the app virtualenv. Grades, homework, the school
calendar (tests, trips), announcements and messages go into the same school tables as
EduPage and Bakaláři.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "librus"
URL = "https://synergia.librus.pl"
STATUS = "librus.last_sync"
SYNC_MINUTES = 30
MESSAGES = 10                 # newest received messages read each run (each one is a page load)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TEST_RE = re.compile(r"sprawdzian|kartk|test|praca klasowa|klasówk|egzamin|odpowied", re.I)

log = logging.getLogger("zizi_librus")


class LibrusError(Exception):
    """Something the parent should read."""


SetupError = LibrusError   # what Settings shows the parent


def _client(username: str, password: str):
    from librus_apix.client import new_client
    from librus_apix.exceptions import AuthorizationError, MaintananceError
    client = new_client()
    try:
        client.get_token(username, password)
    except AuthorizationError as exc:
        raise LibrusError("Librus neprijal meno alebo heslo.") from exc
    except MaintananceError as exc:
        raise LibrusError("Librus má práve údržbu, skús neskôr.") from exc
    except Exception as exc:   # network, a changed page
        raise LibrusError(f"Prihlásenie do Librusu zlyhalo: {type(exc).__name__}.") from exc
    return client


def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        connect=_client) -> dict:
    """Try the login first; keep the account only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise LibrusError("Chýba meno alebo heslo do Librusu.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise LibrusError(str(exc)) from exc
    client = connect(username, password)
    school_name = class_name = ""
    try:
        from librus_apix.student_information import get_student_information
        info = get_student_information(client)
        school_name, class_name = info.school or "", info.class_name or ""
    except Exception as exc:   # the names are a nicety; the login worked
        log.warning("Librus student information not read: %s", type(exc).__name__)
    return school_accounts.add(conn, SYSTEM, {"url": URL, "username": username, "member_id": int(member_id),
                                              "school": school_name, "class": class_name}, password, secrets)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


def _day(text: str | None) -> str | None:
    found = _DATE_RE.search(text or "")
    return found.group() if found else None


def _ts(text: str | None, fallback: date) -> str:
    found = re.search(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?", text or "")
    return found.group().replace(" ", "T") if found else fallback.isoformat() + "T00:00"


class Reader:
    """What the sync needs from Librus; the library calls are in one place, so a test can stand in."""

    def __init__(self, client):
        self.client = client

    def grades(self):
        from librus_apix.grades import get_grades
        numeric, _, _ = get_grades(self.client)
        return [g for semester in numeric for subject in semester.values() for g in subject]

    def homework(self, start: date, end: date):
        from librus_apix.homework import get_homework
        return get_homework(self.client, start.isoformat(), end.isoformat())

    def schedule(self, month: date):
        from librus_apix.schedule import get_schedule
        return get_schedule(self.client, str(month.month), str(month.year))

    def announcements(self):
        from librus_apix.announcements import get_announcements
        return get_announcements(self.client)

    def messages(self):
        from librus_apix.messages import get_received, message_content
        out = []
        for message in get_received(self.client, 0)[:MESSAGES]:
            try:
                content = message_content(self.client, message.href).content if message.href else ""
            except Exception:   # one unreadable message must not stop the rest
                content = ""
            out.append((message, content))
        return out


def items(reader, child: str, class_name: str, today: date) -> list[dict]:
    since = (today - timedelta(days=60)).isoformat()
    out = []
    for g in reader.grades():
        day = _day(g.date)
        if not day or day < since:
            continue
        about = " – ".join(p for p in (g.desc, g.category) if p and p.strip())
        out.append({"event_id": f"grade:{g.href or (g.title, g.date, g.grade)}", "kind": "grade",
                    "ts": f"{day}T00:00", "author": g.teacher, "recipient": child,
                    "text": f"Známka - {g.title}: {g.grade}" + (f" ({about})" if about else "")})
    for hw in reader.homework(today - timedelta(days=14), today + timedelta(days=30)):
        subject = (hw.subject or "").strip()
        out.append({"event_id": f"homework:{hw.href or (hw.subject, hw.task_date)}", "kind": "homework",
                    "ts": _ts(hw.task_date, today), "due": _day(hw.completion_date), "author": hw.teacher,
                    "recipient": f"{class_name} · {subject}" if class_name else f"{child} · {subject}",
                    "text": " – ".join(p for p in (hw.category, hw.lesson) if p and p.strip())})
    first = today.replace(day=1)
    for month in (first, (first + timedelta(days=32)).replace(day=1)):
        for day, events in reader.schedule(month).items():
            when = month.replace(day=int(day)).isoformat()
            for e in events:
                text = " – ".join(p for p in (e.subject if e.subject != "unspecified" else "", e.title,
                                              (e.data or {}).get("Opis", "")) if p and p.strip() and p != "unknown")
                if not text:
                    continue
                kind = "test" if _TEST_RE.search(text) else "event"
                out.append({"event_id": f"schedule:{e.href or (when, text)}", "kind": kind, "ts": f"{when}T00:00",
                            "due": when, "author": (e.data or {}).get("Nauczyciel", ""),
                            "recipient": f"{class_name} · {e.subject}" if class_name and kind == "test" else child,
                            "text": text if kind == "test" else f"Udalosť: {text}"})
    for a in reader.announcements():
        day = _day(a.date)
        if day and day < since:
            continue
        out.append({"event_id": f"announcement:{a.title}:{a.date}", "kind": "message", "ts": _ts(a.date, today),
                    "author": a.author, "recipient": child, "text": f"{a.title}: {' '.join(a.description.split())}"})
    for m, content in reader.messages():
        day = _day(m.date)
        if day and day < since:
            continue
        body = " ".join((content or "").split())
        out.append({"event_id": f"message:{m.href or (m.title, m.date)}", "kind": "message", "ts": _ts(m.date, today),
                    "author": m.author, "recipient": child,
                    "text": f"{m.title}: {body}" if body else m.title})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, connect=_client,
                 reader=Reader) -> int:
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise LibrusError("Dieťa tohto účtu už nie je v rodine.")
    found = items(reader(connect(account["username"], password)), child["name"], account.get("class") or "",
                  today or date.today())
    sid = school_accounts.link(conn, SYSTEM, account, account["username"], account.get("class"))
    return school.store(conn, sid, found)


def sync(secrets=credentials.CREDENTIALS_PATH) -> dict:
    from zizi_core import connect
    conn = connect()
    status = None
    try:
        found, new, problems = accounts(conn), 0, []
        for account in found:
            try:
                new += sync_account(conn, account, school_accounts.password(SYSTEM, account, secrets))
            except LibrusError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
            except Exception as exc:   # the library raises its own types when a page changes
                problems.append(f"{account.get('school') or account['username']}: {type(exc).__name__}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
