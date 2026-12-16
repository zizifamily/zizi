"""First run: the installer's one-time code lets the first parent set Zizi up from the browser."""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from zizi_core import connect, locale, settings, holidays
from zizi_core import setup as first_run
from zizi_app.server import make_app

from test_app import FakeVoice

H = {"X-Zizi": "1"}


class SetupCoreTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")

    def test_a_new_family_needs_setup_until_it_has_a_parent(self):
        self.assertTrue(first_run.needed(self.conn))
        code = first_run.new_code(self.conn)
        token, who = first_run.complete(self.conn, code, "Jana", "cs", country="cz")
        self.assertTrue(token)
        self.assertEqual((who.name, who.role, who.assurance), ("Jana", "parent", "high"))
        self.assertFalse(first_run.needed(self.conn))
        self.assertEqual(locale.family_lang(self.conn), "cs")
        self.assertEqual(settings.get(self.conn, holidays.COUNTRY), "CZ")

    def test_the_code_works_once(self):
        code = first_run.new_code(self.conn)
        first_run.complete(self.conn, code, "Jana", "en")
        with self.assertRaises(first_run.SetupError) as caught:
            first_run.complete(self.conn, code, "Petr", "en")
        self.assertEqual(caught.exception.key, "done")
        with self.assertRaises(first_run.SetupError):
            first_run.new_code(self.conn)

    def test_a_wrong_or_old_code_is_refused(self):
        code = first_run.new_code(self.conn, now=datetime.now(timezone.utc) - timedelta(days=3))
        with self.assertRaises(first_run.SetupError) as caught:
            first_run.complete(self.conn, code, "Jana", "en")
        self.assertEqual(caught.exception.key, "code")
        first_run.new_code(self.conn)
        with self.assertRaises(first_run.SetupError):
            first_run.complete(self.conn, "AAAA-BBBB-CCCC", "Jana", "en")
        self.assertTrue(first_run.needed(self.conn))

    def test_the_code_ignores_case_and_spaces(self):
        code = first_run.new_code(self.conn)
        first_run.complete(self.conn, f"  {code.lower()} ", "Jana", "sk")
        self.assertFalse(first_run.needed(self.conn))

    def test_a_name_and_a_known_language_are_needed(self):
        code = first_run.new_code(self.conn)
        for name, lang, key in (("", "en", "name"), ("Jana", "xx", "lang")):
            with self.assertRaises(first_run.SetupError) as caught:
                first_run.complete(self.conn, code, name, lang)
            self.assertEqual(caught.exception.key, key)


class SetupApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db_path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        self.db = connect(self.db_path)
        uploads = Path(tempfile.mkdtemp()) / "uploads"
        app = make_app("kluc", FakeVoice(), db_path=self.db_path, hermes_url="http://127.0.0.1:9/v1",
                       ollama_url="http://127.0.0.1:9/api/chat", uploads=uploads,
                       credentials_path=uploads.parent / "credentials.json")
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.db.close()

    async def test_the_first_parent_sets_up_and_is_signed_in(self):
        with mock.patch("zizi_core.holidays.countries", return_value=[{"code": "CZ", "name": "Czechia"}]):
            state = await (await self.client.get("/api/setup")).json()
        self.assertTrue(state["needed"])
        self.assertIn("en", state["languages"])
        self.assertEqual(state["countries"][0]["code"], "CZ")
        self.assertEqual((await self.client.get("/api/me")).status, 401)

        resp = await self.client.post("/api/setup", json={"code": "nope", "name": "Jana", "lang": "en"}, headers=H)
        self.assertEqual((resp.status, (await resp.json())["key"]), (400, "code"))

        code = first_run.new_code(self.db)
        resp = await self.client.post("/api/setup", json={
            "code": code, "name": "Jana", "lang": "cs", "country": "CZ", "birth_date": "1985-02-03",
            "device": "Jana's Mac"}, headers=H)
        self.assertEqual(resp.status, 200)
        me = await (await self.client.get("/api/me")).json()
        self.assertEqual((me["name"], me["role"], me["lang"]), ("Jana", "parent", "cs"))
        self.assertFalse((await (await self.client.get("/api/setup")).json())["needed"])

        resp = await self.client.post("/api/settings/member/add",
                                      json={"name": "Ema", "role": "child", "birth_date": "2015-06-01"}, headers=H)
        self.assertEqual(resp.status, 200)
        members = (await (await self.client.get("/api/settings")).json())["members"]
        self.assertEqual({m["name"]: m["birth_date"] for m in members}["Ema"], "2015-06-01")
        resp = await self.client.post("/api/settings/member/add", json={"name": "Ema", "role": "child"}, headers=H)
        self.assertEqual(resp.status, 400)

    async def test_only_a_parent_adds_members(self):
        resp = await self.client.post("/api/settings/member/add", json={"name": "X", "role": "parent"}, headers=H)
        self.assertIn(resp.status, (401, 403))


if __name__ == "__main__":
    unittest.main()
