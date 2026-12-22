"""Weather forecast from Open-Meteo (national models: DWD ICON, ECMWF, Météo-France …).

Free and without a key; only the coordinates leave the house. The forecast is turned into
a few Slovak lines the model answers from, so numbers come from the data, not from it.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime

from .db import now
from .memory import _DEACCENT

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
DEFAULT_HOME = ("Bratislava", 48.1486, 17.1077)
_CAPITALS = {"SK": DEFAULT_HOME, "CZ": ("Praha", 50.0755, 14.4378), "GB": ("London", 51.5072, -0.1276),
             "IE": ("Dublin", 53.3498, -6.2603), "US": ("Washington", 38.9072, -77.0369),
             "AT": ("Wien", 48.2082, 16.3738), "DE": ("Berlin", 52.52, 13.405), "PL": ("Warszawa", 52.2297, 21.0122),
             "HU": ("Budapest", 47.4979, 19.0402), "RO": ("București", 44.4268, 26.1025),
             "ES": ("Madrid", 40.4168, -3.7038), "NL": ("Amsterdam", 52.3676, 4.9041),
             "IT": ("Roma", 41.9028, 12.4964), "BR": ("Brasília", -15.7939, -47.8828),
             "UA": ("Kyiv", 50.4501, 30.5234), "SI": ("Ljubljana", 46.0569, 14.5058)}
CACHE_SECONDS = 15 * 60
TIMEOUT = 5

_CODES = {
    0: "jasno", 1: "prevažne jasno", 2: "polojasno", 3: "zamračené", 45: "hmla", 48: "hmla s námrazou",
    51: "slabé mrholenie", 53: "mrholenie", 55: "silné mrholenie", 56: "mrznúce mrholenie",
    57: "silné mrznúce mrholenie", 61: "slabý dážď", 63: "dážď", 65: "silný dážď", 66: "mrznúci dážď",
    67: "silný mrznúci dážď", 71: "slabé sneženie", 73: "sneženie", 75: "silné sneženie", 77: "snehové zrná",
    80: "slabé prehánky", 81: "prehánky", 82: "silné prehánky", 85: "snehové prehánky",
    86: "silné snehové prehánky", 95: "búrka", 96: "búrka s krupobitím", 99: "silná búrka s krupobitím",
}
_DAYS = ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")
_PARTS = (("ráno", 6, 12), ("popoludnie", 12, 18), ("večer", 18, 24))

# Words that make the per-turn context include the home forecast without a tool call.
_TRIGGERS = ("pocas", "predpoved", "prsi", "prsat", "prsal", "dazd", "sneh", "snez", "teplot", "stupn",
             "vietor", "vetern", "burk", "mraz", "slnk", "slnec", "obliec", "bund", "zima", "zimn", "hmla",
             "teplo", "chladn", "meteo")

_cache: dict[tuple[float, float], tuple[float, dict]] = {}
_places: dict[str, tuple[str, float, float] | None] = {}

# "v Žiline", "pre Košice", "na Štrbskom Plese": a place follows a preposition, often inflected.
_PLACE_RE = re.compile(r"\b(?:v|vo|na|do|pre|pri|okolo|z|zo|u)\s+(\w{3,}(?:[ -]\w{3,})?)", re.IGNORECASE)
_NOT_PLACES = frozenset("""
    dnes zajtra pozajtra vikend vikende noci noc rano popoludni vecer vecery tyzden tyzdni meste
    vonku dome doma zahrade skole praci sobotu nedelu pondelok utorok stredu stvrtok piatok
    buducom buduci dalsi dalsie aky aka ake mesto horach hory kopce mori
""".split())
# Locative/genitive endings back to the dictionary form: Košiciach→Košice, Žiline→Žilina,
# Zvolene→Zvolen, Popradu→Poprad, Brne→Brno, Viedni→Viedeň, Piešťanoch→Piešťany.
_ENDINGS = (("iach", "ice"), ("iach", "e"), ("ách", "y"), ("och", "y"), ("e", "a"), ("e", ""), ("e", "o"),
            ("u", ""), ("a", ""), ("y", "a"), ("i", "a"), ("ni", "eň"), ("ku", "ko"), ("ej", "á"))


class WeatherError(Exception):
    """Forecast unavailable; the message is safe to show the user."""


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
        return json.load(resp)


def is_weather_question(plain_text: str) -> bool:
    """*plain_text* lower-cased without diacritics."""
    return any(trigger in plain_text for trigger in _TRIGGERS)


def home(conn: sqlite3.Connection) -> tuple[str, float, float]:
    rows = dict(conn.execute("SELECT key, value FROM settings WHERE key LIKE 'home.%'").fetchall())
    if {"home.place", "home.lat", "home.lon"} <= rows.keys():
        return rows["home.place"], float(rows["home.lat"]), float(rows["home.lon"])
    from .emergency import country   # until the family names its town: the country's capital
    return _CAPITALS.get(country(conn), DEFAULT_HOME)


def geocode(name: str, get: Callable[[str], dict] = _get_json) -> tuple[str, float, float]:
    query = urllib.parse.urlencode({"name": name, "count": 1, "language": "sk", "format": "json"})
    try:
        found = (get(f"{GEOCODING_URL}?{query}").get("results") or [None])[0]
    except OSError as exc:
        raise WeatherError("Miesto sa teraz nedá vyhľadať (bez internetu?).") from exc
    if not found:
        raise WeatherError(f"Miesto „{name}“ som nenašla.")
    label = ", ".join(p for p in (found["name"], found.get("admin1"), found.get("country")) if p)
    return label, found["latitude"], found["longitude"]


def _plain(text: str) -> str:
    return text.casefold().translate(_DEACCENT)


def _lookup(name: str, get: Callable[[str], dict]) -> tuple[str, float, float] | None:
    """A place whose name is exactly *name* (ignoring case and accents), Slovak ones first."""
    if name not in _places:
        query = urllib.parse.urlencode({"name": name, "count": 10, "language": "sk", "format": "json"})
        found = [r for r in get(f"{GEOCODING_URL}?{query}").get("results") or []
                 if _plain(r["name"]) == _plain(name)]
        found.sort(key=lambda r: (r.get("country_code") != "SK", -(r.get("population") or 0)))
        _places[name] = None if not found else (
            ", ".join(p for p in (found[0]["name"], found[0].get("country")) if p),
            found[0]["latitude"], found[0]["longitude"])
    return _places[name]


def place_in(text: str, get: Callable[[str], dict] = _get_json) -> tuple[str, float, float] | None:
    """The place a weather question asks about ("bude pršať v Žiline?"), or None for home."""
    try:
        for phrase in _PLACE_RE.findall(text):
            if _plain(phrase.split()[0]) in _NOT_PLACES:
                continue
            # Two-word names first ("Štrbské Pleso"), then the first word ("Zvolene zima").
            for name in dict.fromkeys((phrase, phrase.split()[0])):
                forms = [name] + [name[: -len(end)] + base for end, base in _ENDINGS
                                  if name.lower().endswith(end) and len(name) - len(end) >= 3]
                for form in forms:
                    if found := _lookup(form, get):
                        return found
    except OSError:
        return None
    return None


def set_home(conn: sqlite3.Connection, place: str, lat: float, lon: float) -> None:
    conn.executemany(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        [("home.place", place, now()), ("home.lat", str(lat), now()), ("home.lon", str(lon), now())])


def fetch(lat: float, lon: float, get: Callable[[str], dict] = _get_json) -> dict:
    """The forecast, at most CACHE_SECONDS old."""
    key = (round(lat, 3), round(lon, 3))
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    query = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 7,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
        "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
                 "precipitation_probability_max,wind_speed_10m_max",
    })
    try:
        data = get(f"{FORECAST_URL}?{query}")
    except OSError as exc:
        raise WeatherError("Predpoveď počasia sa teraz nedá načítať (bez internetu?).") from exc
    _cache[key] = (time.monotonic(), data)
    return data


def _worst(codes: list[int]) -> str:
    # Higher WMO codes are the more notable weather: rain beats clouds, storms beat rain.
    return _CODES.get(max(codes), "neznáme")


def _rain(probability: int | None, amount: float) -> str:
    if not probability and amount < 0.1:
        return "bez zrážok"
    return f"zrážky {probability or 0} %" + (f" ({amount:.1f} mm)" if amount >= 0.1 else "")


def _part_lines(hourly: dict, day: str, from_hour: int) -> list[str]:
    lines = []
    for name, start, end in _PARTS:
        idx = [i for i, t in enumerate(hourly["time"])
               if t.startswith(day) and max(start, from_hour) <= int(t[11:13]) < end]
        if not idx:
            continue
        temps = [hourly["temperature_2m"][i] for i in idx]
        lines.append(f"  {name}: {min(temps):.0f} až {max(temps):.0f} °C, {_worst([hourly['weather_code'][i] for i in idx])}, "
                     + _rain(max((hourly["precipitation_probability"][i] or 0) for i in idx),
                             sum(hourly["precipitation"][i] or 0 for i in idx)))
    return lines


def describe(data: dict, place: str, moment: datetime) -> list[str]:
    """Slovak lines: now, the rest of today and tomorrow by part of day, then the week."""
    cur, hourly, daily = data["current"], data["hourly"], data["daily"]
    lines = [f"Počasie {place} (Open-Meteo, stav o {moment:%H:%M}); platí iba pre toto miesto:",
             f"Teraz: {cur['temperature_2m']:.0f} °C (pocitovo {cur['apparent_temperature']:.0f} °C), "
             f"{_CODES.get(cur['weather_code'], 'neznáme')}, vietor {cur['wind_speed_10m']:.0f} km/h."]
    days = daily["time"]
    for i, day in enumerate(days[:2]):
        parts = _part_lines(hourly, day, moment.hour if i == 0 else 0)
        if parts:
            lines.append((f"Dnes ({_label(day)}) ešte:" if i == 0 else f"Zajtra ({_label(day)}):"))
            lines += parts
    for i, day in enumerate(days[1:], start=1):
        lines.append(f"{_label(day)}: {daily['temperature_2m_min'][i]:.0f} až {daily['temperature_2m_max'][i]:.0f} °C, "
                     f"{_CODES.get(daily['weather_code'][i], 'neznáme')}, "
                     + _rain(daily["precipitation_probability_max"][i], daily["precipitation_sum"][i] or 0)
                     + f", vietor do {daily['wind_speed_10m_max'][i]:.0f} km/h")
    return lines


def _label(day: str) -> str:
    d = datetime.fromisoformat(day)
    return f"{_DAYS[d.weekday()]} {d.day}.{d.month}."
