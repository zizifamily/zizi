""""Horí!" gets the emergency steps first, with where the family keeps the extinguisher."""

import unittest

from zizi_core import add_member, connect, emergency, home_guide, link_identity, resolve


class EmergencyNowTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        link_identity(self.conn, add_member(self.conn, "Jana", "parent"), "cli", "jana")

    def test_a_fire_comes_first_with_the_fire_brigade(self):
        for text in ("hori!", "hori na dom", "ohen v kuchyni!", "dymi sa z rozvadzaca"):
            found = " ".join(emergency.urgent(self.conn, text))
            self.assertIn("TIESEŇ", found, text)
            self.assertIn("150", found, text)

    def test_a_gas_leak(self):
        self.assertIn("uzáver plynu", " ".join(emergency.urgent(self.conn, "smrdi tu plyn")))

    def test_no_alarm_for_a_fever_a_fireplace_or_a_question(self):
        for text in ("mala cela hori, ma teplotu", "deti su chori", "ako zapalit ohen v krbe?",
                     "kde mame hasiaci pristroj?", "horizont"):
            self.assertEqual(emergency.urgent(self.conn, text), [], text)

    def test_a_fire_brings_the_extinguisher_lesson(self):
        parent = resolve(self.conn, "cli", "jana")
        home_guide.save(self.conn, parent, {"title": "Hasiaci prístroj", "category": "Bezpečnosť",
                                            "notes": "Dva hasiace prístroje", "location": "v garáži pri dverách"})
        text = " ".join(home_guide.lines(self.conn, parent, "Horí!"))
        self.assertIn("v garáži pri dverách", text)


if __name__ == "__main__":
    unittest.main()
