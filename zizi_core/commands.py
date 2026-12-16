"""Deterministic recognition of explicit memory commands ("Zapamätaj si, že ...").

Small local models often answer "zapamätám si" without calling a tool. An explicit
command is therefore executed by the application itself; the model only confirms.
"""

from __future__ import annotations

import re

_DEACCENT = str.maketrans("áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ", "aacdeillnoorstuyzAACDEILLNOORSTUYZ")

# Matched against the de-accented lowercase text (same length as the original, so the
# span maps back onto the original with its diacritics intact).
_REMEMBER_RE = re.compile(
    r"^\s*(?:ahoj\s+)?(?:zizi\b[\s,!:]*)?(?:prosim\b[\s,]*)?"
    r"(?:zapamataj|uloz|zapis|pamataj)\s+si\b[\s,:\-]*(?:ze\s+)?(?P<fact>.+?)\s*$",
    re.DOTALL,
)
_PRIVATE_RE = re.compile(r"^(?:sukromne|len pre mna)\b[\s,:\-]*(?:ze\s+)?")
_FORGET_RE = re.compile(
    r"^\s*(?:ahoj\s+)?(?:zizi\b[\s,!:]*)?(?:prosim\b[\s,]*)?"
    r"(?:vymaz|zmaz|zabudni|odstran)\b\s*(?:z\s+(?:pamate|pamati)\b\s*)?(?:(?:ten\s+)?fakt\s+)?(?:o\s+)?"
    r"(?P<what>.+?)\s*$",
    re.DOTALL,
)


def parse_forget_command(message: str) -> str | None:
    """What the user wants deleted ("Vymaž z pamäti fakt o psovi" -> "psovi"), else None."""
    plain = (message or "").translate(_DEACCENT).lower()
    match = _FORGET_RE.match(plain)
    if not match or len(match.group("what")) < 3:
        return None
    return message[match.start("what"):match.end("what")].strip(" .!?")


def parse_remember_command(message: str) -> tuple[str, str] | None:
    """(fact_text, scope) for an explicit remember command, else None."""
    plain = (message or "").translate(_DEACCENT).lower()
    match = _REMEMBER_RE.match(plain)
    if not match:
        return None
    start = match.start("fact")
    scope = "shared"
    private = _PRIVATE_RE.match(plain[start:])
    if private:
        scope, start = "private", start + private.end()
    fact = message[start:match.end("fact")].strip()
    if len(fact) < 3:
        return None
    fact = fact[0].upper() + fact[1:]
    if fact[-1] not in ".!?":
        fact += "."
    return fact, scope


# "Zapamätaj si.", "Výborné, zapamätaj si to.", "Zapíš to, vždy to urob": a request to remember
# what was just talked about, with nothing of its own to remember.
_REMEMBER_VERB_RE = re.compile(r"\b(?:zapamataj|zapamatat|uloz|ulozit|zapis|zapisi|zapisat|pamataj|poznac)\w*")
_FILLER = {"si", "to", "toto", "tie", "ich", "ho", "ju", "vzdy", "urob", "rob", "robi", "tak", "teda", "a", "aj",
           "prosim", "zizi", "vyborne", "vyborny", "super", "dobre", "ok", "okej", "jasne", "presne", "uz", "mi",
           "nam", "to", "tam", "do", "pamate", "pamati", "pravidlo", "ako", "odteraz", "navzdy"}


def is_bare_remember(message: str) -> bool:
    plain = (message or "").translate(_DEACCENT).lower()
    if not _REMEMBER_VERB_RE.search(plain) or "kalendar" in plain:
        return False
    rest = [w for w in re.findall(r"\w+", _REMEMBER_VERB_RE.sub(" ", plain)) if w not in _FILLER]
    return not rest


# A reply announcing a change to memory ("Uložím ti to", "Opravila som to"): true only if a
# write really happened in the same turn, which the plugin checks.
_CLAIM_RE = re.compile(
    r"\b(?:ulozim|ulozila|ulozil|zapamatam|zapamatala|zapisem|zapisala|zapisal|doplnim do pamat\w*|"
    r"opravim|opravila|upravim v pamat\w*|upravila|zmazem|zmazala|vymazem|vymazala|"
    r"oprava bola vykonana|mam (?:to|ich|ho|ju) ulozen\w*)\b")


# "Ak chceš, …", "Keď mi to povieš, …", "Môžeš ma to naučiť … a zapíšem si to": an offer.
_OFFER_RE = re.compile(r"^\W*(?:ak|ked|kedze by|pokial|mozes|mozete|staci|chces|chcete)\b|\bak (?:chces|chcete|mi)\b")


def claims_memory_change(reply: str) -> bool:
    """Questions and offers ("Chceš, aby som to uložila?", "Ak chceš, zapíšem si to") offer a
    change, they do not claim one."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", reply.lower().translate(_DEACCENT))
    return any(_CLAIM_RE.search(s) for s in sentences
               if s.strip() and not s.rstrip().endswith("?") and not _OFFER_RE.search(s))
