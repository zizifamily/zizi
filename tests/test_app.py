"""Behaviour contracts for the Zizi app server: a synthetic family in a temp DB, a fake Hermes."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from zizi_core import add_member, connect, heating, link_identity, resolve, settings
from zizi_core.devices import create_pairing_code
from zizi_app.server import COOKIE, make_app
from zizi_app.voice import speakable, without_repeats

H = {"X-Zizi": "1"}
PHOTO = "data:image/jpeg;base64,/9j/AAAA"


class FakeVoice:
    names = None

    def warm_up(self):
        pass

    lang = None

    def transcribe(self, audio, names=(), lang="sk"):
        self.names, self.lang = list(names), lang
        return "Ahoj Zizi"

    def speak(self, text, lang="sk", voice=None):
        self.lang, self.voice = lang, voice
        return b"RIFF" + text.encode()


class FakeHermes:
    """Records what the app sends and streams a fixed answer the way Hermes does."""

    def __init__(self):
        self.requests = []
        self.delay = 0
        self.thinking = 0   # before its first event, as a model reading its instructions

    async def handle(self, request):
        self.requests.append((dict(request.headers), await request.json()))
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await asyncio.sleep(self.thinking)
        await resp.write(b'event: hermes.tool.progress\ndata: {"tool": "zizi_find", "status": "running"}\n\n')
        await asyncio.sleep(self.delay)
        for part in ("Ahoj", ", ako sa máš?"):
            chunk = {"choices": [{"delta": {"content": part}}]}
            await resp.write(f"data: {json.dumps(chunk)}\n\n".encode())
        await resp.write(b"data: [DONE]\n\n")
        return resp


class AppTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db_path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        tls_dir = Path(tempfile.mkdtemp())   # never this Mac's real address and certificates
        for name in ("TLS_DIR", "DOMAIN_PATH", "HOME_PATH", "MOVED_PATH", "PROVIDER_PATH"):
            self.enterContext(mock.patch(f"zizi_app.tls.{name}", tls_dir / name.lower()))
        db = connect(self.db_path)
        link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
        add_member(db, "Dieta", "child")
        self.otec = resolve(db, "cli", "otec")
        self.db = db

        self.hermes = FakeHermes()
        fake = web.Application()
        fake.router.add_post("/v1/chat/completions", self.hermes.handle)
        fake.router.add_post("/api/chat", self.fake_vision)
        self.hermes_server = TestServer(fake)
        await self.hermes_server.start_server()

        self.uploads = os.path.join(tempfile.mkdtemp(), "uploads")
        self.voice = FakeVoice()
        app = make_app("tajny-kluc", self.voice, db_path=self.db_path,
                       hermes_url=str(self.hermes_server.make_url("/v1/chat/completions")),
                       ollama_url=str(self.hermes_server.make_url("/api/chat")), uploads=Path(self.uploads),
                       credentials_path=Path(self.uploads).parent / "credentials.json")
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    vision_is_timetable = True
    vision_student = ""
    vision_answers = None

    async def fake_vision(self, request):
        body = await request.json()
        self.assertTrue(body["messages"][0]["images"])
        is_timetable = next(self.vision_answers) if self.vision_answers else self.vision_is_timetable
        answer = {"is_timetable": is_timetable, "student": self.vision_student,
                  "days": {"pondelok": ["MAT", "SJL"], "utorok": ["ANJ"]}}
        return web.json_response({"message": {"content": json.dumps(answer)}})

    async def asyncTearDown(self):
        await self.client.close()
        await self.hermes_server.close()

    async def pair(self, member="Dieta"):
        code = create_pairing_code(self.db, self.otec, member)
        return await self.client.post("/api/pair", json={"code": code, "name": "telefón"}, headers=H)

    async def events(self, resp):
        frames = (await resp.text()).strip().split("\n\n")
        return [(f.split("\n")[0][7:], json.loads(f.split("\n")[1][6:])) for f in frames]

    async def test_old_address_sends_browsers_to_the_new_one(self):
        with mock.patch("zizi_app.tls.redirect_for", lambda host: "k7f3qx.zizifamily.com" if "old" in host else None):
            page = await self.client.get("/?oznamenie=3", headers={"Host": "old.example.sk"}, allow_redirects=False)
            self.assertEqual(page.status, 301)
            self.assertEqual(page.headers["Location"], "https://k7f3qx.zizifamily.com/?oznamenie=3")
            api = await self.client.post("/api/chat", headers={**H, "Host": "old.example.sk"})
            self.assertEqual((await api.json())["moved"], "k7f3qx.zizifamily.com")
            self.assertEqual((await self.client.get("/")).status, 200)

    async def test_at_home_the_app_reaches_the_mac_by_its_home_name(self):
        main, home = "x7k2qm.zizifamily.com", "doma.x7k2qm.zizifamily.com"
        self.assertEqual((await self.client.post("/api/local/ticket", json={}, headers=H)).status, 401)
        await self.pair()
        token = self.client.session.cookie_jar.filter_cookies(self.client.make_url("/"))[COOKIE].value
        with mock.patch("zizi_app.tls.home_name", lambda: home), mock.patch("zizi_app.tls.domain", lambda: main):
            me = await self.client.get("/api/me")
            self.assertEqual((await me.json())["home"], home)
            self.assertIn(f"connect-src 'self' https://{home}", me.headers["Content-Security-Policy"])

            asked = {"Host": home, "Origin": f"https://{main}", "Access-Control-Request-Method": "POST"}
            pre = await self.client.options("/api/chat", headers=asked)
            self.assertEqual(pre.status, 204)
            self.assertEqual(pre.headers["Access-Control-Allow-Origin"], f"https://{main}")
            self.assertEqual(pre.headers["Access-Control-Allow-Private-Network"], "true")
            for headers in ({**asked, "Origin": "https://evil.example"}, {**asked, "Host": main}):
                self.assertEqual((await self.client.options("/api/chat", headers=headers)).status, 403)

            ticket = (await (await self.client.post("/api/local/ticket", json={}, headers=H)).json())["ticket"]
            adopted = await self.client.post("/api/local/adopt", json={"ticket": ticket},
                                             headers={**H, "Host": home, "Origin": f"https://{main}"})
            self.assertEqual(adopted.status, 200)
            self.assertIn(f"{COOKIE}={token}", adopted.headers["Set-Cookie"])
            self.assertEqual(adopted.headers["Access-Control-Allow-Origin"], f"https://{main}")
            again = await self.client.post("/api/local/adopt", json={"ticket": ticket}, headers=H)
            self.assertEqual(again.status, 400)

            streamed = await self.client.post("/api/chat", json={"text": "Ahoj"},
                                              headers={**H, "Host": home, "Origin": f"https://{main}"})
            self.assertEqual(streamed.headers["Access-Control-Allow-Origin"], f"https://{main}")
            await streamed.read()

            stranger = await self.client.get("/api/me", headers={"Host": home, "Origin": "https://evil.example"})
            self.assertNotIn("Access-Control-Allow-Origin", stranger.headers)

    async def test_voice_mode_transcribes_whatever_voice_is_chosen(self):
        await self.pair()
        self.assertEqual((await self.client.post("/api/transcribe", data=b"\0" * 2000,
                                                 headers={**H, "Content-Type": "audio/webm"})).status, 200)
        self.assertEqual(self.voice.names, ["Otec", "Dieta"])   # the family's names as a hint

    async def test_one_model_for_voice_and_writing_says_it_prepares_after_a_switch(self):
        await self.pair()
        self.hermes.thinking = 0.3

        async def first_step(voice):
            events = await self.events(await self.client.post("/api/chat", json={"text": "Ahoj", "voice": voice},
                                                              headers=H))
            return next(v for k, v in events if k == "step")

        with mock.patch("zizi_core.llm.voice_model", return_value="zizi-qwen4"), \
                mock.patch("zizi_core.llm.main_model", return_value="zizi-qwen4"):
            self.assertEqual(await first_step(False), "Premýšľam…")
            self.assertEqual(await first_step(True), "Pripravujem sa…")
            self.assertEqual(await first_step(True), "Premýšľam…")
            self.assertEqual(await first_step(False), "Pripravujem sa…")
        with mock.patch("zizi_core.llm.voice_model", return_value="zizi-qwen3.5-35b-a3b"):
            self.assertEqual(await first_step(True), "Premýšľam…")   # its own model: nothing to prepare

    async def test_unpaired_browser_gets_nothing(self):
        for path in ("/api/me",):
            self.assertEqual((await self.client.get(path)).status, 401)
        resp = await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H)
        self.assertEqual(resp.status, 401)
        self.assertEqual(self.hermes.requests, [])

    async def test_post_without_app_header_is_refused(self):
        resp = await self.client.post("/api/pair", json={"code": "123456", "name": "x"})
        self.assertEqual(resp.status, 403)

    async def test_paired_device_chats_as_its_member_in_its_own_session(self):
        self.assertEqual((await self.pair()).status, 200)
        me = await (await self.client.get("/api/me")).json()
        self.assertTrue(me.pop("model"))
        self.assertEqual(me, {"name": "Dieta", "role": "child", "room": False, "home": None, "conversation": False, "lang": "sk"})

        events = await self.events(await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H))
        kinds = [k for k, _ in events]
        # "Premýšľam…" until Zizi's own tool or first words take over.
        self.assertEqual(kinds, ["session", "step", "tool", "text", "text", "done"])
        self.assertEqual(events[1][1], "Premýšľam…")
        self.assertEqual("".join(v for k, v in events if k == "text"), "Ahoj, ako sa máš?")

        headers, body = self.hermes.requests[0]
        device = headers["X-Hermes-Session-Key"].removeprefix("zizi-app:")
        self.assertEqual(headers["Authorization"], "Bearer tajny-kluc")
        self.assertEqual(resolve(self.db, "app", device).name, "Dieta")
        self.assertEqual(headers["X-Hermes-Session-Id"], events[0][1])
        self.assertTrue(events[0][1].startswith(f"zizi-{device}-"))
        self.assertEqual(body["messages"][-1], {"role": "user", "content": "Ahoj"})

    async def test_heating_command_is_answered_by_the_app_without_the_model(self):
        from tests.test_heating import ROOMS, FakeThermostats
        devices = Path(tempfile.mkdtemp()) / "devices.json"
        devices.write_text(json.dumps([{"name": f"{n} termostat"} for n in ROOMS]))
        fake = FakeThermostats()
        heating._STATUS = None
        with mock.patch.object(heating, "DEVICES", devices), mock.patch.object(heating, "_run", fake):
            await self.pair("Otec")
            for text in ("nastav obývačku na 21 stupňov", "áno"):
                events = await self.events(await self.client.post("/api/chat", json={"text": text}, headers=H))
            self.assertEqual([k for k, _ in events], ["session", "text", "done"])
            self.assertIn("nastavené 21 °C", events[1][1])
        self.assertEqual(fake.changes, [("Obyvacka", "--target", "21")])
        self.assertEqual(self.hermes.requests, [])

    def token(self):
        return self.client.session.cookie_jar.filter_cookies(self.client.make_url("/"))[COOKIE].value

    async def test_two_people_saying_the_same_thing_get_separate_conversations(self):
        tokens = []
        for member in ("Dieta", "Otec"):
            self.client.session.cookie_jar.clear()
            await self.pair(member)
            tokens.append(self.token())
        self.client.session.cookie_jar.clear()
        for token in tokens:
            await self.events(await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H,
                                                     cookies={COOKIE: token}))
        sessions = {h["X-Hermes-Session-Id"] for h, _ in self.hermes.requests}
        keys = {h["X-Hermes-Session-Key"] for h, _ in self.hermes.requests}
        self.assertEqual((len(sessions), len(keys)), (2, 2))

    async def test_device_cannot_continue_someone_elses_session(self):
        await self.pair()
        foreign = "zizi-0000000000000000-abcdef123456"
        events = await self.events(await self.client.post(
            "/api/chat", json={"text": "Čo sme riešili?", "session_id": foreign}, headers=H))
        self.assertNotEqual(events[0][1], foreign)
        self.assertNotEqual(self.hermes.requests[0][0]["X-Hermes-Session-Id"], foreign)

    async def test_history_follows_the_person_to_another_device_and_stays_theirs(self):
        await self.pair("Otec")
        events = await self.events(await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H))
        session = events[0][1]
        chats = (await (await self.client.get("/api/chats")).json())["chats"]
        self.assertEqual([(c["id"], c["title"]) for c in chats], [(session, "Ahoj")])
        talk = await (await self.client.get(f"/api/chats/{session}")).json()
        self.assertEqual(talk["messages"], [{"role": "me", "text": "Ahoj"}, {"role": "zizi", "text": "Ahoj, ako sa máš?"}])

        self.client.session.cookie_jar.clear()   # the same person on a second device continues it
        await self.pair("Otec")
        self.assertEqual(len((await (await self.client.get("/api/chats")).json())["chats"]), 1)
        await self.events(await self.client.post("/api/chat", json={"text": "A zajtra?", "session_id": session}, headers=H))
        self.assertEqual(self.hermes.requests[-1][0]["X-Hermes-Session-Id"], session)

        self.client.session.cookie_jar.clear()   # someone else sees none of it
        await self.pair("Dieta")
        self.assertEqual((await (await self.client.get("/api/chats")).json())["chats"], [])
        self.assertEqual((await self.client.get(f"/api/chats/{session}")).status, 404)
        self.assertEqual((await self.client.post(f"/api/chats/{session}/hide", json={}, headers=H)).status, 404)

    async def test_answer_is_kept_when_the_phone_drops_the_connection(self):
        await self.pair("Otec")
        self.hermes.delay = 0.5
        resp = await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H)
        first = await resp.content.readuntil(b"\n\n")
        session = json.loads(first.decode().split("data: ")[1])
        resp.close()                      # Safari gave up while Zizi was still thinking
        for _ in range(40):
            await asyncio.sleep(0.05)
            talk = await (await self.client.get(f"/api/chats/{session}")).json()
            if len(talk["messages"]) == 2:
                break
        self.assertEqual(talk["messages"][-1], {"role": "zizi", "text": "Ahoj, ako sa máš?"})

    async def test_hidden_chat_leaves_the_list_and_cannot_be_continued(self):
        await self.pair("Otec")
        session = (await self.events(await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H)))[0][1]
        self.assertEqual((await self.client.post(f"/api/chats/{session}/hide", json={}, headers=H)).status, 200)
        self.assertEqual((await (await self.client.get("/api/chats")).json())["chats"], [])
        events = await self.events(await self.client.post("/api/chat", json={"text": "Ešte", "session_id": session}, headers=H))
        self.assertNotEqual(events[0][1], session)

    async def test_a_parent_reads_a_childs_chats_but_cannot_write_into_or_hide_them(self):
        await self.pair("Dieta")
        session = (await self.events(await self.client.post("/api/chat", json={"text": "Ahoj"}, headers=H)))[0][1]
        self.assertEqual((await (await self.client.get("/api/chats")).json())["children"], [])
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        [child] = (await (await self.client.get("/api/chats")).json())["children"]
        self.assertEqual((child["name"], [c["id"] for c in child["chats"]]), ("Dieta", [session]))
        opened = await (await self.client.get(f"/api/chats/{session}")).json()
        self.assertTrue(opened["readonly"])
        self.assertEqual(opened["messages"][0]["text"], "Ahoj")
        self.assertEqual((await self.client.post(f"/api/chats/{session}/hide", json={}, headers=H)).status, 404)
        events = await self.events(await self.client.post("/api/chat", json={"text": "Ešte", "session_id": session}, headers=H))
        self.assertNotEqual(events[0][1], session)

    async def test_a_browser_kept_conversation_is_adopted_once(self):
        await self.pair("Otec")
        device = self.db.execute("SELECT public_id FROM devices ORDER BY id DESC").fetchone()[0]
        session = f"zizi-{device}-abcdef123456"
        old = [{"role": "me", "text": "Staré"}, {"role": "zizi", "text": "Stará odpoveď"}]
        resp = await self.client.post("/api/chats/adopt", json={"session_id": session, "history": old}, headers=H)
        self.assertTrue((await resp.json())["ok"])
        resp = await self.client.post("/api/chats/adopt", json={"session_id": session, "history": old}, headers=H)
        self.assertFalse((await resp.json())["ok"])
        foreign = await self.client.post("/api/chats/adopt", json={"session_id": "zizi-0000000000000000-abcdef123456",
                                                                    "history": old}, headers=H)
        self.assertEqual(foreign.status, 400)
        self.assertEqual(len((await (await self.client.get(f"/api/chats/{session}")).json())["messages"]), 2)

    async def test_calendar_entries_through_the_app(self):
        await self.pair("Otec")
        entry = {"title": "Koncert", "kind": "activity", "start_date": "2026-12-13", "start_time": "17:00"}
        event_id = (await (await self.client.post("/api/calendar/save", json=entry, headers=H)).json())["id"]
        got = await (await self.client.get("/api/calendar?from=2026-12-01&to=2026-12-31")).json()
        self.assertEqual([(e["title"], e["editable"]) for e in got["events"] if e["id"]], [("Koncert", True)])
        self.assertTrue(got["can_add"])

        self.client.session.cookie_jar.clear()   # a child sees it but may not change it
        await self.pair("Dieta")
        got = await (await self.client.get("/api/calendar?from=2026-12-01&to=2026-12-31")).json()
        self.assertFalse(got["events"][0]["editable"])
        resp = await self.client.post(f"/api/calendar/{event_id}/delete", json={}, headers=H)
        self.assertEqual(resp.status, 403)
        bad = await self.client.post("/api/calendar/save", json={**entry, "start_date": "zajtra"}, headers=H)
        self.assertEqual(bad.status, 400)

    async def test_chosen_trial_voice_falls_back_to_lili_when_it_is_not_running(self):
        await self.pair("Otec")
        from zizi_core import settings as zsettings
        zsettings.put(self.db, {"voice.engine": "chatterbox"})
        with mock.patch("zizi_app.server.CHATTERBOX_URL", "http://127.0.0.1:9/speak"):
            resp = await self.client.post("/api/speak", json={"text": "Ahoj"}, headers=H)
        self.assertEqual(await resp.read(), b"RIFFAhoj")   # FakeVoice: Lili

    async def test_recordings_are_kept_only_until_the_agreed_date(self):
        from zizi_core import settings as zsettings
        await self.pair("Otec")
        folder = Path(self.uploads).parent / "voice-debug"
        zsettings.put(self.db, {"voice.debug_until": "2999-12-31"})
        for _ in range(12):
            await self.client.post("/api/transcribe", data=b"x" * 2000, headers={**H, "Content-Type": "audio/mp4"})
        self.assertEqual(len(list(folder.glob("*.json"))), 10)
        self.assertEqual(json.loads(next(folder.glob("*.json")).read_text())["heard"], "Ahoj Zizi")
        zsettings.put(self.db, {"voice.debug_until": "2000-01-01"})
        await self.client.post("/api/transcribe", data=b"x" * 2000, headers={**H, "Content-Type": "audio/mp4"})
        self.assertFalse(folder.exists())

    async def test_house_guide_through_the_app(self):
        await self.pair("Otec")
        item = (await (await self.client.post("/api/home/save", json={
            "title": "Lieky", "category": "Zdravie a lieky", "visibility": "parents"}, headers=H)).json())["id"]
        pixel = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAEB"
        photo = (await (await self.client.post(f"/api/home/{item}/photo", json={"image": pixel}, headers=H)).json())["id"]
        self.assertEqual((await self.client.get(f"/dom/foto/{photo}")).status, 200)
        got = await (await self.client.get("/api/home")).json()
        self.assertEqual([(i["title"], len(i["photos"])) for i in got["items"]], [("Lieky", 1)])

        self.client.session.cookie_jar.clear()   # a child sees neither the item nor its photo
        await self.pair("Dieta")
        got = await (await self.client.get("/api/home")).json()
        self.assertEqual((got["items"], got["can_edit"]), ([], False))
        self.assertEqual((await self.client.get(f"/dom/foto/{photo}")).status, 404)
        resp = await self.client.post("/api/home/save", json={"title": "x", "category": "Iné"}, headers=H)
        self.assertEqual(resp.status, 403)

    async def test_a_parent_teaches_the_house_with_a_photo(self):
        await self.pair("Otec")
        draft = {"title": "Hlavný uzáver vody", "topic": "Dom", "knowledge": "", "location": "pivnica za práčkou", "steps": ""}
        pixel = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAEB"
        self.vision_is_timetable = False
        with mock.patch("zizi_app.vision.read_house_item", mock.AsyncMock(return_value=draft)):
            events = await self.events(await self.client.post("/api/chat", json={
                "text": "Toto je hlavný uzáver vody v pivnici za práčkou", "images": [pixel]}, headers=H))
        self.assertIn("Mám sa to naučiť? „Hlavný uzáver vody“ (Dom) – kde: pivnica za práčkou – 1 fotka",
                      "".join(v for k, v in events if k == "text"))
        events = await self.events(await self.client.post("/api/chat", json={"text": "áno"}, headers=H))
        self.assertIn("Naučila som sa", "".join(v for k, v in events if k == "text"))
        got = await (await self.client.get("/api/home")).json()
        self.assertEqual([(i["title"], len(i["photos"])) for i in got["items"]], [("Hlavný uzáver vody", 1)])
        self.assertEqual(self.hermes.requests, [])

    async def test_a_device_turns_on_notifications_and_reads_only_its_own(self):
        from zizi_core import notify
        await self.pair("Otec")
        sub = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}}
        with mock.patch("zizi_app.push.deliver") as deliver:   # never the real push service in tests
            resp = await self.client.post("/api/push/subscribe", json={"subscription": sub}, headers=H)
        self.assertEqual(resp.status, 200)
        self.assertEqual(deliver.call_args.args[4], "Upozornenia od Zizi sú zapnuté")
        self.assertTrue((await (await self.client.get("/api/push/key")).json())["key"])
        overview = await (await self.client.get("/api/settings")).json()
        self.assertEqual(list(overview["push_devices"].values()), [1])
        self.assertEqual([r["time"] for r in overview["notify"] if r["rule"] == "school"], ["15:00"])
        mine = notify.store(self.db, self.otec.member_id, "school", "Škola", "Úlohy…")
        child = self.db.execute("SELECT id FROM members WHERE name = 'Dieta'").fetchone()[0]
        theirs = notify.store(self.db, child, "school", "Škola", "Úlohy dieťaťa")
        self.assertEqual((await (await self.client.get(f"/api/notices/{mine}")).json())["body"], "Úlohy…")
        listed = (await (await self.client.get("/api/notices")).json())["notices"]
        self.assertEqual([n["title"] for n in listed], ["Škola", "Upozornenia od Zizi sú zapnuté"])   # newest first
        self.assertNotIn(theirs, [n["id"] for n in listed])
        self.assertEqual((await self.client.get(f"/api/notices/{theirs}")).status, 404)
        bad = await self.client.post("/api/settings/notify", json={"school": "25:00"}, headers=H)
        self.assertEqual(bad.status, 400)

    async def test_wrong_codes_are_rate_limited(self):
        for _ in range(10):
            resp = await self.client.post("/api/pair", json={"code": "000000", "name": "x"}, headers=H)
            self.assertEqual(resp.status, 400)
        self.assertEqual((await self.pair()).status, 429)

    async def test_logout_ends_the_device(self):
        await self.pair()
        token = self.token()
        await self.client.post("/api/logout", json={}, headers=H)
        resp = await self.client.get("/api/me", cookies={COOKIE: token})
        self.assertEqual(resp.status, 401)

    async def test_voice_round_trip(self):
        await self.pair()
        resp = await self.client.post("/api/transcribe", data=b"x" * 2000, headers=H)
        self.assertEqual(await resp.json(), {"text": "Ahoj Zizi"})
        resp = await self.client.post("/api/speak", json={"text": "Dobrý deň."}, headers=H)
        self.assertEqual(resp.content_type, "audio/wav")

    async def test_a_parent_adds_and_removes_a_wikipedia_language(self):
        import tempfile
        from pathlib import Path
        from zizi_app import settings_api
        from zizi_wiki import update
        await self.pair("Otec")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(update, "WIKI_DIR", Path(tmp)), \
                mock.patch.object(settings_api, "_start_wiki_update") as start, \
                mock.patch.dict(settings_api._wiki_listing, {"at": 1e12, "languages": {"de": {"mini": "5.4G"}}}):
            resp = await self.client.post("/api/settings/wiki", json={"lang": "de", "size": "maxi"}, headers=H)
            self.assertEqual(resp.status, 400)   # Kiwix has no such size
            resp = await self.client.post("/api/settings/wiki", json={"lang": "de", "size": "mini"}, headers=H)
            self.assertEqual((await resp.json())["chosen"]["de"], "mini")
            start.assert_called_once()
            data = await (await self.client.get("/api/settings", headers=H)).json()
            self.assertIn("de", data["wiki"]["chosen"])
            resp = await self.client.post("/api/settings/wiki/remove", json={"lang": "de"}, headers=H)
            self.assertNotIn("de", (await resp.json())["chosen"])
        self.client.session.cookie_jar.clear()
        await self.pair()   # a child may not
        resp = await self.client.post("/api/settings/wiki", json={"lang": "de", "size": "mini"}, headers=H)
        self.assertEqual(resp.status, 403)

    async def test_a_parent_picks_a_voice_for_each_language(self):
        await self.pair("Otec")
        await self.client.post("/api/settings/language", json={"family": "de"}, headers=H)
        data = await (await self.client.get("/api/settings", headers=H)).json()
        german = next(v for v in data["voices"] if v["lang"] == "de")
        self.assertEqual(german["chosen"], "de_DE-thorsten-medium")
        self.assertIn({"id": "de_DE-kerstin-medium", "gender": "f", "accent": "DE"}, german["options"])
        with mock.patch("zizi_app.settings_api._fetch_voice"):
            resp = await self.client.post("/api/settings/voice", json={"voices": {"de": "de_DE-kerstin-medium"}},
                                          headers=H)
            self.assertEqual(resp.status, 200)
            resp = await self.client.post("/api/settings/voice", json={"voices": {"de": "sk_SK-lili-medium"}},
                                          headers=H)
            self.assertEqual(resp.status, 400)   # another language's voice
        await self.client.post("/api/speak", json={"text": "Guten Tag."}, headers=H)
        voice = self.voice
        self.assertEqual((voice.lang, voice.voice), ("de", "de_DE-kerstin-medium"))
        resp = await self.client.post("/api/settings/voice/preview",
                                      json={"lang": "de", "voice": "de_DE-thorsten-high"}, headers=H)
        self.assertEqual((resp.content_type, voice.voice), ("audio/wav", "de_DE-thorsten-high"))


    def timetables(self):
        return [(r[0], json.loads(r[1])) for r in self.db.execute(
            "SELECT member_id, data FROM timetables WHERE deleted_at IS NULL ORDER BY id")]

    async def send_photos(self, text, *photos):
        resp = await self.client.post("/api/chat", json={"text": text, "images": list(photos)}, headers=H)
        return [d for k, d in await self.events(resp) if k == "timetable"]

    async def test_timetable_photo_with_the_childs_name_is_saved_for_that_child(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        self.vision_student = "Dieta Nováková"
        found = await self.send_photos("Ulož to prosím.", PHOTO)
        dieta = self.db.execute("SELECT id FROM members WHERE name = 'Dieta'").fetchone()[0]
        self.assertEqual((found[0]["saved"], found[0]["name"]), (True, "Dieta"))
        self.assertEqual(self.timetables(), [(dieta, {"days": {"pondelok": ["MAT", "SJL"], "utorok": ["ANJ"],
                                                                "streda": [], "stvrtok": [], "piatok": []},
                                                       "periods": []})])
        self.assertTrue(os.listdir(self.uploads))

    async def test_timetable_moved_to_the_right_child(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        brat = add_member(self.db, "Brat", "child")
        self.vision_student = "Dieta"
        found = (await self.send_photos("rozvrh", PHOTO))[0]
        resp = await self.client.post("/api/timetable/save", json={
            "member": brat, "image": found["image"], "data": found["data"], "previous_member": found["member"]},
            headers=H)
        self.assertEqual(resp.status, 200)
        self.assertEqual([m for m, _ in self.timetables()], [brat])

    async def test_parent_is_asked_when_no_child_is_named(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        found = await self.send_photos("Čo je na fotke?", PHOTO)
        self.assertEqual(found[0]["saved"], False)
        self.assertEqual([m["name"] for m in found[0]["members"]], ["Dieta"])
        self.assertEqual(self.timetables(), [])

    async def test_childs_own_timetable_needs_no_name(self):
        await self.pair("Dieta")
        found = await self.send_photos("Môj rozvrh", PHOTO)
        self.assertTrue(found[0]["saved"])

    async def test_name_in_the_message_assigns_the_one_timetable_among_several_photos(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        answers = iter([True, False])
        self.vision_answers = answers
        found = await self.send_photos("Toto je Dietin rozvrh a čo je na druhej fotke?", PHOTO, PHOTO)
        self.assertEqual([(f["saved"], f["name"]) for f in found], [(True, "Dieta")])
        asked = self.hermes.requests[0][1]["messages"][-1]["content"][0]["text"]
        self.assertIn("aplikácia uložila rozvrh hodín z fotky pre Dieta", asked)

    async def test_other_photos_are_only_sent_to_zizi(self):
        await self.pair("Dieta")
        self.vision_is_timetable = False
        self.assertEqual(await self.send_photos("Čo je to?", PHOTO, PHOTO), [])
        self.assertEqual(len(self.hermes.requests[0][1]["messages"][-1]["content"]), 3)   # text + 2 photos

    async def test_parent_creates_a_code_in_the_app_that_pairs_a_childs_phone(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        members = (await (await self.client.get("/api/pairing/members")).json())["members"]
        dieta = [m["id"] for m in members if m["name"] == "Dieta"][0]
        code = (await (await self.client.post("/api/pairing/code", json={"member": dieta}, headers=H)).json())["code"]
        self.client.session.cookie_jar.clear()
        resp = await self.client.post("/api/pair", json={"code": code, "name": "Bertkin telefón"}, headers=H)
        self.assertEqual((await resp.json())["name"], "Dieta")

    async def test_child_cannot_create_codes(self):
        await self.pair("Dieta")
        self.assertEqual((await self.client.get("/api/pairing/members")).status, 403)
        resp = await self.client.post("/api/pairing/code", json={"member": 2}, headers=H)
        self.assertEqual(resp.status, 403)


    async def test_photo_goes_to_hermes_with_the_question(self):
        await self.pair()
        self.vision_is_timetable = False
        await self.events(await self.client.post("/api/chat", json={"text": "Čo je na fotke?", "images": [PHOTO]},
                                                 headers=H))
        content = self.hermes.requests[0][1]["messages"][-1]["content"]
        self.assertEqual(content, [{"type": "text", "text": "Čo je na fotke?"},
                                   {"type": "image_url", "image_url": {"url": PHOTO}}])

    async def test_non_image_attachment_is_refused(self):
        await self.pair()
        resp = await self.client.post("/api/chat", json={"text": "x", "images": ["data:text/html;base64,PGI+"]},
                                      headers=H)
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.hermes.requests, [])


    async def test_settings_are_for_parents_only(self):
        await self.pair("Dieta")
        self.assertEqual((await self.client.get("/api/settings")).status, 403)

    async def test_parent_sees_settings_without_any_password(self):
        from zizi_core import credentials
        credentials.put({"edupage.username": "otec@example.sk", "edupage.password": "tajne"},
                        Path(self.uploads).parent / "credentials.json")
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        resp = await self.client.get("/api/settings")
        text = await resp.text()
        self.assertNotIn("tajne", text)
        data = json.loads(text)
        self.assertEqual(data["edupage"]["username"], "ot…@example.sk")
        self.assertTrue(data["edupage"]["password_set"])

    async def test_parent_adds_a_bakalari_account_for_a_child(self):
        from unittest import mock
        from tests.test_bakalari import FakeServer
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        dieta = self.db.execute("SELECT id FROM members WHERE name = 'Dieta'").fetchone()[0]
        with mock.patch("urllib.request.urlopen", FakeServer()):
            bad = await self.client.post("/api/settings/school/bakalari", json={"url": "skola.cz/bakaweb", "username": "rodic",
                                                                          "password": "zle", "member_id": dieta}, headers=H)
            good = await self.client.post("/api/settings/school/bakalari", json={"url": "skola.cz/bakaweb", "username": "rodic",
                                                                           "password": "tajne-heslo", "member_id": dieta},
                                          headers=H)
        self.assertEqual((bad.status, good.status), (400, 200))
        text = await (await self.client.get("/api/settings")).text()
        self.assertNotIn("tajne-heslo", text)
        self.assertEqual(json.loads(text)["school_accounts"]["bakalari"]["accounts"][0]["school"], "ZŠ Vymyslená")

    async def test_a_school_asking_for_a_second_code_gets_it_once_from_a_parent(self):
        from unittest import mock
        from tests.test_ipasen import FakeSeneca
        self.client.session.cookie_jar.clear()
        await self.pair("Dieta")
        dieta = self.db.execute("SELECT id FROM members WHERE name = 'Dieta'").fetchone()[0]
        login = {"username": "madre.ejemplo", "password": "secreto-1", "member_id": dieta}
        resp = await self.client.post("/api/settings/school/ipasen", json=login, headers=H)
        self.assertEqual(resp.status, 403)   # a child never adds school logins
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        with mock.patch("urllib.request.urlopen", FakeSeneca(sons=[{"fullname": "Dieta Ejemplo", "enrollment": 501}])):
            asked = await (await self.client.post("/api/settings/school/ipasen", json=login, headers=H)).json()
            self.assertTrue(asked["code_needed"])
            self.assertEqual(asked["message"], "6** *** *12")
            wrong = await self.client.post("/api/settings/school/ipasen", headers=H,
                                           json={**login, "code": "111111", "pending": asked["pending"]})
            good = await self.client.post("/api/settings/school/ipasen", headers=H,
                                          json={**login, "code": "123456", "pending": asked["pending"]})
        self.assertEqual((wrong.status, good.status), (400, 200))
        text = await (await self.client.get("/api/settings")).text()
        self.assertNotIn("secreto-1", text)
        self.assertNotIn("DEVICE-1", text)
        self.assertEqual(len(json.loads(text)["school_accounts"]["ipasen"]["accounts"]), 1)

    async def test_parent_adds_changes_and_archives_a_contact(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        dieta = self.db.execute("SELECT id FROM members WHERE name = 'Dieta'").fetchone()[0]
        resp = await self.client.post("/api/settings/contact", json={"member_id": dieta, "kind": "mobile",
                                                                     "value": "nie je číslo"}, headers=H)
        self.assertEqual(resp.status, 400)
        resp = await self.client.post("/api/settings/contact", json={"member_id": dieta, "kind": "school",
                                                                     "label": "ZŠ Lipová", "value": "Lipová 1"}, headers=H)
        contact = (await resp.json())["id"]
        await self.client.post("/api/settings/contact", json={"id": contact, "member_id": dieta, "kind": "school",
                                                              "label": "ZŠ Lipová", "value": "Lipová 2"}, headers=H)
        members = (await (await self.client.get("/api/settings")).json())["members"]
        self.assertEqual([c["value"] for m in members if m["id"] == dieta for c in m["contacts"]], ["Lipová 2"])
        await self.client.post("/api/settings/contact/archive", json={"id": contact}, headers=H)
        members = (await (await self.client.get("/api/settings")).json())["members"]
        self.assertEqual([c for m in members for c in m["contacts"]], [])
        self.assertIsNotNone(self.db.execute("SELECT archived_at FROM member_contacts WHERE id = ?",
                                             (contact,)).fetchone()[0])

    async def test_a_members_language_reaches_speech_and_the_model(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        otec = self.db.execute("SELECT id FROM members WHERE name = 'Otec'").fetchone()[0]
        self.assertEqual((await (await self.client.get("/api/me")).json())["lang"], "sk")
        resp = await self.client.post("/api/settings/language", json={"family": "xx"}, headers=H)
        self.assertEqual(resp.status, 400)
        with patch("zizi_app.settings_api._fetch_voice"):
            await self.client.post("/api/settings/language", json={"member_id": otec, "lang": "en"}, headers=H)
        self.assertEqual((await (await self.client.get("/api/me")).json())["lang"], "en")
        settings = await (await self.client.get("/api/settings")).json()
        self.assertEqual(settings["language"]["family"], "sk")
        self.assertEqual({m["name"]: m["lang"] for m in settings["members"]}["Otec"], "en")
        await self.client.post("/api/transcribe", data=b"\0" * 2000, headers={**H, "Content-Type": "audio/webm"})
        self.assertEqual(self.voice.lang, "en")
        await self.client.post("/api/speak", json={"text": "Hi"}, headers=H)
        self.assertEqual(self.voice.lang, "en")
        await self.events(await self.client.post("/api/chat", json={"text": "Hi"}, headers=H))
        self.assertIn("Always answer in English", self.hermes.requests[-1][1]["messages"][0]["content"])
        with patch("zizi_app.settings_api._fetch_voice"):
            await self.client.post("/api/settings/language", json={"member_id": otec, "lang": ""}, headers=H)
        self.assertEqual((await (await self.client.get("/api/me")).json())["lang"], "sk")

    async def test_only_parents_handle_the_own_claude(self):
        await self.pair("Dieta")
        self.assertEqual((await self.client.get("/api/settings/claude")).status, 403)
        resp = await self.client.post("/api/settings/claude/change", json={"branch": "x", "action": "apply"},
                                      headers=H)
        self.assertEqual(resp.status, 403)
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        with patch("zizi_app.own_claude.installed", return_value=True), \
                patch("zizi_app.own_claude.signed_in", return_value=False), \
                patch("zizi_app.own_claude.changes", return_value=[]):
            state = await (await self.client.get("/api/settings/claude")).json()
            self.assertEqual((state["installed"], state["signed_in"], state["enabled"]), (True, False, False))
            await self.client.post("/api/settings/claude", json={"enabled": True}, headers=H)
            self.assertTrue((await (await self.client.get("/api/settings/claude")).json())["enabled"])
        with patch("zizi_app.own_claude.apply", side_effect=ValueError("Testy neprešli")), \
                patch("zizi_app.settings_api._restart_zizi") as restart:
            resp = await self.client.post("/api/settings/claude/change", json={"branch": "x", "action": "apply"},
                                          headers=H)
            self.assertEqual(resp.status, 400)
            restart.assert_not_called()

    async def test_conversation_is_off_until_a_parent_turns_it_on(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        otec = self.db.execute("SELECT id FROM members WHERE name = 'Otec'").fetchone()[0]
        self.assertFalse((await (await self.client.get("/api/me")).json())["conversation"])
        members = (await (await self.client.get("/api/settings")).json())["members"]
        self.assertEqual({m["conversation"] for m in members}, {False})
        self.db.execute("UPDATE members SET display_name = 'Tato' WHERE id = ?", (otec,))
        self.db.commit()
        await self.client.post("/api/settings/member", json={"id": otec, "conversation": True}, headers=H)
        self.assertEqual(self.db.execute("SELECT display_name FROM members WHERE id = ?", (otec,)).fetchone()[0], "Tato")
        self.assertTrue((await (await self.client.get("/api/me")).json())["conversation"])
        await self.client.post("/api/settings/member", json={"id": otec, "conversation": False}, headers=H)
        self.assertFalse((await (await self.client.get("/api/me")).json())["conversation"])
        resp = await self.client.post("/api/settings/member", json={"id": 999, "conversation": True}, headers=H)
        self.assertEqual(resp.status, 404)

    async def test_parent_sets_a_birth_date_and_the_age_limits(self):
        self.client.session.cookie_jar.clear()
        await self.pair("Otec")
        dieta = self.db.execute("SELECT id FROM members WHERE name = 'Dieta'").fetchone()[0]
        resp = await self.client.post("/api/settings/member", json={"id": dieta, "display_name": "Diet",
                                                                    "birth_date": "2014-01-14"}, headers=H)
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.db.execute("SELECT birth_date FROM members WHERE id = ?", (dieta,)).fetchone()[0],
                         "2014-01-14")
        resp = await self.client.post("/api/settings/web", json={"from_age": 15, "pages_from_age": 12}, headers=H)
        self.assertEqual(resp.status, 400)
        resp = await self.client.post("/api/settings/web", json={"from_age": 8, "pages_from_age": 12}, headers=H)
        self.assertEqual((await (await self.client.get("/api/settings")).json())["web"],
                         {"from_age": 8, "pages_from_age": 12})


class WithoutRepeatsTest(unittest.TestCase):
    def test_a_looped_sentence_is_kept_once(self):
        self.assertEqual(without_repeats("Zajtra o piatej ideme na tréning. Zajtra o piatej ideme na tréning. "
                                         "zajtra o piatej ideme na tréning. Prídeš?"),
                         "Zajtra o piatej ideme na tréning. Prídeš?")
        self.assertEqual(without_repeats("Zajtra o piatej ideme na tréning. Zajtra o piatej ideme na tréning. Zajtra o"),
                         "Zajtra o piatej ideme na tréning.")

    def test_a_loop_with_quotes_and_a_dropped_word_is_kept_once(self):
        looped = ('do Vianoc zostáva 19 dní. V sobotu je besiedka.“.“.“. Do Vianoc zostáva 19 dní. '
                  'V sobotu je besiedka. „.“. „Do Vianoc zostáva 19 dní. Sobotu je besiedka.“. „Do Vianoc')
        self.assertEqual(without_repeats(looped), "do Vianoc zostáva 19 dní. V sobotu je besiedka.")

    def test_a_part_matches_only_whole_words(self):
        self.assertEqual(without_repeats("Je to taký pekný deň. Je to tak."), "Je to taký pekný deň. Je to tak.")

    def test_no_lone_opening_quote_is_left(self):
        self.assertEqual(without_repeats("„Nefunguje teplá voda. Čo mám robiť?“."), "Nefunguje teplá voda. Čo mám robiť?")

    def test_different_sentences_stay(self):
        self.assertEqual(without_repeats("Ako sa máš? Dobre. Dobre, a ty?"), "Ako sa máš? Dobre. Dobre, a ty?")


class SpeakableTest(unittest.TestCase):
    def test_markup_and_emoji_are_not_read_aloud(self):
        self.assertEqual(speakable("**Ahoj** Martin! 😊\n- prvé\n- [druhé](http://x)"),
                         "Ahoj Martin! prvé druhé")
