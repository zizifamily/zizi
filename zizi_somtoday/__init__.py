"""Somtoday (Dutch secondary schools) for Zizi: a parent's login per child, read only.

Endpoint knowledge from the community's description of Somtoday's interface (elisaado/
somtoday-api-docs, which has no licence: only the addresses and field names were learned from it,
this code is Zizi's own). The school is chosen by name from Somtoday's public list of
organisations; the sign-in is Somtoday's own login page (user name, then password) with PKCE,
as the Somtoday app does it. A school that signs its parents in only through another service
(single sign-on: Microsoft, Entree, …) needs a browser: Zizi says so and skips it.

Somtoday gives a refresh token with each sign-in; the newest is kept next to the password, so a
sync renews the sign-in without the password and uses it only when a renewal is refused.

Grades, homework, the appointments that are not ordinary lessons (tests, trips, cancelled
hours), absences and messages with their attachments come into the same school tables as
EduPage. Only lists are read: nothing is marked as done or read and nothing is sent.

Not yet tried with a real account: the shapes follow the community's description (beta).
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import secrets as random_secrets
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "somtoday"
STATUS = "somtoday.last_sync"
TIMEOUT = 30
ORGANISATIONS = "https://servers.somtoday.nl/organisaties.json"
LOGIN = "https://inloggen.somtoday.nl"
CLIENT_ID = "somtoday-leerling-native"   # the Somtoday app's public id
REDIRECT = "somtoday://nl.topicus.somtoday.leerling/oauth/callback"
NETHERLANDS = ZoneInfo("Europe/Amsterdam")
MAX_STEPS = 10
GRADE_PAGES = 5               # 100 results a page
DAYS_BACK, DAYS_AHEAD = 14, 42
_TEST_TYPES = {"TOETS", "GROTE_TOETS"}

log = logging.getLogger("zizi_somtoday")


class SomtodayError(Exception):
    """Something the parent should read."""


SetupError = SomtodayError   # what Settings shows the parent

SSO_ONLY = ("Táto škola prihlasuje rodičov v Somtoday len cez inú službu (napr. Microsoft alebo Entree), "
            "ktorá potrebuje prehliadač. Zizi sa takto prihlásiť nevie; školu preskočí.")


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
        raise SomtodayError("Somtoday sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def _plain_name(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold().split())


def _somtoday(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return url.startswith("https://") and (host == "somtoday.nl" or host.endswith(".somtoday.nl"))


def find_school(text: str, opener=None) -> dict:
    """{"uuid", "naam", "plaats"} of the school named in *text* ("Name" or "Name, Place")."""
    wanted, _, place = (text or "").partition(",")
    wanted, place = _plain_name(wanted), _plain_name(place)
    if not wanted:
        raise SomtodayError("Napíšte názov školy, ako ho ukazuje Somtoday (prípadne s mestom: „Názov, Mesto“).")
    status, _, raw = _open(urllib.request.Request(ORGANISATIONS, headers={"Accept": "application/json"}), opener)
    answer = _json(raw)
    schools = [s for group in (answer if isinstance(answer, list) else [answer]) if isinstance(group, dict)
               for s in group.get("instellingen") or [] if isinstance(s, dict) and s.get("uuid")]
    if status >= 400 or not schools:
        raise SomtodayError("Zoznam škôl Somtoday sa nedá načítať; skúste to neskôr.")
    found = [s for s in schools if str(s["uuid"]).casefold() == wanted]
    found = found or [s for s in schools if _plain_name(s.get("naam")) == wanted] \
        or [s for s in schools if wanted in _plain_name(s.get("naam"))]
    if place:
        found = [s for s in found if place in _plain_name(s.get("plaats"))]
    if not found:
        raise SomtodayError("Takú školu Somtoday nepozná. Skúste názov tak, ako ho ukazuje aplikácia Somtoday.")
    if len(found) > 1:
        shown = ", ".join(f"{s.get('naam')} ({str(s.get('plaats') or '').title()})" for s in found[:5])
        raise SomtodayError(f"Tomu názvu zodpovedá viac škôl ({shown}{', …' if len(found) > 5 else ''}); "
                            "napíšte celý názov a mesto: „Názov, Mesto“.")
    return found[0]


class _Form:
    _FORM_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.S | re.I)
    _INPUT_RE = re.compile(r"<input\b([^>]*)>", re.I)
    _ATTR_RE = re.compile(r'([\w:.-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')

    def __init__(self, action: str, fields: list[tuple[str, str, str]]):
        self.action, self.fields = action, fields   # (name, type, value)

    @classmethod
    def all(cls, url: str, page: str) -> list[_Form]:
        out = []
        for attributes, body in cls._FORM_RE.findall(page):
            form = cls._attrs(attributes)
            fields = [(f.get("name", ""), f.get("type", "text").lower(), f.get("value", ""))
                      for f in map(cls._attrs, cls._INPUT_RE.findall(body)) if f.get("name")]
            out.append(cls(urllib.parse.urljoin(url, form.get("action") or url), fields))
        return out

    @classmethod
    def _attrs(cls, text: str) -> dict:
        return {k.lower(): html.unescape(a or b) for k, a, b in cls._ATTR_RE.findall(text)}

    def named(self, part: str) -> str:
        return next((n for n, _, _ in self.fields if part in n), "")

    def body(self, filled: dict) -> bytes:
        values = [(n, v) for n, kind, v in self.fields if kind == "hidden" and n not in filled]
        return urllib.parse.urlencode(values + list(filled.items())).encode()


class Session:
    """One signed-in parent login at one school; *opener* is replaced in tests. The newest refresh
    token is in self.device: keep it, the one before may not work any more."""

    def __init__(self, tenant: str, username: str, password: str, device: str = "", opener=None):
        self.tenant, self.opener, self.access, self.refresh, self.api = tenant, opener, "", "", ""
        self._cookies: dict[str, str] = {}
        kept = _json(device.encode()) if device else {}
        if not (kept.get("refresh") and self._tokens({"grant_type": "refresh_token", "refresh_token": kept["refresh"],
                                                      "client_id": CLIENT_ID})):
            self._sign_in(username, password)

    @property
    def device(self) -> str:
        return json.dumps({"refresh": self.refresh}) if self.refresh else ""

    def _tokens(self, form: dict) -> bool:
        status, _, raw = _open(urllib.request.Request(LOGIN + "/oauth2/token", data=urllib.parse.urlencode(form).encode(),
                                                      headers={"Content-Type": "application/x-www-form-urlencoded",
                                                               "Accept": "application/json"}, method="POST"), self.opener)
        if status >= 500:
            raise SomtodayError(f"Somtoday odpovedal chybou {status}; skúsi sa to znova neskôr.")
        answer = _json(raw)
        if status >= 400 or not isinstance(answer, dict) or not answer.get("access_token"):
            return False
        api = str(answer.get("somtoday_api_url") or "https://api.somtoday.nl").rstrip("/")
        if not _somtoday(api):
            raise SomtodayError("Somtoday poslal nečakanú adresu; prihlásenie sa zastavilo.")
        self.access, self.api = answer["access_token"], api
        self.refresh = answer.get("refresh_token") or ""
        return True

    def _step(self, method: str, url: str, body: bytes | None = None):
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        if body is not None:
            headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": LOGIN})
        status, answer, raw = _open(urllib.request.Request(url, data=body, headers=headers, method=method), self.opener)
        for line in (answer.get_all("Set-Cookie") or []) if answer else []:
            name, _, rest = line.partition("=")
            self._cookies[name.strip()] = rest.split(";", 1)[0]
        moved = answer.get("Location") if answer and 300 <= status < 400 else ""
        return status, urllib.parse.urljoin(url, moved) if moved else "", raw

    def _walk(self, method: str, url: str, body: bytes | None = None) -> tuple[str, str]:
        """Follow Somtoday's own redirects: ("code", the app's code) or ("page", its HTML) with self.page_url."""
        for _ in range(MAX_STEPS):
            status, moved, raw = self._step(method, url, body)
            method, body = "GET", None
            if not moved:
                self.page_url = url
                return "page", raw.decode("utf-8", "replace") if status == 200 else ""
            if moved.startswith(REDIRECT):
                return "code", (urllib.parse.parse_qs(urllib.parse.urlsplit(moved).query).get("code") or [""])[0]
            if not moved.startswith(LOGIN + "/"):
                raise SomtodayError(SSO_ONLY)   # sent to the school's own sign-in service
            url = moved
        raise SomtodayError("Prihlásenie do Somtoday sa zacyklilo; napojenie treba opraviť.")

    def _sign_in(self, username: str, password: str) -> None:
        verifier = "".join(random_secrets.choice("abcdefghijklmnopqrstuvwxyz123456789") for _ in range(128))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        what, found = self._walk("GET", LOGIN + "/oauth2/authorize?" + urllib.parse.urlencode({
            "redirect_uri": REDIRECT, "client_id": CLIENT_ID, "state": random_secrets.token_hex(4),
            "response_type": "code", "scope": "openid", "tenant_uuid": self.tenant, "session": "no_session",
            "code_challenge": challenge, "code_challenge_method": "S256"}))
        sent_name = sent_password = False
        for _ in range(3):   # the user name page, then the password page (or both on one page)
            if what == "code":
                break
            if not found:
                raise SomtodayError("Prihlasovacia stránka Somtoday odpovedala nečakane; skúste to neskôr.")
            form = next((f for f in _Form.all(self.page_url, found)
                         if f.named("usernameField") or f.named("passwordField")), None)
            if form is None and not sent_password:
                raise SomtodayError(SSO_ONLY)   # no Somtoday password for this school's parents
            if form is None or sent_password or (sent_name and not form.named("passwordField")):
                raise SomtodayError("Somtoday neprijal meno alebo heslo.")
            filled = {}
            if form.named("usernameField"):
                filled[form.named("usernameField")], sent_name = username, True
            if form.named("passwordField"):
                filled[form.named("passwordField")], sent_password = password, True
            filled[next((n for n, kind, _ in form.fields if kind == "submit"), "loginLink")] = "x"
            what, found = self._walk("POST", form.action, form.body(filled))
        if what != "code" or not found:
            raise SomtodayError("Somtoday neprijal meno alebo heslo.")
        if not self._tokens({"grant_type": "authorization_code", "session": "no_session", "scope": "openid",
                             "client_id": CLIENT_ID, "tenant_uuid": self.tenant, "code": found,
                             "code_verifier": verifier}):
            raise SomtodayError("Somtoday nevydal prístup; skúste to neskôr.")

    def get(self, path: str, params: list | None = None, first: int | None = None):
        headers = {"Authorization": f"Bearer {self.access}", "Accept": "application/json"}
        if first is not None:
            headers["Range"] = f"items={first}-{first + 99}"
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, _, raw = _open(urllib.request.Request(f"{self.api}/rest/v1/{path}{query}", headers=headers), self.opener)
        if status >= 400:
            raise SomtodayError(f"Somtoday odpovedal chybou {status}.")
        return _json(raw)

    def download(self, url: str) -> bytes:
        if not url.startswith("https://"):
            raise SomtodayError("Príloha nemá bezpečnú adresu.")
        headers = {"Authorization": f"Bearer {self.access}"} if _somtoday(url) else {}
        status, _, raw = _open(urllib.request.Request(url, headers=headers), self.opener)
        if status >= 400:
            raise SomtodayError(f"Príloha zo Somtoday sa nedá stiahnuť ({status}).")
        return raw


def _id(item: dict) -> str:
    for link in item.get("links") or []:
        if isinstance(link, dict) and link.get("id") is not None:
            return str(link["id"])
    return ""


def _items(answer) -> list[dict]:
    found = answer.get("items") if isinstance(answer, dict) else answer
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _name(person: dict) -> str:
    return " ".join(str(person.get(k) or "").strip() for k in ("roepnaam", "voorvoegsel", "achternaam") if person.get(k))


def _students(session: Session) -> list[dict]:
    return [{"id": _id(s), "name": _name(s)} for s in _items(session.get("leerlingen")) if _id(s)]


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, url: str, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    """Try the login first; keep it only when it works. *url* is the school's name."""
    username = (username or "").strip()
    if not username or not password:
        raise SomtodayError("Chýba meno alebo heslo do Somtoday.")
    try:
        school_accounts.check_child(conn, member_id)
        found = find_school(url, opener)
        session = Session(str(found["uuid"]), username, password, opener=opener)
        student = school_accounts.pick_student(conn, member_id, _students(session))
    except school_accounts.AccountError as exc:
        raise SomtodayError(str(exc)) from exc
    group = ""
    try:
        details = session.get(f"leerlingen/{student['id']}/schoolgegevens")
        group = str(details.get("leerjaar") or "") if isinstance(details, dict) else ""
    except SomtodayError:
        pass
    return school_accounts.add(conn, SYSTEM, {
        "url": str(found["uuid"]), "tenant": str(found["uuid"]), "username": username, "member_id": int(member_id),
        "student": student["id"], "school": str(found.get("naam") or ""), "class": group},
        password, secrets, device=session.device or None)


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


def _for_child(item: dict, student: str) -> bool:
    """False only when the item names its pupils and this child is not among them."""
    pupil = item.get("leerling")
    if isinstance(pupil, dict) and _id(pupil):
        return _id(pupil) == student
    listed = (item.get("additionalObjects") or {}).get("leerlingen")
    ids = [_id(p) for p in _items(listed)] if listed else []
    return not ids or student in ids


def _read(session: Session, path: str, params: list | None = None, first: int | None = None) -> list[dict]:
    try:
        return _items(session.get(path, params, first))
    except SomtodayError as exc:
        log.info("Somtoday %s not read: %s", path, exc)
        return []


def items(session: Session, student: str, child: str, today: date) -> list[dict]:
    out = []
    since, until = today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)
    for page in range(GRADE_PAGES):
        found = _read(session, f"resultaten/huidigVoorLeerling/{student}", first=page * 100)
        for grade in found:
            mark = str(grade.get("geldendResultaat") or grade.get("resultaat") or "").strip()
            if not mark or grade.get("type") not in ("Toetskolom", "DeeltoetsKolom", "Werkstukcijferkolom", None):
                continue
            subject = str((grade.get("vak") or {}).get("naam") or "").strip()
            about = _plain(grade.get("omschrijving"))
            weight = grade.get("weging") or grade.get("examenWeging")
            about += (f", weging {weight}" if about else f"weging {weight}") if weight else ""
            out.append({"event_id": f"grade:{_id(grade)}", "kind": "grade", "ts": _ts(grade.get("datumInvoer"), today),
                        "due": None, "author": "", "recipient": f"{child} · {subject}",
                        "text": f"Známka - {subject}: {mark}" + (f" ({about})" if about else "")})
        if len(found) < 100:
            break
    for path in ("studiewijzeritemafspraaktoekenningen", "studiewijzeritemdagtoekenningen"):
        for task in _read(session, path, [("begintNaOfOp", since.isoformat()), ("additional", "leerlingen"),
                                          ("geenDifferentiatieOfGedifferentieerdVoorLeerling", student)]):
            if not _for_child(task, student):
                continue
            what = task.get("studiewijzerItem") or {}
            text = " – ".join(p for p in (_plain(what.get("onderwerp")), _plain(what.get("omschrijving"))) if p)
            subject = str((((task.get("lesgroep") or (task.get("additionalObjects") or {}).get("lesgroep") or {})
                            .get("vak")) or {}).get("naam") or "").strip()
            due = _day(task.get("datumTijd") or (task.get("afspraak") or {}).get("beginDatumTijd"))
            if not text or (due and due > until.isoformat()):
                continue
            kind = "test" if str(what.get("huiswerkType") or "").upper() in _TEST_TYPES else "homework"
            out.append({"event_id": f"task:{_id(task)}", "kind": kind, "ts": _ts(task.get("datumTijd"), today),
                        "due": due, "author": "", "recipient": f"{child} · {subject}" if subject else child,
                        "text": f"{subject}: {text}" if subject else text})
    for meeting in _read(session, "afspraken", [("begindatum", today.isoformat()), ("einddatum", until.isoformat()),
                                                 ("additional", "vak"), ("additional", "leerlingen")]):
        kind_name = str((meeting.get("afspraakType") or {}).get("naam") or (meeting.get("afspraakType") or {})
                        .get("omschrijving") or "")
        if kind_name.casefold().startswith("les") or not _for_child(meeting, student):
            continue   # ordinary lessons belong to the timetable, not the news
        title = _plain(meeting.get("titel")) or kind_name
        details = _plain(meeting.get("omschrijving"))
        place = _plain(meeting.get("locatie"))
        text = f"Udalosť: {title}" + (f": {details}" if details else "") + (f" ({place})" if place else "")
        out.append({"event_id": f"appointment:{_id(meeting)}", "kind": "test" if "toets" in kind_name.lower() else "event",
                    "ts": _ts(meeting.get("beginDatumTijd"), today), "due": _day(meeting.get("beginDatumTijd")),
                    "author": "", "recipient": child, "text": text})
    for absence in _read(session, "absentiemeldingen", [("begindatumtijd", since.isoformat()),
                                                          ("einddatumtijd", until.isoformat())]):
        if not _for_child(absence, student):
            continue
        reason = absence.get("absentieReden") or {}
        what = _plain(reason.get("omschrijving") or reason.get("absentieSoort")) or "Absent"
        allowed = "geoorloofd" if reason.get("geoorloofd") else "ongeoorloofd" if reason.get("geoorloofd") is False else ""
        out.append({"event_id": f"absence:{_id(absence)}", "kind": "message",
                    "ts": _ts(absence.get("beginDatumTijd"), today), "due": None, "author": "", "recipient": child,
                    "text": f"Absencia: {what}" + (f" ({allowed})" if allowed else "")})
    for conversation in _read(session, "boodschappen/conversaties", [("additional", "verzenderCorrespondent")]):
        for message in [m for m in conversation.get("boodschappen") or [] if isinstance(m, dict)]:
            title, body = _plain(message.get("onderwerp")), _plain(message.get("inhoud"))
            sender = ((message.get("additionalObjects") or {}).get("verzenderCorrespondent") or {}).get("naam") or ""
            files = [(r.get("sslUrl") or r.get("fileUrl"), r.get("fileName") or "bijlage")
                     for b in message.get("bijlages") or [] if isinstance(b, dict)
                     for r in b.get("assemblyResults") or [] if isinstance(r, dict) and (r.get("sslUrl") or r.get("fileUrl"))]
            out.append({"event_id": f"message:{_id(message)}", "kind": "message",
                        "ts": _ts(message.get("verzendDatum"), today), "due": None, "author": str(sender),
                        "recipient": child, "text": f"{title}: {body}" if title and body else title or body,
                        "attachments": files})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> tuple[int, int]:
    """(new items, new attachments) of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise SomtodayError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["tenant"], account["username"], password,
                      device=school_accounts.device(SYSTEM, account, secrets), opener=opener)
    school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
    found = items(session, account["student"], child["name"], today or date.today())
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], account.get("class"))
    new = school.store(conn, sid, found)
    from zizi_edupage import attachments
    files = sum(attachments.keep(conn, sid, i["event_id"], i["attachments"], session.download, (SomtodayError,))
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
            except SomtodayError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
