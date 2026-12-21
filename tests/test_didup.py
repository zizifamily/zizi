"""Argo DidUP Famiglia (Italy): one parent login for several children, the newest refresh token
kept, and grades, absences, homework, reminders, the notice board with attachments, notes and
booked meetings as the same school items as EduPage's, read only. A made-up Argo stands in for
the real one (shapes as the community describes them: nothing here comes from a real account)."""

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
import zizi_didup as dd

TODAY = date(2027, 3, 10)
REDIRECT = dd.REDIRECT
DASHBOARD = {
    "pk": "SCHEDA-1",
    "voti": [{"pk": "V1", "datGiorno": "2027-03-08", "codCodice": "8+", "valore": 8.25, "codVotoPratico": "S",
              "desMateria": "Matematica", "descrizioneProva": "Verifica sulle frazioni", "docente": "Prof. Inventato"},
             {"pk": "V2", "datGiorno": "2027-03-05", "codCodice": "7½", "codVotoPratico": "N", "desMateria": "Storia"}],
    "appello": [{"pk": "A1", "codEvento": "A", "data": "2027-03-04", "descrizione": "Assenza",
                 "giustificata": "N", "daGiustificare": True}],
    "registro": [{"pk": "R1", "datGiorno": "2027-03-09", "materia": "Italiano", "docente": "Prof.ssa Finta",
                  "compiti": [{"compito": "Leggere pagine 40-45", "dataConsegna": "2027-03-11"}]}],
    "promemoria": [{"pk": "P1", "datGiorno": "2027-03-15", "desAnnotazioni": "Verifica di inglese",
                    "flgVisibileFamiglia": True},
                   {"pk": "P2", "datGiorno": "2027-03-20", "desAnnotazioni": "Uscita didattica al museo"},
                   {"pk": "P3", "datGiorno": "2027-03-21", "desAnnotazioni": "Solo per i docenti",
                    "flgVisibileFamiglia": False}],
    "bacheca": [{"pk": "B1", "data": "2027-03-07", "messaggio": "Circolare n. 12: sciopero", "categoria": "Circolari",
                 "autore": "Dirigente", "listaAllegati": [{"pk": "ALL-1", "nomeFile": "../circolare.txt"}]}],
    "noteDisciplinari": [{"pk": "N1", "datNota": "2027-03-02", "desNota": "Dimentica spesso il libro",
                          "docente": "Prof. Inventato"}],
}
MEETINGS = {"prenotazioni": [{"prenotazione": {"pk": "M1", "orarioPrenotazione": "16:30"},
                              "disponibilita": {"datDisponibilita": "2027-03-18", "desLuogoRicevimento": "Aula 3"},
                              "docente": {"desNome": "Paola", "desCognome": "Inventata"}}]}


def answer(body, status=200, headers=()):
    raw = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    found = Message()
    for name, value in headers:
        found[name] = value
    if status >= 300:
        return urllib.error.HTTPError("https://portaleargo.it", status, "x", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeArgo:
    """The SSO's redirects and consent page, the token endpoint (each renewal cancels the refresh
    token before), the family interface and a storage service for attachments."""

    def __init__(self):
        self.calls, self.refresh_valid, self.issued, self.challenge = [], set(), 0, None

    def tokens(self):
        self.issued += 1
        self.refresh_valid = {f"RT{self.issued}"}
        return answer({"access_token": f"AT{self.issued}", "refresh_token": f"RT{self.issued}", "expires_in": 3600})

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        form = dict(urllib.parse.parse_qsl(request.data.decode())) if request.data and url.hostname != "didattica.portaleargo.it" else {}
        self.calls.append((request.get_method(), url.hostname, url.path))
        if url.hostname == "auth.portaleargo.it" and url.path == "/oauth2/auth":
            if "consent_verifier" in query:
                return answer("", 302, [("Location", f"{REDIRECT}?code=CODE-1&state=x")])
            if "login_verifier" in query:
                return answer("", 302, [("Location", "https://www.portaleargo.it/auth/sso/consent?consent_challenge=CC1")])
            assert (query["client_id"], query["redirect_uri"], query["code_challenge_method"]) == (dd.CLIENT_ID, REDIRECT, "S256")
            self.challenge = query["code_challenge"]
            return answer("", 302, [("Location", "https://www.portaleargo.it/auth/sso/login?login_challenge=LC1"),
                                    ("Set-Cookie", "oauth2_csrf=C1; Path=/; HttpOnly")])
        if url.hostname == "www.portaleargo.it" and url.path == "/auth/sso/login":
            assert (form["challenge"], form["famiglia_customer_code"]) == ("LC1", "SC99999")
            if (form["username"], form["password"]) != ("genitore.esempio", "segreta-1"):
                return answer('<form method="post"><input name="username"><input type="password" name="password"></form>')
            return answer("", 302, [("Location", "https://auth.portaleargo.it/oauth2/auth?login_verifier=LV1"),
                                    ("Set-Cookie", "sso=S1; Domain=portaleargo.it; Path=/")])
        if url.path == "/auth/sso/consent":
            if request.get_method() == "GET":
                return answer('<html><form method="post" action="/auth/sso/consent">'
                              '<input type="hidden" name="challenge" value="CC1">'
                              '<input type="checkbox" name="grant_scope" value="openid">'
                              '<button type="submit" name="consent" value="Rifiuta">No</button>'
                              '<input type="submit" name="consent" value="Accetta"></form></html>')
            assert (form["challenge"], form["consent"], form["grant_scope"]) == ("CC1", "Accetta", "openid")
            assert "sso=S1" in request.get_header("Cookie")
            return answer("", 302, [("Location", "https://auth.portaleargo.it/oauth2/auth?consent_verifier=CV1")])
        if url.hostname == "auth.portaleargo.it" and url.path == "/oauth2/token":
            if form["grant_type"] == "refresh_token":
                if form["refresh_token"] not in self.refresh_valid:
                    return answer({"error": "invalid_grant"}, 400)
                return self.tokens()
            assert form["code"] == "CODE-1"
            digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            assert digest == self.challenge
            return self.tokens()
        if url.hostname == "didattica.portaleargo.it":
            path = url.path.removeprefix("/famiglia/api/")
            assert request.get_header("Authorization") == f"Bearer AT{self.issued}", path
            assert (request.get_header("Os-type"), request.get_header("Argo-client-version")) == ("WEB", dd.CLIENT_VERSION)
            body = json.loads(request.data) if request.data else {}
            token = request.get_header("X-auth-token")
            if path == "login":
                return answer({"success": True, "data": [
                    {"token": "T-GIULIA", "codMin": "SC99999", "opzioni": [{"chiave": "VOTI_GIUDIZI", "valore": True}]},
                    {"token": "T-MARCO", "codMin": "SC99999"}]})
            if path == "profilo":
                pupil = {"T-GIULIA": ("Giulia", "Esempio", "101", "2", "B"), "T-MARCO": ("Marco", "Esempio", "102", "5", "A")}[token]
                return answer({"success": True, "data": {"alunno": {"nome": pupil[0], "cognome": pupil[1], "pk": pupil[2]},
                                                         "scheda": {"classe": {"desDenominazione": pupil[3], "desSezione": pupil[4]}}}})
            assert token == "T-GIULIA", path
            if path == "dashboard/dashboard":
                assert json.loads(body["opzioni"]) == {"VOTI_GIUDIZI": True}
                return answer({"success": True, "data": {"dati": [DASHBOARD]}})
            if path == "ricevimento/load":
                assert body == {"pkScheda": "SCHEDA-1"}
                return answer({"success": True, "data": MEETINGS})
            if path == "famiglia/downloadallegatobacheca":
                assert body == {"uid": "ALL-1", "pkScheda": "SCHEDA-1"}
                return answer({"success": True, "url": "https://files.storage.test/circ.txt?sig=1"})
            raise AssertionError(path)
        if url.hostname == "files.storage.test":
            assert request.get_header("Authorization") is None   # Argo's tokens stay with Argo
            return answer(b"Sciopero del personale il 12 marzo.")
        raise AssertionError(request.full_url)


class DidupTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.giulia = add_member(self.conn, "Giulia", "child")
        self.marco = add_member(self.conn, "Marco", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, server, member, password="segreta-1", school="sc99999"):
        return dd.add(self.conn, school, "genitore.esempio", password, member, self.secrets, opener=server)

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(dd.DidupError, "neprijal"):
            self.add(FakeArgo(), self.giulia, password="sbagliata")
        self.assertEqual(dd.accounts(self.conn), [])

    def test_the_school_code_is_needed(self):
        with self.assertRaisesRegex(dd.DidupError, "kód školy"):
            self.add(FakeArgo(), self.giulia, school="https://")

    def test_one_parent_login_serves_both_children_by_name(self):
        server = FakeArgo()
        giulia, marco = self.add(server, self.giulia), self.add(server, self.marco)
        self.assertEqual((giulia["student"], giulia["class"], giulia["url"]), ("101", "2 B", "SC99999"))
        self.assertEqual(marco["student"], "102")
        self.assertEqual(json.loads(credentials.get(f"didup.{marco['id']}.device", self.secrets)), {"refresh": "RT2"})
        dd.remove(self.conn, giulia["id"], self.secrets)
        self.assertIsNone(credentials.get(f"didup.{giulia['id']}.password", self.secrets))
        self.assertIsNone(credentials.get(f"didup.{giulia['id']}.device", self.secrets))

    def test_a_sync_renews_without_the_password_and_keeps_the_newest_token(self):
        server = FakeArgo()
        account = self.add(server, self.giulia)
        before = len(server.calls)
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            dd.sync_account(self.conn, account, "segreta-1", TODAY, server, self.secrets)
        self.assertNotIn("/auth/sso/login", {p for _, _, p in server.calls[before:]})
        self.assertEqual(school_accounts.device(dd.SYSTEM, account, self.secrets), json.dumps({"refresh": "RT2"}))
        self.assertEqual(server.refresh_valid, {"RT2"})   # RT1 was cancelled by the renewal

    def test_a_refused_renewal_signs_in_again_with_the_password(self):
        server = FakeArgo()
        account = self.add(server, self.giulia)
        server.refresh_valid = set()
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            dd.sync_account(self.conn, account, "segreta-1", TODAY, server, self.secrets)
        self.assertEqual(sum(1 for _, _, p in server.calls if p == "/auth/sso/login"), 2)
        self.assertEqual(school_accounts.device(dd.SYSTEM, account, self.secrets), json.dumps({"refresh": "RT2"}))

    def test_everything_lands_with_the_child(self):
        server = FakeArgo()
        account = self.add(server, self.giulia)
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            new, files = dd.sync_account(self.conn, account, "segreta-1", TODAY, server, self.secrets)
        self.assertEqual((new, files), (9, 1))
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.giulia for k in rows.values() for r in k))
        self.assertEqual([r["text"] for r in rows["grade"]],
                         ["Známka - Matematica: 8+ (scritto – Verifica sulle frazioni)", "Známka - Storia: 7½ (orale)"])
        self.assertEqual((rows["homework"][0]["due"], rows["homework"][0]["text"]),
                         ("2027-03-11", "Italiano: Leggere pagine 40-45"))
        self.assertEqual((rows["test"][0]["due"], rows["test"][0]["text"]), ("2027-03-15", "Verifica di inglese"))
        self.assertEqual(sorted(r["text"] for r in rows["event"]),
                         ["Udalosť: Colloquio con Paola Inventata alle 16:30 – Aula 3",
                          "Udalosť: Uscita didattica al museo"])
        self.assertEqual(sorted(r["text"] for r in rows["message"]),
                         ["Absencia: Assenza – da giustificare", "Circolari: Circolare n. 12: sciopero",
                          "Nota disciplinare: Dimentica spesso il libro"])
        attachment = self.conn.execute("SELECT name, file, text FROM school_attachments").fetchone()
        self.assertEqual((attachment["name"], attachment["text"]), ("circolare.txt", "Sciopero del personale il 12 marzo."))
        self.assertTrue(attachment["file"].startswith(self.tmp.name))
        writes = {(m, p) for m, h, p in server.calls if h == "didattica.portaleargo.it" and m == "POST"}
        self.assertEqual({p.removeprefix("/famiglia/api/") for _, p in writes},   # reads asked for with POST, nothing else
                         {"login", "dashboard/dashboard", "ricevimento/load", "famiglia/downloadallegatobacheca"})


if __name__ == "__main__":
    unittest.main()
