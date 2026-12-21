"""Somtoday (Netherlands): the school found by name, Somtoday's own login page (user name, then
password), the newest refresh token kept; grades, homework, appointments, absences and messages
become the same school items as EduPage's, read only. A school that signs parents in only through
another service is skipped with an explanation. A made-up Somtoday stands in for the real one
(shapes as the community describes them: nothing here comes from a real account)."""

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
import zizi_somtoday as st

TODAY = date(2027, 3, 10)
LOGIN = st.LOGIN
SCHOOLS = [{"instellingen": [
    {"uuid": "aaaa-1111", "naam": "Verzonnen College", "plaats": "ZWOLLE", "oidcurls": []},
    {"uuid": "bbbb-2222", "naam": "Verzonnen College", "plaats": "DEVENTER", "oidcurls": []},
    {"uuid": "cccc-3333", "naam": "Proef Lyceum", "plaats": "ASSEN",
     "oidcurls": [{"omschrijving": "Microsoft", "url": "https://login.example-idp.test/x"}]}]}]
USERNAME_PAGE = ('<html><form id="id1" method="post" action="./?0-1.-panel-signInForm&amp;auth=A1">'
                 '<input type="hidden" name="id1_hf_0" value="">'
                 '<input type="text" name="usernameFieldPanel:usernameFieldPanel_body:usernameField" value="">'
                 '<a href="#" id="loginLink">Volgende</a></form></html>')
PASSWORD_PAGE = ('<html><form id="id2" method="post" action="./login?2-1.-passwordForm&amp;auth=A1">'
                 '<input type="hidden" name="id2_hf_0" value="">'
                 '<input type="password" name="passwordFieldPanel:passwordFieldPanel_body:passwordField">'
                 '{error}</form></html>')


def answer(body="", status=200, headers=()):
    raw = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    found = Message()
    for name, value in headers:
        found[name] = value
    if status >= 300:
        return urllib.error.HTTPError("https://somtoday.nl", status, "x", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeSomtoday:
    def __init__(self):
        self.calls, self.challenge, self.issued, self.refresh_valid = [], None, 0, set()

    def tokens(self):
        self.issued += 1
        self.refresh_valid = {f"RT{self.issued}"}
        return answer({"access_token": f"AT{self.issued}", "refresh_token": f"RT{self.issued}",
                       "somtoday_api_url": "https://api.somtoday.nl", "token_type": "Bearer", "expires_in": 3600})

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        form = dict(urllib.parse.parse_qsl(request.data.decode(), keep_blank_values=True)) if request.data else {}
        self.calls.append((request.get_method(), url.hostname, url.path))
        if url.hostname == "servers.somtoday.nl":
            return answer(SCHOOLS)
        if url.hostname == "inloggen.somtoday.nl":
            if url.path == "/oauth2/authorize":
                assert (query["client_id"], query["redirect_uri"]) == (st.CLIENT_ID, st.REDIRECT)
                self.challenge, self.tenant = query["code_challenge"], query["tenant_uuid"]
                return answer("", 302, [("Location", "https://inloggen.somtoday.nl/?auth=A1"),
                                        ("Set-Cookie", "production-authenticator-stickiness=ST1; Path=/")])
            if url.path == "/" and request.get_method() == "GET":
                if self.tenant == "cccc-3333":   # this school hands every parent to its own service
                    return answer("", 302, [("Location", "https://login.example-idp.test/authorize?x=1")])
                return answer("", 302, [("Location", "/login?auth=A1"), ("Set-Cookie", "JSESSIONID=J1; Path=/")])
            if url.path == "/login" and request.get_method() == "GET":
                assert "JSESSIONID=J1" in request.get_header("Cookie")
                step = url.query.split("&")[0]   # Wicket's page number: ./login?2&auth=…
                if step in ("2", "3"):
                    return answer(PASSWORD_PAGE.format(error='<span class="feedbackPanelERROR">Onjuist</span>'
                                                       if step == "3" else ""))
                return answer(USERNAME_PAGE)
            if url.path == "/" and request.get_method() == "POST":
                assert "0-1.-panel-signInForm" in url.query and "id1_hf_0" in form
                assert form["usernameFieldPanel:usernameFieldPanel_body:usernameField"] == "ouder.voorbeeld"
                return answer("", 302, [("Location", "./login?2&auth=A1")])
            if url.path == "/login" and request.get_method() == "POST":
                if form["passwordFieldPanel:passwordFieldPanel_body:passwordField"] != "geheim-1":
                    return answer("", 302, [("Location", "./login?3&auth=A1")])
                return answer("", 302, [("Location", f"{st.REDIRECT}?code=CODE-1&iss=https://somtoday.nl&state=x")])
            if url.path == "/oauth2/token":
                if form["grant_type"] == "refresh_token":
                    if form["refresh_token"] not in self.refresh_valid:
                        return answer({"error": "invalid_grant"}, 400)
                    return self.tokens()
                assert (form["code"], form["tenant_uuid"], form["client_id"]) == ("CODE-1", "aaaa-1111", st.CLIENT_ID)
                digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
                assert digest.decode() == self.challenge
                return self.tokens()
        if url.hostname == "api.somtoday.nl":
            assert request.get_header("Authorization") == f"Bearer AT{self.issued}"
            path = url.path.removeprefix("/rest/v1/")
            pupil = {"links": [{"id": 901}], "roepnaam": "Sanne"}
            if path == "leerlingen":
                return answer({"items": [{"links": [{"id": 901}], "roepnaam": "Sanne", "achternaam": "Voorbeeld"},
                                         {"links": [{"id": 902}], "roepnaam": "Daan", "achternaam": "Voorbeeld"}]})
            if path == "leerlingen/901/schoolgegevens":
                return answer({"instellingsnaam": "Verzonnen College", "leerjaar": 2})
            if path == "resultaten/huidigVoorLeerling/901":
                assert request.get_header("Range") == "items=0-99"
                return answer({"items": [
                    {"links": [{"id": 1}], "type": "Toetskolom", "geldendResultaat": "7,4", "datumInvoer": "2027-03-08T13:00:00.000+01:00",
                     "omschrijving": "Hoofdstuk 3", "weging": 2, "vak": {"naam": "wiskunde"}},
                    {"links": [{"id": 2}], "type": "PeriodeGemiddeldeKolom", "geldendResultaat": "7,0", "vak": {"naam": "wiskunde"}}]})
            if path == "studiewijzeritemafspraaktoekenningen":
                assert query["geenDifferentiatieOfGedifferentieerdVoorLeerling"] == "901"
                return answer({"items": [
                    {"links": [{"id": 11}], "datumTijd": "2027-03-11T00:00:00.000+01:00", "lesgroep": {"vak": {"naam": "Engels"}},
                     "studiewijzerItem": {"onderwerp": "Unit 4", "omschrijving": "Opdracht 1 t/m 5", "huiswerkType": "HUISWERK"}},
                    {"links": [{"id": 12}], "datumTijd": "2027-03-16T00:00:00.000+01:00", "lesgroep": {"vak": {"naam": "Biologie"}},
                     "studiewijzerItem": {"onderwerp": "Toets H2", "huiswerkType": "TOETS"}}]})
            if path == "studiewijzeritemdagtoekenningen":
                return answer({"items": []})
            if path == "afspraken":
                return answer({"items": [
                    {"links": [{"id": 21}], "afspraakType": {"naam": "Les"}, "titel": "wi - 2a", "beginDatumTijd": "2027-03-11T08:30:00.000+01:00"},
                    {"links": [{"id": 22}], "afspraakType": {"naam": "Activiteit"}, "titel": "Excursie Rijksmuseum",
                     "locatie": "Amsterdam", "beginDatumTijd": "2027-03-18T09:00:00.000+01:00",
                     "additionalObjects": {"leerlingen": {"items": [pupil]}}},
                    {"links": [{"id": 23}], "afspraakType": {"naam": "Activiteit"}, "titel": "Sportdag onderbouw",
                     "beginDatumTijd": "2027-03-19T09:00:00.000+01:00",
                     "additionalObjects": {"leerlingen": {"items": [{"links": [{"id": 902}]}]}}}]})
            if path == "absentiemeldingen":
                return answer({"items": [{"links": [{"id": 31}], "leerling": pupil, "beginDatumTijd": "2027-03-04T08:30:00.000+01:00",
                                          "absentieReden": {"omschrijving": "Ziek", "geoorloofd": True}},
                                         {"links": [{"id": 32}], "leerling": {"links": [{"id": 902}]},
                                          "absentieReden": {"omschrijving": "Te laat"}}]})
            if path == "boodschappen/conversaties":
                return answer({"items": [{"boodschappen": [
                    {"links": [{"id": 41}], "onderwerp": "Ouderavond", "inhoud": "<p>Donderdag 19:30.</p>",
                     "verzendDatum": "2027-03-07T10:00:00.000+01:00",
                     "additionalObjects": {"verzenderCorrespondent": {"naam": "Mentor Fictief"}},
                     "bijlages": [{"assemblyResults": [{"fileName": "agenda.txt", "sslUrl": "https://files.somtoday-cdn.test/a.txt"}]}]}]}]})
            raise AssertionError(path)
        if url.hostname == "files.somtoday-cdn.test":
            assert request.get_header("Authorization") is None
            return answer(b"Agenda ouderavond.")
        raise AssertionError(request.full_url)


class SomtodayTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.sanne = add_member(self.conn, "Sanne", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, server, school="verzonnen college, zwolle", password="geheim-1"):
        return st.add(self.conn, school, "ouder.voorbeeld", password, self.sanne, self.secrets, opener=server)

    def test_the_school_is_found_by_name_and_place(self):
        with self.assertRaisesRegex(st.SomtodayError, "ZWOLLE|Zwolle"):
            self.add(FakeSomtoday(), school="Verzonnen")
        with self.assertRaisesRegex(st.SomtodayError, "nepozná"):
            self.add(FakeSomtoday(), school="Neexistujúca škola")
        self.assertEqual(st.find_school("Proef Lyceum", FakeSomtoday())["uuid"], "cccc-3333")

    def test_a_school_with_only_its_own_sign_in_is_explained_and_skipped(self):
        with self.assertRaisesRegex(st.SomtodayError, "prehliadač"):
            self.add(FakeSomtoday(), school="Proef Lyceum")
        self.assertEqual(st.accounts(self.conn), [])

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(st.SomtodayError, "neprijal"):
            self.add(FakeSomtoday(), password="fout")
        self.assertEqual(st.accounts(self.conn), [])

    def test_the_login_finds_the_child_among_the_parents_children(self):
        account = self.add(FakeSomtoday())
        self.assertEqual((account["student"], account["tenant"], account["school"], account["class"]),
                         ("901", "aaaa-1111", "Verzonnen College", "2"))
        self.assertEqual(json.loads(credentials.get(f"somtoday.{account['id']}.device", self.secrets)), {"refresh": "RT1"})

    def test_everything_lands_with_the_child_without_the_password(self):
        server = FakeSomtoday()
        account = self.add(server)
        before = len(server.calls)
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            new, files = st.sync_account(self.conn, account, "geheim-1", TODAY, server, self.secrets)
        self.assertNotIn("/login", {p for _, h, p in server.calls[before:] if h == "inloggen.somtoday.nl"})
        self.assertEqual(school_accounts.device(st.SYSTEM, account, self.secrets), json.dumps({"refresh": "RT2"}))
        self.assertEqual((new, files), (6, 1))
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.sanne for k in rows.values() for r in k))
        self.assertEqual([r["text"] for r in rows["grade"]], ["Známka - wiskunde: 7,4 (Hoofdstuk 3, weging 2)"])
        self.assertEqual((rows["homework"][0]["due"], rows["homework"][0]["text"]), ("2027-03-11", "Engels: Unit 4 – Opdracht 1 t/m 5"))
        self.assertEqual((rows["test"][0]["due"], rows["test"][0]["text"]), ("2027-03-16", "Biologie: Toets H2"))
        self.assertEqual([r["text"] for r in rows["event"]], ["Udalosť: Excursie Rijksmuseum (Amsterdam)"])
        self.assertEqual([r["text"] for r in rows["message"]], ["Absencia: Ziek (geoorloofd)", "Ouderavond: Donderdag 19:30."])
        self.assertEqual(self.conn.execute("SELECT text FROM school_attachments").fetchone()[0], "Agenda ouderavond.")
        self.assertEqual({m for m, h, _ in server.calls[before:] if h == "api.somtoday.nl"}, {"GET"})

    def test_a_refused_renewal_signs_in_with_the_password(self):
        server = FakeSomtoday()
        account = self.add(server)
        server.refresh_valid = set()
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            st.sync_account(self.conn, account, "geheim-1", TODAY, server, self.secrets)
        self.assertEqual(sum(1 for m, _, p in server.calls if (m, p) == ("POST", "/login")), 2)


if __name__ == "__main__":
    unittest.main()
