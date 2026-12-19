"""WebUntis (Germany, Austria): a login per child; homework, exams and messages become the same
school items as EduPage's, read only. A made-up WebUntis stands in for the real one."""

import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from zizi_core import add_member, connect, credentials
import zizi_webuntis as wu

TODAY = date(2027, 3, 10)


class FakeUntis:
    def __init__(self, parent=False):
        self.parent, self.calls = parent, []

    def __call__(self, request, timeout=None):
        url = request.full_url
        path = url.split("webuntis.com", 1)[-1].split("?")[0]
        self.calls.append(path)
        if url.startswith(wu.SEARCH):
            query = json.loads(request.data)["params"][0]["search"]
            schools = [{"server": "demo.webuntis.com", "loginName": "gym-muster", "displayName": "Gymnasium Musterstadt"}]
            return io.BytesIO(json.dumps({"result": {"schools": schools if "muster" in query.lower() else []}}).encode())
        if path == "/WebUntis/jsonrpc.do":
            body = json.loads(request.data)
            if body["method"] == "logout":
                return io.BytesIO(b'{"result": null}')
            ok = body["params"]["password"] == "geheim-123"
            answer = {"result": {"sessionId": "S1", "personType": 12 if self.parent else 5}} if ok else \
                     {"error": {"code": -8504, "message": "bad credentials"}}
            return io.BytesIO(json.dumps(answer).encode())
        assert "JSESSIONID=S1" in request.get_header("Cookie"), path
        if path == "/WebUntis/api/homeworks/lessons":
            if self.parent:
                raise __import__("urllib.error").error.HTTPError(url, 403, "no", {}, io.BytesIO(b""))
            return io.BytesIO(json.dumps({"data": {
                "homeworks": [{"id": 7, "lessonId": 1, "date": 20270309, "dueDate": 20270312, "text": "Buch S. 40 Nr. 3"}],
                "lessons": [{"id": 1, "subject": "Mathematik"}], "records": [{"homeworkId": 7, "teacherId": 2}],
                "teachers": [{"id": 2, "name": "Frau Beispiel"}]}}).encode())
        if path == "/WebUntis/api/exams":
            if self.parent:
                raise __import__("urllib.error").error.HTTPError(url, 403, "no", {}, io.BytesIO(b""))
            return io.BytesIO(json.dumps({"data": {"exams": [{"id": 9, "examType": "Schularbeit", "name": "Brüche",
                "subject": "Mathematik", "examDate": 20270315, "startTime": 800, "teachers": ["BEI"]}]}}).encode())
        if path == "/WebUntis/api/token/new":
            return io.BytesIO(b"eyJ.token.x")
        if path == "/WebUntis/api/rest/view/v1/messages":
            assert request.get_header("Authorization") == "Bearer eyJ.token.x"
            return io.BytesIO(json.dumps({"incomingMessages": [{"id": 5, "subject": "Elternabend",
                "contentPreview": "Am Donnerstag um 19 Uhr.", "sentDateTime": "2027-03-07T10:00",
                "sender": {"displayName": "Sekretariat"}}]}).encode())
        raise AssertionError(path)


class WebUntisTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.max = add_member(self.conn, "Max", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_school_from_an_address_or_a_name(self):
        self.assertEqual(wu.find_school("https://demo.webuntis.com/WebUntis/?school=gym-muster#/basic/login"),
                         ("demo.webuntis.com", "gym-muster", "gym-muster"))
        self.assertEqual(wu.find_school("Gymnasium Musterstadt", FakeUntis()),
                         ("demo.webuntis.com", "gym-muster", "Gymnasium Musterstadt"))
        with self.assertRaises(wu.WebUntisError):
            wu.find_school("Nirgendwo", FakeUntis())

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaises(wu.WebUntisError):
            wu.add(self.conn, "Gymnasium Musterstadt", "max.m", "falsch", self.max, self.secrets, FakeUntis())
        self.assertEqual(wu.accounts(self.conn), [])

    def test_homework_exams_and_messages_land_with_the_child(self):
        server = FakeUntis()
        account = wu.add(self.conn, "Gymnasium Musterstadt", "max.m", "geheim-123", self.max, self.secrets, server)
        self.assertEqual(credentials.get(f"webuntis.{account['id']}.password", self.secrets), "geheim-123")
        self.assertEqual(wu.sync_account(self.conn, account, "geheim-123", TODAY, server), 3)
        rows = {r["kind"]: r for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertTrue(all(r["member_id"] == self.max for r in rows.values()))
        self.assertEqual((rows["homework"]["due"], rows["homework"]["text"]), ("2027-03-12", "Buch S. 40 Nr. 3"))
        self.assertEqual(rows["homework"]["author"], "Frau Beispiel")
        self.assertEqual((rows["test"]["due"], rows["test"]["text"]), ("2027-03-15", "Schularbeit – Brüche (08:00)"))
        self.assertEqual(rows["message"]["text"], "Elternabend: Am Donnerstag um 19 Uhr.")
        self.assertNotIn("/WebUntis/api/rest/view/v1/messages/5", server.calls)   # never opened, never marked read

    def test_a_parent_login_still_gets_the_messages(self):
        server = FakeUntis(parent=True)
        account = wu.add(self.conn, "Gymnasium Musterstadt", "eltern", "geheim-123", self.max, self.secrets, server)
        self.assertEqual(wu.sync_account(self.conn, account, "geheim-123", TODAY, server), 1)


if __name__ == "__main__":
    unittest.main()
