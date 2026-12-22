"""What differs from country to country beyond the emergency numbers: the poison information
line, sirens and phone alerts, and where a medicine's official leaflet is.

Zizi's own health and crisis sources are Slovak; for a family elsewhere these lines tell the
model what holds in their country, so it does not hand out Slovak facts as theirs. Only facts
checked against official sources are here; a country without an entry gets none.
"""

from __future__ import annotations

import sqlite3

from . import emergency, holidays, settings

# Poison information, around the clock (the public line; the hospital lines are for doctors).
_POISON = {
    "SK": "Národné toxikologické informačné centrum, nonstop 02/5477 4166",
    "CZ": "Toxikologické informační středisko, nonstop 224 919 293 alebo 224 915 402",
    "AT": "Vergiftungsinformationszentrale, nonstop 01 406 43 43",
    "ES": "Servicio de Información Toxicológica, 24 h 91 562 04 20",
    "HU": "Egészségügyi Toxikológiai Tájékoztató Szolgálat (ETTSZ), zelená linka 06 80 20 11 99",
    "RO": "TOXAPEL (Spitalul Grigore Alexandrescu, București), 021 210 6282 alebo 021 210 6183",
    "PL": "regionálne toxikologické centrum (číslo nevymýšľaj); pri ťažkostiach 112 alebo 999",
    # The Nationaal Vergiftigingen Informatie Centrum answers doctors and pharmacists only.
    "NL": "volať svojho praktického lekára (huisarts), mimo ordinačných hodín huisartsenpost; Nationaal "
          "Vergiftigingen Informatie Centrum (NVIC) radí len lekárom a lekárnikom, jeho číslo nedávaj",
    "IT": "Centri Antiveleni (CAV), nonstop: Miláno Niguarda 02 6610 1029, Pavia 0382 24444, Bergamo 800 883 300, "
          "Verona 800 011 858, Florencia Careggi 055 794 7819, Rím Gemelli 06 305 4343, Rím Umberto I "
          "06 4997 8000, Rím Bambino Gesù (deti) 06 6859 3726, Neapol Cardarelli 081 545 3333, Foggia 800 183 459",
    "BR": "Disque-Intoxicação 0800 722 6001 (zadarmo, prepojí na najbližšie CIATox)",
    # Ukraine has no public toxicology line around the clock; the Ministry of Health says: call 103.
    "UA": "verejná nonstop toxikologická linka na Ukrajine nie je, volať záchranku 103 (dispečer poradí "
          "prvú pomoc); iné číslo nevymýšľaj",
    # Slovenia: the UKC Ljubljana toxicologist on duty answers health services, no public line was found.
    "SI": "verejná nonstop toxikologická linka v Slovinsku nie je, volať 112 (dispečer poradí prvú pomoc); "
          "iné číslo nevymýšľaj",
}
# Germany: the Giftnotruf of the federal state (Bundesland, as Settings → holidays names it).
_GIFTNOTRUF = {
    "Berlin": ("BE", "BB"), "Bonn": ("NW",), "Erfurt": ("MV", "SN", "ST", "TH"), "Freiburg": ("BW",),
    "Göttingen": ("HB", "HH", "NI", "SH"), "Mainz": ("RP", "HE"), "München": ("BY",), "Homburg": ("SL",),
}
_GIFTNOTRUF_NUMBERS = {"Berlin": "030 19240", "Bonn": "0228 19240", "Erfurt": "0361 730730",
                       "Freiburg": "0761 19240", "Göttingen": "0551 19240", "Mainz": "06131 19240",
                       "München": "089 19240", "Homburg": "06841 19240"}

# Sirens and phone alerts.
_WARNINGS = {
    "SK": "Sirény: „Všeobecné ohrozenie“ = 2 minúty kolísavý tón; „Koniec ohrozenia“ = 2 minúty stály tón. "
          "Pri sirénach: ísť dovnútra, zavrieť okná, zapnúť rádio alebo televíziu.",
    "CZ": "Sirény: „Všeobecná výstraha“ = kolísavý tón 140 sekúnd, potom hlásenie, čo sa deje. "
          "Ísť dovnútra, zavrieť okná, sledovať rádio alebo televíziu.",
    "DE": "Sirény (Nemecko): 1 minúta stúpajúci a klesajúci tón = výstraha, ísť dovnútra a sledovať správy; "
          "1 minúta stály tón = koniec nebezpečenstva. Výstrahy chodia aj na mobil (Cell Broadcast) a do "
          "aplikácie NINA.",
    "AT": "Sirény (Rakúsko): 3 minúty stály tón = výstraha, sledovať rádio (Ö3, regionálne) a televíziu; "
          "1 minúta stúpajúci a klesajúci tón = poplach, hneď sa ukryť v budove a sledovať správy; "
          "1 minúta stály tón = koniec nebezpečenstva. Výstrahy chodia aj na mobil (AT-Alert).",
    "PL": "Výstrahy chodia na mobil ako SMS Alert RCB. Pri sirénach ísť dovnútra a sledovať rádio a televíziu.",
    "RO": "Výstrahy chodia na mobil (RO-ALERT). Pri sirénach ísť dovnútra a sledovať rádio a televíziu.",
    "ES": "Výstrahy chodia na mobil (ES-Alert). Pri sirénach ísť dovnútra a sledovať rádio a televíziu.",
    "HU": "Výstrahy chodia na mobil ako SMS od MOHU (odosielateľ 1840). Pri sirénach ísť dovnútra a sledovať "
          "rádio a televíziu.",
    "NL": "Výstrahy chodia na mobil (NL-Alert). Pri sirénach ísť dovnútra, zavrieť okná a dvere a sledovať rádio "
          "a televíziu.",
    "IT": "Výstrahy chodia na mobil (IT-alert). Pri sirénach ísť dovnútra a sledovať rádio a televíziu.",
    "BR": "Výstrahy civilnej ochrany (Defesa Civil) chodia na mobil (Defesa Civil Alerta); SMS výstrahy pre "
          "svoje PSČ si rodina zapne, keď pošle svoje CEP na číslo 40199. Pri sirénach a výstrahe ísť podľa "
          "pokynov Defesa Civil na bezpečné miesto, pri povodni či zosuve pôdy hneď preč z ohrozeného miesta.",
    "UA": "Letecký poplach (Повітряна тривога) ohlasujú sirény a na mobile oficiálna aplikácia „Повітряна "
          "тривога“ (Povitriana tryvoha) pre zvolenú oblasť. Pri poplachu hneď ísť do úkrytu; najbližší úkryt "
          "ukáže aplikácia Дія (Dija, služba „Укриття“). Kde úkryt nie je, platí pravidlo dvoch stien: miestnosť "
          "oddelená od ulice dvoma stenami (chodba, kúpeľňa), ďaleko od okien. Zostať tam až do odvolania "
          "poplachu (відбій тривоги) a sledovať oficiálne správy.",
    # gov.si, Napotki prebivalcem ob nesrečah; SI-ALARM: Cell Broadcast since 2025 (gov.si/si-alarm).
    "SI": "Sirény (Slovinsko): 2 minúty stály tón = výstraha pred blížiacim sa nebezpečenstvom (opozorilo na "
          "nevarnost); 1 minúta kolísavý tón = bezprostredné nebezpečenstvo (neposredna nevarnost), hneď sa ukryť "
          "a sledovať rádio a televíziu; 30 sekúnd stály tón = koniec nebezpečenstva (konec nevarnosti), skúška "
          "sirén každú prvú sobotu v mesiaci o 12:00. Výstrahy chodia aj na mobil (SI-ALARM).",
}

# Where the official leaflet of a medicine sold in the country is (the package leaflet first).
_MEDICINES = {
    "CZ": "SÚKL (sukl.cz)", "DE": "Packungsbeilage; BfArM (bfarm.de)", "AT": "Gebrauchsinformation; BASG (basg.gv.at)",
    "PL": "ulotka; Rejestr Produktów Leczniczych (rejestrymedyczne.ezdrowie.gov.pl)",
    "RO": "prospect; ANMDMR (anm.ro)", "ES": "prospecto; CIMA (cima.aemps.es)", "HU": "betegtájékoztató; OGYÉI (ogyei.gov.hu)",
    "NL": "bijsluiter; CBG Geneesmiddeleninformatiebank (geneesmiddeleninformatiebank.nl)",
    "IT": "foglietto illustrativo; AIFA Banca Dati Farmaci (medicinali.aifa.gov.it)",
    "BR": "bula do paciente; ANVISA Bulário Eletrônico (consultas.anvisa.gov.br)",
    "UA": "інструкція для медичного застосування; Державний реєстр лікарських засобів України (drlz.com.ua)",
    "SI": "navodilo za uporabo; Centralna baza zdravil (cbz.si)",
}


def _region(conn: sqlite3.Connection) -> str:
    """"BY" from "DE-BY"."""
    return (settings.get(conn, holidays.REGION) or "").upper().split("-")[-1]


def poison_line(conn: sqlite3.Connection) -> str | None:
    country = emergency.country(conn)
    if country == "DE":
        region = _region(conn)
        centre = next((name for name, states in _GIFTNOTRUF.items() if region in states), None)
        where = (f"Giftnotruf {centre} {_GIFTNOTRUF_NUMBERS[centre]}" if centre else
                 "Giftnotruf spolkovej krajiny (napr. Berlín 030 19240, Mníchov 089 19240, Bonn 0228 19240)")
        return f"Otrava (Nemecko): {where}; pri ťažkostiach najprv 112."
    if country not in _POISON:
        return None
    return f"Otrava ({emergency.where(conn)}): {_POISON[country]}; pri ťažkostiach najprv {emergency.ambulance(conn)}."


def warning_line(conn: sqlite3.Connection) -> str | None:
    found = _WARNINGS.get(emergency.country(conn))
    return f"Varovanie obyvateľstva ({emergency.where(conn)}): {found}" if found else None


def abroad(conn: sqlite3.Connection) -> bool:
    """The family lives outside Slovakia (Zizi's own health and crisis sources are Slovak)."""
    return emergency.country(conn) not in ("SK", "")


def medicine_line(conn: sqlite3.Connection, lang: str = "sk") -> str | None:
    """For a family abroad: Slovak leaflets are about Slovak packs (and only Slovak speakers see them)."""
    if not abroad(conn):
        return None
    where = emergency.where(conn)
    official = _MEDICINES.get(emergency.country(conn))
    otherwise = ("inak použi slovenský leták len ako všeobecné vodidlo a povedz to" if lang == "sk" else
                 "inak povedz, že leták tamojšieho lieku Zizi nemá, a odpovedz opatrne")
    return (f"Rodina žije v krajine {where}: lieky tam môžu mať iný názov, silu aj balenie. "
            f"Ak je vyššie leták lieku z jej krajiny, dávkovanie ber z neho a povedz názov tamojšieho lieku; "
            f"{otherwise}. Dávku nech rodina overí na letáku svojho balenia{f' ({official})' if official else ''} "
            "alebo u lekárnika.")


def preparedness_lines(conn: sqlite3.Connection, lang: str = "sk") -> list[str]:
    """Country facts that go with a crisis or preparedness question (the Slovak handbook names
    Slovak numbers and sirens; its translations name none)."""
    lines = [line for line in (warning_line(conn), poison_line(conn)) if line]
    if abroad(conn) and lang == "sk":
        lines.append(f"Krízová príručka Zizi opisuje pri sirénach, číslach, zákonoch a linkách pomoci Slovensko: "
                     f"kde sa líši od krajiny {emergency.where(conn)}, platí krajina rodiny a povedz to.")
    return lines
