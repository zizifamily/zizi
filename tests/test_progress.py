"""What the app shows while Zizi gathers what a question needs."""

import os
import tempfile
import unittest
from pathlib import Path

from zizi_app import progress
from zizi_core import add_member, connect, llm


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(os.path.join(tempfile.mkdtemp(), "zizi.db"))
        add_member(self.db, "Kamilka", "child")

    def test_each_source_is_named_and_thinking_comes_last(self):
        self.assertEqual(progress.steps(self.db, "Aké úlohy má Kamilka na zajtra?")[-1], progress.THINKING)
        self.assertIn("Pozerám do EduPage…", progress.steps(self.db, "Aké úlohy má Kamilka na zajtra?"))
        self.assertIn("Čítam Wikipédiu…", progress.steps(self.db, "Kto bol Milan Rastislav Štefánik?"))
        self.assertIn("Zisťujem počasie…", progress.steps(self.db, "Bude zajtra pršať?"))
        self.assertIn("Pozerám do kalendára…", progress.steps(self.db, "Čo máme v kalendári tento týždeň?"))
        self.assertEqual(progress.steps(self.db, "Ahoj", photos=1), ["Prezerám fotku…", progress.THINKING])


class VoiceModelTest(unittest.TestCase):
    def test_the_voice_route_is_read_from_hermes_config(self):
        config = Path(tempfile.mkdtemp()) / "config.yaml"
        config.write_text('model:\n  default: "main-model"\nplatforms:\n  api_server:\n    extra:\n      model_routes:\n'
                          '        # the fast one\n        zizi-voice:\n          model: "voice-model"\n')
        self.assertEqual(llm.voice_model(config), "voice-model")
        config.write_text('model:\n  default: "main-model"\n')
        self.assertIsNone(llm.voice_model(config))


if __name__ == "__main__":
    unittest.main()
