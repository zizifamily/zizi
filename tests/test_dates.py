"""Behaviour contracts for the dates worked out for a question (the model miscounts them)."""

import unittest
from datetime import date

from zizi_core.dates import asked_days, easter, lines, name_weekdays

MONDAY = date(2026, 10, 26)


def told(question: str) -> str:
    return "\n".join(lines(question, MONDAY))


class DatesTest(unittest.TestCase):
    def test_in_ten_days(self):
        self.assertIn("o 10 dní: štvrtok 5. novembra 2026", told("Aký deň v týždni a dátum bude o 10 dní?"))
        self.assertIn("o 2 týždne: pondelok 9. novembra 2026", told("čo bude o dva týždne"))
        self.assertIn("pred 3 dňami: piatok 23. októbra 2026", told("co bolo pred 3 dnami"))

    def test_days_to_christmas_eve(self):
        self.assertIn("Štedrý deň: štvrtok 24. decembra 2026 (o 59 dní)", told("Koľko dní zostáva do Štedrého dňa?"))

    def test_weekday_of_a_written_date(self):
        self.assertIn("štvrtok 1. januára 2026 (pred 298 dňami)", told("Aký deň v týždni bol 1. januára 2026?"))
        self.assertIn("štvrtok 5. novembra 2026 (o 10 dní)", told("stretneme sa 5.11. o 8.45."))

    def test_saturdays_left_this_year(self):
        self.assertIn("je presne 9 sobôt (deväť)", told("Koľko sobôt zostáva do konca roka?"))

    def test_weekday_word_names_the_next_one(self):
        self.assertIn("streda najbližšie 28. októbra (o 2 dni), potom 4. novembra", told("čo mám v stredu"))

    def test_five_oclock_and_a_quarter_are_no_weekdays(self):
        self.assertNotIn("piatok", told("zajtra o piatej ideme na tréning"))
        self.assertNotIn("štvrtok", told("príď o štvrť na päť"))
        self.assertIn("piatok najbližšie 30. októbra (o 4 dni)", told("čo je v piatok"))

    def test_asked_days(self):
        self.assertEqual(asked_days("Dnes, aké majú deti úlohy na zajtra?", MONDAY), [date(2026, 10, 27)])
        self.assertEqual(asked_days("čo majú dnes", MONDAY), [MONDAY])
        self.assertEqual(asked_days("úlohy na piatok a 2.11.", MONDAY), [date(2026, 10, 30), date(2026, 11, 2)])
        self.assertEqual(asked_days("aké majú úlohy", MONDAY), [])

    def test_question_without_a_date_gets_nothing(self):
        self.assertEqual(lines("Koľko je 17 krát 23?", MONDAY), [])
        self.assertEqual(lines("Kto je v triede 4.A?", MONDAY), [])

    def test_easter(self):
        self.assertEqual([easter(y) for y in (2025, 2026, 2027)],
                         [date(2025, 4, 20), date(2026, 4, 5), date(2027, 3, 28)])


class NameWeekdaysTest(unittest.TestCase):
    def test_dates_in_outside_texts_get_their_weekday(self):
        today = date(2026, 11, 30)
        self.assertEqual(name_weekdays("triedny aktív 14.decembra 2026 o 17tej", today),
                         "triedny aktív 14.decembra 2026 (pondelok) o 17tej")
        self.assertEqual(name_weekdays("test 02.12.2026, výlet 5. 1.", today),
                         "test 02.12.2026 (streda), výlet 5. 1. (utorok)")
        self.assertEqual(name_weekdays("strana 5.13. a 31.2.", today), "strana 5.13. a 31.2.")


class NearestDateTest(unittest.TestCase):
    def test_a_date_without_year_in_a_message_is_the_closest_one(self):
        from zizi_core.dates import name_weekdays
        self.assertEqual(name_weekdays("včera 8.12. v čase", date(2026, 12, 10)), "včera 8.12. (utorok) v čase")
        self.assertEqual(name_weekdays("do 5.1.", date(2026, 12, 10)), "do 5.1. (utorok)")

