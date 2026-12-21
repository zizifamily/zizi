"""The plugin keeps Zizi off the web where the family's own data answers."""

import sys
import types
import unittest

_stub = types.ModuleType("agent.memory_provider")
_stub.MemoryProvider = type("MemoryProvider", (), {})
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", _stub)

import hermes_plugin  # noqa: E402


class GuardTest(unittest.TestCase):
    def test_school_questions_do_not_search_the_web(self):
        hermes_plugin._TURN_TEXT["s1"] = "Aké úlohy má Kamilka na zajtra?"
        hermes_plugin._SCHOOL_TURN["s1"] = True   # the model read it as school (Zizi.prefetch)
        blocked = hermes_plugin._guard_tools("web_search", "s1")
        self.assertEqual(blocked["action"], "block")
        self.assertIn("EduPage", blocked["message"])
        self.assertEqual(hermes_plugin._guard_tools("zizi_find", "s1")["action"], "block")   # memory is all there
        self.assertIsNone(hermes_plugin._guard_tools("zizi_remember", "s1"))

    def test_a_school_word_the_model_read_otherwise_does_not_block(self):
        hermes_plugin._TURN_TEXT["s4"] = "Odpovedz po anglicky"
        hermes_plugin._SCHOOL_TURN["s4"] = False
        self.assertFalse(hermes_plugin._answered_at_home("s4"))

    def test_health_questions_stay_with_the_vetted_sources(self):
        hermes_plugin._TURN_TEXT["s3"] = "Mám horúčku 38,5, čo mám robiť?"
        self.assertIn("155", hermes_plugin._guard_tools("web_search", "s3")["message"])

    def test_other_questions_go_on_to_the_age_rules(self):
        hermes_plugin._TURN_TEXT["s2"] = "Aké sú otváracie hodiny Lidla v Malinove?"
        self.assertFalse(hermes_plugin._answered_at_home("s2"))


if __name__ == "__main__":
    unittest.main()
