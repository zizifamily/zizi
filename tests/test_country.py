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

    def test_a_country_without_checked_facts_gets_none(self):
        self.set("FR")
        self.assertIsNone(country.poison_line(self.conn))
        self.assertIsNone(country.warning_line(self.conn))
        self.assertIn("FR", country.medicine_line(self.conn))


if __name__ == "__main__":
    unittest.main()
