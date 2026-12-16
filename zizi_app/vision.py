"""Reading photos with the local model: a school timetable becomes structured data."""

from __future__ import annotations

import base64
import json

import aiohttp

from zizi_core.llm import main_model
from zizi_core.timetable import DAYS

OLLAMA_CHAT = "http://127.0.0.1:11434/api/chat"

_TIMETABLE_SCHEMA = {
    "type": "object",
    "properties": {
        "is_timetable": {"type": "boolean"},
        "student": {"type": "string"},
        "periods": {"type": "array", "items": {
            "type": "object", "required": ["number"],
            "properties": {"number": {"type": "integer"}, "start": {"type": "string"}, "end": {"type": "string"}}}},
        "days": {"type": "object", "properties": {d: {"type": "array", "items": {"type": "string"}} for d in DAYS}},
    },
    "required": ["is_timetable"],
}
_TIMETABLE_PROMPT = (
    "Je na fotke školský rozvrh hodín? Ak nie, vráť iba is_timetable false. Ak áno, nastav is_timetable true, "
    "do student napíš meno žiaka, ak je na fotke napísané (inak prázdne), a prepíš rozvrh presne do JSON podľa "
    "schémy. Pre každý deň uveď predmety v poradí hodín; prázdnu hodinu zapíš ako prázdny reťazec \"\", "
    "nevynechávaj ju. Skratky predmetov ponechaj tak, ako sú napísané, nič nevymýšľaj.")


class VisionError(Exception):
    """The photo could not be read; the message is safe to show the user."""


async def read_timetable(http: aiohttp.ClientSession, image: bytes, url: str = OLLAMA_CHAT) -> dict:
    """{"is_timetable": bool, "student": name on the photo, "periods": …, "days": …}."""
    body = {"model": main_model(), "stream": False, "think": False, "format": _TIMETABLE_SCHEMA,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": _TIMETABLE_PROMPT,
                          "images": [base64.b64encode(image).decode()]}]}
    try:
        async with http.post(url, json=body, timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise VisionError(f"Fotku sa nepodarilo prečítať (model {resp.status}).")
            answer = await resp.json()
        return json.loads(answer["message"]["content"])
    except (aiohttp.ClientError, json.JSONDecodeError, KeyError) as exc:
        raise VisionError("Fotku sa nepodarilo prečítať, skús ju odfotiť znova a ostrejšie.") from exc


_HOUSE_SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "topic": {"type": "string"}, "knowledge": {"type": "string"},
                   "location": {"type": "string"}, "steps": {"type": "string"}},
    "required": ["title", "topic", "knowledge", "location", "steps"],
}
_HOUSE_PROMPT = (
    "Rodič učí rodinnú asistentku Zizi niečo nové a ukazuje to na fotke. Napísal: „{text}“. Vyplň po slovensky: "
    "title = krátky názov (napr. Hlavný uzáver vody, Kotol, Babkin recept na buchty); "
    "topic = téma, najlepšie jedna z: Dom, Zdravie a lieky, Bezpečnosť, Zásoby, Rodina a zvyky, Škola, Auto, Záhrada, "
    "Recepty, Kontakty, Dokumenty, Iné; knowledge = čo si má Zizi pamätať, jednou-dvoma vetami podľa rodiča; "
    "location = kde to je, IBA ak to rodič napísal; steps = postup, iba ak ho rodič napísal alebo je jasne vidno na "
    "fotke. Čo nevieš, nechaj prázdne. Nič si nevymýšľaj.")


async def read_house_item(http: aiohttp.ClientSession, images: list[bytes], text: str, url: str = OLLAMA_CHAT) -> dict:
    """{"title", "topic", "knowledge", "location", "steps"} for a photo a parent teaches Zizi with."""
    body = {"model": main_model(), "stream": False, "think": False, "format": _HOUSE_SCHEMA,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": _HOUSE_PROMPT.format(text=text[:500]),
                          "images": [base64.b64encode(i).decode() for i in images[:3]]}]}
    try:
        async with http.post(url, json=body, timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise VisionError(f"Fotku sa nepodarilo prečítať (model {resp.status}).")
            answer = await resp.json()
        return json.loads(answer["message"]["content"])
    except (aiohttp.ClientError, json.JSONDecodeError, KeyError) as exc:
        raise VisionError("Fotku sa nepodarilo prečítať.") from exc
