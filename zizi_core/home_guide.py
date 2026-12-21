"""Tréner: whatever the parents teach Zizi, with photos (stored as home_items).

Anything: where the water main is and how to close it, how to restart the boiler, the
family's habits, a recipe, who to call. Each lesson has a title, a topic (suggested or
the parents' own), what Zizi should know, and optionally where, the steps, a check date
and photos. Zizi answers from the lessons a question is about and shows their photos.
A lesson for parents is hidden from the children. "Prejdime dom" is a ready set of lessons
every house should have.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date

from . import emergency
from .db import now
from .identity import Identity
from .memory import _DEACCENT

# Suggested topics; the parents may write their own.
TOPICS = ("Dom", "Zdravie a lieky", "Bezpečnosť", "Zásoby", "Rodina a zvyky", "Škola", "Auto", "Záhrada", "Recepty",
          "Kontakty", "Dokumenty", "Iné")
VISIBILITY = {"family": "celá rodina", "parents": "iba rodičia"}
PHOTO_PATH = "/dom/foto/"

# (key, title, topic, what to write down) – the "Prejdime dom" lessons.
GUIDE = (
    ("main_breaker", "Hlavný istič a rozvádzač", "Dom", "Kde je rozvádzač, ktorý istič vypína celý dom."),
    ("fuses", "Ističe po miestnostiach", "Dom", "Ktorý istič patrí ku ktorej izbe alebo spotrebiču."),
    ("water_main", "Hlavný uzáver vody", "Dom", "Kde je a ako sa zatvára (ktorým smerom otočiť)."),
    ("water_meter", "Vodomer", "Dom", "Kde je vodomer a ako sa z neho číta stav."),
    ("gas_valve", "Hlavný uzáver plynu", "Dom", "Kde je a ako sa zatvára; čo robiť, keď cítiť plyn."),
    ("boiler", "Kotol a kúrenie", "Dom", "Kde je kotol, ako ho reštartovať, tlak vody, kontakt na servis."),
    ("first_aid", "Lekárnička", "Zdravie a lieky", "Kde je lekárnička a čo v nej je."),
    ("medicines", "Lieky", "Zdravie a lieky", "Kde sú lieky (aj tie pred deťmi), čo na čo a dávkovanie pre deti."),
    ("extinguisher", "Hasiaci prístroj", "Bezpečnosť", "Kde je, aký typ a dokedy platí revízia."),
    ("smoke_alarms", "Detektory dymu a CO", "Bezpečnosť", "Kde sú a kedy meniť batérie."),
    ("spare_keys", "Náhradné kľúče", "Bezpečnosť", "Kde sú náhradné kľúče od domu, auta a brány."),
    ("flashlights", "Baterky a sviečky", "Zásoby", "Kde sú baterky, náhradné batérie a sviečky."),
    ("water_supply", "Zásoby vody", "Zásoby", "Kde a koľko pitnej vody, dokedy je dobrá."),
    ("food_supply", "Zásoby jedla", "Zásoby", "Kde sú trvanlivé potraviny a dokedy sú dobré."),
    ("documents", "Dôležité dokumenty", "Dokumenty", "Kde sú pasy, rodné listy, poistky a zmluvy."),
)
GUIDE_KEYS = {key for key, *_ in GUIDE}

# Words of a question about the house itself ("kde je Paríž?" is not one).
_HOUSE = ("vypin", "vypnut", "zatvor", "uzaver", "istic", "poistk", "rozvadzac", "elektrin", "prud", "vodomer", "plyn",
          "kotol", "liek", "lekarnick", "zasob", "hasiac", "detektor", "kluc", "baterk", "sviec", "dokument",
          "naradie", "zatieka", "tecie voda", "vytopil", "unik", "smrdi", "v dome", "doma", "v pivnic", "v garaz")
MAX_ITEMS = 4
# The model once called 150 (the fire brigade) "the power line": numbers only from here.



def _plain(text: str) -> str:
    return (text or "").lower().translate(_DEACCENT)


def can_edit(who: Identity | None) -> bool:
    return who is not None and who.role == "parent" and who.assurance == "high"


def can_see(who: Identity | None, row) -> bool:
    if who is None:
        return False
    return row["visibility"] == "family" or (who.role == "parent" and who.assurance == "high")


def _photos(conn: sqlite3.Connection, item_id: int) -> list[dict]:
    return [{"id": p["id"], "caption": p["caption"]} for p in conn.execute(
        "SELECT id, caption FROM home_photos WHERE item_id = ? AND deleted_at IS NULL ORDER BY id", (item_id,))]


def _item(conn: sqlite3.Connection, row) -> dict:
    return {"id": row["id"], "title": row["title"], "topic": row["category"], "location": row["location"],
            "steps": row["steps"], "notes": row["notes"], "visibility": row["visibility"],
            "check_date": row["check_date"], "guide_key": row["guide_key"], "updated": row["updated_at"],
            "photos": _photos(conn, row["id"])}


def items(conn: sqlite3.Connection, who: Identity) -> list[dict]:
    rows = conn.execute("SELECT * FROM home_items WHERE deleted_at IS NULL ORDER BY category, title COLLATE NOCASE").fetchall()
    return [_item(conn, r) for r in rows if can_see(who, r)]


def guide(conn: sqlite3.Connection, who: Identity) -> list[dict]:
    """The walk-through with the item that covers each step (None while it is not written)."""
    done = {i["guide_key"]: i["id"] for i in items(conn, who) if i["guide_key"]}
    return [{"key": k, "title": t, "category": c, "hint": h, "item_id": done.get(k)} for k, t, c, h in GUIDE]


def _row(conn: sqlite3.Connection, item_id: int):
    row = conn.execute("SELECT * FROM home_items WHERE id = ? AND deleted_at IS NULL", (item_id,)).fetchone()
    if row is None:
        raise ValueError("Lekcia sa nenašla.")
    return row


def save(conn: sqlite3.Connection, who: Identity, data: dict) -> int:
    if not can_edit(who):
        raise PermissionError("Zizi môžu učiť len rodičia.")
    title = " ".join(str(data.get("title") or "").split())[:120]
    if not title:
        raise ValueError("Chýba názov.")
    category = " ".join(str(data.get("category") or "").split())[:40] or "Iné"
    visibility = data.get("visibility") or "family"
    if visibility not in VISIBILITY:
        raise ValueError("Neznáma viditeľnosť.")
    check = data.get("check_date") or None
    if check:
        try:
            check = date.fromisoformat(check).isoformat()
        except ValueError:
            raise ValueError("Dátum kontroly nie je platný.") from None
    key = data.get("guide_key") or None
    if key not in GUIDE_KEYS:
        key = None
    fields = {"title": title, "category": category, "location": str(data.get("location") or "").strip()[:500],
              "steps": str(data.get("steps") or "").strip()[:2000], "notes": str(data.get("notes") or "").strip()[:2000],
              "visibility": visibility, "check_date": check, "guide_key": key}
    if data.get("id"):
        row = _row(conn, int(data["id"]))
        conn.execute(f"UPDATE home_items SET {', '.join(f'{k} = ?' for k in fields)}, updated_at = ? WHERE id = ?",
                     (*fields.values(), now(), row["id"]))
        return row["id"]
    return conn.execute(f"INSERT INTO home_items ({', '.join(fields)}, created_by, created_at, updated_at) "
                        f"VALUES ({', '.join('?' * len(fields))}, ?, ?, ?)",
                        (*fields.values(), who.member_id, now(), now())).lastrowid


def remove(conn: sqlite3.Connection, who: Identity, item_id: int) -> None:
    if not can_edit(who):
        raise PermissionError("Zizi môžu učiť len rodičia.")
    _row(conn, item_id)
    conn.execute("UPDATE home_items SET deleted_at = ? WHERE id = ?", (now(), item_id))


def add_photo(conn: sqlite3.Connection, who: Identity, item_id: int, file: str, caption: str = "") -> int:
    if not can_edit(who):
        raise PermissionError("Zizi môžu učiť len rodičia.")
    _row(conn, item_id)
    return conn.execute("INSERT INTO home_photos (item_id, file, caption, created_at) VALUES (?, ?, ?, ?)",
                        (item_id, file, " ".join(caption.split())[:200], now())).lastrowid


def remove_photo(conn: sqlite3.Connection, who: Identity, photo_id: int) -> None:
    if not can_edit(who):
        raise PermissionError("Zizi môžu učiť len rodičia.")
    conn.execute("UPDATE home_photos SET deleted_at = ? WHERE id = ?", (now(), photo_id))


def photo_file(conn: sqlite3.Connection, who: Identity, photo_id: int) -> str | None:
    """The stored file of a photo the speaker may see, else None."""
    row = conn.execute("SELECT p.file, i.visibility FROM home_photos p JOIN home_items i ON i.id = p.item_id "
                       "WHERE p.id = ? AND p.deleted_at IS NULL AND i.deleted_at IS NULL", (photo_id,)).fetchone()
    return row["file"] if row and can_see(who, row) else None


# ---------- what Zizi is told ----------

def _stems(text: str) -> set[str]:
    # Slovak endings change ("voda", "vody", "vodu"): drop the last letter of short words.
    return {w[:max(3, min(5, len(w) - 1))] for w in re.findall(r"\w+", _plain(text)) if len(w) >= 4}


# Words people use that a lesson may not contain ("vypadol prúd" → the breaker): any word of
# a group in the question brings in the whole group.
_SYNONYMS = (
    ("prud", "elektri", "svetl", "istic", "poistk", "zasuvk", "rozvadz"),
    ("voda", "vody", "vodu", "vodom", "tecie", "zatiek", "vytop", "kohut", "uzaver"),
    ("plyn", "smrdi", "unik"),
    ("kure", "kotol", "kotl", "teplo", "radiat"),
    ("liek", "lekarn", "horuc", "teplot", "bolest", "naplast", "obvaz"),
    ("hasiac", "poziar", "detekt", "dym"),
    ("zasob", "baterk", "sviec", "konzerv", "pitn"),
    ("dokument", "pas", "rodny list", "poistn", "zmluv", "obciansk"),
    ("kluc", "zamk", "dvere", "brana"),
)


def relevant(conn: sqlite3.Connection, who: Identity, text: str) -> list[dict]:
    """Lessons the question is about: words shared with the title and topic, the text, the place."""
    plain = _plain(text)
    asked = _stems(text)
    for group in _SYNONYMS:
        if any(w in plain for w in group):
            asked |= {w[:max(3, min(5, len(w) - 1))] for w in group}
    if emergency.is_fire(plain):   # "Horí!": the extinguisher and the main breaker
        asked |= {"hasia", "poziar", "istic", "rozva", "hlavn"}
    scored = []
    for item in items(conn, who):
        score = (3 * len(asked & _stems(f"{item['title']} {item['topic']}"))
                 + 2 * len(asked & _stems(item["notes"])) + len(asked & _stems(f"{item['location']} {item['steps']}")))
        if score:
            scored.append((score, item))
    scored.sort(key=lambda s: -s[0])
    return [item for _, item in scored[:MAX_ITEMS]]


def _line(item: dict) -> str:
    parts = [f"{item['title']} ({item['topic']})"]
    if item["notes"]:
        parts.append(item["notes"])
    if item["location"]:
        parts.append(f"kde: {item['location']}")
    if item["steps"]:
        parts.append(f"postup: {item['steps']}")
    if item["check_date"]:
        parts.append(f"skontrolovať / platí do: {item['check_date']}")
    if item["photos"]:
        parts.append("fotky: " + ", ".join(PHOTO_PATH + str(p["id"]) for p in item["photos"]))
    return " – ".join(parts)


def lines(conn: sqlite3.Connection, who: Identity, text: str) -> list[str]:
    found = relevant(conn, who, text)
    if not found:
        if any(t in _plain(text) for t in _HOUSE):
            return ["Tréner (čo rodina Zizi naučila): o tomto tam zatiaľ nič nie je. Povedz jednou vetou, že to u nich "
                    "nemáš zapísané, a potom POMÔŽ zo všeobecných znalostí: kde to v rodinných domoch zvyčajne býva, "
                    "ako to spoznať a čo bezpečne urobiť – jasne povedz, že je to všeobecná rada, nie ich dom, a o ich "
                    "dome si nič nevymýšľaj. Na záver ponúkni, že ťa to môžu naučiť v časti Tréner alebo fotkou "
                    "v chate („toto je…“).", emergency.line(conn)]
        return []
    return (["Tréner (čo ťa naučili rodičia – ber ako fakt a odpovedz PRÁVE podľa toho, nie podľa všeobecných "
             "znalostí: povedz, kde to presne je, a vysvetli popis a postup vlastnými slovami, krok po kroku; "
             "nič nevynechaj a nič nepridávaj. Toto stačí: zizi_find ani iné nástroje už nevolaj. Na koniec odpovede pridaj odkazy na fotky presne v tvare "
             "/dom/foto/číslo, appka ich ukáže):"]
            + [_line(i) for i in found] + [emergency.line(conn)])
