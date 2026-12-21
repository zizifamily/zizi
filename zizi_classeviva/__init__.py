"""ClasseViva (Spaggiari, Italian schools) for Zizi: a parent's login per child, read only.

The same calls as the ClasseViva mobile app, as the community describes them (Lioydiano/Classeviva,
MIT, and aiocvv; re-implemented here, not copied): a password sign-in at the app's interface
(rest/v1) with the app's fixed identification, then the student's lists. A parent login that
sees several children answers the sign-in with a list of "identities", one per child; the child
is found by name and its identity is sent with every later sign-in.

Grades, the agenda (homework, tests, events), absences and the notice board come into the same
school tables as EduPage. Only lists are read: a notice is never opened through the interface
(opening it marks it as read and may confirm it to the school), so its attachments are downloaded
only for notices the parent has already read in ClasseViva; the others are listed by name.

Not yet tried with a real account: the shapes follow the community's code (beta). The community
library Lioydiano/Classeviva moved to the website's sign-in in October 2026; the app's interface
used here is the one aiocvv and the mobile app use.
"""

from __future__ import annotations

import html
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "classeviva"
STATUS = "classeviva.last_sync"
TIMEOUT = 30
BASE = "https://web.spaggiari.eu/rest/v1/"
APP_AGENT = "CVVS/std/4.2.3 Android/12"
APP_IDENTIFIER = "Tg1NWEwNGIgIC0K"   # the app's public id (sent as Z-Dev-Apikey), the same in every copy
ITALY = ZoneInfo("Europe/Rome")
AGENDA_BACK, AGENDA_AHEAD = 14, 60   # days of the agenda read each run
_TEST_RE = re.compile(r"verific|interrogaz|compito in classe|prova|test\b|esame", re.I)
_ABSENCES = {"ABA0": "Assenza", "ABR0": "Ritardo", "ABR1": "Ritardo breve", "ABU0": "Uscita anticipata"}

log = logging.getLogger("zizi_classeviva")


class ClasseVivaError(Exception):
    """Something the parent should read."""


SetupError = ClasseVivaError   # what Settings shows the parent


def _open(request: urllib.request.Request, opener=None):
    """(status, headers, body); an error answer is returned too, ClasseViva explains it in the body."""
    opener = opener or urllib.request.urlopen
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.headers, exc.read()
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ClasseVivaError("ClasseViva sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def _headers(token: str = "") -> dict:
    headers = {"User-Agent": APP_AGENT, "Z-Dev-Apikey": APP_IDENTIFIER, "Content-Type": "application/json",
               "Accept": "application/json"}
    if token:
        headers["Z-Auth-Token"] = token
    return headers


class Session:
    """One signed-in identity; *opener* is replaced in tests. *ident* chooses the child when the
    login sees several; without it self.choices lists them and nothing else can be read."""

    def __init__(self, username: str, password: str, ident: str = "", opener=None):
        self.opener, self.token, self.choices = opener, "", []
        body = {"ident": ident or None, "pass": password, "uid": username}
        status, _, raw = _open(urllib.request.Request(BASE + "auth/login", data=json.dumps(body).encode(),
                                                      headers=_headers(), method="POST"), self.opener)
        answer = _json(raw)
        if isinstance(answer, dict) and answer.get("choices") and not answer.get("token"):
            self.choices = [c for c in answer["choices"] if isinstance(c, dict) and c.get("ident")]
            if ident:
                raise ClasseVivaError("ClasseViva už nepozná toto dieťa pri tomto prihlásení; pridajte účet znova.")
            return
        if status >= 400 or not isinstance(answer, dict) or not answer.get("token"):
            if status >= 500:
                raise ClasseVivaError(f"ClasseViva odpovedala chybou {status}; skúsi sa to znova neskôr.")
            reason = answer.get("info") or answer.get("message") or answer.get("error") if isinstance(answer, dict) else ""
            raise ClasseVivaError("ClasseViva neprijala meno alebo heslo." + (f" ({reason})" if reason else ""))
        self.token = answer["token"]
        self.ident = str(answer.get("ident") or ident)
        self.name = " ".join(str(answer.get(k) or "").strip() for k in ("firstName", "lastName")).strip()
        self.student = "".join(filter(str.isdigit, self.ident))
        if not self.student:
            raise ClasseVivaError("ClasseViva neukázala, ku ktorému žiakovi prihlásenie patrí.")

    def get(self, path: str):
        status, _, raw = _open(urllib.request.Request(f"{BASE}students/{self.student}/{path}",
                                                      headers=_headers(self.token)), self.opener)
        if status >= 400:
            raise ClasseVivaError(f"ClasseViva odpovedala chybou {status}.")
        return _json(raw)

    def download(self, path: str) -> bytes:
        """A notice board attachment (only of a notice already read by the parent)."""
        status, _, raw = _open(urllib.request.Request(f"{BASE}students/{self.student}/{path}",
                                                      headers={**_headers(self.token), "Accept": "*/*"}), self.opener)
        if status >= 400:
            raise ClasseVivaError(f"ClasseViva odpovedala chybou {status}.")
        return raw


def _students(username: str, password: str, opener=None) -> list[dict]:
    """The children a login sees: {"id": identity, "name", "school", "choice": sent on sign-in}."""
    session = Session(username, password, opener=opener)
    if session.choices:
        return [{"id": str(c["ident"]), "name": str(c.get("name") or ""), "school": str(c.get("school") or ""),
                 "choice": True} for c in session.choices]
    return [{"id": session.ident, "name": session.name, "school": "", "choice": False, "session": session}]


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    """Try the login first; keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise ClasseVivaError("Chýba meno alebo heslo do ClasseViva.")
    try:
        school_accounts.check_child(conn, member_id)
        student = school_accounts.pick_student(conn, member_id, _students(username, password, opener))
    except school_accounts.AccountError as exc:
        raise ClasseVivaError(str(exc)) from exc
    session = student.get("session") or Session(username, password, ident=student["id"], opener=opener)
    found, group = student["school"], ""
    try:
        card = session.get("card").get("card") or {}
        found = found or " ".join(str(card.get(k) or "").strip() for k in ("schName", "schDedication")).strip()
        group = str(card.get("classDesc") or "")
    except ClasseVivaError:   # a parent has no card of their own; the school name came with the choices
        pass
    return school_accounts.add(conn, SYSTEM, {
        "url": "", "username": username, "member_id": int(member_id), "student": student["id"],
        "choice": student["choice"], "school": found, "class": group}, password, secrets)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _when(value):
    return school_accounts.parse_time(value, ITALY)


def _day(value) -> str | None:
    found = _when(value)
    return found.date().isoformat() if found else None


def _ts(value, today: date) -> str:
    found = _when(value)
    return found.strftime("%Y-%m-%dT%H:%M") if found else f"{today.isoformat()}T00:00"


def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _list(answer, name: str) -> list[dict]:
    found = answer.get(name) if isinstance(answer, dict) else None
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _read(session: Session, path: str, name: str) -> list[dict]:
    """A list the account may read; [] for one it may not."""
    try:
        return _list(session.get(path), name)
    except ClasseVivaError as exc:
        log.info("ClasseViva %s not read: %s", path, exc)
        return []


def items(session: Session, child: str, today: date) -> list[dict]:
    out = []
    for grade in _read(session, "grades", "grades"):
        mark = str(grade.get("displayValue") or "").strip()
        if not mark or grade.get("canceled") is True:
            continue
        subject = str(grade.get("subjectDesc") or "").strip()
        about = " – ".join(p for p in (str(grade.get("componentDesc") or "").strip().lower(),
                                       _plain(grade.get("notesForFamily"))) if p)
        out.append({"event_id": f"grade:{grade.get('evtId')}", "kind": "grade", "ts": _ts(grade.get("evtDate"), today),
                    "due": None, "author": str(grade.get("teacherName") or ""), "recipient": f"{child} · {subject}",
                    "text": f"Známka - {subject}: {mark}" + (f" ({about})" if about else "")})
    since, until = today - timedelta(days=AGENDA_BACK), today + timedelta(days=AGENDA_AHEAD)
    for entry in _read(session, f"agenda/all/{since:%Y%m%d}/{until:%Y%m%d}", "agenda"):
        text, subject = _plain(entry.get("notes")), str(entry.get("subjectDesc") or "").strip()
        if not text:
            continue
        kind = "homework" if entry.get("evtCode") == "AGHW" else "test" if _TEST_RE.search(text) else "event"
        shown = f"{subject}: {text}" if subject else text
        out.append({"event_id": f"agenda:{entry.get('evtId')}", "kind": kind,
                    "ts": _ts(entry.get("evtDatetimeBegin"), today), "due": _day(entry.get("evtDatetimeBegin")),
                    "author": str(entry.get("authorName") or "").strip(),
                    "recipient": f"{child} · {subject}" if subject else child,
                    "text": shown if kind != "event" else f"Udalosť: {shown}"})
    for absence in _read(session, "absences/details", "events"):
        what = _ABSENCES.get(str(absence.get("evtCode") or ""), "Assenza")
        reason = _plain(absence.get("justifReasonDesc"))
        pending = absence.get("isJustified") is False
        out.append({"event_id": f"absence:{absence.get('evtId')}", "kind": "message",
                    "ts": _ts(absence.get("evtDate"), today), "due": None, "author": "", "recipient": child,
                    "text": f"Absencia: {what}" + (f" ({reason})" if reason else "")
                    + (" – da giustificare" if pending else "")})
    for notice in _read(session, "noticeboard", "items"):
        title = _plain(notice.get("cntTitle"))
        category = _plain(notice.get("cntCategory"))
        files = [(f"noticeboard/attach/{notice.get('evtCode')}/{notice.get('pubId')}/{a.get('attachNum') or 1}",
                  a.get("fileName") or "allegato") for a in notice.get("attachments") or [] if isinstance(a, dict)]
        text = f"{category}: {title}" if category and title else title or category
        if files and notice.get("readStatus") is not True:   # not opened here: that would mark it as read
            text += " (prílohy: " + ", ".join(str(name) for _, name in files) + " – otvorte v ClasseViva)"
            files = []
        out.append({"event_id": f"notice:{notice.get('pubId')}", "kind": "message",
                    "ts": _ts(notice.get("pubDT") or notice.get("cntValidFrom"), today),
                    "due": _day(notice.get("cntValidTo")) if notice.get("needJoin") or notice.get("needReply") else None,
                    "author": "", "recipient": child, "text": text, "attachments": files})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> tuple[int, int]:
    """(new items, new attachments) of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise ClasseVivaError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["username"], password, ident=account["student"] if account.get("choice") else "",
                      opener=opener)
    if session.choices:
        raise ClasseVivaError("Prihlásenie teraz vidí viac detí; pridajte účet v Nastaveniach znova.")
    found = items(session, child["name"], today or date.today())
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], account.get("class"))
    new = school.store(conn, sid, found)
    from zizi_edupage import attachments
    files = sum(attachments.keep(conn, sid, i["event_id"], i["attachments"], session.download, (ClasseVivaError,))
                for i in found if i.get("attachments"))
    return new, files


def sync(secrets=credentials.CREDENTIALS_PATH) -> dict:
    from zizi_core import connect
    conn = connect()
    status = None
    try:
        found, new, files, problems = accounts(conn), 0, 0, []
        for account in found:
            try:
                n, f = sync_account(conn, account, school_accounts.password(SYSTEM, account, secrets), secrets=secrets)
                new, files = new + n, files + f
            except ClasseVivaError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
