"""The website's languages: which file serves which address, and the language switcher on every page.

    .venv/bin/python service/site_languages.py     # rewrite the switchers and hreflang links in site/

Each language has a main page, a guide and a privacy page. The switcher and the hreflang
links are generated from this table, so adding a language is one line here (and its files).
"""

from __future__ import annotations

import re
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
ORIGIN = "https://zizifamily.com"

# language: (label, (address, file) of the main page, the guide, the privacy page)
LANGUAGES = {
    "sk": ("SK", ("/sk", "index.html"), ("/navod", "navod.html"), ("/sukromie", "sukromie.html")),
    "cs": ("CZ", ("/cs", "cs.html"), ("/cs/navod", "cs-navod.html"), ("/cs/soukromi", "cs-soukromi.html")),
    "en": ("EN", ("/", "en.html"), ("/en/guide", "en-guide.html"), ("/en/privacy", "en-privacy.html")),
    "de": ("DE", ("/de", "de.html"), ("/de/anleitung", "de-anleitung.html"), ("/de/datenschutz", "de-datenschutz.html")),
    "pl": ("PL", ("/pl", "pl.html"), ("/pl/poradnik", "pl-poradnik.html"), ("/pl/prywatnosc", "pl-prywatnosc.html")),
    "hu": ("HU", ("/hu", "hu.html"), ("/hu/utmutato", "hu-utmutato.html"), ("/hu/adatvedelem", "hu-adatvedelem.html")),
    "ro": ("RO", ("/ro", "ro.html"), ("/ro/ghid", "ro-ghid.html"), ("/ro/confidentialitate", "ro-confidentialitate.html")),
    "es": ("ES", ("/es", "es.html"), ("/es/guia", "es-guia.html"), ("/es/privacidad", "es-privacidad.html")),
    "nl": ("NL", ("/nl", "nl.html"), ("/nl/handleiding", "nl-handleiding.html"), ("/nl/privacy", "nl-privacy.html")),
    "pt": ("PT", ("/pt", "pt.html"), ("/pt/guia", "pt-guia.html"), ("/pt/privacidade", "pt-privacidade.html")),
    "it": ("IT", ("/it", "it.html"), ("/it/guida", "it-guida.html"), ("/it/privacy", "it-privacy.html")),
    # the label is the country, as CZ for Czech: "UK" would read as the United Kingdom
    "uk": ("UA",("/uk", "uk.html"), ("/uk/posibnyk", "uk-posibnyk.html"),
           ("/uk/konfidentsiinist", "uk-konfidentsiinist.html")),
    "sl": ("SI", ("/sl", "sl.html"), ("/sl/vodic", "sl-vodic.html"), ("/sl/zasebnost", "sl-zasebnost.html")),
}
KINDS = ("main", "guide", "privacy")
# Older addresses that still work: English was at /en before it became the default at /.
ALIASES = {"/en": "en.html"}

_ALTERNATES_RE = re.compile(r'(?:<link rel="alternate" hreflang="[^"]+" href="[^"]+">\n)+')
_SWITCH_RE = re.compile(r'<(span|details) class="langs">.*?</\1>', re.S)
_NAV_RE = re.compile(r'(<header>.*?)<nav>.*?</nav>(</header>)', re.S)
_LANGS_CSS_RE = re.compile(r"  \.langs \{.*?\n  @media \(max-width: 900px\) \{ \.langs \{[^\n]*\n"
                           r"(?:  nav\.links a \{ white-space[^\n]*\n(?:  @media \(max-width: 1\d{3}px\)[^\n]*\n)*)?", re.S)
LANGS_CSS = """  .langs { position: relative; font-size: 14px; color: var(--muted); }
  details.langs { background: none; border: 0; border-radius: 0; padding: 0; margin: 0; }
  .langs summary { list-style: none; cursor: pointer; padding: 4px 10px; border: 1px solid var(--line); border-radius: 999px; white-space: nowrap; }
  .langs summary::-webkit-details-marker { display: none; }
  .langs > div { position: absolute; right: 0; top: calc(100% + 6px); background: var(--paper); border: 1px solid var(--line);
    border-radius: 12px; padding: 8px; display: grid; grid-template-columns: repeat(2, auto); gap: 4px 14px; z-index: 20;
    box-shadow: 0 12px 30px -18px rgba(58, 42, 34, .4); }
  .langs a, .langs b { text-decoration: none; padding: 2px 4px; white-space: nowrap; }
  .langs b { color: var(--ink); }
  .langs a:hover { color: var(--ink); }
  /* the header stays one line in every language: links that do not fit wrap to a hidden second line */
  nav.links { flex-wrap: wrap; justify-content: flex-end; min-width: 0; height: 1.5em; line-height: 1.5em; overflow: hidden; }
  header.top .brand, header.top .langs, header.top .btn { flex-shrink: 0; }
  header.top .btn { white-space: nowrap; }
  @media (max-width: 900px) { .langs { margin-left: auto; } }
  nav.links a { white-space: nowrap; }
  @media (max-width: 1320px) { nav.links a[href="#claude"], nav.links a[href="#komunita"] { display: none; } }
  @media (max-width: 1120px) { nav.links a[href="#architektura"], nav.links a[href="#otazky"] { display: none; } }
"""
NAMES = {"sk": "Slovenčina", "cs": "Čeština", "en": "English", "de": "Deutsch", "pl": "Polski", "hu": "Magyar",
         "ro": "Română", "es": "Español",
         "nl": "Nederlands", "pt": "Português (Brasil)", "it": "Italiano",
         "uk": "Українська", "sl": "Slovenščina"}
# One page per country Zizi knows, in the country's language: its school systems, emergency numbers,
# warnings, holidays and medicine leaflets. country: (language, address, file)
COUNTRY_PAGES = {
    "SK": ("sk", "/sk/slovensko", "country-sk.html"), "CZ": ("cs", "/cs/cesko", "country-cz.html"),
    "DE": ("de", "/de/deutschland", "country-de.html"), "AT": ("de", "/de/oesterreich", "country-at.html"),
    "PL": ("pl", "/pl/polska", "country-pl.html"), "HU": ("hu", "/hu/magyarorszag", "country-hu.html"),
    "RO": ("ro", "/ro/romania", "country-ro.html"), "ES": ("es", "/es/espana", "country-es.html"),
    "NL": ("nl", "/nl/nederland", "country-nl.html"), "IT": ("it", "/it/italia", "country-it.html"),
    "BR": ("pt", "/pt/brasil", "country-br.html"), "UA": ("uk", "/uk/ukraina", "country-ua.html"),
    "SI": ("sl", "/sl/slovenija", "country-si.html"),
}


def pages() -> dict[str, str]:
    """Address → file, for the web server."""
    found = {}
    for _, *entries in LANGUAGES.values():
        for address, file in entries:
            found[address] = "/" + file
            if address != "/":
                found[address + "/"] = "/" + file
    for _, address, file in COUNTRY_PAGES.values():
        found[address] = found[address + "/"] = "/" + file
    for address, file in ALIASES.items():
        found[address] = found[address + "/"] = "/" + file
    return found


def alternates(kind: int) -> str:
    lines = [f'<link rel="alternate" hreflang="{lang}" href="{ORIGIN}{entry[kind + 1][0]}">\n'
             for lang, entry in LANGUAGES.items()]
    return "".join(lines) + f'<link rel="alternate" hreflang="x-default" href="{ORIGIN}{LANGUAGES["en"][kind + 1][0]}">\n'


def switcher(lang: str, kind: int) -> str:
    """The main pages: a small menu (twelve languages do not fit in the header next to the links)."""
    items = " ".join(f"<b>{NAMES[code]}</b>" if code == lang else
                     f'<a href="{entry[kind + 1][0]}" lang="{code}" hreflang="{code}">{NAMES[code]}</a>'
                     for code, entry in LANGUAGES.items())
    return f'<details class="langs"><summary>🌐 {LANGUAGES[lang][0]}</summary><div>{items}</div></details>'


def nav(lang: str, kind: int) -> str:
    """The guide and privacy pages: the language codes in a row."""
    return "<nav>" + " ".join(f'<a href="{entry[kind + 1][0]}" hreflang="{code}"'
                              + (' aria-current="page"' if code == lang else "") + f">{entry[0]}</a>"
                              for code, entry in LANGUAGES.items()) + "</nav>"


def rewrite(site: Path = SITE) -> list[str]:
    done = []
    for lang, (_, *entries) in LANGUAGES.items():
        for kind, (_, file) in enumerate(entries):
            path = site / file
            if not path.exists():
                continue
            text = path.read_text()
            text = _ALTERNATES_RE.sub(lambda _: alternates(kind), text, count=1)
            if kind == 0:
                text = _SWITCH_RE.sub(lambda _: switcher(lang, kind), text, count=1)
                text = _LANGS_CSS_RE.sub(lambda _: LANGS_CSS, text, count=1)
            else:
                text = _NAV_RE.sub(lambda m: m.group(1) + nav(lang, kind) + m.group(2), text, count=1)
            path.write_text(text)
            done.append(file)
    return done


if __name__ == "__main__":
    print(", ".join(rewrite()))
