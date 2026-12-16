"""Offline Wikipedia from Kiwix ZIM files: search and article intros without the network.

data/wiki/current.json names the ZIM file in use per language; the nightly updater
rewrites it and the library reopens the archives on its next search.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from libzim.reader import Archive
from libzim.search import Query, Searcher

from zizi_core.paths import DATA

WIKI_DIR = DATA / "wiki"
CURRENT = "current.json"
MAX_PARAGRAPHS = 3
MAX_CHARS = 1500
MAX_FACTS = 12


def _plain(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if unicodedata.category(c) != "Mn")


class _Intro(HTMLParser):
    """The lead paragraphs and the infobox rows of an article page."""

    _SKIP_TAGS = {"style", "script", "sup", "figure", "math"}
    _SKIP_CLASSES = ("mw-editsection", "reference", "noprint")
    _VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "col"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self.facts: list[str] = []
        self._stack: list[str] = []
        self._skip_depth: int | None = None     # inside a skipped element opened at this depth
        self._table_depth: int | None = None    # inside the first top-level table
        self._infobox = False
        self._lead_over = False
        self._para: list[str] | None = None
        self._cell: list[str] | None = None
        self._row: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self._VOID:
            return
        self._stack.append(tag)
        depth = len(self._stack)
        cls = dict(attrs).get("class") or ""
        if self._skip_depth is None and (tag in self._SKIP_TAGS or any(c in cls for c in self._SKIP_CLASSES)):
            self._skip_depth = depth
        if tag == "table" and self._table_depth is None:
            self._table_depth = depth
            self._infobox = "infobox" in cls and not self.facts
        elif tag == "tr":
            self._row = []
        elif tag in ("th", "td") and self._infobox:
            self._cell = []
        elif tag == "p" and self._table_depth is None:
            self._para = []
        elif tag in ("h2", "h3"):
            self._lead_over = True   # the lead ends at the first section heading

    def handle_endtag(self, tag):
        if tag in self._VOID or tag not in self._stack:
            return
        while self._stack:
            open_tag = self._stack.pop()
            self._close(open_tag, len(self._stack) + 1)
            if open_tag == tag:
                break

    def _close(self, tag, depth):
        if self._skip_depth is not None and depth <= self._skip_depth:
            self._skip_depth = None
        if tag == "table" and depth == self._table_depth:
            self._table_depth, self._infobox = None, False
        elif tag in ("th", "td") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._infobox and len(self._row) == 2 and all(self._row):
            if len(self.facts) < MAX_FACTS:
                self.facts.append(f"{self._row[0]}: {self._row[1]}")
        elif tag == "p" and self._para is not None:
            text = " ".join("".join(self._para).split())
            if text and not self._lead_over and len(self.paragraphs) < MAX_PARAGRAPHS:
                self.paragraphs.append(text)
            self._para = None

    def handle_data(self, data):
        if self._skip_depth is not None:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif self._para is not None:
            self._para.append(data)


class _Body(HTMLParser):
    """Readable text of a whole page (question and answers, guide steps), without navigation."""

    _SKIP_TAGS = {"style", "script", "sup", "nav", "header", "footer", "aside", "form", "button", "noscript"}
    _BLOCKS = {"p", "li", "dd", "h1", "h2", "h3", "h4", "pre", "blockquote"}
    _VOID = _Intro._VOID

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._stack: list[str] = []
        self._skip_depth: int | None = None
        self._block: list[str] | None = None
        self._block_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._VOID:
            return
        self._stack.append(tag)
        cls = dict(attrs).get("class") or ""
        if self._skip_depth is None and (tag in self._SKIP_TAGS or "noprint" in cls or "comments" in cls):
            self._skip_depth = len(self._stack)
        if tag in self._BLOCKS and self._block is None and self._skip_depth is None:
            self._block, self._block_depth = [], len(self._stack)

    def handle_endtag(self, tag):
        if tag in self._VOID or tag not in self._stack:
            return
        while self._stack:
            depth = len(self._stack)
            open_tag = self._stack.pop()
            if self._skip_depth is not None and depth <= self._skip_depth:
                self._skip_depth = None
            if self._block is not None and depth == self._block_depth:
                text = " ".join("".join(self._block).split())
                if text:
                    self.blocks.append(text)
                self._block = None
            if open_tag == tag:
                break

    def handle_data(self, data):
        if self._skip_depth is None and self._block is not None:
            self._block.append(data)


def body_text(html: str, max_chars: int = 1800) -> str:
    parser = _Body()
    parser.feed(html)
    out, size = [], 0
    for block in dict.fromkeys(parser.blocks):
        if size + len(block) > max_chars:
            out.append(block[:max(0, max_chars - size)].rsplit(" ", 1)[0] + " …")
            break
        out.append(block)
        size += len(block) + 1
    return " ".join(out)


def intro(html: str) -> str:
    parser = _Intro()
    parser.feed(html)
    text = " ".join(parser.paragraphs)[:MAX_CHARS]
    if parser.facts:
        text += " Údaje: " + "; ".join(parser.facts)
    return text


class Library:
    def __init__(self, wiki_dir: Path = WIKI_DIR) -> None:
        self._dir = wiki_dir
        self._lock = threading.Lock()
        self._stamp: float | None = None
        self._archives: dict[str, Archive] = {}

    def _open(self) -> dict[str, Archive]:
        current = self._dir / CURRENT
        stamp = current.stat().st_mtime if current.exists() else None
        if stamp != self._stamp:
            files = json.loads(current.read_text()) if stamp else {}
            self._archives = {lang: Archive(self._dir / name) for lang, name in files.items()
                              if (self._dir / name).exists()}
            self._stamp = stamp
        return self._archives

    def languages(self) -> list[str]:
        with self._lock:
            return sorted(self._open())

    def search(self, terms: str, lang: str, count: int = 2) -> list[dict]:
        with self._lock:
            archive = self._open().get(lang)
            if archive is None or not terms.strip():
                return []
            results = []
            for path in self._candidates(archive, terms, count):
                entry = archive.get_entry_by_path(path)
                if entry.is_redirect:
                    entry = entry.get_redirect_entry()
                item = entry.get_item()
                if not item.mimetype.startswith("text/html"):
                    continue
                text = intro(bytes(item.content).decode("utf-8", "replace"))
                if text and all(r["title"] != entry.title for r in results):
                    title_path = entry.path.removeprefix("A/")
                    results.append({"title": entry.title, "text": text,
                                    "url": f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(title_path)}"})
                if len(results) == count:
                    break
            return results

    @staticmethod
    def _candidates(archive: Archive, terms: str, count: int) -> list[str]:
        # Words of the question that are an article title ("Bratislava", "Gerlachovský štít")
        # beat full-text hits, which favour articles that merely mention the words often.
        fulltext = [hit.path for hit in Searcher(archive).search(Query().set_query(terms)).get_results(0, count + 3)]
        return list(dict.fromkeys(titles_in(archive, terms) + fulltext))


def titles_in(archive: Archive, terms: str) -> list[str]:
    """Paths of articles named by consecutive words of *terms*, longest names first."""
    words = terms.split()
    found, covered = [], set()
    for size in range(min(len(words), 4), 0, -1):
        for start in range(len(words) - size + 1):
            span = set(range(start, start + size))
            if span & covered:   # "Štít" inside an already found "Gerlachovský štít"
                continue
            name = "_".join(words[start:start + size])
            for path in (name, name[:1].upper() + name[1:], f"A/{name}", f"A/{name[:1].upper()}{name[1:]}"):
                if archive.has_entry_by_path(path):
                    found.append(path)
                    covered |= span
                    break
    return found
