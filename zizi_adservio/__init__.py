"""Adservio (Romanian schools) for Zizi: a parent's login per child, read only.

Adservio's web app talks to a JSON interface under /api/v2/; the endpoints and field names
here are the ones a parent's browser uses, as seen in a community project (DIiH, no licence:
only the shapes were learned from it, this code is Zizi's own). A sign-in may ask for a code
(SMS, e-mail or an authenticator app) the first time; with "remember this device" Adservio then
sets cookies that let later syncs in without a code. Grades, homework and teachers' warnings
come into the same school tables as EduPage.

Only lists are read: nothing is marked as seen and nothing is sent to the school. No sign-out
is known; the session is simply forgotten after each sync.

Not yet tried with a real account: the shapes follow the community's code (beta).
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

SYSTEM = "adservio"
STATUS = "adservio.last_sync"
SECOND_CODE = True            # Settings may ask the parent for a code once
TIMEOUT = 30
BASE = "https://www.adservio.ro"
BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
ROMANIA = ZoneInfo("Europe/Bucharest")
GRADE_DAYS = 60               # grades of the last two months; older ones were kept by earlier syncs
_DEVICE_COOKIE_RE = re.compile(r"tfa|trust|device", re.I)
QUALIFIERS = {10: "FB", 8: "B", 6: "S", 4: "I"}   # primary school: Foarte bine, Bine, Suficient, Insuficient

log = logging.getLogger("zizi_adservio")


class AdservioError(Exception):
    """Something the parent should read."""


SetupError = AdservioError   # what Settings shows the parent


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _open(request: urllib.request.Request, opener=None):
    """(status, headers, body); an error answer is returned too, Adservio explains it in the body."""
    opener = opener or urllib.request.build_opener(_KeepRedirect).open
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.headers, exc.read()
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AdservioError("Adservio sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def _errors(answer) -> list[dict]:
    found = answer.get("errors") if isinstance(answer, dict) else answer if isinstance(answer, list) else None
    return [e for e in found or [] if isinstance(e, dict)]


def _data(answer):
    return answer.get("data") if isinstance(answer, dict) and "data" in answer else answer


class _CodeAsked(Exception):
    def __init__(self, option: str, hint: str, cookies: dict):
        super().__init__("code")
        self.option, self.hint, self.cookies = option, hint, cookies


class Session:
    """One signed-in account; *opener* is replaced in tests.

    *device* is what Adservio set to remember this Mac (JSON: cookies and a token); *option*,
    *code* and *cookies* finish a sign-in that asked for a code. The newest is in self.device."""

    def __init__(self, username: str, password: str, device: str = "", option: str = "", code: str = "",
                 cookies: dict | None = None, opener=None):
        self.opener, self.username, self.password = opener, username, password
        remembered = _json(device.encode()) if device else {}
        self._cookies: dict[str, str] = {**(remembered.get("cookies") or {}), **(cookies or {})}
        if remembered.get("tfaToken") and "tfaToken" not in self._cookies:
            self._cookies["tfaToken"] = remembered["tfaToken"]
        if not cookies:
            try:
                self._call("GET", "/ro/auth")   # the sign-in page sets the first cookies
            except AdservioError:
                pass
        status, answer = self._form("/api/v2/auth", {
            "intent": "auth", "uaUserName": username, "uaPassword": password, "setCookie": "1",
            "tfaSave": "true" if code else "false", "tfaOptID": option if code else "",
            "tfaResponse": code, "uaNewPassword": "", "uaNewPassword2": "", "tokenLifetime": "30", "recaptcha": ""})
        errors = _errors(answer)
        if status == 200 and isinstance(answer, dict) and answer.get("atToken") and not errors:
            self.token, self.user = answer["atToken"], str(answer.get("uaID") or "")
            kept = {k: v for k, v in self._cookies.items() if _DEVICE_COOKIE_RE.search(k)}
            self.device = json.dumps({"cookies": kept or (self._cookies if code else {}),
                                      "tfaToken": answer.get("tfaToken") or remembered.get("tfaToken") or ""},
                                     ensure_ascii=False) if code or kept or remembered else ""
            if not self.user:
                profile = _data(self.get("/api/v2/utilizatori/profile"))
                self.user = str((profile or {}).get("uaID") or "") if isinstance(profile, dict) else ""
            return
        fields = {str(e.get("errorField") or "") for e in errors}
        codes = {str(e.get("errorCode") or "") for e in errors}
        if "recaptcha" in fields:
            raise AdservioError("Adservio chce overenie „nie som robot“. Prihláste sa raz na webe Adservio "
                                "a skúste to tu znova neskôr.")
        if code and "tfaResponse" in fields:
            raise AdservioError("Adservio neprijal kód. Skontrolujte ho a skúste znova.")
        if "107" in codes and not code:
            raise self._ask_code()
        raise AdservioError("Adservio neprijal meno alebo heslo.")

    def _ask_code(self) -> _CodeAsked:
        """Which way the code comes (SMS first), and have it sent; an app's code needs no sending."""
        _, answer = self._form("/api/v2/auth/tfa_options", {"_method": "GET", "uaUserName": self.username,
                                                            "uaPassword": self.password})
        options = [o for o in (_data(answer) or []) if isinstance(o, dict) and o.get("tfaOptID")]
        if not options:
            raise AdservioError("Adservio chce kód, ale neponúkol, kam ho poslať.")
        option = sorted(options, key=lambda o: {"1": 0, "2": 1}.get(str(o.get("tfaOptType")), 2))[0]
        if str(option.get("tfaOptType")) != "3":
            status, _ = self._form("/api/v2/auth/tfa_challenge", {"uaUserName": self.username,
                                                                  "uaPassword": self.password,
                                                                  "tfaOptID": str(option["tfaOptID"])})
            if not 200 <= status < 300:
                raise AdservioError("Adservio nevedel poslať kód; skúste to neskôr.")
        return _CodeAsked(str(option["tfaOptID"]), str(option.get("tfaOptHint") or ""), dict(self._cookies))

    def _call(self, method: str, path: str, data: bytes | None = None, headers: dict | None = None):
        headers = {"User-Agent": BROWSER, "Accept": "application/json", **(headers or {})}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        status, answer, raw = _open(urllib.request.Request(BASE + path, data=data, headers=headers, method=method),
                                    self.opener)
        for cookie in (answer.get_all("Set-Cookie") or []) if answer else []:
            name, _, rest = cookie.partition("=")
            self._cookies[name.strip()] = rest.split(";", 1)[0]
        return status, raw

    def _form(self, path: str, form: dict):
        status, raw = self._call("POST", path, urllib.parse.urlencode(form).encode(),
                                 {"Content-Type": "application/x-www-form-urlencoded"})
        return status, _json(raw)

    def get(self, path: str, **params):
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, raw = self._call("GET", path + query, headers={"Authorization": f"Bearer {self.token}"}
                                 if getattr(self, "token", "") else None)
        if status >= 400:
            raise AdservioError(f"Adservio odpovedal chybou {status}.")
        return _json(raw)

    def logout(self) -> None:
        """No sign-out is known: the session is forgotten (the device cookies stay with the account)."""
        self.token = ""


def _walk(found):
    if isinstance(found, dict):
        yield found
        for value in found.values():
            yield from _walk(value)
    elif isinstance(found, list):
        for value in found:
            yield from _walk(value)


def _students(session: Session) -> list[dict]:
    out: dict[str, dict] = {}
    found = session.get("/api/v2/parinti/elev", epID=session.user)
    if not any("elevID" in d for d in _walk(found)):
        found = session.get("/api/v2/accounts/adservio", uaID=session.user, withNonLinked="true")
    for item in _walk(found):
        if item.get("elevID") and str(item["elevID"]) not in out:
            name = " ".join(str(item.get(k) or "") for k in ("elevPrenume", "elevNume")).strip()
            out[str(item["elevID"])] = {"id": str(item["elevID"]), "name": name}
    return list(out.values())


def _class(session: Session, student: str) -> dict:
    """The child's class this school year: {"clID", "ascID", "clNume"}."""
    classes = [c for c in _data(session.get("/api/v2/elevi/clase", elevID=student, cuCiclu=1)) or []
               if isinstance(c, dict) and c.get("clID")]
    if not classes:
        raise AdservioError("Adservio neukázal triedu dieťaťa.")
    active = [c for c in classes if str((c.get("asc") or {}).get("ascIsActiv")) == "1"]
    found = (active or classes)[-1]
    return {"clID": str(found["clID"]), "ascID": str(found.get("ascID") or (found.get("asc") or {}).get("ascID") or ""),
            "clNume": str(found.get("clNume") or "")}


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        code: str = "", pending: str = "", opener=None) -> dict:
    """Try the login first (asking for a code when Adservio wants one); keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise AdservioError("Chýba meno alebo heslo do Adservio.")
    try:
        school_accounts.check_child(conn, member_id)
        if code:
            held = school_accounts.pending(SYSTEM, pending)
            if held["username"] != username:
                raise AdservioError("Kód patrí inému prihláseniu. Skúste pridať účet znova.")
            session = Session(username, password, option=held["option"], code=code, cookies=held["cookies"],
                              opener=opener)
        else:
            known = next((school_accounts.device(SYSTEM, a, secrets) for a in accounts(conn)
                          if a["username"] == username and school_accounts.device(SYSTEM, a, secrets)), "")
            try:
                session = Session(username, password, device=known, opener=opener)
            except _CodeAsked as asked:
                held = {"username": username, "option": asked.option, "cookies": asked.cookies}
                raise school_accounts.CodeNeeded(asked.hint, school_accounts.hold(SYSTEM, held)) from None
        try:
            student = school_accounts.pick_student(conn, member_id, _students(session))
            group = _class(session, student["id"])
        finally:
            session.logout()
    except school_accounts.AccountError as exc:
        raise AdservioError(str(exc)) from exc
    if code:
        school_accounts.pending(SYSTEM, pending, drop=True)
    return school_accounts.add(conn, SYSTEM, {
        "url": BASE, "username": username, "member_id": int(member_id), "student": student["id"],
        "school": "", "class": group["clNume"]}, password, secrets, device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _when(value):
    return school_accounts.parse_time(value, ROMANIA)


def _ts(value, today: date) -> str:
    found = _when(value)
    return found.strftime("%Y-%m-%dT%H:%M") if found else f"{today.isoformat()}T00:00"


def _day(value) -> str | None:
    found = _when(value)
    return found.date().isoformat() if found else None


def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _list(found) -> list:
    found = _data(found)
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _read(session: Session, path: str, **params) -> list:
    """A list the account may read; [] for one it may not."""
    try:
        return _list(session.get(path, **params))
    except AdservioError as exc:
        log.info("Adservio %s not read: %s", path, exc)
        return []


def _mark(grade: dict) -> str:
    value = str(grade.get("notaValoare") or "").strip()
    if str((grade.get("type") or {}).get("scale") or "").lower().startswith("calificativ"):
        try:
            return QUALIFIERS.get(int(float(value)), value)
        except ValueError:
            return value
    return value


def items(session: Session, account: dict, group: dict, child: str, today: date) -> list[dict]:
    student, out = account["student"], []
    since = (today - timedelta(days=GRADE_DAYS)).isoformat()
    for subject_row in _read(session, "/api/v2/elevi/repartizare", elevID=student, clID=group["clID"], cuNote=1,
                             cuMedii=1, cuActivitate=1):
        subject = ((subject_row.get("cmcMaterie") or {}).get("matNume") or "").strip()
        for grade in [g for g in subject_row.get("note") or [] if isinstance(g, dict)]:
            mark, day = _mark(grade), _day(grade.get("notaData") or grade.get("notaDataInsert"))
            if not mark or (day and day < since):
                continue
            about = " – ".join(str(p).strip() for p in (grade.get("ntNume"), grade.get("notaObs")) if p)
            out.append({"event_id": f"grade:{grade.get('notaID')}", "kind": "grade",
                        "ts": _ts(grade.get("notaData") or grade.get("notaDataInsert"), today), "due": None,
                        "author": "", "recipient": f"{child} · {subject}",
                        "text": f"Známka - {subject}: {mark}" + (f" ({about})" if about else "")})
    recent = (today - timedelta(days=14)).isoformat()
    for hw in _read(session, "/api/v2/teme", elevID=student, cuProfesor=1, cuMaterie=1, cuNota=1, cuRating=1,
                    cuHwsSubmitted=1, _limit=200):
        due = _day(hw.get("hwDueDate"))
        if due and due < recent:
            continue
        subject = ((hw.get("materie") or {}).get("matNume") or "").strip()
        title, body = (hw.get("hwName") or "").strip(), _plain(hw.get("hwDescription"))
        out.append({"event_id": f"homework:{hw.get('hwID')}", "kind": "homework", "ts": _ts(hw.get("hwInsertDate"), today),
                    "due": due, "author": "", "recipient": f"{child} · {subject}" if subject else child,
                    "text": f"{title}: {body}" if title and body and body != title else title or body})
    for warning in _read(session, "/api/v2/avertismente", elevID=student, ascID=group["ascID"], _limit=-1,
                         _order=">avtData"):
        day = _day(warning.get("avtData"))
        if day and day < since:
            continue
        title = str(warning.get("avtTitlu") or warning.get("avtTip") or "Avertisment").strip()
        body = _plain(warning.get("avtText") or warning.get("avtMotiv") or warning.get("avtObs"))
        out.append({"event_id": f"warning:{warning.get('avtID') or warning.get('avtData')}", "kind": "message",
                    "ts": _ts(warning.get("avtData"), today), "due": None, "author": "", "recipient": child,
                    "text": f"{title}: {body}" if body else title})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> int:
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise AdservioError("Dieťa tohto účtu už nie je v rodine.")
    try:
        session = Session(account["username"], password, device=school_accounts.device(SYSTEM, account, secrets),
                          opener=opener)
    except _CodeAsked as exc:
        raise AdservioError("Adservio chce nový kód: v Nastaveniach pridajte účet znova.") from exc
    try:
        school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
        group = _class(session, account["student"])
        found = items(session, account, group, child["name"], today or date.today())
    finally:
        session.logout()
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], group["clNume"])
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
            except AdservioError as exc:
                problems.append(f"{account.get('class') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
