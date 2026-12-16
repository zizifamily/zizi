"""The family's own Claude: changes from its worktrees are tested before they reach Zizi."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zizi_app import own_claude


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class OwnClaudeChangesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.repo = root / "zizi"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "master")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "Test")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_ok.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "start")
        self.tree = root / "worktree"
        git(self.repo, "worktree", "add", "-q", "-b", "claude/greeting", str(self.tree))
        patcher = mock.patch.object(own_claude, "REPO", self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def commit_in_tree(self, name: str, text: str) -> None:
        (self.tree / name).write_text(text)
        git(self.tree, "add", ".")
        git(self.tree, "commit", "-qm", f"add {name}")

    def test_a_worktree_with_commits_is_listed(self):
        self.commit_in_tree("hello.txt", "ahoj")
        [change] = own_claude.changes()
        self.assertEqual(change["branch"], "claude/greeting")
        self.assertEqual(len(change["commits"]), 1)
        self.assertFalse(change["unfinished"])

    def test_applying_merges_after_the_tests_pass(self):
        self.commit_in_tree("hello.txt", "ahoj")
        message = own_claude.apply("claude/greeting")
        self.assertIn("1", message)
        self.assertEqual((self.repo / "hello.txt").read_text(), "ahoj")

    def test_failing_tests_keep_the_change_out(self):
        self.commit_in_tree("tests/test_bad.py",
                            "import unittest\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.fail()\n")
        with self.assertRaisesRegex(ValueError, "Testy neprešli"):
            own_claude.apply("claude/greeting")
        self.assertFalse((self.repo / "tests" / "test_bad.py").exists())

    def test_unfinished_work_is_not_applied(self):
        self.commit_in_tree("hello.txt", "ahoj")
        (self.tree / "draft.txt").write_text("rozrobené")
        with self.assertRaisesRegex(ValueError, "ešte pracuje"):
            own_claude.apply("claude/greeting")

    def test_unknown_or_odd_branches_are_refused(self):
        for branch in ("master-not-a-tree", "--force", "../x", ""):
            with self.assertRaises(ValueError):
                own_claude.apply(branch)

    def test_setting_aside_keeps_the_work_in_an_archive_branch(self):
        self.commit_in_tree("hello.txt", "ahoj")
        (self.tree / "draft.txt").write_text("rozrobené")
        message = own_claude.set_aside("claude/greeting")
        self.assertIn("archive/claude-greeting-", message)
        self.assertFalse(self.tree.exists())
        self.assertEqual(own_claude.changes(), [])
        archived = git(self.repo, "branch", "--list", "archive/*").strip()
        self.assertIn("draft.txt", git(self.repo, "show", "--stat", archived.strip("* ")))


class OwnClaudeRunnerTest(unittest.TestCase):
    def test_not_signed_in_without_claude(self):
        with mock.patch.object(own_claude, "CLAUDE", Path("/nonexistent/claude")):
            self.assertFalse(own_claude.installed())
            self.assertFalse(own_claude.signed_in())

    def test_only_a_claude_ai_sign_in_counts(self):
        def status(out):
            return subprocess.CompletedProcess([], 0, stdout=out, stderr="")
        with mock.patch.object(own_claude, "installed", return_value=True), \
                mock.patch.object(own_claude, "_run") as run:
            run.return_value = status('{"loggedIn": true, "authMethod": "claude.ai"}')
            self.assertTrue(own_claude.signed_in())
            run.return_value = status('{"loggedIn": true, "authMethod": "oauth_token"}')
            self.assertFalse(own_claude.signed_in())

    def test_a_leftover_process_counts_as_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "own-claude.pid"
            with mock.patch.object(own_claude, "PID", pid_file):
                self.assertFalse(own_claude.OwnClaude().running)
                pid_file.write_text("999999999")
                self.assertFalse(own_claude.OwnClaude().running)


if __name__ == "__main__":
    unittest.main()
