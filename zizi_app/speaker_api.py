"""Speaker check in the app: enrollment in Settings and the check on each voice turn.

Enrollment (parents only, on their own device): the app sends a few recorded sentences one by
one; each becomes an embedding held in memory until the last, then only their mean is stored
(zizi_core.speaker). The recordings are never written anywhere.

On a voice turn: /api/transcribe also compares the recording with the fingerprint of the
parent the device belongs to and remembers the verdict for a few minutes; the next chat turn
that is spoken (voice) or carries the dictated words uses it (turn_verdict). Typed turns are
not checked. Any failure counts as unclear, never as a crash of the voice turn.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import date

from aiohttp import web

from zizi_core import speaker
from zizi_core.identity import Identity

from .common import db, device, error
from . import speaker_model
from .speaker_model import MODEL_NAME, SpeakerModel
from .voice import VoiceError, decode

log = logging.getLogger("zizi_app.speaker")

HEARD_SECONDS = 600     # a verdict waits this long for its chat turn
MAX_SAMPLE_BYTES = 5 * 1024 * 1024
_WORDS_RE = re.compile(r"\w+")


def _model(app: web.Application) -> SpeakerModel:
    return app["speaker_model"]


def _own_parent(request: web.Request) -> tuple[str, Identity]:
    public_id, who = device(request)
    if not speaker.can_enroll(who):
        raise web.HTTPForbidden(text=json.dumps({"error": "Hlasový odtlačok je len pre rodičov na ich zariadení.",
                                                 "code": "parents_only"}), content_type="application/json")
    return public_id, who


def state(app: web.Application, conn, who: Identity) -> dict:
    """What Settings shows: whether the check can run, the parent's fingerprint, recent decisions."""
    available = _model(app).available()
    return {"available": available, "reason": None if available else "model_missing",
            "downloading": app["speaker_download"]["running"],
            "enrolled": speaker.enrolled(conn, who.member_id), "recent": speaker.recent(conn, who.member_id),
            "threshold": speaker.threshold(conn), "sentences": speaker.SENTENCES,
            "min_samples": speaker.MIN_SAMPLES, "collected": len(app["speaker_enrolling"].get(who.member_id, []))}


async def get_state(request: web.Request) -> web.Response:
    _, who = _own_parent(request)
    conn = db(request)
    try:
        return web.json_response(state(request.app, conn, who))
    finally:
        conn.close()


async def download(request: web.Request) -> web.Response:
    """Fetch the model in the background, as the voices are fetched on first use."""
    _, who = _own_parent(request)
    app = request.app
    if not _model(app).available() and not app["speaker_download"]["running"]:
        app["speaker_download"]["running"] = True

        def fetch() -> None:
            try:
                speaker_model.download(_model(app).path)
            except Exception as exc:   # offline or a changed file: Settings still says it is missing
                log.warning("speaker model download failed: %s", type(exc).__name__)
            finally:
                app["speaker_download"]["running"] = False
        asyncio.get_running_loop().run_in_executor(None, fetch)
    conn = db(request)
    try:
        return web.json_response(state(app, conn, who))
    finally:
        conn.close()


async def sample(request: web.Request) -> web.Response:
    """One recorded sentence; ?first=1 starts a new enrollment."""
    _, who = _own_parent(request)
    model = _model(request.app)
    if not model.available():
        return web.json_response({"error": "model_missing", "code": "model_missing"}, status=409)
    audio = await request.read()
    if not audio or len(audio) > MAX_SAMPLE_BYTES:
        return web.json_response({"error": "empty", "code": "empty"}, status=400)
    pending = request.app["speaker_enrolling"]
    if request.query.get("first") == "1":
        pending.pop(who.member_id, None)

    def embed() -> tuple[float, list[float] | None]:
        pcm = decode(audio)
        seconds = model.seconds(pcm)
        return seconds, model.embed(pcm) if seconds >= speaker.ENROLL_MIN_SECONDS else None
    try:
        seconds, embedding = await asyncio.to_thread(embed)
    except (VoiceError, ValueError):
        return web.json_response({"error": "unclear", "code": "unclear"}, status=400)
    except Exception as exc:   # the model failed: say so, keep the app running
        log.warning("speaker sample failed: %s", type(exc).__name__)
        return web.json_response({"error": "failed", "code": "failed"}, status=500)
    if embedding is None:
        return web.json_response({"error": "too_short", "code": "too_short", "seconds": round(seconds, 1)},
                                 status=400)
    collected = pending.setdefault(who.member_id, [])
    collected.append(embedding)
    del collected[:-speaker.SENTENCES]
    return web.json_response({"ok": True, "collected": len(collected)})


async def finish(request: web.Request) -> web.Response:
    _, who = _own_parent(request)
    collected = request.app["speaker_enrolling"].pop(who.member_id, [])
    conn = db(request)
    try:
        try:
            speaker.save(conn, who, collected, MODEL_NAME)
        except speaker.EnrollError as exc:
            return web.json_response({"error": exc.code, "code": exc.code}, status=400)
        return web.json_response({"ok": True, **state(request.app, conn, who)})
    finally:
        conn.close()


async def remove(request: web.Request) -> web.Response:
    _, who = _own_parent(request)
    request.app["speaker_enrolling"].pop(who.member_id, None)
    conn = db(request)
    try:
        speaker.delete(conn, who.member_id)
        return web.json_response({"ok": True, **state(request.app, conn, who)})
    finally:
        conn.close()


def _checked(app: web.Application, conn, who: Identity) -> list[float] | None:
    """The fingerprint to check this member's voice turns against, or None: not a parent on
    their own device, not enrolled, or no model (the feature is off then)."""
    if not speaker.can_enroll(who) or not _model(app).available():
        return None
    return speaker.fingerprint(conn, who.member_id, MODEL_NAME)


def check(app: web.Application, connect, who: Identity, public_id: str, audio: bytes) -> str | None:
    """The verdict on a recording from *who*'s device (None when nothing is checked), logged."""
    conn = connect()
    try:
        voiceprint = _checked(app, conn, who)
        if voiceprint is None:
            return None
        model, score, seconds = _model(app), None, 0.0
        try:
            pcm = decode(audio)
            seconds = model.seconds(pcm)
            if seconds >= speaker.min_seconds(conn):
                score = speaker.cosine(model.embed(pcm), voiceprint)
        except Exception as exc:   # never break a voice turn: unclear instead
            log.warning("speaker check failed: %s", type(exc).__name__)
            score = None
        verdict = speaker.decide(conn, score, seconds)
        speaker.log(conn, who.member_id, public_id, verdict, score, seconds)
        log.info("speaker check: %s (score %s, %.1f s)", verdict, "-" if score is None else f"{score:.2f}", seconds)
        return verdict
    finally:
        conn.close()


def heard(app: web.Application, public_id: str, text: str, verdict: str | None) -> None:
    if verdict is None:
        return
    entries = app["speaker_heard"].setdefault(public_id, [])
    entries.append((time.monotonic(), text, verdict))
    del entries[:-10]


def _words(text: str) -> str:
    return " ".join(_WORDS_RE.findall(text.casefold()))


def turn_verdict(app: web.Application, conn, who: Identity, public_id: str, text: str, voice: bool) -> str | None:
    """The speaker check's verdict for this chat turn: None (not checked: typed, or the check is
    off for this member), match, or mismatch/unclear (child rights). The verdicts waiting for
    this device are used up either way."""
    entries = [e for e in app["speaker_heard"].pop(public_id, []) if time.monotonic() - e[0] < HEARD_SECONDS]
    if _checked(app, conn, who) is None:
        return None
    said = f" {_words(text)} "
    used = [verdict for _, heard_text, verdict in entries
            if voice or (_words(heard_text) and f" {_words(heard_text)} " in said)]
    if not used:
        return speaker.UNCLEAR if voice else None   # spoken, yet nothing was checked
    if speaker.MISMATCH in used:
        return speaker.MISMATCH
    return speaker.UNCLEAR if speaker.UNCLEAR in used else speaker.MATCH


def acting(conn, who: Identity, verdict: str | None) -> Identity:
    """Who the turn runs as: the device's member, or the child stand-in."""
    if verdict in (speaker.MISMATCH, speaker.UNCLEAR):
        return speaker.stand_in(conn, date.today())
    return who


def register(app: web.Application, model: SpeakerModel | None = None) -> None:
    app["speaker_model"] = model or SpeakerModel()
    app["speaker_enrolling"] = {}   # member id → embeddings of this enrollment so far (memory only)
    app["speaker_heard"] = {}       # device → [(time, heard text, verdict)]
    app["speaker_download"] = {"running": False}
    app.router.add_get("/api/settings/speaker", get_state)
    app.router.add_post("/api/settings/speaker/sample", sample)
    app.router.add_post("/api/settings/speaker/finish", finish)
    app.router.add_post("/api/settings/speaker/delete", remove)
    app.router.add_post("/api/settings/speaker/download", download)
