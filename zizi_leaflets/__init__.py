"""Official medicine leaflets for the family's country (needs pypdf: runs in the app virtualenv).

content/leaflets/sk.json is a home medicine cabinet with the official Slovak leaflets. For every
other country, content/leaflets/<cc>.json names for each Slovak item the same product sold there,
or a local equivalent (same active substance and form), with its official leaflet in the
country's language. The leaflets are downloaded into data/leaflets/<cc>/ and imported as health
documents, so Zizi reads dosage and warnings from the pack the family can actually buy.

python -m zizi_leaflets                 # the family's country (Slovakia when none is chosen)
python -m zizi_leaflets --country DE    # another country
"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import re
import sqlite3
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from zizi_core import connect, emergency, settings
from zizi_core.paths import DATA

CONTENT = Path(__file__).resolve().parents[1] / "content" / "leaflets"
FOLDER = DATA / "leaflets"
TRIED = "leaflets.tried"          # setting: "<CC> <iso date>" of the last full attempt
AGENT = "Mozilla/5.0 (Macintosh) Zizi/1.0"
_FORMATS = ("pdf", "html", "txt", "doc", "docx")
_WORD = ("doc", "docx")       # Hungary's registry gives Word files: kept as text (macOS textutil)
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def countries() -> list[str]:
    """The countries with a leaflet list, e.g. ["AT", "CZ", …, "SK"]."""
    return sorted(p.stem.upper() for p in CONTENT.glob("*.json") if len(p.stem) == 2)


def entries(cc: str) -> list[dict]:
    """The country's leaflets as {"item", "file", "url", "format", "title", "publisher"}; none for "missing"."""
    path = CONTENT / f"{cc.lower()}.json"
    if not path.is_file():
        return []
    slovak = {i["item"]: i for i in json.loads((CONTENT / "sk.json").read_text(encoding="utf-8"))}
    out = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        url = item.get("url") or item.get("source_url")
        fmt = (item.get("format") or "pdf").lower()
        key = item.get("item", "")
        if item.get("missing") or not url or fmt not in _FORMATS or not _KEY_RE.match(key) \
                or not url.startswith("https://"):
            continue
        stem = key.rsplit(".", 1)[0]
        if cc.upper() == "SK":
            file, title = key, item["title"]
        else:
            file = f"{cc.lower()}--{stem}.{'txt' if fmt in _WORD else fmt}"
            home = slovak.get(key, {}).get("title", "").split(" (")[0].split(" – ")[0]
            title = f"{item['product']} ({item.get('substance', '')}) – leták {cc.upper()}"
            if item.get("otc") is False:
                title += " – len na lekársky predpis"
            if home and not item.get("same"):
                title += f"; na Slovensku obdobne {home}"
        out.append({"item": key, "file": file, "url": url, "format": fmt, "title": title,
                    "publisher": item.get("publisher") or "", "note": item.get("note") or ""})
    return out


def wanted(cc: str) -> list[dict]:
    """The Slovak leaflets (questions are searched in Slovak; members speaking another language
    never see them) and, abroad, the country's own."""
    cc = cc.upper()
    return entries("SK") + (entries(cc) if cc != "SK" else [])


def imported(conn: sqlite3.Connection) -> set[str]:
    return {f for (f,) in conn.execute("SELECT file FROM documents WHERE category = 'health'")}


def due(conn: sqlite3.Connection, today: date) -> bool:
    """Leaflets of the family's country are missing and today was not tried yet."""
    cc = emergency.country(conn) or "SK"
    if settings.get(conn, TRIED) == f"{cc} {today.isoformat()}":
        return False
    have = imported(conn)
    return any(e["file"] not in have for e in wanted(cc))


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read(30_000_000)
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
    # A registry that leaves out its intermediate certificate (Poland's): macOS curl completes the
    # chain from the system's trust store and still verifies it.
    done = subprocess.run(["/usr/bin/curl", "-fsSL", "--max-time", "120", "--max-filesize", "30000000",
                           "-A", AGENT, url], capture_output=True, timeout=150)
    if done.returncode:
        raise OSError(f"curl {done.returncode}")
    return done.stdout


def _download(url: str, target: Path, fmt: str = "") -> None:
    """Save the leaflet as *target*: a PDF as it is, anything kept as text (.txt) converted to text.

    The kind is read from the file itself: registries hand out Word files and PDFs whatever the
    link says (Hungary's are Word, some Slovak ones too)."""
    data = _fetch(url)
    is_pdf = b"%PDF" in data[:2048]            # some registries put a header first
    is_word = data.startswith((b"\xd0\xcf\x11\xe0", b"PK"))
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    if target.suffix == ".pdf":
        if not is_pdf:
            raise ValueError("not a PDF")
        partial.write_bytes(data)
    elif target.suffix == ".txt" and (is_pdf or is_word):
        raw = target.with_name(target.name + (".pdf" if is_pdf else ".word"))
        raw.write_bytes(data)
        try:
            if is_pdf:
                from pypdf import PdfReader
                partial.write_text("\n".join(page.extract_text() or "" for page in PdfReader(raw).pages),
                                   encoding="utf-8")
            else:
                subprocess.run(["textutil", "-convert", "txt", "-format",
                                "doc" if data.startswith(b"\xd0") else "docx", "-output", str(partial), str(raw)],
                               check=True, capture_output=True, timeout=120)
        finally:
            raw.unlink(missing_ok=True)
    else:
        partial.write_bytes(data)
    partial.replace(target)


def sync(conn: sqlite3.Connection, cc: str | None = None, refresh: bool = False, pause: float = 1.0,
         log=print) -> int:
    """Download and import the country's leaflets that are not in Zizi yet; returns how many were added."""
    from zizi_docs import import_file   # pypdf
    logging.getLogger("pypdf").setLevel(logging.ERROR)   # font warnings of some makers' PDFs

    cc = (cc or emergency.country(conn) or "SK").upper()
    folder = FOLDER / cc.lower()
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("letáky: už sa sťahujú")
            return 0
        have, added = imported(conn), 0
        for entry in wanted(cc):
            if entry["file"] in have and not refresh:
                continue
            target = folder / entry["file"]
            try:
                if refresh or not target.exists():
                    _download(entry["url"], target, entry["format"])
                    time.sleep(pause)
                source = f"{entry['publisher'] or 'oficiálny leták'}, stiahnuté {date.today():%-d.%-m.%Y}"
                if import_file(conn, target, entry["title"], source, "health"):
                    added += 1
            except Exception as exc:   # one unreachable leaflet must not stop the rest
                target.unlink(missing_ok=True)   # an unreadable file is fetched again next time
                log(f"letáky: {entry['file']} sa nedá stiahnuť ({type(exc).__name__})")
        settings.put(conn, {TRIED: f"{cc} {date.today().isoformat()}"})
        log(f"letáky {cc}: pridaných {added}")
        return added


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_leaflets")
    parser.add_argument("--country", type=str.upper)
    parser.add_argument("--refresh", action="store_true", help="download again even what is in Zizi")
    args = parser.parse_args(argv)
    if args.country and args.country not in countries():
        parser.error(f"pre {args.country} zoznam letákov nemáme (máme: {' '.join(countries())})")
    sync(connect(), args.country, args.refresh)

