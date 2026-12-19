"""Bakaláři (Czech schools) for Zizi: a parent's accounts, read only, through the Bakaláři API v3
(the interface the official mobile app uses, described by the community at
github.com/bakalari-api/bakalari-api-v3).

A Bakaláři parent login usually belongs to one child at one school, so a family adds one
account per child: the school's Bakaláři address, the login and the child in Zizi. The
password stays in zizi_core.credentials; the list of accounts is a setting.

Grades, homework, school events and Komens messages go into the same school tables as
EduPage, so Zizi answers about them the same way.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from zizi_core import credentials, school_accounts

STATUS = "bakalari.last_sync"
TIMEOUT = 30
CLIENT_ID = "ANDR"                      # what the official app sends
DISCLAIMER = ("Prepojenie s Bakalářmi je neoficiálne: Zizi používa to isté rozhranie ako aplikácia Bakaláři OnLine, "
              "opísané komunitou, nie službu od firmy Bakaláři. Keď ho zmenia, môže prestať fungovať. "
              "Zizi z Bakalářov iba číta, nič neposiela.")


class BakalariError(Exception):
    """Something the parent should read: a wrong address or login, the school's server down."""


SetupError = BakalariError   # what Settings shows the parent


SYSTEM = "bakalari"


def password_key(account_id: str) -> str:
    return school_accounts.password_key(SYSTEM, account_id)


def clean_url(address: str) -> str:
    """The school's Bakaláři root from what a parent copies: "skola.cz/bakaweb/login" → "https://skola.cz/bakaweb"."""
    address = (address or "").strip()
    if not address:
        raise BakalariError("Chýba adresa Bakalářov školy.")
    if not re.match(r"https?://", address):
        address = "https://" + address
    parts = urllib.parse.urlsplit(address)
    if not parts.hostname:
        raise BakalariError("Adresa Bakalářov nie je platná.")
    path = re.sub(r"/(login|next/.*|dashboard.*|Login\.aspx.*)$", "", parts.path.rstrip("/"), flags=re.I)
    return urllib.parse.urlunsplit(("https", parts.netloc, path, "", "")).rstrip("/")


def accounts(conn: sqlite3.Connection) -> list[dict]:
    return [a for a in school_accounts.accounts(conn, SYSTEM) if a.get("url")]


# ---------- the API ----------

def _request(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None,
             opener=None) -> bytes:
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"User-Agent": "Zizi", "Accept": "application/json", **(headers or {})})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 400 and url.endswith("/api/login"):
            raise BakalariError("Bakaláři neprijali meno alebo heslo.") from exc
        if exc.code == 404:
            raise BakalariError("Na tejto adrese Bakaláři neodpovedajú. Skontroluj adresu školy.") from exc
        raise BakalariError(f"Bakaláři odpovedali chybou {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BakalariError("Server Bakalářov školy sa nedá zastihnúť.") from exc


class Session:
    """One logged-in account; *opener* is replaced in tests."""

    def __init__(self, url: str, username: str, password: str, opener=None):
        self.url, self.opener = clean_url(url), opener
        body = urllib.parse.urlencode({"client_id": CLIENT_ID, "grant_type": "password",
                                       "username": username, "password": password}).encode()
        raw = _request(f"{self.url}/api/login", body, {"Content-Type": "application/x-www-form-urlencoded"},
                       opener=opener)
        try:
            self.token = json.loads(raw)["access_token"]
        except (ValueError, KeyError) as exc:
            raise BakalariError("Na tejto adrese nie sú Bakaláři (prihlásenie nevrátilo token).") from exc

    def get(self, path: str, **params) -> dict:
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        return json.loads(_request(f"{self.url}/api/3/{path}{query}",
                                   headers={"Authorization": f"Bearer {self.token}"}, opener=self.opener) or b"{}")

    def post(self, path: str, payload: dict) -> dict:
        return json.loads(_request(f"{self.url}/api/3/{path}", json.dumps(payload).encode(),
                                   {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
                                   method="POST", opener=self.opener) or b"{}")

    def download(self, attachment_id: str) -> bytes:
        return _request(f"{self.url}/api/3/komens/attachment/{urllib.parse.quote(attachment_id)}",
                        headers={"Authorization": f"Bearer {self.token}"}, opener=self.opener)


# ---------- accounts, set up by a parent ----------

def add(conn: sqlite3.Connection, url: str, username: str, password: str, member_id: int,
        secrets=credentials.CREDENTIALS_PATH, opener=None) -> dict:
    """Try the login first; keep the account only when it works. Returns what Bakaláři say about it."""
    username = (username or "").strip()
    if not username or not password:
        raise BakalariError("Chýba meno alebo heslo do Bakalářov.")
    try:
        school_accounts.check_child(conn, member_id)
    except school_accounts.AccountError as exc:
        raise BakalariError(str(exc)) from exc
    session = Session(url, username, password, opener)
    user = session.get("user")
    return school_accounts.add(conn, SYSTEM, {
        "url": session.url, "username": username, "member_id": int(member_id),
        "school": user.get("SchoolOrganizationName") or "", "class": ((user.get("Class") or {}).get("Abbrev") or "")},
        password, secrets)


def remove(conn: sqlite3.Connection, account_id: str, secrets=credentials.CREDENTIALS_PATH) -> None:
    school_accounts.remove(conn, SYSTEM, account_id, secrets)


# ---------- turning answers into school items ----------

def _ts(value: str | None) -> str:
    return (value or "")[:16] or datetime.now().isoformat(timespec="minutes")


def _day(value: str | None) -> str | None:
    return value[:10] if value else None


def _text(html_text: str | None) -> str:
    plain = re.sub(r"<br\s*/?>|</p>|</div>", " ", html_text or "", flags=re.I)
    plain = re.sub(r"<[^>]+>", "", plain)
    return " ".join(html.unescape(plain).replace("/n", " ").split())


def items(session: Session, child: str, class_name: str, today: date) -> list[dict]:
    """Grades, homework, events and messages of the last weeks, in the school tables' shape."""
    since = today - timedelta(days=60)
    out = []
    for subject in session.get("marks").get("Subjects") or []:
        name = ((subject.get("Subject") or {}).get("Name") or "").strip()
        for mark in subject.get("Marks") or []:
            if _day(mark.get("MarkDate")) and _day(mark.get("MarkDate")) < since.isoformat():
                continue
            value = (mark.get("MarkText") or "").strip()
            if mark.get("IsPoints") and mark.get("MaxPoints"):
                value = f"{value} / {mark['MaxPoints']}"
            about = " – ".join(p for p in (mark.get("Caption"), mark.get("TypeNote")) if p and p.strip())
            out.append({"event_id": f"mark:{mark.get('Id')}", "kind": "grade", "ts": _ts(mark.get("MarkDate")),
                        "author": mark.get("TeacherId") or "", "recipient": child,
                        "text": f"Známka - {name}: {value}" + (f" ({about.strip()})" if about else ""), "attachments": []})
    homeworks = session.get("homeworks", **{"from": (today - timedelta(days=14)).isoformat(),
                                             "to": (today + timedelta(days=30)).isoformat()})
    for hw in homeworks.get("Homeworks") or []:
        subject = ((hw.get("Subject") or {}).get("Name") or "").strip()
        out.append({"event_id": f"homework:{hw.get('ID')}", "kind": "homework", "ts": _ts(hw.get("DateStart")),
                    "due": _day(hw.get("DateEnd")), "author": (hw.get("Teacher") or {}).get("Name") or "",
                    "recipient": f"{class_name} · {subject}" if class_name else f"{child} · {subject}",
                    "text": _text(hw.get("Content")),
                    "attachments": [(a["Id"], a["Name"]) for a in hw.get("Attachments") or [] if a.get("Id")]})
    for event in session.get("events/my", **{"from": (today - timedelta(days=14)).isoformat()}).get("Events") or []:
        start = ((event.get("Times") or [{}])[0]).get("StartTime")
        title = " – ".join(p for p in (event.get("Title"), _text(event.get("Description"))) if p)
        out.append({"event_id": f"event:{event.get('Id')}", "kind": "event", "ts": _ts(start), "due": _day(start),
                    "author": "", "recipient": child, "text": f"Udalosť: {title}", "attachments": []})
    received = session.post("komens/messages/received", {"DateFrom": f"{since.isoformat()}T00:00:00.000",
                                                         "DateTo": f"{(today + timedelta(days=1)).isoformat()}T00:00:00.000",
                                                         "IncludeHidden": False})
    for message in received.get("Messages") or []:
        title, body = (message.get("Title") or "").strip(), _text(message.get("Text"))
        out.append({"event_id": f"komens:{message.get('Id')}", "kind": "message", "ts": _ts(message.get("SentDate")),
                    "author": (message.get("Sender") or {}).get("Name") or "", "recipient": child,
                    "text": f"{title}: {body}" if title and title not in body else body,
                    "attachments": [(a["Id"], a["Name"]) for a in message.get("Attachments") or [] if a.get("Id")]})
    return [i for i in out if i["text"]]
