"""Roble / Raíces (schools of the Comunidad de Madrid, Spain) for Zizi: a parent's login per child,
read only.

Roble is the families' side of Raíces at raices.madrid.org: web pages, not an app interface.
Zizi signs in the way the web page does and reads the same pages a parent sees, as the community
describes them (Troskiev83/roble-notas, MIT; re-implemented here, not copied). When Raíces asks
for a second code, the parent types it once in Settings and Zizi keeps the signed-in session;
Raíces has no "remember this device", so when it ends the session, the code is needed again.
Graded activities (with announced exams), official marks and teachers' observations come into
the same school tables as EduPage.

Only pages are read: nothing is sent to the school. No sign-out is known.

Not yet tried with a real account: the pages follow the community's code (beta).
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import string
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "roble"
STATUS = "roble.last_sync"
SECOND_CODE = True            # Settings may ask the parent for a code once
TIMEOUT = 30
BASE = "https://raices.madrid.org"
JSP = BASE + "/raiz_app/jsp/"
BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
SPAIN = ZoneInfo("Europe/Madrid")
# The web page's own scrambling of the password before it is sent (its cifrado.js, a public RSA
# number pair without padding): the server expects it this way.
RAICES_RSA_N = 356056806984207294102423357623243547284021
RAICES_RSA_E = 3584956249
# Page codes of the pages read; the menu's PaginaCodigos.jsp gives the current ones.
PAGES = {"RegActEva": "1PSM1h2hO44AJFOiDa46-g", "RegNotCurAct": "t3kD8dgawPhSZ6GJIVyBsw",
         "RegObsComAlu": "4cKlCpg0LK3a0EpqLslJRQ"}
NO_DATA = "NO EXISTEN DATOS"
_TEST_RE = re.compile(r"examen|prueba|control\b|test\b", re.I)

log = logging.getLogger("zizi_roble")


class RobleError(Exception):
    """Something the parent should read."""


SetupError = RobleError   # what Settings shows the parent


def encrypt(password: str) -> str:
    """The password as the Raíces page sends it: its character codes as one number, RSA-raised."""
    number = int("".join(str(ord(c)) for c in password) or "0")
    return str(pow(number, RAICES_RSA_E, RAICES_RSA_N))


def _random(digits: int) -> str:
    return "".join(random.choice(string.digits) for _ in range(digits))


def _letters() -> str:
    return "".join(random.choice(string.ascii_uppercase) for _ in range(18))


def _xml(text: str, tag: str) -> str:
    found = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
    return found.group(1).strip() if found else ""


# ---------- a small HTML reader ----------

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class Node:
    def __init__(self, tag: str, attrs: dict, parent: "Node | None" = None):
        self.tag, self.attrs, self.parent, self.children = tag, attrs, parent, []

    def iter(self, tag: str | None = None):
        for child in self.children:
            if isinstance(child, Node):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.iter(tag)

    def text(self) -> str:
        parts = [c if isinstance(c, str) else c.text() for c in self.children]
        return " ".join(" ".join(parts).split())

    def has_class(self, name: str) -> bool:
        return name in (self.attrs.get("class") or "").split()


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.here = Node("#root", {})

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.here)
        self.here.children.append(node)
        if tag not in _VOID:
            self.here = node

    def handle_endtag(self, tag):
        node = self.here
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:   # a stray end tag is ignored
            self.here = node.parent

    def handle_data(self, data):
        self.here.children.append(data)


def parse(page: str) -> Node:
    builder = _Builder()
    builder.feed(page)
    builder.close()
    return builder.root


def _rows(table: Node) -> list[list[str]]:
    """The table's own rows (not those of tables inside it), as cell texts."""
    out = []
    for row in table.iter("tr"):
        owner = row.parent
        while owner is not None and owner.tag != "table":
            owner = owner.parent
        if owner is table:
            out.append([c.text() for c in row.children if isinstance(c, Node) and c.tag in ("td", "th")])
    return out


def _tables(page: Node, *words: str) -> list[tuple[list[str], list[list[str]]]]:
    """(header, data rows) of the innermost tables whose header cells mention all *words*."""
    found = []
    for table in page.iter("table"):
        if any(True for _ in table.iter("table")):
            continue
        rows = _rows(table)
        head = next((r for r, tr in zip(rows, table.iter("tr")) if any(
            isinstance(c, Node) and c.tag == "th" for c in tr.children)), None) if rows else None
        if head is None:
            continue
        joined = " ".join(head).lower()
        if all(w in joined for w in words):
            found.append((head, [r for r in rows if r is not head and r != head]))
    return found


# ---------- signing in ----------

class _CodeAsked(Exception):
    def __init__(self, message_id: str, text: str, cookies: dict):
        super().__init__("code")
        self.message_id, self.text, self.cookies = message_id, text, cookies


def _open(request: urllib.request.Request, opener=None):
    opener = opener or urllib.request.build_opener(_KeepRedirect).open
    try:
        with opener(request, timeout=TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        try:
            if exc.code in (301, 302, 303, 307, 308):
                return exc.code, exc.headers, b""
            raise RobleError(f"Raíces odpovedal chybou {exc.code}.") from exc
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RobleError("Raíces sa nedá zastihnúť.") from exc


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by hand, so that every cookie on the way is kept."""

    def redirect_request(self, *args, **kwargs):
        return None


class Session:
    """One signed-in account; *opener* is replaced in tests.

    *kept* is a session kept from an earlier sign-in (JSON cookies); it is tried first. *pending*
    and *code* finish a sign-in that asked for a code. self.kept is what to keep afterwards ("" when
    Raíces asks for no code: then a fresh sign-in each time is fine)."""

    def __init__(self, username: str, password: str, kept: str = "", pending: dict | None = None,
                 code: str = "", opener=None):
        self.opener, self._cookies, self.pages, self.kept = opener, {}, dict(PAGES), ""
        if pending:
            self._cookies = dict(pending["cookies"])
            answer = self._call("POST", BASE + "/secretariavirtual/2FA/confirmarCodigo",
                                {"codigo": code, "idMensaje": pending["message_id"]})
            if _xml(answer, "correcto") != "SI":
                raise RobleError("Raíces neprijal kód. Skontrolujte ho a skúste znova.")
            self._profile()
            self.kept = json.dumps(self._cookies)
            return
        if kept:
            self._cookies = json.loads(kept)
            try:
                if self.students():
                    self._codes()
                    self.kept = json.dumps(self._cookies)
                    return
            except RobleError:
                pass
            self._cookies = {}
        double = re.search(r"doubleFactor\s*=\s*true", self._call("GET", JSP + "ComprobarMantenimiento.jsp"))
        self._call("POST", JSP + "ComprobarSeguridad.jsp", {})
        answer = self._call("POST", JSP + "ComprobarUsuarioExt.jsp", {
            "N_V_": "NV_" + _random(4), "rndval": _random(9), "NAV_WEB_NOMBRE": "Netscape", "NAV_WEB_VERSION": "5",
            "RESOLUCION": "1024", "CLAVECIFRADA": encrypt(password), "USUARIO": username, "C_INTERFAZ": "SENECA"})
        if _xml(answer, "correcto") != "SI":
            why = _xml(answer, "mensaje")
            raise RobleError("Raíces neprijal meno alebo heslo." + (f" ({why})" if why else ""))
        chain = _xml(answer, "cadena")
        if double and chain:
            asked = self._call("POST", BASE + "/secretariavirtual/2FA/obtenerCodigo", {"datos": chain})
            if _xml(asked, "correcto") != "SI":
                raise RobleError("Raíces nevedel poslať kód; skúste to neskôr.")
            raise _CodeAsked(_xml(asked, "mensaje"), _xml(asked, "texto"), dict(self._cookies))
        self._profile()

    def _call(self, method: str, url: str, form: dict | None = None, params: dict | None = None) -> str:
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        for _ in range(6):
            headers = {"User-Agent": BROWSER, "Accept-Language": "es-ES,es;q=0.9"}
            if data is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            if self._cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
            status, answer, raw = _open(urllib.request.Request(url, data=data, headers=headers, method=method),
                                        self.opener)
            for cookie in (answer.get_all("Set-Cookie") or []) if answer else []:
                name, _, rest = cookie.partition("=")
                self._cookies[name.strip()] = rest.split(";", 1)[0]
            if status not in (301, 302, 303, 307, 308):
                break
            url, method, data = urllib.parse.urljoin(url, answer.get("Location") or ""), "GET", None
            if urllib.parse.urlsplit(url).hostname not in ("raices.madrid.org",):
                raise RobleError("Raíces presmeroval prihlásenie inam; napojenie treba opraviť.")
        charset = answer.get_content_charset() if answer and hasattr(answer, "get_content_charset") else None
        return raw.decode(charset or "iso-8859-1", errors="replace")

    def _profile(self) -> None:
        """Into the parent's profile, as the page does after the password."""
        page = parse(self._call("POST", JSP + "Acceso.jsp", {}, {"rndval": _random(8)}))
        form = next(page.iter("form"), None)
        if form is None:
            raise RobleError("Prihlasovacia stránka Raíces sa zmenila; napojenie treba opraviť.")
        fields = {i.attrs["name"]: i.attrs.get("value", "") for i in form.iter("input") if i.attrs.get("name")}
        profiles = next((s for s in form.iter("select") if s.attrs.get("name") == "CPERFILES"), None)
        first = next(profiles.iter("option"), None) if profiles is not None else None
        if first is not None:
            fields["CPERFILES"] = first.attrs.get("value", "")
        elif "PERTUTLEGAL" in fields:
            fields["CPERFILES"] = fields["PERTUTLEGAL"]
        self._call("POST", JSP + "PuestosOrigenPerfil.jsp", fields, {"ALEATORIO": _letters()})
        self._codes()
        self._call("GET", JSP + "PagMenu.jsp")

    def _codes(self) -> None:
        """The current codes of the menu's pages (the built-in ones are a fallback)."""
        codes = self._call("GET", JSP + "PaginaCodigos.jsp", params={"ALEATORIO": _letters()})
        self.pages.update(dict(re.findall(r"var\s+c_(\w+)\s*=\s*'([^']*)'", codes)))

    def students(self) -> list[dict]:
        page = parse(self._call("GET", JSP + "pasen/menuSeleccionAlumno.jsp", params={"ALEATORIO": _letters()}))
        out = []
        for row in page.iter("div"):
            if not row.has_class("filaCambioAlumno"):
                continue
            click = row.attrs.get("onclick") or ""
            pupil, enrolment = re.search(r"X_ALUMNO=(\d+)", click), re.search(r"X_MATRICULA=(\d+)", click)
            if not (pupil and enrolment):
                continue
            box = next((d for d in row.iter("div") if d.has_class("filaCambioAlumno-texto")), row)
            spans = [s.text() for s in box.iter("span")] + ["", "", ""]
            out.append({"id": f"{pupil.group(1)}:{enrolment.group(1)}", "name": spans[0], "class": spans[1],
                        "school": spans[2]})
        return out

    def choose(self, student: str) -> None:
        pupil, _, enrolment = student.partition(":")
        self._call("GET", JSP + "pasen/cambiaAlumnoYMatricula.jsp",
                   params={"ALEATORIO": _letters(), "X_ALUMNO": pupil, "X_MATRICULA": enrolment})
        self._call("GET", JSP + "CEC.jsp", params={"ALEATORIO": _letters()})

    def page(self, name: str) -> Node | None:
        """A page of the menu; None when it has no data."""
        text = self._call("GET", JSP + "Principal.jsp", params={
            "rndval": _random(9), "COD_PAGINA": self.pages.get(name, ""), "N_V_": "NV_" + _random(4),
            "DESDE_MENU_": "S", "PRIMERA_VISITA_": "S"})
        return None if NO_DATA in text.upper() else parse(text)


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        code: str = "", pending: str = "", opener=None) -> dict:
    """Try the login first (asking for a code when Raíces wants one); keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise RobleError("Chýba meno alebo heslo do Roble.")
    try:
        school_accounts.check_child(conn, member_id)
        if code:
            held = school_accounts.pending(SYSTEM, pending)
            if held["username"] != username:
                raise RobleError("Kód patrí inému prihláseniu. Skúste pridať účet znova.")
            session = Session(username, password, pending=held, code=code, opener=opener)
        else:
            # A second child on the same login: its kept session is used, no new code.
            known = next((school_accounts.device(SYSTEM, a, secrets) for a in accounts(conn)
                          if a["username"] == username and school_accounts.device(SYSTEM, a, secrets)), "")
            try:
                session = Session(username, password, kept=known, opener=opener)
            except _CodeAsked as asked:
                held = {"username": username, "message_id": asked.message_id, "cookies": asked.cookies}
                raise school_accounts.CodeNeeded(asked.text, school_accounts.hold(SYSTEM, held)) from None
        student = school_accounts.pick_student(conn, member_id, session.students())
    except school_accounts.AccountError as exc:
        raise RobleError(str(exc)) from exc
    if code:
        school_accounts.pending(SYSTEM, pending, drop=True)
    # A login that needed a code keeps its session for the syncs.
    return school_accounts.add(conn, SYSTEM, {
        "url": BASE, "username": username, "member_id": int(member_id), "student": student["id"],
        "school": student["school"], "class": student["class"]}, password, secrets, device=session.kept or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning pages into school items ----------

def _day(value) -> str | None:
    found = school_accounts.parse_time(value, SPAIN)
    return found.date().isoformat() if found else None


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _column(head: list[str], *words: str) -> int | None:
    return next((i for i, h in enumerate(head) if any(w in h.lower() for w in words)), None)


def items(session: Session, account: dict, child: str, today: date) -> list[dict]:
    student, out, first_seen = account["student"], [], f"{today.isoformat()}T00:00"
    page = session.page("RegActEva")
    for _, rows in _tables(page, "materia", "actividad evaluable") if page else []:
        for row in (r for r in rows if len(r) >= 7):
            subject, _, teacher = row[0].rpartition(" - ") if " - " in row[0] else (row[0], "", "")
            category, title, start, mark = row[1], row[3], row[4], row[6].strip()
            about = " – ".join(p for p in (category, title) if p)
            base = {"event_id": "activity:" + _id(student, subject, title, start), "author": teacher.strip(),
                    "recipient": f"{child} · {subject.strip()}"}
            if mark:
                out.append({**base, "kind": "grade", "ts": f"{_day(start) or today.isoformat()}T00:00", "due": None,
                            "text": f"Známka - {subject.strip()}: {mark}" + (f" ({about})" if about else "")})
            elif _day(start) and _day(start) >= today.isoformat() and _TEST_RE.search(f"{category} {title}"):
                out.append({**base, "kind": "test", "ts": first_seen, "due": _day(start),
                            "text": f"{subject.strip()}: {about}" if about else subject.strip()})
    page = session.page("RegNotCurAct")
    for head, rows in _tables(page, "materia") if page else []:
        subject_at = _column(head, "materia", "asignatura", "área", "area")
        mark_at = _column(head, "calificaci", "nota")
        if subject_at is None or mark_at is None:
            continue
        for row in (r for r in rows if len(r) > max(subject_at, mark_at) and r[mark_at].strip()):
            subject = row[subject_at].strip()
            out.append({"event_id": "official:" + _id(student, subject, head[mark_at]), "kind": "grade",
                        "ts": first_seen, "due": None, "author": "", "recipient": f"{child} · {subject}",
                        "text": f"Známka - {subject}: {row[mark_at].strip()} ({head[mark_at]})"})
    page = session.page("RegObsComAlu")
    tables = _tables(page) if page else []
    for head, rows in tables[:1]:
        when_at, who_at = _column(head, "fecha"), _column(head, "profesor", "autor")
        for row in (r for r in rows if any(c.strip() for c in r)):
            text = "; ".join(f"{h}: {c}" for i, (h, c) in enumerate(zip(head, row))
                             if c.strip() and i not in (when_at, who_at))
            when = _day(row[when_at]) if when_at is not None and when_at < len(row) else None
            out.append({"event_id": "observation:" + _id(student, *row), "kind": "message",
                        "ts": f"{when}T00:00" if when else first_seen, "due": None,
                        "author": row[who_at] if who_at is not None and who_at < len(row) else "",
                        "recipient": child, "text": text})
    return [i for i in out if i["text"]]


def sync_account(conn, account: dict, password: str, today: date | None = None, opener=None,
                 secrets=credentials.CREDENTIALS_PATH) -> int:
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise RobleError("Dieťa tohto účtu už nie je v rodine.")
    try:
        session = Session(account["username"], password, kept=school_accounts.device(SYSTEM, account, secrets),
                          opener=opener)
    except _CodeAsked as exc:
        school_accounts.put_device(SYSTEM, account, None, secrets)
        raise RobleError("Raíces chce nový kód (prihlásenie vypršalo): v Nastaveniach pridajte účet znova.") from exc
    school_accounts.put_device(SYSTEM, account, session.kept or None, secrets)
    session.choose(account["student"])
    found = items(session, account, child["name"], today or date.today())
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
            except RobleError as exc:
                problems.append(f"{account.get('school') or account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
