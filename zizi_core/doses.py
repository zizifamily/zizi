"""Which leaflet a dosage question is about, decided before the model answers (stdlib only).

A medicine comes in several forms and strengths (Nurofen for children: 20 mg/ml and 40 mg/ml
syrup, 60 mg suppositories). A dose from the wrong one is wrong by half or double, so when a
dosage question finds leaflets of one substance in more than one form or strength and does not
say which the family has, the model gets no dosage text at all, only the list to ask from.
When the question names the form or strength, only that leaflet goes to the model.
"""

from __future__ import annotations

import re
import unicodedata

from .documents import Chunk, _DOSE_RE, _WEIGHT_RE

# How people and leaflets name the forms, in Zizi's languages (unaccented prefixes).
_FORMS = {
    "liquid": ("sirup", "suspenz", "roztok", "kvapk", "saft", "sirop", "syrop", "zawies", "szirup", "szuszpenz",
               "oldat", "jarabe", "solucion", "suspension", "solution", "drop", "tropf", "krop", "csepp",
               "picatur", "gota", "sus", "сироп", "суспенз", "розчин", "крапл", "raztopin", "kaplj"),
    "suppository": ("capik", "zapf", "czop", "kup", "vegbelkup", "supozit", "supposit", "suposit", "supp", "свічк", "супозит", "svečk", "sveck"),
    "tablet": ("tablet", "tbl", "kapsul", "kapsel", "granul", "comprim", "tabl", "capsul", "pastil", "drazs", "таблет", "капсул",
               "гранул", "пастил", "льодяник"),
    "gel": ("gel", "krem", "mast", "salbe", "creme", "masc", "kenoc", "unguent", "crema", "pomad", "emulgel", "гель", "крем",
            "маз", "емульгел", "mazil"),
    "spray": ("sprej", "spray", "aerosol", "aerodisp", "спрей", "аерозол", "pršil", "prsil"),
}
_SUBSTANCE_RE = re.compile(r"\(([^\d,()]+)")
_NUMBER_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(%|mg|ml|g\b)?")
# Numbers about the child, not the medicine: "15 kg", "3 roky", "2 Jahre", "6 months".
_ABOUT_CHILD_RE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:kg|kil|rok|rok[ay]|rokov|mesia|tyzd|jahr|monat|lat|mies|ev|ho|an|"
                             r"lun|ano|mes|year|month|week|r\b|m\b|кг|кіл|рок|рік|міс|тиж|let|tedn)", re.I)
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _plain(text: str) -> str:
    text = text.lower().replace("ł", "l").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def is_dose_question(plain_routed: str) -> bool:
    return bool(_DOSE_RE.search(plain_routed)) or bool(_WEIGHT_RE.search(plain_routed))


def forms(text: str) -> set[str]:
    """The forms *text* names ("sirup", "Zäpfchen", "kúp" …)."""
    words = _WORD_RE.findall(_plain(text))
    return {form for form, prefixes in _FORMS.items()
            if any(w.startswith(p) or (p == "kup" and w.endswith("kup")) for w in words for p in prefixes)}


def numbers(text: str) -> set[str]:
    """The strengths *text* names ("4 %", "60 mg", "125"), not the child's weight or age."""
    rest = _ABOUT_CHILD_RE.sub(" ", _plain(text))
    return {n.replace(",", ".") for n, _unit in _NUMBER_RE.findall(rest)}


def names_form(text: str) -> bool:
    """The message names a form or a strength (an answer to "which one do you have?")."""
    return bool(forms(text) or numbers(text))


def _substance(title: str) -> str:
    found = _SUBSTANCE_RE.search(title)
    return _plain(found.group(1)).strip()[:6] if found else ""


def product(title: str) -> str:
    """The title without the "– leták DE; na Slovensku …" tail."""
    return title.split(" – leták")[0].split(" – ")[0].strip()


def choose(chunks: list[Chunk], question: str) -> tuple[list[Chunk], list[Chunk]]:
    """For a dosage *question*: (the chunks to show, one chunk of each product to ask about).

    The second list is non-empty when the question leaves the form or strength open; the
    chunks of those products are then left out, so no dose can be read from the wrong one."""
    # The medicine the question names ("Nurofen"): other medicines' dose tables only invite a mix-up.
    asked_words = {w[:5] for w in _WORD_RE.findall(_plain(question)) if len(w) >= 4}
    named = [c for c in chunks if (_WORD_RE.findall(_plain(c.title)) or [""])[0][:5] in asked_words]
    chunks = named or chunks
    by_substance: dict[str, list[str]] = {}
    for chunk in chunks:
        substance = _substance(chunk.title)
        if substance and chunk.title not in by_substance.setdefault(substance, []):
            by_substance[substance].append(chunk.title)
    asked_forms, asked_numbers = forms(question), numbers(question)
    keep_titles, ask = set(), []
    for titles in by_substance.values():
        if len(titles) < 2:
            keep_titles.update(titles)
            continue
        fitting = [t for t in titles
                   if (not asked_forms or asked_forms & forms(t))
                   and (not asked_numbers or asked_numbers & numbers(t))]
        if len(fitting) == 1:
            keep_titles.update(fitting)
        else:
            ask += fitting or titles
    kept = [c for c in chunks if c.title in keep_titles or not _substance(c.title)]
    first = {}
    for chunk in chunks:
        first.setdefault(chunk.title, chunk)
    return kept, [first[t] for t in dict.fromkeys(ask)]


def ask_line(products: list[str]) -> str:
    return ("Otázka nehovorí, ktorý z týchto liekov rodina má: " + "; ".join(products) + ". Líšia sa formou "
            "alebo silou, a preto aj dávkou. NEUVÁDZAJ žiadnu dávku ani rozpätie; najprv sa krátko spýtaj, "
            "ktorý z nich majú (názov a sila na krabičke), a podľa odpovede povieš dávku z jeho letáku.")


# A reply that names an amount: "7,5 ml", "60 mg", "1 čapík", "2 Zäpfchen", "½ tablety".
_DOSE_ANSWER_RE = re.compile(r"(?:\d+(?:[.,]\d+)?|½|pol)\s*(?:x\s*)?(?:ml\b|mg\b|g\b|capik|zapf|czop|kup|supoz|suppos|"
                             r"tablet|tabl|kaps|kvapk|tropf|krop|csepp|gota|drop|odmerk|lyzic|lyzick|мл\b|мг\b|свічк|"
                             r"таблет|капс|крапл|мірн|ложк|svečk|sveck|kaplj|merilnik|žličk|zlick)", re.I)


def gives_dose(reply: str) -> bool:
    return bool(_DOSE_ANSWER_RE.search(_plain(reply)))


def question(products: list[str]) -> str:
    """What Zizi asks instead of a dose, when the medicine is open."""
    listed = "\n".join(f"– {name}" for name in products)
    return ("Aby som vám povedala správnu dávku, potrebujem vedieť, ktorý liek máte doma – líšia sa silou "
            f"alebo formou, a teda aj dávkou:\n{listed}\nPozrite sa prosím na krabičku (názov a sila) a napíšte mi to.")


def siblings(conn, chunks: list[Chunk]) -> list[Chunk]:
    """*chunks* and the other leaflets of the same brand and substance in Zizi ("Nurofen pre deti
    4 %" next to the 2 % syrup and the suppositories the search happened to find)."""
    out, titles = list(chunks), {c.title for c in chunks}
    for chunk in chunks:
        brand, substance = _plain(chunk.title).split()[0], _substance(chunk.title)
        if not substance:
            continue
        for title, file in conn.execute("SELECT title, file FROM documents WHERE category = 'health'"):
            plain = _plain(title)
            if title not in titles and plain.split()[0] == brand and _substance(title) == substance:
                titles.add(title)
                out.append(Chunk(title, "", None, None, "", file))
    return out


_AMOUNT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:x\s*)?(?:ml\b|mg\b|g\b|capik|zapf|czop|kup|supoz|suppos|tablet|tabl|"
                        r"kaps|kvapk|tropf|krop|csepp|gota|drop|odmerk|lyzic)", re.I)
_ANY_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _norm(number: str) -> str:
    return number.replace(",", ".").rstrip("0").rstrip(".") if "." in number.replace(",", ".") else number


def numbers_in(texts: list[str]) -> set[str]:
    """Every number the leaflet texts hold ("7,5" and "7.5" alike)."""
    return {_norm(n) for text in texts for n in _ANY_NUMBER_RE.findall(text)}


def invented_amounts(reply: str, allowed: set[str]) -> list[str]:
    """Amounts of medicine in *reply* that are not in the leaflets Zizi was given: worked out or guessed."""
    return [n for n in _AMOUNT_RE.findall(_plain(reply)) if _norm(n) not in allowed]


def unverified(titles: list[str]) -> str:
    """What Zizi says instead of a dose it could not find in the leaflet."""
    where = f" v letáku {titles[0]}" if titles else " v príbalovom letáku"
    return ("Túto dávku som v letáku nenašla, a preto ju nepoviem – pri liekoch pre deti nehádam ani neprepočítavam. "
            f"Pozrite si prosím časť „Ako užívať“{where} (tabuľka podľa hmotnosti alebo veku), alebo sa spýtajte "
            "lekárnika. Ak je dieťaťu zle, volajte lekára.")
