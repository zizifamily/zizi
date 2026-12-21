"""What Zizi is doing while she prepares an answer, for the app to show ("Pozerám do EduPage…").

Before the model writes a word, the Zizi plugin gathers what the question needs: school news,
the calendar, Wikipedia, the weather… That can take a while, and "Premýšľam…" alone feels
endless. These are the same checks the plugin makes (hermes_plugin prefetch), so the lines
name what really happens.
"""

from __future__ import annotations

import sqlite3

from zizi_core import (documents, family_calendar, heating, knowledge, school, self_help, timetable, topic, weather,
                       wiki)
from zizi_core.memory import _DEACCENT

THINKING = "Premýšľam…"
# Voice mode and writing share one model but not their instructions: the model reads its
# instructions anew after a switch, a few seconds before the first word.
PREPARING = "Pripravujem sa…"


# The same lines in Czech and English (the question itself is read in Slovak, see understand).
_LABELS = {
    "cs": {"Premýšľam…": "Přemýšlím…", "Pripravujem sa…": "Připravuji se…", "Prezerám fotku…": "Prohlížím fotku…",
           "Prezerám fotky…": "Prohlížím fotky…", "Pozerám do EduPage…": "Dívám se do EduPage…",
           "Pozerám rozvrh…": "Dívám se na rozvrh…", "Pozerám do kalendára…": "Dívám se do kalendáře…",
           "Hľadám v zdravotných príručkách…": "Hledám ve zdravotních příručkách…",
           "Hľadám v offline knižnici…": "Hledám v offline knihovně…",
           "Zisťujem teploty v izbách…": "Zjišťuji teploty v pokojích…", "Zisťujem počasie…": "Zjišťuji počasí…",
           "Čítam Wikipédiu…": "Čtu Wikipedii…", "Pozerám do návodu…": "Dívám se do návodu…"},
    "en": {"Premýšľam…": "Thinking…", "Pripravujem sa…": "Getting ready…", "Prezerám fotku…": "Looking at the photo…",
           "Prezerám fotky…": "Looking at the photos…", "Pozerám do EduPage…": "Checking EduPage…",
           "Pozerám rozvrh…": "Checking the timetable…", "Pozerám do kalendára…": "Checking the calendar…",
           "Hľadám v zdravotných príručkách…": "Searching the health guides…",
           "Hľadám v offline knižnici…": "Searching the offline library…",
           "Zisťujem teploty v izbách…": "Checking room temperatures…", "Zisťujem počasie…": "Checking the weather…",
           "Čítam Wikipédiu…": "Reading Wikipedia…", "Pozerám do návodu…": "Checking the guide…"},
}


def label(line: str, lang: str) -> str:
    return _LABELS.get(lang, {}).get(line, line)


def steps(conn: sqlite3.Connection, text: str, photos: int = 0, lang: str = "sk") -> list[str]:
    """The sources this question draws on, as short lines in *lang*; THINKING comes last."""
    return [label(line, lang) for line in _steps(conn, text, photos)]


def _steps(conn: sqlite3.Connection, text: str, photos: int) -> list[str]:
    plain = (text or "").lower().translate(_DEACCENT)
    topics = knowledge.topics(plain)
    health = "health" in topics or documents.names_a_title(conn, plain, "health")
    out = []
    if photos:
        out.append("Prezerám fotku…" if photos == 1 else "Prezerám fotky…")
    if self_help.is_question(plain):
        out.append("Pozerám do návodu…")
    news, lessons = school.is_school_news_question(plain), timetable.is_school_question(plain)
    # A school word is only a hint: "Odpovedz po anglicky" is not about school, as the plugin finds too.
    if (news or lessons) and topic.about_school(text) is not False:
        if news:
            out.append("Pozerám do EduPage…")
        if lessons:
            out.append("Pozerám rozvrh…")
    if family_calendar.is_calendar_question(plain):
        out.append("Pozerám do kalendára…")
    if health:
        out.append("Hľadám v zdravotných príručkách…")
    elif topics:
        out.append("Hľadám v offline knižnici…")
    if not health and heating.is_heating_question(plain, heating.names()):
        out.append("Zisťujem teploty v izbách…")
    if weather.is_weather_question(plain) and not health:
        out.append("Zisťujem počasie…")
    elif wiki.is_world_question(text, [n for row in conn.execute("SELECT name, display_name FROM members")
                                         for n in row if n]):
        out.append("Čítam Wikipédiu…")
    return out + [THINKING]
