"""Which offline collections a question is for: health, repairs, survival, garden, cooking, travel.

The collections themselves (Kiwix files, mostly in English) are searched by zizi_wiki; this
module only recognises the topic from the Slovak question, so the plugin asks for them
when they can help and stays quiet otherwise.
"""

from __future__ import annotations

# Unaccented word beginnings per topic.
_TOPICS = {
    "health": ("bolest", "boli ma", "boli ho", "boli ju", "horuck", "liek", "chorob", "choru", "zranen", "krvac",
               "popalen", "popaleni", "otrav", "alergi", "kasel", "kasl", "nadcha", "prva pomoc", "prvej pomoci",
               "uraz", "zlomen", "vyvrtn", "vyrazk", "infekc", "zvracia", "hnacka", "hnacku", "teplotu ma",
               "teplotu mam", "ma teplotu", "mam teplotu", "uhryz", "kliest", "omdl", "dych", "srdc", "tlak",
               "cukrovk", "rana", "ranu", "bodnut", "lekar", "nemocnic", "zdrav", "symptom", "priznak",
               "davk", "davkov", "sirup", "capik", "tablet", "kvapk", "masti", "krem na", "resuscit", "prvu pomoc"),
    "repair": ("oprav", "pokazen", "nefung", "nejde", "porucha", "vymenit", "vymena", "kotol", "bojler", "pracka",
               "pracku", "chladnick", "mrazak", "auto", "motor", "zasuvk", "istic", "vypina", "kohutik", "kvapka",
               "tecie", "vytek", "upchat", "upchan", "elektrocentral", "agregat", "bateri", "telefon", "pocitac"),
    "survival": ("prezit", "preziti", "filtrac", "precist", "pitn", "ohen", "ohna", "pristres", "uzol", "uzla",
                 "konzerv", "solar", "zasob", "bez elektriny", "bez vody", "kriz", "evaku", "kompas", "nudz"),
    "garden": ("zahrad", "sadit", "zasad", "pestov", "rastlin", "paradajk", "uhork", "zemiak", "cesnak", "skodc",
               "kompost", "hnoj", "polievat", "strom", "kvet", "semien", "osiv", "sliepk"),
    "cooking": ("recept", "uvarit", "varit", "upiect", "piect", "kvasen", "fermen", "zavar", "udit", "chlieb",
                "cesto", "omack", "polievk"),
    "travel": ("cestov", "dovolenk", "vylet", "ubytov", "letisk", "vlak", "hranic"),
}


def topics(plain_text: str) -> list[str]:
    """Topics of *plain_text* (lower-cased, without diacritics), most specific first."""
    text = f" {plain_text} "
    return [topic for topic, words in _TOPICS.items() if any(w in text for w in words)]
