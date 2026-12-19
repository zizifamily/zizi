"""e-KRÉTA (Hungary): a login per child; grades, homework, announced tests, notes and the
notice board become the same school items as EduPage's, read only. A made-up KRÉTA stands in."""

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date
from email.message import Message
from pathlib import Path

from zizi_core import add_member, connect, credentials
import zizi_kreta as kr

TODAY = date(2027, 3, 10)


class Answer(io.BytesIO):
    def __init__(self, body=b"", status=200, headers=None):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status, self.headers = status, Message()
        for name, value in (headers or []):
            self.headers[name] = value


class FakeKreta:
    def __init__(self):
        self.calls, self.revoked = [], []

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        self.calls.append((request.get_method(), url.hostname, url.path))
        cookie = request.get_header("Cookie") or ""
        form = dict(urllib.parse.parse_qsl(request.data.decode())) if request.data else {}
        if url.hostname == "idp.e-kreta.hu":
            if url.path == "/Account/Login":
                return Answer(b'<form><input name="__RequestVerificationToken" type="hidden" value="rvt-1" /></form>',
                              headers=[("Set-Cookie", "antiforgery=af1; path=/")])
            if url.path == "/account/login":
                assert "antiforgery=af1" in cookie and form["__RequestVerificationToken"] == "rvt-1"
                ok = (form["UserName"], form["Password"], form["InstituteCode"]) == ("72345678901", "titok-123", "klik012345001")
                return Answer(b"<html>ok</html>", headers=[("Set-Cookie", "idsrv=signed-in; path=/")] if ok else [])
            if url.path == "/connect/authorize/callback":
                query = dict(urllib.parse.parse_qsl(url.query))
                assert query["client_id"] == kr.CLIENT_ID and query["code_challenge_method"] == "S256"
                target = kr.REDIRECT + "?code=C0DE&state=x" if "idsrv=signed-in" in cookie else "/Account/Login"
                raise urllib.error.HTTPError(request.full_url, 302, "Found", Answer(headers=[("Location", target)]).headers,
                                             io.BytesIO(b""))
            if url.path == "/connect/token":
                assert form["code"] == "C0DE" and form["code_verifier"]
                return Answer({"access_token": "AT", "refresh_token": "RT", "expires_in": 1800})
            if url.path == "/connect/revocation":
                self.revoked.append(form["token"])
                return Answer(b"")
        assert url.hostname == "klik012345001.e-kreta.hu", url.hostname
        assert request.get_header("Authorization") == "Bearer AT" and request.get_header("Apikey")
        path = url.path.removeprefix("/ellenorzo/v3/")
        if path == "sajat/TanuloAdatlap":
            return Answer({"Nev": "Minta Bence", "IntezmenyNev": "Minta Általános Iskola"})
        if path == "sajat/Ertekelesek":
            return Answer([{"Uid": "g1", "Tantargy": {"Nev": "Matematika"}, "SzovegesErtek": "Jeles(5)",
                            "Tema": "Törtek", "Tipus": {"Leiras": "Évközi jegy"}, "ErtekeloTanarNeve": "Kiss Anna",
                            "KeszitesDatuma": "2027-03-08T09:15:00Z"}])
        if path == "sajat/HaziFeladatok":
            return Answer([{"Uid": "h1", "TantargyNeve": "Magyar nyelv", "Szoveg": "<p>Olvasd el a 3. fejezetet!</p>",
                            "HataridoDatuma": "2027-03-11T23:00:00Z", "FeladasDatuma": "2027-03-09T23:00:00Z",
                            "RogzitoTanarNeve": "Nagy Péter"}])
        if path == "sajat/BejelentettSzamonkeresek":
            return Answer([{"Uid": "t1", "TantargyNeve": "Történelem", "Temaja": "Árpád-kor",
                            "Modja": {"Leiras": "Témazáró dolgozat"}, "Datum": "2027-03-14T23:00:00Z",
                            "BejelentesDatuma": "2027-03-05T08:00:00Z", "RogzitoTanarNeve": "Szabó Éva"}])
        if path == "sajat/Feljegyzesek":
            return Answer([{"Uid": "n1", "Cim": "Szülői értekezlet", "Tartalom": "Csütörtökön 17 órakor.",
                            "KeszitoTanarNeve": "Kiss Anna", "KeszitesDatuma": "2027-03-07T10:00:00Z"}])
        if path == "sajat/FaliujsagElemek":
            return Answer([{"Uid": "f1", "Cim": "Régi hír", "Tartalom": "Lejárt.", "ErvenyessegVege": "2027-01-01T00:00:00Z"}])
        raise AssertionError(path)


class KretaTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.bence = add_member(self.conn, "Bence", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_school_code_from_the_code_or_the_address(self):
        self.assertEqual(kr.institute("klik012345001"), "klik012345001")
        self.assertEqual(kr.institute("https://klik012345001.e-kreta.hu/Adminisztracio/Login"), "klik012345001")
        for bad in ("", "https://idp.e-kreta.hu", "nie je kód!"):
            with self.assertRaises(kr.KretaError):
                kr.institute(bad)

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaises(kr.KretaError):
            kr.add(self.conn, "klik012345001", "72345678901", "rossz", self.bence, self.secrets, FakeKreta())
        self.assertEqual(kr.accounts(self.conn), [])

    def test_grades_homework_tests_and_notes_land_with_the_child(self):
        server = FakeKreta()
        account = kr.add(self.conn, "klik012345001", "72345678901", "titok-123", self.bence, self.secrets, server)
        self.assertEqual(account["school"], "Minta Általános Iskola")
        self.assertEqual(credentials.get(f"kreta.{account['id']}.password", self.secrets), "titok-123")
        self.assertEqual(kr.sync_account(self.conn, account, "titok-123", TODAY, server), 4)
        rows = {r["kind"]: r for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertTrue(all(r["member_id"] == self.bence for r in rows.values()))
        self.assertEqual(rows["grade"]["text"], "Známka - Matematika: Jeles(5) (Évközi jegy – Törtek)")
        self.assertEqual(rows["homework"]["text"], "Olvasd el a 3. fejezetet!")
        self.assertEqual(rows["homework"]["due"], "2027-03-12")   # midnight in Budapest, not 23:00 UTC
        self.assertEqual((rows["test"]["due"], rows["test"]["text"]),
                         ("2027-03-15", "Történelem: Témazáró dolgozat – Árpád-kor"))
        self.assertEqual(rows["message"]["text"], "Szülői értekezlet: Csütörtökön 17 órakor.")
        self.assertEqual(server.revoked, ["RT", "RT"])   # each sign-in given back
        self.assertTrue(all(method in ("GET", "POST") for method, _, _ in server.calls))
        self.assertFalse([c for c in server.calls if c[1].startswith("klik") and c[0] != "GET"])   # only reads


if __name__ == "__main__":
    unittest.main()
