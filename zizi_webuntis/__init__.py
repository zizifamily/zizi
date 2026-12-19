"""WebUntis (German and Austrian schools) for Zizi: a login per child, read only.

The same calls the WebUntis web uses (as community projects such as the Home Assistant Untis
integration document them): a JSON-RPC login, then homework and exams through the web's
REST endpoints and the messages ("Mitteilungen") through the newer REST API with a short
bearer token. Parent logins often see messages but not homework or exams; a child's own
login sees all of it. Whatever an account may not read is skipped, not an error.

Nothing is ever marked as read: only lists are fetched.
"""

from __future__ import annotations

import base64
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "webuntis"
STATUS = "webuntis.last_sync"
TIMEOUT = 30
SEARCH = "https://schoolsearch.webuntis.com/schoolquery2"


class WebUntisError(Exception):
    """Something the parent should read."""


SetupError = WebUntisError   # what Settings shows the parent


def _http(url: str, data: bytes | None = None, headers: dict | None = None, opener=None) -> bytes:
    request = urllib.request.Request(url, data=data, headers={"User-Agent": "Zizi", **(headers or {})})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise WebUntisError(f"WebUntis odpovedal chybou {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WebUntisError("Server WebUntis sa nedá zastihnúť.") from exc


def find_school(address: str, opener=None) -> tuple[str, str, str]:
    """(server, school login name, display name) from the address a parent copies
    ("https://nessa.webuntis.com/WebUntis/?school=gym-musterstadt#/basic/login") or a school's name."""
    address = (address or "").strip()
    if not address:
        raise WebUntisError("Chýba škola: vlož adresu WebUntis z prehliadača alebo napíš názov školy.")
    parts = urllib.parse.urlsplit(address if "://" in address else "https://" + address)
    query = urllib.parse.parse_qs(parts.query or parts.fragment.partition("?")[2])
    if parts.hostname and parts.hostname.endswith("webuntis.com") and query.get("school"):
        return parts.hostname, query["school"][0], query["school"][0]
    body = json.dumps({"id": "zizi", "method": "searchSchool", "params": [{"search": address}], "jsonrpc": "2.0"})
    raw = _http(SEARCH, body.encode(), {"Content-Type": "application/json"}, opener)
    result = json.loads(raw or b"{}")
    if result.get("error"):
        raise WebUntisError("Takých škôl je priveľa, napíš presnejší názov aj s mestom.")
    found = (result.get("result") or {}).get("schools") or []
    if len(found) != 1:
        names = ", ".join(s.get("displayName", "") for s in found[:5])
        raise WebUntisError(f"Našiel som {len(found)} škôl{': ' + names if names else ''}. "
                            "Napíš presnejší názov alebo vlož adresu WebUntis z prehliadača.")
    s = found[0]
    return s["server"], s["loginName"], s.get("displayName") or s["loginName"]


class Session:
    """One logged-in account; *opener* is replaced in tests."""

    def __init__(self, server: str, school_name: str, username: str, password: str, opener=None):
        self.base, self.school, self.opener = f"https://{server}", school_name, opener
        body = json.dumps({"id": "zizi", "method": "authenticate", "jsonrpc": "2.0",
                           "params": {"user": username, "password": password, "client": "Zizi"}})
        raw = _http(f"{self.base}/WebUntis/jsonrpc.do?school={urllib.parse.quote(school_name)}", body.encode(),
                       {"Content-Type": "application/json"}, opener)
        answer = json.loads(raw or b"{}")
        if answer.get("error") or not (answer.get("result") or {}).get("sessionId"):
            raise WebUntisError("WebUntis neprijal meno alebo heslo (alebo účet chce dvojfaktorové overenie).")
        self.session_id = answer["result"]["sessionId"]
        self.person_type = answer["result"].get("personType")
        self.class_id = answer["result"].get("klasseId")

    @property
    def cookies(self) -> str:
        school_cookie = "_" + base64.b64encode(self.school.encode()).decode()
        return f'JSESSIONID={self.session_id}; schoolname="{school_cookie}"'

    def get(self, path: str, headers: dict | None = None, **params) -> dict:
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        raw = _http(f"{self.base}{path}{query}", headers={"Cookie": self.cookies, "Accept": "application/json",
                                                             **(headers or {})}, opener=self.opener)
        return json.loads(raw or b"{}")

    def token(self) -> str:
        raw = _http(f"{self.base}/WebUntis/api/token/new", headers={"Cookie": self.cookies}, opener=self.opener)
        return raw.decode().strip().strip('"')

    def logout(self) -> None:
        try:
            _http(f"{self.base}/WebUntis/jsonrpc.do?school={urllib.parse.quote(self.school)}",
                  json.dumps({"id": "zizi", "method": "logout", "params": {}, "jsonrpc": "2.0"}).encode(),
                  {"Content-Type": "application/json", "Cookie": self.cookies}, self.opener)
        except WebUntisError:
            pass


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, url: str, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    username = (username or "").strip()
    if not username or not password:
        raise WebUntisError("Chýba meno alebo heslo do WebUntis.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise WebUntisError(str(exc)) from exc
    server, login_name, display = find_school(url, opener)
    session = Session(server, login_name, username, password, opener)
    session.logout()
    return school_accounts.add(conn, SYSTEM, {"url": f"https://{server}/WebUntis/?school={login_name}", "server": server,
                                              "login": login_name, "username": username, "member_id": int(member_id),
                                              "school": display, "class": ""}, password, secrets)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _day(value) -> str | None:
    text = str(value or "")
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if re.fullmatch(r"\d{8}", text) else None


def _time(value) -> str:
    text = str(value or 0).zfill(4)
    return f"{text[:2]}:{text[2:]}"


def _plain(text: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def items(session: Session, child: str, today: date) -> list[dict]:
    start, end = today - timedelta(days=14), today + timedelta(days=30)
    span = {"startDate": start.strftime("%Y%m%d"), "endDate": end.strftime("%Y%m%d")}
    out = []
    try:
        data = session.get("/WebUntis/api/homeworks/lessons", **span).get("data") or {}
    except WebUntisError:   # parent logins often may not read homework
        data = {}
    lessons = {l.get("id"): l for l in data.get("lessons") or []}
    teachers = {t.get("id"): t.get("name") for t in data.get("teachers") or []}
    records = {r.get("homeworkId"): r for r in data.get("records") or []}
    for hw in data.get("homeworks") or []:
        subject = (lessons.get(hw.get("lessonId")) or {}).get("subject") or ""
        given = _day(hw.get("date"))
        out.append({"event_id": f"homework:{hw.get('id')}", "kind": "homework",
                    "ts": f"{given or today.isoformat()}T00:00", "due": _day(hw.get("dueDate")),
                    "author": teachers.get((records.get(hw.get("id")) or {}).get("teacherId")) or "",
                    "recipient": f"{child} · {subject}", "text": _plain(hw.get("text"))})
    try:
        exams = (session.get("/WebUntis/api/exams", **span).get("data") or {}).get("exams") or []
    except WebUntisError:
        exams = []
    for exam in exams:
        day = _day(exam.get("examDate"))
        what = " – ".join(p for p in (exam.get("examType"), exam.get("name"), _plain(exam.get("text"))) if p)
        out.append({"event_id": f"exam:{exam.get('id')}", "kind": "test", "ts": f"{day or today.isoformat()}T00:00",
                    "due": day, "author": ", ".join(exam.get("teachers") or []),
                    "recipient": f"{child} · {exam.get('subject') or ''}",
                    "text": f"{what} ({_time(exam.get('startTime'))})" if what else ""})
    try:
        bearer = session.token()
        inbox = session.get("/WebUntis/api/rest/view/v1/messages", {"Authorization": f"Bearer {bearer}"})
    except WebUntisError:   # an older WebUntis without messages
        inbox = {}
    since = (today - timedelta(days=60)).isoformat()
    for m in (inbox.get("incomingMessages") or []) + (inbox.get("readConfirmationMessages") or []):
        sent = (m.get("sentDateTime") or "")[:16]
        if not m.get("id") or (sent and sent[:10] < since):
            continue
        subject, body = (m.get("subject") or "").strip(), _plain(m.get("contentPreview"))
        out.append({"event_id": f"message:{m['id']}", "kind": "message", "ts": sent or f"{today.isoformat()}T00:00",
                    "author": (m.get("sender") or {}).get("displayName") or "", "recipient": child,
                    "text": f"{subject}: {body}" if subject and body else subject or body})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None) -> int:
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise WebUntisError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["server"], account["login"], account["username"], password, opener)
    try:
        found = items(session, child["name"], today or date.today())
    finally:
        session.logout()
    sid = school_accounts.link(conn, SYSTEM, account, account["username"], None)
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
            except WebUntisError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
