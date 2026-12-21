"""iPasen / Séneca (Andalusia): a parent's login per child, a code asked once and the Mac then
remembered; graded activities, the agenda and messages become the same school items as
EduPage's, read only. A made-up Séneca stands in for the real one (shapes as the community
describes them: nothing here comes from a real account)."""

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
import zizi_ipasen as ip

TODAY = date(2027, 3, 10)
SONS = [{"fullname": "Lucía Ejemplo Prueba", "simpleName": "Lucía", "enrollment": 501, "centerCode": "41000001",
         "description": "CEIP Inventado", "course": "4º Primaria", "unity": "A"},
        {"fullname": "Pablo Ejemplo Prueba", "simpleName": "Pablo", "enrollment": 502, "centerCode": "41000001",
         "description": "CEIP Inventado", "course": "2º Primaria", "unity": "B"}]


def answer(body, status=200, headers=()):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    found = Message()
    for name, value in headers:
        found[name] = value
    if status >= 400:
        return urllib.error.HTTPError("https://seneca.juntadeandalucia.es", status, "no", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeSeneca:
    """Wants a code unless the device token is sent; the code is 123456."""

    def __init__(self, sons=SONS):
        self.sons, self.calls, self.logins = sons, [], []

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        assert url.hostname == "seneca.juntadeandalucia.es", url.hostname
        path = url.path.removeprefix("/api/public/")
        self.calls.append((request.get_method(), path))
        if path == "security/oauth/token":
            form = dict(urllib.parse.parse_qsl(request.data.decode()))
            self.logins.append(form)
            assert (form["grant_type"], form["scope"], form["client_id"]) == ("password", "PASENDROID", "ipasen")
            if (form["username"], form["password"]) != ("madre.ejemplo", "secreto-1"):
                raise answer({"success": False, "errors": [{"detail": "Usuario o clave incorrectos"}]}, 401)
            if form.get("2FactorAuthToken") == "DEVICE-1":
                return answer({"access_token": "AT"})
            if form.get("2FactorAuthToken") == "CHALLENGE-1" and form.get("2FactorAuthCode"):
                if form["2FactorAuthCode"] != "123456":
                    raise answer({"success": False, "errors": [{"detail": "Código incorrecto"}]}, 400)
                assert form["trustDevice"] == "true"
                return answer({"access_token": "AT", "twoFactorAuthToken": "DEVICE-1"})
            raise answer({"success": False, "data": {"twoFactorAuthToken": "CHALLENGE-1", "sendTo": "6** *** *12"},
                          "errors": [{"detail": "Se requiere segundo factor"}]}, 400)
        assert request.get_header("Authorization") == "Bearer AT", path
        query = dict(urllib.parse.parse_qsl(url.query))
        if path == "generales/info-session":
            return answer({"success": True, "data": {"sons": self.sons}})
        if path == "seguimiento/get-actividades-evaluables-criterios":
            assert query["enrollment"] == "501"
            return answer({"success": True, "data": [{"description": "2ª Evaluación", "subjects": [
                {"name": "Matemáticas", "activities": [
                    {"description_activity": "Fracciones", "descriptionCatacteva": "Prueba escrita",
                     "professor": "Ana Inventada", "start_date": "08/03/2027", "note": "8,5"},
                    {"description_activity": "Geometría", "descriptionCatacteva": "Examen",
                     "professor": "Ana Inventada", "start_date": "15/03/2027", "note": ""}]}]}]})
        if path == "generales/get-agenda":
            assert (query["initdate"], query["enddate"]) == ("2027-02-24", "2027-05-09")
            return answer({"success": True, "data": [
                {"initdate": "12/03/2027", "title": "Excursión al museo", "description": "Traer bocadillo",
                 "category": "Actividad", "enrollment": 501},
                {"initdate": "13/03/2027", "title": "Excursión de Pablo", "category": "Actividad", "enrollment": 502}]})
        if path == "mensajeria/get-comunicaciones":
            if query["page"] != "1":
                return answer({"success": True, "data": []})
            return answer({"success": True, "data": [
                {"id": 77, "date": "07/03/2027 10:00", "sender": "Tutora Inventada", "subject": "Reunión",
                 "body_message": "<p>El jueves a las 17:00.</p>", "enrollment": 501, "isread": False,
                 "attachments": [{"attachmentName": "convocatoria.txt", "url": "mensajeria/adjunto?id=9"}]},
                {"id": 77, "date": "07/03/2027 10:00", "sender": "Tutora Inventada", "subject": "Reunión",
                 "body_message": "<p>El jueves a las 17:00.</p>", "enrollment": 502}]})
        if path == "mensajeria/adjunto":
            return answer(b"Orden del dia: notas.")
        raise AssertionError(path)


class IpasenTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.lucia = add_member(self.conn, "Lucía", "child")
        self.pablo = add_member(self.conn, "Pablo", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add_with_code(self, server, member):
        with self.assertRaises(school_accounts.CodeNeeded) as asked:
            ip.add(self.conn, "madre.ejemplo", "secreto-1", member, self.secrets, opener=server)
        self.assertIn("6** *** *12", str(asked.exception))
        return ip.add(self.conn, "madre.ejemplo", "secreto-1", member, self.secrets, code="123456",
                      pending=asked.exception.pending, opener=server)

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaises(ip.IpasenError):
            ip.add(self.conn, "madre.ejemplo", "mal", self.lucia, self.secrets, opener=FakeSeneca())
        self.assertEqual(ip.accounts(self.conn), [])

    def test_a_wrong_code_can_be_typed_again(self):
        server = FakeSeneca()
        with self.assertRaises(school_accounts.CodeNeeded) as asked:
            ip.add(self.conn, "madre.ejemplo", "secreto-1", self.lucia, self.secrets, opener=server)
        with self.assertRaises(ip.IpasenError):
            ip.add(self.conn, "madre.ejemplo", "secreto-1", self.lucia, self.secrets, code="000000",
                   pending=asked.exception.pending, opener=server)
        self.assertEqual(ip.accounts(self.conn), [])
        ip.add(self.conn, "madre.ejemplo", "secreto-1", self.lucia, self.secrets, code="123456",
               pending=asked.exception.pending, opener=server)
        with self.assertRaises(ip.IpasenError):   # the pending sign-in is used up
            ip.add(self.conn, "madre.ejemplo", "secreto-1", self.lucia, self.secrets, code="123456",
                   pending=asked.exception.pending, opener=server)

    def test_the_code_is_asked_once_and_the_mac_is_remembered(self):
        server = FakeSeneca()
        lucia = self.add_with_code(server, self.lucia)
        self.assertEqual((lucia["student"], lucia["school"], lucia["class"]), ("501", "CEIP Inventado", "4º Primaria A"))
        self.assertEqual(credentials.get(f"ipasen.{lucia['id']}.device", self.secrets), "DEVICE-1")
        pablo = ip.add(self.conn, "madre.ejemplo", "secreto-1", self.pablo, self.secrets, opener=server)
        self.assertEqual(pablo["student"], "502")   # the same login, the other child, no new code
        self.assertEqual(len(ip.accounts(self.conn)), 2)
        ip.remove(self.conn, lucia["id"], self.secrets)
        self.assertIsNone(credentials.get(f"ipasen.{lucia['id']}.device", self.secrets))

    def test_a_child_not_named_like_any_of_the_login_is_refused(self):
        other = add_member(self.conn, "Tomás", "child")
        server = FakeSeneca()
        self.add_with_code(server, self.lucia)
        with self.assertRaises(ip.IpasenError):
            ip.add(self.conn, "madre.ejemplo", "secreto-1", other, self.secrets, opener=server)

    def test_only_a_child_can_own_an_account(self):
        parent = add_member(self.conn, "Marta", "parent")
        with self.assertRaises(ip.IpasenError):
            ip.add(self.conn, "madre.ejemplo", "secreto-1", parent, self.secrets, opener=FakeSeneca())

    def test_grades_exams_events_and_messages_land_with_the_child(self):
        server = FakeSeneca()
        account = self.add_with_code(server, self.lucia)
        with mock.patch("zizi_edupage.attachments.FILES_DIR", Path(self.tmp.name) / "school"):
            new, files = ip.sync_account(self.conn, account, "secreto-1", TODAY, server, self.secrets)
        self.assertEqual((new, files), (4, 1))
        rows = {r["kind"]: r for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertTrue(all(r["member_id"] == self.lucia for r in rows.values()))
        self.assertEqual(rows["grade"]["text"], "Známka - Matemáticas: 8,5 (Prueba escrita – Fracciones)")
        self.assertEqual(rows["grade"]["ts"], "2027-03-08T00:00")
        self.assertEqual((rows["test"]["due"], rows["test"]["text"]), ("2027-03-15", "Matemáticas: Examen – Geometría"))
        self.assertEqual((rows["event"]["due"], rows["event"]["text"]),
                         ("2027-03-12", "Udalosť: Excursión al museo: Traer bocadillo"))
        self.assertEqual(rows["message"]["text"], "Reunión: El jueves a las 17:00.")
        self.assertEqual(self.conn.execute("SELECT text FROM school_attachments").fetchone()[0], "Orden del dia: notas.")
        self.assertEqual(server.logins[-1].get("2FactorAuthToken"), "DEVICE-1")   # no code on a sync
        self.assertNotIn("2FactorAuthCode", server.logins[-1])
        self.assertEqual({m for m, p in server.calls if p != "security/oauth/token"}, {"GET"})   # only reads

    def test_a_forgotten_device_asks_the_parent_to_add_the_account_again(self):
        server = FakeSeneca()
        account = self.add_with_code(server, self.lucia)
        credentials.put({f"ipasen.{account['id']}.device": None}, self.secrets)
        with self.assertRaisesRegex(ip.IpasenError, "nový kód"):
            ip.sync_account(self.conn, account, "secreto-1", TODAY, server, self.secrets)


if __name__ == "__main__":
    unittest.main()
