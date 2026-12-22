"""eAsistent (Slovenia): a parent's login, the child found by name among the parent's children, the
tokens kept and renewed with the refresh token; homework, announced tests, timetable changes, grades
and absences become the same school items as EduPage's, read only. A made-up eAsistent stands in for
the real one (shapes as the community's clients and fixtures describe them: nothing here comes from a
real account)."""

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date
from email.message import Message
from pathlib import Path

from zizi_core import add_member, connect, school_accounts
import zizi_easistent as ea

TODAY = date(2027, 3, 10)
NOW = 1_804_000_000.0
CHILDREN = {"items": [
    {"uuid": "child_uuid_1_2026_7_8_9", "display_name": "Kamilka Primer", "class_name": "6. a",
     "school_name": "OŠ Primer", "plus_enabled": False},
    {"uuid": "child_uuid_2_2026_7_8_10", "display_name": "Bertka Primer", "class_name": "3. b",
     "school_name": "OŠ Primer", "plus_enabled": False}]}
EVENTS = {"schedule": [{"name": "1. ura", "short_name": "1", "from": "07:30", "to": "08:15"}], "events": [
    {"slug": "urnik$1", "type": "school_hour", "date": "2027-03-08", "from": "08:20",
     "subject": {"subject_id": 5, "title": "Matematika", "title_short": "MAT"}, "teachers": ["Ana Novak"],
     "homework": [{"id": 71, "title": "Ulomki", "description": "DZ str. 42, naloge 1–4", "due_date": "2027-03-11"}]},
    {"slug": "ocenjevanje$88", "type": "event", "date": "2027-03-12", "from": "09:10",
     "subject": {"title": "Slovenščina"}, "evaluation": {"title": "Pisno ocenjevanje – spis"}},
    {"slug": "urnik$2", "type": "school_hour", "date": "2027-03-11", "from": "10:00",
     "subject": {"title": "Glasbena umetnost"}, "is_cancelled": True},
    {"slug": "urnik$3", "type": "substitution", "date": "2027-03-11", "from": "11:00",
     "subject": {"title": "Šport"}, "is_substitution": True, "type_label": "Nadomeščanje", "teachers": ["Jan Kos"]}]}
EVALUATIONS = {"items": [
    {"id": 88, "subject": "Slovenščina", "date": "2027-03-12", "type_name": "Pisno ocenjevanje"},
    {"id": 90, "subject": "Geografija", "date": "2027-03-19", "type_name": "Ustno ocenjevanje"}]}
OVERVIEW = {"latest_grades": [{"id": 601, "value": "4", "date": "2027-03-05", "comment": "spis",
                               "type_name": "Pisno", "subject_name": "Slovenščina"}]}
ABSENCES = {"items": [{"date": "2027-03-04", "missing_count": 2, "hours": [
    {"from": "08:20", "state": "excused", "class_name": "Matematika"},
    {"from": "09:10", "state": "not_excused", "class_name": "Glasbena umetnost"}]}]}


def answer(body, status=200):
    raw = json.dumps(body, ensure_ascii=False).encode()
    if status >= 300:
        return urllib.error.HTTPError(ea.API, status, "x", Message(), io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status = status
    return response


class FakeEasistent:
    def __init__(self, plus=False, second_step=False):
        self.plus, self.second_step = plus, second_step
        self.calls, self.issued, self.tokens, self.refresh = [], 0, set(), set()

    def _tokens(self):
        self.issued += 1
        token, refresh = f"T{self.issued}", f"R{self.issued}"
        self.tokens, self.refresh = {token}, {refresh}
        expires = f"2027-{3 + self.issued:02d}-11T08:00:00+0100"     # each token a month later
        return answer({"access_token": {"token": token, "expiration_date": expires},
                       "refresh_token": refresh, "user": {"id": 1, "type": "parent"}})

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        assert url.hostname == "www.easistent.com" and "wl=true" in url.query, request.full_url
        assert request.get_header("X-app-name") == "moj_asistent_parent"
        self.calls.append((request.get_method(), url.path))
        if url.path == "/m/login":
            body = json.loads(request.data)
            if body["password"] != "geslo":
                return answer({"error": {"code": 100, "user_message": "Napačno uporabniško ime ali geslo"}}, 401)
            if self.second_step:
                return answer({"redirect": "/dvostopenjska"})
            return self._tokens()
        if url.path == "/m/refresh_token":
            if json.loads(request.data)["refresh_token"] not in self.refresh:
                return answer({"error": {"code": 401}}, 401)
            return self._tokens()
        assert request.get_method() == "GET"
        if request.get_header("Authorization", "").removeprefix("Bearer ") not in self.tokens:
            return answer({"error": {"code": 401}}, 401)
        if url.path == "/m/v3/children":
            return answer(CHILDREN)
        if request.get_header("X-child-id") != "child_uuid_1_2026_7_8_9":
            return answer({"error": {"code": 601, "developer_message": "Missing X-Child-Id in header."}}, 403)
        if url.path == "/m/timetable/events":
            query = urllib.parse.parse_qs(url.query)
            first, last = date.fromisoformat(query["from"][0]), date.fromisoformat(query["to"][0])
            assert (last - first).days <= 14
            return answer({**EVENTS, "events": [e for e in EVENTS["events"]
                                                if first <= date.fromisoformat(e["date"]) <= last]})
        if url.path == "/m/evaluations":
            return answer(EVALUATIONS)
        if url.path == "/m/grades":
            if not self.plus:
                return answer({"error": {"code": 702, "user_message": "Subscription required"}}, 403)
            return answer({"items": [{"name": "Matematika", "semesters": [{"grades": [
                {"id": 1001, "value": "5", "date": "2027-02-20", "type_name": "Ustno"}]}]}]})
        if url.path == "/m/overview/basic":
            return answer(OVERVIEW)
        if url.path == "/m/absences":
            return answer(ABSENCES)
        return answer({}, 404)


class EasistentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"
        self.conn = connect(Path(self.tmp.name) / "zizi.db")
        self.child = add_member(self.conn, "Kamilka", "child")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, fake, password="geslo"):
        return ea.add(self.conn, "starsi@example.com", password, self.child, secrets=self.secrets, opener=fake,
                      clock=lambda: NOW)

    def sync(self, fake, account, clock=NOW):
        return ea.sync_account(self.conn, account, "geslo", today=TODAY, opener=fake, secrets=self.secrets,
                               clock=lambda: clock)

    def rows(self):
        return {r["event_id"]: dict(r) for r in self.conn.execute("SELECT * FROM school_events")}

    def test_the_child_is_found_by_name_and_everything_becomes_school_items(self):
        fake = FakeEasistent()
        account = self.add(fake)
        self.assertEqual(account["student"], "child_uuid_1_2026_7_8_9")
        self.assertEqual((account["school"], account["class"]), ("OŠ Primer", "6. a"))
        self.sync(fake, account)
        rows = self.rows()
        self.assertEqual(rows["homework:71"]["text"], "Matematika: Ulomki: DZ str. 42, naloge 1–4")
        self.assertEqual(rows["homework:71"]["due"], "2027-03-11")
        self.assertEqual(rows["test:88"]["text"], "Slovenščina: Pisno ocenjevanje – spis")
        self.assertEqual(rows["test:90"]["due"], "2027-03-19")
        self.assertEqual(sum(1 for r in rows.values() if r["kind"] == "test"), 2)   # the same test once
        self.assertEqual(rows["change:urnik$2"]["text"], "Zmena v rozvrhu 2027-03-11 o 10:00: Glasbena umetnost odpadá")
        self.assertIn("suplovanie (Nadomeščanje)", rows["change:urnik$3"]["text"])
        self.assertEqual(rows["grade:601"]["text"], "Známka - Slovenščina: 4 (Pisno, spis)")   # no Plus: latest grades
        absences = sorted(r["text"] for r in rows.values() if r["text"].startswith("Absencia"))
        self.assertEqual(absences, ["Absencia: Glasbena umetnost, 09:10, neopravičeno",
                                    "Absencia: Matematika, 08:20, opravičeno"])
        self.assertEqual({m for m, _ in fake.calls if _ not in ("/m/login", "/m/refresh_token")}, {"GET"})
        self.assertEqual(fake.issued, 1)   # the kept token, no new sign-in

    def test_with_plus_the_whole_gradebook(self):
        fake = FakeEasistent(plus=True)
        self.sync(fake, self.add(fake))
        self.assertEqual(self.rows()["grade:1001"]["text"], "Známka - Matematika: 5 (Ustno)")

    def test_an_expired_token_is_renewed_with_the_refresh_token(self):
        fake = FakeEasistent()
        account = self.add(fake)
        self.sync(fake, account, clock=NOW + 45 * 86400)    # after the first token's expiry
        self.assertIn(("POST", "/m/refresh_token"), fake.calls)
        self.assertEqual(sum(1 for c in fake.calls if c == ("POST", "/m/login")), 1)
        kept = json.loads(school_accounts.device("easistent", account, self.secrets))
        self.assertEqual((kept["token"], kept["refresh"]), ("T2", "R2"))

    def test_a_wrong_password_and_a_second_step_are_explained(self):
        with self.assertRaisesRegex(ea.EasistentError, "Napačno uporabniško ime"):
            self.add(FakeEasistent(), password="napacno")
        with self.assertRaisesRegex(ea.EasistentError, "ďalšie overenie"):
            self.add(FakeEasistent(second_step=True))
        self.assertEqual(ea.accounts(self.conn), [])

    def test_a_child_not_among_the_parents_is_refused(self):
        other = add_member(self.conn, "Zofka", "child")
        with self.assertRaisesRegex(ea.EasistentError, "viac detí"):
            ea.add(self.conn, "starsi@example.com", "geslo", other, secrets=self.secrets, opener=FakeEasistent(),
                   clock=lambda: NOW)


if __name__ == "__main__":
    unittest.main()
