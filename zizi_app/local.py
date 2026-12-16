"""Straight to the Mac while at home, even when the main address goes through the relay.

The page is always loaded from the main address; the app then tries the home name
(doma.<family>.zizifamily.com, which points to this Mac on the home network) and, when it
answers, sends its calls there. A browser keeps cookies per name, so the device's sign-in
is carried over once with a one-time ticket; the home name answers only the main address
(CORS), never another site.
"""

from __future__ import annotations

import secrets
import time

from aiohttp import web

from . import tls
from .common import COOKIE, body, device, error

TICKET_SECONDS = 60
CORS_HEADERS = {"Access-Control-Allow-Credentials": "true", "Vary": "Origin"}
PREFLIGHT_HEADERS = {
    "Access-Control-Allow-Methods": "GET, POST",
    "Access-Control-Allow-Headers": "X-Zizi, Content-Type",
    "Access-Control-Allow-Private-Network": "true",   # Chrome asks before a public page reaches a home address
    "Access-Control-Max-Age": "600",
}


def allowed_origin(request: web.Request) -> str | None:
    """The main address, when this request reaches the home name from a page there."""
    home, main = tls.home_name(), tls.domain()
    if not home or request.host.rsplit(":", 1)[0].lower() != home:
        return None
    origin = request.headers.get("Origin")
    return origin if origin == f"https://{main}" else None


def preflight(request: web.Request) -> web.Response | None:
    """The browser's question before a cross-name call; None when it is not one."""
    if request.method != "OPTIONS":
        return None
    origin = allowed_origin(request)
    if origin is None:
        return web.Response(status=403)
    return web.Response(status=204, headers={"Access-Control-Allow-Origin": origin, **CORS_HEADERS,
                                             **PREFLIGHT_HEADERS})


async def add_cors(request: web.Request, response: web.StreamResponse) -> None:
    # A signal, not the middleware: streamed answers send their headers before a middleware sees them.
    if origin := allowed_origin(request):
        response.headers.update({"Access-Control-Allow-Origin": origin, **CORS_HEADERS})


def connect_sources() -> str:
    """For the page's Content-Security-Policy: where the app may send its calls."""
    home = tls.home_name()
    return f"'self' https://{home}" if home else "'self'"


async def ticket(request: web.Request) -> web.Response:
    device(request)   # only a paired device may carry its sign-in over
    tickets: dict = request.app["local_tickets"]
    now = time.monotonic()
    for key in [k for k, (_, until) in tickets.items() if until < now]:
        del tickets[key]
    value = secrets.token_urlsafe(32)
    tickets[value] = (request.cookies[COOKIE], now + TICKET_SECONDS)
    return web.json_response({"ticket": value})


async def adopt(request: web.Request) -> web.Response:
    found = request.app["local_tickets"].pop(str((await body(request)).get("ticket") or ""), None)
    if found is None or found[1] < time.monotonic():
        return error(400, "Neplatný alebo starý lístok.")
    response = web.json_response({"ok": True})
    response.set_cookie(COOKIE, found[0], max_age=5 * 365 * 24 * 3600, httponly=True, samesite="Strict",
                        secure=True, path="/")
    return response


async def ping(request: web.Request) -> web.Response:
    device(request)
    return web.json_response({"ok": True})


def register(app: web.Application) -> None:
    app["local_tickets"] = {}
    app.router.add_post("/api/local/ticket", ticket)
    app.router.add_post("/api/local/adopt", adopt)
    app.router.add_get("/api/local/ping", ping)
    app.on_response_prepare.append(add_cors)
