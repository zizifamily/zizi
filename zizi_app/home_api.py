"""Tréner in the app: the lessons, edited by parents, photos stored on this Mac."""

from __future__ import annotations

import base64
import binascii
import secrets

from aiohttp import web

from zizi_core import home_guide

from .common import body, db, device, error

MAX_PHOTO_CHARS = 8 * 1024 * 1024


def _folder(request: web.Request):
    # data/home beside data/uploads; tests pass a temporary uploads folder.
    return request.app["uploads"].parent / "home"


async def overview(request: web.Request) -> web.Response:
    _, who = device(request)
    conn = db(request)
    try:
        lessons = home_guide.items(conn, who)
        topics = list(home_guide.TOPICS) + sorted({i["topic"] for i in lessons} - set(home_guide.TOPICS))
        return web.json_response({
            "items": lessons, "guide": home_guide.guide(conn, who), "topics": topics,
            "visibility": home_guide.VISIBILITY, "can_edit": home_guide.can_edit(who)})
    finally:
        conn.close()


async def save(request: web.Request) -> web.Response:
    _, who = device(request)
    data = await body(request)
    conn = db(request)
    try:
        item_id = home_guide.save(conn, who, data)
    except PermissionError as exc:
        return error(403, str(exc))
    except (ValueError, TypeError) as exc:
        return error(400, str(exc) or "Neplatné údaje.")
    finally:
        conn.close()
    return web.json_response({"id": item_id})


async def delete(request: web.Request) -> web.Response:
    _, who = device(request)
    conn = db(request)
    try:
        home_guide.remove(conn, who, int(request.match_info["id"]))
    except PermissionError as exc:
        return error(403, str(exc))
    except ValueError as exc:
        return error(404, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True})


def store_photo(request: web.Request, image: str) -> str:
    """Save a data: URL photo (already shrunk by the phone) and return its file name."""
    if not image.startswith("data:image/") or len(image) > MAX_PHOTO_CHARS:
        raise ValueError("Fotka musí byť obrázok do 6 MB.")
    try:
        raw = base64.b64decode(image.split(",", 1)[1], validate=True)
    except (IndexError, binascii.Error):
        raise ValueError("Fotka sa nedá prečítať.") from None
    return store_bytes(request, raw)


def store_bytes(request: web.Request, raw: bytes) -> str:
    folder = _folder(request)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{secrets.token_hex(8)}.jpg"
    (folder / name).write_bytes(raw)
    (folder / name).chmod(0o600)
    return name


async def add_photo(request: web.Request) -> web.Response:
    _, who = device(request)
    data = await body(request)
    if not home_guide.can_edit(who):
        return error(403, "Zizi môžu učiť len rodičia.")
    try:
        name = store_photo(request, str(data.get("image") or ""))
    except ValueError as exc:
        return error(400, str(exc))
    conn = db(request)
    try:
        photo_id = home_guide.add_photo(conn, who, int(request.match_info["id"]), name, str(data.get("caption") or ""))
    except ValueError as exc:
        (_folder(request) / name).unlink(missing_ok=True)
        return error(404, str(exc))
    finally:
        conn.close()
    return web.json_response({"id": photo_id})


async def delete_photo(request: web.Request) -> web.Response:
    _, who = device(request)
    conn = db(request)
    try:
        home_guide.remove_photo(conn, who, int(request.match_info["id"]))
    except PermissionError as exc:
        return error(403, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def photo(request: web.Request) -> web.StreamResponse:
    _, who = device(request)
    conn = db(request)
    try:
        name = home_guide.photo_file(conn, who, int(request.match_info["id"]))
    finally:
        conn.close()
    path = _folder(request) / name if name else None
    if path is None or not path.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Type": "image/jpeg", "Cache-Control": "private, max-age=86400"})


def register(app: web.Application) -> None:
    app.router.add_get("/api/home", overview)
    app.router.add_post("/api/home/save", save)
    app.router.add_post("/api/home/{id:\\d+}/delete", delete)
    app.router.add_post("/api/home/{id:\\d+}/photo", add_photo)
    app.router.add_post("/api/home/photo/{id:\\d+}/delete", delete_photo)
    app.router.add_get(home_guide.PHOTO_PATH + "{id:\\d+}", photo)
