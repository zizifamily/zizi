"""Librus Synergia (Poland): a parent's account per child; the library's answers become the same
school items as EduPage's. A made-up Librus stands in for the real one."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

from zizi_core import add_member, connect, credentials, school
import zizi_librus as lib

TODAY = date(2027, 3, 10)


class FakeReader:
    def __init__(self, client):
        self.client = client

    def grades(self):
        return [NS(title="Matematyka", grade="4+", date="2027-03-08", href="g1", desc="Ułamki", category="Sprawdzian",
                   teacher="Anna Nowak"),
                NS(title="Historia", grade="5", date="2026-09-01", href="g0", desc="", category="", teacher="")]

    def homework(self, start, end):
        return [NS(lesson="Zadania 1-5 str. 40", teacher="Anna Nowak", subject="Matematyka", category="Zadanie",
                   task_date="2027-03-09 wtorek", completion_date="2027-03-12 piątek", href="h1")]

    def schedule(self, month):
        if month.month != 3:
            return {}
        return {15: [NS(title="Kartkówka z ułamków", subject="Matematyka", data={"Nauczyciel": "Anna Nowak"},
                        href="s1")],
                20: [NS(title="Wycieczka do muzeum", subject="unspecified", data={"Opis": "Zbiórka 8:00"}, href="s2")]}

    def announcements(self):
        return [NS(title="Zebranie z rodzicami", author="Dyrekcja", description="We  czwartek o 17:00.",
                   date="2027-03-07")]

    def messages(self):
        return [(NS(author="Anna Nowak", title="Wycieczka", date="2027-03-06 10:00:00", href="m1"), "Prosimy o zgodę.")]


def fake_login(username, password):
    if password != "tajne-heslo":
        raise lib.LibrusError("Librus neprijal meno alebo heslo.")
    return object()


class LibrusTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.ola = add_member(self.conn, "Ola", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaises(lib.LibrusError):
            lib.add(self.conn, "1234567u", "zle", self.ola, self.secrets, connect=fake_login)
        self.assertEqual(lib.accounts(self.conn), [])

    def test_school_news_land_with_the_child(self):
        account = lib.add(self.conn, "1234567u", "tajne-heslo", self.ola, self.secrets, connect=fake_login)
        self.assertEqual(credentials.get(f"librus.{account['id']}.password", self.secrets), "tajne-heslo")
        new = lib.sync_account(self.conn, account, "tajne-heslo", TODAY, connect=fake_login, reader=FakeReader)
        self.assertEqual(new, 6)   # the September grade is too old
        rows = {(r["kind"], r["text"][:12]): r for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertTrue(all(r["member_id"] == self.ola for r in rows.values()))
        grade = next(r for (k, _), r in rows.items() if k == "grade")
        self.assertEqual(school._grade(grade["text"]), ("Matematyka", "4+ (Ułamki – Sprawdzian)"))
        homework = next(r for (k, _), r in rows.items() if k == "homework")
        self.assertEqual(homework["due"], "2027-03-12")
        test = next(r for (k, _), r in rows.items() if k == "test")
        self.assertEqual((test["due"], test["text"]), ("2027-03-15", "Matematyka – Kartkówka z ułamków"))
        trip = next(r for (k, _), r in rows.items() if k == "event")
        self.assertEqual(trip["text"], "Udalosť: Wycieczka do muzeum – Zbiórka 8:00")
        texts = {r["text"] for (k, _), r in rows.items() if k == "message"}
        self.assertEqual(texts, {"Zebranie z rodzicami: We czwartek o 17:00.", "Wycieczka: Prosimy o zgodę."})
        # a second run adds nothing new
        self.assertEqual(lib.sync_account(self.conn, account, "tajne-heslo", TODAY, connect=fake_login,
                                          reader=FakeReader), 0)

    def test_removing_forgets_the_password(self):
        account = lib.add(self.conn, "1234567u", "tajne-heslo", self.ola, self.secrets, connect=fake_login)
        lib.remove(self.conn, account["id"], self.secrets)
        self.assertEqual(lib.accounts(self.conn), [])
        self.assertIsNone(credentials.get(f"librus.{account['id']}.password", self.secrets))


if __name__ == "__main__":
    unittest.main()
