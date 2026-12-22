"""What the children's schools post (from EduPage): stored per child, told back on request.

The sync (zizi_edupage) hands over plain dicts; this module decides which child an item
belongs to, keeps it, and writes the per-turn lines: recent grades, homework and tests
coming up, and the latest messages. Items for the parents or the whole school stay
with the parents. Files attached to an item are kept with the text read from them; a
question about an attachment or presentation gets the best matching ones in full.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta

from . import dates, emergency, holidays
from .identity import Identity
from .memory import _DEACCENT, stems
from .timetable import _DAY_NAMES, asked_members, says, visible_members

GRADE_DAYS = 21
AHEAD_DAYS = 7
MESSAGE_DAYS = 7
MESSAGES = 12
MESSAGE_CHARS = 300
IMPORTANT_CHARS = 600
ATTACHMENT_DAYS = 30
ATTACHMENTS = 2
ATTACHMENT_CHARS = 2500
DOWNLOAD_PATH = "/priloha/"     # served by the app to devices allowed to see the item

# School news words, matched at a word's start. Only a first sieve: many are everyday words too
# ("priemerná teplota", "trojuholník", "test na covid", "úloha štátu"), so whether the question is
# really about school the model decides from its meaning (zizi_core.topic).
_TRIGGERS = ("znamk", "znamok", "pisomk", "pisom", "edupage", "ucitel", r"skol(?!en)", "triede", "triedn", "trieda",
             "rodicovsk", "vysvedc", "prospech", "uloh", "test", "skusk", "skusa", "oznam", "jednot", "dvoj", "troj",
             "stvor", "patk", "patiek", "priemer", "priloh", "prezentac", "pptx", "docx", "pdf",
             "matemat", "matik", "dejepis", "chemi", "biolog", "fyzik", "geograf", "informatik", "telocvik", "telesn",
             "vytvarn", "hudobn", "etick", "nabozen", "obciansk", "technik", "prvouk", "vlastived", "priroded",
             "anglick", "anglictin", "nemcin", "nemeck", "spaniel", "slovencin", "francuzstin", "rustin")
# Marks only for a question about marks: a homework question got ~600 tokens of every subject's marks.
_GRADE_TRIGGERS = ("znamk", "znamok", "jednot", "dvoj", "troj", "stvor", "patk", "patiek", "priemer", "hodnot",
                   "dostal", "prospech", "dari", "vysvedc")
_ATTACHMENT_TRIGGERS = ("priloh", "prezentac", "pptx", "docx", "pdf", "subor", "dokument", "material", "poznamk",
                        "letak", "stiahn", "odkaz", "link")
_CLASS_RE = re.compile(r"^\s*(\d+\.\s?[A-Za-z])")
_ANY_CLASS_RE = re.compile(r"\b(\d+\.\s?[A-Za-z])\b")
_REF_RE = re.compile(r"\{#\d+\}:?")


def _plain(text: str) -> str:
    return (text or "").lower().translate(_DEACCENT)


# "rodičovská kontrola" on a phone is not "rodičovské združenie" at school.
_NOT_SCHOOL_RE = re.compile(r"rodicovsk\w*\s+(kontrol|zamk|zamok|ochran|dohlad|filtr|obmedzen|nastaven|pravomoc|ucet|uct)\w*"
                            r"|family\s*link|screen\s*time|cas\w* pred obrazovkou")


# "Prelož do angličtiny", "ako sa povie po nemecky": a language to translate into, not the subject.
_TRANSLATE_RE = re.compile(r"\b(preloz|prekla|ako sa (?:to )?(?:povie|napise|rekne)|ako je\b)")
_INTO_LANGUAGE_RE = re.compile(r"\b(?:do|po)\s+(?:anglic|anglick|nemc|nemeck|spaniel|slovenc|slovensk|francuz|talians|"
                               r"rus|madars|polst|polsk|cest|cesk)\w*")


def _says(plain_text: str, stems: tuple[str, ...]) -> bool:
    """A word that starts with one of the stems: "trojka" is a mark, "prístroje" is not."""
    return says(plain_text, map(re.escape, stems))


# "Odpovedz po anglicky", "napíš to po nemecky": the language to answer in, never the subject.
_IN_LANGUAGE_RE = re.compile(r"\bpo\s+(?:anglic|nemec|spaniel|slovens|francuz|talians|rus|madars|pols|ces|ukrajin)\w*")


def is_school_news_question(plain_text: str) -> bool:
    """*plain_text* lower-cased without diacritics: worth asking the model whether it is about school."""
    plain_text = _IN_LANGUAGE_RE.sub(" ", _NOT_SCHOOL_RE.sub(" ", plain_text))
    if _TRANSLATE_RE.search(plain_text):
        plain_text = _INTO_LANGUAGE_RE.sub(" ", plain_text)
    return says(plain_text, _TRIGGERS)   # regular expressions: "skol(?!en)"


def link_child(conn: sqlite3.Connection, school: str, student_id: str, first_name: str,
               class_name: str | None) -> int | None:
    """Connect a school's student to the family member with that first name; None if unknown."""
    stem = _plain(first_name)[:4]
    found = [m["id"] for m in conn.execute("SELECT id, name, display_name FROM members WHERE role = 'child'")
             if any(_plain(n).startswith(stem) for n in (m["name"], m["display_name"]) if n)]
    if len(found) != 1:
        return None
    conn.execute("""INSERT INTO school_links (member_id, school, student_id, class_name) VALUES (?, ?, ?, ?)
                    ON CONFLICT (school, student_id) DO UPDATE SET member_id = excluded.member_id,
                    class_name = excluded.class_name""", (found[0], school, str(student_id), class_name))
    return found[0]


def owner_of(conn: sqlite3.Connection, school: str, recipient: str) -> int | None:
    """The child an item is for: named ("Ema Nováková") or by class ("3.B · Matematika")."""
    links = conn.execute("SELECT l.member_id, l.class_name, m.name, m.display_name FROM school_links l "
                         "JOIN members m ON m.id = l.member_id WHERE l.school = ?", (school,)).fetchall()
    plain = _plain(recipient)
    by_name = {l["member_id"] for l in links for n in (l["name"], l["display_name"])
               if n and re.search(rf"\b{re.escape(_plain(n)[:4])}", plain)}
    if len(by_name) == 1:
        return by_name.pop()
    found = _CLASS_RE.match(recipient or "")
    if found:
        wanted = found.group(1).replace(" ", "").upper()
        by_class = {l["member_id"] for l in links if (l["class_name"] or "").replace(" ", "").upper() == wanted}
        if len(by_class) == 1:
            return by_class.pop()
    return None


def store(conn: sqlite3.Connection, school: str, items: list[dict]) -> int:
    """Keep new items (already known ones are refreshed); returns how many were new."""
    before = conn.execute("SELECT COUNT(*) FROM school_events").fetchone()[0]
    conn.execute("BEGIN IMMEDIATE")
    try:
        for item in items:
            conn.execute(
                """INSERT INTO school_events (school, event_id, member_id, kind, ts, due, author, recipient, text)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (school, event_id) DO UPDATE SET member_id = excluded.member_id,
                   kind = excluded.kind, due = excluded.due, text = excluded.text""",
                (school, str(item["event_id"]), owner_of(conn, school, item.get("recipient") or ""), item["kind"],
                 item["ts"], item.get("due"), item.get("author"), item.get("recipient"), item["text"]))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return conn.execute("SELECT COUNT(*) FROM school_events").fetchone()[0] - before


def has_attachment(conn: sqlite3.Connection, school: str, event_id: str, name: str) -> bool:
    return conn.execute("SELECT 1 FROM school_attachments a JOIN school_events e ON e.id = a.event "
                        "WHERE e.school = ? AND e.event_id = ? AND a.name = ?",
                        (school, str(event_id), name)).fetchone() is not None


def add_attachment(conn: sqlite3.Connection, school: str, event_id: str, name: str, file: str, text: str) -> None:
    """Keep an attachment of a stored item; *file* and *text* are "" when it could not be read."""
    conn.execute("INSERT OR IGNORE INTO school_attachments (event, name, file, text) "
                 "SELECT id, ?, ?, ? FROM school_events WHERE school = ? AND event_id = ?",
                 (name, file, text, school, str(event_id)))


def attachment_file(conn: sqlite3.Connection, who: Identity, attachment_id: int) -> tuple[str, str] | None:
    """(name, path) of a kept attachment the speaker may see, for download; None otherwise."""
    row = conn.execute("SELECT a.name, a.file, e.member_id FROM school_attachments a "
                       "JOIN school_events e ON e.id = a.event WHERE a.id = ?", (attachment_id,)).fetchone()
    if row is None or not row["file"]:
        return None
    parent = who.role == "parent" and who.assurance == "high"
    allowed = row["member_id"] in {m["id"] for m in visible_members(conn, who)} or (parent and row["member_id"] is None)
    return (row["name"], row["file"]) if allowed else None


def _grade(text: str) -> tuple[str, str]:
    """("Matematika", "1") from "Známka - Matematika: {#1826}: 94 / 39 = 241% → 1 → 37 / 39 = 94.9% → 1"."""
    subject, _, value = text.removeprefix("Známka - ").partition(":")
    value = _REF_RE.sub("", value).strip()
    if "→" in value:
        value = value.rsplit("→", 1)[1].strip()      # points converted to a grade: keep the grade
    elif re.fullmatch(r"\d+(?:[.,]\d+)?\s*/\s*\d+", value):
        value += " b."
    return subject.strip(), value or "?"


_MARK_RE = re.compile(r"(\d{1,2}(?:[.,]\d{1,2})?)(½|\+|-)?(?:\s*\(.*\))?")
# Italian marks are written with a half, a plus or a minus ("7½", "8+", "6-"), counted as 7.5, 8.25
# and 5.75. Elsewhere a sign means something else (a Czech "1-" is worse than 1), so it is not counted.
_SIGNED_MARKS = {"IT"}
_SIGNS = {"½": 0.5, "+": 0.25, "-": -0.25}
_MARK_NAMES = {"1": "jednotka", "2": "dvojka", "3": "trojka", "4": "štvorka", "5": "päťka"}
# Each country's marks: (lowest, highest, how to read them). Slovak "päťka" is the worst mark, a
# Hungarian 5 the best, a Spanish 5 just a pass: the model is told, and the Slovak names are used
# only where they mean what they mean in Slovakia.
_SCALES = {
    "SK": (1, 5, "1 je najlepšia, 5 najhoršia"), "CZ": (1, 5, "1 je najlepšia, 5 najhoršia"),
    "DE": (1, 6, "1 je najlepšia (sehr gut), 6 najhoršia; 5 a 6 znamenajú neprospel"),
    "AT": (1, 5, "1 je najlepšia (Sehr gut), 5 najhoršia (Nicht genügend)"),
    "PL": (1, 6, "6 je najlepšia (celujący), 1 najhoršia (niedostateczny)"),
    "HU": (1, 5, "5 je najlepšia (jeles), 1 najhoršia (elégtelen)"),
    "ES": (0, 10, "10 je najlepšia, 0 najhoršia; od 5 prospel"),
    "RO": (1, 10, "10 je najlepšia, 1 najhoršia; od 5 prospel"),
    "IT": (1, 10, "10 je najlepšia; od 6 prospel"),
    "NL": (1, 10, "10 je najlepšia, 1 najhoršia; od 5,5 prospel; býva aj s desatinami"),
    "BR": (0, 10, "10 je najlepšia, 0 najhoršia; hranica prospechu závisí od školy (často 5 alebo 6)"),
    "SI": (1, 5, "5 je najlepšia (odlično), 1 najhoršia (nezadostno); od 2 prospel"),
    "UA": (1, 12, "12 je najlepšia, 1 najhoršia; 10–12 vysoká úroveň, 7–9 dostatočná, 4–6 stredná, 1–3 počiatočná"),
}
_SLOVAK_SCALE = _SCALES["SK"]


def scale(country: str) -> tuple[int, int, str]:
    return _SCALES.get(country, _SLOVAK_SCALE)


def _counted(values: list[str], country: str = "SK") -> str:
    """" [spočítané: 4× jednotka, 2× dvojka; priemer 1,33 zo 6 známok]": the model miscounts and
    misaverages, so it gets both done. Points and deleted grades ("–") are not marks."""
    low, high, _ = scale(country)
    value: dict[str, float] = {}   # a mark as written ("8+", "7.5") -> what it counts for
    marks = []
    for v in values:
        found = _MARK_RE.fullmatch(v)
        if not found or (found.group(2) and country not in _SIGNED_MARKS):
            continue
        mark = found.group(1).replace(",", ".") + (found.group(2) or "")
        number = min(float(found.group(1).replace(",", ".")) + _SIGNS.get(found.group(2) or "", 0), high)
        if low <= number <= high:
            value[mark] = number
            marks.append(mark)
    if not marks:
        return ""
    if scale(country) is _SLOVAK_SCALE or country == "CZ":
        names = _MARK_NAMES
    else:   # "3× 10, 1× 7": a Hungarian 5 is not a "päťka"
        names = {m: m.replace(".", ",") for m in sorted(set(marks), key=value.get, reverse=True)}
    counts = ", ".join(f"{marks.count(k)}× {name}" for k, name in names.items() if k in marks)
    total = sum(value[m] for m in marks)
    average = f"{total / len(marks):.2f}".replace(".", ",")
    shown = f"{total:g}".replace(".", ",")
    return (f" [spočítané: {len(marks)} {'známka' if len(marks) == 1 else 'známky' if len(marks) <= 4 else 'známok'} – "
            f"{counts}; priemer {shown} ÷ {len(marks)} = {average}]")


_UNIT_DAYS = {"d": 1, "t": 7, "m": 30}
# "za posledný týždeň", "počas posledných dvoch týždňov", "za 10 dní", "za mesiac"
_LAST_RE = re.compile(rf"\b(?:posledn\w*|za)\s+(?:{dates._NUMBER}\s+)?(den|dni|dna|dnoch|tyzd\w*|mesiac\w*)\b")
_SMALL_NUMBERS = {"dvoch": 2, "troch": 3, "styroch": 4}


def _grade_period(plain: str, today: date) -> tuple[date, date, str]:
    """The first and last day of the marks asked for and how to name the period.

    With always the last three weeks the model said "za posledný týždeň" of them, and next
    "za posledný mesiac"; now the lines carry exactly the asked days, named."""
    if "minul" in plain and "tyzd" in plain:
        monday = today - timedelta(days=today.weekday() + 7)
        sunday = monday + timedelta(days=6)
        return monday, sunday, f"za minulý týždeň ({_day(monday.isoformat())}–{_day(sunday.isoformat())})"
    if "minul" in plain and "mesiac" in plain:
        first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        last = today.replace(day=1) - timedelta(days=1)
        return first, last, f"za minulý mesiac ({_day(first.isoformat())}–{_day(last.isoformat())})"
    plain_ = re.sub(r"\b(dvoch|troch|styroch)\b", lambda m: str(_SMALL_NUMBERS[m.group(1)]), plain)
    if found := _LAST_RE.search(plain_):
        count = found.group(1)
        n = (int(count) if count.isdigit() else dates._NUMBERS[count]) if count else 1
        days = n * _UNIT_DAYS[found.group(2)[0]]
        start = today - timedelta(days=days - 1)
        return start, today, f"za posledných {days} dní (od {_day(start.isoformat())})"
    if "tyzd" in plain:
        monday = today - timedelta(days=today.weekday())
        return monday, today, f"za tento týždeň (od pondelka {_day(monday.isoformat())})"
    if "mesiac" in plain:
        return today.replace(day=1), today, f"za tento mesiac (od {_day(today.replace(day=1).isoformat())})"
    for word, shift in (("predvcerom", -2), ("vcera", -1), ("dnes", 0)):
        if re.search(rf"\b{word}\b", plain):
            day = today + timedelta(days=shift)
            return day, day, f"{('predvčerom', 'včera', 'dnes')[shift + 2]} ({_day(day.isoformat())})"
    start = today - timedelta(days=GRADE_DAYS)
    return start, today, f"za posledných {GRADE_DAYS} dní"


def _day(iso: str, weekday: bool = False) -> str:
    """"29.9." or, where the model would otherwise guess the weekday, "utorok 29.9."."""
    d = datetime.fromisoformat(iso)
    return f"{_DAY_NAMES[d.weekday()]} {d.day}.{d.month}." if weekday else f"{d.day}.{d.month}."


def _concerns(conn: sqlite3.Connection, school: str, recipient: str) -> str:
    """" (týka sa: Ema)" for an item to "Rodičia 4.A": parents' items name the class, not the child."""
    found = _ANY_CLASS_RE.search(recipient or "")
    if not found:
        return ""
    wanted = found.group(1).replace(" ", "").upper()
    names = [r["who"] for r in conn.execute(
        "SELECT COALESCE(m.display_name, m.name) AS who, l.class_name FROM school_links l "
        "JOIN members m ON m.id = l.member_id WHERE l.school = ?", (school,))
        if (r["class_name"] or "").replace(" ", "").upper() == wanted]
    return f" (týka sa: {', '.join(names)})" if names else ""


def _task(item: sqlite3.Row, today: date) -> str:
    """"Matematika – PZ 29/9,10" from a homework, test or event row."""
    return (f"{(item['recipient'] or '').split('·')[-1].strip()} – "
            f"{dates.name_weekdays(item['text'].removeprefix('Udalosť: '), today).rstrip(' .')}")


# A homework question: "aké má dnes úlohy" means what to prepare today for the next school day.
_HOMEWORK_WORDS = ("uloh", "zadan", "domac", "pisomk", "test", "skusa", "nauci", "pripravi", "priprav", "do skoly")


def school_days_after(conn: sqlite3.Connection, day: date, count: int = 2) -> list[date]:
    """The next *count* school days after *day*: no weekends, no holidays from the calendar."""
    out, d = [], day
    while len(out) < count and d < day + timedelta(days=60):
        d += timedelta(days=1)
        if d.weekday() < 5 and not holidays.off_on(conn, d):
            out.append(d)
    return out


def _homework_days(conn: sqlite3.Connection, plain_text: str, today: date) -> list[date]:
    """The days whose homework a question is about. Homework is done the day before, so "dnes",
    no day at all, or a day without school (a Saturday, a holiday) mean the next two school days."""
    asked = [d for d in dates.asked_days(plain_text, today) if today <= d <= today + timedelta(days=AHEAD_DAYS)]
    if not any(w in plain_text for w in _HOMEWORK_WORDS):
        return asked
    school = [d for d in asked if d > today and d.weekday() < 5 and not holidays.off_on(conn, d)]
    return school or school_days_after(conn, today)


# What in a teacher's message the parents must act on; the tags go in front of the message.
_FLAGS = (
    ("vytlačiť", ("vytlac", "tlacit", "vytlact", "tlacen", "vytlacen", "print")),
    ("podpísať / vyplniť / prihlásiť", ("podpis", "suhlas", "vyplnit", "vyplnen", "prihlas", "zadat", "zaregistr",
                                        "ospravedln", "potvrden", "tlacivo", "formular", "dotaznik", "ziadost")),
    ("zaplatiť", ("zaplat", "poplat", "platb", " eur", "€", "uhrad", "vybera")),
    ("priniesť / pripraviť", ("prines", "priniest", "dones", "doniest", "zbal", "prezuv", "pomock", "potrebuj")),
    ("termín / stretnutie", ("aktiv", "konzultac", "rodicovsk", "stretnut", "pozyva", "pozvat", "vylet", "exkurz",
                             "akcia", "besiedk", "termin", "najneskor", "do pondel", "do utork", "do stred",
                             "do stvrtk", "do piatk")),
    ("upozornenie", ("upozorn", "pozor", "dolezit", "nezabud", "pripomin", "opakovane", "zabuda", "zamen",
                     "chyba", "ochoren", "vsi ", "vsi.", "vsi,", "zrusen", "odpada", "zmena")),
)
_DUE_RE = re.compile(r"\bdo\s+\d{1,2}\.\s*\d{1,2}\.")


def _flags(text: str, files: str | None) -> list[str]:
    plain = f" {_plain(text)} ".replace("za upozornenie", "")
    found = [tag for tag, words in _FLAGS if any(w in plain for w in words)]
    if _DUE_RE.search(plain) and "termín / stretnutie" not in found:
        found.append("termín / stretnutie")
    if files and "vytlačiť" not in found:
        found.append("príloha")
    return found


def _family_surnames(conn: sqlite3.Connection) -> set[str]:
    """Stems of the family's surname, from items addressed "Martin Novák": a parent's own
    messages to a teacher are not news from the school."""
    parents = {_plain(r["name"]) for r in conn.execute("SELECT name FROM members WHERE role = 'parent'")}
    out = set()
    for (recipient,) in conn.execute("SELECT DISTINCT recipient FROM school_events WHERE kind = 'message'"):
        words = _plain(recipient).split()
        if len(words) >= 2 and words[0] in parents:
            out.add(words[1][:4])
    return out


def message_lines(conn: sqlite3.Connection, ids: list[int], parent: bool, today: date) -> list[str]:
    """The teachers' messages of the last week the speaker may see, newest first, those to act on
    tagged, with links to their attachments."""
    surnames = _family_surnames(conn)
    names_by_id = {r["id"]: r["who"] for r in conn.execute("SELECT id, COALESCE(display_name, name) AS who FROM members")}
    since = (today - timedelta(days=MESSAGE_DAYS - 1)).isoformat()
    rows = [m for m in conn.execute(
        "SELECT e.id, e.school, e.ts, e.author, e.recipient, e.text, e.member_id, "
        "(SELECT group_concat(a.name || '|' || a.id || '|' || (a.file != '') || '|' || "
        "COALESCE(substr(a.text, 1, 3000), ''), char(31)) FROM school_attachments a WHERE a.event = e.id) AS files "
        "FROM school_events e WHERE kind = 'message' AND ts >= ? ORDER BY ts DESC", (since,))
        if (m["member_id"] in ids or (parent and m["member_id"] is None))
        and not (len(m["author"].split()) >= 2 and _plain(m["author"].split()[1])[:4] in surnames)][:MESSAGES]
    if not rows:
        return [f"Správy od učiteľov za posledných {MESSAGE_DAYS} dní: žiadne."]
    out = [f"Správy od učiteľov za posledných {MESSAGE_DAYS} dní (od {_day(since)}), od najnovšej; "
           "v [hranatých zátvorkách] je, čo treba urobiť:"]
    for m in rows:
        attachments = [f.split("|", 3) for f in (m["files"] or "").split(chr(31)) if f]
        names = " ".join(a[0] for a in attachments)
        flags = _flags(f"{m['text']} {names} {' '.join(a[3] for a in attachments)}", m["files"])
        text = dates.name_weekdays(" ".join(m["text"].split()), today)
        limit = IMPORTANT_CHARS if flags else MESSAGE_CHARS
        text = text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"
        if m["member_id"] is not None:
            whose = names_by_id.get(m["member_id"], "?")
        else:
            concerned = _concerns(conn, m["school"], m["recipient"]).removeprefix(" (týka sa: ").removesuffix(")")
            whose = f"rodičia – {concerned}" if concerned else "celá škola"
        links = "; ".join(f"{a[0].strip()}" + (f" ({DOWNLOAD_PATH}{a[1]})" if a[2] == "1" else "") for a in attachments)
        out.append(f"- {whose.upper()}: {'[' + ', '.join(flags) + '] ' if flags else ''}{_day(m['ts'], weekday=True)} "
                   f"{m['author']} → {m['recipient']}: {text}" + (f" Prílohy: {links}." if links else ""))
    important = [line for line in out[1:] if re.match(r"- [^:]+: \[(?!príloha\])", line)]
    if important:
        out.append(f"POVINNE na koniec odpovede pridaj odsek „Dôležité zo školy:“ s týmito {len(important)} správami, "
                   "každou jednou krátkou vetou, ktorá začína presne tým menom dieťaťa, ktoré je pri správe pred dvojbodkou, normálnym písmom (komu, čo treba urobiť – vytlačiť, podpísať, zaplatiť, priniesť, prísť – "
                   "a dokedy), aj keď sa na ne nepýta; pri prílohe daj jej odkaz presne, ako je napísaný.")
    return out


def lines(conn: sqlite3.Connection, who: Identity, plain_text: str, today: date | None = None) -> list[str]:
    """Context lines about the asked child (or every child the speaker may see)."""
    today = today or date.today()
    out = []
    about_marks = _says(plain_text, _GRADE_TRIGGERS)
    asked = _homework_days(conn, plain_text, today)
    since, until, period = _grade_period(plain_text, today)
    country = emergency.country(conn) or "SK"
    for child in asked_members(conn, who, plain_text):
        grades = about_marks and conn.execute(
            "SELECT ts, text FROM school_events WHERE member_id = ? AND kind = 'grade' AND ts >= ? AND ts < ? "
            "ORDER BY ts DESC", (child["id"], since.isoformat(), (until + timedelta(days=1)).isoformat())).fetchall()
        if grades:
            by_subject: dict[str, list[tuple[str, str]]] = {}
            for g in grades:
                subject, value = _grade(g["text"])
                by_subject.setdefault(subject, []).append((value, _day(g["ts"])))
            out.append(f"Známky {child['who']} {period}, od najnovšej: " + "; ".join(
                f"{s}: {', '.join(f'{value} ({day})' for value, day in v)}{_counted([value for value, _ in v], country)}"
                for s, v in by_subject.items()) + f". Stupnica známok: {scale(country)[2]}.")
        elif about_marks:
            out.append(f"Známky {child['who']} {period}: žiadne (v EduPage nie je nová známka).")
        ahead = conn.execute(
            "SELECT due, kind, recipient, text FROM school_events WHERE member_id = ? AND due IS NOT NULL "
            "AND kind IN ('homework', 'test', 'event') AND due >= ? AND due < ? ORDER BY due",
            (child["id"], (today + timedelta(days=1)).isoformat(), (today + timedelta(days=AHEAD_DAYS + 1)).isoformat())).fetchall()
        for day in asked:
            due = [a for a in ahead if a["due"][:10] == day.isoformat()]
            # Worked out here: with only a Friday item in the list the model said "zajtra je piatok".
            out.append(f"Na {dates.say(day)} má {child['who']} zadané: " + ("; ".join(_task(a, today) for a in due)
                                                                       if due else "nič (v EduPage nie je nič zadané)") + ".")
        if ahead:
            out.append(f"Úlohy a písomky {child['who']} (do {AHEAD_DAYS} dní): " + "; ".join(
                f"{_day(a['due'], weekday=True)} {_task(a, today)}" for a in ahead) + ".")
    if asked and any(w in plain_text for w in _HOMEWORK_WORDS):
        out.append("Úlohy sa robia deň vopred: otázka na dnešné úlohy znamená, čo treba urobiť dnes na najbližšie "
                   f"školské dni. Odpovedz úlohami každého dieťaťa po dňoch: {' a potom '.join(dates.say(d) for d in asked)}.")
    # Messages of the last week: the child's own; parents also get those for parents and the whole school.
    ids = [c["id"] for c in asked_members(conn, who, plain_text)]
    parent = who.role == "parent" and who.assurance == "high"
    out += message_lines(conn, ids, parent, today)
    if _says(plain_text, _ATTACHMENT_TRIGGERS):
        out += _attachment_lines(conn, ids, parent, plain_text, today)
    if out:
        out.append("Údaje zo školy sú z EduPage (neoficiálne prepojenie).")
    return out


def _attachment_lines(conn: sqlite3.Connection, ids: list[int], parent: bool, plain_text: str,
                      today: date) -> list[str]:
    """The attachments that best match the question (newest first on a tie), with their text."""
    rows = [r for r in conn.execute(
        "SELECT a.id, a.name, a.file, a.text, e.school, e.ts, e.author, e.recipient, e.text AS item, e.member_id FROM school_attachments a "
        "JOIN school_events e ON e.id = a.event WHERE e.ts >= ? ORDER BY e.ts DESC",
        ((today - timedelta(days=ATTACHMENT_DAYS)).isoformat(),))
        if r["member_id"] in ids or (parent and r["member_id"] is None)]
    wanted = stems(plain_text)
    scored = sorted(rows, key=lambda r: -sum(s in _plain(f"{r['name']} {r['item']} {r['text']}") for s in wanted))
    out = []
    for r in scored[:ATTACHMENTS]:
        text = " ".join(r["text"].split())
        body = text[:ATTACHMENT_CHARS] if text else "(text sa z nej nedá prečítať, napr. fotka alebo obrázok)"
        link = f" Odkaz na stiahnutie (daj ho presne takto): {DOWNLOAD_PATH}{r['id']}" if r["file"] else ""
        concerns = _concerns(conn, r["school"], r["recipient"]) if r["member_id"] is None else ""
        out.append(f"Príloha „{r['name']}“ ({_day(r['ts'], weekday=True)} {r['author']} → {r['recipient']}{concerns})."
                   f"{link} Obsah: {body}")
    return out
