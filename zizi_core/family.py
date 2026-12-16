"""Structured family data for the agent's per-turn context.

Always present: who belongs to the family and how Zizi should behave (family-wide
preferences plus the speaker's own). Profiles, interests, household assets and events
are many and rarely all relevant, so only the records matching the current message are
added, plus events coming up soon. Visibility follows the same rules as facts, and
every record says whether its owner has confirmed it.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from .identity import Identity
from .policy import age
from .memory import _DEACCENT, _WORD_RE, _visible_sql, stems

UPCOMING_DAYS = 30
_STATUS = {"USER_PROVIDED_UNVERIFIED": "neoverené", "OWNER_CONFIRMED": "potvrdené",
           "PUBLIC_VERIFIED": "overené zo zdroja"}

# Per table: words that make a record findable by what it is ("zariadenie"), the SELECT
# and the line shown to the model.
_RECORDS = {
    "family_profiles": (
        "profil",
        "SELECT r.*, COALESCE(m.display_name, m.name) AS who, m.relation FROM family_profiles r "
        "JOIN members m ON m.id = r.member_id",
        lambda r: f"Profil {r['who']}: {r['attribute']} – {r['value']}",
    ),
    "family_interests": (
        "záujem záľuba koníček",
        "SELECT r.*, COALESCE(m.display_name, m.name) AS who, m.relation FROM family_interests r "
        "JOIN members m ON m.id = r.member_id",
        lambda r: f"Záujem {r['who']} ({'pracovný' if r['category'] == 'professional' else 'osobný'}): {r['interest']}",
    ),
    "household_assets": (
        "zariadenie domácnosť",
        "SELECT r.*, NULL AS who, NULL AS relation FROM household_assets r",
        lambda r: (f"Zariadenie: {r['name']} ({r['category']}"
                   + (f", {r['room']}" if r["room"] and r["room"] != r["category"] else "") + ")"
                   + (f"; {r['notes'].rstrip('.')}" if r["notes"] else "")
                   + ("" if r["allowed_operations"] != "[]" else "; Zizi ho neovláda")),
    ),
    "family_events": (
        "udalosť výročie dátum",
        "SELECT r.*, NULL AS who, NULL AS relation FROM family_events r",
        lambda r: (f"Udalosť: {r['title']}, {r['date']}{' (každý rok)' if r['recurrence'] else ''}"
                   + (f"; {r['notes'].rstrip('.')}" if r["notes"] else "")),
    ),
}


_DAYS = ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")
_MONTHS = ("januára", "februára", "marca", "apríla", "mája", "júna", "júla", "augusta", "septembra",
           "októbra", "novembra", "decembra")


def now_line(moment: datetime) -> str:
    """Today in words, every turn: small models misread or forget the date in the system prompt."""
    return (f"Teraz je {_DAYS[moment.weekday()]} {moment.day}. {_MONTHS[moment.month - 1]} {moment.year}, "
            f"{moment:%H:%M}.")


def _plain(text: str) -> str:
    return text.lower().translate(_DEACCENT)


def _status(row: sqlite3.Row) -> str:
    return f" [{_STATUS[row['verification']]}]"


def roster(conn: sqlite3.Connection, today: date | None = None) -> str:
    """Who belongs to the family; ages are computed here so the model never has to."""
    today = today or date.today()
    people = conn.execute(
        "SELECT COALESCE(display_name, name) AS who, relation, role, birth_date FROM members ORDER BY id")
    return "Rodina: " + ", ".join(_person(p, today) for p in people) + "."


def _person(p: sqlite3.Row, today: date) -> str:
    details = [p["relation"] or ("rodič" if p["role"] == "parent" else "dieťa")]
    if p["birth_date"]:
        born = date.fromisoformat(p["birth_date"])
        details.append(f"nar. {born.day}.{born.month}.{born.year}, {age(p['birth_date'], today)} r.")
    return f"{p['who']} ({', '.join(details)})"


_WOMEN = ("mama", "dcéra", "sestra", "babka", "stará mama", "teta", "manželka", "partnerka")
_MEN = ("otec", "syn", "brat", "dedko", "starý otec", "ujo", "manžel", "partner")


def named_lines(conn: sqlite3.Connection, text: str) -> list[str]:
    """Who a name in the question means and in which gender to talk about them.

    Speech recognition heard "Andreja" for Andrea and the model answered "Andrejovi je 40 rokov";
    a capitalised word starting like a member's name (five letters, four for "Berta": "Bertu") is
    taken for that member. A name heard right ("Bertka", "Martinovi") needs no line."""
    words = {w: _plain(w) for w in _WORD_RE.findall(text) if w[:1].isupper() and len(w) > 2}
    out = []
    for m in conn.execute("SELECT name, COALESCE(display_name, name) AS who, relation FROM members ORDER BY id"):
        woman = (m["relation"] or "") in _WOMEN
        if not woman and (m["relation"] or "") not in _MEN:
            continue
        names = {_plain(n) for n in (m["name"], m["who"])}
        starts = {n[:max(4, min(5, len(n) - 1))] for n in names}
        heard = [w for w, plain in words.items()
                 if any(plain.startswith(s) for s in starts) and not any(plain.startswith(n) for n in names)]
        if heard:
            out.append(f"„{heard[0]}“ v otázke je {m['who']} ({m['relation']}), "
                       + ("žena: hovor o nej v ženskom rode." if woman else "muž: hovor o ňom v mužskom rode."))
    return out


def upcoming_birthdays(conn: sqlite3.Connection, today: date, count: int = 3) -> list[str]:
    """One line with the next birthdays in order: models get "which is next" wrong on their own."""
    upcoming = []
    for p in conn.execute("SELECT COALESCE(display_name, name) AS who, birth_date FROM members "
                          "WHERE birth_date IS NOT NULL"):
        born = date.fromisoformat(p["birth_date"])
        next_day = _in_year(born, today.year)
        if next_day < today:
            next_day = _in_year(born, today.year + 1)
        upcoming.append((next_day, p["who"], next_day.year - born.year))
    if not upcoming:
        return []
    parts = [f"{who} {day.day}.{day.month}. ({'dnes' if day == today else f'o {(day - today).days} dní'}, "
             f"bude mať {years} r.)" for day, who, years in sorted(upcoming)[:count]]
    return ["Najbližšie narodeniny: " + ", potom ".join(parts) + "."]


def preferences(conn: sqlite3.Connection, who: Identity) -> list[str]:
    """Family-wide preferences and the speaker's own, as far as the speaker may see them."""
    where, params = _visible_sql(who, "p")
    rows = conn.execute(
        f"""SELECT p.*, COALESCE(m.display_name, m.name) AS who FROM family_preferences p
            LEFT JOIN members m ON m.id = p.member_id
            WHERE {where} AND (p.member_id IS NULL OR p.member_id = ?) ORDER BY p.member_id IS NOT NULL, p.id""",
        [*params, who.member_id]).fetchall()
    return [f"Pravidlo pre {'celú rodinu' if r['member_id'] is None else r['who']} ({r['topic']}): "
            f"{r['value']}{_status(r)}" for r in rows]


def records(conn: sqlite3.Connection, who: Identity, query: str, limit: int = 8,
            today: date | None = None) -> list[str]:
    """Visible records matching *query* best-first, then events in the next UPCOMING_DAYS."""
    wanted = stems(query)
    today = today or date.today()
    scored, upcoming = [], []
    for words, select, line in _RECORDS.values():
        where, params = _visible_sql(who, "r")
        for row in conn.execute(f"{select} WHERE {where}", params):
            text = line(row) + _status(row)
            haystack = _WORD_RE.findall(_plain(" ".join(v for v in (text, words, row["relation"]) if v)))
            score = sum(any(w.startswith(s) for w in haystack) for s in wanted)
            if score:
                scored.append((score, text))
            elif "date" in row.keys() and _is_upcoming(row["date"], row["recurrence"], today):
                upcoming.append(text)
    # Only the best-matching records: "zariadenia na kúrenie" should not list every device.
    best = max((score for score, _ in scored), default=0)
    return [text for score, text in scored if score == best][:limit] + upcoming + upcoming_birthdays(conn, today)


def _is_upcoming(iso: str, recurrence: str | None, today: date) -> bool:
    when = date.fromisoformat(iso)
    if recurrence == "yearly":
        when = _in_year(when, today.year)
        if when < today:
            when = _in_year(when, today.year + 1)
    return today <= when <= today + timedelta(days=UPCOMING_DAYS)


def _in_year(day: date, year: int) -> date:
    try:
        return day.replace(year=year)
    except ValueError:  # 29 February in a common year
        return day.replace(year=year, day=28)


# The lines that do not depend on the question go into the system prompt once per conversation,
# where the model server's prefix cache keeps them: a 27B model read them again on every
# question for ~3 s. The heading marks the section so it can be read back from a stored prompt.
STABLE_HEADING = "# Rodina (stav na začiatku rozhovoru)"


def stable_lines(conn: sqlite3.Connection, who: Identity, today: date, all_facts_up_to: int) -> list[str]:
    """Speaker, family, rules and, while the memory is small enough to show whole, every fact."""
    from .memory import find, visible_count
    from .policy import child_guidance
    lines = [f"Hovorí: {who.label}.", roster(conn, today), *child_guidance(conn, who, today), *preferences(conn, who)]
    if visible_count(conn, who) <= all_facts_up_to:
        lines += [f.line() for f in find(conn, who, "", limit=all_facts_up_to)]
    return lines


def stable_section(lines: list[str]) -> str:
    return "\n".join([STABLE_HEADING, *lines])


def section_lines(prompt: str) -> list[str] | None:
    """The stable lines in a stored system prompt; None when it has no such section."""
    _, found, rest = prompt.partition(STABLE_HEADING + "\n")
    return rest.split("\n\n", 1)[0].split("\n") if found else None


def gone_line(snapshot: list[str], current: list[str]) -> list[str]:
    """Stable lines of the conversation's start that no longer hold (a fact changed or deleted)."""
    gone = [line for line in snapshot if line not in set(current)]
    return ["Neplatí už (zmenené alebo zmazané od začiatku rozhovoru, nepoužívaj): " + " | ".join(gone)] if gone else []
