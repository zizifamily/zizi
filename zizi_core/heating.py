"""The thermostats in Zizi's turn context, and changes to them by the parents.

Everyone may ask how warm a room is: a heating question gets the thermostats' current
readings. Only a parent may change them, and never on the model's word: the app
recognises the command itself ("nastav obývačku na 21"), asks the parent to confirm the
exact change and makes it when the next message says yes, writing every one of those
answers itself. The model never sees that exchange, so it cannot imitate the
confirmation question without anything behind it (it did). The children set their
room on the thermostat itself.

The thermostats are read through Home Assistant (zizi_hass) once the family's thermostats
are there, else straight over the home network (zizi_tuya, tinytuya); both run in the Zizi
virtualenv, not in Hermes' environment, called as a subprocess with the same JSON results."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import heating_schedule as schedule
from .db import DEFAULT_DB_PATH, connect
from .identity import Identity
from .memory import _DEACCENT
from .paths import DATA

_REPO = Path(__file__).resolve().parent.parent
_PYTHON = _REPO / ".venv" / "bin" / "python"
DEVICES = DATA / "tuya" / "devices.json"
HASS_THERMOSTATS = DATA / "homeassistant" / "thermostats.json"   # zizi_hass: room name -> Home Assistant entity
MIN_TARGET, MAX_TARGET = 5, 30
CONFIRM_SECONDS = 300
STATUS_SECONDS = 30
# Hermes gives up on the whole turn context after 8 s, so a reading must be done well before.
STATUS_TIMEOUT, SET_TIMEOUT = 6, 20

log = logging.getLogger("zizi_core.heating")

_HEATING_WORDS = ("termostat", "kuren", "kuri", "vykur", "radiator", "podlahov")
_WARMTH_WORDS = ("teplot", "stup", "teplo", "zima", "chladn", "studen", "°")
_INDOORS = ("doma", "v dome", "v izb", "vnutri", "v byte", "miestnost", "izba", "izbe", "izby")
_EVERYWHERE = ("vsetk", "vsade", "cely dom", "celom dome", "cely byt")
# Stems, so a typo after them ("nastacv") still counts.
_VERBS = ("nast", "zvys", "zniz", "zapn", "vypn", "prepn", "prida", "uber", "zmen", "daj", "pust")
_REVERT = ("vrat", "spat", "povodn", "predosl", "predchadzajuc")
_CHECK = ("over", "skontrol", "kontrol", "potvrd")
RECENT_SECONDS = 300
_YES = {"ano", "hej", "jo", "jj", "ok", "okej", "potvrdzujem", "suhlasim", "urob", "sprav", "nastav", "jasne", "mozes"}
_NO = {"nie", "zrus", "nechaj", "netreba", "stop"}
_GENERIC = {"termostat", "thermostat", "izba", "izby"}

# Pending changes by speaker (channel, id): the API server may build a new agent per request.
_PENDING: dict[tuple[str, str | None], tuple[float, list[dict]]] = {}
# The last change each speaker made, for "vráť to späť" and "over to".
_DONE: dict[tuple[str, str | None], tuple[float, list[dict]]] = {}
_STATUS: tuple[float, list[dict]] | None = None


def _plain(text: str) -> str:
    return (text or "").lower().translate(_DEACCENT)


def _backend() -> str:
    """Home Assistant when it has the family's thermostats; the thermostats take one local
    connection at a time, so never both."""
    return "zizi_hass" if HASS_THERMOSTATS.exists() else "zizi_tuya"


def _run(*args: str) -> list | dict:
    started = time.monotonic()
    backend = _backend()
    try:
        done = subprocess.run([str(_PYTHON), "-m", backend, *args], cwd=_REPO, capture_output=True, text=True,
                              timeout=STATUS_TIMEOUT if args[0] == "status" else SET_TIMEOUT, check=True)
    except subprocess.SubprocessError as exc:
        log.warning("%s %s failed after %.1f s: %s %s", backend, args[0], time.monotonic() - started, type(exc).__name__,
                    (getattr(exc, "stderr", "") or "")[-300:])
        raise
    result = json.loads(done.stdout)
    failed = [t["name"] + ": " + t.get("error", "")[:80] for t in (result if isinstance(result, list) else [result]) if not t["ok"]]
    log.info("%s %s in %.1f s%s", backend, args[0], time.monotonic() - started, f", failed: {failed}" if failed else "")
    return result


def names() -> list[str]:
    """Thermostat names as the Smart Life app has them, without the word "termostat"."""
    if HASS_THERMOSTATS.exists():
        return list(json.loads(HASS_THERMOSTATS.read_text()))
    if not DEVICES.exists():
        return []
    return [" ".join(w for w in d["name"].split() if w.lower() not in ("termostat", "thermostat")) or d["name"]
            for d in json.loads(DEVICES.read_text())]


def rooms_in(plain: str, all_names: list[str]) -> list[str]:
    """The thermostats a message names ("v obývačke", "u Jakuba", "všade")."""
    if any(word in plain for word in _EVERYWHERE):
        return list(all_names)
    def stems(name):
        return {w[:5] for w in _plain(name).split() if len(w) >= 4 and w not in _GENERIC}
    return [n for n in all_names if any(re.search(rf"\b{s}", plain) for s in stems(n))]


def is_heating_question(plain: str, all_names: list[str]) -> bool:
    if not all_names:
        return False
    if any(word in plain for word in _HEATING_WORDS):
        return True
    return any(word in plain for word in _WARMTH_WORDS) and (
        bool(rooms_in(plain, all_names)) or any(word in plain for word in _INDOORS))


def status(run=_run) -> list[dict]:
    """Every thermostat's state; a complete reading from the last half minute is reused, one
    where a thermostat did not answer is not (asking again must really ask again)."""
    global _STATUS
    if _STATUS is not None and time.monotonic() - _STATUS[0] <= STATUS_SECONDS:
        return _STATUS[1]
    found = run("status")
    _STATUS = (time.monotonic(), found) if all(t["ok"] for t in found) else None
    return found


def _degrees(value) -> str:
    return f"{value:.1f}".replace(".", ",").removesuffix(",0") + " °C" if isinstance(value, (int, float)) else "?"


def _state(t: dict) -> str:
    if not t["ok"]:
        return f"{t['name']}: nedostupný"
    if t["on"] is False:
        return f"{t['name']}: vypnutý, v miestnosti {_degrees(t['current'])}"
    return (f"{t['name']}: v miestnosti {_degrees(t['current'])}, nastavené {_degrees(t['target'])}"
            f"{', podľa programu' if t['mode'] == 'program' else ''}")


def lines(who: Identity, plain: str, run=_run, db=None) -> list[str]:
    """Readings of the asked rooms (every room when none is named) for any family member."""
    try:
        found = status(run)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return [f"Termostaty sa teraz nepodarilo prečítať ({type(exc).__name__}); povedz to, čísla si nevymýšľaj."]
    asked = set(rooms_in(plain, [t["name"] for t in found])) or {t["name"] for t in found}
    out = ["Termostaty (práve prečítané; teplotu v miestnosti meria termostat): "
           + "; ".join(_state(t) for t in found if t["name"] in asked) + "."]
    try:
        conn = (db or _db)()
        try:
            programs = [r for r in schedule.active(conn) if r["room"] in asked]
        finally:
            conn.close()
    except sqlite3.Error:
        programs = []
    if programs:
        out.append("Program kúrenia, ktorý vedie Zizi: " + schedule.describe(programs) + ".")
    if who.role == "parent" and who.assurance == "high":
        out.append("Kúrenie aj jeho program mení aplikácia, nie ty: rodič napíše vetu ako „nastav obývačku na 21 stupňov“, "
                   "„vypni kúrenie v hosťovskej“ alebo „v obývačke o 23:00 na 18 a o 6:00 na 19“ (program; „aké mám "
                   "programy“, „zruš program v obývačke“) a aplikácia sa ho sama opýta na potvrdenie. Ty sa na zmenu "
                   "nikdy nepýtaj a netvrď, že si niečo zmenila; ak rodič chce zmenu, poraď mu takú vetu.")
    else:
        out.append("Deti cez Zizi kúrenie nemenia: teplotu si nastavia priamo na termostate v izbe alebo poprosia rodiča.")
    return out


def command(plain: str, all_names: list[str]) -> dict | None:
    """{"rooms", "target"|"delta", "on", "mode"} for a heating command, None for anything else."""
    # A clock time is a schedule ("o stupeň nižšie a späť o 6:00"), not a change to make now.
    if re.search(r"\b\d{1,2}[:.]\d{2}\b|\bo\s+\d{1,2}\s*(?:hod|rano|vecer|v noci)", plain):
        return None
    if any(re.search(rf"\b{word}", plain) for word in _REVERT):
        return {"rooms": rooms_in(plain, all_names), "revert": True}
    if not any(re.search(rf"\b{verb}", plain) for verb in _VERBS):
        return None
    rooms = rooms_in(plain, all_names)
    if not rooms or not (any(word in plain for word in _HEATING_WORDS + _WARMTH_WORDS)
                         or re.search(r"\b(?:na|o)\s+\d{1,2}\b", plain)
                         or "program" in plain or "manual" in plain or re.search(r"\b(?:zapn|vypn)", plain)):
        return None
    wanted: dict = {"rooms": rooms}
    relative = re.search(r"\bo\s+(\d{1,2})\b", plain)
    absolute = re.search(r"\bna\s+(\d{1,2})\b", plain) or (
        None if relative else re.search(r"\b(\d{1,2})\s*(?:°|stup)", plain))
    lower = re.search(r"\b(?:zniz|uber)", plain)
    if re.search(r"\b(?:zvys|pridaj|zniz|uber)", plain) and not absolute:
        wanted["delta"] = (int(relative.group(1)) if relative else 1) * (-1 if lower else 1)
    elif absolute:
        wanted["target"] = int(absolute.group(1))
    if re.search(r"\bvypn", plain):
        wanted["on"] = False
    elif re.search(r"\b(?:zapn|pust)", plain):
        wanted["on"] = True
    if "program" in plain or "automat" in plain:
        wanted["mode"] = "program"
    elif "manual" in plain or "rucn" in plain:
        wanted["mode"] = "manual"
    return wanted if len(wanted) > 1 else None


def _plan(wanted: dict, found: list[dict]) -> tuple[list[dict], list[str]]:
    """Concrete per-thermostat changes, and why some cannot be made."""
    changes, problems = [], []
    for t in found:
        if t["name"] not in wanted["rooms"]:
            continue
        if not t["ok"]:
            problems.append(f"{t['name']} teraz neodpovedá")
            continue
        change = {"name": t["name"], "before": t}
        if "delta" in wanted or "target" in wanted:
            target = t["target"] + wanted["delta"] if "delta" in wanted else wanted["target"]
            if not MIN_TARGET <= target <= MAX_TARGET:
                problems.append(f"{t['name']}: {target} °C je mimo rozsahu {MIN_TARGET}–{MAX_TARGET} °C")
                continue
            change["target"] = int(target)
        for key in ("on", "mode"):
            if key in wanted:
                change[key] = wanted[key]
        changes.append(change)
    return changes, problems


def _describe(change: dict) -> str:
    before, parts = change["before"], []
    if change.get("on") is False:
        parts.append("vypnúť")
    elif change.get("on") is True and before["on"] is False:
        parts.append("zapnúť")
    if "target" in change:
        parts.append(f"z {_degrees(before['target'])} na {_degrees(change['target'])}"
                     + (" (ručne, nie podľa programu)" if before["mode"] == "program" else ""))
    elif change.get("mode") == "program":
        parts.append("prepnúť na program")
    elif change.get("mode") == "manual" and before["mode"] != "manual":
        parts.append(f"prepnúť na ručné ovládanie ({_degrees(before['target'])})")
    return f"{change['name']}: {' a '.join(parts) or 'bez zmeny'}"


def _answer_word(plain: str) -> str | None:
    words = re.findall(r"\w+", plain)
    if not words or len(words) > 5:
        return None
    return "yes" if words[0] in _YES else "no" if words[0] in _NO else None


def _revert_plan(wanted: dict, speaker) -> list[dict]:
    """Put back what the speaker's last change replaced (only the rooms named, if any)."""
    done = _DONE.get(speaker)
    if not done or time.monotonic() - done[0] > CONFIRM_SECONDS * 2:
        return []
    changes = []
    for change in done[1]:
        if wanted["rooms"] and change["name"] not in wanted["rooms"]:
            continue
        before, after = change["before"], change["after"]
        back = {"name": change["name"], "before": after}
        if before["target"] != after["target"]:
            back["target"] = int(before["target"])
        if before["on"] != after["on"]:
            back["on"] = before["on"]
        if before["mode"] != after["mode"]:
            back["mode"] = before["mode"]
        changes.append(back)
    return changes


def _make(pending: list[dict], speaker, run) -> str:
    global _STATUS
    _STATUS = None
    results, made = [], []
    for change in pending:
        args = ["set", change["name"]]
        if "target" in change:
            args += ["--target", str(change["target"])]
        if "on" in change:
            args.append("--on" if change["on"] else "--off")
        if "mode" in change:
            args += ["--mode", change["mode"]]
        try:
            result = run(*args)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            result = {"name": change["name"], "ok": False, "error": type(exc).__name__}
        results.append(result)
        if result["ok"]:
            made.append({"name": change["name"], "before": change["before"], "after": result})
    if made:
        _DONE[speaker] = (time.monotonic(), made)
    reply = []
    if made:
        reply.append("Hotovo. Termostat teraz hlási – " + "; ".join(_state(m["after"]) for m in made) + ".")
    failed = [r["name"] for r in results if not r["ok"]]
    if failed:
        reply.append("Nepodarilo sa zmeniť: " + ", ".join(failed) + " (neodpovedá). Skús to o chvíľu znova.")
    return " ".join(reply)


def _readings(rooms: list[str], run) -> str:
    try:
        found = status(run)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "Termostaty teraz neodpovedajú, skús to o chvíľu znova."
    return "Termostat hlási – " + "; ".join(_state(t) for t in found if t["name"] in rooms) + "."


def _db():
    return connect(DEFAULT_DB_PATH)


def _save_program(pending: dict, who: Identity, db) -> str:
    conn = db()
    try:
        if pending["program"] == "pause":
            start, end = datetime.fromisoformat(pending["from"]), datetime.fromisoformat(pending["until"])
            schedule.pause(conn, start, end, pending["rooms"])
            return ("Hotovo. " + schedule.describe_pause(schedule.current_pause(conn, datetime.now()))
                    + " Teploty medzitým zostanú, ako ich nastavíte. Skôr ho vrátiš vetou „obnov program kúrenia“.")
        if pending["program"] == "delete":
            schedule.remove(conn, pending["rooms"])
            return "Hotovo, program kúrenia som zrušila: " + ", ".join(pending["rooms"]) + ". Teploty zostávajú, ako sú."
        for room, points in pending["rooms"].items():
            schedule.add(conn, room, points, pending["days"], who.member_id, datetime.now())
        return ("Uložené. Program kúrenia – " + schedule.describe(schedule.active(conn)) + ". "
                "Prvá zmena príde v najbližšom uvedenom čase.")
    finally:
        conn.close()


def _program(plain: str, who: Identity | None, parent: bool, speaker, run, db) -> str | None:
    """The app's answer to a heating-program message, None when it is not one."""
    all_names = names()
    # "program" alone is also the zoo's, the cinema's or the day's: only a message that names
    # the heating, a thermostat, a room or degrees is about the heating program.
    if not (any(w in plain for w in _HEATING_WORDS + _WARMTH_WORDS) or rooms_in(plain, all_names)):
        return None
    if schedule.wants_list(plain):
        conn = db()
        try:
            rows, paused = schedule.active(conn), schedule.current_pause(conn, datetime.now())
        finally:
            conn.close()
        return ("Program kúrenia – " + schedule.describe(rows) + ". " + schedule.describe_pause(paused)).strip() \
            if rows else "Zatiaľ nemám uložený žiadny program kúrenia."
    if period := schedule.wants_pause(plain, datetime.now()):
        if not parent:
            return "Program kúrenia môžu meniť len rodičia."
        conn = db()
        try:
            having = sorted({r["room"] for r in schedule.active(conn)})
        finally:
            conn.close()
        rooms = [r for r in having if r in rooms_in(plain, all_names)]
        if not having:
            return "Zatiaľ nemám uložený žiadny program kúrenia, nie je čo vynechať."
        start, end, said = period
        _PENDING[speaker] = (time.monotonic(), {"program": "pause", "rooms": rooms or None,
                                                "from": start.isoformat(timespec="minutes"),
                                                "until": end.isoformat(timespec="minutes")})
        return (f"Mám vynechať program kúrenia – {', '.join(rooms) if rooms else 'všetky miestnosti'} – {said}? "
                "Odpíš áno alebo nie.")
    if schedule.wants_resume(plain):
        conn = db()
        try:
            paused = schedule.current_pause(conn, datetime.now())
            if paused and parent:
                schedule.end_pause(conn)
        finally:
            conn.close()
        if paused and not parent:
            return "Program kúrenia môžu meniť len rodičia."
        if paused:
            return "Program kúrenia znova beží; do minúty nastavím teploty podľa neho."
    deleting = schedule.wants_delete(plain)
    rooms = rooms_in(plain, all_names)
    if not deleting and not (schedule.has_time(plain) and (rooms or any(w in plain for w in _HEATING_WORDS))):
        return None
    if not parent:
        return "Program kúrenia môžu meniť len rodičia."
    if deleting:
        conn = db()
        try:
            having = sorted({r["room"] for r in schedule.active(conn)})
        finally:
            conn.close()
        chosen = [r for r in having if r in rooms] if rooms else having
        if not chosen:
            return "Takýto program kúrenia nemám uložený."
        _PENDING[speaker] = (time.monotonic(), {"program": "delete", "rooms": chosen})
        return "Mám zrušiť program kúrenia – " + ", ".join(chosen) + "? Odpíš áno alebo nie."
    example = "Napíš napríklad „v obývačke o 23:00 na 18 a o 6:00 na 19“."
    if not rooms:
        return "Pre ktorú miestnosť má program platiť? " + example
    points = schedule.parse(plain)
    if not points:
        return "Program som nepochopila: pri každom čase potrebujem vedieť, na koľko stupňov. " + example
    try:
        found = {t["name"]: t for t in status(run)}
    except (OSError, subprocess.SubprocessError, ValueError):
        return "Termostaty teraz neodpovedajú, program som neuložila. Skús to o chvíľu znova."
    plan, problems = {}, []
    for room in rooms:
        t = found.get(room)
        if not t or not t["ok"]:
            problems.append(f"{room} teraz neodpovedá")
            continue
        fixed = schedule.resolve(points, int(t["target"]))
        wrong = [f"{target} °C" for _, target in fixed if not MIN_TARGET <= target <= MAX_TARGET]
        if wrong:
            problems.append(f"{room}: {', '.join(wrong)} je mimo rozsahu {MIN_TARGET}–{MAX_TARGET} °C")
            continue
        plan[room] = fixed
    reply = ("Nedá sa: " + "; ".join(problems) + ". ") if problems else ""
    if not plan:
        return reply + "Program som neuložila."
    days = schedule.days_in(plain)
    _PENDING[speaker] = (time.monotonic(), {"program": "add", "rooms": plan, "days": days})
    text = "; ".join(f"{room}: {schedule.DAYS_TEXT[days]} " + ", ".join(f"{at.lstrip('0') or '0'}"
                     f" → {target} °C" for at, target in points) for room, points in plan.items())
    return reply + f"Mám uložiť program kúrenia – {text}? Odpíš áno alebo nie."


def handle(who: Identity | None, speaker: tuple[str, str | None], message: str, run=None, db=None) -> str | None:
    """The app's own answer to a heating command or program, a confirmation of one or a
    check right after one; None when the message is not about changing the heating."""
    run, db = run or _run, db or _db
    plain = _plain(message)
    pending = _PENDING.pop(speaker, None)
    parent = who is not None and who.role == "parent" and who.assurance == "high"
    if pending and time.monotonic() - pending[0] <= CONFIRM_SECONDS:
        answer = _answer_word(plain)
        if answer == "yes" and parent:
            if isinstance(pending[1], dict):
                return _save_program(pending[1], who, db)
            return _make(pending[1], speaker, run)
        if answer == "no":
            return "Dobre, kúrenie som nemenila."
    done = _DONE.get(speaker)
    words = re.findall(r"\w+", plain)
    if (done and time.monotonic() - done[0] <= RECENT_SECONDS and len(words) <= 4
            and any(w.startswith(_CHECK) for w in words)):
        return _readings([m["name"] for m in done[1]], run)
    reply = _program(plain, who, parent, speaker, run, db)
    if reply:
        return reply
    wanted = command(plain, names())
    if wanted is None:
        return None
    if not parent:
        return ("Kúrenie cez Zizi môžu meniť len rodičia. Teplotu si nastav priamo na termostate v izbe, "
                "alebo popros rodiča.")
    if wanted.get("revert"):
        changes = _revert_plan(wanted, speaker)
        if not changes:
            return "Nemám čo vrátiť: v posledných minútach som cez Zizi kúrenie nemenila."
        problems = []
    else:
        try:
            found = status(run)
        except (OSError, subprocess.SubprocessError, ValueError):
            return "Termostaty teraz neodpovedajú, nič som nezmenila. Skús to o chvíľu znova."
        changes, problems = _plan(wanted, found)
    reply = ("Nedá sa: " + "; ".join(problems) + ". ") if problems else ""
    if not changes:
        return reply + "Nič som nezmenila."
    _PENDING[speaker] = (time.monotonic(), changes)
    return reply + "Mám zmeniť kúrenie – " + "; ".join(_describe(c) for c in changes) + "? Odpíš áno alebo nie."
