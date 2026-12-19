"""Bakaláři: a parent's account per child; grades, homework, events and Komens go into the school
tables like EduPage's, read only. A made-up school server stands in for the real one."""

import io
import json
import tempfile
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from unittest import mock

from zizi_core import add_member, connect, credentials, school
import zizi_bakalari as bak
from zizi_bakalari import sync as bsync

TODAY = date(2027, 3, 10)
ANSWERS = {
    "/api/login": {"access_token": "tok", "token_type": "Bearer"},
    "/api/3/user": {"UserUID": "1234/abc", "FullName": "Malá Ema, 3.B", "SchoolOrganizationName": "ZŠ Vymyslená",
                    "UserType": "parents", "Class": {"Abbrev": "3.B"}},
    "/api/3/marks": {"Subjects": [{"Subject": {"Name": "Matematika"}, "Marks": [
        {"Id": "M1", "MarkDate": "2027-03-08T00:00:00+01:00", "MarkText": "2", "Caption": "Zlomky",
         "TypeNote": "písemka", "TeacherId": "U1", "IsPoints": False},
        {"Id": "M0", "MarkDate": "2026-09-01T00:00:00+01:00", "MarkText": "1", "Caption": "Staré"}]}]},
    "/api/3/homeworks": {"Homeworks": [{"ID": "H1", "DateStart": "2027-03-09T00:00:00+01:00",
                                         "DateEnd": "2027-03-11T00:00:00+01:00", "Content": "Str. 12/cv. 3",
                                         "Subject": {"Name": "Matematika"}, "Teacher": {"Name": "Nová Jana"},
                                         "Attachments": [{"Id": "A 1", "Name": "zadani.txt"}]}]},
    "/api/3/events/my": {"Events": [{"Id": "E1", "Title": "Výlet do ZOO", "Description": "<p>Svačina s sebou</p>",
                                     "Times": [{"StartTime": "2027-03-15T08:00:00+01:00"}]}]},
    "/api/3/komens/messages/received": {"Messages": [{"Id": "K1", "Title": "Třídní schůzky",
                                                      "Text": "<div>Ve čtvrtek v 17:00.</div>",
                                                      "SentDate": "2027-03-07T10:00:00+01:00",
                                                      "Sender": {"Name": "Nová Jana"}, "Attachments": []}]},
}


class FakeServer:
    def __init__(self, password="tajne-heslo"):
        self.password, self.calls = password, []

    def __call__(self, request, timeout=None):
        path = request.full_url.split("/bakaweb", 1)[1].split("?")[0]
        self.calls.append((request.get_method(), path))
        if path == "/api/login" and self.password.encode() not in request.data:
            raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, io.BytesIO(b"{}"))
        if path.startswith("/api/3/komens/attachment/"):
            return io.BytesIO(b"Spocitej priklady 1 az 5.")
        return io.BytesIO(json.dumps(ANSWERS[path]).encode())


class BakalariTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.ema = add_member(self.conn, "Ema", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_address_a_parent_copies(self):
        self.assertEqual(bak.clean_url("skola.cz/bakaweb/login"), "https://skola.cz/bakaweb")
        self.assertEqual(bak.clean_url("https://bakalari.skola.cz/next/dashboard.aspx"), "https://bakalari.skola.cz")

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaises(bak.BakalariError):
            bak.add(self.conn, "skola.cz/bakaweb", "rodic", "spatne", self.ema, self.secrets, FakeServer())
        self.assertEqual(bak.accounts(self.conn), [])

    def test_school_news_land_with_the_child(self):
        server = FakeServer()
        account = bak.add(self.conn, "skola.cz/bakaweb", "rodic", "tajne-heslo", self.ema, self.secrets, server)
        self.assertEqual(account["school"], "ZŠ Vymyslená")
        self.assertEqual(credentials.get(bak.password_key(account["id"]), self.secrets), "tajne-heslo")
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            new, files = bsync.sync_account(self.conn, account, "tajne-heslo", TODAY, server)
        self.assertEqual((new, files), (4, 1))   # the old grade is left out
        rows = {r["kind"]: r for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertTrue(all(r["member_id"] == self.ema for r in rows.values()))
        self.assertEqual(school._grade(rows["grade"]["text"]), ("Matematika", "2 (Zlomky – písemka)"))
        self.assertEqual(rows["homework"]["due"], "2027-03-11")
        self.assertEqual(rows["event"]["text"], "Udalosť: Výlet do ZOO – Svačina s sebou")
        self.assertEqual(rows["message"]["text"], "Třídní schůzky: Ve čtvrtek v 17:00.")
        self.assertEqual(self.conn.execute("SELECT text FROM school_attachments").fetchone()[0], "Spocitej priklady 1 az 5.")
        self.assertNotIn("POST", {m for m, p in server.calls if p != "/api/login" and "komens/messages" not in p})

    def test_removing_forgets_the_password(self):
        account = bak.add(self.conn, "skola.cz/bakaweb", "rodic", "tajne-heslo", self.ema, self.secrets, FakeServer())
        bak.remove(self.conn, account["id"], self.secrets)
        self.assertEqual(bak.accounts(self.conn), [])
        self.assertIsNone(credentials.get(bak.password_key(account["id"]), self.secrets))

    def test_only_a_child_can_own_an_account(self):
        parent = add_member(self.conn, "Jana", "parent")
        with self.assertRaises(bak.BakalariError):
            bak.add(self.conn, "skola.cz/bakaweb", "rodic", "tajne-heslo", parent, self.secrets, FakeServer())


if __name__ == "__main__":
    unittest.main()
