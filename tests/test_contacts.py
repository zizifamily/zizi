"""Behaviour contracts for family members' contacts, on a synthetic family."""

import unittest

from zizi_core import connect, contacts
from zizi_core.db import now


class ContactsTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        for name, role, relation in (("Jana", "parent", "mama"), ("Peter", "parent", "otec"), ("Ema", "child", "dcéra")):
            self.db.execute("INSERT INTO members (name, role, relation, created_at) VALUES (?, ?, ?, ?)",
                            (name, role, relation, now()))
        self.ids = {r["name"]: r["id"] for r in self.db.execute("SELECT id, name FROM members")}
        contacts.save(self.db, self.ids["Jana"], "mobile", None, "+421 900 111 222")
        contacts.save(self.db, self.ids["Jana"], "work", "Nemocnica", "Hlavná 5, Trnava")
        contacts.save(self.db, self.ids["Ema"], "school", "ZŠ Lipová", "Lipová 1, Trnava")

    def test_bad_number_and_email_are_refused(self):
        with self.assertRaises(contacts.ContactError):
            contacts.save(self.db, self.ids["Peter"], "mobile", None, "volaj mi")
        with self.assertRaises(contacts.ContactError):
            contacts.save(self.db, self.ids["Peter"], "email", None, "peter.at.example")

    def test_question_naming_a_member_gets_only_their_contacts(self):
        found = contacts.lines(self.db, "Aké je mamino číslo?")
        self.assertIn("Kontakty – Jana: mobil: +421 900 111 222; práca: Nemocnica, Hlavná 5, Trnava.", found)
        self.assertFalse(any("Ema" in line for line in found))
        self.assertEqual(contacts.lines(self.db, "Kam chodí Ema do školy?")[0],
                         "Kontakty – Ema: škola: ZŠ Lipová, Lipová 1, Trnava.")

    def test_unrelated_question_gets_nothing_and_archived_contact_is_gone(self):
        self.assertEqual(contacts.lines(self.db, "Aké bude zajtra počasie?"), [])
        self.assertIn("Nastavenia", contacts.lines(self.db, "Aké je Petrovo číslo?")[0])
        work = self.db.execute("SELECT id FROM member_contacts WHERE kind = 'work'").fetchone()[0]
        contacts.archive(self.db, work)
        self.assertNotIn("Nemocnica", " ".join(contacts.lines(self.db, "Kde robí Jana?")))


class ConcurrentMigrationTest(unittest.TestCase):
    def test_connections_opened_at_once_all_work_and_leave_no_lock(self):
        import tempfile
        import threading
        from pathlib import Path
        path = Path(tempfile.mkdtemp()) / "zizi.db"
        errors = []

        def open_one():
            try:
                connect(path).close()
            except Exception as exc:   # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=open_one) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        conn = connect(path)
        conn.execute("PRAGMA busy_timeout = 0")
        conn.execute("INSERT INTO members (name, role, created_at) VALUES ('X', 'child', ?)", (now(),))
