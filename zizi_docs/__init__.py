"""Import PDFs and texts into Zizi's offline documents (needs pypdf, so it runs in the app virtualenv).

python -m zizi_docs FILE.pdf --title "Príručka Pripravení" --source "SME, október 2026"
python -m zizi_docs --manifest data/health-sources/manifest.json --category health
python -m zizi_docs --manifest content/krizova-prirucka/manifest.json    # our own guide (markdown)

Pages become chunks of about CHUNK_CHARS characters; a handbook's "KARTIČKA P02-01" cards
become one chunk each. Re-importing the same file replaces it.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader

from zizi_core import connect
from zizi_core.documents import add_document

CHUNK_CHARS = 900
_CARD_RE = re.compile(r"(KARTIČKA\s+P\d{2}-\d{2})")
_PART_RE = re.compile(r"ČASŤ\s+(\d+)\s+Z\s+\d+\s+(.{5,80}?\?|[0-9A-ZÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ ,.–-]{8,90})")
# The upper-case title runs into the first word of the text ("KYBERÚTOK V apríli").
_TRAILING_LETTER_RE = re.compile(r"\s+\w$")


def _clean(text: str) -> str:
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)   # words hyphenated across lines
    return " ".join(text.split())


def _split(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Pieces of about *size* characters, cut after a sentence."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if current and len(current) + len(sentence) > size:
            pieces.append(current)
            current = ""
        current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def chunks(pages: list[str]) -> list[tuple[int, str | None, str]]:
    out, part = [], None
    for number, raw in enumerate(pages, start=1):
        text = _clean(raw)
        cards = _CARD_RE.split(text)
        if len(cards) > 1:
            for label, body in zip(cards[1::2], cards[2::2]):
                out.append((number, " ".join(label.split()).title(), body.strip()))
            continue
        if found := _PART_RE.search(text):
            title = _TRAILING_LETTER_RE.sub("", found.group(2).strip()).replace(" .", ".")
            part = f"Časť {found.group(1)}: {title.capitalize()}"
        out += [(number, part, piece) for piece in _split(text)]
    return out


_WIKI_HEADING_RE = re.compile(r"^\s*(=+)\s*(.+?)\s*\1\s*$")
# Our own guides are markdown: "## Section" heads the chunks, "- " items are sentences.
_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_MD_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
# Wikipedia sections that are lists of sources, not knowledge.
_SKIP_SECTIONS = {"referencie", "pozri aj", "externé odkazy", "literatúra", "zdroje", "iné projekty", "poznámky"}


def text_chunks(text: str, title: str) -> list[tuple[None, str | None, str]]:
    """A plain text (a Wikipedia extract with "== Section ==" lines) as chunks headed by section."""
    out, heading, lines = [], title, []

    def flush():
        body = " ".join(" ".join(lines).split())
        if body and heading.lower() not in _SKIP_SECTIONS:
            out.extend((None, heading, piece) for piece in _split(body))
        lines.clear()

    for line in text.splitlines():
        found = _WIKI_HEADING_RE.match(line)
        if found:
            flush()
            heading = found.group(2)
        else:
            lines.append(line)
    flush()
    return out


def markdown_chunks(text: str, title: str) -> list[tuple[None, str | None, str]]:
    """A markdown guide as chunks headed by its "##" sections, without list marks and emphasis."""
    plain = []
    for line in text.splitlines():
        if found := _MD_HEADING_RE.match(line):
            plain.append(f"== {found.group(2)} ==")
        else:
            plain.append(_MD_ITEM_RE.sub("", line).replace("**", "").replace("__", ""))
    return text_chunks("\n".join(plain), title)


class _Text(HTMLParser):
    """The readable text of a saved web page, headings as "== Heading ==" lines."""
    _SKIP = {"script", "style", "nav", "header", "footer", "noscript", "form", "button"}
    _BLOCK = {"p", "li", "div", "br", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.out, self.skip, self.heading = [], 0, None

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4"):
            self.heading = []
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("h1", "h2", "h3", "h4") and self.heading is not None:
            text = " ".join("".join(self.heading).split())
            self.out.append(f"\n== {text} ==\n" if text else "\n")
            self.heading = None

    def handle_data(self, data):
        if self.skip:
            return
        (self.heading if self.heading is not None else self.out).append(data)


def html_text(raw: str) -> str:
    parser = _Text()
    parser.feed(raw)
    return "".join(parser.out)


def import_file(conn, path: Path, title: str, source: str, category: str) -> int:
    if path.suffix.lower() == ".pdf":
        found = chunks([p.extract_text() or "" for p in PdfReader(path).pages])
    elif path.suffix.lower() in (".html", ".htm"):
        found = text_chunks(html_text(path.read_text(encoding="utf-8", errors="replace")), title)
    elif path.suffix.lower() == ".md":
        found = markdown_chunks(path.read_text(encoding="utf-8"), title)
    else:
        found = text_chunks(path.read_text(encoding="utf-8"), title)
    if found:
        add_document(conn, title, source, path.name, found, category)
    return len(found)


def import_manifest(manifest: Path, category: str) -> None:
    """Every file a manifest lists ({"file", "title", "publisher", "source_url"}), next to it in raw/.

    Our own texts (no raw/ folder) lie next to the manifest and name their "source" themselves."""
    folder = manifest.parent / "raw"
    if not folder.is_dir():
        folder = manifest.parent
    conn = connect()
    total = 0
    for item in json.loads(manifest.read_text(encoding="utf-8")):
        path = folder / item["file"]
        if not path.exists():
            print(f"chýba: {item['file']}")
            continue
        source = item.get("source") or (
            f"{item.get('publisher') or 'zdroj'}, stiahnuté {date.fromtimestamp(path.stat().st_mtime):%-d.%-m.%Y}")
        try:
            n = import_file(conn, path, item["title"], source, category)
        except Exception as exc:   # one unreadable file must not stop the rest
            print(f"nedá sa prečítať: {item['file']} ({type(exc).__name__})")
            continue
        total += n
        print(f"{item['title']}: {n} úsekov" if n else f"prázdne: {item['file']}")
    print(f"spolu {total} úsekov")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_docs")
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("--title")
    parser.add_argument("--source")
    parser.add_argument("--category", default="preparedness")
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args(argv)
    if args.manifest:
        return import_manifest(args.manifest, args.category)
    if not (args.file and args.title and args.source):
        parser.error("FILE, --title a --source sú povinné (alebo --manifest)")
    n = import_file(connect(), args.file, args.title, args.source, args.category)
    print(f"{args.title}: {n} úsekov")

