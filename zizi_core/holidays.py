"""School holidays and public holidays of the family's country (and region) in the calendar.

The parents pick the country and region in the settings; Zizi takes the dates from the
OpenHolidays API (openholidaysapi.org, free, no key), writes them into the family calendar
and updates them at the start of each month, 18 months ahead. Her own entries carry
source "holidays:<id>", so an update changes or removes only those. In the conversation
they come as a "Prázdniny a sviatky" line, and the timetable knows there is no school.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import urllib.parse
import urllib.request
from datetime import date, timedelta

from . import settings
from .dates import easter, orthodox_easter
from .db import now
from .family import _DAYS, _MONTHS

log = logging.getLogger("zizi_core.holidays")

API = "https://openholidaysapi.org"
LANGUAGE = "SK"                 # names in Slovak where the source has them
AHEAD_DAYS = 548                # about 18 months
TELL_DAYS = 45                  # holidays this close come into every conversation
SOURCE = "holidays:"
COUNTRY, REGION, SYNCED = "holidays.country", "holidays.region", "holidays.synced"


def _get(path: str, **params) -> list[dict]:
    url = f"{API}/{path}?" + urllib.parse.urlencode({k: v for k, v in params.items() if v})
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "zizi"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _name(names: list[dict]) -> str:
    """The Slovak name, else the first one given."""
    return next((n["text"] for n in names if n.get("language") == LANGUAGE), names[0]["text"] if names else "")


def countries(get=_get) -> list[dict]:
    found = {c["isoCode"]: _name(c["name"]) for c in get("Countries", languageIsoCode=LANGUAGE)}
    for code, name in _OWN_NAMES.items():    # countries the source does not have: computed here
        found.setdefault(code, name)
    return sorted(({"code": code, "name": name} for code, name in found.items()), key=lambda c: c["name"])


def regions(country: str, get=_get) -> list[dict]:
    """The country's regions (kraje, Länder…), where holidays can differ; [] when they do not."""
    if country in _OWN_NAMES:
        return []
    found = get("Subdivisions", countryIsoCode=country, languageIsoCode=LANGUAGE)
    return sorted(({"code": s["code"], "name": _name(s["name"])} for s in found), key=lambda r: r["name"])


# Brazil: OpenHolidays has no data, so its national holidays are computed here (school holidays
# differ by state and school, so none). Carnival and Corpus Christi are optional days off
# (ponto facultativo) that nearly everyone takes; the rest are national holidays by law.
_BRAZIL = ((1, 1, "Nový rok"), (4, 21, "Tiradentes"), (5, 1, "Sviatok práce"), (9, 7, "Deň nezávislosti"),
           (10, 12, "Panna Mária Aparecida"), (11, 2, "Pamiatka zosnulých"), (11, 15, "Vyhlásenie republiky"),
           (11, 20, "Deň Zumbiho a čiernej uvedomelosti"), (12, 25, "Vianoce"))
_BRAZIL_EASTER = ((-48, -47, "Karneval"), (-2, -2, "Veľký piatok"), (60, 60, "Božie telo"))

# Ukraine: not in OpenHolidays. The holidays of the Labour Code (art. 73, as amended in 2023:
# Christmas on 25 December, Statehood Day 15 July, Defenders' Day 1 October) and the two
# non-working days, Easter and Trinity, still by the Orthodox (Julian) Easter. While martial law
# lasts (since 24 February 2022, law No. 2136-IX art. 6) art. 73 does not apply: they are ordinary
# working and school days. School holidays are set by each school, so none.
_UKRAINE = ((1, 1, "Nový rok"), (3, 8, "Medzinárodný deň žien"), (5, 1, "Sviatok práce"),
            (5, 8, "Deň pamiatky a víťazstva nad nacizmom"), (6, 28, "Deň ústavy"),
            (7, 15, "Deň ukrajinskej štátnosti"), (8, 24, "Deň nezávislosti"),
            (10, 1, "Deň obrancov a obrankýň Ukrajiny"), (12, 25, "Vianoce"))
_UKRAINE_EASTER = ((0, 0, "Veľká noc (pravoslávna)"), (49, 49, "Trojica"))
# country: (fixed days, days after its Easter, that Easter)
_COMPUTED = {"BR": (_BRAZIL, _BRAZIL_EASTER, easter), "UA": (_UKRAINE, _UKRAINE_EASTER, orthodox_easter)}
# The countries the source does not list at all (Settings offers them by this name).
_OWN_NAMES = {"UA": "Ukrajina"}
# Where the public holidays are not days off now: said with them, and the timetable keeps school.
NOT_DAYS_OFF = {"UA": "počas vojnového stavu (od 24. februára 2022) nie sú štátne sviatky na Ukrajine dňami "
                      "voľna: práca aj škola idú ako v bežný deň; voľno je, len ak pripadnú na víkend"}


def _computed(country: str, first: date, last: date) -> list[dict]:
    fixed, after_easter, sunday_of = _COMPUTED[country]
    out = []
    for year in range(first.year, last.year + 1):
        days = [(date(year, month, day), date(year, month, day), name) for month, day, name in fixed]
        sunday = sunday_of(year)
        days += [(sunday + timedelta(days=a), sunday + timedelta(days=b), name) for a, b, name in after_easter]
        for start, end, name in sorted(days):
            if first <= end and start <= last:
                out.append({"key": f"{SOURCE}{country}-{start.isoformat()}", "title": name, "kind": "other",
                            "start_date": start.isoformat(), "end_date": end.isoformat() if end != start else None})
    return out


def fetch(country: str, region: str, first: date, last: date, get=_get) -> list[dict]:
    """{"key", "title", "kind", "start_date", "end_date"} of the school and public holidays that
    apply in the region (or the whole country), between *first* and *last*."""
    if country in _COMPUTED:
        return _computed(country, first, last)
    out = []
    for path, kind in (("SchoolHolidays", "vacation"), ("PublicHolidays", "other")):
        for h in get(path, countryIsoCode=country, languageIsoCode=LANGUAGE, subdivisionCode=region,
                     validFrom=first.isoformat(), validTo=last.isoformat()):
            codes = {s["code"] for s in h.get("subdivisions") or []}
            if not (h.get("nationwide") or not region or region in codes):
                continue
            if path == "PublicHolidays" and h.get("type") not in (None, "Public"):
                continue    # observances, bank holidays: not days off for the family
            out.append({"key": SOURCE + h["id"], "title": _name(h["name"]) or "Sviatok", "kind": kind,
                        "start_date": h["startDate"], "end_date": h["endDate"] if h["endDate"] != h["startDate"] else None})
    return out


def sync(conn: sqlite3.Connection, today: date, get=_get) -> int:
    """Bring the calendar's holidays up to date with the chosen country; returns how many there are.

    Raises OSError/ValueError when the source cannot be reached; the calendar then stays as it was."""
    country, region = settings.get(conn, COUNTRY) or "", settings.get(conn, REGION) or ""
    wanted = {h["key"]: h for h in fetch(country, region, today.replace(day=1), today + timedelta(days=AHEAD_DAYS), get)} \
        if country else {}
    stamp = now()
    for row in conn.execute("SELECT id, source, title, kind, start_date, end_date FROM calendar_events "
                            "WHERE source LIKE ? AND deleted_at IS NULL", (SOURCE + "%",)).fetchall():
        new = wanted.pop(row["source"], None)
        if new is None:
            # Gone from the source, or the family changed country; past ones stay as they were.
            if not country or row["start_date"] >= today.replace(day=1).isoformat():
                conn.execute("UPDATE calendar_events SET deleted_at = ? WHERE id = ?", (stamp, row["id"]))
        elif (row["title"], row["kind"], row["start_date"], row["end_date"]) != \
                (new["title"], new["kind"], new["start_date"], new["end_date"]):
            conn.execute("UPDATE calendar_events SET title = ?, kind = ?, start_date = ?, end_date = ?, updated_at = ? "
                         "WHERE id = ?", (new["title"], new["kind"], new["start_date"], new["end_date"], stamp, row["id"]))
    for h in wanted.values():
        conn.execute("INSERT INTO calendar_events (title, kind, start_date, end_date, source, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (h["title"], h["kind"], h["start_date"], h["end_date"], h["key"], stamp, stamp))
    settings.put(conn, {SYNCED: today.strftime("%Y-%m")})
    return conn.execute("SELECT count(*) FROM calendar_events WHERE source LIKE ? AND deleted_at IS NULL",
                        (SOURCE + "%",)).fetchone()[0]


def due(conn: sqlite3.Connection, today: date) -> bool:
    """A country is chosen and this month's update has not run yet."""
    return bool(settings.get(conn, COUNTRY)) and settings.get(conn, SYNCED) != today.strftime("%Y-%m")


def _say(d: date) -> str:
    return f"{_DAYS[d.weekday()]} {d.day}. {_MONTHS[d.month - 1]}"


def _span(row) -> tuple[date, date]:
    start = date.fromisoformat(row["start_date"])
    return start, date.fromisoformat(row["end_date"]) if row["end_date"] else start


def _rows(conn: sqlite3.Connection, first: date, last: date) -> list:
    return conn.execute("SELECT title, kind, start_date, end_date FROM calendar_events WHERE source LIKE ? "
                        "AND deleted_at IS NULL AND start_date <= ? AND COALESCE(end_date, start_date) >= ? "
                        "ORDER BY start_date", (SOURCE + "%", last.isoformat(), first.isoformat())).fetchall()


def _working(conn: sqlite3.Connection) -> str | None:
    """Why the country's public holidays are working days now (Ukraine under martial law), or None."""
    return NOT_DAYS_OFF.get((settings.get(conn, COUNTRY) or "").upper())


def off_on(conn: sqlite3.Connection, day: date) -> str | None:
    """The holiday on *day* ("Vianočné prázdniny"), or None."""
    found = [r for r in _rows(conn, day, day) if r["kind"] == "vacation" or not _working(conn)]
    return found[0]["title"] if found else None


def lines(conn: sqlite3.Connection, today: date) -> list[str]:
    """Holidays going on now or coming within TELL_DAYS, for the conversation."""
    parts = []
    for row in _rows(conn, today, today + timedelta(days=TELL_DAYS)):
        start, end = _span(row)
        when = _say(start) if start == end else f"{_say(start)} – {_say(end)}"
        parts.append(f"{row['title']}: {when}" + (" (práve teraz)" if start <= today <= end else ""))
    if not parts:
        return []
    working = _working(conn)
    if working:
        return [f"Štátne sviatky ({working}): " + "; ".join(parts) + "."]
    return ["Prázdniny a sviatky (školy sú zatvorené, rodičia často majú voľno): " + "; ".join(parts) + "."]


def starting_in(conn: sqlite3.Connection, today: date, days: int) -> list[tuple[str, date, date]]:
    """(title, start, end) of school holidays that start exactly *days* from today."""
    day = (today + timedelta(days=days)).isoformat()
    return [(r["title"], *_span(r)) for r in conn.execute(
        "SELECT title, start_date, end_date FROM calendar_events WHERE source LIKE ? AND kind = 'vacation' "
        "AND deleted_at IS NULL AND start_date = ?", (SOURCE + "%", day))]
