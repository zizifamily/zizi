"""Whether a message is about the children's school, by its meaning, not by its words.

Words alone mix things up: "hasiace prístroje" holds "troj" (a mark), "odpovedz po anglicky" the
subject English, "priemerná teplota" a grade average, and other languages have their own such
words. The school words are only a first sieve (zizi_core.school, zizi_core.timetable); when one
of them is there, the model reads the message with the one before it and says whether the
family asks about school. Its answer is kept per message, so the same question asks once.
"""

from __future__ import annotations

import logging
from collections import OrderedDict

from . import llm

log = logging.getLogger(__name__)

_SYSTEM = (
    "You sort messages that a family member sends to their home assistant. Decide whether the LAST message asks "
    "about the children's school: marks, homework, tests, messages from teachers or the school, the timetable, "
    "lessons, what to pack for school, school events. Use the earlier message only to understand a short "
    "follow-up (\"And what about Anna?\"). A message about the house, safety, health, the weather, a language to "
    "answer in, or anything else is NOT about school, even if it uses a word that sounds like school. "
    "Answer with one word only: YES or NO.")

_CACHE: OrderedDict[tuple[str, str], bool] = OrderedDict()
_CACHE_SIZE = 256


def _default_ask(system: str, user: str) -> str:
    return llm.ask(system, user, max_tokens=3, timeout=15)


def about_school(message: str, earlier: str = "", ask=None) -> bool | None:
    """True or False as the model reads *message* (any language) after *earlier*; None when it
    does not answer, and the caller keeps to the words."""
    key = (earlier.strip(), message.strip())
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    user = (f"Earlier message: {key[0]}\n" if key[0] else "") + f"Last message: {key[1]}"
    try:
        answer = (ask or _default_ask)(_SYSTEM, user).strip().upper()
    except Exception as exc:   # Ollama down or slow
        log.warning("school check failed: %s", type(exc).__name__)
        return None
    if answer.startswith(("YES", "ÁNO", "ANO")):
        verdict = True
    elif answer.startswith(("NO", "NIE")):
        verdict = False
    else:
        return None
    _CACHE[key] = verdict
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return verdict
