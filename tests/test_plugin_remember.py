"""\"Zapamätaj si to\" with nothing of its own: the plugin words what was just said and saves that."""

import sys
import types
import unittest

# The plugin imports only this base class from Hermes; a stand-in is enough here.
_stub = types.ModuleType("agent.memory_provider")
_stub.MemoryProvider = type("MemoryProvider", (), {})
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", _stub)

import hermes_plugin  # noqa: E402

TALK = [("user", "Má Bertka úlohu z matematiky?"), ("assistant", "Z matematiky nemá nič."),
        ("user", "Keď nemá úlohu z matematiky, pripomeň mi pozrieť papierové zošity."),
        ("assistant", "Budem ti pripomínať zošity pri každej otázke."),   # a rewording that drops the condition
        ("user", "Zapíš to."), ("assistant", "Dobre, zapíšem to.")]


class FormulateTest(unittest.TestCase):
    def test_the_persons_words_and_only_zizis_last_answer_are_used(self):
        seen = {}

        def ask(system, user):
            seen["user"] = user
            return "Keď Bertka nemá úlohu z matematiky, Zizi pripomenie Martinovi papierové zošity."

        fact = hermes_plugin.formulate_fact(TALK, "Martin", "Zapamätaj si.", ask=ask)
        self.assertEqual(fact, "Keď Bertka nemá úlohu z matematiky, Zizi pripomenie Martinovi papierové zošity.")
        self.assertIn("Martin: Keď nemá úlohu z matematiky", seen["user"])
        self.assertNotIn("pri každej otázke", seen["user"])
        self.assertIn("Zizi: Dobre, zapíšem to.", seen["user"])
        self.assertTrue(seen["user"].endswith("Martin (teraz): Zapamätaj si."))

    def test_nothing_is_saved_when_it_is_not_clear(self):
        self.assertIsNone(hermes_plugin.formulate_fact(TALK, "Martin", ask=lambda s, u: "NEVIEM"))
        self.assertIsNone(hermes_plugin.formulate_fact([], "Martin", ask=lambda s, u: "x" * 50))

        def down(system, user):
            raise OSError("Ollama is not running")
        self.assertIsNone(hermes_plugin.formulate_fact(TALK, "Martin", ask=down))


if __name__ == "__main__":
    unittest.main()
