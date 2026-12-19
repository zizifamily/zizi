"""Languages Zizi speaks: the family's language and, optionally, one per member.

A member without a language of their own uses the family's; the family's is Slovak until a
parent sets another. Each language names its Whisper language and its Piper voice.
"""

from __future__ import annotations

import sqlite3

from . import settings

# Piper voices: the most natural medium-quality voice of each language (a female one where
# it is as good: a family assistant has so far been "she" in Slovak).
LANGS: dict[str, dict[str, str]] = {
    "sk": {"name": "Slovenčina", "english": "Slovak", "voice": "sk_SK-lili-medium"},
    "cs": {"name": "Čeština", "english": "Czech", "voice": "cs_CZ-jirka-medium"},
    "pl": {"name": "Polski", "english": "Polish", "voice": "pl_PL-gosia-medium"},
    "hu": {"name": "Magyar", "english": "Hungarian", "voice": "hu_HU-anna-medium"},
    "de": {"name": "Deutsch", "english": "German", "voice": "de_DE-thorsten-medium"},
    "en": {"name": "English", "english": "English", "voice": "en_US-lessac-medium"},
    "ro": {"name": "Română", "english": "Romanian", "voice": "ro_RO-mihai-medium"},
    "es": {"name": "Español", "english": "Spanish", "voice": "es_ES-davefx-medium"},
}
DEFAULT = "sk"
FAMILY_KEY = "locale.family"


def member_key(member_id: int) -> str:
    return f"locale.member.{member_id}"


def family_lang(conn: sqlite3.Connection) -> str:
    lang = settings.get(conn, FAMILY_KEY, DEFAULT)
    return lang if lang in LANGS else DEFAULT


def member_lang(conn: sqlite3.Connection, member_id: int) -> str:
    """The member's own language, else the family's."""
    own = settings.get(conn, member_key(member_id))
    return own if own in LANGS else family_lang(conn)


def own_lang(conn: sqlite3.Connection, member_id: int) -> str | None:
    """The member's own choice only (None: follows the family)."""
    own = settings.get(conn, member_key(member_id))
    return own if own in LANGS else None


def set_family(conn: sqlite3.Connection, lang: str) -> None:
    if lang not in LANGS:
        raise ValueError(lang)
    settings.put(conn, {FAMILY_KEY: lang})


def set_member(conn: sqlite3.Connection, member_id: int, lang: str | None) -> None:
    """*lang* None or "": the member follows the family's language again."""
    if lang and lang not in LANGS:
        raise ValueError(lang)
    settings.put(conn, {member_key(member_id): lang or ""})


def answer_in(lang: str) -> str:
    """The instruction that makes the model answer in *lang*, whatever its context is written in."""
    return f"Always answer in {LANGS.get(lang, LANGS[DEFAULT])['english']}, whatever language the context is in."
