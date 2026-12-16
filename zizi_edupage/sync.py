"""Fetch every school on the parent account and keep what concerns the family.

python -m zizi_edupage.sync      one run (the app server also runs it every SYNC_MINUTES)
"""

from __future__ import annotations

import html
import logging

from edupage_api import Edupage

from zizi_core import connect, credentials, school
from zizi_core.db import now

from . import PASSWORD, USERNAME, EdupageSetupError, attachments, login

SYNC_MINUTES = 30
STATUS_KEY = "edupage.last_sync"

log = logging.getLogger("zizi_edupage.sync")

_KINDS = {"GRADE": "grade", "HOMEWORK": "homework", "EVENT": "event", "MESSAGE": "message", "NEWS": "message",
          "BIG_EXAM": "test", "SHORT_EXAM": "test", "ORAL_EXAM": "test", "PAPER": "test", "PROJECT_EXAM": "test",
          "TESTING": "test", "None": "message"}


def _name(account) -> str:
    return getattr(account, "name", None) or str(account or "")


def _items(edupage: Edupage) -> list[dict]:
    items = []
    for event in edupage.get_notifications():
        kind = _KINDS.get(str(event.event_type).split(".")[-1])
        text = " ".join(html.unescape(event.text or "").split())
        if not kind or not text or event.is_removed:
            continue
        items.append({"event_id": event.event_id, "kind": kind, "ts": event.timestamp.isoformat(timespec="minutes"),
                      "due": event.event_time.date().isoformat() if event.event_time else None,
                      "author": _name(event.author), "recipient": _name(event.recipient), "text": text,
                      "attachments": attachments.listed(event.additional_data)})
    return items


def _children(conn, edupage: Edupage, subdomain: str) -> None:
    data = edupage.data or {}
    students = (data.get("dbi") or {}).get("students") or {}
    classes = (data.get("dbi") or {}).get("classes") or {}
    for student_id in data.get("parentStudentids") or []:
        row = students.get(str(student_id)) or {}
        class_name = ((classes.get(str(row.get("classid"))) or {}).get("name") or "").strip() or None
        school.link_child(conn, subdomain, str(student_id), row.get("firstname") or "", class_name)


def sync() -> dict:
    """One run over all schools; returns {"schools": n, "new": n} and records the status."""
    conn = connect()
    status = None
    try:
        portal = login()
        subdomains = [account.subdomain for account in portal.get_school_accounts()] or [portal.subdomain]
        new = files = 0
        for subdomain in subdomains:
            edupage = Edupage()
            edupage.login(credentials.get(USERNAME), credentials.get(PASSWORD), subdomain)
            _children(conn, edupage, subdomain)
            items = _items(edupage)
            new += school.store(conn, subdomain, items)
            files += sum(attachments.fetch(conn, edupage, subdomain, i["event_id"], i["attachments"]) for i in items)
        status = f"ok {now()}: {len(subdomains)} škôl, {new} nových záznamov, {files} nových príloh"
        return {"schools": len(subdomains), "new": new, "attachments": files}
    except Exception as exc:   # the library raises many kinds: record it, retry on the next run
        status = f"chyba {now()}: {exc if isinstance(exc, EdupageSetupError) else type(exc).__name__}"
        raise
    finally:
        if status:
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE "
                         "SET value = excluded.value, updated_at = excluded.updated_at", (STATUS_KEY, status, now()))
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(sync())
