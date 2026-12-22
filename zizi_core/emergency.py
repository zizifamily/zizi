"""Emergency numbers for the family's country (Settings → country; else from the family's language).

Zizi names only these numbers; a model left to itself mixes countries up.
"""

from __future__ import annotations

import re
import sqlite3

from . import holidays, locale, settings

# country: (where, the numbers to name, the line for "call an ambulance")
_NUMBERS = {
    "SK": ("Slovensko", "112 tiesňová linka, 150 hasiči, 155 záchranná služba, 158 polícia", "155 alebo 112"),
    "CZ": ("Česko", "112 tísňová linka, 150 hasiči, 155 záchranná služba, 158 polícia", "155 alebo 112"),
    "GB": ("Spojené kráľovstvo", "999 alebo 112 (záchranka, hasiči, polícia), 111 lekárska rada (nie naliehavá)",
           "999 alebo 112"),
    "IE": ("Írsko", "112 alebo 999 (záchranka, hasiči, polícia)", "112 alebo 999"),
    "US": ("USA", "911 (záchranka, hasiči, polícia), 988 krízová linka", "911"),
    "CA": ("Kanada", "911 (záchranka, hasiči, polícia)", "911"),
    "AU": ("Austrália", "000 (záchranka, hasiči, polícia), z mobilu aj 112", "000"),
    "DE": ("Nemecko", "112 záchranka a hasiči, 110 polícia, 116 117 lekárska pohotovosť (nie naliehavá)", "112"),
    "AT": ("Rakúsko", "112 tiesňová linka, 144 záchranka, 122 hasiči, 133 polícia, 141 lekárska služba", "144 alebo 112"),
    "PL": ("Poľsko", "112 tiesňová linka, 999 záchranka, 998 hasiči, 997 polícia", "999 alebo 112"),
    "RO": ("Rumunsko", "112 (záchranka, hasiči, polícia)", "112"),
    "ES": ("Španielsko", "112 (záchranka, hasiči, polícia)", "112"),
    "HU": ("Maďarsko", "112 tiesňová linka, 104 záchranka, 105 hasiči, 107 polícia", "104 alebo 112"),
    "NL": ("Holandsko", "112 (záchranka, hasiči, polícia), 0900 8844 polícia (nie naliehavá)", "112"),
    "IT": ("Taliansko", "112 tiesňová linka, 118 záchranka, 115 hasiči, 113 polícia", "118 alebo 112"),
    # Brazil has no 112: each service its own number.
    "BR": ("Brazília", "192 záchranka (SAMU), 193 hasiči (Bombeiros), 190 polícia, 199 civilná ochrana "
                       "(Defesa Civil)", "192 (SAMU)"),
    # Ukraine: 112 everywhere, the services' own numbers stay (the law on system 112, 2012).
    "UA": ("Ukrajina", "112 tiesňová linka, 101 hasiči a záchranári (DSNS), 102 polícia, 103 záchranka, "
                       "104 plynová pohotovosť", "103 alebo 112"),
    # Slovenia: 112 for the ambulance and the fire brigade, 113 the police (gov.si, Klic v sili 112).
    "SI": ("Slovinsko", "112 záchranka a hasiči (aj SMS), 113 polícia", "112"),
}
# Where the fire brigade has its own number; elsewhere the general one.
_FIRE = {"SK": "150 alebo 112", "CZ": "150 alebo 112", "PL": "998 alebo 112", "AT": "122 alebo 112",
         "HU": "105 alebo 112", "IT": "115 alebo 112", "BR": "193", "UA": "101 alebo 112"}
# Where a gas leak has its own number; elsewhere the fire brigade's.
_GAS = {"UA": "104 (plynová pohotovosť) alebo 101"}
_GENERIC = ("", "112 tiesňová linka (platí v celej Európe)", "112")
_BY_LANG = {"sk": "SK", "cs": "CZ", "de": "DE", "pl": "PL", "ro": "RO", "es": "ES", "hu": "HU", "nl": "NL",
            "it": "IT", "pt": "BR", "uk": "UA", "sl": "SI"}


def country(conn: sqlite3.Connection) -> str:
    chosen = (settings.get(conn, holidays.COUNTRY) or "").upper()
    return chosen or _BY_LANG.get(locale.family_lang(conn), "")


def _entry(conn: sqlite3.Connection) -> tuple[str, str, str]:
    return _NUMBERS.get(country(conn), _GENERIC)


def line(conn: sqlite3.Connection) -> str:
    """The context line that names the only numbers Zizi may give."""
    where, numbers, _ = _entry(conn)
    return (f"Telefónne čísla uvádzaj IBA tieto{f' ({where})' if where else ''}: {numbers}. Poruchovú linku "
            "elektriny, plynu či vody nevymýšľaj – je na faktúre alebo webe dodávateľa.")


def where(conn: sqlite3.Connection) -> str:
    """"Nemecko": the family's country by name (its code when Zizi has no name for it)."""
    return _entry(conn)[0] or country(conn)


def ambulance(conn: sqlite3.Connection) -> str:
    """"155 alebo 112": what to call when it is serious."""
    return _entry(conn)[2]


# ---------- something is happening right now ----------
# Whole words only: "chorí" (ill) and "horizont" must not set off a fire alarm.
_FIRE_RE = re.compile(r"\b(hori|horia|horim|horis|horiac\w*|poziar\w*|dymi|dymia|fire|burning)\b")
# A weaker word: "ako zapáliť oheň v krbe?" is not a fire.
_FLAME_RE = re.compile(r"\b(ohen|ohna|ohnom|plamen\w*)\b")
_CALM_RE = re.compile(r"\b(kde|ako|krb\w*|taborak\w*|gril\w*|sviec\w*|zapal\w*)\b")
# "celá horí" is a fever, not a fire.
_FEVER_RE = re.compile(r"\b(teplot\w*|horuck\w*|celo|cela je|chor\w*|liek\w*|zimnic\w*)\b")
_GAS_RE = re.compile(r"\b(smrdi|citit|cit|unika|unik\w*|vonia)\b.*\bplyn\w*|\bplyn\w*\b.*\b(smrdi|unika|unik\w*|citit)\b"
                     r"|\bgas (leak|smell)")


def _fire_numbers(conn: sqlite3.Connection) -> str:
    return _FIRE.get(country(conn)) or ambulance(conn)


def is_fire(plain: str) -> bool:
    """Someone reports a fire (lower-cased text without diacritics)."""
    if _FEVER_RE.search(plain):
        return False
    return bool(_FIRE_RE.search(plain) or (_FLAME_RE.search(plain) and not _CALM_RE.search(plain)))


def urgent(conn: sqlite3.Connection, plain: str, lang: str | None = None) -> list[str]:
    """Context put FIRST when someone reports a fire or a gas leak right now; the steps are Slovak,
    the answer is in the speaker's language *lang*."""
    fire, gas = is_fire(plain), bool(_GAS_RE.search(plain))
    if not (fire or gas):
        return []
    rule = ("TIESEŇ – človek hlási, že sa to deje TERAZ. Odpovedz okamžite, bez pozdravu, bez otázky „ako sa máš“, "
            "bez starých poznámok a bez otázky, či to myslí vážne. Krátke očíslované kroky, najdôležitejšie prvé:")
    if fire:
        steps = (f"1) Všetci von z domu, nikto sa nevracia po veci. 2) Volaj hasičov: {_fire_numbers(conn)}. "
                 "3) IBA ak je oheň malý (kôš, hrniec) a máš za sebou voľný únik: hasiaci prístroj – povedz PRESNE, "
                 "kde ho rodina má podľa Trénera nižšie. Horiaci olej nikdy nehas vodou, prikry ho pokrievkou. "
                 "4) Ak to ide bezpečne, vypni hlavný istič (miesto podľa Trénera). 5) Zatvor za sebou dvere, "
                 "pri dyme choď pri zemi.")
    else:
        steps = ("1) Nezapínaj ani nevypínaj svetlá a spotrebiče, nepoužívaj oheň ani zvonček. 2) Otvor okná a dvere. "
                 "3) Ak to ide bezpečne, zatvor hlavný uzáver plynu (miesto podľa Trénera nižšie). 4) Všetci von. "
                 f"5) Volaj zvonku {_GAS.get(country(conn)) or _fire_numbers(conn)}.")
    photos = "Pod kroky daj odkazy na fotky z Trénera presne v tvare /dom/foto/číslo (appka ich ukáže)."
    if lang and lang != locale.DEFAULT and lang in locale.LANGS:
        # Copied word for word, the Slovak steps reached an English speaker in Slovak.
        language = locale.LANGS[lang]["english"]
        rule += f" Odpovedz CELÉ v jazyku {language}, nie po slovensky – kroky prelož:"
        end = f"Na konci jednou vetou v jazyku {language}: Si v bezpečí? Napíš mi, čo sa deje."
    else:
        end = "Na konci jednou vetou: „Si v bezpečí? Napíš mi, čo sa deje.“"
    return [rule, steps, photos, end]
