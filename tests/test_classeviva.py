"""ClasseViva (Spaggiari, Italy): a parent login that sees several children chooses one by name;
grades, the agenda, absences and the notice board become the same school items as EduPage's,
read only, and a notice is never opened (that would mark it as read). A made-up ClasseViva
stands in for the real one (shapes as the community describes them, nothing from a real account)."""

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date
from email.message import Message
from pathlib import Path
from unittest import mock

from zizi_core import add_member, connect, credentials
import zizi_classeviva as cv

TODAY = date(2027, 3, 10)
CHOICES = [{"cid": "SC1", "ident": "G1234567A", "name": "ELENA ESEMPIO", "school": "IC Inventato"},
           {"cid": "SC1", "ident": "G7654321B", "name": "TOMMASO ESEMPIO", "school": "IC Inventato"}]


def answer(body, status=200):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    found = Message()
    if status >= 400:
        return urllib.error.HTTPError("https://web.spaggiari.eu", status, "no", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeClasseViva:
    def __init__(self, choices=CHOICES):
        self.choices, self.calls, self.logins = choices, [], []

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        assert url.hostname == "web.spaggiari.eu"
        assert (request.get_header("User-agent"), request.get_header("Z-dev-apikey")) == (cv.APP_AGENT, cv.APP_IDENTIFIER)
        path = url.path.removeprefix("/rest/v1/")
        self.calls.append((request.get_method(), path))
        if path == "auth/login":
            body = json.loads(request.data)
            self.logins.append(body)
            if (body["uid"], body["pass"]) != ("genitore.prova", "parola-1"):
                raise answer({"statusCode": 422, "error": "422 Unprocessable Entity", "info": "username or password not valid"}, 422)
            if not self.choices:
                return answer({"ident": "G1234567A", "firstName": "ELENA", "lastName": "ESEMPIO", "token": "TK-A"})
            if not body.get("ident"):
                return answer({"requestedAction": "choose", "choices": self.choices, "message": "scegli"})
            assert body["ident"] == "G1234567A"
            return answer({"ident": "G1234567A", "firstName": "ELENA", "lastName": "ESEMPIO", "token": "TK-A"})
        assert request.get_header("Z-auth-token") == "TK-A", path
        assert path.startswith("students/1234567/"), path
        path = path.removeprefix("students/1234567/")
        if path == "card":
            return answer({"statusCode": 403}, 403)   # a parent has no card of their own
        if path == "grades":
            return answer({"grades": [
                {"evtId": 11, "evtDate": "2027-03-08", "displayValue": "6½", "decimalValue": 6.5,
                 "subjectDesc": "MATEMATICA", "componentDesc": "Scritto", "notesForFamily": "Frazioni", "canceled": False},
                {"evtId": 12, "evtDate": "2027-03-01", "displayValue": "4", "subjectDesc": "STORIA", "canceled": True}]})
        if path == "agenda/all/20270224/20270509":
            return answer({"agenda": [
                {"evtId": 21, "evtCode": "AGHW", "evtDatetimeBegin": "2027-03-11T08:00:00+01:00",
                 "notes": "Esercizi pag. 12", "subjectDesc": "INGLESE", "authorName": "BIANCHI ANNA"},
                {"evtId": 22, "evtCode": "AGNT", "evtDatetimeBegin": "2027-03-16T09:00:00+01:00",
                 "notes": "Verifica di geometria", "subjectDesc": "MATEMATICA"},
                {"evtId": 23, "evtCode": "AGNT", "evtDatetimeBegin": "2027-03-19T00:00:00+01:00",
                 "notes": "Uscita al teatro", "isFullDay": True}]})
        if path == "absences/details":
            return answer({"events": [{"evtId": 31, "evtCode": "ABR0", "evtDate": "2027-03-03", "isJustified": False}]})
        if path == "noticeboard":
            return answer({"items": [
                {"pubId": 41, "evtCode": "CF", "pubDT": "2027-03-07T10:00:00+01:00", "readStatus": True,
                 "cntTitle": "Assemblea dei genitori", "cntCategory": "Circolari",
                 "attachments": [{"fileName": "assemblea.txt", "attachNum": 1}]},
                {"pubId": 42, "evtCode": "CF", "pubDT": "2027-03-09T10:00:00+01:00", "readStatus": False,
                 "cntTitle": "Gita di primavera", "cntCategory": "Circolari",
                 "attachments": [{"fileName": "gita.pdf", "attachNum": 1}]}]})
        if path == "noticeboard/attach/CF/41/1":
            return answer(b"Assemblea il 20 marzo alle 18.")
        raise AssertionError(path)


class ClasseVivaTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.elena = add_member(self.conn, "Elena", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(cv.ClasseVivaError, "not valid"):
            cv.add(self.conn, "genitore.prova", "sbagliata", self.elena, self.secrets, opener=FakeClasseViva())
        self.assertEqual(cv.accounts(self.conn), [])

    def test_the_child_is_chosen_by_name_among_the_identities(self):
        account = cv.add(self.conn, "genitore.prova", "parola-1", self.elena, self.secrets, opener=FakeClasseViva())
        self.assertEqual((account["student"], account["choice"], account["school"]), ("G1234567A", True, "IC Inventato"))
        self.assertEqual(credentials.get(f"classeviva.{account['id']}.password", self.secrets), "parola-1")
        other = add_member(self.conn, "Bruno", "child")
        with self.assertRaisesRegex(cv.ClasseVivaError, "TOMMASO"):
            cv.add(self.conn, "genitore.prova", "parola-1", other, self.secrets, opener=FakeClasseViva())

    def test_a_login_with_one_child_needs_no_choice(self):
        server = FakeClasseViva(choices=[])
        account = cv.add(self.conn, "genitore.prova", "parola-1", self.elena, self.secrets, opener=server)
        self.assertEqual((account["student"], account["choice"]), ("G1234567A", False))
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            cv.sync_account(self.conn, account, "parola-1", TODAY, server, self.secrets)
        self.assertNotIn("ident", {k for login in server.logins for k, v in login.items() if v})

    def test_everything_lands_with_the_child_and_nothing_is_opened(self):
        server = FakeClasseViva()
        account = cv.add(self.conn, "genitore.prova", "parola-1", self.elena, self.secrets, opener=server)
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            new, files = cv.sync_account(self.conn, account, "parola-1", TODAY, server, self.secrets)
        self.assertEqual((new, files), (7, 1))
        self.assertEqual(server.logins[-1]["ident"], "G1234567A")
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.elena for k in rows.values() for r in k))
        self.assertEqual([r["text"] for r in rows["grade"]], ["Známka - MATEMATICA: 6½ (scritto – Frazioni)"])
        self.assertEqual((rows["homework"][0]["due"], rows["homework"][0]["text"]), ("2027-03-11", "INGLESE: Esercizi pag. 12"))
        self.assertEqual((rows["test"][0]["due"], rows["test"][0]["text"]), ("2027-03-16", "MATEMATICA: Verifica di geometria"))
        self.assertEqual(rows["event"][0]["text"], "Udalosť: Uscita al teatro")
        self.assertEqual([r["text"] for r in rows["message"]],
                         ["Absencia: Ritardo – da giustificare", "Circolari: Assemblea dei genitori",
                          "Circolari: Gita di primavera (prílohy: gita.pdf – otvorte v ClasseViva)"])
        self.assertEqual(self.conn.execute("SELECT text FROM school_attachments").fetchone()[0], "Assemblea il 20 marzo alle 18.")
        self.assertEqual({m for m, p in server.calls if p != "auth/login"}, {"GET"})   # only reads
        self.assertFalse(any("read" in p for _, p in server.calls))   # no notice opened


if __name__ == "__main__":
    unittest.main()
