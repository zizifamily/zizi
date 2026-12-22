"""LoPolis PRO (Slovenia): the parent's login, the one-time hop to the parents' app and its "ses"
cookie, kept until LoPolis refuses it; announced tests and absences become the same school items as
EduPage's, read only. A made-up LoPolis stands in for the real one (shapes as the community's code
describes them: nothing here comes from a real account)."""

import json
import tempfile
import unittest
import urllib.parse
from datetime import date
from email.message import Message
from pathlib import Path

from zizi_core import add_member, connect, credentials, school_accounts
import zizi_lopolis as lp

TODAY = date(2027, 3, 10)
ACTION = "7f" * 21
EVALUATIONS = {"ok": True, "value": {"futureEvaluations": [
    {"id": 41, "title": "Pisno preverjanje – ulomki", "subject": {"name": "Matematika"}, "date": "2027-03-15",
     "teacher": "Ana Novak"},
    {"title": "Govorni nastop", "subject": "Slovenščina", "date": "18. 3. 2027"}]}}
ABSENCES = {"summary": {"excusedHours": 2}, "items": [
    {"id": 9, "date": "2027-03-08", "subject": "Glasba", "hour": 3, "state": "opravičeno"},
    {"date": "2027-03-20", "subject": "Šport", "hour": 1}]}


def headers(**fields):
    found = Message()
    for name, value in fields.items():
        for one in value if isinstance(value, list) else [value]:
            found[name.replace("_", "-")] = one
    return found


class FakeLopolis:
    def __init__(self, login_status="ok"):
        self.login_status, self.calls, self.issued = login_status, [], 0
        self.valid = set()

    def __call__(self, method, url, body=None, sent=None):
        parts = urllib.parse.urlsplit(url)
        self.calls.append((method, parts.hostname, parts.path))
        assert parts.hostname.endswith("lopolispro.si"), url
        cookie = (sent or {}).get("Cookie", "")
        if parts.path == "/p/ajax_prijava":
            form = urllib.parse.parse_qs(body.decode())
            if form["geslo"] != ["skrivnost"]:
                return 200, headers(), json.dumps({"status": "error", "message": "Napačno geslo"}).encode()
            if self.login_status != "ok":
                return 200, headers(), json.dumps({"status": self.login_status, "data": {}}).encode()
            return 200, headers(Set_Cookie="lopolis_session=L1; path=/; HttpOnly"), b'{"status":"ok","data":{}}'
        if parts.path == "/webapp":
            assert "lopolis_session=L1" in cookie
            return 302, headers(Location="https://starsi.lopolispro.si/auth/otp/abc"), b""
        if parts.path == "/auth/otp/abc":
            self.issued += 1
            ses = f"S{self.issued}"
            self.valid = {ses}
            return 302, headers(Location="/", Set_Cookie=f"ses={ses}; Domain=.lopolispro.si; Path=/"), b""
        if not any(f"ses={s}" in cookie for s in self.valid):
            return 302, headers(Location="https://www.lopolispro.si/"), b""
        if parts.path == "/evaluations" and method == "GET":
            return 200, headers(), b'<script src="/_next/static/chunks/app/evaluations/page-1a2b.js"></script>'
        if parts.path == "/_next/static/chunks/app/evaluations/page-1a2b.js":
            return 200, headers(), (f'x=(0,r.createServerReference)("{ACTION}",r.callServer,void 0,'
                                    f'r.findSourceMapURL,"getEvaluations")').encode()
        if parts.path == "/evaluations" and method == "POST":
            assert sent["next-action"] == ACTION
            return 200, headers(), ('0:{"a":"$@1","f":"","b":"x"}\n1:' + json.dumps(EVALUATIONS)).encode()
        if parts.path == "/api/absences":
            return 200, headers(), json.dumps(ABSENCES).encode()
        return 404, headers(), b""


class LopolisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"
        self.conn = connect(Path(self.tmp.name) / "zizi.db")
        self.child = add_member(self.conn, "Kamilka", "child")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, fake, password="skrivnost"):
        return lp.add(self.conn, "starsi.kamilka", password, self.child, secrets=self.secrets, fetch=fake)

    def test_tests_and_absences_become_school_items(self):
        fake = FakeLopolis()
        account = self.add(fake)
        self.assertEqual(json.loads(credentials.get(school_accounts.device_key("lopolis", account["id"]),
                                                    self.secrets)), {"ses": "S1"})
        new = lp.sync_account(self.conn, account, "skrivnost", today=TODAY, fetch=fake, secrets=self.secrets)
        self.assertEqual(new, 3)
        rows = {r["event_id"]: dict(r) for r in self.conn.execute("SELECT * FROM school_events")}
        self.assertEqual(rows["test:41"]["text"], "Matematika: Pisno preverjanje – ulomki")
        self.assertEqual(rows["test:41"]["due"], "2027-03-15")
        self.assertEqual(rows["test:41"]["author"], "Ana Novak")
        spoken = next(r for k, r in rows.items() if "Govorni" in r["text"])
        self.assertEqual(spoken["due"], "2027-03-18")
        self.assertEqual(rows["absence:9"]["text"], "Absencia: Glasba, 3. hodina, opravičeno")
        self.assertNotIn("Šport", json.dumps(rows, ensure_ascii=False))   # a future absence is not one yet
        self.assertEqual(fake.issued, 1)                                   # the kept cookie, no new sign-in
        posts = {(h, p) for m, h, p in fake.calls if m == "POST"}
        self.assertEqual(posts, {("www.lopolispro.si", "/p/ajax_prijava"), ("starsi.lopolispro.si", "/evaluations")})

    def test_a_refused_cookie_signs_in_again_once(self):
        fake = FakeLopolis()
        account = self.add(fake)
        fake.valid = set()                     # LoPolis forgot the session
        lp.sync_account(self.conn, account, "skrivnost", today=TODAY, fetch=fake, secrets=self.secrets)
        self.assertEqual(fake.issued, 2)
        self.assertEqual(json.loads(school_accounts.device("lopolis", account, self.secrets)), {"ses": "S2"})

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(lp.LopolisError, "Napačno geslo"):
            self.add(FakeLopolis(), password="zle")
        self.assertEqual(lp.accounts(self.conn), [])

    def test_two_step_sign_in_and_pin_are_explained(self):
        with self.assertRaisesRegex(lp.LopolisError, "dvojfázové"):
            self.add(FakeLopolis("show_2fa"))
        with self.assertRaisesRegex(lp.LopolisError, "PIN"):
            self.add(FakeLopolis("show_pin"))

    def test_rsc_rows(self):
        self.assertEqual(lp.rsc_rows('0:{"a":1}\n1:[1,2]\n2:I["x"]\nnoise'), {"0": {"a": 1}, "1": [1, 2]})


if __name__ == "__main__":
    unittest.main()
