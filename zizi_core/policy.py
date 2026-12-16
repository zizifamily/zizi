"""What each family member may do beyond family memory, decided by role, age and assurance.

Enforced in code by the Hermes plugin (a tool call outside the policy is blocked before
it runs) and explained to the model each turn, so it does not try in the first place.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import settings
from .identity import Identity

# Web access by age: below WEB_FROM_AGE nothing; until WEB_PAGES_FROM_AGE search results
# only (titles and snippets), no opening whole pages; from then on the full web. Parents can
# change both in the app's settings (web.from_age, web.pages_from_age).
WEB_FROM_AGE = 10
WEB_PAGES_FROM_AGE = 14

WEB_NONE, WEB_SEARCH, WEB_FULL = "none", "search", "full"
WEB_TOOLS = {"web_search": WEB_SEARCH, "web_extract": WEB_FULL}
_RANK = {WEB_NONE: 0, WEB_SEARCH: 1, WEB_FULL: 2}


def age(birth_date: str | None, today: date) -> int | None:
    if not birth_date:
        return None
    born = date.fromisoformat(birth_date)
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def member_age(conn: sqlite3.Connection, who: Identity, today: date) -> int | None:
    row = conn.execute("SELECT birth_date FROM members WHERE id = ?", (who.member_id,)).fetchone()
    return age(row["birth_date"] if row else None, today)


def age_limits(conn: sqlite3.Connection) -> tuple[int, int]:
    return (int(settings.get(conn, "web.from_age", WEB_FROM_AGE)),
            int(settings.get(conn, "web.pages_from_age", WEB_PAGES_FROM_AGE)))


def web_access(conn: sqlite3.Connection, who: Identity | None, today: date) -> str:
    if who is None:
        return WEB_NONE
    if who.role == "parent":
        level = WEB_FULL
    else:
        years = member_age(conn, who, today)
        from_age, pages_from_age = age_limits(conn)
        if years is None or years < from_age:
            level = WEB_NONE
        elif years < pages_from_age:
            level = WEB_SEARCH
        else:
            level = WEB_FULL
    # A room device may be spoken to by anyone, including a younger child.
    if who.assurance != "high":
        level = min(level, WEB_SEARCH, key=_RANK.get)
    return level


def allows(level: str, tool_name: str) -> bool:
    """Whether a tool fits the web level; tools other than web tools are not this policy's concern."""
    needed = WEB_TOOLS.get(tool_name)
    return needed is None or _RANK[level] >= _RANK[needed]


def child_guidance(conn: sqlite3.Connection, who: Identity, today: date) -> list[str]:
    """Per-turn lines telling the model how to talk to a child and what it may not do.

    A room device counts too: whoever it is paired to, a child may be the one speaking."""
    if who.role != "child" and who.assurance == "high":
        return []
    years = member_age(conn, who, today) if who.role == "child" else None
    listener = "s dieťaťom" if who.role == "child" else "cez spoločné zariadenie, môže počúvať aj dieťa"
    lines = [f"Hovoríš {listener}{f' ({years} r.)' if years is not None else ''}: odpovedaj primerane veku, "
             "jednoducho a láskavo. Nepopisuj násilie, sex, drogy, alkohol, hazard ani nebezpečné pokusy; "
             "pri takých a citlivých témach (zdravie, strach, šikana) odporuč porozprávať sa s rodičom."]
    level = web_access(conn, who, today)
    if level == WEB_NONE:
        lines.append("Web: pre tento vek nevyhľadávaj na internete. Na aktuálne dianie (výsledky zápasov, "
                     "správy, ceny) povedz, že to nevieš zistiť, a nech sa spýta rodiča. Nikdy si nevymýšľaj.")
    elif level == WEB_SEARCH:
        lines.append("Web: môžeš použiť iba web_search (nie web_extract) a vyberaj zdroje vhodné pre deti.")
    return lines
