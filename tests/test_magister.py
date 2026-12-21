"""Magister (Netherlands): the school's address, Magister's own sign-in steps (user name, then
password) with the code its page carries, the newest refresh token kept; grades, homework, tests,
absences and messages become the same school items as EduPage's, read only. A school that signs
parents in through another service is skipped with an explanation. A made-up Magister stands in
for the real one (shapes as the community describes them: nothing here comes from a real account)."""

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

from zizi_core import add_member, connect, credentials, school_accounts
import zizi_magister as mg

TODAY = date(2027, 3, 10)
SCRIPT = 'var x=1;n=["ab12","cd34","ef56"],["2","0","1"].map(function(t){return n[parseInt(t)]}).join("");'
LOGIN_PAGE = '<html><script src="js/account-3f2a.js"></script></html>'


def answer(body="", status=200, headers=()):
    raw = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    found = Message()
    for name, value in headers:
        found[name] = value
    if status >= 300:
        return urllib.error.HTTPError("https://magister.net", status, "x", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeMagister:
    def __init__(self, external=False):
        self.calls, self.challenge, self.issued, self.refresh_valid, self.external = [], None, 0, set(), external

    def tokens(self):
        self.issued += 1
        self.refresh_valid = {f"RT{self.issued}"}
        return answer({"access_token": f"AT{self.issued}", "refresh_token": f"RT{self.issued}", "expires_in": 3600})

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        body = request.data.decode() if request.data else ""
        self.calls.append((request.get_method(), url.hostname, url.path))
        if url.hostname == "accounts.magister.net":
            if url.path == "/connect/authorize":
                assert (query["client_id"], query["redirect_uri"]) == (mg.CLIENT_ID, mg.REDIRECT)
                assert query["acr_values"] == "tenant:verzonnen.magister.net"
                self.challenge = query["code_challenge"]
                return answer("", 302, [("Location", "/account/login?sessionId=S1&returnUrl=%2Fconnect%2Fauthorize%2Fcallback%3Fx%3D1"),
                                        ("Set-Cookie", "XSRF-TOKEN=XS%3D1; Path=/")])
            if url.path == "/account/login":
                return answer(LOGIN_PAGE)
            if url.path == "/account/js/account-3f2a.js":
                return answer(SCRIPT)
            if url.path.startswith("/challenges/"):
                sent = json.loads(body)
                assert request.get_header("X-xsrf-token") == "XS=1"
                assert (sent["authCode"], sent["sessionId"], sent["returnUrl"]) == ("ef56ab12cd34", "S1", "/connect/authorize/callback?x=1")
                if url.path == "/challenges/username":
                    assert sent["username"] == "ouder.voorbeeld"
                    if self.external:
                        return answer({"action": "external", "redirectURL": "https://login.example-idp.test/authorize"})
                    return answer({"action": "password", "error": None})
                if sent["password"] != "geheim-1":
                    return answer({"error": "InvalidUsernameOrPassword"}, 400)
                return answer({"action": None, "redirectURL": "/connect/authorize/callback?x=1"})
            if url.path == "/connect/authorize/callback":
                return answer("", 302, [("Location", f"{mg.REDIRECT}#code=CODE-1&id_token=x&state=y")])
            if url.path == "/connect/token":
                form = dict(urllib.parse.parse_qsl(body))
                if form["grant_type"] == "refresh_token":
                    return self.tokens() if form["refresh_token"] in self.refresh_valid else answer({"error": "invalid_grant"}, 400)
                assert (form["code"], form["client_id"]) == ("CODE-1", mg.CLIENT_ID)
                digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
                assert digest.decode() == self.challenge
                return self.tokens()
        if url.hostname == "verzonnen.magister.net":
            assert request.get_method() == "GET"
            path = url.path.removeprefix("/api/")
            if path.startswith("bijlagen/"):
                assert request.get_header("Authorization") == f"Bearer AT{self.issued}"
                return answer("", 302, [("Location", "https://files.magister-blob.test/b1.txt?sig=x")])
            assert request.get_header("Authorization") == f"Bearer AT{self.issued}"
            if path == "account":
                return answer({"Persoon": {"Id": 500, "Roepnaam": "Ouder", "Achternaam": "Voorbeeld"},
                               "Groep": [{"Naam": "Ouder", "Privileges": [{"Naam": "Kinderen", "AccessType": ["Read"]}]}]})
            if path == "personen/500/kinderen":
                return answer({"Items": [{"Id": 901, "Roepnaam": "Sanne", "Achternaam": "Voorbeeld"},
                                         {"Id": 902, "Roepnaam": "Daan", "Achternaam": "Voorbeeld"}]})
            if path == "personen/901/cijfers/laatste":
                return answer({"items": [{"kolomId": 1, "omschrijving": "Hoofdstuk 3", "ingevoerdOp": "2027-03-08T12:00:00Z",
                                          "vak": {"code": "wi", "omschrijving": "wiskunde"}, "waarde": "7,5", "weegfactor": 2}]})
            if path == "personen/901/afspraken":
                assert query["status"] == "1"
                return answer({"Items": [
                    {"Id": 11, "Start": "2027-03-11T08:30:00Z", "InfoType": 1, "Inhoud": "<p>Opdracht 1 t/m 5</p>",
                     "Vakken": [{"Naam": "Engels"}], "Docenten": [{"Naam": "Docent Fictief"}]},
                    {"Id": 12, "Start": "2027-03-16T08:30:00Z", "InfoType": 2, "Inhoud": "Toets H2", "Vakken": [{"Naam": "biologie"}]},
                    {"Id": 13, "Start": "2027-03-12T08:30:00Z", "InfoType": 0, "Inhoud": None, "Vakken": [{"Naam": "wiskunde"}]}]})
            if path == "personen/901/absenties":
                return answer({"Items": [{"Id": 31, "Start": "2027-03-04T08:30:00Z", "Omschrijving": "Ziek", "Geoorloofd": True}]})
            if path == "berichten/mappen/alle":
                return answer({"items": [{"id": 7, "naam": "Postvak IN", "links": {"berichten": {"href": "/api/berichten/postvakin/berichten"}}}]})
            if path == "berichten/postvakin/berichten":
                return answer({"items": [
                    {"id": 41, "onderwerp": "Ouderavond", "afzender": {"naam": "Mentor Fictief"}, "verzondenOp": "2027-03-07T09:00:00Z",
                     "heeftBijlagen": True, "isGelezen": True, "links": {"self": {"href": "/api/berichten/berichten/41"}}},
                    {"id": 42, "onderwerp": "Schoolreis", "afzender": {"naam": "Mentor Fictief"}, "verzondenOp": "2027-03-08T09:00:00Z",
                     "heeftBijlagen": True, "isGelezen": False, "links": {"self": {"href": "/api/berichten/berichten/42"}}}]})
            if path == "berichten/berichten/41":
                return answer({"id": 41, "inhoud": "<p>Donderdag 19:30.</p>", "links": {"bijlagen": {"href": "/api/berichten/berichten/41/bijlagen"}}})
            if path == "berichten/berichten/41/bijlagen":
                return answer({"items": [{"id": 1, "naam": "agenda.txt", "links": {"download": {"href": "/api/bijlagen/1/download"}}}]})
            raise AssertionError(path)
        if url.hostname == "files.magister-blob.test":
            assert request.get_header("Authorization") is None
            return answer(b"Agenda ouderavond.")
        raise AssertionError(request.full_url)


class MagisterTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.sanne = add_member(self.conn, "Sanne", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, server, url="https://verzonnen.magister.net/", password="geheim-1"):
        return mg.add(self.conn, url, "ouder.voorbeeld", password, self.sanne, self.secrets, opener=server)

    def test_the_school_address_and_the_page_code(self):
        self.assertEqual(mg.school_host("Verzonnen"), "verzonnen.magister.net")
        self.assertEqual(mg.school_host("https://verzonnen.magister.net/magister/#/vandaag"), "verzonnen.magister.net")
        for wrong in ("", "accounts.magister.net", "evil.example.test"):
            with self.assertRaises(mg.MagisterError):
                mg.school_host(wrong)
        self.assertEqual(mg.auth_code(SCRIPT), "ef56ab12cd34")
        self.assertEqual(mg.auth_code('x={authCode:"00ff11"}'), "00ff11")
        with self.assertRaisesRegex(mg.MagisterError, "zmenila"):
            mg.auth_code("nothing here")

    def test_a_school_with_another_sign_in_is_explained_and_skipped(self):
        with self.assertRaisesRegex(mg.MagisterError, "prehliadača"):
            self.add(FakeMagister(external=True))
        self.assertEqual(mg.accounts(self.conn), [])

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(mg.MagisterError, "neprijal heslo"):
            self.add(FakeMagister(), password="fout")
        self.assertEqual(mg.accounts(self.conn), [])

    def test_the_login_finds_the_child_among_the_parents_children(self):
        account = self.add(FakeMagister())
        self.assertEqual((account["student"], account["url"], account["school"]), ("901", "verzonnen.magister.net", "verzonnen"))
        self.assertEqual(json.loads(credentials.get(f"magister.{account['id']}.device", self.secrets)), {"refresh": "RT1"})

    def test_everything_lands_with_the_child_and_nothing_unread_is_opened(self):
        server = FakeMagister()
        account = self.add(server)
        before = len(server.calls)
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            new, files = mg.sync_account(self.conn, account, "geheim-1", TODAY, server, self.secrets)
        later = server.calls[before:]
        self.assertNotIn("/challenges/password", {p for _, _, p in later})
        self.assertNotIn("/api/berichten/berichten/42", {p for _, _, p in later})
        self.assertEqual({m for m, h, _ in later if h == "verzonnen.magister.net"}, {"GET"})
        self.assertEqual(school_accounts.device(mg.SYSTEM, account, self.secrets), json.dumps({"refresh": "RT2"}))
        self.assertEqual((new, files), (6, 1))
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.sanne for k in rows.values() for r in k))
        self.assertEqual([r["text"] for r in rows["grade"]], ["Známka - wiskunde: 7,5 (Hoofdstuk 3, weging 2)"])
        self.assertEqual((rows["homework"][0]["due"], rows["homework"][0]["text"]), ("2027-03-11", "Engels: Opdracht 1 t/m 5"))
        self.assertEqual((rows["test"][0]["due"], rows["test"][0]["text"]), ("2027-03-16", "biologie: Toets H2"))
        self.assertEqual([r["text"] for r in rows["message"]], [
            "Absencia: Ziek (geoorloofd)", "Ouderavond: Donderdag 19:30.", "Schoolreis (s prílohou – otvorte v Magistri)"])
        self.assertEqual(self.conn.execute("SELECT text FROM school_attachments").fetchone()[0], "Agenda ouderavond.")

    def test_a_refused_renewal_signs_in_with_the_password(self):
        server = FakeMagister()
        account = self.add(server)
        server.refresh_valid = set()
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            mg.sync_account(self.conn, account, "geheim-1", TODAY, server, self.secrets)
        self.assertEqual(sum(1 for m, _, p in server.calls if (m, p) == ("POST", "/challenges/password")), 2)


if __name__ == "__main__":
    unittest.main()
