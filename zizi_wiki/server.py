"""Offline Wikipedia service for Zizi, on this Mac only: GET /search?q=…&lang=sk&n=2."""

from __future__ import annotations

import argparse
import asyncio
import logging

from aiohttp import web

from .collections import Collections
from .library import Library


async def search(request: web.Request) -> web.Response:
    q = request.query.get("q", "")[:300]
    lang = request.query.get("lang", "sk")
    count = min(int(request.query.get("n", "2")), 5)
    results = await asyncio.to_thread(request.app["library"].search, q, lang, count)
    return web.json_response({"results": results})


async def collections(request: web.Request) -> web.Response:
    """Topic collections for a Slovak question: ?q=…&topics=health,repair (English results)."""
    q = request.query.get("q", "")[:300]
    topics = [t for t in request.query.get("topics", "").split(",") if t]
    if not q or not topics:
        return web.json_response({"keywords": "", "results": []})
    return web.json_response(await asyncio.to_thread(request.app["collections"].search, q, topics))


async def health(request: web.Request) -> web.Response:
    return web.json_response({"languages": await asyncio.to_thread(request.app["library"].languages)})


def make_app(library: Library, collection_set: Collections | None = None) -> web.Application:
    app = web.Application()
    app["library"], app["collections"] = library, collection_set or Collections()
    app.router.add_get("/search", search)
    app.router.add_get("/collections", collections)
    app.router.add_get("/health", health)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_wiki.server")
    parser.add_argument("--port", type=int, default=8771)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    web.run_app(make_app(Library()), host="127.0.0.1", port=args.port, access_log=None)


if __name__ == "__main__":
    main()
