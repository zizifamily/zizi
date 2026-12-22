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
     "Nastavenia (len pre rodičov): Rodina, Zariadenia, školský systém (podľa krajiny), Prístup zvonku, Prázdniny a sviatky, Záloha, "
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
    # Only the systems' names and "school system": "Zizi, aké úlohy má Evka?" is a school question, not about Zizi.
    (("skolsk system", "skolsky system", "pripojit skol", "pripojim skol", "edupage", "bakalar", "librus", "kreta",
      "webuntis", "magister", "somtoday", "parro", "classeviva", "argo did", "didup", "ipasen", " roble", "raices",
      "adservio", "nz.ua", "нові знання", "нових знан", "novi znannia", "nzua", "lopolis", "lo.polis",
      "easistent", "solski sistem", "povezati sol", "povezem sol"),
     "Školský systém: v Nastaveniach má každý systém vlastnú časť nazvanú jeho menom (napríklad „Magister (Nederland)“); krajina sa nikde nevyberá, rodič rozbalí tú časť a zadá svoje prihlásenie (pri "
     "niektorých raz pre každé dieťa). Podľa krajiny: Slovensko EduPage, Česko Bakaláři, Poľsko Librus, Maďarsko "
     "KRÉTA, Nemecko a Rakúsko WebUntis, Holandsko Magister, Somtoday a Parro, Taliansko ClasseViva a Argo DidUP, "
     "Španielsko iPasen (Andalúzia) a Roble (Madrid), Rumunsko Adservio, Ukrajina Нові знання (NZ.UA; meno a "
     "heslo od triedneho učiteľa, nie cez Diia; štátna Мрія a Єдина школа zatiaľ nie), Slovinsko eAsistent (rodičovské meno a heslo z easistent.com; úlohy, ohlásené písomky, zmeny rozvrhu, známky – celé len s eAsistent Plus, inak posledné – a absencie) a LoPolis PRO (rodičovské meno a heslo z lopolispro.si; zatiaľ ohlásené písomky a absencie); účet s dvojfázovým prihlásením ani v jednom nejde; Brazília zatiaľ žiadny. Systémy označené "
     "beta sú nové. Niektoré pri prvom prihlásení pošlú kód SMS alebo e-mailom, rodič ho zadá do Zizi. Zizi zo "
     "školy iba číta (známky, úlohy, správy, rozvrh), nič neodosiela ani neoznačuje ako prečítané; známky počíta "
     "podľa stupnice danej krajiny. Synchronizuje sa sama, tlačidlo Synchronizovať teraz ju spustí hneď."),
    # Not "prelož" or "jazyk" alone: translating is not a question about Zizi.
    (("zmenit jazyk", "zmenim jazyk", "nastavit jazyk", "jazyk rodiny", "ake jazyky", "akych jazykoch",
      "akymi jazykmi", "inom jazyku", "zmenit krajinu", "zmenim krajinu", "nastavit krajinu", "ina krajina",
      "inej krajine", "do zahranicia", "presahujeme", "stahujeme sa", "spremeniti jezik", "kateri jeziki"),
     "Jazyk a krajina: Zizi hovorí po slovensky, česky, poľsky, maďarsky, nemecky, anglicky, rumunsky, španielsky, "
     "holandsky, portugalsky (Brazília), taliansky, ukrajinsky a slovinsky. Jazyk celej rodiny aj každého člena zvlášť "
     "nastaví rodič v Nastaveniach → Rodina (Jazyk rodiny, Jazyk – meno); hlas pre nový jazyk sa stiahne sám. Krajina sa nastavuje "
     "v Nastaveniach → Prázdniny a sviatky; podľa nej Zizi pozná sviatky, prázdniny, tiesňové čísla, pomoc pri "
     "otrave, výstrahy na mobil a oficiálne príbalové letáky liekov danej krajiny."),
    (("odtlac", "kontrola hlasu", "kontrolu hlasu", "rozpozna", "spozna", "kto hovori", "moj hlas", "detsky hlas"),
     "Kontrola hlasu rodiča: Nastavenia → Hlasové ovládanie → Kontrola hlasu rodiča. Rodič na svojom telefóne "
     "ťukne na Nahrať odtlačok a prečíta päť krátkych viet (ak treba, najprv Stiahnuť model, 26 MB). Keď potom do "
     "jeho telefónu hovorí niekto iný, Zizi odpovie ako najprísnejšie nastavenému dieťaťu: nič súkromné, nič "
     "nezapíše a nezmení. Platí to aj pri diktovaní, písané správy sa nekontrolujú. Veľmi krátke vety (napríklad "
     "„Áno.“) sa overiť nedajú, treba povedať celú vetu alebo napísať. Nahrávky sa hneď zahodia, odtlačok ostáva "
     "len na tomto Macu a dá sa kedykoľvek zmazať (Zmazať odtlačok). Posledné kontroly sú vidieť v tej istej časti."),
    (("zaloh", "backup"), "Záloha: Nastavenia → Záloha, priečinok na externom disku; každú noc sa tam uloží celá rodinná pamäť."),
    (("aktualiz", "nova verzi", "update"), "Aktualizácie: Nastavenia → Systém ukáže novú verziu; tlačidlo Aktualizovať ju najprv otestuje."),
    (("hlas", "mikrofon", "rozhovor"),
     "Hlas: tlačidlo s vlnkami vedľa poľa na písanie spustí hlasový rozhovor; rodič ho členovi zapína v Nastaveniach → "
     "Rodina. Mikrofón prehliadač povolí len cez zabezpečenú adresu (https). O povolenie mikrofónu sa "
     "telefón pýta najviac raz pri otvorení Zizi; v Safari na iPhone sa dá povoliť natrvalo cez aA → Nastavenia "
     "webovej stránky → Mikrofón → Povoliť. Aby dieťa na rodičovom telefóne "
     "nedostalo rodičovské práva, rodič si môže zapnúť kontrolu hlasu (Nastavenia → Hlasové ovládanie)."),
    (("odinstal", "uninstall", "odstranit zizi", "zmazat zizi", "vymazat zizi", "zmazat z mac",
      "odstranit z mac", "vymazat z mac"),
     "Odinštalovanie: na Macu otvoriť Terminál a spustiť curl -fsSL https://zizifamily.com/uninstall.sh | bash. "
     "Najprv sa opýta, či naozaj, potom raz na heslo správcu Macu. Zastaví a zmaže Zizi, Hermes a Ollamu; "
     "rodinné údaje (aj stiahnutú Wikipédiu) predvolene nezmaže, ale presunie do priečinka Zizi-data-… v domovskom "
     "priečinku. Kto Hermes alebo Ollamu používa aj bez Zizi, na otázky o nich odpovie nie. Postup je aj v návode "
     "na zizifamily.com."),
    (("stary rozhovor", "starsi rozhovor", "predchadzajuci rozhovor", "stare spravy", "historia", "historiu",
      "novy rozhovor", "novy chat", "zmizol rozhovor", "zmizla konverzacia"),
     "Rozhovory: pri otvorení Zizi (aj po návrate po viac ako 10 minútach) sa začne nový rozhovor. Staršie rozhovory "
     "sú v bočnom paneli (ikona vľavo hore), ťuknutím sa otvoria a dá sa v nich pokračovať."),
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
    if any(s.startswith("Odinštalovanie:") for s in picked):
        # Uninstalling is the one thing done outside the app: exactly the command below, nothing else.
        head = ("Návod na Zizi (otázka je o tejto aplikácii; odpovedaj IBA podľa týchto riadkov, nič si nedomýšľaj "
                "– jediný príkaz v termináli je ten na odinštalovanie nižšie, presne tak, ako je napísaný; žiadne "
                f"iné príkazy, porty ani profily; podrobnosti sú na {GUIDE}):")
    else:
        head = ("Návod na Zizi (otázka je o tejto aplikácii; odpovedaj IBA podľa týchto riadkov, nič si nedomýšľaj "
                f"– žiadne obchody s aplikáciami, účty, porty, príkazy v termináli, hermes ani profily; "
                f"všetko sa robí v appke Zizi; podrobnosti sú na {GUIDE}):")
    if who is not None and who.role != "parent":
        picked.append("Hovorí dieťa: nastavenia a nové zariadenia robí rodič, nech ho poprosí.")
    return [head, *picked[:4]]
