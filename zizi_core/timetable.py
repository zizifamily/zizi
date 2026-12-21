"""School timetables: stored once from a photo, told back for the day the child asks about.

The day and the lessons are worked out here, so "čo mám zajtra?" on a Sunday evening
gives Monday's lessons without the model having to count days or read a picture again.
A question about the week gets the whole week and the lessons per subject counted here:
the model miscounts them.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta

from . import holidays
from .db import now
from .identity import Identity
from .memory import _DEACCENT, ZiziError

_WORDS_RE = re.compile(r"\w{4,}")
_UPPER_DEACCENT = str.maketrans("ÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ", "AACDEILLNOORSTUYZ")

DAYS = ("pondelok", "utorok", "streda", "stvrtok", "piatok")
_DAY_NAMES = ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")
# Slovak school subject abbreviations, so the answer can name the subject in full.
SUBJECTS = {
    "MAT": "matematika", "SJL": "slovenský jazyk a literatúra", "SJ": "slovenský jazyk", "ANJ": "anglický jazyk",
    "NEJ": "nemecký jazyk", "RUJ": "ruský jazyk", "FRJ": "francúzsky jazyk", "SPJ": "španielsky jazyk",
    "PRI": "prírodoveda", "PVO": "prvouka", "VLA": "vlastiveda", "TSV": "telesná a športová výchova",
    "HUV": "hudobná výchova", "VYV": "výtvarná výchova", "ETV": "etická výchova", "NBV": "náboženská výchova",
    "INF": "informatika", "PVC": "pracovné vyučovanie", "TEH": "technika", "THD": "technika", "FYZ": "fyzika",
    "CHE": "chémia", "BIO": "biológia", "DEJ": "dejepis", "GEG": "geografia", "OBN": "občianska náuka",
    "SEE": "svet práce", "VUM": "výchova umením", "TRH": "triednická hodina", "KLA": "klasická literatúra",
}
# Words about school lessons, matched at a word's start ("prístroje" holds no school word; "školenie"
# is work). Only a first sieve: whether the question is really about school the model decides
# (zizi_core.topic), since "Kde je taška?" or "Koľko hodín?" need not be.
_TRIGGERS = ("rozvrh", r"skol(?!en)", "ucebnic", "zosit", "vyucovan", "telocvik", "tsv", "matik",
             "hodin", "task", "predmet", "zbalit", "zbalim")


def says(plain_text: str, stems) -> bool:
    """A word of *plain_text* starts with one of the stems (regular expressions)."""
    return re.search(r"\b(?:" + "|".join(stems) + ")", plain_text) is not None


def is_school_question(plain_text: str) -> bool:
    """*plain_text* lower-cased without diacritics."""
    return says(plain_text, _TRIGGERS)


def validate(data: dict) -> dict:
    """The timetable as stored: five school days, each a list of subject strings."""
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, dict) or not any(days.get(d) for d in DAYS):
        raise ZiziError("Rozvrh je prázdny alebo nečitateľný.")
    clean = {d: [str(s).strip()[:40] for s in (days.get(d) or [])][:12] for d in DAYS}
    periods = [p for p in data.get("periods") or [] if isinstance(p, dict) and isinstance(p.get("number"), int)]
    return {"days": clean, "periods": periods[:12]}


def save(conn: sqlite3.Connection, by: Identity, member_id: int, data: dict, image: str | None = None) -> int:
    """Store a timetable; a parent may set any child's, anyone their own (high assurance)."""
    if by.assurance != "high" or (by.role != "parent" and by.member_id != member_id):
        raise ZiziError("Rozvrh môže uložiť rodič alebo dieťa sebe.")
    clean = validate(data)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE timetables SET deleted_at = ? WHERE member_id = ? AND deleted_at IS NULL", (now(), member_id))
        row_id = conn.execute(
            "INSERT INTO timetables (member_id, data, image, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (member_id, json.dumps(clean, ensure_ascii=False), image, by.member_id, now())).lastrowid
        conn.execute("INSERT INTO audit_log (ts, member_id, action, detail) VALUES (?, ?, 'timetable', ?)",
                     (now(), by.member_id, f"member #{member_id} timetable #{row_id}"))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return row_id


def withdraw(conn: sqlite3.Connection, by: Identity, member_id: int, image: str) -> None:
    """Drop a timetable saved for the wrong child: only the one made from this photo."""
    if by.assurance != "high" or (by.role != "parent" and by.member_id != member_id):
        raise ZiziError("Rozvrh môže zmeniť rodič alebo dieťa sebe.")
    conn.execute("UPDATE timetables SET deleted_at = ? WHERE member_id = ? AND image = ? AND deleted_at IS NULL",
                 (now(), member_id, image))


def school_day(plain_text: str, moment: datetime) -> date:
    """The day a question is about: a named weekday, today or tomorrow; weekends roll to Monday."""
    today = moment.date()
    if "pozajtra" in plain_text:
        day = today + timedelta(days=2)
    elif "zajtra" in plain_text:
        day = today + timedelta(days=1)
    elif "dnes" in plain_text:
        day = today
    else:
        named = [i for i, name in enumerate(DAYS) if name[:4] in plain_text]
        if named:
            day = today + timedelta(days=(named[0] - today.weekday()) % 7)
        else:
            # "Čo si mám zbaliť?" in the evening is about tomorrow.
            day = today + timedelta(days=1) if moment.hour >= 14 else today
    while day.weekday() > 4:
        day += timedelta(days=1)
    return day


def visible_members(conn: sqlite3.Connection, who: Identity) -> list[sqlite3.Row]:
    """Members whose timetable the speaker may see: their own, and every child's for a parent."""
    if who.assurance != "high":
        return []
    if who.role == "parent":
        return conn.execute("SELECT id, name, COALESCE(display_name, name) AS who FROM members "
                            "WHERE role = 'child' ORDER BY birth_date").fetchall()
    return conn.execute("SELECT id, name, COALESCE(display_name, name) AS who FROM members WHERE id = ?",
                        (who.member_id,)).fetchall()


def owner(conn: sqlite3.Connection, who: Identity, *texts: str) -> int | None:
    """Whose timetable a photo is: a child's own, or the one child named first on the photo or
    in the message ("Ema Nováková", "Emin rozvrh"); None when it is not clear."""
    members = visible_members(conn, who)
    if who.role != "parent":
        return members[0]["id"] if members else None
    for text in texts:
        words = _WORDS_RE.findall((text or "").lower().translate(_DEACCENT))
        hits = {m["id"] for m in members for n in (m["name"], m["who"])
                if any(w.startswith(n.lower().translate(_DEACCENT)[:4]) for w in words)}
        if len(hits) == 1:
            return hits.pop()
    return None


def _subject(abbreviation: str) -> str:
    return SUBJECTS.get(abbreviation.upper().translate(_UPPER_DEACCENT), abbreviation)


def asked_members(conn: sqlite3.Connection, who: Identity, plain_text: str) -> list[sqlite3.Row]:
    """The members named in the question ("Emka", "Jakubov"), or all the speaker may see."""
    members = visible_members(conn, who)
    named = [m for m in members if any(n and n.lower().translate(_DEACCENT)[:4] in plain_text
                                       for n in (m["name"], m["who"]))]
    return named or members


def _week(member: sqlite3.Row, data: dict) -> str:
    days = "; ".join(f"{name}: " + (", ".join(f"{i}. {_subject(s)}" for i, s in enumerate(data["days"].get(day, []),
                                                                                          start=1) if s) or "voľno")
                     for day, name in zip(DAYS, _DAY_NAMES))
    counts = Counter(_subject(s) for day in DAYS for s in data["days"].get(day, []) if s)
    return (f"Rozvrh {member['who']} na celý týždeň – {days}. Počet hodín za týždeň (spočítané): "
            + ", ".join(f"{subject} {n}" for subject, n in counts.most_common()) + ".")


def day_lines(conn: sqlite3.Connection, who: Identity, plain_text: str, moment: datetime) -> list[str]:
    """Context lines with the lessons of the asked day (or week) for each asked timetable."""
    day = school_day(plain_text, moment)
    lines = []
    for member in asked_members(conn, who, plain_text):
        row = conn.execute("SELECT data FROM timetables WHERE member_id = ? AND deleted_at IS NULL "
                           "ORDER BY id DESC LIMIT 1", (member["id"],)).fetchone()
        if row is None:
            continue
        data = json.loads(row["data"])
        if "tyzd" in plain_text or "cely rozvrh" in plain_text:
            lines.append(_week(member, data))
            continue
        label = f"{_DAY_NAMES[day.weekday()]} {day.day}.{day.month}."
        off = holidays.off_on(conn, day)
        if off:
            lines.append(f"Rozvrh {member['who']} – {label}: {off}, vyučovanie nie je.")
            continue
        times = {p["number"]: " (" + "–".join(t for t in (p.get("start"), p.get("end")) if t) + ")"
                 for p in data.get("periods", []) if p.get("start")}
        lessons = [f"{i}. {_subject(s)}{times.get(i, '')}"
                   for i, s in enumerate(data["days"].get(DAYS[day.weekday()], []), start=1) if s]
        lines.append(f"Rozvrh {member['who']} – {label}: " + ("; ".join(lessons) if lessons else "žiadne hodiny") + ".")
    return lines
