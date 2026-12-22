"""Country facts: poison line, sirens and medicine leaflets follow the family's country."""

import unittest

from zizi_core import connect, country, holidays, settings


class CountryTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")

    def set(self, code, region=""):
        settings.put(self.conn, {holidays.COUNTRY: code, holidays.REGION: region})

    def test_slovakia_has_its_poison_centre_and_no_note_about_slovak_leaflets(self):
        self.set("SK")
        self.assertIn("02/5477 4166", country.poison_line(self.conn))
        self.assertIsNone(country.medicine_line(self.conn))
        self.assertIn("2 minúty kolísavý", " ".join(country.preparedness_lines(self.conn)))

    def test_germany_names_the_giftnotruf_of_the_federal_state(self):
        self.set("DE", "DE-BY")
        self.assertIn("München 089 19240", country.poison_line(self.conn))
        self.set("DE", "DE-HH")
        self.assertIn("Göttingen 0551 19240", country.poison_line(self.conn))
        self.set("DE")
        self.assertIn("spolkovej krajiny", country.poison_line(self.conn))

    def test_abroad_the_slovak_sources_are_marked_as_slovak(self):
        self.set("AT")
        self.assertIn("01 406 43 43", country.poison_line(self.conn))
        self.assertIn("basg.gv.at", country.medicine_line(self.conn))
        lines = " ".join(country.preparedness_lines(self.conn))
        self.assertIn("AT-Alert", lines)
        self.assertIn("platí krajina rodiny", lines)

    def test_the_country_follows_the_family_language_when_none_is_set(self):
        from zizi_core import locale
        locale.set_family(self.conn, "es")
        self.assertIn("91 562 04 20", country.poison_line(self.conn))
        self.assertIn("cima.aemps.es", country.medicine_line(self.conn))

    def test_netherlands_sends_poisonings_to_the_family_doctor_not_the_nvic(self):
        self.set("NL")
        line = country.poison_line(self.conn)
        self.assertIn("huisarts", line)
        self.assertIn("len lekárom", line)     # the NVIC answers professionals only
        self.assertIn("NL-Alert", country.warning_line(self.conn))
        self.assertIn("geneesmiddeleninformatiebank.nl", country.medicine_line(self.conn))

    def test_italy_names_its_poison_centres_and_it_alert(self):
        self.set("IT")
        self.assertIn("Centri Antiveleni", country.poison_line(self.conn))
        self.assertIn("Pavia 0382 24444", country.poison_line(self.conn))
        self.assertIn("118 alebo 112", country.poison_line(self.conn))
        self.assertIn("IT-alert", country.warning_line(self.conn))
        self.assertIn("AIFA", country.medicine_line(self.conn))

    def test_a_brazilian_portuguese_family_gets_brazils_facts(self):
        from zizi_core import locale
        locale.set_family(self.conn, "pt")
        self.assertIn("0800 722 6001", country.poison_line(self.conn))
        self.assertIn("192 (SAMU)", country.poison_line(self.conn))
        self.assertIn("40199", country.warning_line(self.conn))
        self.assertIn("ANVISA", country.medicine_line(self.conn, "pt"))
        self.assertIn("Brazília", " ".join(country.preparedness_lines(self.conn)))

    def test_ukraine_has_no_invented_poison_line_and_names_air_raid_alerts(self):
        self.set("UA")
        line = country.poison_line(self.conn)
        self.assertIn("103", line)
        self.assertIn("nevymýšľaj", line)
        warning = country.warning_line(self.conn)
        for word in ("Повітряна тривога", "Дія", "dvoch stien", "úkrytu"):
            self.assertIn(word, warning)
        self.assertIn("drlz.com.ua", country.medicine_line(self.conn, "uk"))

    def test_a_ukrainian_family_living_in_slovakia_gets_slovak_facts(self):
        from zizi_core import emergency, locale
        locale.set_family(self.conn, "uk")
        self.assertEqual(emergency.country(self.conn), "UA")    # no country chosen: by the language
        self.set("SK")
        self.assertEqual(emergency.country(self.conn), "SK")    # the chosen country wins
        self.assertIn("02/5477 4166", country.poison_line(self.conn))
        self.assertEqual(emergency.ambulance(self.conn), "155 alebo 112")
        self.assertIsNone(country.medicine_line(self.conn, "uk"))

    def test_slovenia_names_its_sirens_and_si_alarm(self):
        from zizi_core import emergency, locale
        locale.set_family(self.conn, "sl")
        self.assertEqual(emergency.country(self.conn), "SI")
        self.assertEqual(emergency.ambulance(self.conn), "112")
        self.assertIn("113 polícia", emergency.line(self.conn))
        warning = country.warning_line(self.conn)
        for word in ("2 minúty stály tón", "1 minúta kolísavý tón", "30 sekúnd", "SI-ALARM"):
            self.assertIn(word, warning)
        self.assertIn("cbz.si", country.medicine_line(self.conn, "sl"))
        self.assertIn("112", country.poison_line(self.conn))
        self.assertIn("nevymýšľaj", country.poison_line(self.conn))

    def test_a_country_without_checked_facts_gets_none(self):
        self.set("FR")
        self.assertIsNone(country.poison_line(self.conn))
        self.assertIsNone(country.warning_line(self.conn))
        self.assertIn("FR", country.medicine_line(self.conn))


class LanguagesTest(unittest.TestCase):
    def test_every_language_has_its_voices_and_a_sample_sentence(self):
        from zizi_app.settings_api import VOICE_SAMPLES
        from zizi_core import emergency, locale
        for lang, info in locale.LANGS.items():
            with self.subTest(lang=lang):
                choices = locale.VOICE_CHOICES[lang]
                self.assertEqual(choices[0][0], info["voice"])          # the default comes first
                self.assertTrue(all(v.split("-")[0].split("_")[0] == lang for v, _ in choices))
                self.assertTrue(all(g in ("f", "m") for _, g in choices))
                self.assertIn(lang, VOICE_SAMPLES)
        self.assertEqual(locale.LANGS["pt"]["name"], "Português (Brasil)")
        self.assertEqual(locale.answer_in("pt"), "Always answer in Brazilian Portuguese, whatever language the "
                                                  "context is in.")
        self.assertEqual({emergency._BY_LANG[lang] for lang in ("nl", "it", "pt")}, {"NL", "IT", "BR"})
        self.assertEqual(locale.LANGS["uk"]["name"], "Українська")
        self.assertEqual(locale.answer_in("uk"), "Always answer in Ukrainian, whatever language the context is in.")
        self.assertEqual(dict(locale.VOICE_CHOICES["uk"])["uk_UA-mykyta-high"], "m")
        self.assertEqual(emergency._BY_LANG["uk"], "UA")


if __name__ == "__main__":
    unittest.main()
