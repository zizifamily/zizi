"""Side jobs follow Hermes' main model."""

import tempfile
import unittest
from pathlib import Path

from zizi_core.llm import FALLBACK, main_model


class MainModelTest(unittest.TestCase):
    def config(self, text: str) -> Path:
        path = Path(tempfile.mkdtemp()) / "config.yaml"
        path.write_text(text)
        return path

    def test_default_model_from_hermes_config(self):
        self.assertEqual(main_model(self.config('model:\n  default: "zizi-qwen3.8-27b"\n  provider: custom\n')),
                         "zizi-qwen3.8-27b")
        self.assertEqual(main_model(self.config("model: zizi-x\n")), "zizi-x")

    def test_fallback_when_config_is_missing_or_broken(self):
        self.assertEqual(main_model(Path("/nonexistent/config.yaml")), FALLBACK)
        self.assertEqual(main_model(self.config("model: [\n")), FALLBACK)
        self.assertEqual(main_model(self.config("agent:\n  x: 1\n")), FALLBACK)


class WithoutYamlTest(unittest.TestCase):
    """The Hermes plugin imports zizi_core.llm inside Hermes' own Python, which has no yaml:
    a failed import there leaves Zizi without family memory (it happened)."""

    def test_main_model_is_read_without_yaml(self):
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        config = Path(tempfile.mkdtemp()) / "config.yaml"
        config.write_text('model:\n  # a comment\n  default: "zizi-test-model"  # note\n  provider: custom\n')
        code = ("import sys; sys.modules['yaml'] = None; import zizi_core.llm as l; "
                f"print(l.main_model(__import__('pathlib').Path({str(config)!r})))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=Path(__file__).resolve().parent.parent)
        self.assertEqual(out.stdout.strip(), "zizi-test-model", out.stderr)
