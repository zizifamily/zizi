"""Sharing an own-Claude change: only the code change leaves home, never the family's details."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zizi_app import share
from zizi_core import db, settings


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=Rodic Novak", "-c", "user.email=rodic@novak.sk", *args], cwd=cwd,
                   check=True, capture_output=True, text=True)


class ShareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q", "-b", "master")
        (self.repo / "zizi.py").write_text("print('ahoj')\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "start")
        git(self.repo, "checkout", "-qb", "claude/smeti")
        (self.repo / "smeti.py").write_text("REMINDER = 'piatok 17:00: vyniesť smeti'\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "Pripomienka smetí každý piatok", "-m", "Zizi v piatok o 17:00 pripomenie smeti.")
        git(self.repo, "checkout", "-q", "master")
        git(self.repo, "merge", "--no-ff", "-qm", "Zmena od vlastného Claude: claude/smeti", "claude/smeti")
        self.patch = mock.patch.object(share, "REPO", self.repo)
        self.patch.start()
        self.conn = db.connect(":memory:")
        self.conn.execute("INSERT INTO members (name, display_name, role, created_at) VALUES ('Filip', 'Filipko', 'child', '')")
        self.conn.execute("INSERT INTO member_contacts (member_id, kind, value, created_at, updated_at) "
                          "VALUES (1, 'mobile', '0903 111 222', '', '')")
        settings.put(self.conn, {"home.place": "Malinovo"})

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def commit(self):
        return share.applied()[0]["commit"]

    def test_applied_changes_are_listed_with_claudes_title(self):
        found = share.applied()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["title"], "Pripomienka smetí každý piatok")

    def test_only_the_code_change_and_description_go(self):
        sent = []
        url = share.send(self.commit(), "", "", self.conn, post=lambda p: sent.append(p) or "https://github.com/x/1")
        self.assertEqual(url, "https://github.com/x/1")
        payload = sent[0]
        self.assertIn("smeti.py", payload["diff"])
        self.assertNotIn("novak", str(payload).lower())          # no commit author names or e-mails
        self.assertEqual(payload["consent"], "GPL-3.0-or-later")
        self.assertEqual(share.prepare(self.commit(), self.conn)["shared"], url)   # remembered, not sent twice

    def check(self, line):
        return share.check(f"+++ b/x.py\n+{line}\n", self.conn, secrets=["tajne-heslo-123"])

    def test_the_familys_details_are_found(self):
        self.assertTrue(self.check("NAME = 'Filipko'"))
        self.assertTrue(self.check("call('0903 111 222')"))
        self.assertTrue(self.check("TOWN = 'Malinovo'"))
        self.assertTrue(self.check("TOKEN = 'tajne-heslo-123'"))
        self.assertTrue(self.check("HOST = '192.168.1.20'"))
        self.assertTrue(self.check("MAIL = 'mama@gmail.com'"))
        self.assertEqual(self.check("DAY = '2026-12-17'  # hello@zizifamily.com"), [])

    def test_a_change_with_family_details_is_not_sent(self):
        settings.put(self.conn, {"home.place": "piatok"})   # a word that is in the change
        with self.assertRaises(share.ShareError):
            share.send(self.commit(), "", "", self.conn, post=lambda p: self.fail("sent"))


if __name__ == "__main__":
    unittest.main()
