"""A dosage answer comes from the one leaflet the family has: Zizi asks first when it is open,
and never works a dose out per kilogram."""

import sys
import types
import unittest

from zizi_core import doses
from zizi_core.documents import Chunk

_stub = types.ModuleType("agent.memory_provider")
_stub.MemoryProvider = object
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", _stub)
import hermes_plugin  # noqa: E402

SYRUP_2 = "Nurofen pre deti Jahoda (ibuprofén 20 mg/ml, suspenzia)"
SYRUP_4 = "Nurofen pre deti 4% jahoda (ibuprofén 40 mg/ml, suspenzia)"
SUPP_60 = "NUROFEN pre deti čapíky 60 mg (ibuprofén)"
COUGH = "Sinecod (butamirát, sirup)"


def chunk(title, text="Odporúčané dávkovanie: …"):
    return Chunk(title, "ŠÚKL", 2, None, text, title[:8] + ".pdf")


class ChooseTest(unittest.TestCase):
    def found(self):
        return [chunk(SUPP_60), chunk(SYRUP_2), chunk(SYRUP_4), chunk(COUGH)]

    def test_no_form_named_means_ask_and_no_dose(self):
        kept, ask = doses.choose(self.found(), "Koľko Nurofenu pre deti môže dostať dieťa, má 15 kg?")
        self.assertEqual([c.title for c in ask], [SUPP_60, SYRUP_2, SYRUP_4])
        self.assertEqual(kept, [])   # neither a Nurofen dose nor another medicine's table
        self.assertIn("NEUVÁDZAJ", doses.ask_line([doses.product(c.title) for c in ask]))

    def test_the_named_form_alone(self):
        kept, ask = doses.choose(self.found(), "koľko čapíkov Nurofen môže dieťa s 15 kg")
        self.assertEqual(ask, [])
        self.assertEqual({c.title for c in kept}, {SUPP_60})

    def test_the_named_strength_alone_and_not_the_childs_weight(self):
        kept, ask = doses.choose(self.found(), "koľko sirupu 4 % môže dieťa, má 20 kg")
        self.assertEqual(ask, [])
        self.assertIn(SYRUP_4, {c.title for c in kept})
        self.assertNotIn(SYRUP_2, {c.title for c in kept})
        # a weight alone names no strength
        self.assertEqual(doses.numbers("má 20 kg a 3 roky"), set())

    def test_the_form_named_in_another_language(self):
        self.assertEqual(doses.forms("Wie viele Zäpfchen?"), {"suppository"})
        self.assertEqual(doses.forms("ile syropu"), {"liquid"})
        self.assertEqual(doses.forms("hány végbélkúp"), {"suppository"})
        self.assertEqual(doses.forms("Скільки сиропу?"), {"liquid"})
        self.assertEqual(doses.forms("а свічки?"), {"suppository"})
        self.assertEqual(doses.numbers("дитині 4 роки, 15 кг, 6 місяців"), set())   # the child, not a strength
        self.assertEqual(doses.numbers("сироп 4 %"), {"4"})

    def test_one_leaflet_needs_no_question(self):
        kept, ask = doses.choose([chunk(COUGH)], "koľko Sinecodu pre dieťa 15 kg")
        self.assertEqual((len(kept), ask), (1, []))


class AskFirstTest(unittest.TestCase):
    def tearDown(self):
        hermes_plugin._MUST_ASK.clear()

    def test_a_guessed_dose_becomes_the_question(self):
        hermes_plugin._MUST_ASK["s2"] = (["Nurofen pre deti Jahoda", "NUROFEN pre deti čapíky 60 mg"], "sk")
        out = hermes_plugin._check_claims("Pre dieťa s 15 kg je to zhruba 7,5 ml na jednu dávku.", "s2")
        self.assertNotIn("7,5 ml", out)
        self.assertIn("NUROFEN pre deti čapíky 60 mg", out)
        self.assertIn("ktorý liek máte doma", out)

    def test_the_wrong_question_becomes_the_right_one(self):
        # Told the weight, the model still asked for it; the medicine is what is open.
        hermes_plugin._MUST_ASK["s2"] = (["Nurofen pre deti Jahoda", "NUROFEN pre deti čapíky 60 mg"], "sk")
        out = hermes_plugin._check_claims("Koľko kg má dieťa?", "s2")
        self.assertIn("ktorý liek máte doma", out)
        self.assertIn("Nurofen pre deti Jahoda", out)

    def test_amounts_are_recognised(self):
        for reply in ("1 čapík", "2 Zäpfchen", "5 ml", "pol tablety", "60 mg"):
            self.assertTrue(doses.gives_dose(reply), reply)
        self.assertFalse(doses.gives_dose("Má dieťa 3 roky?"))


class OnlyTheLeafletsNumbersTest(unittest.TestCase):
    TABLE = "20-29 kg (6-9 rokov) 5 ml (zodpovedajúce 200 mg ibuprofénu) 3-krát 30-40 kg 7,5 ml"

    def tearDown(self):
        hermes_plugin._LEAFLET_NUMBERS.clear()

    def test_amounts_from_the_leaflet_pass(self):
        allowed = doses.numbers_in([self.TABLE])
        self.assertEqual(doses.invented_amounts("Podľa letáku 5 ml (200 mg), pri 30 kg 7.5 ml.", allowed), [])

    def test_a_worked_out_amount_is_not_said(self):
        hermes_plugin._LEAFLET_NUMBERS["s3"] = (doses.numbers_in([self.TABLE]), ["Nurofen pre deti 4% jahoda"], "sk")
        reply = "Pre 15 kg je to 7,5 mg na kilogram, teda 112,5 mg, čo je 2,8 ml sirupu."
        out = hermes_plugin._check_claims(reply, "s3")
        self.assertNotIn("2,8", out)
        self.assertIn("nenašla", out)
        self.assertIn("Nurofen pre deti 4% jahoda", out)

    def test_no_leaflet_means_no_amount(self):
        hermes_plugin._LEAFLET_NUMBERS["s3"] = (set(), [], "sk")
        self.assertIn("nenašla", hermes_plugin._check_claims("Dajte mu 5 ml.", "s3"))
        self.assertIsNone(hermes_plugin._check_claims("Dajte mu piť a sledujte teplotu.", "s3"))


class PerKilogramTest(unittest.TestCase):
    def test_a_dose_worked_out_per_kilogram_is_taken_out(self):
        reply = ("Podľa letáku: 1 čapík (60 mg) najviac 3-krát za 24 hodín. Maximálna dávka je 10 mg/kg, čo je pri "
                 "15 kg 150 mg (teda 2 a pol čapíka). Interval je aspoň 6 hodín.")
        out = hermes_plugin._check_claims(reply, "s1")
        self.assertNotIn("mg/kg", out)
        self.assertNotIn("2 a pol", out)
        self.assertIn("1 čapík (60 mg)", out)
        self.assertIn("Interval je aspoň 6 hodín.", out)

    def test_the_line_announcing_it_goes_too(self):
        reply = ("Čapíky sú od 6 kg.\n\nPre dieťa s 15 kg platí: Maximálna dávka je 10 mg/kg telesnej hmotnosti. "
                 "Interval je aspoň 6 hodín.")
        out = hermes_plugin._check_claims(reply, "s1")
        self.assertNotIn("platí", out)
        self.assertIn("Čapíky sú od 6 kg.", out)
        self.assertIn("Interval je aspoň 6 hodín.", out)

    def test_a_reply_without_it_is_left_alone(self):
        self.assertIsNone(hermes_plugin._check_claims("Podľa letáku 5 ml trikrát denne.", "s1"))


if __name__ == "__main__":
    unittest.main()
