"""Parro (Dutch primary schools): ParnasSys' login form, the newest refresh token kept, the password
sent at most once per sync and never again after a refusal (ParnasSys locks accounts); the
children's announcements and calendar items, with their documents, become the same school items as
EduPage's, read only. A made-up Parro stands in for the real one (shapes as the community describes
them: nothing here comes from a real account)."""

import base64
import hashlib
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

import zizi_core
from zizi_core import add_member, connect, school_accounts
import zizi_parro as pa

TODAY = date(2027, 3, 10)
LOGIN_PAGE = ('<html><form action="./login?1-1.-signInForm" method="post"><input name="emailadres">'
              '<input type="password" name="wachtwoord"><input type="submit" name="aanmelden"></form>'
              '<form action="./zoek"><input name="q"></form></html>')


def answer(body="", status=200, headers=()):
    raw = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    found = Message()
    for name, value in headers:
        found[name] = value
    if status >= 300:
        return urllib.error.HTTPError("https://parro.com", status, "x", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


def me(number):
    return {"links": [{"rel": "self", "id": number}]}


class FakeParro:
    def __init__(self):
        self.calls, self.issued, self.refresh_valid, self.password = [], 0, set(), "geheim-1"

    def passwords_sent(self):
        return sum(1 for m, h, p in self.calls if (m, h, p) == ("POST", "inloggen.parnassys.net", "/idp/login"))

    def tokens(self):
        self.issued += 1
        self.refresh_valid = {f"RT{self.issued}"}
        return answer({"access_token": f"AT{self.issued}", "refresh_token": f"RT{self.issued}", "expires_in": 3600})

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        self.calls.append((request.get_method(), url.hostname, url.path))
        if url.hostname == "inloggen.parnassys.net":
            if url.path == "/idp/oauth2/authorize":
                assert (query["client_id"], query["redirect_uri"]) == (pa.CLIENT_ID, pa.REDIRECT)
                self.challenge, self.state = query["code_challenge"], query["state"]
                return answer("", 302, [("Location", "/idp/login?0"), ("Set-Cookie", "JSESSIONID=J1; Path=/idp")])
            if url.path == "/idp/login" and request.get_method() == "GET":
                assert "JSESSIONID=J1" in request.get_header("Cookie")
                return answer(LOGIN_PAGE)
            if url.path == "/idp/login":
                form = dict(urllib.parse.parse_qsl(request.data.decode()))
                assert url.query == "1-1.-signInForm" and form["aanmelden"] == "x"
                if (form["emailadres"], form["wachtwoord"]) != ("ouder@example.test", self.password):
                    return answer("", 302, [("Location", "/idp/login?2")])
                return answer("", 302, [("Location", f"{pa.REDIRECT}?code=CODE-1&state={self.state}")])
            if url.path == "/idp/oauth2/token":
                assert request.data == b""
                if query["grant_type"] == "refresh_token":
                    return self.tokens() if query["refresh_token"] in self.refresh_valid else answer({"error": "invalid_grant"}, 400)
                digest = base64.urlsafe_b64encode(hashlib.sha256(query["code_verifier"].encode()).digest()).rstrip(b"=")
                assert query["code"] == "CODE-1" and digest.decode() == self.challenge
                return self.tokens()
        if url.hostname == "rest-v2.parro.com":
            assert request.get_method() == "GET"
            assert request.get_header("Authorization") == f"Bearer AT{self.issued}"
            assert request.get_header("Parro-app-version") == pa.APP_VERSION
            path = url.path.removeprefix("/rest/v2")
            if path == "/account/me":
                assert request.get_header("Parro-authorization-role") is None
                return answer({"accountType": "GUARDIAN", "identity": {"guardians": [me(77)]}})
            assert request.get_header("Parro-authorization-role") == "GUARDIAN:77"
            if path == "/child":
                return answer({"items": [{**me(901), "firstname": "Sanne", "surname": "Voorbeeld"},
                                         {**me(902), "firstname": "Daan", "surname": "Voorbeeld"}]})
            if path == "/group":
                assert request.get_header("Range") == "items=0-49"
                return answer({"items": [{**me(5), "name": "Groep 4b", "childAvatars": [{"firstname": "Sanne"}]},
                                         {**me(6), "name": "Groep 7a", "childAvatars": [{"firstname": "Daan"}]}]})
            if path == "/event" and query["dtype"] == pa.ANNOUNCEMENTS:
                if query["group"] == "6":
                    return answer({"items": [{**me(70), "title": "Kamp groep 7", "contents": "Info volgt."}]})
                return answer({"items": [
                    {**me(50), "title": "Nieuwsbrief maart", "contents": "<p>Beste ouders, zie bijlage.</p>",
                     "createdAt": "2027-03-08T12:28:51.57+01:00", "owner": {"firstname": "Juf", "surname": "Fictief"},
                     "attachments": [
                         {"entries": [{"type": "SOURCE", "url": "https://cdn.parro-files.test/n/Nieuwsbrief.txt",
                                       "filename": "Nieuwsbrief.txt", "contentType": "text/plain"}]},
                         {"entries": [{"type": "THUMBNAIL", "url": "https://cdn.parro-files.test/t.jpg"},
                                      {"type": "SOURCE", "url": "https://cdn.parro-files.test/p.jpg", "contentType": "image/jpeg"}]}]}]})
            if path == "/event" and query["dtype"] == pa.CALENDAR:
                if query["group"] == "6":
                    return answer({"items": []})
                return answer({"items": [{**me(60), "calendarItem": {**me(61), "title": "Ouderavond", "location": "Aula",
                                                                     "startDate": "2027-03-18T19:30:00+01:00"}}]})
            raise AssertionError(path)
        if url.hostname == "cdn.parro-files.test":
            assert request.get_header("Authorization") is None
            assert url.path.endswith(".txt"), "photos are not downloaded"
            return answer(b"Nieuwsbrief maart.")
        raise AssertionError(request.full_url)


class ParroTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "zizi.db"
        self.conn = connect(self.path)
        self.sanne = add_member(self.conn, "Sanne", "child")
        self.daan = add_member(self.conn, "Daan", "child")
        self.secrets = Path(self.tmp.name) / "credentials.json"
        self.files = mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school")
        self.files.start()

    def tearDown(self):
        self.files.stop()
        self.conn.close()
        self.tmp.cleanup()

    def add(self, server, child=None, password="geheim-1"):
        return pa.add(self.conn, "ouder@example.test", password, child or self.sanne, self.secrets, opener=server)

    def sync(self, server):
        with mock.patch.object(zizi_core, "connect", lambda: connect(self.path)):
            return pa.sync(self.secrets, opener=server)

    def device(self, account):
        return json.loads(school_accounts.device(pa.SYSTEM, account, self.secrets) or "{}")

    def test_the_login_form_is_found_or_nothing_is_sent(self):
        self.assertEqual(pa.login_form(LOGIN_PAGE, "https://inloggen.parnassys.net/idp/login?0"),
                         "https://inloggen.parnassys.net/idp/login?1-1.-signInForm")
        with self.assertRaisesRegex(pa.ParroError, "neodoslalo"):
            pa.login_form('<form action="./x"><input name="emailadres"></form><input name="wachtwoord">', "https://x.test/")

    def test_a_refused_password_is_sent_once_and_not_kept(self):
        server = FakeParro()
        with self.assertRaises(pa.PasswordRefused):
            self.add(server, password="fout")
        self.assertEqual((server.passwords_sent(), pa.accounts(self.conn)), (1, []))

    def test_the_login_finds_the_child_and_everything_lands_without_the_password(self):
        server = FakeParro()
        account = self.add(server)
        self.assertEqual((account["student"], self.device(account)), ("901", {"refresh": "RT1"}))
        new, files = pa.sync_account(self.conn, account, "geheim-1", TODAY, server, self.secrets)
        self.assertEqual((new, files, server.passwords_sent()), (2, 1, 1))
        self.assertEqual(self.device(account), {"refresh": "RT2"})
        rows = {r["kind"]: r for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertEqual((rows["message"]["text"], rows["message"]["author"], rows["message"]["ts"]),
                         ("Nieuwsbrief maart: Beste ouders, zie bijlage.", "Juf Fictief", "2027-03-08T12:28"))
        self.assertEqual((rows["event"]["text"], rows["event"]["due"]), ("Udalosť: Ouderavond (Aula)", "2027-03-18"))
        self.assertTrue(all(r["member_id"] == self.sanne for r in rows.values()))
        self.assertEqual(self.conn.execute("SELECT name FROM school_attachments").fetchone()[0], "Nieuwsbrief.txt")
        self.assertEqual({m for m, h, _ in server.calls if h == "rest-v2.parro.com"}, {"GET"})

    def test_an_ended_sign_in_sends_the_password_once_for_all_children(self):
        server = FakeParro()
        sanne, daan = self.add(server), self.add(server, self.daan)
        self.assertEqual((sanne["student"], daan["student"]), ("901", "902"))
        server.refresh_valid = set()   # the 8 hours are over
        result = self.sync(server)
        self.assertEqual((result["problems"], server.passwords_sent()), ([], 3))
        self.assertEqual(self.device(sanne), self.device(daan))
        texts = {r[0] for r in self.conn.execute("SELECT text FROM school_events WHERE member_id = ?", (self.daan,))}
        self.assertEqual(texts, {"Kamp groep 7: Info volgt."})

    def test_a_password_refused_during_a_sync_stops_every_sign_in_until_added_again(self):
        server = FakeParro()
        sanne, daan = self.add(server), self.add(server, self.daan)
        server.refresh_valid, server.password = set(), "nieuw-wachtwoord"   # changed in Parro
        sent = server.passwords_sent()
        result = self.sync(server)
        self.assertEqual(server.passwords_sent(), sent + 1)
        self.assertEqual(len(result["problems"]), 2)
        self.assertEqual((self.device(sanne), self.device(daan)), ({"halted": True}, {"halted": True}))
        before = len(server.calls)
        result = self.sync(server)
        self.assertEqual(server.calls[before:], [])
        self.assertIn("pridajte účet", result["problems"][0])
        server.password = "nieuw-wachtwoord"
        self.add(server, self.daan, "nieuw-wachtwoord")   # the parent adds it again
        self.assertIn("refresh", self.device(sanne))


if __name__ == "__main__":
    unittest.main()
