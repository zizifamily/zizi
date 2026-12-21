"""Magister (Dutch secondary schools) for Zizi: a parent's login per child, read only.

The same calls as the Magister app, as the community describes them (DiscipulusApp/Discipulus,
GPL-3, and netlob/magiscore, MIT; re-implemented here, not copied): an OAuth sign-in with PKCE
at accounts.magister.net for the school's address (<school>.magister.net). The app shows
Magister's sign-in page in a browser; Zizi fills in the same two steps (user name, password)
that page sends, with the code the page itself carries. A school whose parents sign in through
another service (Entree, Microsoft, …) or with a second code cannot be signed in without a
browser: Zizi says so clearly and keeps nothing.

Magister gives a refresh token with each sign-in; the newest is kept next to the password, so a
sync renews the sign-in without the password and uses it only when a renewal is refused.

Grades, homework and tests (appointments with homework), absences and the inbox's messages come
into the same school tables as EduPage. Only lists are read: a message is opened (for its text
and attachments) only when the parent has already read it in Magister, so nothing is marked as
read; nothing is sent.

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
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "magister"
STATUS = "magister.last_sync"
TIMEOUT = 30
ACCOUNTS = "https://accounts.magister.net"
CLIENT_ID = "M6LOAPP"            # the Magister app's public id
REDIRECT = "m6loapp://oauth2redirect/"
SCOPE = "openid profile offline_access magister.mobile magister.ecs"
NETHERLANDS = ZoneInfo("Europe/Amsterdam")
MAX_STEPS = 10
DAYS_BACK, DAYS_AHEAD = 14, 42
_SCHOOL_RE = re.compile(r"^[a-z0-9-]{2,60}$")
_SCRIPT_RE = re.compile(r'src="([^"]*js/account-[^"]+\.js)"')
_CODE_PARTS_RE = re.compile(r'\[((?:"[0-9a-f]+",?)+)\]\s*,\s*\[((?:"\d+",?)+)\]\s*\.map')
_CODE_RE = re.compile(r'authCode\s*:\s*"([0-9a-f]{6,})"')
_TESTS = {2, 3, 4, 5}            # InfoType: proefwerk, tentamen, schriftelijke and mondelinge overhoring

log = logging.getLogger("zizi_magister")


class MagisterError(Exception):
    """Something the parent should read."""


SetupError = MagisterError   # what Settings shows the parent

NEEDS_BROWSER = ("Táto škola prihlasuje do Magistra cez inú službu (napr. Entree alebo Microsoft) alebo "
                 "s druhým kódom; to sa bez prehliadača nedá. Zizi takéto prihlásenie neuloží.")


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _open(request: urllib.request.Request, opener=None):
    """(status, headers, body); a redirect or an error answer is returned too."""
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
        raise MagisterError("Magister sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def school_host(text: str) -> str:
    """"school.magister.net" from "school", "school.magister.net" or the school's Magister address."""
    plain = (text or "").strip().lower()
    host = urllib.parse.urlsplit(plain if "://" in plain else "https://" + plain).hostname or ""
    name = host.removesuffix(".magister.net") if host.endswith(".magister.net") else host if "." not in host else ""
    if not _SCHOOL_RE.fullmatch(name) or name in ("accounts", "www", "api"):
        raise MagisterError("Chýba adresa školy v Magistri (napríklad mojaskola.magister.net).")
    return f"{name}.magister.net"


def auth_code(script: str) -> str:
    """The code Magister's sign-in page sends with each step, put together the way the page does."""
    found = _CODE_RE.search(script)
    if found:
        return found.group(1)
    found = _CODE_PARTS_RE.search(script)
    if not found:
        raise MagisterError("Prihlasovacia stránka Magistra sa zmenila; napojenie treba opraviť.")
    parts = re.findall(r'"([0-9a-f]+)"', found.group(1))
    order = [int(i) for i in re.findall(r'"(\d+)"', found.group(2))]
    if any(i >= len(parts) for i in order):
        raise MagisterError("Prihlasovacia stránka Magistra sa zmenila; napojenie treba opraviť.")
    return "".join(parts[i] for i in order)


class Session:
    """One signed-in login at one school; *opener* is replaced in tests. The newest refresh token
    is in self.device: keep it, the one before may not work any more."""

    def __init__(self, host: str, username: str, password: str, device: str = "", opener=None):
        self.host, self.opener, self.access, self.refresh = host, opener, "", ""
        self._cookies: dict[str, str] = {}
        kept = _json(device.encode()) if device else {}
        if not (kept.get("refresh") and self._tokens({"grant_type": "refresh_token", "refresh_token": kept["refresh"],
                                                      "client_id": CLIENT_ID})):
            self._sign_in(username, password)

    @property
    def device(self) -> str:
        return json.dumps({"refresh": self.refresh}) if self.refresh else ""

    def _tokens(self, form: dict) -> bool:
        status, _, raw = _open(urllib.request.Request(ACCOUNTS + "/connect/token", data=urllib.parse.urlencode(form).encode(),
                                                      headers={"Content-Type": "application/x-www-form-urlencoded",
                                                               "Accept": "application/json"}, method="POST"), self.opener)
        if status >= 500:
            raise MagisterError(f"Magister odpovedal chybou {status}; skúsi sa to znova neskôr.")
        answer = _json(raw)
        if status >= 400 or not isinstance(answer, dict) or not answer.get("access_token"):
            return False
        self.access, self.refresh = answer["access_token"], answer.get("refresh_token") or ""
        return True

    def _call(self, method: str, url: str, body: dict | None = None, headers: dict | None = None):
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)",
                   **(headers or {})}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            if self._cookies.get("XSRF-TOKEN"):
                headers["X-XSRF-TOKEN"] = urllib.parse.unquote(self._cookies["XSRF-TOKEN"])
        status, answer, raw = _open(urllib.request.Request(url, data=data, headers=headers, method=method), self.opener)
        for line in (answer.get_all("Set-Cookie") or []) if answer else []:
            name, _, rest = line.partition("=")
            self._cookies[name.strip()] = rest.split(";", 1)[0]
        moved = answer.get("Location") if answer and 300 <= status < 400 else ""
        return status, urllib.parse.urljoin(url, moved) if moved else "", raw

    def _follow(self, url: str) -> tuple[str, bytes]:
        """Follow Magister's redirects: (the app's address with the code, b"") or (a page's address, the page)."""
        for _ in range(MAX_STEPS):
            status, moved, raw = self._call("GET", url)
            if not moved:
                return url, raw if status == 200 else b""
            if moved.startswith(REDIRECT):
                return moved, b""
            if not moved.startswith(ACCOUNTS + "/"):
                raise MagisterError(NEEDS_BROWSER)
            url = moved
        raise MagisterError("Prihlásenie do Magistra sa zacyklilo; napojenie treba opraviť.")

    def _sign_in(self, username: str, password: str) -> None:
        verifier = base64.urlsafe_b64encode(random_secrets.token_bytes(48)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        page_url, page = self._follow(ACCOUNTS + "/connect/authorize?" + urllib.parse.urlencode({
            "client_id": CLIENT_ID, "redirect_uri": REDIRECT, "scope": SCOPE, "response_type": "code id_token",
            "state": random_secrets.token_hex(16), "nonce": random_secrets.token_hex(16),
            "code_challenge": challenge, "code_challenge_method": "S256", "acr_values": f"tenant:{self.host}",
            "prompt": "select_account", "login_hint": username}, quote_via=urllib.parse.quote))
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(page_url).query))
        session_id, return_url = query.get("sessionId", ""), query.get("returnUrl", "")
        script = _SCRIPT_RE.search(page.decode("utf-8", "replace"))
        if not (session_id and return_url and script):
            raise MagisterError("Prihlasovacia stránka Magistra sa zmenila; napojenie treba opraviť.")
        _, _, raw = self._call("GET", urllib.parse.urljoin(page_url, script.group(1)))
        code = auth_code(raw.decode("utf-8", "replace"))
        base = {"authCode": code, "sessionId": session_id, "returnUrl": return_url}
        status, _, raw = self._call("POST", ACCOUNTS + "/challenges/username", {**base, "username": username})
        self._check(status, _json(raw), "meno")
        status, _, raw = self._call("POST", ACCOUNTS + "/challenges/password", {**base, "password": password})
        self._check(status, _json(raw), "heslo")
        landed, _ = self._follow(urllib.parse.urljoin(ACCOUNTS, return_url))
        if not landed.startswith(REDIRECT):
            raise MagisterError(NEEDS_BROWSER)
        given = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(landed.replace("#", "?", 1)).query))
        if not given.get("code") or not self._tokens({
                "code": given["code"], "redirect_uri": REDIRECT, "client_id": CLIENT_ID,
                "grant_type": "authorization_code", "code_verifier": verifier}):
            raise MagisterError("Magister nevydal prístup; skúste to neskôr.")

    @staticmethod
    def _check(status: int, answer, what: str) -> None:
        """A step's answer: on to the next step, the password refused, or a step Zizi cannot do."""
        answer = answer if isinstance(answer, dict) else {}
        elsewhere = str(answer.get("redirectURL") or answer.get("redirectUrl") or "")
        action = str(answer.get("action") or "").lower()
        if (elsewhere and not elsewhere.startswith(("/", ACCOUNTS))) or action in ("external", "sso", "mfa", "totp", "2fa"):
            raise MagisterError(NEEDS_BROWSER)
        if status >= 500:
            raise MagisterError(f"Magister odpovedal chybou {status}; skúsi sa to znova neskôr.")
        if status >= 400 or answer.get("error"):
            reason = str(answer.get("error") or "")
            raise MagisterError(f"Magister neprijal {what}." + (f" ({reason})" if reason else ""))

    def get(self, path: str, **params):
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, _, raw = _open(urllib.request.Request(f"https://{self.host}/api/{path.lstrip('/')}{query}", headers={
            "Authorization": f"Bearer {self.access}", "Accept": "application/json"}), self.opener)
        if status >= 400:
            raise MagisterError(f"Magister odpovedal chybou {status}.")
        return _json(raw)

    def download(self, where: str) -> bytes:
        """An attachment: Magister's address answers with a short-lived one at its file storage."""
        url = urllib.parse.urljoin(f"https://{self.host}/", where)
        headers = {"Authorization": f"Bearer {self.access}"}
        for _ in range(4):
            if not url.startswith("https://"):
                raise MagisterError("Príloha nemá bezpečnú adresu.")
            status, answer, raw = _open(urllib.request.Request(url, headers=headers), self.opener)
            moved = answer.get("Location") if answer and 300 <= status < 400 else ""
            if not moved:
                break
            url, headers = urllib.parse.urljoin(url, moved), {}   # the token stays with Magister
        if status >= 400:
            raise MagisterError(f"Príloha z Magistra sa nedá stiahnuť ({status}).")
        return raw


def _items(answer) -> list[dict]:
    found = (answer.get("items") or answer.get("Items")) if isinstance(answer, dict) else answer
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _name(person: dict) -> str:
    return " ".join(str(person.get(k) or "").strip() for k in ("Roepnaam", "Tussenvoegsel", "Achternaam")
                    if person.get(k))


def _students(session: Session) -> list[dict]:
    account = session.get("account", noCache=0)
    person = account.get("Persoon") or account.get("persoon") or {} if isinstance(account, dict) else {}
    privileges = [p for g in account.get("Groep") or [] if isinstance(g, dict) for p in g.get("Privileges") or []]
    parent = any(str(p.get("Naam") or "").lower() == "kinderen" for p in privileges if isinstance(p, dict))
    if not parent:
        return [{"id": str(person.get("Id") or ""), "name": _name(person)}] if person.get("Id") else []
    return [{"id": str(c.get("Id")), "name": _name(c), "number": str(c.get("Stamnummer") or "")}
            for c in _items(session.get(f"personen/{person.get('Id')}/kinderen", openData="''")) if c.get("Id")]


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, url: str, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    """Try the login first; keep it only when it works. *url* is the school's Magister address."""
    host, username = school_host(url), (username or "").strip()
    if not username or not password:
        raise MagisterError("Chýba meno alebo heslo do Magistra.")
    try:
        school_accounts.check_child(conn, member_id)
        session = Session(host, username, password, opener=opener)
        student = school_accounts.pick_student(conn, member_id, _students(session))
    except school_accounts.AccountError as exc:
        raise MagisterError(str(exc)) from exc
    return school_accounts.add(conn, SYSTEM, {
        "url": host, "username": username, "member_id": int(member_id), "student": student["id"],
        "school": host.removesuffix(".magister.net"), "class": ""}, password, secrets, device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _when(value):
    return school_accounts.parse_time(value, NETHERLANDS)


def _day(value) -> str | None:
    found = _when(value)
    return found.date().isoformat() if found else None


def _ts(value, today: date) -> str:
    found = _when(value)
    return found.strftime("%Y-%m-%dT%H:%M") if found else f"{today.isoformat()}T00:00"


def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _read(session: Session, path: str, **params) -> list[dict]:
    try:
        return _items(session.get(path, **params))
    except MagisterError as exc:
        log.info("Magister %s not read: %s", path, exc)
        return []


def _inbox(session: Session) -> str:
    for folder in _read(session, "berichten/mappen/alle"):
        if str(folder.get("naam") or folder.get("Naam") or "").lower().replace(" ", "") == "postvakin":
            href = ((folder.get("links") or {}).get("berichten") or {}).get("href")
            if href:
                return str(href).removeprefix("/api/")
    return "berichten/postvakin/berichten"


def items(session: Session, student: str, child: str, today: date) -> list[dict]:
    out = []
    for grade in _read(session, f"personen/{student}/cijfers/laatste", top=50, skip=0):
        mark = str(grade.get("waarde") or "").strip()
        if not mark:
            continue
        subject = str((grade.get("vak") or {}).get("omschrijving") or (grade.get("vak") or {}).get("code") or "").strip()
        about = _plain(grade.get("omschrijving"))
        weight = grade.get("weegfactor")
        about += (f", weging {weight}" if about else f"weging {weight}") if weight else ""
        out.append({"event_id": f"grade:{grade.get('kolomId')}:{grade.get('ingevoerdOp')}", "kind": "grade",
                    "ts": _ts(grade.get("ingevoerdOp"), today), "due": None, "author": "",
                    "recipient": f"{child} · {subject}", "text": f"Známka - {subject}: {mark}" + (f" ({about})" if about else "")})
    since, until = today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)
    for lesson in _read(session, f"personen/{student}/afspraken", status=1, van=since.isoformat(), tot=until.isoformat()):
        text, kind = _plain(lesson.get("Inhoud")), int(lesson.get("InfoType") or 0)
        if not text or not kind:
            continue
        subject = next((str(v.get("Naam") or "") for v in lesson.get("Vakken") or [] if isinstance(v, dict)), "") \
            or str(lesson.get("Omschrijving") or "")
        teacher = next((str(d.get("Naam") or "") for d in lesson.get("Docenten") or [] if isinstance(d, dict)), "")
        out.append({"event_id": f"appointment:{lesson.get('Id')}",
                    "kind": "test" if kind in _TESTS else "homework" if kind == 1 else "event",
                    "ts": _ts(lesson.get("Start"), today), "due": _day(lesson.get("Start")), "author": teacher,
                    "recipient": f"{child} · {subject}" if subject else child,
                    "text": (f"{subject}: {text}" if subject else text) if kind in _TESTS | {1} else f"Udalosť: {subject}: {text}"})
    for absence in _read(session, f"personen/{student}/absenties", van=since.isoformat(), tot=until.isoformat()):
        what = _plain(absence.get("Omschrijving")) or "Absent"
        allowed = "geoorloofd" if absence.get("Geoorloofd") else "ongeoorloofd" if absence.get("Geoorloofd") is False else ""
        out.append({"event_id": f"absence:{absence.get('Id')}", "kind": "message", "ts": _ts(absence.get("Start"), today),
                    "due": None, "author": "", "recipient": child,
                    "text": f"Absencia: {what}" + (f" ({allowed})" if allowed else "")})
    for message in _read(session, _inbox(session), top=50, skip=0):
        title = _plain(message.get("onderwerp"))
        sender = str((message.get("afzender") or {}).get("naam") or "")
        body, files = "", []
        if message.get("isGelezen") is True:   # opening an unread message could mark it as read
            try:
                full = session.get(str(((message.get("links") or {}).get("self") or {}).get("href")
                                       or f"berichten/berichten/{message.get('id')}").removeprefix("/api/"))
                body = _plain(full.get("inhoud")) if isinstance(full, dict) else ""
                attached = ((full.get("links") or {}).get("bijlagen") or {}).get("href") if isinstance(full, dict) else None
                if attached:
                    files = [(str(((b.get("links") or {}).get("download") or {}).get("href") or ""), b.get("naam") or "bijlage")
                             for b in _items(session.get(str(attached).removeprefix("/api/")))]
                    files = [f for f in files if f[0]]
            except MagisterError as exc:
                log.info("Magister message %s not read: %s", message.get("id"), exc)
        elif message.get("heeftBijlagen"):
            title += " (s prílohou – otvorte v Magistri)"
        out.append({"event_id": f"message:{message.get('id')}", "kind": "message",
                    "ts": _ts(message.get("verzondenOp"), today), "due": None, "author": sender, "recipient": child,
                    "text": f"{title}: {body}" if title and body else title or body, "attachments": files})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> tuple[int, int]:
    """(new items, new attachments) of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise MagisterError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["url"], account["username"], password,
                      device=school_accounts.device(SYSTEM, account, secrets), opener=opener)
    school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
    found = items(session, account["student"], child["name"], today or date.today())
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], account.get("class"))
    new = school.store(conn, sid, found)
    from zizi_edupage import attachments
    files = sum(attachments.keep(conn, sid, i["event_id"], i["attachments"], session.download, (MagisterError,))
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
            except MagisterError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
