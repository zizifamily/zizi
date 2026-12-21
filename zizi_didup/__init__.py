"""Argo DidUP Famiglia (Italian schools) for Zizi: a parent's login per child, read only.

The same calls as didUP Famiglia, as the community describes them (Rocciadura/didupAPI-wrapper
and power80it/ha-didup, both MIT; re-implemented here, not copied): an OAuth sign-in with PKCE
at Argo's portal with the school's code, user name and password, then the family interface that
the web version uses (since 17 November 2026 the mobile app's interface refuses to sign in). One
parent login sees every child of the family ("schede"); the child is found by name.

Argo hands out a refresh token with each sign-in and a new one with each renewal, and the old one
stops working then: the newest is kept next to the password, so a sync renews the sign-in
without the password, and signs in with it again only when the renewal is refused.

Grades, absences, the class register's homework, the teachers' reminders (promemoria), the
notice board (bacheca) with its attachments, disciplinary notes and booked parent-teacher
meetings come into the same school tables as EduPage. Only lists are read (the interface asks
for some of them with POST, as the web version does): nothing is confirmed as seen, nothing is
booked and nothing is sent to the school.

Not yet tried with a real account: the shapes follow the community's code (beta).
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import secrets as random_secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "didup"
STATUS = "didup.last_sync"
TIMEOUT = 60
AUTHORIZE = "https://auth.portaleargo.it/oauth2/auth"
TOKEN_URL = "https://auth.portaleargo.it/oauth2/token"
SSO_LOGIN = "https://www.portaleargo.it/auth/sso/login"
API = "https://didattica.portaleargo.it/famiglia/api/"
CLIENT_ID = "72fd6dea-d0ab-4bb9-8eaa-3ac24c84886c"   # didUP Famiglia's public id, the same in every copy
REDIRECT = "it.argosoft.didup.famiglia.new://login-callback"
SCOPE = "openid offline profile user.roles argo"
CLIENT_VERSION = "4.1.0"      # the web version, sent in argo-client-version
EVERYTHING_SINCE = "2000-01-01 00:00:00.000"   # the dashboard sends what changed since then: all of it
ARGO_HOSTS = ("portaleargo.it",)
ITALY = ZoneInfo("Europe/Rome")
MAX_STEPS = 15                # redirects and pages between the password and the app's code
_SCHOOL_RE = re.compile(r"^[A-Z0-9]{4,12}$")
_TEST_RE = re.compile(r"verific|interrogaz|compito in classe|prova|test\b|esame", re.I)
_KINDS = {"S": "scritto", "N": "orale", "P": "pratico"}
_ABSENCES = {"A": "Assenza", "I": "Ingresso in ritardo", "U": "Uscita anticipata"}

log = logging.getLogger("zizi_didup")


class DidupError(Exception):
    """Something the parent should read."""


SetupError = DidupError   # what Settings shows the parent


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are read (the sign-in's code is in one), not followed."""

    def redirect_request(self, *args, **kwargs):
        return None


def _open(request: urllib.request.Request, opener=None):
    """(status, headers, body); an error answer is returned too."""
    if not request.full_url.startswith("https://"):
        raise DidupError("Argo poslal adresu bez https; prihlásenie sa zastavilo.")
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
        raise DidupError("Argo sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def _query(url: str, name: str) -> str:
    return (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get(name) or [""])[0]


def _argo(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in ARGO_HOSTS)


class _Cookies:
    """Cookies of the sign-in, each sent back only to its host (or its Domain's hosts)."""

    def __init__(self):
        self.jar: dict[tuple[str, bool], dict[str, str]] = {}

    def take(self, url: str, headers) -> None:
        host = urllib.parse.urlsplit(url).hostname or ""
        for line in (headers.get_all("Set-Cookie") or []) if headers else []:
            pair, *attributes = (p.strip() for p in line.split(";"))
            name, sep, value = pair.partition("=")
            if not sep or not name:
                continue
            domain, host_only, gone = host, True, False
            for attribute in attributes:
                what, _, given = attribute.partition("=")
                if what.lower() == "domain" and given.strip():
                    domain, host_only = given.strip().lstrip(".").lower(), False
                elif what.lower() == "max-age" and given.strip().lstrip("-").isdigit():
                    gone = int(given) <= 0
            if not host_only and not (host == domain or host.endswith("." + domain)) or "." not in domain:
                continue
            jar = self.jar.setdefault((domain, host_only), {})
            jar.pop(name, None)
            if not gone:
                jar[name] = value

    def header(self, url: str) -> str:
        host = urllib.parse.urlsplit(url).hostname or ""
        return "; ".join(f"{k}={v}" for (domain, host_only), jar in self.jar.items()
                         if host == domain or (not host_only and host.endswith("." + domain))
                         for k, v in jar.items())


class _Page:
    """What a browser would do next on a page between the password and the app's code."""

    _APP_RE = re.compile(re.escape(REDIRECT) + r"\?[^\s\"'<>\\]+")
    _FORM_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.S | re.I)
    _INPUT_RE = re.compile(r"<(?:input|button)\b([^>]*)>", re.I)
    _ATTR_RE = re.compile(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
    _REFRESH_RE = re.compile(r'http-equiv=["\']?refresh["\']?[^>]*content=["\'][^"\']*url=([^"\'>]+)', re.I)

    @classmethod
    def next(cls, url: str, page: str) -> tuple[str, str, str | None] | None:
        """(method, url, form body) or None."""
        text = html.unescape(page).replace("\\/", "/").replace("\\u0026", "&")
        found = cls._APP_RE.search(text)
        if found:
            return "GET", found.group(0), None
        found = cls._REFRESH_RE.search(page)
        if found:
            return "GET", urllib.parse.urljoin(url, html.unescape(found.group(1).strip())), None
        for attributes, body in cls._FORM_RE.findall(page):
            form = cls._attributes(attributes)
            fields, password = [], False
            for tag in cls._INPUT_RE.findall(body):
                field = cls._attributes(tag)
                kind = field.get("type", "text").lower()
                if kind == "password":
                    password = True
                elif kind in ("hidden", "text") and field.get("name"):
                    fields.append((field["name"], field.get("value", "")))
                elif kind in ("checkbox",) and field.get("name") and ("checked" in tag or "scope" in field["name"]):
                    fields.append((field["name"], field.get("value", "on")))
                elif kind == "submit" and field.get("name") and not re.search(
                        r"rifiut|nega|deny|reject|annull|cancel", f"{field.get('name')} {field.get('value', '')}", re.I):
                    fields.append((field["name"], field.get("value", "")))
            if password or not fields:
                continue   # the sign-in form again: the password was refused
            action = urllib.parse.urljoin(url, form.get("action") or url)
            if form.get("method", "get").lower() == "post":
                return "POST", action, urllib.parse.urlencode(fields)
            return "GET", action.split("?", 1)[0] + "?" + urllib.parse.urlencode(fields), None
        challenge = _query(url, "consent_challenge")
        if challenge:   # a consent page without a form: accept the asked scopes, as the app does
            fields = [("challenge", challenge)] + [("grant_scope", s) for s in SCOPE.split()] + [("consent", "Accetta")]
            return "POST", url.split("?", 1)[0], urllib.parse.urlencode(fields)
        return None

    @classmethod
    def _attributes(cls, text: str) -> dict:
        return {k.lower(): html.unescape(a or b) for k, a, b in cls._ATTR_RE.findall(text)}


class Session:
    """One signed-in parent login; *opener* is replaced in tests.

    *device* is what was kept from the last sign-in (the refresh token, JSON). The newest one is
    in self.device after the session starts: keep it, Argo has cancelled the one before."""

    def __init__(self, school_code: str, username: str, password: str, device: str = "", opener=None):
        self.school, self.opener = school_code, opener
        self.access, self.refresh, self.expires = "", "", 0.0
        kept = _json(device.encode()) if device else {}
        if not (kept.get("refresh") and self._renew(str(kept["refresh"]))):
            self._sign_in(username, password)
        self.profiles = self._app_login()

    @property
    def device(self) -> str:
        return json.dumps({"refresh": self.refresh}) if self.refresh else ""

    # ---------- sign-in ----------

    def _tokens(self, form: dict) -> bool:
        status, _, raw = _open(urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(form).encode(), headers={
            "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}, method="POST"),
            self.opener)
        if status >= 500:
            raise DidupError(f"Argo odpovedal chybou {status}; skúsi sa to znova neskôr.")
        answer = _json(raw)
        if status >= 400 or not isinstance(answer, dict) or not answer.get("access_token"):
            return False
        self.access = answer["access_token"]
        self.refresh = answer.get("refresh_token") or self.refresh
        self.expires = time.time() + float(answer.get("expires_in") or 3600)
        return True

    def _renew(self, refresh: str) -> bool:
        """A new access token from the kept refresh token, without the password; False when refused."""
        self.refresh = refresh
        if self._tokens({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": CLIENT_ID}):
            return True
        self.refresh = ""
        return False

    def _sign_in(self, username: str, password: str) -> None:
        verifier = "".join(random_secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
                           for _ in range(64))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        url = AUTHORIZE + "?" + urllib.parse.urlencode({
            "redirect_uri": REDIRECT, "client_id": CLIENT_ID, "response_type": "code", "prompt": "login",
            "state": random_secrets.token_urlsafe(16), "nonce": random_secrets.token_urlsafe(16), "scope": SCOPE,
            "code_challenge": challenge, "code_challenge_method": "S256"}, quote_via=urllib.parse.quote)
        cookies = _Cookies()
        status, headers, _ = self._step(cookies, "GET", url)
        login_challenge = _query(urllib.parse.urljoin(url, headers.get("Location") or "") if headers else "",
                                 "login_challenge")
        if not login_challenge:
            raise DidupError("Prihlasovanie do Argo sa zmenilo; napojenie treba opraviť.")
        status, headers, _ = self._step(cookies, "POST", SSO_LOGIN, urllib.parse.urlencode({
            "challenge": login_challenge, "client_id": CLIENT_ID, "prefill": "false",
            "famiglia_customer_code": self.school, "username": username, "password": password, "login": "true"}))
        url = urllib.parse.urljoin(SSO_LOGIN, (headers.get("Location") if headers else "") or "")
        if status not in (301, 302, 303, 307) or not url:
            raise DidupError("Argo neprijal kód školy, meno alebo heslo.")
        method, body = "GET", None
        for _ in range(MAX_STEPS):
            if url.startswith(REDIRECT):
                break
            status, headers, raw = self._step(cookies, method, url, body)
            method, body = "GET", None
            moved = headers.get("Location") if headers and 300 <= status < 400 else ""
            if moved:
                url = urllib.parse.urljoin(url, moved)
                continue
            following = _Page.next(url, raw.decode("utf-8", "replace")) if status == 200 else None
            if following is None:
                raise DidupError("Argo neprijal kód školy, meno alebo heslo.")
            method, url, body = following
        code = _query(url, "code") if url.startswith(REDIRECT) else ""
        if not code:
            refused = _query(url, "error")
            raise DidupError(f"Argo odmietol prihlásenie ({refused})." if refused
                             else "Argo neprijal kód školy, meno alebo heslo.")
        if not self._tokens({"code": code, "grant_type": "authorization_code", "redirect_uri": REDIRECT,
                             "code_verifier": verifier, "client_id": CLIENT_ID}):
            raise DidupError("Argo nevydal prístup; skúste to neskôr.")

    def _step(self, cookies: _Cookies, method: str, url: str, body: str | None = None):
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"}
        if cookies.header(url):
            headers["Cookie"] = cookies.header(url)
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        status, answer, raw = _open(urllib.request.Request(url, data=body.encode() if body is not None else None,
                                                           headers=headers, method=method), self.opener)
        cookies.take(url, answer)
        return status, answer, raw

    # ---------- the family interface ----------

    def _headers(self, profile: dict | None = None) -> dict:
        headers = {"Accept": "application/json", "Content-Type": "application/json; charset=utf-8",
                   "argo-client-version": CLIENT_VERSION, "os-type": "WEB", "Authorization": f"Bearer {self.access}",
                   "x-date-exp-auth": datetime.fromtimestamp(self.expires).strftime("%Y-%m-%d %H:%M:%S.000")}
        if profile:
            headers["x-auth-token"] = profile["token"]
            headers["x-cod-min"] = profile.get("codMin") or self.school
        return headers

    def call(self, path: str, profile: dict | None = None, body: dict | None = None):
        """GET a path, or POST *body* to it (a read: Argo asks for some lists with POST)."""
        url = urllib.parse.urljoin(API, path)
        data = json.dumps(body).encode() if body is not None else None
        status, _, raw = _open(urllib.request.Request(url, data=data, headers=self._headers(profile),
                                                      method="POST" if data is not None else "GET"), self.opener)
        if status >= 400:
            raise DidupError(f"Argo odpovedal chybou {status}.")
        answer = _json(raw)
        if isinstance(answer, dict) and answer.get("success") is False:
            raise DidupError(f"Argo: {answer.get('msg') or 'požiadavka sa nepodarila'}")
        return answer

    def _app_login(self) -> list[dict]:
        """The family interface's own sign-in: one "scheda" (token) per child."""
        answer = self.call("login", body={"lista-opzioni-notifiche": "{}", "lista-x-auth-token": "[]",
                                          "clientID": random_secrets.token_urlsafe(120)[:163]})
        found = [p for p in (answer.get("data") if isinstance(answer, dict) else None) or []
                 if isinstance(p, dict) and p.get("token") and not p.get("profiloDisabilitato")]
        if not found:
            raise DidupError("Argo neukázal žiadne dieťa tohto prihlásenia.")
        return found

    def download(self, profile: dict, scheda: str, uid: str) -> bytes:
        """A notice board attachment: Argo names a short-lived address for it."""
        answer = self.call("famiglia/downloadallegatobacheca", profile, {"uid": uid, "pkScheda": scheda})
        where = (answer.get("url") or (answer.get("data") or {}).get("url") or "") if isinstance(answer, dict) else ""
        where = urllib.parse.urljoin(API, str(where).strip())
        if not where.startswith("https://"):
            raise DidupError("Argo nedal adresu prílohy.")
        headers = {"Accept": "*/*"}
        if _argo(where):   # the tokens go only to Argo, never to a storage service it points to
            headers = {**self._headers(profile), "Accept": "*/*"}
            headers.pop("Content-Type")
        for _ in range(5):
            status, answer_headers, raw = _open(urllib.request.Request(where, headers=headers), self.opener)
            moved = answer_headers.get("Location") if answer_headers and 300 <= status < 400 else ""
            if not moved:
                break
            where = urllib.parse.urljoin(where, moved)
            headers = headers if _argo(where) else {"Accept": "*/*"}
        if status >= 400 or not where.startswith("https://"):
            raise DidupError(f"Príloha z Argo sa nedá stiahnuť ({status}).")
        return raw


def _students(session: Session) -> list[dict]:
    out = []
    for profile in session.profiles:
        data = session.call("profilo", profile).get("data") or {}
        pupil, card = data.get("alunno") or {}, data.get("scheda") or {}
        group = card.get("classe") or {}
        name = " ".join(str(pupil.get(k) or "").strip() for k in ("nome", "cognome")).strip() \
            or str(pupil.get("nominativo") or pupil.get("desNominativo") or "")
        out.append({"id": str(pupil.get("pk") or card.get("pk") or name), "name": name, "profile": profile,
                    "class": " ".join(str(group.get(k) or "").strip() for k in ("desDenominazione", "desSezione")).strip(),
                    "school": str((card.get("scuola") or {}).get("descrizione") or (card.get("scuola") or {}).get("desScuola") or "")})
    return out


def school_code(text: str) -> str:
    code = re.sub(r"\s+", "", text or "").upper()
    if not _SCHOOL_RE.fullmatch(code):
        raise DidupError("Chýba kód školy v Argo (napríklad SC12345), ten istý ako v aplikácii didUP Famiglia.")
    return code


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, url: str, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    """Try the login first; keep it only when it works. *url* is the school's code in Argo."""
    code, username = school_code(url), (username or "").strip()
    if not username or not password:
        raise DidupError("Chýba meno alebo heslo do Argo.")
    try:
        school_accounts.check_child(conn, member_id)
        session = Session(code, username, password, opener=opener)
        student = school_accounts.pick_student(conn, member_id, _students(session))
    except school_accounts.AccountError as exc:
        raise DidupError(str(exc)) from exc
    return school_accounts.add(conn, SYSTEM, {
        "url": code, "username": username, "member_id": int(member_id), "student": student["id"],
        "name": student["name"], "school": student["school"] or code, "class": student["class"]},
        password, secrets, device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _day(value) -> str | None:
    found = school_accounts.parse_time(value, ITALY)
    return found.date().isoformat() if found else None


def _ts(value, today: date) -> str:
    return f"{_day(value) or today.isoformat()}T00:00"


def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _dicts(found) -> list[dict]:
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _person(found) -> str:
    if isinstance(found, dict):
        return " ".join(str(found.get(k) or "").strip() for k in ("desNome", "desCognome")).strip()
    return str(found or "").strip()


def items(dashboard: dict, meetings: list[dict], child: str, today: date) -> list[dict]:
    out = []
    for grade in _dicts(dashboard.get("voti")):
        subject = str(grade.get("desMateria") or (grade.get("materiaLight") or {}).get("desDescrizione") or "").strip()
        mark = str(grade.get("codCodice") or "").strip()
        if not mark and grade.get("valore") is not None:
            mark = f"{grade['valore']:g}".replace(".", ",") if isinstance(grade["valore"], (int, float)) else str(grade["valore"])
        if not mark:
            continue
        about = " – ".join(p for p in (_KINDS.get(str(grade.get("codVotoPratico") or "").upper(), ""),
                                       _plain(grade.get("descrizioneProva")), _plain(grade.get("desCommento"))) if p)
        out.append({"event_id": f"grade:{grade.get('pk')}", "kind": "grade",
                    "ts": _ts(grade.get("datGiorno") or grade.get("datEvento"), today), "due": None,
                    "author": _person(grade.get("docente")), "recipient": f"{child} · {subject}",
                    "text": f"Známka - {subject}: {mark}" + (f" ({about})" if about else "")})
    for absence in _dicts(dashboard.get("appello")):
        what = _plain(absence.get("descrizione")) or _ABSENCES.get(str(absence.get("codEvento") or ""), "Assenza")
        pending = absence.get("daGiustificare") is True or str(absence.get("giustificata") or "").upper() == "N"
        note = _plain(absence.get("nota"))
        out.append({"event_id": f"absence:{absence.get('pk')}", "kind": "message",
                    "ts": _ts(absence.get("data") or absence.get("datGiorno") or absence.get("datEvento"), today),
                    "due": None, "author": _person(absence.get("docente")), "recipient": child,
                    "text": f"Absencia: {what}" + (f" ({note})" if note else "") + (" – da giustificare" if pending else "")})
    for lesson in _dicts(dashboard.get("registro")):
        subject = str(lesson.get("materia") or "").strip()
        for n, task in enumerate(_dicts(lesson.get("compiti"))):
            text = _plain(task.get("compito"))
            if text:
                out.append({"event_id": f"homework:{lesson.get('pk')}:{n}", "kind": "homework",
                            "ts": _ts(lesson.get("datGiorno") or lesson.get("datEvento"), today),
                            "due": _day(task.get("dataConsegna")), "author": _person(lesson.get("docente")),
                            "recipient": f"{child} · {subject}" if subject else child,
                            "text": f"{subject}: {text}" if subject else text})
    for reminder in _dicts(dashboard.get("promemoria")):
        text = _plain(reminder.get("desAnnotazioni"))
        if not text or reminder.get("flgVisibileFamiglia") is False:
            continue
        out.append({"event_id": f"reminder:{reminder.get('pk')}", "kind": "test" if _TEST_RE.search(text) else "event",
                    "ts": _ts(reminder.get("datEvento") or reminder.get("datGiorno"), today),
                    "due": _day(reminder.get("datGiorno")), "author": _person(reminder.get("docente")),
                    "recipient": child, "text": text if _TEST_RE.search(text) else f"Udalosť: {text}"})
    for notice in _dicts(dashboard.get("bacheca")):
        title = _plain(notice.get("messaggio") or notice.get("desOggetto"))
        category, link = _plain(notice.get("categoria")), str(notice.get("url") or "").strip()
        files = [(str(a.get("pk")), a.get("nomeFile") or a.get("descrizioneFile") or "allegato")
                 for a in _dicts(notice.get("listaAllegati")) if a.get("pk")]
        text = f"{category}: {title}" if category and title else title or category
        if link.startswith("https://"):
            text += f" ({link})"
        out.append({"event_id": f"notice:{notice.get('pk')}", "kind": "message",
                    "ts": _ts(notice.get("data") or notice.get("datEvento"), today),
                    "due": _day(notice.get("dataScadenza") or notice.get("dataScadAdesione")),
                    "author": str(notice.get("autore") or ""), "recipient": child, "text": text, "attachments": files})
    for note in _dicts(dashboard.get("noteDisciplinari")):
        text = _plain(note.get("desNota") or note.get("descrizione") or note.get("desDescrizione"))
        if not text or note.get("isVisibile") is False or note.get("isAnnullata") is True:
            continue
        out.append({"event_id": f"note:{note.get('pk')}", "kind": "message",
                    "ts": _ts(note.get("datNota") or note.get("data") or note.get("datGiorno"), today), "due": None,
                    "author": _person(note.get("docente")), "recipient": child, "text": f"Nota disciplinare: {text}"})
    for booked in meetings:
        slot = booked.get("disponibilita") if isinstance(booked.get("disponibilita"), dict) else {}
        reservation = booked.get("prenotazione") if isinstance(booked.get("prenotazione"), dict) else {}
        day = _day(slot.get("datDisponibilita") or reservation.get("datPrenotazione"))
        teacher = _person(booked.get("docente"))
        when = str(reservation.get("orarioPrenotazione") or slot.get("oraInizio") or "").strip()
        where = _plain(slot.get("desLuogoRicevimento")) or str(slot.get("desUrl") or "").strip()
        text = "Udalosť: Colloquio" + (f" con {teacher}" if teacher else "") + (f" alle {when}" if when else "") \
            + (f" – {where}" if where else "")
        out.append({"event_id": f"meeting:{reservation.get('pk') or slot.get('pk') or day}", "kind": "event",
                    "ts": _ts(booked.get("datEvento") or day, today), "due": day, "author": teacher,
                    "recipient": child, "text": text})
    return [i for i in out if i["text"]]


def _dashboard(session: Session, profile: dict) -> dict:
    options = {o["chiave"]: o.get("valore") for o in _dicts(profile.get("opzioni")) if "chiave" in o}
    answer = session.call("dashboard/dashboard", profile, {"dataultimoaggiornamento": EVERYTHING_SINCE,
                                                           "opzioni": json.dumps(options, separators=(",", ":"))})
    found = answer.get("data", answer) if isinstance(answer, dict) else {}
    if isinstance(found, dict) and "dati" in found:
        found = (found["dati"] or [{}])[0] if isinstance(found["dati"], list) else found["dati"]
    if not isinstance(found, dict):
        raise DidupError("Argo poslal prehľad v nečakanom tvare.")
    return found


def _meetings(session: Session, profile: dict, scheda: str) -> list[dict]:
    try:
        answer = session.call("ricevimento/load", profile, {"pkScheda": scheda})
    except DidupError as exc:   # not every school offers meetings
        log.info("Argo meetings not read: %s", exc)
        return []
    return _dicts(((answer.get("data") or {}) if isinstance(answer, dict) else {}).get("prenotazioni"))


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> tuple[int, int]:
    """(new items, new attachments) of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise DidupError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["url"], account["username"], password,
                      device=school_accounts.device(SYSTEM, account, secrets), opener=opener)
    school_accounts.put_device(SYSTEM, account, session.device or None, secrets)   # Argo cancelled the old one
    students = _students(session)
    mine = [s for s in students if s["id"] == account["student"]]
    if not mine:
        try:
            mine = [school_accounts.pick_student(conn, account["member_id"], students)]
        except school_accounts.AccountError as exc:
            raise DidupError(str(exc)) from exc
    profile = mine[0]["profile"]
    dashboard = _dashboard(session, profile)
    scheda = str(dashboard.get("pk") or "")
    found = items(dashboard, _meetings(session, profile, scheda), child["name"], today or date.today())
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], mine[0]["class"] or account.get("class"))
    new = school.store(conn, sid, found)
    from zizi_edupage import attachments
    files = sum(attachments.keep(conn, sid, i["event_id"], i["attachments"],
                                 lambda uid: session.download(profile, scheda, uid), (DidupError,))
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
            except DidupError as exc:
                problems.append(f"{account.get('class') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
