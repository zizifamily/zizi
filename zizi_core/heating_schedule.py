"""Heating programs: at set times Zizi sets a room's thermostat to a fixed temperature.

The TRIVOLT thermostats keep their own week program only in the Smart Life app, so Zizi
runs the program itself: a parent says "v obývačke o 23:00 o stupeň nižšie a späť o 6:00",
the app turns that into fixed points (23:00 → 18 °C, 6:00 → 19 °C, from today's setting),
asks to confirm and stores them. Every minute the app applies each room's latest point
that is due and not yet applied, so a manual change lasts until the next point and a
point missed while the Mac was off is applied once it is back.

A parent can also leave the program out for a while ("vynechaj program cez víkend"): during
the pause nothing is applied, and when it ends the room's latest point is applied as usual.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta

from . import settings
from .dates import _NUMBER, _NUMBERS, _WEEKDAY_STEMS
from .db import now

DAYS_TEXT = {"all": "každý deň", "workdays": "v pracovné dni", "weekend": "cez víkend"}
RETRY_MINUTES = 5

_TIME = re.compile(r"\b(\d{1,2})[:.](\d{2})\b|\bo\s+(\d{1,2})\s*(hod\w*|rano|vecer|v noci|v noc)")
_BACK = ("spat", "naspat", "povodn", "normal", "naspät")
_LOWER = ("nizs", "zniz", "menej", "chladnejs", "dole")
_HIGHER = ("vyss", "zvys", "viac", "teplejs", "hore")
_COUNT = {"jeden": 1, "jedna": 1, "jednu": 1, "stupen": 1, "dva": 2, "dve": 2, "tri": 3, "styri": 4, "pat": 5}
_DELETE = ("zrus", "vymaz", "zmaz", "odstran", "vypni", "zastav")
_LIST = ("ake", "aky", "aku", "zoznam", "ukaz", "mam", "bezi", "beza", "su ")
_PAUSE = ("vynech", "preskoc", "pozastav", "nespust", "vypni", "zastav", "prerus")
_RESUME = ("obnov", "zapni", "spusti", "pokracuj", "znova")
_FOR_DAYS = re.compile(rf"\bna\s+(?:{_NUMBER}\s+)?(den|dni|dna|tyzden)\b")
PAUSE_KEY = "heating.pause"
_WEEKDAY_TO = ("pondelok", "utorok", "stredu", "štvrtok", "piatok", "sobotu", "nedeľu")


def _clock(match: re.Match) -> str | None:
    if match.group(1) is not None:
        hour, minute = int(match.group(1)), int(match.group(2))
    else:
        hour, minute, part = int(match.group(3)), 0, match.group(4)
        if part == "vecer" and hour < 12:
            hour += 12
        elif part.startswith("v noc") and 8 <= hour < 12:
            hour += 12
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


def has_time(plain: str) -> bool:
    return bool(_TIME.search(plain))


def _change(clause: str) -> tuple[str, int] | None:
    """("target", n), ("delta", ±n) or ("back", 0) for one clause of a program request."""
    clause = _TIME.sub(" ", clause)
    absolute = re.search(r"\bna\s+(\d{1,2})\b", clause)
    if absolute:
        return "target", int(absolute.group(1))
    lower = any(re.search(rf"\b{w}", clause) for w in _LOWER)
    if lower or any(re.search(rf"\b{w}", clause) for w in _HIGHER):
        count = re.search(r"\bo\s+(\d{1,2}|" + "|".join(_COUNT) + r")\b", clause)
        n = 1 if not count else int(count.group(1)) if count.group(1).isdigit() else _COUNT[count.group(1)]
        return "delta", -n if lower else n
    if any(re.search(rf"\b{w}", clause) for w in _BACK):
        return "back", 0
    return None


def days_in(plain: str) -> str:
    if "pracovn" in plain or "cez tyzden" in plain:
        return "workdays"
    if "vikend" in plain:
        return "weekend"
    return "all"


def parse(plain: str) -> list[tuple[str, tuple[str, int]]] | None:
    """[(HH:MM, change)] for every time in the message, or None when one has no clear change.

    Each clause ("…, a …") carries its own time and change; "od 23:00 do 6:00 o stupeň
    nižšie" lowers at the first time and goes back at the second."""
    points = []
    for clause in re.split(r",|;|\ba\b|\bpotom\b|\bnasledne\b", plain):
        times = [t for t in (_clock(m) for m in _TIME.finditer(clause)) if t]
        if not times:
            continue
        change = _change(clause)
        if len(times) == 2 and re.search(r"\bod\b", clause) and re.search(r"\bdo\b", clause) and change \
                and change[0] != "back":
            points += [(times[0], change), (times[1], ("back", 0))]
            continue
        if change is None:
            return None
        points += [(t, change) for t in times]
    return points or None


def resolve(points, base: int) -> list[tuple[str, int]]:
    """Fixed temperatures from today's setting `base` (a fixed value, so the night does not
    keep lowering from whatever was set by hand meanwhile)."""
    out = []
    for at, (kind, value) in sorted(points):
        out.append((at, value if kind == "target" else base + value if kind == "delta" else base))
    return out


def active(conn: sqlite3.Connection, room: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM heating_schedules WHERE deleted_at IS NULL"
    rows = conn.execute(sql + (" AND room = ?" if room else "") + " ORDER BY room, at", (room,) if room else ()).fetchall()
    return rows


def describe(rows) -> str:
    """"Obyvacka: každý deň 06:00 → 19 °C, 23:00 → 18 °C" per room."""
    by_room: dict[str, list[str]] = {}
    for r in rows:
        by_room.setdefault(r["room"], []).append((r["days"], r["at"], r["target"]))
    parts = []
    for room, points in by_room.items():
        by_days: dict[str, list[str]] = {}
        for days, at, target in sorted(points, key=lambda p: p[1]):
            by_days.setdefault(days, []).append(f"{_hour(at)} → {target} °C")
        parts.append(f"{room}: " + "; ".join(f"{DAYS_TEXT[d]} {', '.join(p)}" for d, p in by_days.items()))
    return " | ".join(parts)


def _hour(at: str) -> str:
    return at.lstrip("0") if not at.startswith("00") else at[1:]


def _runs_on(days: str, day: datetime) -> bool:
    return days == "all" or (days == "workdays") == (day.weekday() < 5)


def _last_due(row, when: datetime) -> datetime | None:
    hour, minute = map(int, row["at"].split(":"))
    for back in range(8):
        day = (when - timedelta(days=back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day <= when and _runs_on(row["days"], day):
            return day
    return None


def due(conn: sqlite3.Connection, when: datetime) -> list[tuple[sqlite3.Row, str]]:
    """Per room, its latest point that is due and not yet applied: (row, due time)."""
    latest: dict[str, tuple[datetime, sqlite3.Row]] = {}
    pause_now = current_pause(conn, when)
    for row in active(conn):
        if _paused(pause_now, row["room"], when):
            continue
        at = _last_due(row, when)
        if at and (row["room"] not in latest or at > latest[row["room"]][0]):
            latest[row["room"]] = (at, row)
    return [(row, at.isoformat(timespec="minutes")) for at, row in latest.values()
            if row["last_due"] != at.isoformat(timespec="minutes")]


def add(conn: sqlite3.Connection, room: str, points: list[tuple[str, int]], days: str, by: int | None,
        when: datetime) -> None:
    """Store a room's new points in place of its old ones for the same days; the point now
    in force counts as applied, so saving changes nothing until the next one."""
    conn.execute("UPDATE heating_schedules SET deleted_at = ? WHERE room = ? AND days = ? AND deleted_at IS NULL",
                 (now(), room, days))
    for at, target in points:
        conn.execute("INSERT INTO heating_schedules (room, at, days, target, created_by, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (room, at, days, target, by, now()))
    for row, at in due(conn, when):
        if row["room"] == room:
            conn.execute("UPDATE heating_schedules SET last_due = ? WHERE room = ? AND deleted_at IS NULL",
                         (at, room))


def remove(conn: sqlite3.Connection, rooms: list[str]) -> int:
    marks = ",".join("?" * len(rooms))
    return conn.execute(f"UPDATE heating_schedules SET deleted_at = ? WHERE deleted_at IS NULL AND room IN ({marks})",
                        (now(), *rooms)).rowcount


def _midnight(day: datetime) -> datetime:
    return day.replace(hour=0, minute=0, second=0, microsecond=0)


def _short(day: datetime) -> str:
    return f"{_WEEKDAY_TO[day.weekday()]} {day.day}.{day.month}."


def pause_period(plain: str, when: datetime) -> tuple[datetime, datetime, str] | None:
    """When a pause asked for in *plain* starts and ends, and how to say it; None without a period."""
    today = _midnight(when)
    if "vikend" in plain:
        saturday = today + timedelta(days=5 - today.weekday()) if today.weekday() < 5 else when
        monday = today + timedelta(days=7 - today.weekday())
        first = "teraz" if saturday == when else f"od soboty {saturday.day}.{saturday.month}."
        return saturday, monday, f"cez víkend ({first} do pondelka {monday.day}.{monday.month}. 0:00)"
    if re.search(r"\bzajtra\b", plain):
        start = today + timedelta(days=1)
        return start, start + timedelta(days=1), f"zajtra ({start.day}.{start.month}.)"
    if found := _FOR_DAYS.search(plain):
        count = found.group(1)
        n = 7 if found.group(2) == "tyzden" and not count else \
            (int(count) if count and count.isdigit() else _NUMBERS.get(count, 1)) * (7 if found.group(2) == "tyzden" else 1)
        end = today + timedelta(days=n)
        return when, end, f"do {_short(end)} 0:00"
    if found := re.search(r"\bdo\s+(\w+)", plain):
        for index, stems in enumerate(_WEEKDAY_STEMS):
            if found.group(1).startswith(stems):
                end = today + timedelta(days=(index - today.weekday() - 1) % 7 + 1)
                return when, end, f"do {_short(end)} 0:00"
    if re.search(r"\bdnes\b", plain):
        return when, today + timedelta(days=1), "dnes (do polnoci)"
    return None


def wants_pause(plain: str, when: datetime) -> tuple[datetime, datetime, str] | None:
    if "program" not in plain or not any(re.search(rf"\b{w}", plain) for w in _PAUSE) or has_time(plain):
        return None
    return pause_period(plain, when)


def wants_resume(plain: str) -> bool:
    return "program" in plain and any(re.search(rf"\b{w}", plain) for w in _RESUME) and not has_time(plain)


def pause(conn: sqlite3.Connection, start: datetime, end: datetime, rooms: list[str] | None) -> None:
    settings.put(conn, {PAUSE_KEY: json.dumps({"from": start.isoformat(timespec="minutes"),
                                               "until": end.isoformat(timespec="minutes"), "rooms": rooms})})


def current_pause(conn: sqlite3.Connection, when: datetime) -> dict | None:
    """The pause not yet over at *when* (it may start later), or None."""
    try:
        found = json.loads(settings.get(conn, PAUSE_KEY) or "null")
    except ValueError:
        return None
    return found if found and found["until"] > when.isoformat(timespec="minutes") else None


def end_pause(conn: sqlite3.Connection) -> None:
    settings.put(conn, {PAUSE_KEY: ""})


def _paused(found: dict | None, room: str, when: datetime) -> bool:
    return bool(found) and found["from"] <= when.isoformat(timespec="minutes") < found["until"] \
        and (not found["rooms"] or room in found["rooms"])


def describe_pause(found: dict | None) -> str:
    if not found:
        return ""
    start, end = datetime.fromisoformat(found["from"]), datetime.fromisoformat(found["until"])
    rooms = ", ".join(found["rooms"]) if found["rooms"] else "všetky miestnosti"
    return (f"Program je vynechaný ({rooms}) od {_short(start)} {start:%H:%M} do {_short(end)} {end:%H:%M}; "
            "potom sa nastaví teplota podľa programu.")


def applied(conn: sqlite3.Connection, row_id: int, at: str, result: str) -> None:
    conn.execute("UPDATE heating_schedules SET last_due = ?, last_result = ? WHERE id = ?", (at, result, row_id))


def wants_list(plain: str) -> bool:
    return "program" in plain and any(w in plain for w in _LIST) and not has_time(plain)


def wants_delete(plain: str) -> bool:
    return "program" in plain and any(re.search(rf"\b{w}", plain) for w in _DELETE)
