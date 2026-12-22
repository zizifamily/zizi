"""Zizi in Czech and English: the Slovak checks read a Slovak version of the message.

Zizi's commands and question checks ("zapamätaj si", "zapíš do kalendára", the weather, the
school…) are written for Slovak. A member who speaks Czech or English gets the same help:
their message is translated to Slovak for those checks only, by the main model (the small
one translates badly; the main one takes about half a second and keeps the conversation
cached). The model still reads and answers the original message, in the member's language.

The app's own fixed replies are Slovak; ``in_lang`` gives them in the member's language.
Both fall back to the text as it was when the model does not answer.
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict

from . import llm, locale

log = logging.getLogger(__name__)

_TO_SLOVAK = (
    "Prelož správu používateľa do slovenčiny, doslovne a v rovnakej osobe (rozkaz ostane rozkazom: "
    "„Remember that…“ → „Zapamätaj si, že…“, „Zapomeň…“ → „Zabudni…“, „Put … in the calendar“ → "
    "„Zapíš do kalendára …“). Mená, čísla a dátumy nechaj presne tak; časy napíš v 24-hodinovom tvare "
    "(„4 pm“ → „16:00“). Nič nepridávaj a neodpovedaj na ňu. Vypíš iba preklad, bez úvodu.")
# The message's language is named: a word can mean the opposite in Slovak. Slovenian "Zapomni si"
# is "remember", the Czech "Zapomeň" is "forget": unnamed, the model made a memory a deletion.
_SOURCE = " Správa je v jazyku {lang} ({name})."
_FALSE_FRIENDS = {
    "sl": (" Pozor, slovinčina nie je slovenčina: „zapomni si“ = zapamätaj si, „pozabi“ = zabudni, „izbriši“ = "
           "vymaž, „jutri“ = zajtra, „včeraj“ = včera, „kdaj“ = kedy, „vreme“ = počasie, „ura“ = hodina, „naslednji“ "
           "= ďalší."),
}

_FROM_SLOVAK = (
    "Translate the user's text from Slovak to {lang}, literally. Keep names, numbers, dates, times "
    "and [#id] marks exactly as they are. Add nothing and do not answer it; output only the translation.")

_EXCERPT = (
    "You get a message in {lang}, a line with ---, and a Slovak excerpt from the message's translation. Output "
    "the complete part of the original message that the excerpt translates, from its first to its last word, "
    "exactly as written there. Leave out the command around it (remember that, forget, put in the calendar) "
    "and output nothing else.\n"
    "Example: \"Remember that Tom has piano every Tuesday at 4 pm.\n---\nTom má klavír každý utorok o 16:00.\" "
    "→ Tom has piano every Tuesday at 4 pm")

_PREAMBLE_RE = re.compile(r"^(translation|preklad|překlad)\s*:\s*", re.IGNORECASE)

_CACHE: OrderedDict[tuple[str, str, str], str] = OrderedDict()
_CACHE_SIZE = 256


def _default_ask(system: str, user: str) -> str:
    return llm.ask(system, user, max_tokens=400, timeout=30)


def _cached(key: tuple[str, str, str], make) -> str | None:
    """make() once per key; a failure (None) is not kept, so the next turn tries again."""
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    value = make()
    if value is not None:
        _CACHE[key] = value
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return value


def _translate(system: str, text: str, ask) -> str | None:
    try:
        out = (ask or _default_ask)(system, text).strip()
    except Exception as exc:   # Ollama down or slow: the original text still works for the model
        log.warning("translation failed: %s", type(exc).__name__)
        return None
    # "The user's message is … Translating: …": the translation is the last line.
    if "\n" in out and "\n" not in text.strip():
        out = next(line for line in reversed(out.splitlines()) if line.strip()).strip()
    out = _PREAMBLE_RE.sub("", out)
    if out[:1] in "\"„“" and text.strip()[:1] not in "\"„“":
        out = out.strip("\"„“ ")
    # A reply far longer than the text is an answer, not a translation.
    return out if out and len(out) <= 3 * len(text) + 40 else None


def needed(lang: str | None) -> bool:
    return bool(lang) and lang != locale.DEFAULT and lang in locale.LANGS


def routing_text(text: str, lang: str | None, ask=None) -> str:
    """*text* in Slovak for Zizi's checks; *text* itself for Slovak speakers or on failure."""
    text = text or ""
    if not needed(lang) or not text.strip():
        return text
    system = (_TO_SLOVAK + _SOURCE.format(lang=locale.LANGS[lang]["name"], name=locale.LANGS[lang]["english"])
              + _FALSE_FRIENDS.get(lang, ""))
    return _cached(("sk", lang, text), lambda: _translate(system, text, ask)) or text


def in_lang(text_sk: str, lang: str | None, ask=None) -> str:
    """One of the app's Slovak texts in *lang*; unchanged for Slovak or on failure."""
    text_sk = text_sk or ""
    if not needed(lang) or not text_sk.strip():
        return text_sk
    system = _FROM_SLOVAK.format(lang=locale.LANGS[lang]["english"])
    return _cached((lang, "out", text_sk), lambda: _translate(system, text_sk, ask)) or text_sk


def excerpt(original: str, part_sk: str, lang: str | None, ask=None) -> str:
    """The words of *original* that *part_sk* (cut from its Slovak version) stands for: what to
    remember, what to forget, a calendar title, kept in the member's own words. Translated back
    when the model cannot find them; *part_sk* itself for Slovak speakers."""
    if not needed(lang) or not part_sk.strip():
        return part_sk
    system = _EXCERPT.format(lang=locale.LANGS[lang]["english"])
    found = _cached((lang, "excerpt", f"{original}\n---\n{part_sk}"),
                    lambda: _translate(system, f"{original}\n---\n{part_sk}", ask))
    found = (found or "").strip(" \"'„“.")
    if found and found.lower() in (original or "").lower() and len(found) >= len(part_sk) / 2:
        return found
    return in_lang(part_sk, lang, ask)
