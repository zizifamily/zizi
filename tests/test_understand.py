"""Czech and English members: Zizi's Slovak checks read a translation; replies come back translated."""

import unittest
from datetime import date

from zizi_core import db, emergency, family_calendar, holidays, locale, settings, understand, weather
from zizi_core.identity import Identity
from zizi_app import progress


class Recorder:
    def __init__(self, answer="preklad"):
        self.answer, self.calls = answer, []

    def __call__(self, system, user):
        self.calls.append((system, user))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class RoutingTest(unittest.TestCase):
    def setUp(self):
        understand._CACHE.clear()

    def test_slovak_needs_no_model(self):
        ask = Recorder()
        self.assertEqual(understand.routing_text("Zapamätaj si, že…", "sk", ask), "Zapamätaj si, že…")
        self.assertEqual(understand.in_lang("Hotovo.", "sk", ask), "Hotovo.")
        self.assertEqual(ask.calls, [])

    def test_english_is_read_in_slovak_once(self):
        ask = Recorder("Zapamätaj si, že Tom má klavír v utorok.")
        for _ in range(2):
            self.assertEqual(understand.routing_text("Remember that Tom has piano on Tuesday.", "en", ask),
                             "Zapamätaj si, že Tom má klavír v utorok.")
        self.assertEqual(len(ask.calls), 1)
        self.assertIn("slovenčiny", ask.calls[0][0])

    def test_replies_go_into_the_members_language(self):
        ask = Recorder("Hotovo.")
        self.assertEqual(understand.in_lang("Hotovo.", "cs", ask), "Hotovo.")
        self.assertIn("Czech", ask.calls[0][0])

    def test_failure_keeps_the_text_and_tries_again(self):
        ask = Recorder(OSError("ollama down"))
        self.assertEqual(understand.routing_text("Hello", "en", ask), "Hello")
        ask.answer = "Ahoj"
        self.assertEqual(understand.routing_text("Hello", "en", ask), "Ahoj")

    def test_facts_keep_the_speakers_own_words(self):
        ask = Recorder("Tom has piano every Tuesday")
        original = "Remember that Tom has piano every Tuesday."
        self.assertEqual(understand.excerpt(original, "Tom má klavír každý utorok", "en", ask),
                         "Tom has piano every Tuesday")
        ask.answer = "Tom plays the piano"   # not the speaker's words: translated instead
        self.assertEqual(understand.excerpt("Remember: Tom has piano.", "Tom má klavír", "en", ask),
                         "Tom plays the piano")
        self.assertEqual(understand.excerpt("Zapamätaj si…", "Tom má klavír", "sk", ask), "Tom má klavír")

    def test_a_ukrainian_question_in_slovakia_reaches_the_slovak_leaflet(self):
        from zizi_core import documents, leaflets
        conn = _conn()
        settings.put(conn, {holidays.COUNTRY: "SK"})
        leaflet = next(f for f in leaflets.slovak_leaflets() if "nurofen-deti-2" in f)
        documents.add_document(conn, "Nurofen pre deti Jahoda (ibuprofén 20 mg/ml, suspenzia)", "ŠÚKL", leaflet,
                               [(2, None, "Dávkovanie: deti 4 – 6 rokov 7,5 ml trikrát denne.")], "health")
        ask = Recorder("Koľko nurofenu pre deti môžem dať dieťaťu, má 4 roky?")
        question = "Скільки нурофену для дітей можна дати дитині 4 роки?"
        routed = understand.routing_text(question, "uk", ask)
        self.assertEqual(routed, ask.answer)
        self.assertIn("slovenčiny", ask.calls[0][0])
        [found] = documents.search(conn, routed, category="health")
        self.assertEqual(found.file, leaflet)
        self.assertTrue(leaflets.shown(found, "uk", emergency.country(conn)))

    def test_an_answer_instead_of_a_translation_is_ignored(self):
        ask = Recorder("Dobrý deň! " * 50)
        self.assertEqual(understand.routing_text("Hi", "en", ask), "Hi")


def _conn():
    return db.connect(":memory:")


class CalendarTitleTest(unittest.TestCase):
    def test_title_is_kept_in_the_speakers_language(self):
        conn = _conn()
        conn.execute("INSERT INTO members (name, role, created_at) VALUES ('Tom', 'parent', '2026-01-01')")
        who = Identity(member_id=1, name="Tom", role="parent", assurance="high")
        saved, text = family_calendar.add_command(
            conn, who, "Zapíš do kalendára 20.12. o 17:00 vianočný koncert", date(2026, 12, 16),
            retitle=lambda title: {"Vianočný koncert": "Christmas concert"}[title])
        self.assertTrue(saved)
        self.assertIn("Christmas concert", text)
        self.assertEqual(conn.execute("SELECT title FROM calendar_events").fetchone()[0], "Christmas concert")


class CountryTest(unittest.TestCase):
    def test_numbers_follow_the_country_then_the_language(self):
        conn = _conn()
        self.assertIn("155", emergency.line(conn))           # a Slovak family without a country
        locale.set_family(conn, "en")
        self.assertEqual(emergency.ambulance(conn), "112")    # an English one: the number valid all over Europe
        settings.put(conn, {holidays.COUNTRY: "GB"})
        self.assertEqual(emergency.ambulance(conn), "999 alebo 112")
        self.assertEqual(weather.home(conn)[0], "London")
        settings.put(conn, {holidays.COUNTRY: "US"})
        self.assertIn("911", emergency.line(conn))

    def test_netherlands_italy_and_brazil_by_country_or_language(self):
        conn = _conn()
        for lang, code, ambulance, number, capital in (
                ("nl", "NL", "112", "0900 8844", "Amsterdam"), ("it", "IT", "118 alebo 112", "115 hasiči", "Roma"),
                ("pt", "BR", "192 (SAMU)", "193 hasiči", "Brasília")):
            with self.subTest(lang=lang):
                locale.set_family(conn, lang)
                self.assertEqual(emergency.country(conn), code)
                self.assertEqual(emergency.ambulance(conn), ambulance)
                self.assertIn(number, emergency.line(conn))
                self.assertEqual(weather.home(conn)[0], capital)
        self.assertNotIn("112", emergency.line(conn))   # Brazil has no 112
        self.assertIn("193", " ".join(emergency.urgent(conn, "hori kuchyna")))

    def test_ukraine_by_language_with_its_own_numbers(self):
        conn = _conn()
        locale.set_family(conn, "uk")
        self.assertEqual(emergency.country(conn), "UA")
        self.assertEqual(emergency.ambulance(conn), "103 alebo 112")
        self.assertIn("102 polícia", emergency.line(conn))
        self.assertEqual(weather.home(conn)[0], "Kyiv")
        self.assertIn("101 alebo 112", " ".join(emergency.urgent(conn, "hori kuchyna")))
        self.assertIn("104 (plynová pohotovosť)", " ".join(emergency.urgent(conn, "citit plyn v kuchyni")))
        settings.put(conn, {holidays.COUNTRY: "SK"})       # a Ukrainian family living in Slovakia
        self.assertNotIn("104", " ".join(emergency.urgent(conn, "citit plyn v kuchyni")))

    def test_the_model_is_told_the_language_and_slovenian_false_friends(self):
        seen = []

        def ask(system, user):
            seen.append(system)
            return "Zapamätaj si, že Kamilka má v utorok klavír."
        understand._CACHE.clear()
        understand.routing_text("Zapomni si, da ima Kamilka v torek klavir.", "sl", ask)
        self.assertIn("Slovenščina (Slovenian)", seen[0])
        self.assertIn("„zapomni si“ = zapamätaj si", seen[0])
        understand.routing_text("Zapomeň na to.", "cs", ask)
        self.assertIn("Čeština (Czech)", seen[1])
        self.assertNotIn("zapomni si", seen[1])

    def test_slovenia_by_language_with_ljubljana_and_112(self):
        conn = _conn()
        locale.set_family(conn, "sl")
        self.assertEqual(emergency.country(conn), "SI")
        self.assertEqual(weather.home(conn)[0], "Ljubljana")
        self.assertIn("112", " ".join(emergency.urgent(conn, "hori kuchyna")))

    def test_progress_lines_in_the_members_language(self):
        self.assertEqual(progress.label(progress.THINKING, "en"), "Thinking…")
        self.assertEqual(progress.label(progress.THINKING, "cs"), "Přemýšlím…")
        self.assertEqual(progress.label(progress.THINKING, "sk"), progress.THINKING)


if __name__ == "__main__":
    unittest.main()
