"""Updates from GitHub: applied only when merged and tested; otherwise Zizi stays as it was."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zizi_app import updates

PASS = "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n"
FAIL = PASS.replace("assertTrue(True)", "assertTrue(False)")


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


def write(repo: Path, name: str, text: str, message: str):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.upstream = root / "upstream"
        self.upstream.mkdir()
        git(self.upstream, "init", "-q", "-b", "main")
        write(self.upstream, "tests/test_a.py", PASS, "first")
        write(self.upstream, "requirements.txt", "", "deps")
        self.home = root / "zizi"
        git(root, "clone", "-q", str(self.upstream), str(self.home))
        self.patches = [mock.patch.object(updates, "REPO", self.home),
                        mock.patch.object(updates, "TOOLS", root / "no-tools")]
        for p in self.patches:
            p.start()
        updates.STATE.update(checked=0.0, behind=0, changes=[], error="")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def head(self):
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.home, capture_output=True, text=True).stdout

    def test_a_tested_update_is_applied_and_keeps_own_changes(self):
        write(self.home, "own.txt", "the family's own change", "own claude")
        write(self.upstream, "new.txt", "new feature", "New feature")
        self.assertEqual(updates.check()["changes"], ["New feature"])
        updates.apply()
        self.assertTrue((self.home / "new.txt").exists())
        self.assertTrue((self.home / "own.txt").exists())
        self.assertEqual(updates.check()["behind"], 0)

    def test_failing_tests_leave_zizi_as_it_was(self):
        before = self.head()
        write(self.upstream, "tests/test_a.py", FAIL, "Broken")
        with self.assertRaises(updates.UpdateError):
            updates.apply()
        self.assertEqual(self.head(), before)
        self.assertEqual((self.home / "tests" / "test_a.py").read_text(), PASS)

    def test_a_conflict_with_own_changes_is_not_merged(self):
        write(self.home, "tests/test_a.py", PASS + "# ours\n", "own claude")
        before = self.head()
        write(self.upstream, "tests/test_a.py", PASS + "# theirs\n", "Upstream")
        with self.assertRaisesRegex(updates.UpdateError, "vlastného Clauda"):
            updates.apply()
        self.assertEqual(self.head(), before)

    def test_a_rewritten_history_is_followed_with_own_changes(self):
        # The public history was rewritten to take a private detail out of an old commit.
        write(self.upstream, "names.txt", "a real name", "names")
        git(self.home, "pull", "-q")
        write(self.home, "own.txt", "the family's own change", "own claude")
        with mock.patch.dict(os.environ, FILTER_BRANCH_SQUELCH_WARNING="1"):   # no 10 s warning pause
            git(self.upstream, "filter-branch", "-f", "--tree-filter",
                "[ -f names.txt ] && echo 'a made-up name' > names.txt || true", "main")
        write(self.upstream, "new.txt", "new feature", "New feature")
        self.assertEqual(updates.check()["changes"], ["New feature"])
        updates.apply()
        self.assertEqual((self.home / "names.txt").read_text().strip(), "a made-up name")
        self.assertTrue((self.home / "new.txt").exists())
        self.assertTrue((self.home / "own.txt").exists())
        self.assertEqual(updates.check()["behind"], 0)

    def test_without_a_source_there_is_nothing_to_update(self):
        git(self.home, "remote", "remove", "origin")
        self.assertEqual(updates.check()["error"], "no-source")


if __name__ == "__main__":
    unittest.main()
