"""Teaching Zizi from the chat (Tréner): a parent sends a photo with "toto je hlavný uzáver
vody v pivnici", the app reads it into a lesson, shows what it understood and saves it,
photo included, after a yes. Like heating, the model never answers this."""

from __future__ import annotations

import base64
import re
import time

from aiohttp import web

from zizi_core import home_guide
from zizi_core.heating import _answer_word
from zizi_core.memory import _DEACCENT

from . import home_api, vision
from .common import db

CONFIRM_SECONDS = 600
# "toto je…", "tu je…", "tu máme…", "zapamätaj si, kde…": a parent showing something.
_TEACH_RE = re.compile(r"\b(toto|tuto|tu|tam|tieto|tento|tato)\s+(je|su|sa|mame|najdes|lezi|visi|byva)\b"
                       r"|\b(zapamataj|zapis|uloz|pridaj|nauc|poznac)\w*\b")
_PENDING: dict[str, tuple[float, dict, list[bytes]]] = {}


def is_teaching(text: str) -> bool:
    return bool(_TEACH_RE.search((text or "").lower().translate(_DEACCENT)))


def describe(fields: dict, photos: int) -> str:
    parts = [f"„{fields['title']}“ ({fields['category']})"]
    if fields.get("notes"):
        parts.append(fields["notes"])
    if fields.get("location"):
        parts.append(f"kde: {fields['location']}")
    if fields.get("steps"):
        parts.append(f"postup: {fields['steps']}")
    parts.append(f"{photos} {'fotka' if photos == 1 else 'fotky' if photos < 5 else 'fotiek'}")
    return " – ".join(parts)


async def propose(request: web.Request, who, device: str, text: str, images: list[str]) -> str | None:
    """A draft guide item from photos a parent sends with a teaching sentence, else None."""
    if not images or not home_guide.can_edit(who) or not is_teaching(text):
        return None
    raws = [base64.b64decode(i.split(",", 1)[1]) for i in images]
    try:
        fields = await vision.read_house_item(request.app["http"], raws, text, request.app["ollama_url"])
    except vision.VisionError:
        return None
    clean = {k: " ".join(str(fields.get(k) or "").split()) for k in ("title", "topic", "knowledge", "location", "steps")}
    if not clean["title"]:
        return None
    fields = {"title": clean["title"], "category": clean["topic"][:40] or "Iné", "notes": clean["knowledge"],
              "location": clean["location"], "steps": clean["steps"]}
    _PENDING[device] = (time.monotonic(), fields, raws)
    return (f"Mám sa to naučiť? {describe(fields, len(raws))}. Odpíš áno alebo nie; "
            "podrobnosti potom doplníš v časti Tréner.")


def confirm(request: web.Request, who, device: str, text: str) -> str | None:
    """The answer to a pending draft: yes saves it with its photos; None when none is pending."""
    pending = _PENDING.pop(device, None)
    if not pending or time.monotonic() - pending[0] > CONFIRM_SECONDS:
        return None
    answer = _answer_word((text or "").lower().translate(_DEACCENT))
    if answer == "no":
        return "Dobre, nič som si neuložila."
    if answer != "yes":
        return None
    _, fields, raws = pending
    conn = db(request)
    try:
        item = home_guide.save(conn, who, fields)
        for raw in raws:
            home_guide.add_photo(conn, who, item, home_api.store_bytes(request, raw))
    except (PermissionError, ValueError) as exc:
        return f"Neuložila som: {exc}"
    finally:
        conn.close()
    return f"Naučila som sa: {describe(fields, len(raws))}. Nájdeš to v menu v časti Tréner."
