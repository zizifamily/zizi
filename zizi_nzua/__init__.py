"""Нові знання / NZ.UA (Ukrainian schools) for Zizi: a login per child, read only.

The same calls as the NZ.UA mobile app, as the community describes them (FussuChalice/
nz.ua-api-unofficial, MrPandir/nz-ua and xXxCLOTIxXx/nz-ua.py, all MIT; re-implemented here,
not copied): a JSON sign-in with the user name and password the class teacher hands out at
api-mobile.nz.ua, then a bearer token for the diary (lessons with marks and homework) and the
missed lessons of one pupil. The sign-in names the pupil (student_id); a parent adds the login
once per child.

The token is kept next to the password until it expires, so a sync signs in at most once; when
NZ.UA refuses the token, Zizi signs in again with the password.

Marks, homework, coming thematic and control works, and absences come into the same school
tables as EduPage. Only lists are read: an online assignment (distance hometask) is not opened,
nothing is uploaded, deleted or sent. NZ.UA's app has no messages, so there are none here.

Not yet tried with a real account: the shapes follow the community's code (beta).
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "nzua"
STATUS = "nzua.last_sync"
TIMEOUT = 30
API = "https://api-mobile.nz.ua"
LOGIN = "/v1/user/login"
DIARY = "/v1/schedule/diary"
MISSED = "/v1/schedule/missed-lessons"
UKRAINE = ZoneInfo("Europe/Kyiv")
DAYS_BACK, DAYS_AHEAD = 21, 14
TOKEN_MARGIN = 120               # seconds: a token about to expire is renewed first
_ABSENT_MARKS = {"н", "нб", "n"}  # "н" in the journal: the pupil was not there (missed lessons say it better)
_TEST_TYPES = ("тематичн", "контрольн", "діагностувальн", "семестров", "річн", "самостійн")
_SPACES_RE = re.compile(r"\s+")

log = logging.getLogger("zizi_nzua")


class NzuaError(Exception):
    """Something the parent should read."""


SetupError = NzuaError   # what Settings shows the parent


def _open(request: urllib.request.Request, opener=None):
    """(status, body); an error answer is returned too."""
    opener = opener or urllib.request.urlopen
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read()
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NzuaError("NZ.UA sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


class Session:
    """One signed-in login; *opener* is replaced in tests. What remembers the sign-in (the token
    and when it expires) is in self.device."""

    def __init__(self, username: str, password: str, device: str = "", opener=None, clock=time.time):
        self.username, self.password, self.opener, self.clock = username, password, opener, clock
        kept = _json(device.encode()) if device else {}
        kept = kept if isinstance(kept, dict) else {}
        self.token, self.expires = str(kept.get("token") or ""), float(kept.get("expires") or 0)
        self.student = str(kept.get("student") or "")
        self.name = ""
        if not (self.token and self.student and self.expires > clock() + TOKEN_MARGIN):
            self._sign_in()

    @property
    def device(self) -> str:
        return json.dumps({"token": self.token, "expires": self.expires, "student": self.student}) if self.token else ""

    def _post(self, path: str, body: dict, token: str = ""):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": "IRC RESTClient", "Accept-Charset": "utf-8, *;q=0.8"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return _open(urllib.request.Request(API + path, data=json.dumps(body).encode(), headers=headers,
                                            method="POST"), self.opener)

    def _sign_in(self) -> None:
        status, raw = self._post(LOGIN, {"username": self.username, "password": self.password})
        if status >= 500:
            raise NzuaError(f"NZ.UA odpovedalo chybou {status}; skúsi sa to znova neskôr.")
        answer = _json(raw)
        answer = answer if isinstance(answer, dict) else {}
        reason = str(answer.get("error_message") or answer.get("message") or "").strip()
        if status >= 400 or reason or not answer.get("access_token"):
            raise NzuaError("NZ.UA neprijalo meno alebo heslo." + (f" ({reason})" if reason else ""))
        if not answer.get("student_id"):
            raise NzuaError("Prihlásenie do NZ.UA nevidí žiadneho žiaka; pridajte prihlásenie, ktoré dala škola pre "
                            "dieťa alebo pre rodiča dieťaťa.")
        self.token, self.student = str(answer["access_token"]), str(answer["student_id"])
        self.expires = float(answer.get("expires_token") or 0) or self.clock() + 3600
        self.name = str(answer.get("FIO") or "")

    def read(self, path: str, body: dict) -> dict:
        """A read-only list call; a refused token signs in again once."""
        status, raw = self._post(path, body, self.token)
        if status == 401:
            self._sign_in()
            status, raw = self._post(path, body, self.token)
        if status >= 400:
            raise NzuaError(f"NZ.UA odpovedalo chybou {status}.")
        answer = _json(raw)
        if not isinstance(answer, dict):
            return {}
        if str(answer.get("error_message") or ""):
            raise NzuaError(f"NZ.UA: {answer['error_message']}")
        return answer


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    """Try the login first; keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise NzuaError("Chýba meno alebo heslo do NZ.UA.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise NzuaError(str(exc)) from exc
    session = Session(username, password, opener=opener)
    return school_accounts.add(conn, SYSTEM, {
        "url": "", "username": username, "member_id": int(member_id), "student": session.student,
        "school": "NZ.UA", "class": ""}, password, secrets, device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _clean(text) -> str:
    return _SPACES_RE.sub(" ", str(text or "")).strip()


def _subject(lesson: dict) -> str:
    return _clean(lesson.get("subject_name") or lesson.get("subject"))


def _read(session: Session, path: str, body: dict) -> dict:
    try:
        return session.read(path, body)
    except NzuaError as exc:
        log.info("NZ.UA %s not read: %s", path, exc)
        return {}


def _lessons(diary: dict):
    """(day, period, call id, lesson) for each lesson of the diary, in order."""
    for day in diary.get("dates") or []:
        if not isinstance(day, dict) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(day.get("date") or "")):
            continue
        for call in day.get("calls") or []:
            if not isinstance(call, dict):
                continue
            for lesson in call.get("subjects") or []:
                if isinstance(lesson, dict) and _subject(lesson):
                    yield str(day["date"]), call.get("call_number"), call.get("call_id"), lesson


def items(session: Session, student: str, child: str, today: date) -> list[dict]:
    since, until = today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)
    period = {"start_date": since.isoformat(), "end_date": until.isoformat(),
              "student_id": int(student) if student.isdigit() else student}   # a number, as the app sends it
    lessons = list(_lessons(_read(session, DIARY, period)))
    days_of = {}   # subject -> the days it is taught, for when homework is due
    for day, _, _, lesson in lessons:
        days_of.setdefault(_subject(lesson).casefold(), set()).add(day)
    out = []
    for day, number, call, lesson in lessons:
        subject = _subject(lesson)
        where = f"{day}:{call or number}:{subject}"
        for i, mark in enumerate(m for m in lesson.get("lesson") or [] if isinstance(m, dict)):
            value, kind, note = _clean(mark.get("mark")), _clean(mark.get("type")), _clean(mark.get("comment"))
            about = ", ".join(x for x in (kind, note) if x)
            if value and value.casefold() not in _ABSENT_MARKS and day <= today.isoformat():
                out.append({"event_id": f"grade:{where}:{i}", "kind": "grade", "ts": f"{day}T00:00", "due": None,
                            "author": "", "recipient": f"{child} · {subject}",
                            "text": f"Známka - {subject}: {value}" + (f" ({about})" if about else "")})
            elif not value and day > today.isoformat() and any(t in kind.casefold() for t in _TEST_TYPES):
                out.append({"event_id": f"test:{where}:{i}", "kind": "test", "ts": f"{day}T00:00", "due": day,
                            "author": "", "recipient": f"{child} · {subject}", "text": f"{subject}: {kind}"})
        tasks = [_clean(t) for t in lesson.get("hometask") or [] if _clean(t)]
        if lesson.get("distance_hometask_id") and not tasks:
            tasks = ["online úloha – otvorte v NZ.UA"]
        if tasks:   # written at the lesson it was given, for the subject's next lesson
            due = min((d for d in days_of.get(subject.casefold(), ()) if d > day), default=None)
            text = f"{subject}: " + " ".join(tasks) + ("" if due else f" (zadané {day})")
            out.append({"event_id": f"homework:{where}", "kind": "homework", "ts": f"{day}T00:00", "due": due,
                        "author": "", "recipient": f"{child} · {subject}", "text": text})
    missed = _read(session, MISSED, {**period, "end_date": today.isoformat()})
    for absence in missed.get("missed_lessons") or []:
        if not isinstance(absence, dict) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(absence.get("lesson_date") or "")):
            continue
        subject, number = _clean(absence.get("subject")), _clean(absence.get("lesson_number"))
        what = ", ".join(x for x in (subject, f"{number}. hodina" if number else "") if x)
        out.append({"event_id": f"absence:{absence.get('lesson_id') or absence['lesson_date'] + ':' + number}",
                    "kind": "message", "ts": f"{absence['lesson_date']}T00:00", "due": None, "author": "",
                    "recipient": child, "text": "Absencia" + (f": {what}" if what else "")})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH, clock=time.time) -> int:
    """New items of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise NzuaError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["username"], password, device=school_accounts.device(SYSTEM, account, secrets),
                      opener=opener, clock=clock)
    found = items(session, account["student"], child["name"], today or date.today())
    school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], account.get("class"))
    return school.store(conn, sid, found)


def sync(secrets=credentials.CREDENTIALS_PATH) -> dict:
    from zizi_core import connect
    conn = connect()
    status = None
    try:
        found, new, problems = accounts(conn), 0, []
        for account in found:
            try:
                new += sync_account(conn, account, school_accounts.password(SYSTEM, account, secrets), secrets=secrets)
            except NzuaError as exc:
                problems.append(f"{account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
