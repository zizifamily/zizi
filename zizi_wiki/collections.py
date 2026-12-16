"""Topic collections (Kiwix files in data/wiki/collections): which file serves which topic,
and an English search for a Slovak question.

The files are named <name>_<lang>_…_<YYYY-MM>.zim; a topic lists name prefixes in the
order they are asked, so the most trusted source answers first.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path

from libzim.reader import Archive
from libzim.search import Query, Searcher
from libzim.suggestion import SuggestionSearcher

# The model Zizi already runs (Hermes' main model), so no second model takes memory.
from zizi_core.llm import side_model

from .library import WIKI_DIR, body_text, titles_in

COLLECTIONS_DIR = WIKI_DIR / "collections"
OLLAMA_CHAT = "http://127.0.0.1:11434/api/chat"

TOPICS = {
    "health": ("wikem", "mdwiki", "medlineplus.gov", "zimgit-medicine", "wwwnc.cdc.gov"),
    "repair": ("ifixit", "diy.stackexchange.com", "electronics.stackexchange.com", "mechanics.stackexchange.com"),
    "survival": ("zimgit-post-disaster", "appropedia", "energypedia", "zimgit-food-preparation",
                 "zimgit-knots", "outdoors.stackexchange.com"),
    "garden": ("gardening.stackexchange.com", "gardenology.org"),
    "cooking": ("cooking.stackexchange.com", "homebrew.stackexchange.com", "zimgit-food-preparation"),
    "travel": ("wikivoyage",),
}
# Machine translations of a page ("Burns/ar") and listing pages are not answers.
_SKIP_PATH_RE = re.compile(r"/[a-z]{2}(?:-[a-z]+)?$|^questions/tagged/|^tags/|^users/")
_TRANSLATE = ("Translate the Slovak question into 2 to 5 English search keywords for an encyclopedia. "
              "Answer with the English keywords only, nothing else.\n\nQuestion: ")


class Collections:
    def __init__(self, directory: Path = COLLECTIONS_DIR) -> None:
        self._dir = directory
        self._lock = threading.Lock()
        self._stamp: float | None = None
        self._open: dict[str, Archive] = {}
        self._keywords: dict[str, str] = {}

    def _archives(self) -> dict[str, Archive]:
        stamp = self._dir.stat().st_mtime if self._dir.exists() else None
        if stamp != self._stamp:
            # One file per collection: the newest wins when an update left two side by side.
            newest = {}
            for path in sorted(self._dir.glob("*.zim")) if stamp else []:
                newest[re.sub(r"_\d{4}-\d{2}\.zim$", "", path.name)] = path
            self._open = {name: Archive(path) for name, path in newest.items()}
            self._stamp = stamp
        return self._open

    def keywords(self, question: str) -> str:
        """English search words for a Slovak question, from the local model (cached)."""
        if len(self._keywords) > 500:
            self._keywords.clear()
        if question not in self._keywords:
            body = {"model": side_model(), "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 24},
                    "messages": [{"role": "user", "content": _TRANSLATE + question}]}
            req = urllib.request.Request(OLLAMA_CHAT, json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                answer = json.load(resp)["message"]["content"]
            self._keywords[question] = " ".join(answer.replace(",", " ").split())[:120]
        return self._keywords[question]

    def search(self, question: str, topics: list[str], total: int = 3) -> dict:
        terms = self.keywords(question)
        results = []
        with self._lock:
            archives = self._archives()
            for topic in topics:
                for prefix in TOPICS.get(topic, ()):
                    for name, archive in archives.items():
                        # One article per collection: several sources beat one source three times.
                        if name.startswith(prefix) and len(results) < total:
                            results += self._best(archive, terms, 1)
        return {"keywords": terms, "results": results}

    @staticmethod
    def _best(archive: Archive, terms: str, count: int) -> list[dict]:
        title = archive.get_metadata("Title").decode() if "Title" in archive.metadata_keys else ""
        paths = titles_in(archive, terms)
        paths += list(SuggestionSearcher(archive).suggest(terms).get_results(0, 3))
        if archive.has_fulltext_index:
            paths += [hit.path for hit in Searcher(archive).search(Query().set_query(terms)).get_results(0, 5)]
        found = []
        for path in dict.fromkeys(paths):
            if _SKIP_PATH_RE.search(path):
                continue
            entry = archive.get_entry_by_path(path)
            if entry.is_redirect:
                entry = entry.get_redirect_entry()
            item = entry.get_item()
            if not item.mimetype.startswith("text/html"):
                continue
            text = body_text(bytes(item.content).decode("utf-8", "replace"))
            if text:
                found.append({"collection": title, "title": entry.title, "text": text})
            if len(found) == count:
                break
        return found
