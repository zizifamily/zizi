"""Sharing a change made with the family's own Claude with the Zizi community.

Settings → Own Claude lists the changes a parent has applied; "Share with the community"
shows what would leave home (Claude's description and the change to the code, nothing
else: no family data, no names of the commits' authors) and checks it first for anything
of the family's: members' names, contacts, the home town, the family's address, keys and
passwords, home network addresses. With the parent's consent the change goes to the
zizifamily.com service, which files it on GitHub for the Zizi team to review; nothing
reaches other families unless the team takes it into a release.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import urllib.error
import urllib.request

from zizi_core import credentials, settings
from zizi_core.memory import _DEACCENT
from zizi_core.paths import REPO

SERVICE = "https://api.zizifamily.com/v1/share"
MERGE_PREFIX = "Zmena od vlastného Claude: "
MAX_DIFF = 60_000
SHARED = "claude.shared."   # settings key + commit: the GitHub link once shared

_PRIVATE_IP = re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<![\w+])\+\d[\d ]{8,14}\d\b")   # +421 903 123 456; the family's own numbers come from contacts
_PUBLIC_EMAIL = ("zizifamily.com", "example.com", "example.org", "anthropic.com", "localhost")


class ShareError(Exception):
    """Not shared; the message is safe to show the parent."""


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=60).stdout


def applied() -> list[dict]:
    """Changes from the family's own Claude that a parent applied, newest first."""
    out = []
    for line in _git("log", "--merges", "--format=%H%x09%cs%x09%s", f"--grep=^{MERGE_PREFIX}").splitlines():
        commit, day, subject = line.split("\t", 2)
        if not subject.startswith(MERGE_PREFIX):
            continue
        commits = _git("log", "--format=%s", f"{commit}^1..{commit}^2").strip().splitlines()
        out.append({"commit": commit, "date": day, "branch": subject.removeprefix(MERGE_PREFIX),
                    "title": commits[-1] if commits else subject, "commits": commits})
    return out


def _find(commit: str) -> dict:
    for change in applied():
        if change["commit"] == commit:
            return change
    raise ShareError("Takú použitú zmenu nepoznám.")


def _words(text: str) -> str:
    return (text or "").lower().translate(_DEACCENT)


def _family_words(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """(what to look for, how to name it to the parent) for everything of the family's."""
    found = []
    for row in conn.execute("SELECT name, display_name FROM members"):
        for name in row:
            if name and len(name) >= 3:
                found.append((_words(name), f"meno člena rodiny „{name}“"))
    for (value,) in conn.execute("SELECT value FROM member_contacts WHERE archived_at IS NULL"):
        if value and len(value) >= 5:
            found.append((_words(value), "kontakt člena rodiny"))
    place = settings.get(conn, "home.place")
    if place and len(place) >= 3:
        found.append((_words(place), f"obec domova „{place}“"))
    return found


def check(diff: str, conn: sqlite3.Connection, secrets: list[str] | None = None) -> list[str]:
    """What of the family's is in the added lines of *diff*; empty when it may be shared."""
    added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    plain = _words(added)
    problems = []
    for word, label in _family_words(conn):
        if re.search(rf"(?<!\w){re.escape(word)}", plain):
            problems.append(label)
    if secrets is None:
        secrets = [v for v in credentials._load(credentials.CREDENTIALS_PATH).values() if isinstance(v, str)]
    if any(len(s) >= 8 and s in added for s in secrets):
        problems.append("heslo alebo kľúč uložený v Zizi")
    if _PRIVATE_IP.search(added):
        problems.append("adresa v domácej sieti")
    if any(not m.group(0).lower().endswith(_PUBLIC_EMAIL) for m in _EMAIL.finditer(added)):
        problems.append("e-mailová adresa")
    if _PHONE.search(added):
        problems.append("telefónne číslo")
    return sorted(set(problems))


def prepare(commit: str, conn: sqlite3.Connection) -> dict:
    """What would be shared, and the problems found in it."""
    change = _find(commit)
    diff = _git("diff", "--no-color", "--no-ext-diff", f"{commit}^1", commit, "--", ".", ":(exclude)data")
    if not diff.strip():
        raise ShareError("Táto zmena nemení žiadny kód.")
    description = _git("log", "--format=%s%n%n%b", f"{commit}^1..{commit}^2").strip()
    base = (_git("merge-base", f"{commit}^1", "origin/main").strip()
            if _git("remote").strip() else "") or _git("rev-parse", f"{commit}^1").strip()
    return {"commit": commit, "title": change["title"], "description": description, "diff": diff, "base": base,
            "too_big": len(diff) > MAX_DIFF, "problems": check(diff, conn),
            "shared": settings.get(conn, SHARED + commit) or ""}


def send(commit: str, title: str, description: str, conn: sqlite3.Connection, lang: str = "sk",
         post=None) -> str:
    """Share the applied change; returns the GitHub link. Checks everything again first."""
    found = prepare(commit, conn)
    if found["shared"]:
        return found["shared"]
    title, description = " ".join((title or found["title"]).split())[:120], (description or "").strip()[:4000]
    for text in (title, description):
        if check("\n".join("+" + line for line in text.splitlines()), conn):
            raise ShareError("V názve alebo popise sú údaje vašej rodiny. Upravte ich.")
    if found["problems"]:
        raise ShareError("V zmene sú údaje vašej rodiny: " + ", ".join(found["problems"])
                         + ". Požiadajte vlastného Clauda, nech ich zo zmeny odstráni.")
    if found["too_big"]:
        raise ShareError("Zmena je na zdieľanie cez Zizi príliš veľká. Pošlite ju cez GitHub alebo Discord.")
    payload = {"title": title, "description": description, "diff": found["diff"], "base": found["base"],
               "lang": lang, "consent": "GPL-3.0-or-later"}
    url = (post or _post)(payload)
    settings.put(conn, {SHARED + commit: url})
    return url


def _post(payload: dict) -> str:
    req = urllib.request.Request(SERVICE, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "zizi-app"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            answer = json.load(resp)
    except urllib.error.HTTPError as exc:
        reason = (json.loads(exc.read() or b"{}") or {}).get("error", "")
        if exc.code == 429:
            raise ShareError("Dnes ste už zdieľali dosť zmien. Skúste to zajtra.") from exc
        if exc.code == 503:
            raise ShareError("Zdieľanie ešte nie je spustené. Skúste to neskôr.") from exc
        raise ShareError(f"Služba zizifamily.com zmenu neprijala ({reason or exc.code}).") from exc
    except (OSError, ValueError) as exc:
        raise ShareError("Služba zizifamily.com neodpovedá (bez internetu?).") from exc
    if not answer.get("url"):
        raise ShareError("Služba zizifamily.com zmenu neprijala.")
    return answer["url"]
