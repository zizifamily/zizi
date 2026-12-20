"""A Slovak reply stays Slovak: stray Czech and English words are put right, nothing else."""

import sys
import types
import unittest

from zizi_core import language

stub = types.ModuleType("agent.memory_provider")
stub.MemoryProvider = object
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", stub)
import hermes_plugin  # noqa: E402


def never(*_):
    raise AssertionError("the model was asked")


class FixTest(unittest.TestCase):
    def test_a_glued_english_word(self):
        self.assertEqual(language.fix("V obývačke jecurrently 18,5 °C.", never), "V obývačke je práve 18,5 °C.")

    def test_czech_words_and_endings(self):
        self.assertEqual(language.fix("To ťa poteší, což je dobre, protože prší.", never),
                         "To ťa poteší, čo je dobre, pretože prší.")
        self.assertEqual(language.fix("Číslo záchrannéj služby je 155.", never), "Číslo záchrannej služby je 155.")

    def test_good_slovak_names_and_translations_stay(self):
        for text in ("Všetko je v poriadku.", "Pani učiteľka Dvořáková píše o výlete.",
                     "Tomorrow we're going on a trip, really.",
                     "Dobrý den, děkuji. Zítra přijdu na hřiště, protože je hezky. Mějte se."):
            self.assertIsNone(language.fix(text, never), text)

    def test_a_czech_letter_is_rewritten_only_when_the_rewrite_is_the_same_sentence(self):
        good = lambda _s, u: u.replace("hřiště", "ihrisko")
        self.assertEqual(language.fix("Pôjdeme na hřiště o 15:00.", good), "Pôjdeme na ihrisko o 15:00.")
        changed = lambda _s, u: "Pôjdeme na ihrisko o 16:00."
        self.assertIsNone(language.fix("Pôjdeme na hřiště o 15:00.", changed))


class OnlyForSlovakSpeakersTest(unittest.TestCase):
    def tearDown(self):
        hermes_plugin._LANGS.clear()

    def test_the_reply_check_fixes_slovak_and_leaves_czech(self):
        self.assertEqual(hermes_plugin._check_claims("V obývačke jecurrently 18,5 °C.", "sk1"),
                         "V obývačke je práve 18,5 °C.")
        hermes_plugin._LANGS["cs1"] = "cs"
        self.assertIsNone(hermes_plugin._check_claims("To je dobře, což tě potěší.", "cs1"))




class UnsureFactTest(unittest.TestCase):
    def tearDown(self):
        hermes_plugin._UNSURE.clear()

    def test_a_name_wikipedia_did_not_have_is_not_stated_as_sure(self):
        hermes_plugin._UNSURE.add("u1")
        self.assertTrue(hermes_plugin._check_claims("Jonáš Záborský.", "u1").startswith("Nie som si istá"))
        hermes_plugin._UNSURE.add("u1")
        self.assertIsNone(hermes_plugin._check_claims("Myslím, že Hviezdoslav, ale over si to.", "u1"))


if __name__ == "__main__":
    unittest.main()
