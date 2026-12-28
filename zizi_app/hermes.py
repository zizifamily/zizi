"""Talking to Hermes through its local API server on behalf of one paired device."""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator

import aiohttp

from zizi_core import locale
from zizi_core.devices import APP_SESSION_PREFIX

API_URL = "http://127.0.0.1:8642/v1/chat/completions"

# Constant on purpose: it is part of the cached prompt prefix, so it must not vary per turn.
APP_SYSTEM = ("Hovoríš cez appku Zizi a tvoja odpoveď sa často číta nahlas. Píš prirodzené slovenské vety, "
              "stručne a bez tabuliek, nadpisov a emoji.")
# A spoken conversation: the answer is heard, not read, and every word costs a moment.
VOICE_SYSTEM = ("Práve sa s človekom rozprávaš hlasom: tvoju odpoveď počuje, nečíta. Odpovedz jednou, najviac dvoma "
                "krátkymi vetami ako v bežnom rozhovore, bez zoznamov, čísel v zátvorkách a skratiek. Ak treba viac, "
                "povedz to najdôležitejšie a opýtaj sa, či chce počuť viac. Otázku ti prepisuje rozpoznávanie reči a "
                "slová občas skomolí: ak je v nej slovo, ktoré po slovensky nedáva zmysel (napr. „totovanie“), "
                "nehádaj odpoveď, ale sa krátko opýtaj na najbližšie zmysluplné slovo, napr. „Myslíš tetovanie?“.")
# The fast model for talking (three billion active parameters write about four times faster):
# an alias Hermes maps in config.yaml gateway.api_server.extra.model_routes, since it takes a
# bare model name only from a route.
VOICE_MODEL = "zizi-voice"
# Voice stays without thinking (Hermes' agent.reasoning_effort: none); written chats think a little.
WRITTEN_REASONING = "low"


def _words(text: str) -> str:
    return " ".join(text.split())


class Repeats:
    """The model sometimes answers, then uses a tool (zizi_find) and writes the same answer again;
    the family should see and hear it once. Text after a tool that repeats the text before it is
    held back; only what is new is let through."""

    def __init__(self) -> None:
        self.before = ""       # the text written before the last tool
        self.current = ""      # the text written since
        self.held = ""         # deltas held back while they repeat `before`

    def tool(self) -> None:
        if self.current.strip():
            self.before, self.current, self.held = self.current, "", ""

    def text(self, delta: str) -> str:
        """What of `delta` to pass on."""
        self.current += delta
        if not self.before:
            return delta
        before, now = _words(self.before), _words(self.current)
        if before.startswith(now):
            self.held += delta          # still the same words: wait and see
            return ""
        self.before, held, self.held = "", self.held, ""
        if now.startswith(before):      # all of it again, then something new: only the new part
            extra = now[len(before):].strip()
            space = " " if self.current[-1:].isspace() else ""   # the next delta goes on after it
            return f"\n\n{extra}{space}" if extra else ""
        return held + delta             # a different answer: show it whole


class HermesError(Exception):
    """Hermes did not answer; the message is safe to show the user."""


def new_session_id(device_id: str) -> str:
    # Without an explicit id Hermes derives one from the first message, so two people
    # opening with "Ahoj" would share a conversation. Ours is unique and names the device.
    return f"zizi-{device_id}-{secrets.token_hex(6)}"


def owns_session(device_id: str, session_id: str) -> bool:
    return session_id.startswith(f"zizi-{device_id}-")


async def chat(http: aiohttp.ClientSession, url: str, api_key: str, device_id: str, session_id: str,
               text: str, images: list[str] = (), voice: bool = False,
               lang: str = locale.DEFAULT) -> AsyncIterator[tuple[str, str]]:
    """Yield ("text", delta) as the answer streams and ("tool", name) when Zizi uses a tool.

    *images* are data: URLs of photos sent with the message; the model looks at them itself."""
    headers = {"Authorization": f"Bearer {api_key}",
               "X-Hermes-Session-Key": f"{APP_SESSION_PREFIX}{device_id}",
               "X-Hermes-Session-Id": session_id}
    content = text if not images else [{"type": "text", "text": text}] + [
        {"type": "image_url", "image_url": {"url": image}} for image in images]
    system = VOICE_SYSTEM if voice else APP_SYSTEM
    if lang != locale.DEFAULT:   # the context Zizi gets is Slovak; the member hears their own language
        system = f"{system}\n\n{locale.answer_in(lang)}"
    body = {"messages": [{"role": "system", "content": system},
                         {"role": "user", "content": content}], "stream": True}
    if voice:   # Hermes keeps a conversation on the model it started with
        body["model"] = VOICE_MODEL
    else:       # a written question may take two seconds more for a better answer (test 2026-12-27)
        body["model_options"] = {"reasoning": {"effort": WRITTEN_REASONING}}
    try:
        async with http.post(url, json=body, headers=headers,
                             timeout=aiohttp.ClientTimeout(total=300, sock_read=120)) as resp:
            if resp.status != 200:
                raise HermesError(f"Zizi teraz neodpovedá (Hermes {resp.status}).")
            event = ""
            async for raw in resp.content:
                line = raw.decode("utf-8").rstrip("\r\n")
                if not line:
                    event = ""
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    payload = json.loads(data)
                    if event == "hermes.tool.progress":
                        if payload.get("status") == "running":
                            yield "tool", payload.get("tool", "")
                    else:
                        for choice in payload.get("choices", []):
                            if content := (choice.get("delta") or {}).get("content"):
                                yield "text", content
    except aiohttp.ClientError as exc:
        raise HermesError("Zizi teraz neodpovedá (Hermes nebeží).") from exc
