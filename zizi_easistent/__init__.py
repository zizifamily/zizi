"""eAsistent (Slovenian schools) for Zizi: a parent's login, read only.

The calls of the "moj eAsistent" parent app at www.easistent.com/m, as the community's clients use
them (LolekLiam/ibuprofen, Jero009/Avtoplaner, jakobkordez/easistent_client, chocoearly44/JEA;
re-implemented here, not copied): a JSON sign-in returns an access token (about a day) and a
refresh token that changes with every renewal; /m/v3/children lists the parent's children and each
call for one child carries its uuid in X-Child-Id. A parent adds the login once per child; Zizi
picks the child by name.

Read: the timetable's events for a week back and a week ahead (homework set at a lesson, announced
tests, substitutions and cancelled lessons), announced tests, grades and absences. The full
gradebook needs eAsistent's paid Plus; without it the latest grades on the overview are read. Only
lists are read: nothing is sent, marked as read or confirmed.

The tokens are kept next to the password, so a sync signs in only when the refresh token is
refused. An account with two-step sign-in cannot be signed in unattended: the parent is told so.

Not yet tried with a real account: the shapes follow the community's code and fixtures (beta).
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "easistent"
STATUS = "easistent.last_sync"
TIMEOUT = 30
API = "https://www.easistent.com"
HEADERS = {"Accept": "application/json", "X-App-Name": "moj_asistent_parent", "X-Client-Version": "100000",
           "X-Client-Platform": "android", "User-Agent": "eA-MAS/2.16.0 (Android 16)"}
SLOVENIA = ZoneInfo("Europe/Ljubljana")
DAYS_BACK, DAYS_AHEAD = 7, 7      # /m/timetable/events refuses more than 14 days at once
TOKEN_MARGIN = 60                 # seconds: a token about to expire is renewed first
_SPACES_RE = re.compile(r"\s+")
_TAG_RE = re.compile(r"<[^>]+>")

log = logging.getLogger("zizi_easistent")


class EasistentError(Exception):
    """Something the parent should read."""


SetupError = EasistentError   # what Settings shows the parent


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
        raise EasistentError("eAsistent sa nedá zastihnúť.") from exc


def _json(raw):
    try:
        return json.loads(raw or b"null")
    except ValueError:
        return None


def _reason(answer) -> str:
    error = answer.get("error") if isinstance(answer, dict) else None
    if isinstance(error, dict):
        return _clean(error.get("user_message") or error.get("developer_message") or "")
    return ""


def _expires(value, clock) -> float:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return clock() + 3600


class Session:
    """One parent login; *opener* is replaced in tests. self.device keeps the tokens."""

    def __init__(self, username: str, password: str, device: str = "", opener=None, clock=time.time):
        self.username, self.password, self.opener, self.clock = username, password, opener, clock
        kept = _json(device.encode()) if device else None
        kept = kept if isinstance(kept, dict) else {}
        self.token, self.refresh = str(kept.get("token") or ""), str(kept.get("refresh") or "")
        self.expires = float(kept.get("expires") or 0)
        self.child = ""
        if not self.token or self.expires < clock() + TOKEN_MARGIN:
            self._renew()

    @property
    def device(self) -> str:
        return json.dumps({"token": self.token, "refresh": self.refresh, "expires": self.expires}) if self.token else ""

    def _request(self, method: str, path: str, body: dict | None = None, auth: bool = True):
        query = urllib.parse.urlsplit(path)
        url = API + path + ("&" if query.query else "?") + "wl=true"
        headers = dict(HEADERS)
        if body is not None:
            headers["Content-Type"] = "application/json"
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if auth and self.child:
            headers["X-Child-Id"] = self.child
        data = json.dumps(body).encode() if body is not None else None
        return _open(urllib.request.Request(url, data=data, headers=headers, method=method), self.opener)

    def _keep(self, answer: dict) -> bool:
        access = answer.get("access_token") if isinstance(answer.get("access_token"), dict) else {}
        if not access.get("token"):
            return False
        self.token = str(access["token"])
        self.expires = _expires(access.get("expiration_date"), self.clock)
        self.refresh = str(answer.get("refresh_token") or self.refresh)
        return True

    def _renew(self) -> None:
        """The refresh token first (it changes each time), else the password."""
        if self.refresh:
            status, raw = self._request("POST", "/m/refresh_token", {"refresh_token": self.refresh}, auth=False)
            answer = _json(raw)
            if status < 400 and isinstance(answer, dict) and self._keep(answer):
                return
        self._sign_in()

    def _sign_in(self) -> None:
        status, raw = self._request("POST", "/m/login", {
            "username": self.username, "password": self.password,
            "supported_user_types": ["parent", "child", "parent_of_pre_enrolled"]}, auth=False)
        answer = _json(raw)
        answer = answer if isinstance(answer, dict) else {}
        if status == 429:
            raise EasistentError("eAsistent žiada chvíľu počkať (priveľa prihlásení); skúsi sa to neskôr.")
        if status >= 500:
            raise EasistentError(f"eAsistent odpovedal chybou {status}; skúsi sa to znova neskôr.")
        reason = _reason(answer)
        if status in (400, 401, 403):
            raise EasistentError("eAsistent neprijal meno alebo heslo." + (f" ({reason})" if reason else ""))
        if not self._keep(answer):
            raise EasistentError("eAsistent chce pri prihlásení ďalšie overenie (napríklad kód z SMS). Zizi sa tak "
                                 "sama prihlasovať nevie: pre toto konto ho v eAsistente vypnite, alebo školu "
                                 "sledujte v eAsistente." + (f" ({reason})" if reason else ""))

    def get(self, path: str):
        """A read-only call; a refused token is renewed once."""
        if self.expires < self.clock() + TOKEN_MARGIN:
            self._renew()
        status, raw = self._request("GET", path)
        if status == 401:
            self._renew()
            status, raw = self._request("GET", path)
        answer = _json(raw)
        if status >= 400:
            reason = _reason(answer)
            raise EasistentError(f"eAsistent odpovedal chybou {status}." + (f" ({reason})" if reason else ""))
        return answer

    def children(self) -> list[dict]:
        answer = self.get("/m/v3/children")
        found = answer.get("items") if isinstance(answer, dict) else None
        return [c for c in found or [] if isinstance(c, dict) and c.get("uuid")]


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None, clock=time.time) -> dict:
    """Try the login first and find this child among the parent's; keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise EasistentError("Chýba meno alebo heslo do eAsistenta.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise EasistentError(str(exc)) from exc
    session = Session(username, password, opener=opener, clock=clock)
    students = [{"id": c["uuid"], "name": _clean(c.get("display_name") or c.get("short_name")),
                 "school": _clean(c.get("school_name")), "class": _clean(c.get("class_name"))}
                for c in session.children()]
    try:
        child = school_accounts.pick_student(conn, member_id, students)
    except school_accounts.AccountError as exc:
        raise EasistentError(str(exc)) from exc
    return school_accounts.add(conn, SYSTEM, {
        "url": "", "username": username, "member_id": int(member_id), "student": child["id"],
        "school": child["school"] or "eAsistent", "class": child["class"]}, password, secrets,
        device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _clean(text) -> str:
    return _SPACES_RE.sub(" ", _TAG_RE.sub(" ", str(text or ""))).strip()


def _day(value) -> str | None:
    found = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return found[0] if found else None


def _subject(value) -> str:
    if isinstance(value, dict):
        return _clean(value.get("title") or value.get("name") or value.get("title_short"))
    return _clean(value)


def _items(answer) -> list[dict]:
    found = answer.get("items") if isinstance(answer, dict) else None
    return [i for i in found or [] if isinstance(i, dict)]


def _read(session: Session, path: str):
    try:
        return session.get(path)
    except EasistentError as exc:
        log.info("eAsistent %s not read: %s", path.split("?")[0], exc)
        return None


def _events(session: Session, today: date) -> list[dict]:
    out = []
    for first, last in ((today - timedelta(days=DAYS_BACK), today), (today + timedelta(days=1), today + timedelta(days=DAYS_AHEAD))):
        answer = _read(session, f"/m/timetable/events?from={first.isoformat()}&to={last.isoformat()}")
        if isinstance(answer, dict):   # "events"; some answers put lessons under "schedule" too
            out += [e for key in ("events", "schedule") for e in answer.get(key) or []
                    if isinstance(e, dict) and _day(e.get("date"))]
    return out


def _grade_items(session: Session, child: str) -> list[dict]:
    out = []
    full = _read(session, "/m/grades?with[]=all_subjects")
    for subject in _items(full):
        name = _clean(subject.get("name") or subject.get("short_name"))
        for semester in subject.get("semesters") or []:
            for grade in (semester.get("grades") or []) if isinstance(semester, dict) else []:
                if isinstance(grade, dict) and _clean(grade.get("value")) and _day(grade.get("date")):
                    out.append(_grade(child, name, grade))
    if full is not None:
        return out
    overview = _read(session, "/m/overview/basic")   # without Plus: the latest grades only
    for grade in (overview.get("latest_grades") or []) if isinstance(overview, dict) else []:
        if isinstance(grade, dict) and _clean(grade.get("value")) and _day(grade.get("date")):
            out.append(_grade(child, _clean(grade.get("subject_name")), grade))
    return out


def _grade(child: str, subject: str, grade: dict) -> dict:
    about = ", ".join(x for x in (_clean(grade.get("type_name")), _clean(grade.get("comment"))) if x)
    return {"event_id": f"grade:{grade.get('id') or _day(grade['date']) + ':' + subject}", "kind": "grade",
            "ts": f"{_day(grade['date'])}T00:00", "due": None, "author": "",
            "recipient": f"{child} · {subject}" if subject else child,
            "text": f"Známka - {subject}: {_clean(grade.get('value'))}" + (f" ({about})" if about else "")}


def items(session: Session, child: str, today: date) -> list[dict]:
    out, tests = [], set()
    for event in _events(session, today):
        day, subject = _day(event["date"]), _subject(event.get("subject") or event.get("title"))
        who = f"{child} · {subject}" if subject else child
        slug = _clean(event.get("slug") or f"{day}:{event.get('from')}:{subject}")
        for i, work in enumerate(w for w in event.get("homework") or [] if isinstance(w, dict)):
            text = ": ".join(x for x in (_clean(work.get("title")), _clean(work.get("description") or work.get("summary"))) if x)
            if text:
                due = _day(work.get("due_date")) or day
                out.append({"event_id": f"homework:{work.get('id') or slug + ':' + str(i)}", "kind": "homework",
                            "ts": f"{day}T00:00", "due": due, "author": ", ".join(map(_clean, event.get("teachers") or [])),
                            "recipient": who, "text": f"{subject}: {text}" if subject else text})
        test = event.get("evaluation") if isinstance(event.get("evaluation"), dict) else None
        if test and day >= today.isoformat():
            title = _clean(test.get("title") or test.get("summary")) or "preverjanje"
            # "ocenjevanje$88" in the timetable is evaluation 88 of /m/evaluations
            key = test.get("evaluation_id") or (slug.split("$")[-1] if slug.startswith("ocenjevanje$") else slug)
            tests.add((day, subject.casefold()))
            out.append({"event_id": f"test:{key}", "kind": "test", "ts": f"{day}T00:00", "due": day, "author": "",
                        "recipient": who, "text": f"{subject}: {title}" if subject else title})
        cancelled = event.get("is_cancelled") or event.get("is_canceled")
        if day >= today.isoformat() and (cancelled or event.get("is_substitution")):
            hour = _clean(event.get("from"))
            change = "odpadá" if cancelled else "suplovanie" + (f" ({_clean(event.get('type_label'))})"
                                                               if _clean(event.get("type_label")) else "")
            teachers = ", ".join(map(_clean, event.get("teachers") or []))
            text = f"Zmena v rozvrhu {day}{f' o {hour}' if hour else ''}: {subject or 'hodina'} {change}"
            out.append({"event_id": f"change:{slug}", "kind": "message", "ts": f"{day}T00:00", "due": day,
                        "author": teachers, "recipient": child, "text": text})
    for test in _items(_read(session, "/m/evaluations?filter=future")):
        day, subject = _day(test.get("date")), _subject(test.get("subject") or test.get("course"))
        if not day or (day, subject.casefold()) in tests:
            continue
        title = _clean(test.get("type_name") or test.get("type") or test.get("title")) or "preverjanje"
        out.append({"event_id": f"test:{test.get('id') or day + ':' + subject}", "kind": "test", "ts": f"{day}T00:00",
                    "due": day, "author": "", "recipient": f"{child} · {subject}" if subject else child,
                    "text": f"{subject}: {title}" if subject else title})
    out += _grade_items(session, child)
    for absence in _items(_read(session, "/m/absences")):
        day = _day(absence.get("date"))
        if not day or day > today.isoformat():
            continue
        for i, hour in enumerate(h for h in absence.get("hours") or [] if isinstance(h, dict)):
            subject = _clean(hour.get("class_name") or hour.get("class_short_name"))
            state = {"excused": "opravičeno", "not_excused": "neopravičeno"}.get(str(hour.get("state")), "")
            what = ", ".join(x for x in (subject, _clean(hour.get("from")), state) if x)
            out.append({"event_id": f"absence:{day}:{i}:{subject}", "kind": "message", "ts": f"{day}T00:00",
                        "due": None, "author": "", "recipient": child, "text": "Absencia" + (f": {what}" if what else "")})
    return out


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH, clock=time.time) -> int:
    """New items of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise EasistentError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["username"], password, device=school_accounts.device(SYSTEM, account, secrets),
                      opener=opener, clock=clock)
    session.child = account["student"]
    found = items(session, child["name"], today or datetime.now(SLOVENIA).date())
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
            except EasistentError as exc:
                problems.append(f"{account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
