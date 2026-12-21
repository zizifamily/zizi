"""Нові знання / NZ.UA (Ukraine): the login the class teacher gives, the token kept until it
expires; marks, homework, coming thematic works and missed lessons become the same school items
as EduPage's, read only. A made-up NZ.UA stands in for the real one (shapes as the community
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

from zizi_core import add_member, connect, credentials, school_accounts
import zizi_nzua as nz

TODAY = date(2027, 3, 10)
NOW = 1_804_000_000.0   # a made-up "now" for the token's expiry


def answer(body, status=200):
    raw = json.dumps(body, ensure_ascii=False).encode()
    if status >= 300:
        return urllib.error.HTTPError(nz.API, status, "x", Message(), io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status = status
    return response


DIARY = {"dates": [
    {"date": "2027-03-08", "calls": [
        {"call_id": 501, "call_number": 1, "subjects": [
            {"subject_name": "Алгебра", "room": "каб. 305",
             "lesson": [{"type": "Поточна", "mark": "10", "comment": ""},
                        {"type": "Зошит", "mark": "8", "comment": "охайно"}],
             "hometask": ["§ 12, вправи 3–5"], "distance_hometask_id": None}]},
        {"call_id": 502, "call_number": 2, "subjects": [
            {"subject_name": "Українська мова ", "lesson": [{"type": "Поточна", "mark": "н", "comment": ""}],
             "hometask": []}]}]},
    {"date": "2027-03-11", "calls": [
        {"call_id": 501, "call_number": 1, "subjects": [
            {"subject_name": "Алгебра", "lesson": [{"type": "Поточна", "mark": "", "comment": ""}], "hometask": []}]},
        {"call_id": 503, "call_number": 3, "subjects": [
            {"subject_name": "Історія України", "lesson": [{"type": "Тематична", "mark": "", "comment": ""}],
             "hometask": [], "distance_hometask_id": 7001}]}]}]}
MISSED = {"error_message": "", "missed_lessons": [
    {"lesson_date": "2027-03-08", "lesson_id": "9001", "lesson_number": "2", "subject": "Українська мова"}]}


class FakeNzua:
    def __init__(self):
        self.calls, self.issued, self.valid = [], 0, set()

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        body = json.loads(request.data.decode())
        self.calls.append((request.get_method(), url.path))
        assert url.hostname == "api-mobile.nz.ua", request.full_url
        if url.path == nz.LOGIN:
            if (body["username"], body["password"]) != ("batko.pryklad", "taiemne-1"):
                return answer({"error_message": "Введено невірний логін або пароль."})
            self.issued += 1
            self.valid = {f"AT{self.issued}"}
            return answer({"FIO": "Приклад Батько", "access_token": f"AT{self.issued}", "refresh_token": "RT",
                           "expires_token": int(NOW) + 3600, "error_message": "", "student_id": 4242,
                           "permissions": {"isuo_nzportal_children": ["nz", "nz_children"]}})
        if request.get_header("Authorization", "").removeprefix("Bearer ") not in self.valid:
            return answer({"name": "Unauthorized"}, 401)
        assert body["student_id"] == 4242
        if url.path == nz.DIARY:
            assert (body["start_date"], body["end_date"]) == ("2027-02-17", "2027-03-24")
            return answer(DIARY)
        if url.path == nz.MISSED:
            assert body["end_date"] == "2027-03-10"
            return answer(MISSED)
        raise AssertionError(url.path)


class NzuaTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.oksana = add_member(self.conn, "Oksana", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, server, password="taiemne-1"):
        return nz.add(self.conn, "batko.pryklad", password, self.oksana, self.secrets, opener=server)

    def sync(self, server, account, clock=lambda: NOW):
        return nz.sync_account(self.conn, account, "taiemne-1", TODAY, server, self.secrets, clock=clock)

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(nz.NzuaError, "neprijalo"):
            self.add(FakeNzua(), password="nevirno")
        self.assertEqual(nz.accounts(self.conn), [])

    def test_the_login_names_the_pupil_and_its_token_is_kept(self):
        account = self.add(FakeNzua())
        self.assertEqual((account["student"], account["school"], account["member_id"]), ("4242", "NZ.UA", self.oksana))
        kept = json.loads(credentials.get(f"nzua.{account['id']}.device", self.secrets))
        self.assertEqual((kept["token"], kept["student"]), ("AT1", "4242"))

    def test_everything_lands_with_the_child_without_signing_in_again(self):
        server = FakeNzua()
        account = self.add(server)
        before = len(server.calls)
        new = self.sync(server, account)
        self.assertNotIn(("POST", nz.LOGIN), server.calls[before:])
        self.assertEqual({p for _, p in server.calls}, {nz.LOGIN, nz.DIARY, nz.MISSED})   # nothing opened or changed
        self.assertEqual(new, 6)
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY ts, event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.oksana for k in rows.values() for r in k))
        self.assertEqual(sorted(r["text"] for r in rows["grade"]),
                         ["Známka - Алгебра: 10 (Поточна)", "Známka - Алгебра: 8 (Зошит, охайно)"])
        homework = {r["text"]: r["due"] for r in rows["homework"]}
        self.assertEqual(homework, {"Алгебра: § 12, вправи 3–5": "2027-03-11",
                                    "Історія України: online úloha – otvorte v NZ.UA (zadané 2027-03-11)": None})
        self.assertEqual([(r["due"], r["text"]) for r in rows["test"]], [("2027-03-11", "Історія України: Тематична")])
        self.assertEqual([r["text"] for r in rows["message"]], ["Absencia: Українська мова, 2. hodina"])
        self.assertEqual(self.sync(server, account), 0)   # the same items again are not new

    def test_an_expired_or_refused_token_signs_in_with_the_password(self):
        server = FakeNzua()
        account = self.add(server)
        self.sync(server, account, clock=lambda: NOW + 7200)          # expired: signed in first
        self.assertEqual(server.calls.count(("POST", nz.LOGIN)), 2)
        server.valid = set()                                           # NZ.UA forgot the token
        self.sync(server, account)
        self.assertEqual(server.calls.count(("POST", nz.LOGIN)), 3)
        self.assertEqual(json.loads(school_accounts.device(nz.SYSTEM, account, self.secrets))["token"], "AT3")


if __name__ == "__main__":
    unittest.main()
