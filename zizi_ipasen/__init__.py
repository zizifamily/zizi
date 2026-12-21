"""iPasen / Séneca (Andalusian schools, Spain) for Zizi: a parent's login per child, read only.

The same calls as the iPasen mobile app, as the community describes them (boraita/ipasen_mcp,
MIT; re-implemented here, not copied): a password sign-in at Séneca's public interface, with
a code by SMS or e-mail the first time; Séneca then gives a token that remembers this Mac, so
later syncs need no code. Graded activities, the agenda (exams, trips) and the teachers'
messages with their attachments come into the same school tables as EduPage.

Only lists are read: nothing is marked as read and nothing is sent to the school. Séneca has
no sign-out; the access token is simply forgotten after each sync.

Not yet tried with a real account: the shapes follow the community's code (beta).
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "ipasen"
STATUS = "ipasen.last_sync"
SECOND_CODE = True            # Settings may ask the parent for a code once
TIMEOUT = 30
BASE = "https://seneca.juntadeandalucia.es/api/public/"
APP_AGENT = "iPasen/12.10.1(Google Pixel 7;ANDROID 14;Scale/2.625)"
SPAIN = ZoneInfo("Europe/Madrid")
MESSAGE_PAGES = 2             # newest pages of messages read each run
_TEST_RE = re.compile(r"examen|prueba|control\b|test\b", re.I)

log = logging.getLogger("zizi_ipasen")


class IpasenError(Exception):
    """Something the parent should read."""


SetupError = IpasenError   # what Settings shows the parent


def _open(request: urllib.request.Request, opener=None) -> tuple[int, dict, bytes]:
    """(status, headers, body); an error answer is returned too, Séneca explains it in the body."""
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
        raise IpasenError("Séneca (iPasen) sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def _problem(answer) -> str:
    if isinstance(answer, dict):
        errors = answer.get("errors") or []
        if errors and isinstance(errors[0], dict) and errors[0].get("detail"):
            return str(errors[0]["detail"])
        if answer.get("message"):
            return str(answer["message"])
    return ""


class Session:
    """One signed-in account; *opener* is replaced in tests.

    *device* is the token Séneca gave after a code (it remembers this Mac); *challenge* and *code*
    finish a sign-in that asked for one. Séneca's newest device token is in self.device."""

    def __init__(self, username: str, password: str, device: str = "", challenge: str = "", code: str = "",
                 opener=None):
        self.opener, self.device, self.access = opener, device or "", ""
        form = {"username": username, "password": password, "grant_type": "password", "scope": "PASENDROID",
                "client_id": "ipasen"}
        if challenge and code:
            form.update({"2FactorAuthToken": challenge, "2FactorAuthCode": code, "trustDevice": "true"})
        elif self.device:
            form["2FactorAuthToken"] = self.device
        status, _, raw = _open(urllib.request.Request(
            BASE + "security/oauth/token", data=urllib.parse.urlencode(form).encode(), method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept-Charset": "utf-8",
                     "User-Agent": APP_AGENT}), opener)
        answer = _json(raw)
        data = answer.get("data") if isinstance(answer.get("data"), dict) else {}
        token = answer.get("access_token") or data.get("access_token")
        if 200 <= status < 300 and token:
            self.access = token
            self.device = answer.get("twoFactorAuthToken") or data.get("twoFactorAuthToken") or self.device
            return
        if data.get("twoFactorAuthToken") and not code:
            self.challenge, self.sent_to = data["twoFactorAuthToken"], str(data.get("sendTo") or "")
            raise _CodeAsked(self)
        if code:
            raise IpasenError("iPasen neprijal kód. Skontrolujte ho a skúste znova." +
                              (f" ({_problem(answer)})" if _problem(answer) else ""))
        raise IpasenError("iPasen neprijal meno alebo heslo." + (f" ({_problem(answer)})" if _problem(answer) else ""))

    def get(self, path: str, **params):
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, headers, raw = _open(urllib.request.Request(BASE + path + query, headers={
            "Authorization": f"Bearer {self.access}", "Accept-Charset": "utf-8", "User-Agent": APP_AGENT}),
            self.opener)
        if headers and headers.get("token-renew"):
            self.access = headers.get("token-renew")
        if status >= 400:
            raise IpasenError(f"iPasen odpovedal chybou {status}.")
        answer = _json(raw)
        return answer.get("data") if isinstance(answer, dict) and "data" in answer else answer

    def download(self, url: str) -> bytes:
        """An attachment, only from Séneca itself."""
        full = urllib.parse.urljoin(BASE, url)
        if urllib.parse.urlsplit(full).hostname != urllib.parse.urlsplit(BASE).hostname:
            raise IpasenError("Príloha nie je zo Séneca.")
        status, _, raw = _open(urllib.request.Request(full, headers={
            "Authorization": f"Bearer {self.access}", "User-Agent": APP_AGENT}), self.opener)
        if status >= 400:
            raise IpasenError(f"iPasen odpovedal chybou {status}.")
        return raw

    def logout(self) -> None:
        """Séneca has no sign-out: the access token is forgotten (the device token stays)."""
        self.access = ""


class _CodeAsked(Exception):
    def __init__(self, session: Session):
        super().__init__("code")
        self.session = session


def _students(session: Session) -> list[dict]:
    info = session.get("generales/info-session")
    sons = (info or {}).get("sons") if isinstance(info, dict) else None
    out = []
    for son in sons or []:
        if isinstance(son, dict) and son.get("enrollment"):
            out.append({"id": str(son["enrollment"]), "name": son.get("fullname") or son.get("simpleName") or "",
                        "school": son.get("description") or "", "center": str(son.get("centerCode") or ""),
                        "class": " ".join(str(son.get(k) or "") for k in ("course", "unity")).strip()})
    return out


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        code: str = "", pending: str = "", opener=None) -> dict:
    """Try the login first (asking for a code when Séneca wants one); keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise IpasenError("Chýba meno alebo heslo do iPasen.")
    try:
        school_accounts.check_child(conn, member_id)
        if code:
            held = school_accounts.pending(SYSTEM, pending)
            if held["username"] != username:
                raise IpasenError("Kód patrí inému prihláseniu. Skúste pridať účet znova.")
            session = Session(username, password, challenge=held["challenge"], code=code, opener=opener)
        else:
            # A second child on the same login: the Mac is already remembered, no new code.
            known = next((school_accounts.device(SYSTEM, a, secrets) for a in accounts(conn)
                          if a["username"] == username and school_accounts.device(SYSTEM, a, secrets)), "")
            try:
                session = Session(username, password, device=known, opener=opener)
            except _CodeAsked as asked:
                held = {"username": username, "challenge": asked.session.challenge}
                raise school_accounts.CodeNeeded(asked.session.sent_to, school_accounts.hold(SYSTEM, held))
        try:
            student = school_accounts.pick_student(conn, member_id, _students(session))
        finally:
            session.logout()
    except school_accounts.AccountError as exc:
        raise IpasenError(str(exc)) from exc
    if code:
        school_accounts.pending(SYSTEM, pending, drop=True)
    return school_accounts.add(conn, SYSTEM, {
        "url": BASE, "username": username, "member_id": int(member_id), "student": student["id"],
        "center": student["center"], "school": student["school"], "class": student["class"]},
        password, secrets, device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _when(value):
    return school_accounts.parse_time(value, SPAIN)


def _ts(value, today: date) -> str:
    found = _when(value)
    return found.strftime("%Y-%m-%dT%H:%M") if found else f"{today.isoformat()}T00:00"


def _day(value) -> str | None:
    found = _when(value)
    return found.date().isoformat() if found else None


def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _list(found) -> list:
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _read(session: Session, path: str, **params) -> list:
    """A list the account may read; [] for one it may not (not every school shows everything)."""
    try:
        return _list(session.get(path, **params))
    except IpasenError as exc:
        log.info("iPasen %s not read: %s", path, exc)
        return []


def _activities(periods: list) -> list[tuple[str, str, dict]]:
    """(period, subject, activity) of the graded activities, whichever way Séneca nests them."""
    out = []
    for period in periods:
        name = period.get("description") or ""
        for subject in _list(period.get("subjects")):
            for activity in _list(subject.get("activities")):
                out.append((name, subject.get("name") or activity.get("subject") or "", activity))
        for activity in _list(period.get("activities")):
            out.append((name, activity.get("subject") or activity.get("name_subject") or "", activity))
    return out


def items(session: Session, account: dict, child: str, today: date) -> list[dict]:
    enrollment = account["student"]
    out = []
    for period, subject, activity in _activities(_read(session, "seguimiento/get-actividades-evaluables-criterios",
                                                       enrollment=enrollment)):
        title = activity.get("description_activity") or ""
        kind = activity.get("descriptionCatacteva") or activity.get("type_activity") or ""
        when = activity.get("start_date")
        about = " – ".join(p for p in (kind, title) if p)
        mark = str(activity.get("note") or "").strip()
        base = {"event_id": "activity:" + _id(enrollment, period, subject, title, when),
                "author": activity.get("professor") or "", "recipient": f"{child} · {subject}"}
        if mark:
            out.append({**base, "kind": "grade", "ts": _ts(when, today), "due": None,
                        "text": f"Známka - {subject}: {mark}" + (f" ({about})" if about else "")})
        elif _day(when) and _day(when) >= today.isoformat() and _TEST_RE.search(f"{kind} {title}"):
            out.append({**base, "kind": "test", "ts": f"{today.isoformat()}T00:00", "due": _day(when),
                        "text": f"{subject}: {about}" if about else subject})
    span = {"initdate": (today - timedelta(days=14)).isoformat(), "enddate": (today + timedelta(days=60)).isoformat()}
    for event in _read(session, "generales/get-agenda", **span):
        if event.get("enrollment") and str(event["enrollment"]) != enrollment:
            continue
        title, about = (event.get("title") or "").strip(), _plain(event.get("description"))
        what = f"{title}: {about}" if title and about and about != title else title or about
        if not what:
            continue
        test = bool(_TEST_RE.search(f"{event.get('category') or ''} {title}"))
        out.append({"event_id": "agenda:" + _id(enrollment, event.get("initdate"), event.get("initHour"), title),
                    "kind": "test" if test else "event", "ts": f"{today.isoformat()}T00:00",
                    "due": _day(event.get("initdate")), "author": "", "recipient": child,
                    "text": what if test else f"Udalosť: {what}"})
    for page in range(1, MESSAGE_PAGES + 1):
        found = _read(session, "mensajeria/get-comunicaciones", page=page)
        for message in found:
            if message.get("enrollment") and str(message["enrollment"]) != enrollment:
                continue   # the same message about another child comes as its own copy
            title, body = (message.get("subject") or "").strip(), _plain(message.get("body_message"))
            files = [(a.get("url"), a.get("attachmentName") or a.get("name") or "príloha")
                     for a in _list(message.get("attachments")) if a.get("url")]
            out.append({"event_id": f"message:{message.get('id')}", "kind": "message",
                        "ts": _ts(message.get("date"), today), "due": None, "author": message.get("sender") or "",
                        "recipient": child, "text": f"{title}: {body}" if title and body else title or body,
                        "attachments": files})
        if not found:
            break
    return [i for i in out if i["text"]]


def _attachments(conn, session: Session, sid: str, event_id: str, files: list[tuple[str, str]]) -> int:
    from zizi_edupage.attachments import FILES_DIR, MAX_BYTES, READABLE, text_of
    added = 0
    for url, name in files:
        if school.has_attachment(conn, sid, event_id, name):
            continue
        try:
            data = session.download(url)
        except IpasenError as exc:   # try again on the next run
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


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> tuple[int, int]:
    """(new items, new attachments) of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise IpasenError("Dieťa tohto účtu už nie je v rodine.")
    try:
        session = Session(account["username"], password, device=school_accounts.device(SYSTEM, account, secrets),
                          opener=opener)
    except _CodeAsked as exc:
        raise IpasenError("iPasen chce nový kód: v Nastaveniach pridajte účet znova.") from exc
    try:
        school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
        found = items(session, account, child["name"], today or date.today())
        sid = school_accounts.link(conn, SYSTEM, account, account["student"], account.get("class"))
        new = school.store(conn, sid, found)
        files = sum(_attachments(conn, session, sid, i["event_id"], i["attachments"])
                    for i in found if i.get("attachments"))
    finally:
        session.logout()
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
            except IpasenError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
