"""Adservio (Romania): a parent's login per child, a code asked once and the Mac then remembered;
grades, homework and warnings become the same school items as EduPage's, read only. A made-up
Adservio stands in for the real one (shapes as the community describes them: nothing here comes
from a real account)."""

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date
from email.message import Message
from pathlib import Path

from zizi_core import add_member, connect, credentials, school_accounts
import zizi_adservio as ad

TODAY = date(2027, 3, 10)


def answer(body, status=200, headers=()):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    found = Message()
    for name, value in headers:
        found[name] = value
    if status >= 300:
        return urllib.error.HTTPError("https://www.adservio.ro", status, "no", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeAdservio:
    """Wants a code (by SMS, 4321) unless the remembered-device cookie comes along."""

    def __init__(self, captcha=False):
        self.captcha, self.calls, self.sent = captcha, [], []

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        assert url.hostname == "www.adservio.ro", url.hostname
        self.calls.append((request.get_method(), url.path))
        cookie = request.get_header("Cookie") or ""
        form = dict(urllib.parse.parse_qsl(request.data.decode(), keep_blank_values=True)) if request.data else {}
        if url.path == "/ro/auth":
            return answer(b"<html></html>", headers=[("Set-Cookie", "PHPSESSID=s1; path=/")])
        if url.path == "/api/v2/auth":
            assert "PHPSESSID=s1" in cookie and form["intent"] == "auth"
            if self.captcha:
                raise answer({"errors": [{"errorField": "recaptcha", "errorCode": "100"}]}, 400)
            if (form["uaUserName"], form["uaPassword"]) != ("parinte@example.ro", "parola-1"):
                raise answer({"errors": [{"errorField": "uaPassword", "errorCode": "101"}]}, 400)
            if "adsTfaDevice=trusted-1" in cookie:
                return answer({"atToken": "AT", "uaID": 900})
            if form["tfaResponse"]:
                assert form["tfaOptID"] == "sms-1" and form["tfaSave"] == "true"
                if form["tfaResponse"] != "4321":
                    raise answer({"errors": [{"errorField": "tfaResponse", "errorCode": "108"}]}, 400)
                return answer({"atToken": "AT", "uaID": 900},
                              headers=[("Set-Cookie", "adsTfaDevice=trusted-1; path=/; max-age=2592000")])
            raise answer({"errors": [{"errorField": "tfaOptID", "errorCode": "107"}]}, 400)
        if url.path == "/api/v2/auth/tfa_options":
            return answer({"data": [{"tfaOptID": "app-1", "tfaOptType": 3, "tfaOptHint": "aplicație"},
                                    {"tfaOptID": "sms-1", "tfaOptType": 1, "tfaOptHint": "07** *** 123"}]})
        if url.path == "/api/v2/auth/tfa_challenge":
            self.sent.append(form["tfaOptID"])
            return answer({"data": True})
        assert request.get_header("Authorization") == "Bearer AT", url.path
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/api/v2/parinti/elev":
            assert query["epID"] == "900"
            return answer({"data": [{"elev": {"elevID": 31, "elevPrenume": "Ioana", "elevNume": "Exemplu"}},
                                    {"elev": {"elevID": 32, "elevPrenume": "Andrei", "elevNume": "Exemplu"}}]})
        if url.path == "/api/v2/elevi/clase":
            return answer({"data": [{"clID": 5, "clNume": "a IV-a A", "asc": {"ascID": 20, "ascIsActiv": "0"}},
                                    {"clID": 7, "clNume": "a V-a B", "asc": {"ascID": 21, "ascIsActiv": "1"}}]})
        if url.path == "/api/v2/elevi/repartizare":
            assert (query["elevID"], query["clID"]) == ("31", "7")
            return answer({"data": [{"cmcMaterie": {"matNume": "Matematică"}, "note": [
                {"notaID": 1, "notaData": "2027-03-08", "notaValoare": "9", "ntNume": "Lucrare", "notaObs": "Fracții"},
                {"notaID": 2, "notaData": "2026-10-01", "notaValoare": "7"}]},
                {"cmcMaterie": {"matNume": "Muzică"}, "note": [
                    {"notaID": 3, "notaData": "2027-03-09", "notaValoare": "10", "type": {"scale": "calificative"}}]}]})
        if url.path == "/api/v2/teme":
            return answer({"data": [{"hwID": 11, "hwName": "Exerciții", "hwDescription": "<p>Pagina 40, 1-5</p>",
                                     "hwInsertDate": "2027-03-09 12:00:00", "hwDueDate": "2027-03-11",
                                     "materie": {"matNume": "Matematică"}}]})
        if url.path == "/api/v2/avertismente":
            assert query["ascID"] == "21" and query["_order"] == ">avtData"
            return answer({"data": [{"avtID": 4, "avtData": "2027-03-05", "avtTitlu": "Întârziere",
                                     "avtText": "A întârziat la prima oră."}]})
        raise AssertionError(url.path)


class AdservioTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.ioana = add_member(self.conn, "Ioana", "child")
        self.andrei = add_member(self.conn, "Andrei", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add_with_code(self, server, member, code="4321"):
        with self.assertRaises(school_accounts.CodeNeeded) as asked:
            ad.add(self.conn, "parinte@example.ro", "parola-1", member, self.secrets, opener=server)
        self.assertEqual(str(asked.exception), "07** *** 123")
        self.assertEqual(server.sent, ["sms-1"])   # SMS chosen before the app
        return ad.add(self.conn, "parinte@example.ro", "parola-1", member, self.secrets, code=code,
                      pending=asked.exception.pending, opener=server)

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaises(ad.AdservioError):
            ad.add(self.conn, "parinte@example.ro", "gresit", self.ioana, self.secrets, opener=FakeAdservio())
        self.assertEqual(ad.accounts(self.conn), [])

    def test_a_captcha_is_explained(self):
        with self.assertRaisesRegex(ad.AdservioError, "robot"):
            ad.add(self.conn, "parinte@example.ro", "parola-1", self.ioana, self.secrets, opener=FakeAdservio(True))

    def test_a_wrong_code_is_refused(self):
        with self.assertRaisesRegex(ad.AdservioError, "kód"):
            self.add_with_code(FakeAdservio(), self.ioana, code="0000")
        self.assertEqual(ad.accounts(self.conn), [])

    def test_the_code_is_asked_once_and_the_mac_is_remembered(self):
        server = FakeAdservio()
        ioana = self.add_with_code(server, self.ioana)
        self.assertEqual((ioana["student"], ioana["class"]), ("31", "a V-a B"))
        device = json.loads(credentials.get(f"adservio.{ioana['id']}.device", self.secrets))
        self.assertEqual(device["cookies"], {"adsTfaDevice": "trusted-1"})
        andrei = ad.add(self.conn, "parinte@example.ro", "parola-1", self.andrei, self.secrets, opener=server)
        self.assertEqual(andrei["student"], "32")   # the same login, the other child, no new code
        self.assertEqual(server.sent, ["sms-1"])

    def test_grades_homework_and_warnings_land_with_the_child(self):
        server = FakeAdservio()
        account = self.add_with_code(server, self.ioana)
        self.assertEqual(ad.sync_account(self.conn, account, "parola-1", TODAY, server, self.secrets), 4)
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.ioana for k in rows.values() for r in k))
        self.assertEqual([r["text"] for r in rows["grade"]],   # the October grade is too old
                         ["Známka - Matematică: 9 (Lucrare – Fracții)", "Známka - Muzică: FB"])
        self.assertEqual((rows["homework"][0]["due"], rows["homework"][0]["text"]), ("2027-03-11", "Exerciții: Pagina 40, 1-5"))
        self.assertEqual(rows["message"][0]["text"], "Întârziere: A întârziat la prima oră.")
        self.assertEqual(server.sent, ["sms-1"])   # no new code on a sync
        signed_in = [i for i, c in enumerate(server.calls) if c[1] == "/api/v2/auth"][-1]
        self.assertEqual({m for m, _ in server.calls[signed_in + 1:]}, {"GET"})   # only reads after the sign-in

    def test_a_forgotten_device_asks_the_parent_to_add_the_account_again(self):
        server = FakeAdservio()
        account = self.add_with_code(server, self.ioana)
        credentials.put({f"adservio.{account['id']}.device": None}, self.secrets)
        with self.assertRaisesRegex(ad.AdservioError, "nový kód"):
            ad.sync_account(self.conn, account, "parola-1", TODAY, server, self.secrets)


if __name__ == "__main__":
    unittest.main()
