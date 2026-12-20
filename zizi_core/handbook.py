"""Zizi's own crisis handbook in the asker's language.

Questions are routed through Slovak, so the handbook is searched in Slovak. A section found
there is then shown from the same place of its translation in content/krizova-prirucka/<lang>/
(the translations keep the Slovak file names and the same headings in the same order).
Stdlib only: the Hermes plugin uses it.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from .documents import Chunk

ROOT = Path(__file__).resolve().parents[1] / "content" / "krizova-prirucka"
_HEADING_RE = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$")
_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")


@lru_cache(maxsize=256)
def _sections(path: Path) -> tuple[tuple[str, str], ...]:
    """(heading, plain text) of each "#" or "##" section, in order."""
    out, heading, lines = [], None, []

    def flush():
        if heading is not None:
            out.append((heading, " ".join(" ".join(lines).split())))

    for line in path.read_text(encoding="utf-8").splitlines():
        if found := _HEADING_RE.match(line):
            flush()
            heading, lines = found.group(1), []
        else:
            lines.append(_ITEM_RE.sub("", line).replace("**", "").replace("__", ""))
    flush()
    return tuple(out)


@lru_cache(maxsize=16)
def _titles(lang: str) -> dict[str, tuple[str, str]]:
    try:
        items = json.loads((ROOT / lang / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {item["file"]: (item["title"], item.get("source", "")) for item in items}


def languages() -> list[str]:
    """The languages the handbook is translated into (Slovak is the original)."""
    return sorted(p.parent.name for p in ROOT.glob("*/manifest.json"))


def localize(chunk: Chunk, lang: str) -> Chunk:
    """The chunk's section from the *lang* translation; the chunk itself where there is none."""
    if lang == "sk" or not chunk.file or not chunk.heading or "/" in lang:
        return chunk
    original, translated = ROOT / chunk.file, ROOT / lang / chunk.file
    if not (original.is_file() and translated.is_file()):
        return chunk
    sk, other = _sections(original), _sections(translated)
    names = [name for name, _ in sk]
    if len(sk) != len(other) or chunk.heading not in names:
        return chunk
    heading, text = other[names.index(chunk.heading)]
    title, source = _titles(lang).get(chunk.file, (chunk.title, chunk.source))
    return Chunk(title, source or chunk.source, chunk.page, heading, text, chunk.file)


def localized(chunks: list[Chunk], lang: str) -> list[Chunk]:
    """*chunks* in *lang*; two Slovak pieces of one section become that section once.

    A member speaking another language never gets Zizi's Slovak text: a section without its
    translation is left out for them. (Documents the family imported themselves stay as they are.)"""
    out, seen = [], set()
    for original in chunks:
        chunk = localize(original, lang)
        if lang != "sk" and chunk is original and original.file and (ROOT / original.file).is_file():
            continue
        key = (chunk.title, chunk.heading, chunk.text)
        if key not in seen:
            seen.add(key)
            out.append(chunk)
    return out
