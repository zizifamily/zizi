import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))
import configure_hermes  # noqa: E402


class ConfigureHermesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.hermes, self.data = root / "hermes", root / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def test_web_search_is_never_switched_off(self):
        # Hermes' "search" toolset holds web_search alone: disabling it took web search away.
        ours = yaml.safe_load((Path(configure_hermes.HERE) / "hermes" / "zizi.yaml").read_text())
        self.assertNotIn("search", ours["agent"]["disabled_toolsets"])
        self.assertNotIn("web", ours["agent"]["disabled_toolsets"])
        self.assertIn("web", ours["platform_toolsets"]["api_server"])

    def test_fresh_hermes_gets_everything_and_a_rerun_changes_nothing(self):
        done = configure_hermes.configure(self.hermes, self.data)
        self.assertEqual(done, ["config.yaml", "SOUL.md", "plugin", "API key"])
        key = (self.data / "app" / "hermes-api-key").read_text()
        self.assertIn(f"API_SERVER_KEY={key}", (self.hermes / ".env").read_text())
        for secret in (self.data / "app" / "hermes-api-key", self.hermes / ".env"):
            self.assertEqual(stat.S_IMODE(os.stat(secret).st_mode), 0o600)
        self.assertTrue((self.hermes / "plugins" / "zizi").is_symlink())
        self.assertEqual(configure_hermes.configure(self.hermes, self.data), [])

    def test_existing_settings_are_kept_and_backed_up(self):
        self.hermes.mkdir()
        (self.hermes / "config.yaml").write_text(yaml.safe_dump({"mine": 1, "model": {"other": "x"}}))
        configure_hermes.configure(self.hermes, self.data)
        config = yaml.safe_load((self.hermes / "config.yaml").read_text())
        self.assertEqual(config["mine"], 1)
        self.assertEqual(config["model"]["other"], "x")
        self.assertEqual(len(list((self.hermes / "backups").glob("config-pred-zizi-*.yaml"))), 1)

    def test_a_foreign_plugin_folder_is_left_alone(self):
        (self.hermes / "plugins" / "zizi").mkdir(parents=True)
        with self.assertRaises(SystemExit):
            configure_hermes.configure(self.hermes, self.data)
        self.assertTrue((self.hermes / "plugins" / "zizi").is_dir())


if __name__ == "__main__":
    unittest.main()
