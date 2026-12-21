"""Speaker check on parents' phones: a voice that is not the parent's gets child rights, never more.

A synthetic family in a temp DB; the embedding model is a fake that knows three voices by
the first byte of the "recording", and decoding is skipped (the bytes are the samples).
"""

import asyncio
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from zizi_core import add_member, connect, link_identity, policy, resolve, settings, speaker
from zizi_core.devices import APP_SOURCE, create_pairing_code
from zizi_core.identity import Identity

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from zizi_app.server import make_app
from tests.test_app import H, FakeHermes, FakeVoice

_stub = types.ModuleType("agent.memory_provider")
_stub.MemoryProvider = type("MemoryProvider", (), {})
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", _stub)

import hermes_plugin  # noqa: E402

# Made-up voices: unit vectors far apart, plus a little variation per sentence.
VOICES = {b"P": [1.0, 0.0, 0.0, 0.0], b"Q": [0.96, 0.28, 0.0, 0.0], b"C": [0.0, 1.0, 0.0, 0.0],
          b"N": [0.0, 0.0, 1.0, 0.0]}


class FakeModel:
    """Recording = first byte (whose voice) + the rest (its length in tenths of a second)."""

    def __init__(self, available=True):
        self._available = available
        self.path = Path(tempfile.mkdtemp()) / "model.onnx"
        self.fail = False

    def available(self):
        return self._available

    def seconds(self, pcm):
        return len(pcm[1:]) / 10

    def embed(self, pcm):
        if self.fail:
            raise RuntimeError("model broke")
        return speaker.unit(VOICES[pcm[:1]])


def recording(voice: bytes, seconds: float = 2.5) -> bytes:
    return voice + b"x" * int(seconds * 10)


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(os.path.join(tempfile.mkdtemp(), "zizi.db"))
        self.mama = add_member(self.db, "Mama", "parent")
        self.older = add_member(self.db, "Starsi", "child")
        self.younger = add_member(self.db, "Mladsi", "child")
        self.db.execute("UPDATE members SET birth_date = '2012-03-01' WHERE id = ?", (self.older,))
        self.db.execute("UPDATE members SET birth_date = '2019-05-01' WHERE id = ?", (self.younger,))
        self.parent = Identity(self.mama, "Mama", "parent", "high")
        self.today = date(2026, 12, 21)

    def tearDown(self):
        self.db.close()

    def test_stand_in_is_the_most_restricted_child_never_more(self):
        who = speaker.stand_in(self.db, self.today)
        self.assertEqual((who.member_id, who.role, who.assurance), (self.younger, "child", "medium"))
        self.assertEqual(policy.web_access(self.db, who, self.today), policy.WEB_NONE)
        for child in (self.older, self.younger):
            own = policy.web_access(self.db, Identity(child, "x", "child", "high"), self.today)
            self.assertLessEqual(policy._RANK[policy.web_access(self.db, who, self.today)], policy._RANK[own])
        self.assertTrue(policy.child_guidance(self.db, who, self.today))

    def test_a_child_without_a_birth_date_counts_as_youngest(self):
        unknown = add_member(self.db, "Bez", "child")
        self.assertEqual(speaker.stand_in(self.db, self.today).member_id, unknown)

    def test_a_family_without_children_still_gets_child_rights(self):
        db = connect(os.path.join(tempfile.mkdtemp(), "zizi.db"))
        add_member(db, "Otec", "parent")
        who = speaker.stand_in(db, self.today)
        self.assertEqual((who.role, who.assurance), ("child", "medium"))
        self.assertEqual(policy.web_access(db, who, self.today), policy.WEB_NONE)
        db.close()

    def test_only_a_parent_on_their_own_device_enrolls(self):
        prints = [VOICES[b"P"], VOICES[b"Q"], VOICES[b"P"]]
        for who in (Identity(self.older, "Starsi", "child", "high"), Identity(self.mama, "Mama", "parent", "medium")):
            with self.assertRaises(PermissionError):
                speaker.save(self.db, who, prints, "m")
        speaker.save(self.db, self.parent, prints, "m")
        self.assertEqual(speaker.enrolled(self.db, self.mama)["samples"], 3)

    def test_enrollment_needs_enough_sentences_of_one_voice(self):
        with self.assertRaises(speaker.EnrollError) as few:
            speaker.save(self.db, self.parent, [VOICES[b"P"]] * 2, "m")
        self.assertEqual(few.exception.code, "few")
        with self.assertRaises(speaker.EnrollError) as mixed:
            speaker.save(self.db, self.parent, [VOICES[b"P"], VOICES[b"P"], VOICES[b"C"]], "m")
        self.assertEqual(mixed.exception.code, "inconsistent")
        self.assertIsNone(speaker.enrolled(self.db, self.mama))

    def test_fingerprint_of_another_model_is_not_used(self):
        speaker.save(self.db, self.parent, [VOICES[b"P"]] * 3, "old-model")
        self.assertIsNone(speaker.fingerprint(self.db, self.mama, "new-model"))
        self.assertIsNotNone(speaker.fingerprint(self.db, self.mama, "old-model"))

    def test_delete_and_removing_the_member_delete_the_fingerprint(self):
        speaker.save(self.db, self.parent, [VOICES[b"P"]] * 3, "m")
        speaker.log(self.db, self.mama, "dev", speaker.MATCH, 0.8, 2.0)
        self.assertTrue(speaker.delete(self.db, self.mama))
        self.assertIsNone(speaker.enrolled(self.db, self.mama))
        self.assertEqual(speaker.recent(self.db, self.mama), [])
        speaker.save(self.db, self.parent, [VOICES[b"P"]] * 3, "m")
        speaker.log(self.db, self.mama, "dev", speaker.MATCH, 0.8, 2.0)
        self.db.execute("DELETE FROM members WHERE id = ?", (self.mama,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM voiceprints").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM speaker_checks").fetchone()[0], 0)

    def test_decision_threshold_and_minimum_length_are_tunable(self):
        self.assertEqual(speaker.decide(self.db, 0.55, 2.0), speaker.MATCH)
        self.assertEqual(speaker.decide(self.db, 0.2, 2.0), speaker.MISMATCH)
        self.assertEqual(speaker.decide(self.db, 0.9, 0.3), speaker.UNCLEAR)   # too short to tell
        self.assertEqual(speaker.decide(self.db, None, 2.0), speaker.UNCLEAR)
        settings.put(self.db, {speaker.THRESHOLD_SETTING: "0.6", speaker.MIN_SECONDS_SETTING: "0.2"})
        self.assertEqual(speaker.decide(self.db, 0.55, 2.0), speaker.MISMATCH)
        self.assertEqual(speaker.decide(self.db, 0.9, 0.3), speaker.MATCH)

    def test_restricted_conversation_runs_as_the_stand_in(self):
        self.assertEqual(speaker.effective(self.db, self.parent, "s1", self.today), self.parent)
        speaker.restrict(self.db, "s1", self.mama, speaker.MISMATCH)
        self.assertEqual(speaker.effective(self.db, self.parent, "s1", self.today).role, "child")
        self.assertIsNone(speaker.effective(self.db, None, "s1", self.today))
        self.assertTrue(speaker.lines(self.db, "s1"))
        self.assertEqual(speaker.lines(self.db, "s2"), [])


class PluginTest(unittest.TestCase):
    """Hermes' side: identity, web tools and memory writes in a restricted conversation."""

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        db = connect(self.path)
        mama = add_member(db, "Mama", "parent")
        link_identity(db, mama, APP_SOURCE, "abcdef0123456789")
        child = add_member(db, "Dieta", "child")
        db.execute("UPDATE members SET birth_date = '2020-01-01' WHERE id = ?", (child,))
        speaker.restrict(db, "zizi-abcdef0123456789-aaaa", mama, speaker.MISMATCH)
        db.close()
        patcher = mock.patch.object(hermes_plugin.zizi_core, "connect", lambda *a: connect(self.path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def provider(self, session_id):
        p = hermes_plugin.ZiziMemoryProvider()
        p._source, p._external_id, p._session_id = APP_SOURCE, "abcdef0123456789", session_id
        hermes_plugin._SPEAKERS[session_id] = (APP_SOURCE, "abcdef0123456789")
        return p

    def test_restricted_conversation_has_child_rights(self):
        p = self.provider("zizi-abcdef0123456789-aaaa")
        db = connect(self.path)
        self.assertEqual(p._identity(db).role, "child")
        db.close()
        blocked = hermes_plugin._guard_tools("web_search", "zizi-abcdef0123456789-aaaa")
        self.assertEqual(blocked["action"], "block")
        answer = p.handle_tool_call("zizi_remember", {"text": "Kód od trezoru je nový."})
        self.assertIn('"ok": false', answer)

    def test_other_conversations_keep_parent_rights(self):
        p = self.provider("zizi-abcdef0123456789-bbbb")
        db = connect(self.path)
        self.assertEqual(p._identity(db).role, "parent")
        db.close()
        self.assertIsNone(hermes_plugin._guard_tools("web_search", "zizi-abcdef0123456789-bbbb"))


class _AppBase(unittest.IsolatedAsyncioTestCase):
    """A synthetic family (Otec, Dieta), the app with a fake Hermes and the fake model."""

    model_available = True

    async def asyncSetUp(self):
        self.db_path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        tls_dir = Path(tempfile.mkdtemp())   # never this Mac's real address and certificates
        for name in ("TLS_DIR", "DOMAIN_PATH", "HOME_PATH", "MOVED_PATH", "PROVIDER_PATH"):
            self.enterContext(mock.patch(f"zizi_app.tls.{name}", tls_dir / name.lower()))
        self.enterContext(mock.patch("zizi_app.speaker_api.decode", lambda audio: audio))
        db = connect(self.db_path)
        link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
        child = add_member(db, "Dieta", "child")
        db.execute("UPDATE members SET birth_date = '2019-01-01' WHERE id = ?", (child,))
        self.otec, self.db = resolve(db, "cli", "otec"), db
        self.hermes = FakeHermes()
        fake = web.Application()
        fake.router.add_post("/v1/chat/completions", self.hermes.handle)
        self.hermes_server = TestServer(fake)
        await self.hermes_server.start_server()
        self.uploads = os.path.join(tempfile.mkdtemp(), "uploads")
        self.model = FakeModel(self.model_available)
        app = make_app("tajny-kluc", FakeVoice(), db_path=self.db_path,
                       hermes_url=str(self.hermes_server.make_url("/v1/chat/completions")),
                       uploads=Path(self.uploads), credentials_path=Path(self.uploads).parent / "credentials.json",
                       speaker_model=self.model)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.hermes_server.close()
        self.db.close()

    async def events(self, resp):
        frames = (await resp.text()).strip().split("\n\n")
        return [(f.split("\n")[0][7:], json.loads(f.split("\n")[1][6:])) for f in frames]

    async def pair(self, member="Dieta"):
        code = create_pairing_code(self.db, self.otec, member)
        await self.client.post("/api/pair", json={"code": code, "name": "telefón"}, headers=H)

    async def pair_parent(self):
        await self.pair("Otec")

    async def enroll(self):
        for i, voice in enumerate((b"P", b"Q", b"P")):
            query = "?first=1" if i == 0 else ""
            resp = await self.client.post(f"/api/settings/speaker/sample{query}", data=recording(voice), headers=H)
            self.assertEqual(resp.status, 200, await resp.text())
        resp = await self.client.post("/api/settings/speaker/finish", json={}, headers=H)
        self.assertEqual(resp.status, 200, await resp.text())

    async def speak(self, voice, seconds=2.5, voice_mode=True, text=None, session_id=""):
        await self.client.post("/api/transcribe", data=recording(voice, seconds), headers=H)
        resp = await self.client.post("/api/chat", json={"text": text or "Ahoj Zizi", "voice": voice_mode,
                                                         "session_id": session_id}, headers=H)
        return await self.events(resp)

    def checks(self):
        return [tuple(r) for r in self.db.execute("SELECT verdict FROM speaker_checks ORDER BY id")]

    def last_session(self):
        return self.hermes.requests[-1][0]["X-Hermes-Session-Id"]


class AppSpeakerTest(_AppBase):
    """The app: enrollment in Settings (parents only) and the check on voice turns."""

    async def test_mismatch_gives_child_rights(self):
        await self.pair_parent()
        await self.enroll()
        events = await self.speak(b"C")
        self.assertIn(("restricted", True), events)
        session = self.last_session()
        self.assertTrue(speaker.restricted(self.db, session))
        parent = resolve(self.db, "cli", "otec")
        acting = speaker.effective(self.db, parent, session, date.today())
        self.assertEqual((acting.role, acting.assurance), ("child", "medium"))
        self.assertEqual(policy.web_access(self.db, acting, date.today()), policy.WEB_NONE)
        self.assertEqual(self.checks(), [("mismatch",)])
        row = self.db.execute("SELECT score, threshold FROM speaker_checks").fetchone()
        self.assertLess(row["score"], row["threshold"])
        # The parent speaks next: never the child's conversation, and full rights again.
        events = await self.speak(b"P", session_id=session)
        self.assertNotIn(("restricted", True), events)
        self.assertNotEqual(self.last_session(), session)
        self.assertFalse(speaker.restricted(self.db, self.last_session()))

    async def test_match_keeps_parent_rights(self):
        await self.pair_parent()
        await self.enroll()
        events = await self.speak(b"Q")
        self.assertNotIn(("restricted", True), events)
        self.assertFalse(speaker.restricted(self.db, self.last_session()))
        self.assertEqual(self.checks(), [("match",)])

    async def test_too_short_to_tell_gives_child_rights(self):
        await self.pair_parent()
        await self.enroll()
        events = await self.speak(b"P", seconds=0.3)
        self.assertIn(("restricted", True), events)
        self.assertEqual(self.checks(), [("unclear",)])

    async def test_a_failing_model_never_breaks_the_voice_turn(self):
        await self.pair_parent()
        await self.enroll()
        self.model.fail = True
        resp = await self.client.post("/api/transcribe", data=recording(b"P"), headers=H)
        self.assertEqual(resp.status, 200)
        self.assertEqual((await resp.json())["text"], "Ahoj Zizi")
        events = await self.speak(b"P")
        self.assertIn(("restricted", True), events)   # unclear: child rights for this turn
        self.assertIn(("done", True), events)

    async def test_dictated_words_are_checked_typed_ones_are_not(self):
        await self.pair_parent()
        await self.enroll()
        events = await self.speak(b"C", voice_mode=False, text="Ahoj Zizi, kedy je večera?")
        self.assertIn(("restricted", True), events)
        resp = await self.client.post("/api/chat", json={"text": "Niečo napísané"}, headers=H)
        self.assertNotIn(("restricted", True), await self.events(resp))
        self.assertFalse(speaker.restricted(self.db, self.last_session()))

    async def test_typed_messages_are_unchanged(self):
        await self.pair_parent()
        await self.enroll()
        resp = await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H)
        self.assertNotIn(("restricted", True), await self.events(resp))
        self.assertEqual(self.checks(), [])

    async def test_not_enrolled_means_no_change(self):
        await self.pair_parent()
        events = await self.speak(b"C")
        self.assertNotIn(("restricted", True), events)
        self.assertFalse(speaker.restricted(self.db, self.last_session()))
        self.assertEqual(self.checks(), [])
        state = await (await self.client.get("/api/settings/speaker")).json()
        self.assertIsNone(state["enrolled"])
        self.assertTrue(state["available"])

    async def test_enrollment_is_for_parents_only(self):
        await self.pair()   # the child's own phone
        for path in ("/api/settings/speaker/finish", "/api/settings/speaker/delete", "/api/settings/speaker/download"):
            self.assertEqual((await self.client.post(path, json={}, headers=H)).status, 403)
        resp = await self.client.post("/api/settings/speaker/sample?first=1", data=recording(b"C"), headers=H)
        self.assertEqual(resp.status, 403)
        self.assertEqual((await self.client.get("/api/settings/speaker")).status, 403)
        self.assertEqual(self.db.execute("SELECT count(*) FROM voiceprints").fetchone()[0], 0)

    async def test_enrollment_rejects_short_sentences_and_keeps_no_audio(self):
        await self.pair_parent()
        resp = await self.client.post("/api/settings/speaker/sample?first=1", data=recording(b"P", 0.5), headers=H)
        self.assertEqual((await resp.json())["code"], "too_short")
        await self.enroll()
        state = await (await self.client.get("/api/settings/speaker")).json()
        self.assertEqual(state["enrolled"]["samples"], 3)
        # Only the mean embedding is stored: one row, a vector, no recording anywhere.
        row = self.db.execute("SELECT * FROM voiceprints").fetchone()
        self.assertEqual(len(speaker.unpack(row["embedding"])), 4)
        self.assertFalse(Path(self.uploads).exists() and any(Path(self.uploads).iterdir()))

    async def test_deletion(self):
        await self.pair_parent()
        await self.enroll()
        await self.speak(b"P")
        resp = await self.client.post("/api/settings/speaker/delete", json={}, headers=H)
        state = await resp.json()
        self.assertIsNone(state["enrolled"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM voiceprints").fetchone()[0], 0)
        self.assertEqual(self.checks(), [])
        events = await self.speak(b"C")   # off again
        self.assertNotIn(("restricted", True), events)


class ModelMissingTest(_AppBase):
    model_available = False

    async def test_model_missing_means_feature_off(self):
        await self.pair_parent()
        speaker.save(self.db, resolve(self.db, "cli", "otec"), [VOICES[b"P"]] * 3, "wespeaker_en_voxceleb_resnet34.onnx")
        state = await (await self.client.get("/api/settings/speaker")).json()
        self.assertEqual((state["available"], state["reason"]), (False, "model_missing"))
        resp = await self.client.post("/api/settings/speaker/sample?first=1", data=recording(b"P"), headers=H)
        self.assertEqual(resp.status, 409)
        events = await self.speak(b"C")
        self.assertNotIn(("restricted", True), events)
        self.assertIn(("done", True), events)
        self.assertEqual(self.checks(), [])

    async def test_download_starts_in_the_background(self):
        await self.pair_parent()
        release = threading.Event()
        with mock.patch("zizi_app.speaker_model.download", side_effect=lambda path: release.wait(5)) as fetch:
            state = await (await self.client.post("/api/settings/speaker/download", json={}, headers=H)).json()
            self.assertTrue(state["downloading"])
            release.set()
            for _ in range(100):
                state = await (await self.client.get("/api/settings/speaker")).json()
                if not state["downloading"]:
                    break
                await asyncio.sleep(0.01)
        self.assertFalse(state["downloading"])
        fetch.assert_called_once_with(self.model.path)


if __name__ == "__main__":
    unittest.main()
