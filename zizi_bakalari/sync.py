"""Fetch every Bakaláři account of the family and keep what concerns the children.

python -m zizi_bakalari.sync      one run (the app server also runs it every SYNC_MINUTES)
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from zizi_core import connect, credentials, school, school_accounts, settings
from zizi_core.db import now

from . import STATUS, SYSTEM, BakalariError, Session, accounts, items, password_key

SYNC_MINUTES = 30

log = logging.getLogger("zizi_bakalari.sync")


def school_id(account: dict) -> str:
    return school_accounts.school_id(SYSTEM, account)


def _attachments(conn, session: Session, sid: str, event_id: str, files: list[tuple[str, str]]) -> int:
    from zizi_edupage.attachments import FILES_DIR, MAX_BYTES, READABLE, text_of
    added = 0
    for attachment_id, name in files:
        if school.has_attachment(conn, sid, event_id, name):
            continue
        try:
            data = session.download(attachment_id)
        except BakalariError as exc:   # try again on the next run
            log.warning("attachment %s of %s not downloaded: %s", name, event_id, exc)
            continue
        path, text = "", ""
        if len(data) <= MAX_BYTES:
            target = FILES_DIR / sid.replace(":", "_") / event_id.replace(":", "_") / Path(name).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            path = str(target)
            if name.lower().endswith(READABLE):
                try:
                    text = text_of(name, data)
                except Exception as exc:   # a broken or unusual file: keep it without text
                    log.warning("attachment %s not readable: %s", name, exc)
        school.add_attachment(conn, sid, event_id, name, path, text)
        added += 1
    return added


def sync_account(conn, account: dict, password: str, today: date | None = None,
                 opener=None) -> tuple[int, int]:
    """(new items, new attachments) of one account."""
    session = Session(account["url"], account["username"], password, opener)
    user = session.get("user")
    class_name = ((user.get("Class") or {}).get("Abbrev") or account.get("class") or "").strip()
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise BakalariError("Dieťa tohto účtu už nie je v rodine.")
    sid = school_accounts.link(conn, SYSTEM, account, str(user.get("UserUID") or account["username"]), class_name)
    found = items(session, child["name"], class_name, today or date.today())
    new = school.store(conn, sid, found)
    files = sum(_attachments(conn, session, sid, i["event_id"], i["attachments"]) for i in found if i["attachments"])
    return new, files


def sync(secrets=credentials.CREDENTIALS_PATH) -> dict:
    conn = connect()
    status = None
    try:
        found = accounts(conn)
        new = files = 0
        problems = []
        for account in found:
            try:
                n, f = sync_account(conn, account, credentials.get(password_key(account["id"]), secrets) or "")
                new, files = new + n, files + f
            except BakalariError as exc:
                problems.append(f"{account.get('school') or account['url']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(sync())
