"""LoPolis PRO (Slovenian schools) for Zizi: a parent login per child, read only.

The parents' web app at lopolispro.si, as the community's clients use it (lenartkladnik/
lopolis-api and Puhi8/futr, GPL-3; re-implemented here, not copied):
  1. the sign-in form posts to www.lopolispro.si/p/ajax_prijava and sets the lopolis_session cookie;
  2. www.lopolispro.si/webapp answers with a redirect to a one-time address on starsi.lopolispro.si,
     which sets the "ses" cookie of the parents' app;
  3. that app has plain JSON calls (/api/absences) and Next.js server actions: a page's own script
     names the action ("getEvaluations"), a POST with its id in the next-action header returns
     React Server Components lines ("1:{…}") whose row 1 holds the data.

Read: announced tests (napovedana preverjanja, from getEvaluations) and absences. Grades, homework
and the timetable are in the paid PRO plan and no public client reads them yet; their calls are
left for when a family with an account can show them (``python -m zizi_lopolis`` prints what the
account sees, for the family's own Claude). Nothing is ordered, cancelled or sent: meal sign-ups
(registerMeal) and messages are never touched.

The "ses" cookie is kept next to the password and used until LoPolis refuses it. An account with
two-step sign-in (SMS, app or key), a PIN or a captcha cannot be signed in unattended: the parent
is told so.

Not yet tried with a real account: the shapes follow the community's code (beta).
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from http.cookies import SimpleCookie

from zizi_core import credentials, school, school_accounts, settings
from zizi_core.db import now

SYSTEM = "lopolis"
STATUS = "lopolis.last_sync"
TIMEOUT = 30
LOGIN = "https://www.lopolispro.si/p/ajax_prijava"
WEBAPP = "https://www.lopolispro.si/webapp"
APP = "https://starsi.lopolispro.si"
BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
MAX_REDIRECTS = 6
_DAY_RE = re.compile(r"(\d{4}-\d{2}-\d{2})|(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})")
_RSC_LINE_RE = re.compile(r"^([0-9a-f]+):(.*)$")
_SPACES_RE = re.compile(r"\s+")

log = logging.getLogger("zizi_lopolis")


class LopolisError(Exception):
    """Something the parent should read."""


SetupError = LopolisError   # what Settings shows the parent


class _Stay(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by hand: the cookies on the way matter."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_Stay())


def fetch(method: str, url: str, body: bytes | None = None, headers: dict | None = None):
    """(status, headers, body) of one request, a redirect or an error answer included."""
    request = urllib.request.Request(url, data=body, method=method,
                                     headers={"User-Agent": BROWSER, **(headers or {})})
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.headers, exc.read()
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LopolisError("LoPolis sa nedá zastihnúť.") from exc


def _json(raw):
    try:
        return json.loads(raw or b"null")
    except ValueError:
        return None


def rsc_rows(text: str) -> dict:
    """The rows of a React Server Components answer: {"1": {…}}; rows that are not JSON are left out."""
    rows = {}
    for line in text.splitlines():
        found = _RSC_LINE_RE.match(line)
        if found:
            value = _json(found[2].encode())
            if value is not None:
                rows[found[1]] = value
    return rows


class Session:
    """One signed-in parent login; *fetch* is replaced in tests. self.device keeps the "ses" cookie."""

    def __init__(self, username: str, password: str, device: str = "", fetch=fetch):
        self.username, self.password, self.fetch = username, password, fetch
        kept = _json(device.encode()) if device else None
        self.ses = str(kept.get("ses") or "") if isinstance(kept, dict) else ""
        self.actions: dict[str, str] = {}
        if not self.ses:
            self._sign_in()

    @property
    def device(self) -> str:
        return json.dumps({"ses": self.ses}) if self.ses else ""

    def _sign_in(self) -> None:
        form = urllib.parse.urlencode({"uporabnik": self.username, "geslo": self.password, "pin": "",
                                       "captcha": "false", "koda": "", "prijava_redirect": ""}).encode()
        status, headers, raw = self.fetch("POST", LOGIN, form, {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8", "X-Requested-With": "XMLHttpRequest"})
        if status >= 500:
            raise LopolisError(f"LoPolis odpovedal chybou {status}; skúsi sa to znova neskôr.")
        answer = _json(raw)
        answer = answer if isinstance(answer, dict) else {}
        data = answer.get("data") if isinstance(answer.get("data"), dict) else {}
        state = str(answer.get("status") or "")
        if state in ("show_2fa", "show_2fa_fido") or data.get("require_captcha"):
            raise LopolisError("LoPolis chce pri prihlásení druhý krok (kód z SMS či aplikácie, kľúč alebo overenie, "
                               "že nie ste robot). Zizi sa tak sama prihlasovať nevie: v LoPolise vypnite dvojfázové "
                               "prihlásenie pre toto konto, alebo ho nechajte a školu sledujte v LoPolise.")
        if state == "show_pin":
            raise LopolisError("LoPolis žiada PIN. Prihláste sa raz na www.lopolispro.si a dokončite prvé "
                               "prihlásenie, potom účet pridajte znova.")
        cookies = _cookies(headers)
        if state != "ok" or "lopolis_session" not in cookies:
            reason = _clean(answer.get("message") or data.get("message") or "")
            raise LopolisError("LoPolis neprijal meno alebo heslo." + (f" ({reason})" if reason else ""))
        jar = {"lopolis_session": cookies["lopolis_session"]}
        url, hops = WEBAPP, 0
        while "ses" not in jar:
            status, headers, _ = self.fetch("GET", url, None, {"Cookie": _cookie_line(jar)})
            jar.update(_cookies(headers))
            where = headers.get("Location") if headers else None
            if "ses" in jar or not (300 <= status < 400 and where) or hops >= MAX_REDIRECTS:
                break
            url, hops = urllib.parse.urljoin(url, where), hops + 1
        if "ses" not in jar:
            raise LopolisError("Prihlásenie do LoPolisu sa nedokončilo (aplikácia pre rodičov sa neotvorila).")
        self.ses = jar["ses"]

    def _call(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        url = path if path.startswith("https://") else APP + path
        for attempt in (0, 1):
            status, answer_headers, raw = self.fetch(method, url, body, {"Cookie": f"ses={self.ses}", **(headers or {})})
            if status in (401, 403) or 300 <= status < 400:   # the cookie ran out: sign in again, once
                if attempt:
                    break
                self._sign_in()
                continue
            if status >= 400:
                raise LopolisError(f"LoPolis odpovedal chybou {status}.")
            return raw.decode("utf-8", "replace")
        raise LopolisError("LoPolis neprijal prihlásenie.")

    def get_json(self, path: str):
        return _json(self._call("GET", path).encode())

    def action(self, page: str, name: str, args: list) -> object:
        """Row 1 of a Next.js server action of *page* (its id read from the page's own scripts)."""
        if name not in self.actions:
            self.actions[name] = self._action_id(page, name)
        text = self._call("POST", page, json.dumps(args).encode(), {
            "next-action": self.actions[name], "Content-Type": "text/plain;charset=UTF-8",
            "Accept": "text/x-component"})
        return rsc_rows(text).get("1")

    def _action_id(self, page: str, name: str) -> str:
        html = self._call("GET", page).replace("\\n", "\n").replace('\\"', '"')
        chunks = list(dict.fromkeys(re.findall(r'/_next/static/chunks/([\w./-]+?\.js)', html)))
        pattern = re.compile(r'createServerReference\)\("([0-9a-f]{40,42})"[^)]*?"' + re.escape(name) + '"')
        for chunk in chunks:
            try:
                found = pattern.search(self._call("GET", f"/_next/static/chunks/{chunk}"))
            except LopolisError:
                continue
            if found:
                return found[1]
        raise LopolisError(f"LoPolis zmenil svoju aplikáciu ({name} sa nenašlo).")


def _cookies(headers) -> dict:
    found = {}
    for line in (headers.get_all("Set-Cookie") or []) if headers else []:
        cookie = SimpleCookie()
        try:
            cookie.load(line)
        except Exception:   # a cookie Python cannot read is not one of ours
            continue
        found.update({name: morsel.value for name, morsel in cookie.items() if morsel.value})
    return found


def _cookie_line(jar: dict) -> str:
    return "; ".join(f"{k}={v}" for k, v in jar.items())


# ---------- accounts ----------

def accounts(conn) -> list[dict]:
    return school_accounts.accounts(conn, SYSTEM)


def add(conn, username: str, password: str, member_id: int, secrets=credentials.CREDENTIALS_PATH,
        fetch=fetch) -> dict:
    """Try the login first; keep it only when it works."""
    username = (username or "").strip()
    if not username or not password:
        raise LopolisError("Chýba meno alebo heslo do LoPolisu.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise LopolisError(str(exc)) from exc
    session = Session(username, password, fetch=fetch)
    return school_accounts.add(conn, SYSTEM, {
        "url": "", "username": username, "member_id": int(member_id), "student": "",
        "school": "LoPolis", "class": ""}, password, secrets, device=session.device or None)


def remove(conn, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _clean(text) -> str:
    return _SPACES_RE.sub(" ", str(text or "")).strip()


def _day(value) -> str | None:
    """"2027-03-12" from "2027-03-12T08:00", "12. 3. 2027" or a timestamp in milliseconds."""
    if isinstance(value, (int, float)) and value > 10**11:
        return date.fromtimestamp(value / 1000).isoformat()
    found = _DAY_RE.search(str(value or ""))
    if not found:
        return None
    if found[1]:
        return found[1]
    try:
        return date(int(found[4]), int(found[3]), int(found[2])).isoformat()
    except ValueError:
        return None


def _first(item: dict, keys: tuple[str, ...]):
    for key in keys:
        value = item.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("title") or value.get("short_name")
        if value not in (None, ""):
            return value
    return None


def _evaluations(value) -> list[dict]:
    value = value.get("value", value) if isinstance(value, dict) else {}
    found = value.get("futureEvaluations") if isinstance(value, dict) else None
    return [e for e in found or [] if isinstance(e, dict)]


def _absences(answer) -> list[dict]:
    if not isinstance(answer, dict):
        return []
    for key in ("items", "absences", "list", "data"):
        if isinstance(answer.get(key), list):
            return [a for a in answer[key] if isinstance(a, dict)]
    return []


def _read(session: Session, what: str, call):
    try:
        return call()
    except LopolisError as exc:
        log.info("LoPolis %s not read: %s", what, exc)
        return None


def items(session: Session, child: str, today: date) -> list[dict]:
    out = []
    for i, test in enumerate(_evaluations(_read(session, "evaluations",
                                                lambda: session.action("/evaluations", "getEvaluations", [])))):
        title = _clean(_first(test, ("title", "name", "description", "type")))
        subject = _clean(_first(test, ("subject", "subjectName", "course", "predmet")))
        day = _day(_first(test, ("date", "day", "datum", "start", "startDate", "time")))
        teacher = _clean(_first(test, ("teacher", "teacherName", "ucitelj")))
        if not (title or subject):
            continue
        key = test.get("id") or f"{day}:{subject}:{title}:{i}"
        text = ": ".join(x for x in (subject, title) if x) or title
        out.append({"event_id": f"test:{key}", "kind": "test", "ts": f"{day or today.isoformat()}T00:00",
                    "due": day, "author": teacher, "recipient": f"{child} · {subject}" if subject else child,
                    "text": text})
    for absence in _absences(_read(session, "absences", lambda: session.get_json("/api/absences"))):
        day = _day(_first(absence, ("date", "day", "datum")))
        if not day or day > today.isoformat():
            continue
        subject = _clean(_first(absence, ("subject", "subjectName", "predmet")))
        hour = _clean(_first(absence, ("hour", "lesson", "period", "ura")))
        state = _clean(_first(absence, ("state", "status", "excused")))
        what = ", ".join(x for x in (subject, f"{hour}. hodina" if hour else "", state) if x and x not in ("True", "False"))
        out.append({"event_id": f"absence:{absence.get('id') or day + ':' + subject + ':' + hour}", "kind": "message",
                    "ts": f"{day}T00:00", "due": None, "author": "", "recipient": child,
                    "text": "Absencia" + (f": {what}" if what else "")})
    return out


def sync_account(conn, account: dict, password: str, today: date | None = None, fetch=fetch,
                 secrets=credentials.CREDENTIALS_PATH) -> int:
    """New items of one account."""
    child = conn.execute("SELECT name FROM members WHERE id = ?", (account["member_id"],)).fetchone()
    if child is None:
        raise LopolisError("Dieťa tohto účtu už nie je v rodine.")
    session = Session(account["username"], password, device=school_accounts.device(SYSTEM, account, secrets),
                      fetch=fetch)
    found = items(session, child["name"], today or date.today())
    school_accounts.put_device(SYSTEM, account, session.device or None, secrets)
    sid = school_accounts.link(conn, SYSTEM, account, account["username"], account.get("class"))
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
            except LopolisError as exc:
                problems.append(f"{account['username']}: {exc}")
        status = (f"{'chyba' if problems else 'ok'} {now()}: {len(found)} účtov, {new} nových záznamov"
                  + (" – " + "; ".join(problems) if problems else ""))
        return {"accounts": len(found), "new": new, "problems": problems}
    finally:
        if status:
            settings.put(conn, {STATUS: status})
        conn.close()
