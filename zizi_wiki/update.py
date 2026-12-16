"""Nightly: is there a newer Wikipedia or topic collection on Kiwix? Download it, verify it, switch to it.

python -m zizi_wiki.update            check and update every language
python -m zizi_wiki.update --check    only report what is newer

The new file is complete and checksum-verified before current.json points at it; the
old one is deleted afterwards. A download cut short resumes the next night.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import logging
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from .collections import COLLECTIONS_DIR
from .library import CURRENT, WIKI_DIR

ZIM = "https://download.kiwix.org/zim/"
BASE = ZIM + "wikipedia/"
LANGS = ("sk", "en")
FLAVOUR = "maxi"           # with pictures
SPARE_BYTES = 20 * 1024**3  # keep this much free on top of the new file

log = logging.getLogger("zizi_wiki.update")


def _get(url: str, timeout: int = 60) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read()


def latest(listing: str, lang: str) -> str | None:
    """Newest file name for *lang* in the Kiwix directory listing (names end in YYYY-MM)."""
    names = set(re.findall(rf"wikipedia_{lang}_all_{FLAVOUR}_\d{{4}}-\d{{2}}\.zim(?=[\"<])", listing))
    return max(names, default=None)


def current(wiki_dir: Path) -> dict[str, str]:
    path = wiki_dir / CURRENT
    return json.loads(path.read_text()) if path.exists() else {}


def _set_current(wiki_dir: Path, files: dict[str, str]) -> None:
    tmp = wiki_dir / f"{CURRENT}.tmp"
    tmp.write_text(json.dumps(files, indent=1, sort_keys=True) + "\n")
    tmp.replace(wiki_dir / CURRENT)   # atomic: the server never reads half a file


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(16 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def download(name: str, wiki_dir: Path, base: str = BASE) -> Path:
    """Fetch *name* (resuming a partial file) and verify it; returns the finished file."""
    target, part = wiki_dir / name, wiki_dir / f"{name}.part"
    if target.exists():
        return target
    expected = _get(base + name + ".sha256").decode().split()[0]
    size = int(urllib.request.urlopen(urllib.request.Request(base + name, method="HEAD"), timeout=60)
               .headers["Content-Length"])
    if part.exists() and time.time() - part.stat().st_mtime < 300:
        raise RuntimeError(f"{name} práve sťahuje iný proces; skúsim to zajtra.")
    have = part.stat().st_size if part.exists() else 0
    if shutil.disk_usage(wiki_dir).free < size - have + SPARE_BYTES:
        raise RuntimeError(f"Na disku nie je miesto pre {name} ({size / 1024**3:.0f} GB).")
    subprocess.run(["curl", "-fsSL", "-C", "-", "--retry", "10", "--retry-delay", "30",
                    "-o", str(part), base + name], check=True)
    if _sha256(part) != expected:
        part.unlink()
        raise RuntimeError(f"{name}: kontrolný súčet nesedí, súbor zmazaný; stiahne sa znova.")
    part.replace(target)
    return target


def adopt_local(wiki_dir: Path) -> dict[str, str]:
    """Register finished downloads nobody pointed current.json at yet (first install)."""
    files = current(wiki_dir)
    for lang in LANGS:
        local = sorted(p.name for p in wiki_dir.glob(f"wikipedia_{lang}_all_{FLAVOUR}_*.zim"))
        if local and lang not in files:
            files[lang] = local[-1]
    _set_current(wiki_dir, files)
    return files


_DATED = re.compile(r"^(.+)_(\d{4}-\d{2})\.zim$")


def kiwix_dir(stem: str) -> str:
    """The Kiwix directory a collection is published in ("diy.stackexchange.com_en_all" → stack_exchange)."""
    if "stackexchange" in stem:
        return "stack_exchange"
    for name in ("ifixit", "wikivoyage", "wiktionary"):
        if stem.startswith(name):
            return name
    return "zimit" if ".gov_" in stem else "other"


def update_collections(directory: Path = COLLECTIONS_DIR, check_only: bool = False, get=None) -> None:
    """Each topic collection in *directory* replaced by its newest Kiwix release.

    The search opens the newest file of each collection, so the new one is used as soon as it is
    complete; the old one is deleted afterwards. One failure does not stop the others."""
    get = get or (lambda url: _get(url).decode())
    listings: dict[str, str] = {}
    for path in sorted(directory.glob("*.zim")) if directory.exists() else []:
        found = _DATED.match(path.name)
        if not found:
            continue
        stem, folder = found.group(1), kiwix_dir(found.group(1))
        try:
            if folder not in listings:
                listings[folder] = get(f"{ZIM}{folder}/")
            names = set(re.findall(rf"{re.escape(stem)}_\d{{4}}-\d{{2}}\.zim(?=[\"<])", listings[folder]))
            newest = max(names, default=path.name)
            if newest <= path.name:
                log.info("%s: aktuálne (%s)", stem, path.name)
                continue
            log.info("%s: novšia verzia %s (máme %s)", stem, newest, path.name)
            if check_only:
                continue
            download(newest, directory, f"{ZIM}{folder}/")
            path.unlink(missing_ok=True)
            path.with_name(path.name + ".sha256").unlink(missing_ok=True)
            log.info("%s: prepnuté na %s", stem, newest)
        except Exception as exc:  # noqa: BLE001 - the next collection and the next night still run
            log.warning("%s: aktualizácia zlyhala: %s", stem, exc)


def update(wiki_dir: Path = WIKI_DIR, check_only: bool = False) -> None:
    # A 120 GB download can outlast the night: never let two runs append to the same file.
    with (wiki_dir / ".update.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("iná aktualizácia ešte beží")
            return
        _update(wiki_dir, check_only)
        update_collections(check_only=check_only)


def _update(wiki_dir: Path, check_only: bool) -> None:
    files = adopt_local(wiki_dir)
    listing = _get(BASE).decode()
    for lang in LANGS:
        newest, have = latest(listing, lang), files.get(lang)
        if not newest or (have and newest <= have):
            log.info("%s: aktuálne (%s)", lang, have)
            continue
        log.info("%s: novšia verzia %s (máme %s)", lang, newest, have)
        if check_only:
            continue
        download(newest, wiki_dir)
        _set_current(wiki_dir, {**current(wiki_dir), lang: newest})
        if have and have != newest:
            (wiki_dir / have).unlink(missing_ok=True)   # the server reopens on its next search
        log.info("%s: prepnuté na %s", lang, newest)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_wiki.update")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    update(check_only=args.check)


if __name__ == "__main__":
    main()
