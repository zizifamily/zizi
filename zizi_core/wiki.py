"""Wikipedia first for questions about the world: Slovak Wikipedia, English when it has nothing.

The offline copy on this Mac (zizi_wiki, Kiwix files) answers first; the online API is the
fallback only while that service is not running.

For a question that is not about the family or the weather, the intros of the best
matching articles go into the turn context, so the model answers from a source and
names it instead of answering from memory.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable

from .memory import _DEACCENT

API = "https://{lang}.wikipedia.org/w/api.php"
OFFLINE = "http://127.0.0.1:8771/search"
LANGS = ("sk", "en")
ARTICLES = 2
SENTENCES = 6
TIMEOUT = 4
CACHE_SECONDS = 24 * 3600
USER_AGENT = "Zizi/0.1 (private family assistant)"

# Question words and fillers: searching for them finds articles about the words, not the topic.
_SKIP = frozenset("""
    a aj ako aky aka ake akeho akej akom ale alebo bol bola bolo boli by co ci do este i je ja ju k kde kedy kto
    ktory ktora ktore ktoreho kolko ma mam mas me mi mne moj na nad nas nie o od po pod pre preco pri s sa si so
    su ta tak tam ten to tu ty u uz v vo z za ze zo vies povedz vysvetli prosim zizi zisti chcem vediet
    mozes mohla dakujem
""".split())
_ASKING = frozenset("kto co kedy kde preco ako kolko aky aka ake akeho akej ktory ktora ktore vysvetli povedz zisti vies".split())
# Messages about the household itself are answered from family memory, never from Wikipedia.
_FAMILY = ("rodin", "nas ", "nasa", "nase", "nasej", "nasho", "moj", "zapamataj", "pamat", "zabudni", "vymaz")
_WORD_RE = re.compile(r"\w+", re.UNICODE)
# "Koľko je 17 krát 23?" is arithmetic: a search for "17 krát 23" found a hockey league and a footballer.
_ARITHMETIC = re.compile(r"\d\s*(?:[-+*/x×÷%]|krat|plus|minus|delen|percent|na druhu|na tretiu)\s*\d?|odmocnin")

_cache: dict[str, tuple[float, list[str]]] = {}


def _plain(text: str) -> str:
    return text.casefold().translate(_DEACCENT)


def search_terms(question: str) -> str:
    return " ".join(w for w in _WORD_RE.findall(question) if _plain(w) not in _SKIP)


def is_world_question(text: str, family_names: Iterable[str]) -> bool:
    """A question about the world, not about the family ("Kto bol Štefánik?" yes, "Kedy má Ema …" no)."""
    plain = f" {_plain(text)} "
    words = _WORD_RE.findall(plain)
    if not words or not ("?" in text or words[0] in _ASKING):
        return False
    if any(marker in plain for marker in _FAMILY) or _ARITHMETIC.search(plain):
        return False
    names = {_plain(n)[:4] for n in family_names if n}
    if any(w[:4] in names for w in words if len(w) >= 4):
        return False
    return len(search_terms(text).split()) >= 1


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def _lines(articles: list[dict]) -> list[str]:
    return (["Wikipédia k otázke (použi, iba ak sa jej týka; uveď, že je to z Wikipédie):"]
            + [f"- {a['title']}: {' '.join(a['text'].split())} ({a['url']})" for a in articles])


def _offline(terms: str, get: Callable[[str], dict]) -> list[str] | None:
    """Lines from the offline copy; None when the service is not running."""
    try:
        for lang in LANGS:
            found = get(f"{OFFLINE}?{urllib.parse.urlencode({'q': terms, 'lang': lang, 'n': ARTICLES})}")
            if found.get("results"):
                return _lines(found["results"])
    except (OSError, ValueError):
        return None
    return []


def lookup(question: str, get: Callable[[str], dict] = _get_json) -> list[str]:
    """Context lines with the intros of the best articles, or [] when nothing was found."""
    terms = search_terms(question)
    cached = _cache.get(terms)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    lines = _offline(terms, get)
    if lines is not None:
        _cache[terms] = (time.monotonic(), lines)
        return lines
    lines = []
    for lang in LANGS:
        query = urllib.parse.urlencode({
            "action": "query", "generator": "search", "gsrsearch": terms, "gsrlimit": ARTICLES,
            "prop": "extracts|info", "exintro": 1, "explaintext": 1, "exsentences": SENTENCES,
            "inprop": "url", "format": "json", "formatversion": 2})
        try:
            pages = (get(f"{API.format(lang=lang)}?{query}").get("query") or {}).get("pages") or []
        except (OSError, ValueError):
            return []
        pages = [p for p in sorted(pages, key=lambda p: p.get("index", 0)) if p.get("extract")]
        if pages:
            lines = _lines([{"title": p["title"], "text": p["extract"], "url": p["fullurl"]} for p in pages])
            break
    _cache[terms] = (time.monotonic(), lines)
    return lines
