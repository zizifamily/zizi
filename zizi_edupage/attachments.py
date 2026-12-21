"""Files attached to EduPage items: download them (the app offers them for download) and
pull out the text of the readable ones.

PDF needs pypdf (app virtualenv); Word and PowerPoint files are zipped XML and read with
the standard library. Photos are kept without text.
"""

from __future__ import annotations

import html
import io
import json
import logging
import re
import zipfile
from pathlib import Path

from pypdf import PdfReader

from zizi_core import school
from zizi_core.db import DEFAULT_DB_PATH

READABLE = (".pdf", ".docx", ".pptx", ".txt")
MAX_BYTES = 60_000_000
MAX_CHARS = 20_000
FILES_DIR = DEFAULT_DB_PATH.parent / "school"

log = logging.getLogger("zizi_edupage.attachments")

_SLIDE_RE = re.compile(r"ppt/slides/slide(\d+)\.xml")


def listed(additional_data: dict | None) -> list[tuple[str, str]]:
    """(src, name) pairs: EduPage sends a list of {src, name}, or a {src: name} map, maybe as JSON text."""
    out = []
    for key in ("attachments", "attachements"):
        value = (additional_data or {}).get(key)
        if isinstance(value, str):
            value = json.loads(value or "{}")
        if isinstance(value, dict):
            out += list(value.items())
        elif isinstance(value, list):
            out += [(a["src"], a["name"]) for a in value if a.get("src") and a.get("name")]
    return out


def _xml_text(xml: bytes, paragraph: str, run: str) -> str:
    paragraphs = re.split(rf"</{paragraph}>", xml.decode("utf-8", "replace"))
    found = (" ".join(re.findall(rf"<{run}(?: [^>]*)?>([^<]*)</{run}>", p)) for p in paragraphs)
    return "\n".join(html.unescape(t).strip() for t in found if t.strip())


def text_of(name: str, data: bytes) -> str:
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    elif suffix == ".docx":
        text = _xml_text(zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml"), "w:p", "w:t")
    elif suffix == ".pptx":
        archive = zipfile.ZipFile(io.BytesIO(data))
        slides = sorted((int(m.group(1)), n) for n in archive.namelist() if (m := _SLIDE_RE.fullmatch(n)))
        text = "\n".join(f"Snímka {number}: " + _xml_text(archive.read(n), "a:p", "a:t").replace("\n", " ")
                         for number, n in slides)
    else:
        text = data.decode("utf-8", "replace")
    return text[:MAX_CHARS]


def fetch(conn, edupage, subdomain: str, event_id: str, files: list[tuple[str, str]]) -> int:
    """Keep the attachments of one stored item that are not kept yet; returns how many were added.

    A failed download is left for the next run; a file that downloads but cannot be read (or
    is too big to keep) is recorded anyway, so it is not fetched again."""
    added = 0
    for src, name in files:
        if school.has_attachment(conn, subdomain, event_id, name):
            continue
        url = src if src.startswith("http") else f"https://{subdomain}.edupage.org{src}"
        try:
            resp = edupage.session.get(url)
            resp.raise_for_status()
        except Exception as exc:   # network or EduPage hiccup: try again next sync
            log.warning("attachment %s of %s/%s not downloaded: %s", name, subdomain, event_id, exc)
            continue
        path, text = "", ""
        if len(resp.content) <= MAX_BYTES:
            target = FILES_DIR / subdomain / str(event_id) / Path(name).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(resp.content)
            path = str(target)
            if name.lower().endswith(READABLE):
                try:
                    text = text_of(name, resp.content)
                except Exception as exc:   # a broken or unusual file: keep it without text
                    log.warning("attachment %s of %s/%s not readable: %s", name, subdomain, event_id, exc)
        school.add_attachment(conn, subdomain, event_id, name, path, text)
        added += 1
    return added


def keep(conn, school_id: str, event_id: str, files: list[tuple[str, str]], download,
         errors: tuple = (Exception,)) -> int:
    """fetch() for the other school systems: *download(where)* gives a file's bytes and raises one
    of *errors* when it cannot (the file is then tried again on the next run). The name is reduced
    to its last part, so a name from a school's server cannot write outside FILES_DIR."""
    added = 0
    for where, name in files:
        name = Path(str(name or "").replace("\\", "/")).name.strip(" .") or "príloha"
        if school.has_attachment(conn, school_id, event_id, name):
            continue
        try:
            data = download(where)
        except errors as exc:
            log.warning("attachment %s of %s/%s not downloaded: %s", name, school_id, event_id, exc)
            continue
        path, text = "", ""
        if len(data) <= MAX_BYTES:
            target = FILES_DIR / school_id.replace(":", "_") / str(event_id).replace(":", "_") / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            path = str(target)
            if name.lower().endswith(READABLE):
                try:
                    text = text_of(name, data)
                except Exception as exc:   # a broken or unusual file: keep it without text
                    log.warning("attachment %s of %s/%s not readable: %s", name, school_id, event_id, exc)
        school.add_attachment(conn, school_id, event_id, name, path, text)
        added += 1
    return added
