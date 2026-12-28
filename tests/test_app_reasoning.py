"""Written chats ask Hermes to think a little; voice stays fast, without thinking."""

import asyncio
import unittest

from zizi_app import hermes


class _Resp:
    status = 200

    def __init__(self):
        async def lines():
            yield b'data: {"choices": [{"delta": {"content": "Ahoj"}}]}\n'
            yield b"data: [DONE]\n"
        self.content = lines()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Http:
    def __init__(self):
        self.bodies = []

    def post(self, url, json, headers, timeout):
        self.bodies.append(json)
        return _Resp()


def _ask(voice):
    http = _Http()

    async def run():
        return [part async for part in hermes.chat(http, "http://x", "k", "d", "s", "Ahoj", voice=voice)]
    parts = asyncio.run(run())
    return http.bodies[0], parts


class ReasoningTest(unittest.TestCase):
    def test_written_chat_thinks_a_little(self):
        body, parts = _ask(voice=False)
        self.assertEqual(body["model_options"], {"reasoning": {"effort": "low"}})
        self.assertEqual(parts, [("text", "Ahoj")])

    def test_voice_does_not_think(self):
        body, _ = _ask(voice=True)
        self.assertNotIn("model_options", body)
        self.assertEqual(body["model"], hermes.VOICE_MODEL)


if __name__ == "__main__":
    unittest.main()
