"""e-KRÉTA (Hungarian schools) for Zizi: a login per child, read only.

The same sign-in and calls as the KRÉTA Ellenőrző mobile app, as the community describes them
(e-kreta-hun0r, Filc): the school's sign-in page at idp.e-kreta.hu, then the app's
"ellenorzo/v3" interface of the school. Grades, homework, announced tests, teachers' notes
and the notice board come into the same school tables as EduPage.

Only lists are read: nothing is marked as seen and nothing is sent to the school. The
sign-in ends with the refresh token given back, so no session is left open.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets as random_secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "kreta"
STATUS = "kreta.last_sync"
TIMEOUT = 30
IDP = "https://idp.e-kreta.hu"
CLIENT_ID = "kreta-ellenorzo-student-mobile-ios"
REDIRECT = "https://mobil.e-kreta.hu/ellenorzo-student/prod/oauthredirect"
SCOPE = ("openid email offline_access kreta-ellenorzo-webapi.public kreta-eugyintezes-webapi.public "
         "kreta-fileservice-webapi.public kreta-mobile-global-webapi.public kreta-dkt-webapi.public "
         "kreta-ier-webapi.public")
APP_ID = "21ff6c25-d1da-4a68-a811-c881a6057463"   # the mobile app's public id, the same in every copy of it
APP_AGENT = "hu.ekreta.tanulo/1.0.5/Android/0/0"
BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
_TOKEN_RE = re.compile(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"')
HUNGARY = ZoneInfo("Europe/Budapest")
_INSTITUTE_RE = re.compile(r"^[a-z0-9-]{3,40}$")


class KretaError(Exception):
    """Something the parent should read."""


SetupError = KretaError   # what Settings shows the parent


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    """The sign-in reads the code from a redirect instead of following it."""

    def redirect_request(self, *args, **kwargs):
        return None


def _open(request: urllib.request.Request, opener=None):
    """(status, headers, body); a redirect is an answer, not an error."""
    opener = opener or urllib.request.build_opener(_KeepRedirect).open
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303):
            exc.close()
            return exc.code, exc.headers, b""
        raise KretaError(f"KRÉTA odpovedala chybou {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise KretaError("Server KRÉTA sa nedá zastihnúť.") from exc


def institute(address: str) -> str:
    """The school's KRÉTA code ("klik035046001") from the code or the school's KRÉTA address."""
    text = (address or "").strip().lower()
    host = urllib.parse.urlsplit(text if "://" in text else "https://" + text).hostname or ""
    if host.endswith(".e-kreta.hu"):
        text = host.removesuffix(".e-kreta.hu")
    if not _INSTITUTE_RE.fullmatch(text) or text in ("idp", "www", "mobil", "eugyintezes"):
        raise KretaError("Chýba kód školy v KRÉTE (napríklad klik035046001) alebo adresa školy v KRÉTE.")
    return text


class Session:
    """One signed-in account; *opener* is replaced in tests."""

    def __init__(self, institute_code: str, username: str, password: str, opener=None):
        self.institute, self.opener = institute_code, opener
        self._cookies: dict[str, str] = {}
        verifier = base64.urlsafe_b64encode(random_secrets.token_bytes(32)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        authorize = "/connect/authorize/callback?" + urllib.parse.urlencode({
            "prompt": "login", "nonce": random_secrets.token_urlsafe(16), "response_type": "code",
            "code_challenge_method": "S256", "scope": SCOPE, "code_challenge": challenge, "redirect_uri": REDIRECT,
            "client_id": CLIENT_ID, "state": "kreten_student_mobile", "suppressed_prompt": "login"},
            quote_via=urllib.parse.quote)
        page = self._idp("GET", "/Account/Login?" + urllib.parse.urlencode({"ReturnUrl": authorize}))[2].decode()
        found = _TOKEN_RE.search(page)
        if not found:
            raise KretaError("Prihlasovacia stránka KRÉTY sa zmenila; napojenie treba opraviť.")
        status, _, _ = self._idp("POST", "/account/login", {
            "ReturnUrl": authorize, "IsTemporaryLogin": "False", "UserName": username, "Password": password,
            "InstituteCode": institute_code, "loginType": "InstituteLogin",
            "__RequestVerificationToken": html.unescape(found.group(1))})
        if status != 200:
            raise KretaError("KRÉTA neprijala meno, heslo alebo kód školy.")
        _, headers, _ = self._idp("GET", authorize)
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(headers.get("Location") or "").query).get("code")
        if not code:
            raise KretaError("KRÉTA neprijala meno, heslo alebo kód školy.")
        _, _, raw = self._idp("POST", "/connect/token", {
            "code": code[0], "code_verifier": verifier, "redirect_uri": REDIRECT, "client_id": CLIENT_ID,
            "grant_type": "authorization_code"})
        token = json.loads(raw or b"{}")
        if not token.get("access_token"):
            raise KretaError("KRÉTA nevydala prístup; skúste to neskôr.")
        self.access, self.refresh = token["access_token"], token.get("refresh_token")

    def _idp(self, method: str, path: str, form: dict | None = None):
        headers = {"User-Agent": BROWSER}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        status, answer, body = _open(urllib.request.Request(IDP + path, data=data, headers=headers, method=method),
                                     self.opener)
        for cookie in answer.get_all("Set-Cookie") or [] if answer else []:
            name, _, rest = cookie.partition("=")
            self._cookies[name.strip()] = rest.split(";", 1)[0]
        return status, answer, body

    def get(self, path: str, **params) -> list | dict:
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        request = urllib.request.Request(f"https://{self.institute}.e-kreta.hu/ellenorzo/v3/{path}{query}", headers={
            "Authorization": f"Bearer {self.access}", "apiKey": APP_ID, "User-Agent": APP_AGENT})
        return json.loads(_open(request, self.opener)[2] or b"[]")

    def logout(self) -> None:
        """Give the refresh token back, so the sign-in does not stay valid."""
        if not self.refresh:
            return
        try:
            self._idp("POST", "/connect/revocation", {"token": self.refresh, "client_id": CLIENT_ID,
                                                      "token_type_hint": "refresh_token"})
        except KretaError:
            pass
        self.refresh = None


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, url: str, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    username = (username or "").strip()
    if not username or not password:
        raise KretaError("Chýba meno alebo heslo do KRÉTY.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise KretaError(str(exc)) from exc
    code = institute(url)
    session = Session(code, username, password, opener)
    try:
        student = session.get("sajat/TanuloAdatlap")
    finally:
        session.logout()
    name = (student.get("IntezmenyNev") if isinstance(student, dict) else None) or code
    return school_accounts.add(conn, SYSTEM, {"url": code, "institute": code, "username": username,
                                              "member_id": int(member_id), "school": name, "class": ""},
                               password, secrets)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _when(value) -> datetime | None:
    """KRÉTA's times are UTC ("2026-12-01T23:00:00Z"): the time in Hungary."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(HUNGARY).replace(tzinfo=None)
    except ValueError:
        return None


def _ts(value, today: date) -> str:
    found = _when(value)
    return found.strftime("%Y-%m-%dT%H:%M") if found else f"{today.isoformat()}T00:00"


def _day(value) -> str | None:
    found = _when(value)
    return found.date().isoformat() if found else None


def _plain(text: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def _name(value) -> str:
    return (value or {}).get("Nev") or "" if isinstance(value, dict) else ""


def _read(session: Session, path: str, **params) -> list:
    """A list the account may read; [] for one it may not (not every account sees everything)."""
    try:
        found = session.get(path, **params)
    except KretaError:
        return []
    return found if isinstance(found, list) else []


def items(session: Session, child: str, today: date) -> list[dict]:
    span = {"datumTol": (today - timedelta(days=60)).isoformat(), "datumIg": (today + timedelta(days=60)).isoformat()}
    soon = {"datumTol": (today - timedelta(days=14)).isoformat()}
    out = []
    for grade in _read(session, "sajat/Ertekelesek", **span):
        subject = _name(grade.get("Tantargy"))
        value = grade.get("SzovegesErtek") or grade.get("SzovegesErtekelesRovidNev") or ""
        about = " – ".join(p for p in ((grade.get("Tipus") or {}).get("Leiras"), grade.get("Tema")) if p)
        out.append({"event_id": f"grade:{grade.get('Uid')}", "kind": "grade",
                    "ts": _ts(grade.get("KeszitesDatuma") or grade.get("RogzitesDatuma"), today), "due": None,
                    "author": grade.get("ErtekeloTanarNeve") or "", "recipient": f"{child} · {subject}",
                    "text": f"Známka - {subject}: {value}" + (f" ({about})" if about else "") if value else ""})
    for hw in _read(session, "sajat/HaziFeladatok", **soon):
        subject = hw.get("TantargyNeve") or _name(hw.get("Tantargy"))
        out.append({"event_id": f"homework:{hw.get('Uid')}", "kind": "homework",
                    "ts": _ts(hw.get("FeladasDatuma") or hw.get("RogzitesIdopontja"), today),
                    "due": _day(hw.get("HataridoDatuma")), "author": hw.get("RogzitoTanarNeve") or "",
                    "recipient": f"{child} · {subject}", "text": _plain(hw.get("Szoveg"))})
    for test in _read(session, "sajat/BejelentettSzamonkeresek", **soon):
        subject = test.get("TantargyNeve") or _name(test.get("Tantargy"))
        what = " – ".join(p for p in ((test.get("Modja") or {}).get("Leiras"), test.get("Temaja")) if p)
        out.append({"event_id": f"test:{test.get('Uid')}", "kind": "test",
                    "ts": _ts(test.get("BejelentesDatuma") or test.get("Datum"), today), "due": _day(test.get("Datum")),
                    "author": test.get("RogzitoTanarNeve") or "", "recipient": f"{child} · {subject}",
                    "text": f"{subject}: {what}" if what else subject})
    for note in _read(session, "sajat/Feljegyzesek", **span):
        title, body = (note.get("Cim") or "").strip(), _plain(note.get("Tartalom"))
        out.append({"event_id": f"note:{note.get('Uid')}", "kind": "message",
                    "ts": _ts(note.get("KeszitesDatuma") or note.get("Datum"), today), "due": None,
                    "author": note.get("KeszitoTanarNeve") or "", "recipient": child,
                    "text": f"{title}: {body}" if title and body else title or body})
    for item in _read(session, "sajat/FaliujsagElemek"):
        ends = _day(item.get("ErvenyessegVege"))
        if ends and ends < today.isoformat():
            continue
        title, body = (item.get("Cim") or "").strip(), _plain(item.get("Tartalom"))
        out.append({"event_id": f"notice:{item.get('Uid')}", "kind": "message",
                    "ts": _ts(item.get("ErvenyessegKezdete"), today), "due": None,
                    "author": item.get("RogzitoNeve") or "", "recipient": child,
                    "text": f"{title}: {body}" if title and body else title or body})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None) -> int:
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise KretaError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["institute"], account["username"], password, opener)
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
            except KretaError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
