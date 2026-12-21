"""uninstall.sh in a made-up home folder: it removes Zizi and only Zizi, and asks first."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "uninstall.sh"


def touch(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class UninstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        h = self.home
        touch(h / "Zizi/zizi_core/db.py")
        touch(h / "Zizi/data/zizi.db", "family")
        for tool in ("ollama/current/ollama", "uv/uv", "whisper/model", "speaker/model", "lego/lego", "frp/frpc"):
            touch(h / "opt" / tool)
        touch(h / "opt/something-else/keep")
        touch(h / ".hermes/config.yaml")
        touch(h / ".local/bin/hermes", f"exec {h}/.hermes/hermes-agent/bin/hermes")
        touch(h / ".local/bin/other-tool", "exec /usr/bin/true")
        touch(h / ".ollama/models/blob")
        touch(h / ".cache/huggingface/hub/models--mlx-community--whisper-large-v3-mlx/w")
        touch(h / ".cache/huggingface/hub/models--someone--else/w")
        touch(h / "Library/Logs/sk.zizi.app.log")
        touch(h / "Library/Logs/other.log")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_script(self, **answers: str) -> subprocess.CompletedProcess:
        h = self.home
        env = {"PATH": os.environ["PATH"], "HOME": str(h), "ZIZI_SKIP_SERVICES": "1",
               "ZIZI_HOME": str(h / "Zizi"), "ZIZI_DATA": str(h / "Zizi/data"),
               "ZIZI_TOOLS": str(h / "opt"), "HERMES_HOME": str(h / ".hermes"), **answers}
        # Its own session: no terminal to ask, as when nobody answers.
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True,
                              timeout=60, start_new_session=True, stdin=subprocess.DEVNULL)

    def test_nothing_without_a_yes(self) -> None:
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / "Zizi/data/zizi.db").exists())
        self.assertTrue((self.home / ".hermes").exists())
        self.assertTrue((self.home / "opt/ollama").exists())

    def test_everything_but_the_family_data(self) -> None:
        h = self.home
        result = self.run_script(ZIZI_UNINSTALL="1")       # data kept, Hermes and models go (the defaults)
        self.assertEqual(result.returncode, 0, result.stderr)
        kept = list(h.glob("Zizi-data-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0] / "zizi.db").read_text(), "family")
        self.assertIn(str(kept[0]), result.stdout)
        for path in ("Zizi", "opt/ollama", "opt/uv", "opt/whisper", "opt/speaker", "opt/lego", "opt/frp",
                     ".hermes", ".local/bin/hermes", ".ollama",
                     ".cache/huggingface/hub/models--mlx-community--whisper-large-v3-mlx",
                     "Library/Logs/sk.zizi.app.log"):
            self.assertFalse((h / path).exists(), path)
        for path in ("opt/something-else/keep", ".local/bin/other-tool",
                     ".cache/huggingface/hub/models--someone--else/w", "Library/Logs/other.log"):
            self.assertTrue((h / path).exists(), path)

    def test_delete_data_keep_hermes_and_models(self) -> None:
        h = self.home
        result = self.run_script(ZIZI_UNINSTALL="1", ZIZI_DELETE_DATA="1", ZIZI_DELETE_HERMES="0",
                                 ZIZI_DELETE_MODELS="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((h / "Zizi").exists())
        self.assertEqual(list(h.glob("Zizi-data-*")), [])
        self.assertTrue((h / ".hermes/config.yaml").exists())
        self.assertTrue((h / ".local/bin/hermes").exists())
        self.assertTrue((h / ".ollama/models/blob").exists())

    def test_a_folder_that_is_not_zizi_stays(self) -> None:
        h = self.home
        touch(h / "Documents/letter.txt")
        result = self.run_script(ZIZI_UNINSTALL="1", ZIZI_HOME=str(h / "Documents"),
                                 ZIZI_DATA=str(h / "Documents/data"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((h / "Documents/letter.txt").exists())

    def test_nothing_outside_the_home_folder(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "Zizi"
            touch(outside / "zizi_core/db.py")
            touch(outside / "data/zizi.db")
            result = self.run_script(ZIZI_UNINSTALL="1", ZIZI_DELETE_DATA="1", ZIZI_HOME=str(outside),
                                     ZIZI_DATA=str(outside / "data"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((outside / "data/zizi.db").exists())
            self.assertTrue((outside / "zizi_core/db.py").exists())


if __name__ == "__main__":
    unittest.main()
