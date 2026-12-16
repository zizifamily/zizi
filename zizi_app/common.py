"""Request helpers shared by the app's handlers: database, device identity, JSON."""

from __future__ import annotations

import json

from aiohttp import web

from zizi_core import connect
from zizi_core.devices import device_identity

COOKIE = "zizi_device"


def error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def db(request: web.Request):
    return connect(request.app["db_path"])


def device(request: web.Request):
    """(public_id, Identity) of the paired device making the request, or 401."""
    conn = db(request)
    try:
        found = device_identity(conn, request.cookies.get(COOKIE))
    finally:
        conn.close()
    if found is None:
        raise web.HTTPUnauthorized(text=json.dumps({"error": "Toto zariadenie nie je spárované."}),
                                   content_type="application/json")
    return found


async def body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text="invalid JSON")
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="invalid JSON")
    return data
