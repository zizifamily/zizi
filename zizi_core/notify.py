"""What Zizi tells the family on her own: the daily school summary, birthdays, tomorrow's plans.

Each rule runs once a day at the time the parents set in the app (settings notify.*; an
empty time switches it off). The texts are put together here from the stored data, so
names, dates and counts are right; the app delivers them as notifications.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta

from . import family_calendar, holidays, settings
from .db import now
from .family import _DAYS, _MONTHS

# rule -> (setting, default time, what the parents see in settings)
RULES = {
    "school": ("notify.school", "15:00", "EduPage v pracovné dni (deťom ich vlastné, rodičom všetko)"),
    "school_weekend": ("notify.school_weekend", "08:00", "EduPage cez víkend – súhrn na pondelok"),
    "birthday_before": ("notify.birthday_before", "18:00", "Narodeniny – deň vopred"),
    "birthday_day": ("notify.birthday_day", "07:30", "Narodeniny – v ten deň"),
    "calendar": ("notify.calendar", "18:00", "Plány z kalendára na zajtra"),
    "holidays": ("notify.holidays", "18:00", "Prázdniny – týždeň vopred"),
}
# Rules that run only on some weekdays (Monday = 0); the rest run every day.
RULE_DAYS = {"school": range(0, 5), "school_weekend": range(5, 7)}
CATCH_UP_HOURS = 2      # a rule missed while the Mac was off still goes out this long after its time
MESSAGE_CHARS = 160


def rule_time(conn: sqlite3.Connection, rule: str) -> str:
    key, default, _ = RULES[rule]
    return settings.get(conn, key, default) or ""


def due_rules(conn: sqlite3.Connection, moment: datetime) -> list[str]:
    """The rules whose time has come today and that have not run yet today."""
    day = moment.date().isoformat()
    out = []
    for rule in RULES:
        at = rule_time(conn, rule)
        if not at or moment.weekday() not in RULE_DAYS.get(rule, range(7)):
            continue
        hour, minute = map(int, at.split(":"))
        start = moment.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if start <= moment <= start + timedelta(hours=CATCH_UP_HOURS) and not conn.execute(
                "SELECT 1 FROM notify_runs WHERE rule = ? AND day = ?", (rule, day)).fetchone():
            out.append(rule)
    return out


def mark_run(conn: sqlite3.Connection, rule: str, day: date) -> None:
    conn.execute("INSERT OR IGNORE INTO notify_runs (rule, day) VALUES (?, ?)", (rule, day.isoformat()))


def _say(d: date) -> str:
    return f"{_DAYS[d.weekday()]} {d.day}. {_MONTHS[d.month - 1]}"


def next_school_day(today: date) -> date:
    d = today + timedelta(days=1)
    while d.weekday() > 4:
        d += timedelta(days=1)
    return d


def _members(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, COALESCE(display_name, name) AS who, role, birth_date FROM members ORDER BY id").fetchall()


def _school_children(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT DISTINCT m.id, COALESCE(m.display_name, m.name) AS who FROM school_links l "
                        "JOIN members m ON m.id = l.member_id ORDER BY m.birth_date").fetchall()


def _subject(recipient: str) -> str:
    return (recipient or "").split("·")[-1].strip()


_URL_RE = re.compile(r"https?://(?:www\.)?([^/\s]+)\S*")
_TRAILING_DATE_RE = re.compile(r"\s*[-–]\s*\d{1,2}\.\d{1,2}\.\d{0,4}\.?\s*$")


def _clean(text: str, limit: int = 0) -> str:
    """One readable line: links shortened to their site, a repeated date at the end dropped,
    cut at a word when too long."""
    text = _URL_RE.sub(r"(odkaz: \1)", " ".join((text or "").removeprefix("Udalosť: ").split()))
    text = _TRAILING_DATE_RE.sub("", text)
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def _count(n: int, one: str, few: str, many: str) -> str:
    return f"{n} {one if n == 1 else few if 2 <= n <= 4 else many}"


def _child_school(conn: sqlite3.Connection, child_id: int, today: date) -> tuple[str, list[str]]:
    """("3 úlohy, 1 písomka", the child's sections as text lines); ("", []) when nothing."""
    target = next_school_day(today)
    rows = conn.execute(
        "SELECT due, kind, recipient, text FROM school_events WHERE member_id = ? AND due IS NOT NULL "
        "AND kind IN ('homework', 'test', 'event') AND due > ? AND due <= ? ORDER BY due, kind",
        (child_id, today.isoformat(), (today + timedelta(days=4)).isoformat())).fetchall()
    homework = [r for r in rows if r["kind"] == "homework" and r["due"] == target.isoformat()]
    later = [r for r in rows if r["kind"] != "homework"]
    since = (datetime.combine(today, datetime.min.time()) - timedelta(days=1)).isoformat(timespec="minutes")
    messages = conn.execute("SELECT author, text FROM school_events WHERE member_id = ? AND kind = 'message' "
                            "AND ts >= ? ORDER BY ts", (child_id, since)).fetchall()
    lines, counts = [], []
    if homework:
        counts.append(_count(len(homework), "úloha", "úlohy", "úloh"))
        lines += [f"Úlohy na {_say(target)}:"] + [f"• {_subject(r['recipient'])} – {_clean(r['text'])}" for r in homework]
    if later:
        counts.append(_count(len(later), "písomka/akcia", "písomky/akcie", "písomiek/akcií"))
        lines += ["", "Písomky a akcie:"] if lines else ["Písomky a akcie:"]
        lines += [f"• {_say(date.fromisoformat(r['due']))}, {_subject(r['recipient'])} – {_clean(r['text'], 120)}"
                  for r in later]
    if messages:
        counts.append(_count(len(messages), "správa", "správy", "správ"))
        lines += ["", "Nové správy zo školy:"] if lines else ["Nové správy zo školy:"]
        lines += [f"• {m['author']}: {_clean(m['text'], MESSAGE_CHARS)}" for m in messages]
    return ", ".join(counts), lines


def school_notices(conn: sqlite3.Connection, today: date) -> list[tuple[int, str, str]]:
    """(member_id, title, body): each school child their own day, the parents every child's.

    The body's first line is a short summary (what the phone shows); then sections with a
    heading line ending in ":" and items starting with "• ", children under "## Name"."""
    out, sections, summary = [], [], []
    day = _say(next_school_day(today))
    for child in _school_children(conn):
        counts, lines = _child_school(conn, child["id"], today)
        if lines:
            out.append((child["id"], f"Škola – {day}", f"{counts[:1].upper()}{counts[1:]}.\n\n" + "\n".join(lines)))
            sections.append(f"## {child['who']}\n" + "\n".join(lines))
            summary.append(f"{child['who']}: {counts}")
    since = (datetime.combine(today, datetime.min.time()) - timedelta(days=1)).isoformat(timespec="minutes")
    general = conn.execute("SELECT author, recipient, text FROM school_events WHERE member_id IS NULL "
                           "AND kind = 'message' AND ts >= ? ORDER BY ts", (since,)).fetchall()
    if general:
        sections.append("## Pre rodičov a celú školu\n" + "\n".join(
            f"• {m['author']}: {_clean(m['text'], MESSAGE_CHARS)}" for m in general))
        summary.append(_count(len(general), "správa pre rodičov", "správy pre rodičov", "správ pre rodičov"))
    if sections:
        for parent in (m for m in _members(conn) if m["role"] == "parent"):
            out.append((parent["id"], f"Škola – deti, {day}", " · ".join(summary) + "\n\n" + "\n\n".join(sections)))
    return out


def _years(n: int) -> str:
    return "rok" if n == 1 else "roky" if 2 <= n <= 4 else "rokov"


def birthday_notices(conn: sqlite3.Connection, today: date, ahead: bool) -> list[tuple[int, str, str]]:
    """Tomorrow's (ahead) or today's birthdays: a reminder to everyone else, a wish to the one."""
    day = today + timedelta(days=1 if ahead else 0)
    members = _members(conn)
    out = []
    for m in members:
        if not m["birth_date"]:
            continue
        born = date.fromisoformat(m["birth_date"])
        if (born.month, born.day) != (day.month, day.day):
            continue
        years = day.year - born.year
        when = "Zajtra" if ahead else "Dnes"
        for other in members:
            if other["id"] == m["id"]:
                if not ahead:
                    out.append((m["id"], "Všetko najlepšie! 🎂",
                                f"{m['who']}, všetko najlepšie k {years}. narodeninám praje celá rodina aj Zizi!"))
                continue
            out.append((other["id"], f"{when} má narodeniny {m['who']}",
                        f"{when} ({_say(day)}) má {m['who']} {years}. narodeniny."
                        + (" Nezabudni na darček alebo prianie." if ahead else " Nezabudni zablahoželať!")))
    return out


def calendar_notices(conn: sqlite3.Connection, today: date) -> list[tuple[int, str, str]]:
    """Tomorrow's entries to the people they concern (everyone when they name nobody)."""
    tomorrow = today + timedelta(days=1)
    events = [e for e in family_calendar.occurrences(conn, tomorrow, tomorrow)
              if e["kind"] != "birthday" and e["start"] == tomorrow.isoformat()]
    if not events:
        return []
    everyone = [m["id"] for m in _members(conn)]
    per_member: dict[int, list[str]] = {}
    for e in events:
        text = (f"{e['start_time']} " if e["start_time"] else "") + e["title"] + (f" ({e['place']})" if e["place"] else "")
        for member in e["members"] or everyone:
            per_member.setdefault(member, []).append(text)
    return [(m, f"Zajtra – {_say(tomorrow)}", "Plány na zajtra: " + "; ".join(items) + ".")
            for m, items in per_member.items()]


def holiday_notices(conn: sqlite3.Connection, today: date) -> list[tuple[int, str, str]]:
    """School holidays starting in a week, to everyone."""
    out = []
    for title, start, end in holidays.starting_in(conn, today, 7):
        text = f"{title} začínajú o týždeň: {_say(start)}" + (f" až {_say(end)}." if end != start else ".")
        out += [(m["id"], f"O týždeň: {title}", text) for m in _members(conn)]
    return out


def compose(conn: sqlite3.Connection, rule: str, today: date) -> list[tuple[int, str, str]]:
    if rule in ("school", "school_weekend"):
        return school_notices(conn, today)
    if rule in ("birthday_before", "birthday_day"):
        return birthday_notices(conn, today, ahead=rule == "birthday_before")
    if rule == "calendar":
        return calendar_notices(conn, today)
    if rule == "holidays":
        return holiday_notices(conn, today)
    return []


def store(conn: sqlite3.Connection, member_id: int, kind: str, title: str, body: str) -> int:
    return conn.execute("INSERT INTO notices (member_id, kind, title, body, created_at) VALUES (?, ?, ?, ?, ?)",
                        (member_id, kind, title, body, now())).lastrowid
