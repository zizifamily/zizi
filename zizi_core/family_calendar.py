"""The family calendar: plans, holidays and celebrations the family keeps, plus birthdays.

The app shows it month by month, and Zizi gets the entries a question is about (a date,
the weekend, "kedy ideme na dovolenku?") as finished lines with the weekday and the
distance from today worked out here. Everyone sees the whole calendar; a parent may change
any entry, a child only their own, a shared room device none.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import date, timedelta

from . import dates
from .db import now
from .identity import Identity
from .memory import _DEACCENT

KINDS = {"activity": "aktivita", "vacation": "dovolenka", "celebration": "oslava", "school": "škola", "other": "iné"}
RECURRENCES = {None: "", "weekly": "každý týždeň", "yearly": "každý rok"}
AHEAD_DAYS = 30
SEARCH_DAYS = 365
MAX_LINES = 25

_TRIGGERS = ("kalendar", "planuj", "naplanov", "plan ", "plany", "planoch", "dovolenk", "prazdnin", "vylet", "akci",
             "aktivit", "kruzok", "kruzk", "trening", "zapas", "koncert", "oslav", "narodenin", "meniny", "svadb",
             "navstev", "program", "co mame", "co nas caka", "kedy ide", "kedy ideme", "kedy mame", "kedy je", "kedy bude",
             "kam ideme", "vikend", "tento tyzden", "buduci tyzden", "tento mesiac", "buduci mesiac", "volno", "dovolen")
_RANGE_WORDS = ("vikend", "tyzd", "mesiac")
_KIND_WORDS = (("vacation", ("dovolenk", "dovolen", "prazdnin", "vylet", "chata", "chalup", "more ", "hory")),
               ("celebration", ("narodenin", "oslav", "meniny", "svadb", "krstin", "vyroci")),
               ("school", ("skol", "test", "pisomk", "rodicovsk", "triedn", "zus", "skolsk")),
               ("activity", ("kruzok", "kruzk", "trening", "zapas", "koncert", "divadl", "kino", "plavan", "tanec",
                             "futbal", "hokej", "lekar", "zubar", "navstev")))
_ADD_RE = re.compile(r"\b(zapis|zapis\w*|pridaj|pridat|daj|vloz|uloz|poznac|zaznac)\w*\b.{0,40}?\bkalendar\w*")
_TIME_RE = re.compile(r"\b(?:o|od|na)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(?:hod\w*|h\b)?|\b(\d{1,2})[:.](\d{2})\b")
_UNTIL_TIME_RE = re.compile(r"\bdo\s+(\d{1,2})[:.](\d{2})\b")
_WEEKLY_RE = re.compile(r"\bkazd[yuae]\w*\s+(pondel|utor|stred|stvrt|piat|sobot|nedel)")


def _plain(text: str) -> str:
    return (text or "").lower().translate(_DEACCENT)


def _members(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, name, COALESCE(display_name, name) AS who, role, relation, birth_date FROM members "
                        "ORDER BY id").fetchall()


def _ids(text: str) -> list[int]:
    return [int(i) for i in (text or "").strip(",").split(",") if i]


def can_edit(who: Identity | None, row) -> bool:
    if who is None or who.assurance != "high":
        return False
    return who.role == "parent" or (row is None or row["created_by"] == who.member_id)


# ---------- occurrences ----------

def _span(row) -> int:
    end = date.fromisoformat(row["end_date"]) if row["end_date"] else date.fromisoformat(row["start_date"])
    return max(0, (end - date.fromisoformat(row["start_date"])).days)


def _starts(row, first: date, last: date) -> list[date]:
    """Days in [first - span, last] on which an occurrence of the entry starts."""
    start, span = date.fromisoformat(row["start_date"]), _span(row)
    until = date.fromisoformat(row["until"]) if row["until"] else None
    lo = first - timedelta(days=span)
    if row["recurrence"] == "weekly":
        if start > last:
            return []
        skip = max(0, (lo - start).days // 7)
        out, d = [], start + timedelta(days=7 * skip)
        while d <= last and (until is None or d <= until):
            if d >= lo:
                out.append(d)
            d += timedelta(days=7)
        return out
    if row["recurrence"] == "yearly":
        out = []
        for year in range(max(start.year, lo.year), last.year + 1):
            d = _in_year(start, year)
            if lo <= d <= last and (until is None or d <= until):
                out.append(d)
        return out
    return [start] if lo <= start <= last else []


def _in_year(day: date, year: int) -> date:
    try:
        return day.replace(year=year)
    except ValueError:       # 29 February in a common year
        return date(year, 3, 1)


def occurrences(conn: sqlite3.Connection, first: date, last: date) -> list[dict]:
    """Every entry and birthday touching [first, last], sorted by start; each with its own dates."""
    people = {m["id"]: m["who"] for m in _members(conn)}
    out = []
    for row in conn.execute("SELECT * FROM calendar_events WHERE deleted_at IS NULL"):
        span = _span(row)
        for start in _starts(row, first, last):
            out.append({"id": row["id"], "title": row["title"], "kind": row["kind"],
                        "start": start.isoformat(), "end": (start + timedelta(days=span)).isoformat(),
                        "start_time": row["start_time"], "end_time": row["end_time"],
                        "recurrence": row["recurrence"], "until": row["until"],
                        "members": _ids(row["members"]), "who": [people[i] for i in _ids(row["members"]) if i in people],
                        "place": row["place"], "notes": row["notes"], "created_by": row["created_by"],
                        "first_start": row["start_date"], "first_end": row["end_date"]})
    for m in _members(conn):
        if not m["birth_date"]:
            continue
        born = date.fromisoformat(m["birth_date"])
        for year in range(first.year, last.year + 1):
            d = _in_year(born, year)
            if first <= d <= last and d > born:
                years = year - born.year
                out.append({"id": None, "title": f"Narodeniny – {m['who']} ({years} {_years(years)})",
                            "kind": "birthday", "start": d.isoformat(), "end": d.isoformat(), "start_time": None,
                            "end_time": None, "recurrence": "yearly", "members": [m["id"]], "who": [m["who"]],
                            "place": "", "notes": ""})
    out.sort(key=lambda e: (e["start"], e["start_time"] or "", e["title"]))
    return out


def _years(n: int) -> str:
    return "rok" if n == 1 else "roky" if 2 <= n <= 4 else "rokov"


# ---------- changes ----------

def _clean(data: dict, members: set[int]) -> dict:
    """Validated fields of an entry; raises ValueError with a message for the family."""
    title = " ".join(str(data.get("title") or "").split())[:120]
    if not title:
        raise ValueError("Chýba názov.")
    kind = data.get("kind") or "other"
    if kind not in KINDS:
        raise ValueError("Neznámy druh udalosti.")
    try:
        start = date.fromisoformat(str(data.get("start_date") or ""))
        end = date.fromisoformat(data["end_date"]) if data.get("end_date") else None
        until = date.fromisoformat(data["until"]) if data.get("until") else None
    except ValueError:
        raise ValueError("Dátum nie je platný.") from None
    if end and end < start:
        raise ValueError("Koniec je skôr ako začiatok.")
    times = []
    for key in ("start_time", "end_time"):
        value = data.get(key) or None
        if value and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError("Čas nie je platný.")
        times.append(value)
    recurrence = data.get("recurrence") or None
    if recurrence not in RECURRENCES:
        raise ValueError("Neznáme opakovanie.")
    chosen = sorted({int(i) for i in data.get("members") or [] if int(i) in members})
    return {"title": title, "kind": kind, "start_date": start.isoformat(),
            "end_date": end.isoformat() if end and end != start else None,
            "start_time": times[0], "end_time": times[1] if times[0] else None,
            "recurrence": recurrence, "until": until.isoformat() if until and recurrence else None,
            "members": "," + ",".join(map(str, chosen)) + "," if chosen else "",
            "place": " ".join(str(data.get("place") or "").split())[:120],
            "notes": str(data.get("notes") or "").strip()[:1000]}


def save(conn: sqlite3.Connection, who: Identity, data: dict) -> int:
    members = {m["id"] for m in _members(conn)}
    fields = _clean(data, members)
    if data.get("id"):
        row = conn.execute("SELECT * FROM calendar_events WHERE id = ? AND deleted_at IS NULL",
                           (int(data["id"]),)).fetchone()
        if row is None:
            raise ValueError("Udalosť sa nenašla.")
        if not can_edit(who, row):
            raise PermissionError("Túto udalosť môže zmeniť rodič alebo ten, kto ju zapísal.")
        conn.execute(f"UPDATE calendar_events SET {', '.join(f'{k} = ?' for k in fields)}, updated_at = ? WHERE id = ?",
                     (*fields.values(), now(), row["id"]))
        return row["id"]
    if not can_edit(who, None):
        raise PermissionError("Na tomto zariadení sa kalendár nedá meniť.")
    cur = conn.execute(f"INSERT INTO calendar_events ({', '.join(fields)}, created_by, created_at, updated_at) "
                       f"VALUES ({', '.join('?' * len(fields))}, ?, ?, ?)",
                       (*fields.values(), who.member_id, now(), now()))
    return cur.lastrowid


def remove(conn: sqlite3.Connection, who: Identity, event_id: int) -> None:
    row = conn.execute("SELECT * FROM calendar_events WHERE id = ? AND deleted_at IS NULL", (event_id,)).fetchone()
    if row is None:
        raise ValueError("Udalosť sa nenašla.")
    if not can_edit(who, row):
        raise PermissionError("Túto udalosť môže odstrániť rodič alebo ten, kto ju zapísal.")
    conn.execute("UPDATE calendar_events SET deleted_at = ? WHERE id = ?", (now(), event_id))


# ---------- what Zizi is told ----------

def _upcoming_month(month: int, today: date) -> tuple[date, date]:
    year = today.year if month >= today.month else today.year + 1
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def asked_range(plain: str, today: date) -> tuple[date, date] | None:
    """The days a question is about, or None when it names none."""
    days = [d for d, _ in dates._dates_in(plain, today) + dates._holidays_in(plain, today)]
    days += [today + timedelta(days=s) for w, s in dates._RELATIVE.items() if re.search(rf"\b{w}\b", plain)]
    for weekday in dates._weekdays_in(plain):
        days.append(today + timedelta(days=(weekday - today.weekday()) % 7))
    next_ = "buduc" in plain or "dalsi" in plain
    if "vikend" in plain:
        saturday = today + timedelta(days=(5 - today.weekday()) % 7 + (7 if next_ else 0))
        if today.weekday() == 6 and not next_:
            saturday = today - timedelta(days=1)
        days += [saturday, saturday + timedelta(days=1)]
    elif "tyzd" in plain and not dates._SHIFT_RE.search(plain):
        monday = today - timedelta(days=today.weekday()) + timedelta(days=7 if next_ else 0)
        days += [max(monday, today), monday + timedelta(days=6)]
    elif "mesiac" in plain and not dates._SHIFT_RE.search(plain):
        first = date(today.year, today.month, 1)
        if next_:
            first = (first + timedelta(days=32)).replace(day=1)
        days += [max(first, today), first.replace(day=calendar.monthrange(first.year, first.month)[1])]
    if not days:
        for i, stem in enumerate(dates._MONTH_STEMS):
            if re.search(rf"\b(v|vo|cez|na|do|zaciatkom|koncom)\s+{stem}", plain):
                days += list(_upcoming_month(i + 1, today))
    return (min(days), max(days)) if days else None


def is_calendar_question(plain: str) -> bool:
    return any(w in plain for w in _TRIGGERS)


def _when(e: dict, today: date) -> str:
    start, end = date.fromisoformat(e["start"]), date.fromisoformat(e["end"])
    text = dates.say(start)
    if e["start_time"]:
        text += f" o {e['start_time']}" + (f"–{e['end_time']}" if e["end_time"] else "")
    if end != start:
        text += f" až {dates.say(end)}"
    if start <= today <= end and end != start:
        return text + " (práve prebieha)"
    return text + f" ({dates._distance(start, today)})"


def _line(e: dict, today: date) -> str:
    extra = [", ".join(e["who"]) if e["who"] and e["kind"] != "birthday" else ""]
    extra += [e["place"], RECURRENCES.get(e["recurrence"], "") if e["kind"] != "birthday" else "", e["notes"][:200]]
    detail = "; ".join(x for x in extra if x)
    return f"{_when(e, today)} – {e['title']}" + (f" ({detail})" if detail else "")


def lines(conn: sqlite3.Connection, text: str, today: date) -> list[str]:
    """Calendar entries the question is about, as finished lines; [] when it is not about plans."""
    plain = _plain(text)
    asked = asked_range(plain, today)
    if not asked and not is_calendar_question(plain):
        return []
    first, last = asked or (today, today + timedelta(days=AHEAD_DAYS))
    found = [e for e in occurrences(conn, first, last) if asked or e["end"] >= today.isoformat()]
    # "Kedy ideme do Tatier?" – an entry named in the question, even far ahead.
    stems = {w[:5] for w in re.findall(r"\w+", plain) if len(w) >= 5}
    seen = {(e["id"], e["start"]) for e in found}
    for e in occurrences(conn, today, today + timedelta(days=SEARCH_DAYS)):
        words = {w[:5] for w in re.findall(r"\w+", _plain(f"{e['title']} {e['place']} {e['notes']}")) if len(w) >= 5}
        if (e["id"], e["start"]) not in seen and stems & words and e["kind"] != "birthday":
            found.append(e)
            seen.add((e["id"], e["start"]))
            if e["recurrence"]:
                break
    span = f"{first.day}.{first.month}.–{last.day}.{last.month}.{last.year}"
    how = ("Do kalendára zapisuje aplikácia, keď človek napíše vetu ako „zapíš do kalendára 13.12. o 17:00 koncert“, "
           "alebo ho pridá v Kalendári v menu; ty nič nezapisuj a netvrď, že si zapísala.")
    if not found:
        return [f"Rodinný kalendár na {span}: nič zapísané (povedz to tak; nič si nevymýšľaj).", how]
    head = f"Rodinný kalendár ({span}; zapísané plány a narodeniny – ber ich ako fakt, nič nepridávaj):"
    return [head] + [_line(e, today) for e in found[:MAX_LINES]] + [how]


# ---------- entries from the chat ----------

def wants_add(plain: str) -> bool:
    return bool(_ADD_RE.search(plain))


def _named_members(conn: sqlite3.Connection, plain: str) -> list[int]:
    ids = []
    for m in _members(conn):
        stems = {_plain(n)[:4] for n in (m["name"], m["who"]) if n}
        if any(re.search(rf"\b{s}", plain) for s in stems):
            ids.append(m["id"])
    if re.search(r"\b(mam|mamin|mamk)", plain):
        ids += [m["id"] for m in _members(conn) if m["role"] == "parent" and _plain(m["relation"] or "").startswith(("mam", "matk"))]
    return sorted(set(ids))


def parse_add(conn: sqlite3.Connection, message: str, today: date) -> dict | None:
    """Fields of an entry from "zapíš do kalendára 13.12. o 17:00 vianočný koncert Emy"; None
    when no date is in it."""
    plain = _plain(message)
    rest = message
    found = [d for d, _ in dates._dates_in(plain, today)]
    found += [today + timedelta(days=s) for w, s in dates._RELATIVE.items() if re.search(rf"\b{w}\b", plain)]
    weekly = _WEEKLY_RE.search(plain)
    weekdays = dates._weekdays_in(plain)
    if not found and weekdays:
        found.append(today + timedelta(days=(weekdays[0] - today.weekday()) % 7))
    if not found:
        return None
    start, end = min(found), max(found)
    time_match = _TIME_RE.search(_strip_dates(plain))
    start_time = end_time = None
    if time_match:
        hour = int(time_match.group(1) or time_match.group(3))
        minute = int(time_match.group(2) or time_match.group(4) or 0)
        if hour < 24 and minute < 60:
            start_time = f"{hour:02d}:{minute:02d}"
        until = _UNTIL_TIME_RE.search(plain)
        if until and int(until.group(1)) < 24:
            end_time = f"{int(until.group(1)):02d}:{until.group(2)}"
    kind = next((k for k, words in _KIND_WORDS if any(w in plain for w in words)), "other")
    return {"title": _title(rest), "kind": kind, "start_date": start.isoformat(),
            "end_date": end.isoformat() if end != start else None, "start_time": start_time, "end_time": end_time,
            "recurrence": "weekly" if weekly else None, "members": _named_members(conn, plain), "place": "", "notes": ""}


def _strip_dates(plain: str) -> str:
    plain = dates._DATE_RE.sub(" ", plain)
    return dates._NAMED_DATE_RE.sub(" ", plain)


def _title(message: str) -> str:
    """What is left of the message once the command, dates and times are taken out."""
    text = re.sub(r"(?i)\b(prosím|prosim|zizi)\b[,!]?", " ", message)
    text = re.sub(r"(?i)\b(zapíš|zapis|zapísať|pridaj|pridať|daj|vlož|vloz|ulož|poznač|zaznač)\w*\b(\s+(mi|nám|nam|to|si))?"
                  r"(\s+(do|v|na))?\s+(rodinn\w+\s+)?kalend[aá]r\w*[:,]?", " ", text)
    text = re.sub(r"(?i)\b(od|do)\s+(?=\d{1,2}\.)", " ", text)   # "od 27.12. do 2.1."
    text = dates._DATE_RE.sub(" ", text)
    text = re.sub(r"(?i)\b\d{1,2}\.?\s+(januára|februára|marca|apríla|mája|júna|júla|augusta|septembra|októbra|"
                  r"novembra|decembra)\w*(\s+\d{4})?", " ", text)
    text = re.sub(r"(?i)\b(o|od|do|na)\s+\d{1,2}([:.]\d{2})?\s*(hod\w*|h\b)?", " ", text)
    text = re.sub(r"(?i)\b\d{1,2}[:.]\d{2}\b", " ", text)
    text = re.sub(r"(?i)\b(dnes|zajtra|pozajtra|každ\w+\s+\w+|v\s+(pondelok|utorok|stredu|štvrtok|piatok|sobotu|nedeľu)|"
                  r"cez\s+víkend)\b", " ", text)
    text = re.sub(r"(?i)^\s*(od|do|a|že|ze|-|–|:)\s+|\s+(od|do|a|-|–)\s*$", " ", " ".join(text.split()))
    text = " ".join(text.split()).strip(" ,.:;-–")
    return (text[:1].upper() + text[1:]) if text else "Udalosť"


def describe(conn: sqlite3.Connection, fields: dict, today: date) -> str:
    people = {m["id"]: m["who"] for m in _members(conn)}
    e = {**fields, "start": fields["start_date"], "end": fields["end_date"] or fields["start_date"],
         "who": [people[i] for i in fields["members"] if i in people]}
    parts = [_when(e, today).rsplit(" (", 1)[0], e["title"]]
    if e["who"]:
        parts.append(", ".join(e["who"]))
    if fields["recurrence"]:
        parts.append(RECURRENCES[fields["recurrence"]])
    parts.append(KINDS[fields["kind"]])
    return " – ".join(parts[:2]) + (f" ({'; '.join(parts[2:])})" if parts[2:] else "")


_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def add_from_chat(conn: sqlite3.Connection, who: Identity | None, title: str, when: str, today: date,
                  people: list[str] | None = None, place: str = "") -> tuple[bool, str]:
    """An entry Zizi was asked to write (the zizi_calendar_add tool): (saved, how it reads).

    The model passes the date in words ("v piatok o 17:00", "13.12.", "od 27.12. do 2.1.");
    the days are worked out here, never by the model."""
    if not can_edit(who, None):
        raise PermissionError("Na tomto zariadení sa do kalendára zapisovať nedá.")
    when = _ISO_RE.sub(lambda m: f"{int(m[3])}.{int(m[2])}.{m[1]}", when or "")
    fields = parse_add(conn, when, today)
    if fields is None:
        raise ValueError("Chýba dátum, napríklad 13.12., zajtra alebo v piatok.")
    if date.fromisoformat(fields["start_date"]) < today:
        raise ValueError("Ten dátum už bol.")
    title = " ".join(str(title or "").split()).strip(" .")
    plain = _plain(f"{title} {when}")
    fields.update(title=title[:1].upper() + title[1:], place=" ".join(str(place or "").split()),
                  kind=next((k for k, words in _KIND_WORDS if any(w in plain for w in words)), "other"),
                  members=_named_members(conn, _plain(" ".join(people or []) or title)))
    return _write_once(conn, who, fields, today)


def add_command(conn: sqlite3.Connection, who: Identity | None, message: str, today: date,
                retitle=None) -> tuple[bool, str] | None:
    """"Zapíš do kalendára 13.12. o 17:00 koncert": written by the app itself, whichever model
    answers; None when the message is not such a command or names no date (the model then
    takes the date from the conversation). *retitle* turns the title, read from a Slovak
    version of the message, back into the speaker's language."""
    if not wants_add(_plain(message)):
        return None
    fields = parse_add(conn, message, today)
    if fields is None or date.fromisoformat(fields["start_date"]) < today:
        return None
    if not can_edit(who, None):
        raise PermissionError("Na tomto zariadení sa do kalendára zapisovať nedá.")
    if retitle:
        fields["title"] = retitle(fields["title"]) or fields["title"]
    return _write_once(conn, who, fields, today)


def _write_once(conn: sqlite3.Connection, who: Identity | None, fields: dict, today: date) -> tuple[bool, str]:
    """(saved, how it reads); an entry with the same title on the same day is not written twice."""
    for row in conn.execute("SELECT title FROM calendar_events WHERE start_date = ? AND deleted_at IS NULL",
                            (fields["start_date"],)):
        old, new = _plain(row["title"]), _plain(fields["title"])
        if old and new and (old in new or new in old):
            return False, describe(conn, fields, today)
    save(conn, who, fields)
    return True, describe(conn, fields, today)
