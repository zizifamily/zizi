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
    "nl": {"name": "Nederlands", "english": "Dutch", "voice": "nl_NL-pim-medium"},
    "pt": {"name": "Português (Brasil)", "english": "Brazilian Portuguese", "voice": "pt_BR-faber-medium"},
    "it": {"name": "Italiano", "english": "Italian", "voice": "it_IT-paola-medium"},
    "uk": {"name": "Українська", "english": "Ukrainian", "voice": "uk_UA-lada-medium"},
    "sl": {"name": "Slovenščina", "english": "Slovenian", "voice": "sl_SI-artur-medium"},
}
DEFAULT = "sk"
FAMILY_KEY = "locale.family"

# Other Piper voices a parent may pick per language (the first is the default above):
# single-speaker voices of medium or high quality from the Piper voices collection.
# f/m: a woman's or a man's voice; the locale shows the accent (es_AR: Argentina, nl_BE: Flanders).
# Piper has no Dutch woman's voice from the Netherlands, no Brazilian woman's voice and no
# Italian man's voice of medium quality yet. Ukrainian: the multi-speaker ukrainian_tts voice and
# lada x_low are left out (one speaker per voice here; x_low sounds poor). Slovenian: Piper has
# only a man's voice (artur).
VOICE_CHOICES: dict[str, tuple[tuple[str, str], ...]] = {
    "sk": (("sk_SK-lili-medium", "f"),),
    "cs": (("cs_CZ-jirka-medium", "m"), ("cs_CZ-kasandra-medium", "f")),
    "pl": (("pl_PL-gosia-medium", "f"), ("pl_PL-darkman-medium", "m"), ("pl_PL-mc_speech-medium", "m")),
    "hu": (("hu_HU-anna-medium", "f"), ("hu_HU-berta-medium", "f"), ("hu_HU-imre-medium", "m")),
    "de": (("de_DE-thorsten-medium", "m"), ("de_DE-kerstin-medium", "f"), ("de_DE-thorsten-high", "m")),
    "en": (("en_US-lessac-medium", "f"), ("en_US-amy-medium", "f"), ("en_US-ryan-medium", "m"),
           ("en_GB-alba-medium", "f"), ("en_GB-alan-medium", "m"), ("en_GB-cori-medium", "f")),
    "ro": (("ro_RO-mihai-medium", "m"),),
    "es": (("es_ES-davefx-medium", "m"), ("es_AR-daniela-high", "f"), ("es_MX-claude-high", "m")),
    "nl": (("nl_NL-pim-medium", "m"), ("nl_NL-ronnie-medium", "m"), ("nl_NL-alex-medium", "m"),
           ("nl_BE-nathalie-medium", "f")),
    "pt": (("pt_BR-faber-medium", "m"), ("pt_BR-cadu-medium", "m"), ("pt_BR-jeff-medium", "m"),
           ("pt_BR-edresson-medium", "m")),
    "it": (("it_IT-paola-medium", "f"), ("it_IT-serena-medium", "f"), ("it_IT-serena-high", "f")),
    "uk": (("uk_UA-lada-medium", "f"), ("uk_UA-tetiana-high", "f"), ("uk_UA-mykyta-high", "m"),
           ("uk_UA-oleksa-high", "m")),
    "sl": (("sl_SI-artur-medium", "m"),),
}


def voice_key(lang: str) -> str:
    return f"voice.piper.{lang}"


def voice_for(conn: sqlite3.Connection, lang: str) -> str:
    """The Piper voice the family picked for *lang*, else the language's default."""
    lang = lang if lang in LANGS else DEFAULT
    picked = settings.get(conn, voice_key(lang))
    return picked if picked in dict(VOICE_CHOICES.get(lang, ())) else LANGS[lang]["voice"]


def set_voice(conn: sqlite3.Connection, lang: str, voice: str) -> None:
    if voice not in dict(VOICE_CHOICES.get(lang, ())):
        raise ValueError(voice)
    settings.put(conn, {voice_key(lang): voice})


def langs_in_use(conn: sqlite3.Connection) -> list[str]:
    """The family's language first, then every language a member chose for themselves."""
    used = [family_lang(conn)]
    for (member_id,) in conn.execute("SELECT id FROM members ORDER BY id"):
        own = own_lang(conn, member_id)
        if own and own not in used:
            used.append(own)
    return used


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
