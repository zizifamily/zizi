"""How Zizi herself is used, for questions about Zizi ("ako dám Zizi Janke na telefón?").

The model knows nothing about this app and invents app stores, Apple IDs and ports. When a
question is about Zizi, the sections it touches go into the context, with this Zizi's real
address; the same text as the guide on zizifamily.com/navod, kept short.
"""

from __future__ import annotations

import re
from pathlib import Path

from .identity import Identity
from .memory import _DEACCENT
from .paths import DATA

GUIDE = "https://zizifamily.com/navod"
DOMAIN = DATA / "tls" / "domain"

# (words that pick the section, the section)
SECTIONS: list[tuple[tuple[str, ...], str]] = [
    (("telefon", "mobil", "zariaden", "sparov", "parov", "nainstal", "instal", "stiahn", "pridat", "iphone", "android",
      "tablet", "pocitac", "notebook", "plochu", "odkaz", "link", "adres", "prihlas", "appk", "aplikac", "webov"),
     "Nové zariadenie (telefón, tablet, počítač): Zizi je webová aplikácia, nie je v App Store ani Google Play a "
     "nepotrebuje Apple ID ani účet. Postup pre rodiča: 1) V Zizi otvor Nastavenia → Zariadenia → „Pridať zariadenie“, "
     "vyber, pre koho je, a dostaneš krátky kód (platí pár minút a iba raz). 2) Na novom telefóne otvor v prehliadači "
     "(Safari na iPhone, Chrome na Androide) adresu Zizi{address} a zadaj kód. Adresa je aj navrchu Nastavení, dá sa skopírovať alebo poslať. 3) Telefón ostane spárovaný natrvalo; "
     "na iPhone cez Zdieľať → Pridať na plochu, na Androide cez menu ⋮ → Pridať na plochu bude Zizi ako appka. "
     "Spoločné zariadenie (reproduktor v izbe) označ pri párovaní ako spoločné, uvidí len zdieľané veci. "
     "Kód vytvára iba rodič."),
    (("zapamat", "pamat", "zabudn", "vymaz", "zmaz", "ulozis", "ulozit"),
     "Rodinná pamäť: „Zapamätaj si, že …“ uloží fakt pre celú rodinu; „Zapamätaj si len pre mňa, že …“ súkromne; "
     "„Zapamätaj si to.“ po rozhovore uloží, čo sa dohodlo; „Zabudni fakt o …“ ho zmaže."),
    (("kalendar", "udalost", "prazdnin", "sviatk"),
     "Kalendár: „Zapíš do kalendára 14.1. o 18:00 rodičovské združenie“, alebo „Zapíš to do kalendára“ o udalosti z "
     "rozhovoru. Prázdniny a sviatky doplní Zizi sama (Nastavenia → Prázdniny a sviatky)."),
    (("trener", "naucit", "nauc", "lekci", "uzaver"),
     "Tréner: rodič učí Zizi veci o dome (uzáver vody, kotol, recepty). V Tréneri lekcia „Prejdime dom“ alebo "
     "tlačidlo +; v chate stačí poslať fotku a napísať „toto je …“, Zizi pripraví lekciu a uloží ju po „áno“."),
    (("nastaven", "nastavit", "settings"),
     "Nastavenia (len pre rodičov): Rodina, Zariadenia, EduPage, Prístup zvonku, Prázdniny a sviatky, Záloha, "
     "Kúrenie cez Home Assistant, Domov (obec pre počasie), Oznámenia, Hlasové ovládanie, Deti a internet, "
     "Znalosti, Vlastný Claude, Systém (verzia a aktualizácie)."),
    (("home assistant", "termostat", "kuren"),
     "Kúrenie cez Home Assistant: Nastavenia → Kúrenie cez Home Assistant, adresa a dlhodobý prístupový token "
     "(v Home Assistante: profil → Zabezpečenie), „Nájsť termostaty“, zaškrtnúť a pomenovať izby. Meniť kúrenie môžu "
     "len rodičia: „nastav obývačku na 21 stupňov“."),
    (("claude", "anthropic", "upravit", "uprav", "funkci", "naprogram", "zmenit zizi"),
     "Vlastné úpravy: s vlastným predplatným Claude. Na Macu nainštalovať Claude Code a prihlásiť sa, v Nastaveniach → "
     "Vlastný Claude zapnúť; potom v aplikácii Claude napísať, čo zmeniť. Hotovú zmenu rodič v Nastaveniach použije "
     "(najprv sa otestuje) alebo odloží, a môže ju zdieľať s komunitou."),
    (("zaloh", "backup"), "Záloha: Nastavenia → Záloha, priečinok na externom disku; každú noc sa tam uloží celá rodinná pamäť."),
    (("aktualiz", "nova verzi", "update"), "Aktualizácie: Nastavenia → Systém ukáže novú verziu; tlačidlo Aktualizovať ju najprv otestuje."),
    (("hlas", "mikrofon", "rozhovor"),
     "Hlas: tlačidlo s vlnkami vedľa poľa na písanie spustí hlasový rozhovor; rodič ho členovi zapína v Nastaveniach → "
     "Rodina. Mikrofón prehliadač povolí len cez zabezpečenú adresu (https)."),
    (("mimo domu", "zvonku", "vonku", "na cestach", "mobilnych dat"),
     "Mimo domu: Nastavenia → Prístup zvonku; spojenie je šifrované až po Mac."),
    (("dieta", "deti", "internet", "obmedz"),
     "Deti: rodičia v Nastaveniach → Deti a internet určia, od akého veku smú deti vyhľadávať a otvárať stránky; "
     "rodičovské funkcie deti nemajú."),
]
_ABOUT_ZIZI = re.compile(r"\b(zizi\w*|teba|tebe|tebou|appk\w*|aplikaci\w*|nastaveni\w*|webov\w* app\w*)\b")


def _plain(text: str) -> str:
    return (text or "").lower().translate(_DEACCENT)


def is_question(plain: str) -> bool:
    """A question about using Zizi herself (lower-cased, no diacritics)."""
    return bool(_ABOUT_ZIZI.search(plain)) and any(w in plain for words, _ in SECTIONS for w in words)


def address() -> str | None:
    try:
        name = DOMAIN.read_text().strip()
    except OSError:
        return None
    return f"https://{name}" if name else None


_FOLLOW_UP_WORDS = 12


def lines(text: str, who: Identity | None = None, earlier: list[str] | None = None) -> list[str]:
    """`earlier`: the speaker's previous messages in this chat, newest last. A short follow-up
    ("Skús ešte raz?", "A aký odkaz?") right after a question about Zizi keeps the guide."""
    plain = _plain(text)
    if not is_question(plain):
        before = next((_plain(m) for m in (earlier or [])[-2:][::-1] if is_question(_plain(m))), None)
        if before is None or len(plain.split()) > _FOLLOW_UP_WORDS:
            return []
        plain = f"{before} {plain}"
    found = address()
    picked = [section.replace("{address}", f" ({found})" if found else "")
              for words, section in SECTIONS if any(w in plain for w in words)]
    head = ("Návod na Zizi (otázka je o tejto aplikácii; odpovedaj IBA podľa týchto riadkov, nič si nedomýšľaj "
            f"– žiadne obchody s aplikáciami, účty, porty, príkazy v termináli, hermes ani profily; "
            f"všetko sa robí v appke Zizi; podrobnosti sú na {GUIDE}):")
    if who is not None and who.role != "parent":
        picked.append("Hovorí dieťa: nastavenia a nové zariadenia robí rodič, nech ho poprosí.")
    return [head, *picked[:4]]
