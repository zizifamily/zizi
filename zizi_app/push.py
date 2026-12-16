"""Notifications on the family's phones (web push), and the daily rules that send them.

A device turns them on in the app; the browser gives an endpoint at Apple's or Google's
push service, which this Mac posts encrypted messages to (only that service sees that a
message goes out, not what it says). Tapping one opens the app with the full text.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from datetime import datetime
from pathlib import Path

from aiohttp import web
from cryptography.hazmat.primitives import serialization

from zizi_core import notify
from zizi_core.db import now
from zizi_core.paths import DATA

from .common import body, db, device, error

log = logging.getLogger("zizi_app.push")

KEY_DIR = DATA / "push"
BODY_CHARS = 350                   # the phone shows a few lines; the rest when tapped
TTL = 12 * 3600
WELCOME = ("Upozornenia od Zizi sú zapnuté",
           "Takto ti budem posielať úlohy zo školy, narodeniny a plány. Ťukni a otvorí sa celý text.")


def subject() -> str:
    """Who to contact about these pushes, as the push services ask: this Zizi's address."""
    from . import tls
    name = tls.domain()
    return f"https://{name}" if name else "mailto:zizi@localhost"


def _keys(folder: Path = KEY_DIR) -> tuple[str, str]:
    """(path of the private key, public key for browsers), created once."""
    from py_vapid import Vapid01
    pem = folder / "vapid_private.pem"
    if not pem.exists():
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        vapid = Vapid01()
        vapid.generate_keys()
        vapid.save_key(str(pem))
        pem.chmod(0o600)
    vapid = Vapid01.from_file(str(pem))
    raw = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return str(pem), base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


async def public_key(request: web.Request) -> web.Response:
    device(request)
    return web.json_response({"key": _keys(request.app["push_keys"])[1]})


async def subscribe(request: web.Request) -> web.Response:
    public_id, who = device(request)
    data = await body(request)
    sub = data.get("subscription") or {}
    endpoint, keys = str(sub.get("endpoint") or ""), sub.get("keys") or {}
    if not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
        return error(400, "Neplatné prihlásenie k upozorneniam.")
    conn = db(request)
    try:
        conn.execute("INSERT INTO push_subscriptions (device_id, member_id, endpoint, p256dh, auth, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (endpoint) DO UPDATE SET device_id = excluded.device_id, "
                     "member_id = excluded.member_id, p256dh = excluded.p256dh, auth = excluded.auth, removed_at = NULL",
                     (public_id, who.member_id, endpoint, keys["p256dh"], keys["auth"], now()))
        notice_id = notify.store(conn, who.member_id, "welcome", WELCOME[0], WELCOME[1])
    finally:
        conn.close()

    def welcome():   # a first notification right away, so the person sees at once that it works
        conn = db(request)
        try:
            deliver(conn, request.app["push_keys"], notice_id, who.member_id, *WELCOME)
        finally:
            conn.close()
    await asyncio.to_thread(welcome)
    return web.json_response({"ok": True})


async def unsubscribe(request: web.Request) -> web.Response:
    public_id, _ = device(request)
    endpoint = str((await body(request)).get("endpoint") or "")
    conn = db(request)
    try:
        conn.execute("UPDATE push_subscriptions SET removed_at = ? WHERE endpoint = ? AND device_id = ?",
                     (now(), endpoint, public_id))
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def notices(request: web.Request) -> web.Response:
    """The member's notifications, newest first: title, the summary line and when."""
    _, who = device(request)
    conn = db(request)
    try:
        rows = conn.execute("SELECT id, kind, title, body, created_at FROM notices WHERE member_id = ? "
                            "ORDER BY id DESC LIMIT 200", (who.member_id,)).fetchall()
    finally:
        conn.close()
    return web.json_response({"notices": [
        {"id": r["id"], "kind": r["kind"], "title": r["title"], "summary": r["body"].split("\n\n", 1)[0],
         "created": r["created_at"]} for r in rows]})


async def notice(request: web.Request) -> web.Response:
    _, who = device(request)
    conn = db(request)
    try:
        row = conn.execute("SELECT title, body, created_at FROM notices WHERE id = ? AND member_id = ?",
                           (int(request.match_info["id"]), who.member_id)).fetchone()
    finally:
        conn.close()
    if row is None:
        return error(404, "Upozornenie sa nenašlo.")
    return web.json_response(dict(row))


def deliver(conn, keys_folder: Path, notice_id: int, member_id: int, title: str, text: str, send=None) -> int:
    """Push one notice to every device of the member; returns how many took it."""
    from pywebpush import WebPushException, webpush
    send = send or webpush
    pem, _ = _keys(keys_folder)
    # The phone shows the first paragraph (a summary); the whole text opens in the app.
    first = text.split("\n\n", 1)[0].replace("\n", " ")
    payload = json.dumps({"title": title, "body": first if len(first) <= BODY_CHARS else first[:BODY_CHARS - 1] + "…",
                          "url": f"/?oznamenie={notice_id}"}, ensure_ascii=False)
    delivered = 0
    for sub in conn.execute("SELECT id, endpoint, p256dh, auth FROM push_subscriptions "
                            "WHERE member_id = ? AND removed_at IS NULL", (member_id,)).fetchall():
        try:
            send({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}, payload,
                 vapid_private_key=pem, vapid_claims={"sub": subject()}, ttl=TTL, timeout=15)
            delivered += 1
        except WebPushException as exc:
            status = getattr(exc.response, "status_code", None)
            if status in (404, 410):   # the phone dropped it (app removed, permission revoked)
                conn.execute("UPDATE push_subscriptions SET removed_at = ? WHERE id = ?", (now(), sub["id"]))
            log.warning("push to device failed: %s", status or type(exc).__name__)
        except Exception as exc:   # network: the notice stays in the app either way
            log.warning("push to device failed: %s", type(exc).__name__)
    conn.execute("UPDATE notices SET delivered = ? WHERE id = ?", (delivered, notice_id))
    return delivered


def run_due_rules(db_connect, keys_folder: Path, moment: datetime | None = None, send=None) -> int:
    """Compose and push what is due now; each rule once a day."""
    moment = moment or datetime.now()
    conn = db_connect()
    sent = 0
    try:
        for rule in notify.due_rules(conn, moment):
            notify.mark_run(conn, rule, moment.date())   # first: a crash must not send it twice
            for member_id, title, text in notify.compose(conn, rule, moment.date()):
                notice_id = notify.store(conn, member_id, rule, title, text)
                sent += deliver(conn, keys_folder, notice_id, member_id, title, text, send)
            log.info("notifications: %s ran", rule)
    finally:
        conn.close()
    return sent


async def every_minute(app: web.Application) -> None:
    from zizi_core import connect
    while True:
        try:
            await asyncio.to_thread(run_due_rules, lambda: connect(app["db_path"]), app["push_keys"])
        except Exception as exc:   # keep the loop alive; the next minute tries again
            log.warning("notifications failed: %s", type(exc).__name__)
        await asyncio.sleep(60)


def register(app: web.Application) -> None:
    app.router.add_get("/api/push/key", public_key)
    app.router.add_post("/api/push/subscribe", subscribe)
    app.router.add_post("/api/push/unsubscribe", unsubscribe)
    app.router.add_get("/api/notices", notices)
    app.router.add_get("/api/notices/{id:\\d+}", notice)
