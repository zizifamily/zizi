import unittest

from zizi_app.voice import speakable


class SpokenNumbersTest(unittest.TestCase):
    def test_dates_and_degrees_are_said_in_words(self):
        self.assertEqual(speakable("Písomka 14.01. o 8:15, vonku 21,5 °C.", "sk"),
                         "Písomka 14. januára o 8:15, vonku 21,5 stupňov.")
        self.assertEqual(speakable("Контрольна 14.01.2027, 0 °C", "uk"), "Контрольна 14 січня 2027, 0 градусів")
        self.assertEqual(speakable("Test 14.01.2027, 0 °C", "sl"), "Test 14. januarja 2027, 0 stopinj")
        self.assertEqual(speakable("Dolgozat 14.01.", "hu"), "Dolgozat január 14.")
        self.assertEqual(speakable("Examen 3.2.2027", "es"), "Examen 3 de febrero de 2027")

    def test_other_numbers_stay(self):
        for text in ("Verzia 1.2.3", "Cena 21.50 €", "0,5 ml", "32.13. nie je dátum"):
            self.assertEqual(speakable(text, "sk"), text)

    def test_without_a_language_nothing_changes(self):
        self.assertEqual(speakable("14.01."), "14.01.")
