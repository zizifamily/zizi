"""Wikipedia first for questions about the world: the asker's own language, then English.
Slovak Wikipedia only for those who speak Slovak with Zizi.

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
from collections.abc import Callable, Iterable, Iterator

from .memory import _DEACCENT

API = "https://{lang}.wikipedia.org/w/api.php"
OFFLINE = "http://127.0.0.1:8771/search"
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
# The same for the other languages the family may speak (their question asked as it was written).
_SKIP_BY_LANG = {lang: frozenset(words.split()) for lang, words in {
    "cs": "a ale anebo co do je jak jaky jaka jake kde kdo kdy kolik na o od po pro proc s se v ve z ze byl byla bylo",
    "de": "der die das ein eine einer und oder ist sind war waren wer was wann wo warum wie welche welcher welches "
          "wieviel wie viele von im in am zu mit fur den dem des es ich du mir sag erklar bitte zizi für erklär",
    "pl": "a albo co czy do dlaczego gdzie i jak jaki jaka jakie jest kiedy kto ile na o od po w we z ze byl byla "
          "bylo to sie powiedz wyjasnij prosze zizi kim czym był była było się wyjaśnij proszę",
    "en": "a an and or the is are was were who what when where why how which much many of in on at to for by it "
          "tell me explain please do does did zizi",
    "es": "el la los las un una y o es son era fue quien que cuando donde por porque como cual cuanto cuantos de "
          "del en a al con para se me dime explica zizi",
    "ro": "a al ale si sau este sunt era cine ce cand unde de ce cum care cat cati din in la cu pe pentru un o "
          "spune explica te rog zizi și când cât câți spune explică",
    "hu": "a az egy es vagy van volt ki mi mikor hol miert hogyan melyik mennyi mondd el kerlek zizi",
    "nl": "de het een en of is zijn was waren wie wat wanneer waar waarom hoe welke welk hoeveel in op aan te "
          "voor met door er ik je me mij vertel uitleggen leg uit alsjeblieft zizi",
    "pt": "o a os as um uma e ou e sao era foi quem que quando onde por porque como qual quais quanto quantos de "
          "em no na nos nas para com se me diga explique explica fala favor zizi",
    "it": "il lo la i gli le un uno una e o ed e sono era erano chi che cosa quando dove perche come quale quali "
          "quanto quanti di del della dei delle in nel nella a al alla con per su mi dimmi spiega spiegami favore "
          "zizi",
    "uk": "і й та або чи це є був була було були хто що коли де чому як який яка яке які якого скільки в у на "
          "з із до від про для по за мені мене розкажи поясни скажи будь ласка зізі zizi",
    "sl": "in ali pa je so sem si smo ste bil bila bilo bili kdo kaj kdaj kje zakaj kako kateri katera katero "
          "koliko v na o od po za z s iz do pri mi me povej razlozi pojasni prosim zizi razloži",
}.items()}
_ASKING = frozenset("kto co kedy kde preco ako kolko aky aka ake akeho akej ktory ktora ktore vysvetli povedz zisti vies".split())
# Messages about the household itself are answered from family memory, never from Wikipedia.
_FAMILY = ("rodin", "nas ", "nasa", "nase", "nasej", "nasho", "moj", "zapamataj", "pamat", "zabudni", "vymaz")
_WORD_RE = re.compile(r"\w+", re.UNICODE)
# "Koľko je 17 krát 23?" is arithmetic: a search for "17 krát 23" found a hockey league and a footballer.
_ARITHMETIC = re.compile(r"\d\s*(?:[-+*/x×÷%]|krat|plus|minus|delen|percent|na druhu|na tretiu)\s*\d?|odmocnin")

_cache: dict[str, tuple[float, list[str]]] = {}


def _plain(text: str) -> str:
    return text.casefold().translate(_DEACCENT)


def search_terms(question: str, lang: str = "sk") -> str:
    skip = _SKIP_BY_LANG.get(lang, _SKIP)
    return " ".join(w for w in _WORD_RE.findall(question) if _plain(w) not in skip)


# Who wrote, painted, invented…; when or in which year: a name or a date the model may misremember.
_FACT_RE = re.compile(r"\b(kto (?:napisal|zlozil|namaloval|vynasiel|objavil|reziroval|nakrutil|postavil|zalozil|"
                      r"spieva|hral|vyhral)|v ktorom roku|ktoreho roku|kedy (?:sa narodil|zomrel|bol|bola|vznikl))")


def unsure_lines(question: str) -> list[str]:
    """When Wikipedia found nothing for a question about an author, a year or the like."""
    if not _FACT_RE.search(_plain(question)):
        return []
    return ["Wikipédia k tejto otázke nič nenašla a tvoja pamäť na mená a roky býva chybná. Odpoveď preto "
            "začni slovami „Nie som si istá – myslím, že …“ a dodaj, že si to v knihe alebo na internete treba overiť."]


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


def _searches(question: str, asked: str | None, lang: str,
              to_english: Callable[[str], str] | None = None) -> Iterator[tuple[str, str]]:
    """(Wikipedia language, search words) in the order to try: the asker's own language with
    their own words, then English. *question* is in Slovak; English words come from
    *to_english* (asked only when the own language found nothing), else the Slovak words."""
    own = asked if asked and lang != "sk" else question
    if lang in ("sk", "en") or not asked:
        lang = lang if lang in ("sk", "en") else "sk"
        yield lang, search_terms(own, lang)
        if lang == "sk":
            yield "en", search_terms(question)
        return
    yield lang, search_terms(asked, lang)
    english = to_english(question) if to_english else None
    yield "en", search_terms(english, "en") if english else search_terms(question)


class _Plan:
    """The searches, worked out once (an English translation is asked for only when needed)."""

    def __init__(self, searches: Iterator[tuple[str, str]]) -> None:
        self._searches, self._done = searches, []

    def __iter__(self) -> Iterator[tuple[str, str]]:
        yield from list(self._done)
        for item in self._searches:
            self._done.append(item)
            yield item


def _offline(plan: list[tuple[str, str]], get: Callable[[str], dict]) -> list[str] | None:
    """Lines from the offline copy; None when the service is not running. *plan* grows as it is read."""
    try:
        for lang, terms in plan:
            if not terms:
                continue
            found = get(f"{OFFLINE}?{urllib.parse.urlencode({'q': terms, 'lang': lang, 'n': ARTICLES})}")
            if found.get("results"):
                return _lines(found["results"])
    except (OSError, ValueError):
        return None
    return []


def lookup(question: str, get: Callable[[str], dict] = _get_json, asked: str | None = None,
           lang: str = "sk", to_english: Callable[[str], str] | None = None) -> list[str]:
    """Context lines with the intros of the best articles, or [] when nothing was found.
    *question* is in Slovak; *asked* is the same question as the member wrote it in *lang*;
    *to_english* translates the Slovak question for English Wikipedia."""
    plan = _Plan(_searches(question, asked, lang, to_english))
    key = repr((lang, asked if asked and lang != "sk" else search_terms(question)))
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    lines = _offline(plan, get)
    if lines is not None:
        _cache[key] = (time.monotonic(), lines)
        return lines
    lines = []
    for lang, terms in plan:
        if not terms:
            continue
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
    _cache[key] = (time.monotonic(), lines)
    return lines
