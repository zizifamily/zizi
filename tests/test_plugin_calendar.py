"""Calendar writes the plugin does itself: after "áno" to Zizi's question, or "zapíš to do kalendára"."""

import sys
import types
import unittest

_stub = types.ModuleType("agent.memory_provider")
_stub.MemoryProvider = type("MemoryProvider", (), {})
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", _stub)

import hermes_plugin  # noqa: E402

TALK = [("user", "Babka príde na návštevu budúcu sobotu, 12. decembra, okolo obeda."),
        ("assistant", "To je pekné. Mám to zapísať do kalendára?")]


class CalendarFromTalkTest(unittest.TestCase):
    def test_the_event_comes_from_the_conversation(self):
        found = hermes_plugin.event_from_talk(TALK, "Martin", ask=lambda s, u: (
            'Tu je: {"title": "Návšteva babky", "when": "12. decembra", "people": [], "place": ""}'))
        self.assertEqual((found["title"], found["when"]), ("Návšteva babky", "12. decembra"))

    def test_nothing_without_an_event_or_a_model(self):
        self.assertIsNone(hermes_plugin.event_from_talk(TALK, "Martin", ask=lambda s, u: "{}"))
        self.assertIsNone(hermes_plugin.event_from_talk(TALK, "Martin", ask=lambda s, u: "neviem"))

        def down(system, user):
            raise OSError("ollama down")
        self.assertIsNone(hermes_plugin.event_from_talk(TALK, "Martin", ask=down))

    def test_yes_counts_only_after_a_calendar_question(self):
        self.assertTrue(hermes_plugin._asked_about_calendar(TALK))
        self.assertFalse(hermes_plugin._asked_about_calendar([("assistant", "Chceš počuť viac?")]))

    def test_a_claim_without_a_write_gets_a_notice(self):
        self.assertIn("nič nezapísala", hermes_plugin._check_claims("Zapísané do kalendára: sobota.", "s1"))
        self.assertIsNone(hermes_plugin._check_claims("Mám to zapísať do kalendára?", "s1"))


if __name__ == "__main__":
    unittest.main()
