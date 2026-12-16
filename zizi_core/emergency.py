"""Emergency numbers for the family's country (Settings → country; else from the family's language).

Zizi names only these numbers; a model left to itself mixes countries up.
"""

from __future__ import annotations

import sqlite3

from . import holidays, locale, settings

# country: (where, the numbers to name, the line for "call an ambulance")
_NUMBERS = {
    "SK": ("Slovensko", "112 tiesňová linka, 150 hasiči, 155 záchranná služba, 158 polícia", "155 alebo 112"),
    "CZ": ("Česko", "112 tísňová linka, 150 hasiči, 155 záchranná služba, 158 polícia", "155 alebo 112"),
    "GB": ("Spojené kráľovstvo", "999 alebo 112 (záchranka, hasiči, polícia), 111 lekárska rada (nie naliehavá)",
           "999 alebo 112"),
    "IE": ("Írsko", "112 alebo 999 (záchranka, hasiči, polícia)", "112 alebo 999"),
    "US": ("USA", "911 (záchranka, hasiči, polícia), 988 krízová linka", "911"),
    "CA": ("Kanada", "911 (záchranka, hasiči, polícia)", "911"),
    "AU": ("Austrália", "000 (záchranka, hasiči, polícia), z mobilu aj 112", "000"),
}
_GENERIC = ("", "112 tiesňová linka (platí v celej Európe)", "112")
_BY_LANG = {"sk": "SK", "cs": "CZ"}


def country(conn: sqlite3.Connection) -> str:
    chosen = (settings.get(conn, holidays.COUNTRY) or "").upper()
    return chosen or _BY_LANG.get(locale.family_lang(conn), "")


def _entry(conn: sqlite3.Connection) -> tuple[str, str, str]:
    return _NUMBERS.get(country(conn), _GENERIC)


def line(conn: sqlite3.Connection) -> str:
    """The context line that names the only numbers Zizi may give."""
    where, numbers, _ = _entry(conn)
    return (f"Telefónne čísla uvádzaj IBA tieto{f' ({where})' if where else ''}: {numbers}. Poruchovú linku "
            "elektriny, plynu či vody nevymýšľaj – je na faktúre alebo webe dodávateľa.")


def ambulance(conn: sqlite3.Connection) -> str:
    """"155 alebo 112": what to call when it is serious."""
    return _entry(conn)[2]
