"""The model Hermes answers with, read from its config, and the small one for side jobs.

Reading photos uses the main model. Small side jobs (translating search words, picking an
event out of a conversation) go to a small model: the main model keeps the start of the
family's conversation in memory only until another prompt comes, and reading those five
thousand tokens again costs a dozen seconds on the next question.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

from .paths import HERMES_HOME

HERMES_CONFIG = HERMES_HOME / "config.yaml"
FALLBACK = "zizi-qwen4-35b-a3b"
SIDE_MODEL = "zizi-qwen3.5-4b"
_SIDE: list[str] = []   # the side model once checked: the small one when installed, else the main one


def main_model(config: Path = HERMES_CONFIG) -> str:
    try:
        text = config.read_text()
    except OSError:
        return FALLBACK
    try:
        import yaml   # not in Hermes' own environment, where the plugin calls this
    except ImportError:
        found = re.search(r'^model:\s*\n(?:[ \t]+.*\n)*?[ \t]+(?:default|model):\s*"?([^"\s#]+)', text, re.MULTILINE)
        return found.group(1) if found else FALLBACK
    try:
        model = (yaml.safe_load(text) or {}).get("model")
    except yaml.YAMLError:
        return FALLBACK
    if isinstance(model, dict):   # Hermes accepts both "default" and "model" as the key
        model = model.get("default") or model.get("model")
    return model if isinstance(model, str) and model else FALLBACK


VOICE_ROUTE = "zizi-voice"   # the alias the app asks Hermes for in voice mode
OLLAMA_GENERATE = "http://127.0.0.1:11434/api/generate"


def voice_model(config: Path = HERMES_CONFIG) -> str | None:
    """The model behind the voice-mode route in Hermes' config, or None without one."""
    try:
        text = config.read_text()
    except OSError:
        return None
    found = re.search(rf'^[ \t]+{VOICE_ROUTE}:\s*\n(?:[ \t]+#.*\n)*[ \t]+model:\s*"?([^"\s#]+)', text, re.MULTILINE)
    return found.group(1) if found else None


def keep_loaded(model: str, loaded: bool, timeout: float = 300) -> None:
    """Load *model* into memory for good, or drop it (the main model stays either way)."""
    body = {"model": model, "keep_alive": -1 if loaded else 0}
    req = urllib.request.Request(OLLAMA_GENERATE, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


OLLAMA_CHAT = "http://127.0.0.1:11434/v1/chat/completions"
OLLAMA_TAGS = "http://127.0.0.1:11434/api/tags"


def side_model() -> str:
    if not _SIDE:
        try:
            with urllib.request.urlopen(OLLAMA_TAGS, timeout=5) as resp:
                names = {m["name"].removesuffix(":latest") for m in json.load(resp).get("models", [])}
        except (OSError, ValueError):
            return main_model()   # Ollama not answering: ask again next time
        _SIDE.append(SIDE_MODEL if SIDE_MODEL in names else main_model())
    return _SIDE[0]


def ask(system: str, user: str, max_tokens: int = 200, timeout: float = 60, model: str | None = None) -> str:
    """One short answer (no tools, no reasoning) for side jobs; the main model unless *model* is given."""
    body = {"model": model or main_model(), "stream": False, "reasoning_effort": "none", "temperature": 0.2,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(OLLAMA_CHAT, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return (json.load(resp)["choices"][0]["message"].get("content") or "").strip()
