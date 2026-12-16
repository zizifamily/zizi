"""Nightly backup: a whole, dated copy of the family's data; the oldest removed; failures recorded."""

import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from zizi_core import backup, db


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data, self.hermes, self.disk = root / "data", root / "hermes", root / "disk"
        self.data.mkdir()
        self.hermes.mkdir()
        self.disk.mkdir()
        conn = sqlite3.connect(self.data / "zizi.db")
        conn.execute("CREATE TABLE facts (text TEXT)")
        conn.execute("INSERT INTO facts VALUES ('Filip má rád palacinky')")
        conn.commit()
        conn.close()
        (self.data / "credentials.json").write_text("{}")
        (self.data / "school").mkdir()
        (self.data / "school" / "uloha.pdf").write_bytes(b"%PDF")
        (self.data / "voices").mkdir()
        (self.data / "voices" / "big.onnx").write_bytes(b"x" * 100)
        (root / "wikis").mkdir()
        (self.data / "wiki").symlink_to(root / "wikis")
        (self.hermes / "SOUL.md").write_text("Zizi")

    def tearDown(self):
        self.tmp.cleanup()

    def run_at(self, when, keep=14):
        return backup.run(self.disk / "Zizi", keep, data=self.data, hermes=self.hermes, now=when)

    def test_a_backup_holds_the_family_data_but_not_downloads(self):
        folder = self.run_at(datetime(2026, 12, 16, 3, 0))
        self.assertEqual(folder.name, "zizi-2026-12-16-0300")
        copy = sqlite3.connect(folder / "data" / "zizi.db")
        self.assertEqual(copy.execute("SELECT text FROM facts").fetchone()[0], "Filip má rád palacinky")
        copy.close()
        self.assertTrue((folder / "data" / "credentials.json").exists())
        self.assertTrue((folder / "data" / "school" / "uloha.pdf").exists())
        self.assertFalse((folder / "data" / "voices").exists())
        self.assertFalse((folder / "data" / "wiki").exists())
        self.assertTrue((folder / "hermes" / "SOUL.md").exists())
        self.assertTrue((self.disk / "Zizi" / "RESTORE.txt").exists())

    def test_only_the_newest_are_kept(self):
        for day in range(1, 6):
            self.run_at(datetime(2026, 12, day, 3, 0), keep=3)
        self.assertEqual([p.name for p in backup.backups(self.disk / "Zizi")],
                         ["zizi-2026-12-03-0300", "zizi-2026-12-04-0300", "zizi-2026-12-05-0300"])

    def test_an_unplugged_disk_is_an_error_the_parent_sees(self):
        with self.assertRaises(backup.BackupError):
            backup.run(Path(self.tmp.name) / "gone" / "Zizi", data=self.data, hermes=self.hermes)

    def test_nightly_once_a_day_after_the_hour(self):
        conn = db.connect(":memory:")
        self.assertFalse(backup.due(conn, datetime(2026, 12, 16, 4)))        # no disk chosen
        backup.set_config(conn, str(self.disk / "Zizi"), 7, 3)
        self.assertFalse(backup.due(conn, datetime(2026, 12, 16, 2)))
        self.assertTrue(backup.due(conn, datetime(2026, 12, 16, 3)))
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, '') "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (backup.LAST, "ok 2026-12-16 03:00 x"))
        self.assertFalse(backup.due(conn, datetime(2026, 12, 16, 23)))
        self.assertTrue(backup.due(conn, datetime(2026, 12, 17, 3)))

    def test_the_target_must_be_outside_zizi(self):
        conn = db.connect(":memory:")
        with self.assertRaises(backup.BackupError):
            backup.set_config(conn, "Zaloha", 7, 3)
        with self.assertRaises(backup.BackupError):
            backup.set_config(conn, str(backup.DATA / "zaloha"), 7, 3)


if __name__ == "__main__":
    unittest.main()
