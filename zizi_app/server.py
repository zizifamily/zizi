"""Zizi app server: the family's chat and voice app, served from this Mac.

The browser talks only to this server. It knows who is talking from the device cookie,
listens and speaks locally (voice.py) and asks Hermes on that device's behalf (hermes.py).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import shutil
import time
from collections import deque
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

import aiohttp
from aiohttp import web

from zizi_core import DEFAULT_DB_PATH, ZiziError
from zizi_core import (connect as _db_connect, credentials, family_calendar, heating, heating_schedule, holidays, llm,
                       school, settings, timetable)
from zizi_core import backup, locale, speaker, understand
from zizi_core.devices import APP_SOURCE, CODE_TTL, create_pairing_code, pair_device, revoke_device
from zizi_core.paths import DATA
import zizi_hass
import zizi_leaflets

from . import (chats, family_address, hermes, own_claude, home_api, home_teach, local, progress, push, settings_api,
               setup_api, speaker_api, tls, updates, vision)
from .common import COOKIE, body as _json, db as _db, device as _device, error as _error
from .voice import Voice, VoiceError, speakable

log = logging.getLogger("zizi_app")

STATIC = Path(__file__).resolve().parent / "static"
KEY_PATH = DATA / "app" / "hermes-api-key"
UPLOADS = DATA / "uploads"
MAX_TEXT = 4000
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_IMAGE_CHARS = 8 * 1024 * 1024
MAX_IMAGES = 6
KEEP_ALIVE_SECONDS = 5
# Six-digit codes: cap wrong guesses across all clients rather than per address.
PAIR_FAILURES_ALLOWED, PAIR_FAILURE_WINDOW = 10, 600

_SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; connect-src {connect}; media-src 'self' blob:; "
                                "img-src 'self' data: blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


@web.middleware
async def _guard(request: web.Request, handler):
    if moved := tls.redirect_for(request.host):
        if request.path.startswith("/api/"):
            return web.json_response({"error": f"Zizi sa presťahovala na https://{moved}", "moved": moved}, status=410)
        raise web.HTTPMovedPermanently(f"https://{moved}{request.path_qs}")
    if answer := local.preflight(request):
        return answer
    # Every state-changing call must carry a custom header: a page on another site cannot
    # add one without a CORS preflight, which this server grants only to its own main
    # address calling its home name (local.py).
    if request.method == "POST" and request.headers.get("X-Zizi") != "1":
        raise web.HTTPForbidden(text="missing X-Zizi header")
    response = await handler(request)
    response.headers.update(_SECURITY_HEADERS)
    response.headers["Content-Security-Policy"] = _SECURITY_HEADERS["Content-Security-Policy"].format(
        connect=local.connect_sources())
    if request.path.startswith("/static/"):   # kept, but checked each time: a fix shows on the next open
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


async def root_file(request: web.Request) -> web.FileResponse:
    # The manifest and the service worker must live at the root to cover the whole app.
    return web.FileResponse(STATIC / request.match_info["name"], headers={"Cache-Control": "no-cache"})


async def pair(request: web.Request) -> web.Response:
    failures: deque = request.app["pair_failures"]
    while failures and failures[0] < time.monotonic() - PAIR_FAILURE_WINDOW:
        failures.popleft()
    if len(failures) >= PAIR_FAILURES_ALLOWED:
        return _error(429, "Priveľa nesprávnych kódov. Skús to znova o pár minút.")
    body = await _json(request)
    conn = _db(request)
    try:
        token, who = pair_device(conn, str(body.get("code", "")), str(body.get("name", "")))
    except ZiziError as exc:
        failures.append(time.monotonic())
        return _error(400, str(exc))
    finally:
        conn.close()
    log.info("paired a device for member #%s", who.member_id)
    response = web.json_response({"name": who.name, "role": who.role})
    response.set_cookie(COOKIE, token, max_age=5 * 365 * 24 * 3600, httponly=True, samesite="Strict",
                        secure=request.secure, path="/")
    return response


async def me(request: web.Request) -> web.Response:
    _, who = _device(request)
    conn = _db(request)
    try:
        conversation = settings_api.conversation_on(conn, who.member_id)
        lang = locale.member_lang(conn, who.member_id)
    finally:
        conn.close()
    return web.json_response({"name": who.name, "role": who.role, "room": who.assurance != "high",
                              "home": tls.home_name(), "model": llm.main_model().removeprefix("zizi-"),
                              "conversation": conversation, "lang": lang})


async def logout(request: web.Request) -> web.Response:
    public_id, _ = _device(request)
    conn = _db(request)
    try:
        revoke_device(conn, public_id)
    finally:
        conn.close()
    response = web.json_response({"ok": True})
    response.del_cookie(COOKIE, path="/")
    return response


def _photos(body: dict) -> list[str]:
    images = body.get("images") or []
    if not isinstance(images, list) or len(images) > MAX_IMAGES or not all(
            isinstance(i, str) and i.startswith("data:image/") and len(i) <= MAX_IMAGE_CHARS for i in images):
        raise web.HTTPBadRequest(text=json.dumps({"error": f"Najviac {MAX_IMAGES} fotiek, každá do 6 MB."}),
                                 content_type="application/json")
    return images


async def chat(request: web.Request) -> web.StreamResponse:
    """Server-sent events: session, tool, text …, then timetable (per photo that is one), done or error."""
    public_id, who = _device(request)
    body = await _json(request)
    text = str(body.get("text", "")).strip()
    if not text or len(text) > MAX_TEXT:
        return _error(400, "Správa je prázdna alebo pridlhá.")
    images = _photos(body)
    session_id = str(body.get("session_id") or "")
    voice = bool(body.get("voice"))
    conn = _db(request)
    try:
        mine = chats.owns(conn, session_id, who, public_id) if session_id else False
        if mine is None:   # a conversation from before the app kept history: this device's own only
            mine = hermes.owns_session(public_id, session_id)
        # Speaker check: a spoken or dictated turn whose voice is not the parent's runs with
        # child rights, in a conversation of its own that stays restricted; a parent's turn
        # never continues a restricted one.
        verdict = speaker_api.turn_verdict(request.app, conn, who, public_id, text, voice)
        restricted = verdict in (speaker.MISMATCH, speaker.UNCLEAR)
        if not mine or speaker.restricted(conn, session_id) != restricted:
            session_id = hermes.new_session_id(public_id)
        if restricted:
            speaker.restrict(conn, session_id, who.member_id, verdict)
        acting = speaker_api.acting(conn, who, verdict)
        shown = text if not images else f"({len(images)} {'fotka' if len(images) == 1 else 'fotky'}) {text}"
        chats.record(conn, session_id, who, public_id, "me", shown)
    finally:
        conn.close()

    def remember(answer: str) -> None:
        conn = _db(request)
        try:
            chats.record(conn, session_id, who, public_id, "zizi", answer)
        finally:
            conn.close()

    response = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
    await response.prepare(request)
    writing = asyncio.Lock()
    gone = False

    async def write(chunk: bytes) -> None:
        # A phone that dropped the connection (locked screen, Safari giving up on a quiet
        # stream) must not stop the answer: it is finished and kept in the history.
        nonlocal gone
        if gone:
            return
        async with writing:
            try:
                await response.write(chunk)
            except (ConnectionError, aiohttp.ClientConnectionResetError):
                gone = True

    async def send(event: str, data) -> None:
        await write(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())

    async def keep_alive() -> None:
        # Reading a photo or loading the model can take a while before the first word;
        # a comment line now and then keeps the phone from closing a silent stream.
        while not gone:
            await asyncio.sleep(KEEP_ALIVE_SECONDS)
            await write(b": ping\n\n")

    pinger = asyncio.create_task(keep_alive())
    work = asyncio.create_task(_answer(request, who, public_id, session_id, text, images, send, remember, response,
                                       voice=voice, acting=acting))
    work.add_done_callback(lambda _: pinger.cancel())
    # Kept until done: a cancelled request (the phone went away) must not cancel the answer.
    request.app["answers"].add(work)
    work.add_done_callback(request.app["answers"].discard)
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        gone = True
        raise


async def _answer(request, who, public_id, session_id, text, images, send, remember, response, voice=False,
                  acting=None):
    await send("session", session_id)
    conn = _db(request)
    try:
        lang = locale.member_lang(conn, who.member_id)
    finally:
        conn.close()
    if acting is not None and acting != who:
        await send("restricted", True)   # the app says this answer is a child's
        who = acting
    # Zizi's own checks read Slovak: a Czech or English message is read through its translation.
    routed = await asyncio.to_thread(understand.routing_text, text, lang)
    if not images:
        # House-guide drafts and heating commands are answered by the app, not the model.
        reply = home_teach.confirm(request, who, public_id, routed)
        reply = reply or await asyncio.get_running_loop().run_in_executor(
            None, heating.handle, who, (APP_SOURCE, public_id), routed)
        if reply:
            reply = await asyncio.to_thread(understand.in_lang, reply, lang)
            remember(reply)
            await send("text", reply)
            await send("done", True)
            return response
    # Photos are checked for timetables first, so Zizi knows what the app already did with them.
    notes = []
    for found in await _timetables(request, who, text, images) if images else []:
        await send("timetable", found)
        notes.append(f"aplikácia uložila rozvrh hodín z fotky pre {found['name']}" if found["saved"]
                     else "na fotke je rozvrh hodín; aplikácia sa používateľa pýta, komu patrí")
    if images and not notes:
        # A parent showing where something is: a draft for the house guide, saved after a yes.
        reply = await home_teach.propose(request, who, public_id, text, images)
        if reply:
            remember(reply)
            await send("text", reply)
            await send("done", True)
            return response
    asked = text + (f"\n\n(Poznámka aplikácie: {'; '.join(notes)}. Neponúkaj, že ho uložíš.)" if notes else "")
    answer = []
    repeats = hermes.Repeats()
    switched = request.app.get("last_voice") not in (None, voice) and llm.voice_model() == llm.main_model()
    request.app["last_voice"] = voice
    shown = asyncio.create_task(_show_steps(request, routed, len(images), send, switched, lang))
    try:
        async for kind, value in hermes.chat(request.app["http"], request.app["hermes_url"],
                                             request.app["api_key"], public_id, session_id, asked, images,
                                             voice=voice, lang=lang):
            if kind == "tool":
                repeats.tool()
            if kind == "text":
                value = repeats.text(value)
                if not value:
                    continue
                answer.append(value)
            shown.cancel()   # a tool of its own or the first words: Zizi says what she does now
            await send(kind, value)
        await send("done", True)
    except hermes.HermesError as exc:
        await send("error", _not_answering(str(exc), lang))
    finally:
        shown.cancel()
        remember("".join(answer))   # also what arrived before a failure or a closed tab
    return response


_NOT_ANSWERING = {"cs": "Zizi teď neodpovídá", "en": "Zizi is not answering right now"}


def _not_answering(message: str, lang: str) -> str:
    """Hermes' failure in the member's language (no model to translate it: something is down)."""
    own = _NOT_ANSWERING.get(lang)
    return message.replace("Zizi teraz neodpovedá", own, 1) if own else message


STEP_SECONDS = 0.9


async def _show_steps(request, text: str, photos: int, send, switched: bool = False, lang: str = "sk") -> None:
    """What Zizi looks into for this question, one line after another, then "Premýšľam…";
    first "Pripravujem sa…" when this answer is the first after a switch between voice and writing."""
    def find() -> list[str]:
        conn = _db(request)
        try:
            return progress.steps(conn, text, photos, lang)
        finally:
            conn.close()
    try:
        lines = await asyncio.to_thread(find)
    except Exception as exc:   # only a nicety: the answer comes either way
        log.warning("progress steps failed: %s", type(exc).__name__)
        lines = [progress.label(progress.THINKING, lang)]
    if switched:
        lines = [progress.label(progress.PREPARING, lang), *lines]
    for i, line in enumerate(lines):
        await send("step", line)
        if i < len(lines) - 1:
            await asyncio.sleep(STEP_SECONDS)


async def calendar_events(request: web.Request) -> web.Response:
    """Entries and birthdays between ?from and ?to (at most a year), with who may change what."""
    public_id, who = _device(request)
    try:
        first = date.fromisoformat(request.query.get("from", ""))
        last = date.fromisoformat(request.query.get("to", ""))
    except ValueError:
        return _error(400, "Neplatné obdobie.")
    if last < first or (last - first).days > 400:
        return _error(400, "Neplatné obdobie.")
    conn = _db(request)
    try:
        events = family_calendar.occurrences(conn, first, last)
        for e in events:
            e["editable"] = e["id"] is not None and family_calendar.can_edit(who, e)
            e.pop("created_by", None)
        members = [{"id": m["id"], "name": m["who"]} for m in family_calendar._members(conn)]
    finally:
        conn.close()
    return web.json_response({"events": events, "members": members, "can_add": family_calendar.can_edit(who, None),
                              "kinds": family_calendar.KINDS})


async def calendar_save(request: web.Request) -> web.Response:
    public_id, who = _device(request)
    body = await _json(request)
    conn = _db(request)
    try:
        event_id = family_calendar.save(conn, who, body)
    except PermissionError as exc:
        return _error(403, str(exc))
    except (ValueError, TypeError) as exc:
        return _error(400, str(exc) or "Neplatné údaje.")
    finally:
        conn.close()
    return web.json_response({"id": event_id})


async def calendar_delete(request: web.Request) -> web.Response:
    public_id, who = _device(request)
    conn = _db(request)
    try:
        family_calendar.remove(conn, who, int(request.match_info["id"]))
    except PermissionError as exc:
        return _error(403, str(exc))
    except ValueError as exc:
        return _error(404, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def chat_list(request: web.Request) -> web.Response:
    public_id, who = _device(request)
    conn = _db(request)
    try:
        return web.json_response({"chats": chats.listing(conn, who, public_id),
                                  "children": chats.children_listing(conn, who)})
    finally:
        conn.close()


async def chat_messages(request: web.Request) -> web.Response:
    public_id, who = _device(request)
    session_id = request.match_info["id"]
    conn = _db(request)
    try:
        whose = chats.readable(conn, session_id, who, public_id)
        if not whose:
            return _error(404, "Rozhovor sa nenašiel.")
        return web.json_response({"id": session_id, "messages": chats.messages(conn, session_id),
                                  "readonly": whose == "child"})
    finally:
        conn.close()


async def chat_hide(request: web.Request) -> web.Response:
    public_id, who = _device(request)
    session_id = request.match_info["id"]
    conn = _db(request)
    try:
        if not chats.owns(conn, session_id, who, public_id):
            return _error(404, "Rozhovor sa nenašiel.")
        chats.hide(conn, session_id)
        return web.json_response({"ok": True})
    finally:
        conn.close()


async def chat_adopt(request: web.Request) -> web.Response:
    """The conversation a device kept in its browser before history moved to this Mac."""
    public_id, who = _device(request)
    body = await _json(request)
    session_id, history = str(body.get("session_id") or ""), body.get("history")
    if not hermes.owns_session(public_id, session_id) or not isinstance(history, list):
        return _error(400, "Tento rozhovor sa nedá prevziať.")
    conn = _db(request)
    try:
        return web.json_response({"ok": chats.adopt(conn, session_id, who, public_id, history[-200:])})
    finally:
        conn.close()


async def _timetables(request: web.Request, who, text: str, images: list[str]) -> list[dict]:
    """For each photo that is a timetable: save it for the child it names, or ask whose it is."""
    if who.assurance != "high":
        return []
    read = []
    for image in images:
        raw = base64.b64decode(image.split(",", 1)[1])
        try:
            answer = await vision.read_timetable(request.app["http"], raw, request.app["ollama_url"])
            if answer.get("is_timetable"):
                read.append((raw, answer, timetable.validate(answer)))
        except (vision.VisionError, ZiziError):
            log.info("a photo could not be checked for a timetable")
    found = []
    for raw, answer, data in read:
        name = _keep_upload(request, raw)
        conn = _db(request)
        try:
            # The name on the photo decides; the message only when one photo is a timetable.
            member = timetable.owner(conn, who, answer.get("student") or "", text if len(read) == 1 else "")
            members = [{"id": m["id"], "name": m["who"]} for m in timetable.visible_members(conn, who)]
            if member is not None:
                timetable.save(conn, who, member, data, name)
        finally:
            conn.close()
        found.append({"saved": member is not None, "member": member, "members": members, "data": data, "image": name,
                      "name": next((m["name"] for m in members if m["id"] == member), None)})
    return found


def _keep_upload(request: web.Request, image: bytes) -> str:
    uploads: Path = request.app["uploads"]
    uploads.mkdir(parents=True, exist_ok=True)
    name = f"rozvrh-{datetime.now():%Y%m%d-%H%M%S-%f}.jpg"
    (uploads / name).write_bytes(image)
    (uploads / name).chmod(0o600)
    return name


VOICE_DEBUG_KEEP = 10


def _keep_for_diagnosis(folder: Path, conn, audio: bytes, content_type: str, text: str, who) -> None:
    """With the parents' consent (setting voice.debug_until, a date), keep the last few
    recordings and what was heard, on this Mac only, to check what reaches recognition.
    Past that date the folder is deleted."""
    until = settings.get(conn, "voice.debug_until")
    if not until or date.today().isoformat() > until:
        if folder.exists():
            shutil.rmtree(folder)
        return
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    ext = "mp4" if "mp4" in content_type else "webm" if "webm" in content_type else "wav"
    (folder / f"{stamp}.{ext}").write_bytes(audio)
    (folder / f"{stamp}.json").write_text(json.dumps(
        {"heard": text, "member": who.member_id, "type": content_type}, ensure_ascii=False))
    for old in sorted(folder.glob("*.json"))[:-VOICE_DEBUG_KEEP]:
        for f in folder.glob(old.stem + ".*"):
            f.unlink()


async def transcribe(request: web.Request) -> web.Response:
    public_id, who = _device(request)
    audio = await request.read()
    if not audio:
        return _error(400, "Nahrávka je prázdna.")
    conn = _db(request)
    try:
        names = [r[0] for r in conn.execute("SELECT COALESCE(display_name, name) FROM members ORDER BY id")]
        lang = locale.member_lang(conn, who.member_id)
    finally:
        conn.close()
    # The speaker check runs beside recognition; it never fails the turn (speaker_api).
    checked = asyncio.create_task(asyncio.to_thread(
        speaker_api.check, request.app, lambda: _db(request), who, public_id, audio))
    try:
        text = await asyncio.to_thread(request.app["voice"].transcribe, audio, names, lang)
    except VoiceError as exc:
        await asyncio.gather(checked, return_exceptions=True)
        return _error(400, str(exc))
    try:
        verdict = await checked
    except Exception as exc:
        log.warning("speaker check failed: %s", type(exc).__name__)
        verdict = speaker.UNCLEAR
    if text:
        speaker_api.heard(request.app, public_id, text, verdict)
    conn = _db(request)
    try:
        _keep_for_diagnosis(request.app["voice_debug"], conn, audio, request.content_type, text, who)
    finally:
        conn.close()
    return web.json_response({"text": text})


CHATTERBOX_URL = "http://127.0.0.1:8772/speak"
CHATTERBOX_SECONDS = 120   # sentences queue up behind each other in the service


async def speak(request: web.Request) -> web.Response:
    _, who = _device(request)
    text = str((await _json(request)).get("text", "")).strip()[:MAX_TEXT]
    conn = _db(request)
    try:
        engine = settings.get(conn, "voice.engine", "piper")
        lang = locale.member_lang(conn, who.member_id)
        piper_voice = locale.voice_for(conn, lang)
    finally:
        conn.close()
    if engine == "chatterbox" and lang == "sk":
        # The trial voice runs as its own service (zizi_tts); Lili reads whatever it cannot.
        try:
            async with request.app["http"].post(CHATTERBOX_URL, json={"text": speakable(text, lang)},
                                                timeout=aiohttp.ClientTimeout(total=CHATTERBOX_SECONDS)) as resp:
                if resp.status == 200:
                    return web.Response(body=await resp.read(), content_type="audio/wav")
                log.warning("Chatterbox answered %s; Lili reads instead", resp.status)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            log.warning("Chatterbox failed (%s); Lili reads instead", type(exc).__name__)
    audio = await asyncio.to_thread(request.app["voice"].speak, text, lang, piper_voice)
    return web.Response(body=audio, content_type="audio/wav")


def _timetable_target(request: web.Request, who, raw_member) -> int:
    """The member a timetable is for, if the speaker may set it."""
    try:
        member = int(raw_member or who.member_id)
    except ValueError:
        raise web.HTTPBadRequest(text="invalid member")
    conn = _db(request)
    try:
        allowed = {m["id"] for m in timetable.visible_members(conn, who)} | (
            {who.member_id} if who.assurance == "high" else set())
    finally:
        conn.close()
    if member not in allowed:
        raise web.HTTPForbidden(text=json.dumps({"error": "Tento rozvrh nemôžeš meniť."}),
                                content_type="application/json")
    return member


async def timetable_save(request: web.Request) -> web.Response:
    _, who = _device(request)
    body = await _json(request)
    member = _timetable_target(request, who, body.get("member"))
    image = Path(str(body.get("image") or "")).name
    image = image if image and (request.app["uploads"] / image).exists() else None
    previous = body.get("previous_member")
    conn = _db(request)
    try:
        timetable.save(conn, who, member, body.get("data") or {}, image)
        if previous and image and int(previous) != member:
            timetable.withdraw(conn, who, _timetable_target(request, who, previous), image)
    except ZiziError as exc:
        return _error(400, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def attachment(request: web.Request) -> web.StreamResponse:
    _, who = _device(request)
    conn = _db(request)
    try:
        found = school.attachment_file(conn, who, int(request.match_info["id"]))
    finally:
        conn.close()
    if found is None or not Path(found[1]).exists():
        raise web.HTTPNotFound(text="Táto príloha nie je k dispozícii.")
    name, path = found
    return web.FileResponse(path, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "private, no-store"})


async def pairing_members(request: web.Request) -> web.Response:
    _, who = _device(request)
    if who.role != "parent" or who.assurance != "high":
        return _error(403, "Nové zariadenie môže pridať iba rodič.")
    conn = _db(request)
    try:
        members = [{"id": m["id"], "name": m["who"]} for m in conn.execute(
            "SELECT id, COALESCE(display_name, name) AS who FROM members ORDER BY id")]
    finally:
        conn.close()
    return web.json_response({"members": members})


async def pairing_code(request: web.Request) -> web.Response:
    """A one-time code a parent shows on this device to pair another one."""
    _, who = _device(request)
    body = await _json(request)
    conn = _db(request)
    try:
        row = conn.execute("SELECT name FROM members WHERE id = ?", (body.get("member"),)).fetchone()
        if row is None:
            return _error(400, "Neznámy člen rodiny.")
        code = create_pairing_code(conn, who, row["name"], "medium" if body.get("room") else "high")
    except ZiziError as exc:
        return _error(403, str(exc))
    finally:
        conn.close()
    return web.json_response({"code": code, "minutes": CODE_TTL.seconds // 60})


async def _edupage_every_half_hour() -> None:
    """Keep the schools' news fresh; a failed run (EduPage down, changed web) waits for the next."""
    from zizi_edupage.sync import SYNC_MINUTES, sync
    while True:
        if credentials.is_set("edupage.password"):
            try:
                result = await asyncio.to_thread(sync)
                log.info("EduPage: %s", result)
            except Exception as exc:   # recorded in settings by sync(); keep the loop alive
                log.warning("EduPage sync failed: %s", type(exc).__name__)
        await asyncio.sleep(SYNC_MINUTES * 60)


async def _school_accounts_every_half_hour() -> None:
    """Bakaláři, Librus, WebUntis, KRÉTA, iPasen, Adservio, Roble, DidUP, ClasseViva, Somtoday, Magister, Parro, NZ.UA, LoPolis, eAsistent: the schools' news like EduPage's; a failed account waits for the next run."""
    from .settings_api import _school_systems
    while True:
        for name, (module, sync) in _school_systems().items():
            conn = _db_connect()
            try:
                has_accounts = bool(module.accounts(conn))
            finally:
                conn.close()
            if has_accounts:
                try:
                    log.info("%s: %s", name, await asyncio.to_thread(sync))
                except Exception as exc:   # keep the loop alive; the status line tells the parents
                    log.warning("%s sync failed: %s", name, type(exc).__name__)
        await asyncio.sleep(30 * 60)


def _run_heating_programs(failed: dict[int, float]) -> None:
    """Apply each room's due program point; a thermostat that did not answer is tried again
    after a few minutes, until it does or the next point takes over."""
    conn = _db_connect()
    try:
        for row, at in heating_schedule.due(conn, datetime.now()):
            if time.monotonic() - failed.get(row["id"], -1e9) < heating_schedule.RETRY_MINUTES * 60:
                continue
            try:
                result = heating._run("set", row["room"], "--target", str(row["target"]))
            except Exception as exc:   # subprocess, JSON: logged by heating._run, retried later
                result = {"ok": False, "error": type(exc).__name__}
            if result.get("ok"):
                heating._STATUS = None   # the next reading must show the new setting
                failed.pop(row["id"], None)
                heating_schedule.applied(conn, row["id"], at, f"ok {row['target']} °C")
                log.info("heating program: %s %s → %s °C", row["room"], at, row["target"])
            else:
                failed[row["id"]] = time.monotonic()
                log.warning("heating program: %s %s failed: %s", row["room"], at, result.get("error"))
    finally:
        conn.close()


async def _heating_programs_every_minute() -> None:
    failed: dict[int, float] = {}
    while True:
        try:
            await asyncio.to_thread(_run_heating_programs, failed)
        except Exception as exc:   # keep the loop alive; the next minute tries again
            log.warning("heating programs failed: %s", type(exc).__name__)
        await asyncio.sleep(60)


async def _thermostat_addresses() -> None:
    """Every 5 minutes: thermostats Home Assistant lost (new addresses after a power cut) found again."""
    while True:
        if zizi_hass.THERMOSTATS.exists():
            try:
                moved = await asyncio.to_thread(zizi_hass.readdress)
                if moved:
                    heating._STATUS = None
                    log.info("thermostats at new addresses: %s", ", ".join(moved))
            except Exception as exc:   # Home Assistant down: the next round tries again
                log.warning("thermostat addresses failed: %s", type(exc).__name__)
        await asyncio.sleep(300)


async def _holidays_monthly(app: web.Application) -> None:
    """The chosen country's holidays, updated once at the start of each month."""
    def run() -> None:
        conn = _db_connect(app["db_path"])
        try:
            if holidays.due(conn, date.today()):
                log.info("holidays: %d in the calendar", holidays.sync(conn, date.today()))
        finally:
            conn.close()
    while True:
        try:
            await asyncio.to_thread(run)
        except Exception as exc:   # offline: the next check tries again
            log.warning("holidays update failed: %s", type(exc).__name__)
        await asyncio.sleep(6 * 3600)


async def _leaflets_daily(app: web.Application) -> None:
    """The official medicine leaflets of the family's country, fetched once it is chosen (zizi_leaflets)."""
    def run() -> None:
        conn = _db_connect(app["db_path"])
        try:
            if zizi_leaflets.due(conn, date.today()):
                zizi_leaflets.sync(conn, log=log.info)
        finally:
            conn.close()
    await asyncio.sleep(120)   # after the start, when the server is quiet
    while True:
        try:
            await asyncio.to_thread(run)
        except Exception as exc:   # offline: the next check tries again
            log.warning("leaflets update failed: %s", type(exc).__name__)
        await asyncio.sleep(3 * 3600)


async def _backup_nightly(app: web.Application) -> None:
    """The family's backup to the chosen disk, once a night (zizi_core.backup)."""
    def run() -> str | None:
        conn = _db_connect(app["db_path"])
        try:
            return backup.run_if_due(conn)
        finally:
            conn.close()
    while True:
        try:
            result = await asyncio.to_thread(run)
            if result:
                log.info("backup: %s", result)
        except Exception as exc:   # keep the loop alive; the next round tries again
            log.warning("backup failed: %s", type(exc).__name__)
        await asyncio.sleep(600)


async def _updates_every_six_hours() -> None:
    """Whether a newer Zizi is out, for Settings → System; updating is the parents' choice."""
    while True:
        try:
            state = await asyncio.to_thread(updates.check)
            if state["behind"]:
                log.info("update available: %d changes", state["behind"])
        except Exception as exc:   # offline: the next round tries again
            log.warning("update check failed: %s", type(exc).__name__)
        await asyncio.sleep(6 * 3600)


async def _on_startup(app: web.Application) -> None:
    app["http"] = aiohttp.ClientSession()
    if app["sync_edupage"]:
        app["edupage"] = asyncio.create_task(_edupage_every_half_hour())
        app["school_accounts"] = asyncio.create_task(_school_accounts_every_half_hour())
        app["heating_programs"] = asyncio.create_task(_heating_programs_every_minute())
        app["thermostat_addresses"] = asyncio.create_task(_thermostat_addresses())
        app["notifications"] = asyncio.create_task(push.every_minute(app))
        app["family_address"] = asyncio.create_task(family_address.keep_address())
        app["own_claude"] = own_claude.OwnClaude()
        app["own_claude_loop"] = asyncio.create_task(
            own_claude.keep_running(lambda: _db_connect(app["db_path"]), "", app["own_claude"]))
        app["holidays"] = asyncio.create_task(_holidays_monthly(app))
        app["backup"] = asyncio.create_task(_backup_nightly(app))
        app["leaflets"] = asyncio.create_task(_leaflets_daily(app))
        app["updates"] = asyncio.create_task(_updates_every_six_hours())
    # Load Whisper and Piper in the background: the server answers meanwhile.
    app["warm_up"] = asyncio.create_task(asyncio.to_thread(app["voice"].warm_up))
    if app["sync_edupage"]:   # the real app only: the voice-mode model ready in memory
        app["voice_model"] = asyncio.create_task(asyncio.to_thread(settings_api.voice_model_for))


async def _on_cleanup(app: web.Application) -> None:
    await app["http"].close()
    # Remote Control keeps running across app restarts (an applied change restarts the app);
    # the next run adopts it. Only the switch in Settings stops it.


def make_app(api_key: str, voice: Voice, db_path: Path | str = DEFAULT_DB_PATH,
             hermes_url: str = hermes.API_URL, ollama_url: str = vision.OLLAMA_CHAT,
             uploads: Path = UPLOADS, sync_edupage: bool = False,
             credentials_path: Path = credentials.CREDENTIALS_PATH, speaker_model=None) -> web.Application:
    app = web.Application(middlewares=[_guard], client_max_size=MAX_AUDIO_BYTES)
    app["api_key"], app["voice"], app["pair_failures"] = api_key, voice, deque()
    app["db_path"], app["hermes_url"], app["ollama_url"], app["uploads"] = db_path, hermes_url, ollama_url, uploads
    app["sync_edupage"], app["credentials_path"] = sync_edupage, credentials_path
    app["answers"] = set()
    app["voice_debug"] = uploads.parent / "voice-debug"   # data/voice-debug beside data/uploads
    app["push_keys"] = uploads.parent / "push"
    app.router.add_get("/", index)
    app.router.add_get("/{name:manifest\\.webmanifest|sw\\.js}", root_file)
    app.router.add_static("/static", STATIC)
    app.router.add_post("/api/pair", pair)
    app.router.add_get("/api/me", me)
    app.router.add_post("/api/logout", logout)
    app.router.add_post("/api/chat", chat)
    app.router.add_get("/api/calendar", calendar_events)
    app.router.add_post("/api/calendar/save", calendar_save)
    app.router.add_post("/api/calendar/{id:\\d+}/delete", calendar_delete)
    app.router.add_get("/api/chats", chat_list)
    app.router.add_post("/api/chats/adopt", chat_adopt)
    app.router.add_get("/api/chats/{id}", chat_messages)
    app.router.add_post("/api/chats/{id}/hide", chat_hide)
    app.router.add_post("/api/transcribe", transcribe)
    app.router.add_post("/api/speak", speak)
    settings_api.register(app)
    speaker_api.register(app, speaker_model)
    setup_api.register(app)
    home_api.register(app)
    push.register(app)
    local.register(app)
    app.router.add_get("/api/pairing/members", pairing_members)
    app.router.add_post("/api/pairing/code", pairing_code)
    app.router.add_post("/api/timetable/save", timetable_save)
    app.router.add_get(school.DOWNLOAD_PATH + "{id:\\d+}", attachment)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not KEY_PATH.exists():
        raise SystemExit(f"Chýba {KEY_PATH}: kľúč k Hermes API serveru (rovnaký ako API_SERVER_KEY).")
    # "zizi.local" resolves to the IPv6 link-local address first and browsers do not fall back,
    # so the home network means IPv6 too.
    host = ["0.0.0.0", "::"] if args.host == "0.0.0.0" else args.host
    asyncio.run(_serve(make_app(KEY_PATH.read_text().strip(), Voice(), sync_edupage=True), host, args.port))


async def _serve(app: web.Application, host: list[str] | str, port: int) -> None:
    """Plain http on the given port; https on tls.HTTPS_PORTS once a certificate exists."""
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    for one in host if isinstance(host, list) else [host]:
        await web.TCPSite(runner, one, port).start()
    log.info("Zizi app on http://%s:%d", host, port)
    try:
        await tls.keep_https(runner, host)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
