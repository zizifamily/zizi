"""Date arithmetic for the turn context, computed here because the model gets it wrong.

The model reads the date well but miscounts: "o 10 dní" landed on the wrong weekday, the
days to Christmas were off by one, 1.1.2026 became a Friday. So whatever date the question
points at (in N days, a date, a holiday, a weekday, how many Saturdays are left) is worked
out in code and handed over as a finished line.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from .family import _DAYS, _MONTHS
from .memory import _DEACCENT

_NUMBERS = {
    "jeden": 1, "jedna": 1, "jednu": 1, "jedno": 1, "dva": 2, "dve": 2, "tri": 3, "styri": 4, "pat": 5, "sest": 6,
    "sedem": 7, "osem": 8, "devat": 9, "desat": 10, "jedenast": 11, "dvanast": 12, "trinast": 13, "strnast": 14,
    "patnast": 15, "sestnast": 16, "sedemnast": 17, "osemnast": 18, "devatnast": 19, "dvadsat": 20, "tridsat": 30,
    "styridsat": 40, "patdesiat": 50, "sto": 100,
}
_NUMBER = r"(\d{1,4}|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")"
# "o 10 dní", "za dva týždne", "o mesiac", "pred 3 dňami"
_SHIFT_RE = re.compile(rf"\b(o|za|pred)\s+(?:{_NUMBER}\s+)?(den|dni|dna|dnom|dnami|tyzd\w*|mesiac\w*|rok|roky|rokov|rokom|rokmi)\b")
_DATE_RE = re.compile(r"\b(\d{1,2})\.\s?(\d{1,2})\.(?:\s?(\d{4}))?")
_MONTH_STEMS = ("januar", "februar", "marc", "april", "maj", "jun", "jul", "august", "septemb", "oktob", "novemb", "decemb")
_NAMED_DATE_RE = re.compile(r"\b(\d{1,2})\.?\s+(" + "|".join(_MONTH_STEMS) + r")\w*(?:\s+(\d{4}))?")
# Weekday words in any case or number: "v piatok", "piatku", "koľko sobôt", "nedieľ".
# "piatok", but not "o piatej" (five o'clock) or "o štvrť na päť".
_WEEKDAY_STEMS = (("pondel",), ("utor",), ("stred", "strie"), ("stvrtok", "stvrtk"), ("piatok", "piatk"), ("sobot",),
                  ("nedel", "niedel"))
_PLURALS = (("pondelky", "pondelkov"), ("utorky", "utorkov"), ("stredy", "stried"), ("štvrtky", "štvrtkov"),
            ("piatky", "piatkov"), ("soboty", "sobôt"), ("nedele", "nedieľ"))
_SPELLED = {n: w for w, n in (("dva", 2), ("tri", 3), ("štyri", 4), ("päť", 5), ("šesť", 6), ("sedem", 7), ("osem", 8),
                              ("deväť", 9), ("desať", 10), ("jedenásť", 11), ("dvanásť", 12), ("trinásť", 13))}
_RELATIVE = {"predvcerom": -2, "vcera": -1, "dnes": 0, "zajtra": 1, "pozajtra": 2}
_COUNT_RE = re.compile(r"\bkolko\b")
# (stems, month, day) of fixed holidays and family-calendar days; Easter is computed.
_HOLIDAYS = (
    (("stedr",), 12, 24, "Štedrý deň"), (("vianoc",), 12, 24, "Štedrý deň (Vianoce)"),
    (("silvest",), 12, 31, "Silvester"), (("novy rok", "noveho roka", "novom roku", "novoroc"), 1, 1, "Nový rok"),
    (("mikulas",), 12, 6, "Mikuláš"), (("dusick", "pamiatk"), 11, 2, "Pamiatka zosnulých (Dušičky)"),
    (("vsetkych svat",), 11, 1, "Sviatok všetkých svätých"), (("valentin",), 2, 14, "Valentín"),
    (("koniec roka", "konca roka", "konci roka"), 12, 31, "koniec roka"),
)


def _plain(text: str) -> str:
    return text.lower().translate(_DEACCENT)


def say(d: date) -> str:
    return f"{_DAYS[d.weekday()]} {d.day}. {_MONTHS[d.month - 1]} {d.year}"



_MONTH_WORDS = ("januára", "februára", "marca", "apríla", "mája", "júna", "júla", "augusta", "septembra", "októbra",
                "novembra", "decembra")
_TEXT_DATE_RE = re.compile(r"\b(\d{1,2})\.\s*(?:(\d{1,2})\.|(" + "|".join(_MONTH_WORDS) + r"))(?:\s*(\d{4}))?",
                           re.IGNORECASE)


def _nearest(month: int, day: int, today: date) -> date:
    """A date without a year as the closest one to *today*: a message's "včera 8.12." is this
    December, not the next one (it was named a Wednesday from 2027)."""
    found = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            found.append(date(year, month, day))
        except ValueError:      # 29.2. in a year without it
            pass
    if not found:
        raise ValueError(f"{day}.{month}.")
    return min(found, key=lambda d: abs((d - today).days))


def name_weekdays(text: str, today: date) -> str:
    """"…triedny aktív 14.decembra 2026 o 17tej" → "…14.decembra 2026 (pondelok) o 17tej": dates in
    texts from outside (school messages) get their weekday, so the model never guesses it."""
    def add(match: re.Match) -> str:
        day, month = int(match[1]), int(match[2]) if match[2] else _MONTH_WORDS.index(match[3].lower()) + 1
        try:
            d = date(int(match[4]), month, day) if match[4] else _nearest(month, day, today)
        except ValueError:      # "5.13." is a class or a page, not a date
            return match[0]
        return f"{match[0]} ({_DAYS[d.weekday()]})"
    return _TEXT_DATE_RE.sub(add, text)

def _days(n: int) -> str:
    return f"{n} {'deň' if n == 1 else 'dni' if 2 <= n <= 4 else 'dní'}"


def _distance(d: date, today: date) -> str:
    n = (d - today).days
    if n == 0:
        return "dnes"
    return f"o {_days(n)}" if n > 0 else f"pred {-n} {'dňom' if n == -1 else 'dňami'}"


def easter(year: int) -> date:
    """Easter Sunday (Gregorian, anonymous algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def orthodox_easter(year: int) -> date:
    """Orthodox Easter Sunday (Julian computus, Meeus), as a Gregorian date (1900–2099: +13 days).
    Ukraine keeps it after moving Christmas to 25 December in 2023."""
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return date(year, month, day + 1) + timedelta(days=13)


def _add_months(d: date, months: int) -> date:
    year, month = divmod(d.month - 1 + months, 12)
    year, month = d.year + year, month + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _upcoming(month: int, day: int, today: date) -> date:
    """The next such day, today included."""
    d = date(today.year, month, day)
    return d if d >= today else date(today.year + 1, month, day)


# unit: (stems, days or months per unit, forms after "o" for 1 / 2–4 / 5+, forms after "pred" for 1 / more)
_UNITS = ((("den", "dn"), 1, 0, ("deň", "dni", "dní"), ("dňom", "dňami")),
          (("tyzd",), 7, 0, ("týždeň", "týždne", "týždňov"), ("týždňom", "týždňami")),
          (("mesiac",), 0, 1, ("mesiac", "mesiace", "mesiacov"), ("mesiacom", "mesiacmi")),
          (("rok",), 0, 12, ("rok", "roky", "rokov"), ("rokom", "rokmi")))


def _shift_lines(plain: str, today: date) -> list[str]:
    out = []
    for word, number, unit in _SHIFT_RE.findall(plain):
        n = int(number) if number.isdigit() else _NUMBERS.get(number, 1)
        sign = -1 if word == "pred" else 1
        _, days, months, ahead, back = next(u for u in _UNITS if unit.startswith(u[0]))
        d = _add_months(today, sign * n * months) + timedelta(days=sign * n * days)
        if sign > 0:
            out.append(f"o {n} {ahead[0 if n == 1 else 1 if n <= 4 else 2]}: {say(d)}")
        else:
            out.append(f"pred {n} {back[0 if n == 1 else 1]}: {say(d)}")
    return out


def _dates_in(plain: str, today: date) -> list[tuple[date, str]]:
    """Dates written in the question: "1.1.2026", "5. 11.", "24. decembra"."""
    found = []
    for day, month, year in _DATE_RE.findall(plain):
        found.append((int(day), int(month), year))
    for day, month, year in _NAMED_DATE_RE.findall(plain):
        found.append((int(day), _MONTH_STEMS.index(month) + 1, year))
    out = []
    for day, month, year in found:
        try:
            out.append((date(int(year), month, day) if year else _upcoming(month, day, today), ""))
        except ValueError:      # "31.2." or a class like "5.13." – not a date
            continue
    return out


def _holidays_in(plain: str, today: date) -> list[tuple[date, str]]:
    out = [(_upcoming(month, day, today), name) for stems, month, day, name in _HOLIDAYS
           if any(s in plain for s in stems)]
    if "velk" in plain and "noc" in plain:
        d = easter(today.year)
        out.append((d if d >= today else easter(today.year + 1), "Veľkonočná nedeľa"))
    return out


def _weekdays_in(plain: str) -> list[int]:
    return [i for i, stems in enumerate(_WEEKDAY_STEMS) if any(re.search(rf"\b{s}", plain) for s in stems)]


def asked_days(text: str, today: date) -> list[date]:
    """The days a question is about ("na zajtra", "v piatok", "7. 12."), in order; "dnes" counts
    only when no other day is named ("Dnes, aké majú úlohy na zajtra?" is about tomorrow)."""
    plain = _plain(text)
    days = [today + timedelta(days=shift) for word, shift in _RELATIVE.items()
            if word != "dnes" and re.search(rf"\b{word}\b", plain)]
    days += [d for d, _ in _dates_in(plain, today)]
    days += [today + timedelta(days=(weekday - today.weekday()) % 7) for weekday in _weekdays_in(plain)]
    if not days and re.search(r"\bdnes\b", plain):
        days = [today]
    return sorted(set(days))


def _count_lines(plain: str, today: date, targets: list[tuple[date, str]]) -> list[str]:
    """"Koľko sobôt zostáva do konca roka?" – counted from today (included) to the target."""
    if not _COUNT_RE.search(plain):
        return []
    end = next((d for d, _ in targets if d >= today), None)
    if end is None and ("konca mesiaca" in plain or "konci mesiaca" in plain):
        end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    elif end is None and ("konca tyzdna" in plain or "konci tyzdna" in plain):
        end = today + timedelta(days=6 - today.weekday())
    if end is None:
        return []
    out = []
    for weekday in _weekdays_in(plain):
        hits = [today + timedelta(days=n) for n in range((end - today).days + 1)
                if (today + timedelta(days=n)).weekday() == weekday]
        n = len(hits)
        out.append(f"od dnes (vrátane) do {end.day}. {_MONTHS[end.month - 1]} {end.year} je presne {n} "
                   f"{_DAYS[weekday] if n == 1 else _PLURALS[weekday][0 if n <= 4 else 1]}"
                   f"{f' ({_SPELLED[n]})' if n in _SPELLED else ''}: {', '.join(f'{d.day}.{d.month}.' for d in hits)}")
    if not out and not targets:     # a named target already says how many days away it is
        out.append(f"od dnes do {end.day}. {_MONTHS[end.month - 1]} {end.year} je {_days((end - today).days)}")
    return out


def lines(text: str, today: date) -> list[str]:
    """The dates the question points at, worked out; [] when it points at none."""
    plain = _plain(text)
    facts = _shift_lines(plain, today)
    facts += [f"{word}: {say(today + timedelta(days=shift))}" for word, shift in _RELATIVE.items()
              if word != "dnes" and re.search(rf"\b{word}\b", plain)]
    targets = _dates_in(plain, today) + _holidays_in(plain, today)
    for d, name in targets:
        facts.append(f"{name + ': ' if name else ''}{say(d)} ({_distance(d, today)})")
    facts += _count_lines(plain, today, targets)
    for weekday in _weekdays_in(plain):
        ahead = (weekday - today.weekday()) % 7
        first = today + timedelta(days=ahead)
        facts.append(f"{_DAYS[weekday]} najbližšie {first.day}. {_MONTHS[first.month - 1]} ({_distance(first, today)}), "
                     f"potom {(first + timedelta(days=7)).day}. {_MONTHS[(first + timedelta(days=7)).month - 1]}")
    if not facts:
        return []
    return ["Dátumy k otázke (už spočítané, ber ich ako fakt): " + "; ".join(facts) + "."]
