"""First-run setup in the app: /api/setup (see zizi_core.setup)."""

from __future__ import annotations

import asyncio
import time
from datetime import date

from aiohttp import web

from zizi_core import holidays, locale
from zizi_core import setup as first_run

from .common import COOKIE, body, db

FAILURES_ALLOWED, FAILURE_WINDOW = 10, 600.0


async def state(request: web.Request) -> web.Response:
    """Whether the family still has to set Zizi up, and what it may choose from."""
    conn = db(request)
    try:
        needed = first_run.needed(conn)
    finally:
        conn.close()
    if not needed:
        return web.json_response({"needed": False})
    try:
        countries = await asyncio.to_thread(holidays.countries)
    except Exception:   # no internet yet: the country can be chosen later in Settings
        countries = []
    return web.json_response({
        "needed": True,
        "languages": {code: lang["name"] for code, lang in locale.LANGS.items()},
        "countries": countries})


async def complete(request: web.Request) -> web.Response:
    failures: list = request.app["setup_failures"]
    failures[:] = [t for t in failures if t > time.monotonic() - FAILURE_WINDOW]
    if len(failures) >= FAILURES_ALLOWED:
        return web.json_response({"error": "Too many attempts.", "key": "wait"}, status=429)
    data = await body(request)
    born = str(data.get("birth_date") or "") or None
    try:
        born = date.fromisoformat(born).isoformat() if born else None
    except ValueError:
        return web.json_response({"error": "Birth date is YYYY-MM-DD.", "key": "born"}, status=400)
    conn = db(request)
    try:
        token, who = first_run.complete(
            conn, str(data.get("code", "")), str(data.get("name", "")), str(data.get("lang", "")),
            country=str(data.get("country") or ""), region=str(data.get("region") or ""),
            birth_date=born, device_name=str(data.get("device") or ""))
    except first_run.SetupError as exc:
        if exc.key == "code":
            failures.append(time.monotonic())
        return web.json_response({"error": str(exc), "key": exc.key}, status=400)
    finally:
        conn.close()
    response = web.json_response({"name": who.name, "role": who.role})
    response.set_cookie(COOKIE, token, max_age=5 * 365 * 24 * 3600, httponly=True, samesite="Strict",
                        secure=request.secure, path="/")
    return response


def register(app: web.Application) -> None:
    app["setup_failures"] = []
    app.router.add_get("/api/setup", state)
    app.router.add_post("/api/setup", complete)
