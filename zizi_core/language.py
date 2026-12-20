"""A Slovak reply stays Slovak: Czech and English words the model slips in are put right.

The main model sometimes writes "což" for "čo" or glues an English word into a sentence
("V obývačke jecurrently 18,5 °C"). The usual ones are replaced from a fixed list; a sentence
still holding a Czech-only letter (ř, ů, ě in a lower-case word, so not a Czech teacher's name)
is rewritten by the model, sentence by sentence, and the rewrite is used only when it is plainly
the same sentence in Slovak. Every fix is logged, so it can be seen how often it happens.
"""

from __future__ import annotations

import logging
import re

from . import llm

log = logging.getLogger(__name__)

# English words the model glues into Slovak, and what it meant.
_ENGLISH = {"currently": "práve", "actually": "vlastne", "however": "však", "basically": "v podstate",
            "probably": "pravdepodobne", "usually": "zvyčajne", "especially": "najmä", "already": "už",
            "really": "naozaj", "therefore": "preto", "approximately": "približne", "unfortunately": "žiaľ"}
_ENGLISH_RE = re.compile(r"(\w*?)(" + "|".join(_ENGLISH) + r")\b", re.I)
# Czech words that are not Slovak (not "také" or "jak": those are Slovak too).
_CZECH = {"což": "čo", "protože": "pretože", "ještě": "ešte", "když": "keď", "již": "už", "teď": "teraz",
          "něco": "niečo", "někdo": "niekto", "nějaký": "nejaký", "nějaká": "nejaká", "nějaké": "nejaké",
          "všechno": "všetko", "všechny": "všetky", "jsem": "som", "jsme": "sme", "jsou": "sú", "není": "nie je",
          "děkuji": "ďakujem", "příliš": "príliš", "tady": "tu", "taky": "tiež", "proto": "preto",
          "hodně": "veľa", "pouze": "iba", "dnešní": "dnešný",
          "zítra": "zajtra", "týden": "týždeň", "měsíc": "mesiac", "děti": "deti", "dítě": "dieťa"}
_CZECH_RE = re.compile(r"\b(" + "|".join(sorted(_CZECH, key=len, reverse=True)) + r")\b", re.I)
# "záchrannéj": Slovak has -ej, never -éj.
_EJ_RE = re.compile(r"(?<=\w)éj\b")
_CZECH_LETTER_RE = re.compile(r"\b[a-záäčďéíĺľňóôŕšťúýž]*[řůě]\w*")
_SENTENCE_RE = re.compile(r"[^.!?\n]*[řůě][^.!?\n]*[.!?]?")
_REWRITE = ("Prepíš vetu používateľa do spisovnej slovenčiny: nahraď iba české alebo iné neslovenské slová "
            "slovenskými, všetko ostatné (mená, čísla, poradie, význam) nechaj presne tak. Vypíš iba vetu.")


def _same_case(word: str, replacement: str) -> str:
    return replacement[:1].upper() + replacement[1:] if word[:1].isupper() else replacement


_SLOVAK_LETTER_RE = re.compile(r"[äčďľňôŕšťž]", re.I)


def _english(match: re.Match) -> str:
    before, word = match.group(1), match.group(2)
    sentence = re.split(r"[.!?\n]", match.string[:match.start()])[-1] + re.split(r"[.!?\n]", match.string[match.end():])[0]
    if not before and not _SLOVAK_LETTER_RE.search(sentence):   # an English sentence (a translation) stays
        return match.group(0)
    replacement = _same_case(word, _ENGLISH[word.lower()])
    # "jecurrently": the Slovak word it was glued to stays, with a space.
    return f"{before} {replacement}" if before else replacement


def fix(text: str, ask=None) -> str | None:
    """*text* with its non-Slovak words put right, or None when there was nothing to fix."""
    czech_words = _CZECH_LETTER_RE.findall(text) + _CZECH_RE.findall(text)
    if len(czech_words) > 3 and len(czech_words) > len(text.split()) / 10:   # Czech on purpose (a translation)
        return None
    fixed = _ENGLISH_RE.sub(_english, text)
    fixed = _CZECH_RE.sub(lambda m: _same_case(m.group(1), _CZECH[m.group(1).lower()]), fixed)
    fixed = _EJ_RE.sub("ej", fixed)
    if _CZECH_LETTER_RE.search(fixed):
        fixed = _SENTENCE_RE.sub(lambda m: _rewritten(m.group(0), ask), fixed)
    if fixed == text:
        return None
    log.info("language: non-Slovak words fixed in a reply")
    return fixed


def _rewritten(sentence: str, ask=None) -> str:
    if not _CZECH_LETTER_RE.search(sentence):   # only a name with ř (Dvořák): left alone
        return sentence
    try:
        out = (ask or (lambda s, u: llm.ask(s, u, max_tokens=200, timeout=15, model=llm.side_model())))(
            _REWRITE, sentence.strip()).strip()
    except Exception as exc:   # Ollama busy: a Czech word is better than no answer
        log.warning("language: rewrite failed: %s", type(exc).__name__)
        return sentence
    lead = sentence[:len(sentence) - len(sentence.lstrip())]
    numbers = re.findall(r"\d+", sentence)
    if (not out or _CZECH_LETTER_RE.search(out) or not 0.7 <= len(out) / max(len(sentence.strip()), 1) <= 1.3
            or re.findall(r"\d+", out) != numbers or "\n" in out):
        return sentence
    return lead + out
