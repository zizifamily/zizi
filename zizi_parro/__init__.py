"""Parro (Dutch primary schools) for Zizi: a parent's login per child, read only.

The same calls as Parro's web app, as the community describes them (chris-swift-dev/parro-api-client,
MIT; re-implemented here, not copied): the parent signs in on ParnasSys' login page (OAuth with
PKCE), and the web app's interface at rest-v2.parro.com gives the children, their groups, the
groups' announcements and calendar items. Chats and photos are left alone.

ParnasSys locks an account after a few wrong passwords, and a sign-in lasts at most about 8 hours.
So the newest refresh token is kept next to the password, and the password is sent at most once in
a sync, only when the sign-in has ended. When it is refused (or the answer is unclear), Zizi stops
signing in with that login and tells the parent: syncing waits until the parent adds the account
again in Settings. A password is never retried on its own.

Only lists are read: nothing is marked as read (Parro shows teachers who read what), nothing is
sent. Attachments of announcements and calendar items are downloaded, photos and videos are not.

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
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "parro"
STATUS = "parro.last_sync"
TIMEOUT = 30
LOGIN = "https://inloggen.parnassys.net/idp/oauth2"
API = "https://rest-v2.parro.com/rest/v2"
CLIENT_ID = "MQygAaSBUcAgPU2WInKt"     # Parro's web app's public id
REDIRECT = "https://talk.parro.com/oauth2"
SCOPE = "openid offline_access"
MEDIA = "application/vnd.topicus.geon+json;version=224"
APP_VERSION = "web:2.27.0"
ANNOUNCEMENTS = "event.RAnnouncementEventPrimer"
CALENDAR = "event.RCalendarItemEventPrimer"
NETHERLANDS = ZoneInfo("Europe/Amsterdam")
MAX_STEPS = 10
PER_GROUP = 30

log = logging.getLogger("zizi_parro")


class ParroError(Exception):
    """Something the parent should read."""


class PasswordRefused(ParroError):
    """The password went out and no sign-in came back: Zizi must not send it again on its own."""


SetupError = ParroError   # what Settings shows the parent

HALTED = ("Parro neprijal uložené heslo (alebo neodpovedal), a keďže ParnasSys po niekoľkých chybných pokusoch "
          "účet zamkne, Zizi sa ďalej neprihlasuje. Skontrolujte heslo v Parre a pridajte účet v Nastaveniach znova.")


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
        raise ParroError("Parro sa nedá zastihnúť.") from exc


def _json(raw: bytes):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


class _Forms(HTMLParser):
    """Every <form>: its action and the names of its fields."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[tuple[str, set[str]]] = []
        self._inside = False

    def handle_starttag(self, tag, attrs):
        found = dict(attrs)
        if tag == "form":
            self.forms.append((found.get("action") or "", set()))
            self._inside = True
        elif tag == "input" and self._inside and found.get("name"):
            self.forms[-1][1].add(found["name"])

    def handle_endtag(self, tag):
        if tag == "form":
            self._inside = False   # later fields belong to no form


def login_form(page: str, page_url: str) -> str:
    """Where ParnasSys' login form sends the e-mail and password; nothing is sent when it is not found."""
    parser = _Forms()
    parser.feed(page)
    found = [action for action, names in parser.forms if {"emailadres", "wachtwoord"} <= names and action]
    found.sort(key=lambda action: "signInForm" not in action)
    if not found:
        raise ParroError("Prihlasovacia stránka Parra sa zmenila (alebo chce krok navyše); heslo sa neodoslalo.")
    return urllib.parse.urljoin(page_url, found[0])


def _id(item) -> str:
    """A geon object's id: the id of its own ("self") link, else a plain id."""
    if not isinstance(item, dict):
        return ""
    for link in item.get("links") or []:
        if isinstance(link, dict) and link.get("rel") == "self" and link.get("id") is not None:
            return str(link["id"])
    return str(item["id"]) if isinstance(item.get("id"), int) else ""


def _name(person) -> str:
    return " ".join(str(person.get(k)).strip() for k in ("firstname", "surname")
                    if isinstance(person, dict) and person.get(k))


class Session:
    """One signed-in login; *opener* is replaced in tests. The newest refresh token is in
    self.device; a refused password leaves device with "halted", and nothing is sent after it."""

    def __init__(self, username: str, password: str, device: str = "", opener=None, may_sign_in: bool = True):
        self.opener, self.access, self.refresh, self.halted, self.signed_in = opener, "", "", False, False
        self._cookies: dict[str, str] = {}
        self._role = ""
        kept = _json(device.encode()) if device else {}
        if kept.get("halted"):
            self.halted = True
            raise PasswordRefused(HALTED)
        if kept.get("refresh") and self._tokens({"grant_type": "refresh_token", "client_id": CLIENT_ID,
                                                 "refresh_token": kept["refresh"]}):
            return
        if not may_sign_in:
            raise ParroError("Prihlásenie do Parra skončilo a v tejto synchronizácii sa heslo už posielalo.")
        self._sign_in(username, password)

    @property
    def device(self) -> str:
        if self.halted:
            return json.dumps({"halted": True})
        return json.dumps({"refresh": self.refresh}) if self.refresh else ""

    def _tokens(self, params: dict) -> bool:
        # The web app sends the code and refresh grants in the address, with an empty body.
        status, _, raw = _open(urllib.request.Request(LOGIN + "/token?" + urllib.parse.urlencode(params), data=b"",
                                                      headers={"Content-Type": "application/x-www-form-urlencoded",
                                                               "Accept": "*/*"}, method="POST"), self.opener)
        if status >= 500:
            raise ParroError(f"Parro odpovedal chybou {status}; skúsi sa to znova neskôr.")
        answer = _json(raw)
        if status >= 400 or not isinstance(answer, dict) or not answer.get("access_token"):
            return False
        self.access, self.refresh = answer["access_token"], answer.get("refresh_token") or self.refresh
        return True

    def _page(self, method: str, url: str, form: dict | None = None):
        headers = {"Accept": "text/html", "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        status, answer, raw = _open(urllib.request.Request(url, data=data, headers=headers, method=method), self.opener)
        for line in (answer.get_all("Set-Cookie") or []) if answer else []:
            name, _, rest = line.partition("=")
            self._cookies[name.strip()] = rest.split(";", 1)[0]
        moved = answer.get("Location") if answer and 300 <= status < 400 else ""
        return status, urllib.parse.urljoin(url, moved) if moved else "", raw

    def _sign_in(self, username: str, password: str) -> None:
        verifier = base64.urlsafe_b64encode(random_secrets.token_bytes(48)).rstrip(b"=").decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = random_secrets.token_urlsafe(24)
        url = LOGIN + "/authorize?" + urllib.parse.urlencode({
            "client_id": CLIENT_ID, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPE,
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
        for _ in range(MAX_STEPS):
            status, moved, page = self._page("GET", url)
            if not moved:
                break
            if not moved.startswith("https://inloggen.parnassys.net/"):
                raise ParroError("Táto škola prihlasuje do Parra cez inú službu; to sa bez prehliadača nedá.")
            url = moved
        else:
            raise ParroError("Prihlásenie do Parra sa zacyklilo; heslo sa neodoslalo.")
        if status != 200:
            raise ParroError(f"Prihlasovacia stránka Parra sa nenačítala ({status}); heslo sa neodoslalo.")
        action = login_form(page.decode("utf-8", "replace"), url)
        self.signed_in = True   # from here on the password has left: whatever comes back counts
        try:
            status, landed, _ = self._page("POST", action, {"aanmelden": "x", "emailadres": username, "wachtwoord": password})
        except ParroError:
            self.halted = True
            raise PasswordRefused(HALTED) from None
        given = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(landed).query)) if landed.startswith(REDIRECT) else {}
        if not given.get("code"):
            self.halted = True
            raise PasswordRefused("Parro neprijal e-mail alebo heslo. Zizi to znova neskúša, aby sa účet nezamkol.")
        if given.get("state") != state:
            raise ParroError("Parro vrátil prihlásenie, ktoré nepatrí k tejto žiadosti; skúste to znova.")
        if not self._tokens({"grant_type": "authorization_code", "client_id": CLIENT_ID, "code": given["code"],
                             "code_verifier": verifier, "redirect_uri": REDIRECT}):
            raise ParroError("Parro nevydal prístup; skúste to neskôr.")

    def get(self, path: str, params: dict | None = None, count: int | None = None):
        headers = {"Authorization": f"Bearer {self.access}", "Accept": MEDIA, "Content-Type": MEDIA,
                   "parro-app-version": APP_VERSION}
        if path != "/account/me":
            headers["parro-authorization-role"] = self.role()
        if count:
            headers["Range"] = f"items=0-{count - 1}"
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, _, raw = _open(urllib.request.Request(API + path + query, headers=headers), self.opener)
        if status >= 400:
            raise ParroError(f"Parro odpovedal chybou {status}.")
        return _json(raw)

    def role(self) -> str:
        """"GUARDIAN:<id>": the parent's identity, which every call but this one names."""
        if not self._role:
            me = self.get("/account/me")
            identity = (me.get("identity") or {}) if isinstance(me, dict) else {}
            kind = str(me.get("accountType") or identity.get("role") or "GUARDIAN").upper()
            found = next((_id(i) for i in identity.get("guardians") or [] if _id(i)), "")
            if not found:
                raise ParroError("Toto prihlásenie do Parra nie je rodičovské.")
            self._role = f"{kind}:{found}"
        return self._role

    def download(self, where: str) -> bytes:
        """An attachment: the files are on Parro's file storage and need no sign-in, so none is sent."""
        if not where.startswith("https://"):
            raise ParroError("Príloha nemá bezpečnú adresu.")
        headers = {"Accept": "*/*"}
        if where.startswith(API.rsplit("/rest/", 1)[0] + "/"):
            headers.update({"Authorization": f"Bearer {self.access}", "parro-app-version": APP_VERSION,
                            "parro-authorization-role": self.role()})
        status, _, raw = _open(urllib.request.Request(where, headers=headers), self.opener)
        if status >= 400:
            raise ParroError(f"Príloha z Parra sa nedá stiahnuť ({status}).")
        return raw


def _items(answer) -> list[dict]:
    found = answer.get("items") if isinstance(answer, dict) else answer
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _students(session: Session) -> list[dict]:
    return [{"id": _id(c), "name": _name(c), "first": str(c.get("firstname") or "")}
            for c in _items(session.get("/child", count=20)) if _id(c) and not c.get("archived")]


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        opener=None) -> dict:
    """Try the login first (once: a refused password is not tried again); keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise ParroError("Chýba e-mail alebo heslo do Parra.")
    try:
        school_accounts.check_child(conn, member_id)
        session = Session(username, password, opener=opener)
        student = school_accounts.pick_student(conn, member_id, _students(session))
    except school_accounts.AccountError as exc:
        raise ParroError(str(exc)) from exc
    account = school_accounts.add(conn, SYSTEM, {
        "url": "", "username": username, "member_id": int(member_id), "student": student["id"],
        "first": student.get("first", ""), "school": "", "class": ""}, password, secrets, device=session.device or None)
    for other in accounts(conn):   # the same login for another child: the newest sign-in, and no longer halted
        if other["username"].casefold() == username.casefold() and other["id"] != account["id"]:
            school_accounts.put_device(SYSTEM, other, session.device or None, secrets)
    return account


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _ts(value, today: date) -> str:
    found = school_accounts.parse_time(value, NETHERLANDS)
    return found.strftime("%Y-%m-%dT%H:%M") if found else f"{today.isoformat()}T00:00"


def _day(value) -> str | None:
    found = school_accounts.parse_time(value, NETHERLANDS)
    return found.date().isoformat() if found else None


def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _files(*holders) -> list[tuple[str, str]]:
    """Documents attached to an announcement or a calendar item; photos and videos are left alone."""
    out = []
    for holder in holders:
        for attached in (holder.get("attachments") or []) if isinstance(holder, dict) else []:
            entries = [e for e in attached.get("entries") or [] if isinstance(e, dict)] if isinstance(attached, dict) else []
            entry = next((e for e in entries if e.get("type") == "SOURCE"), entries[0] if entries else {})
            kind = str(entry.get("contentType") or attached.get("contentType") or "").lower()
            if entry.get("url") and not kind.startswith(("image/", "video/")):
                name = entry.get("filename") or urllib.parse.unquote(urllib.parse.urlsplit(entry["url"]).path.rsplit("/", 1)[-1])
                out.append((str(entry["url"]), name or "príloha"))
    return out


def _groups(session: Session, first: str) -> list[dict]:
    """This school year's groups of the child (by the first name Parro shows in each group)."""
    groups = _items(session.get("/group", {"dtype": "identity.RHomeGroup"}, count=50))
    mine = [g for g in groups if any(str(a.get("firstname") or "").casefold() == first.casefold()
                                     for a in g.get("childAvatars") or [] if isinstance(a, dict))]
    return mine if first and mine else groups


def items(session: Session, first: str, child: str, today: date) -> list[dict]:
    out, seen = [], set()
    for group in _groups(session, first):
        group_id, group_name = _id(group), str(group.get("name") or "")
        if not group_id:
            continue
        for event in _items(session.get("/event", {"dtype": ANNOUNCEMENTS, "group": group_id}, count=PER_GROUP)):
            key = f"announcement:{_id(event)}"
            if key in seen:
                continue
            seen.add(key)
            title, body = _plain(event.get("title")), _plain(event.get("contents"))
            out.append({"event_id": key, "kind": "message", "ts": _ts(event.get("createdAt") or event.get("sortDate"), today),
                        "due": None, "author": _name(event.get("owner")) or group_name, "recipient": child,
                        "text": f"{title}: {body}" if title and body else title or body, "attachments": _files(event)})
        for event in _items(session.get("/event", {"dtype": CALENDAR, "group": group_id}, count=PER_GROUP)):
            entry = event.get("calendarItem") if isinstance(event.get("calendarItem"), dict) else {}
            key = f"calendar:{_id(entry) or _id(event)}"
            if key in seen:
                continue
            seen.add(key)
            title = _plain(entry.get("title") or event.get("title"))
            where = _plain(entry.get("location"))
            if entry.get("cancelled"):
                title += " (zrušené)"
            out.append({"event_id": key, "kind": "event", "ts": _ts(entry.get("startDate"), today),
                        "due": _day(entry.get("startDate")), "author": _name(event.get("owner")) or group_name,
                        "recipient": child, "text": f"Udalosť: {title}" + (f" ({where})" if where else "") if title else "",
                        "attachments": _files(event, entry)})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH, session: Session | None = None,
                 may_sign_in: bool = True) -> tuple[int, int]:
    """(new items, new attachments) of one account. A refused password leaves the account halted."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise ParroError("Dieťa tohto účtu už nie je v rodine.")
    if session is None:
        try:
            session = Session(account["username"], password, school_accounts.device(SYSTEM, account, secrets),
                              opener=opener, may_sign_in=may_sign_in)
        except PasswordRefused:
            school_accounts.put_device(SYSTEM, account, json.dumps({"halted": True}), secrets)
            raise
    school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
    found = items(session, account.get("first") or child["name"].split()[0], child["name"], today or date.today())
    sid = school_accounts.link(conn, SYSTEM, account, account["student"], account.get("class"))
    new = school.store(conn, sid, found)
    from zizi_edupage import attachments
    files = sum(attachments.keep(conn, sid, i["event_id"], i["attachments"], session.download, (ParroError,))
                for i in found if i.get("attachments"))
    return new, files


def sync(secrets=credentials.CREDENTIALS_PATH, opener=None) -> dict:
    """Each login signs in once for all its children; its password is sent at most once per sync."""
    from zizi_core import connect
    conn = connect()
    status = None
    try:
        found, new, files, problems = accounts(conn), 0, 0, []
        sessions: dict[str, Session | None] = {}   # per login; None: refused or failed in this sync
        for account in found:
            login = account["username"].casefold()
            try:
                if login in sessions and sessions[login] is None:
                    raise ParroError("vynechané, prihlásenie tohto účtu v tejto synchronizácii zlyhalo.")
                if login not in sessions:
                    sessions[login] = None
                    sessions[login] = Session(account["username"], school_accounts.password(SYSTEM, account, secrets),
                                              school_accounts.device(SYSTEM, account, secrets), opener=opener)
                n, f = sync_account(conn, account, "", secrets=secrets, session=sessions[login])
                new, files = new + n, files + f
            except PasswordRefused as exc:
                for other in found:
                    if other["username"].casefold() == login:
                        school_accounts.put_device(SYSTEM, other, json.dumps({"halted": True}), secrets)
                problems.append(f"{account['username']}: {exc}")
            except ParroError as exc:
                problems.append(f"{account['username']}: {exc}")
        for account in found:   # the same login's children keep the newest sign-in
            session = sessions.get(account["username"].casefold())
            if session is not None:
                school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov, "
                  f"{files} nových príloh" + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "attachments": files, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
