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
CHOICE = "choice.json"     # what the family picked at installation (zizi_wiki.update --choose)
DEFAULT_CHOICE = {"wikipedia": {"sk": "maxi", "en": "maxi"}, "packs": []}
FLAVOURS = ("maxi", "nopic", "mini")   # with pictures, text only, first paragraphs only
# Expert collections the installer offers, by pack: (Kiwix directory, file name without the date).
PACKS = {
    "health": [("other", "mdwiki_en_all"), ("other", "wikem_en_all_maxi"), ("zimit", "medlineplus.gov_en_all"),
               ("other", "zimgit-medicine_en"), ("zimit", "wwwnc.cdc.gov_en_all"),
               ("other", "zimgit-post-disaster_en"), ("other", "appropedia_en_all_maxi"),
               ("other", "energypedia_en_all_maxi"), ("other", "zimgit-food-preparation_en"),
               ("other", "zimgit-knots_en"), ("stack_exchange", "outdoors.stackexchange.com_en_all")],
    "home": [("ifixit", "ifixit_en_all"), ("stack_exchange", "diy.stackexchange.com_en_all"),
             ("stack_exchange", "electronics.stackexchange.com_en_all"),
             ("stack_exchange", "mechanics.stackexchange.com_en_all"),
             ("stack_exchange", "gardening.stackexchange.com_en_all"), ("other", "gardenology.org_en_all"),
             ("stack_exchange", "cooking.stackexchange.com_en_all"),
             ("stack_exchange", "homebrew.stackexchange.com_en_all")],
}
SPARE_BYTES = 20 * 1024**3  # keep this much free on top of the new file
# A Wikipedia language code as Kiwix names its files: "de", "bar", "zh-classical".
LANG_RE = re.compile(r"[a-z]{2,3}(?:-[a-z]+)*")
_LISTED_RE = re.compile(r"wikipedia_([a-z]{2,3}(?:-[a-z]+)*)_all_(maxi|nopic|mini)_(\d{4}-\d{2})\.zim</a>"
                        r"\s+\S+\s+\S+\s+([\d.]+[KMG])")

log = logging.getLogger("zizi_wiki.update")


def _get(url: str, timeout: int = 60) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read()


def latest(listing: str, lang: str, flavour: str = "maxi") -> str | None:
    """Newest file name for *lang* in the Kiwix directory listing (names end in YYYY-MM)."""
    names = set(re.findall(rf"wikipedia_{lang}_all_{flavour}_\d{{4}}-\d{{2}}\.zim(?=[\"<])", listing))
    return max(names, default=None)


def chosen(wiki_dir: Path) -> dict:
    """{"wikipedia": {lang: flavour}, "packs": [...]}: the family's choice, or Slovak and English with pictures."""
    path = wiki_dir / CHOICE
    return json.loads(path.read_text()) if path.exists() else DEFAULT_CHOICE


def choose(wiki_dir: Path, wikipedia: dict[str, str], packs: list[str]) -> dict:
    """Save the family's choice; unknown sizes and packs are refused."""
    bad = [f for f in wikipedia.values() if f not in FLAVOURS] + [p for p in packs if p not in PACKS]
    bad += [lang for lang in wikipedia if not LANG_RE.fullmatch(lang)]
    if bad:
        raise ValueError(f"unknown choice: {bad}")
    choice = {"wikipedia": wikipedia, "packs": packs}
    wiki_dir.mkdir(parents=True, exist_ok=True)
    (wiki_dir / CHOICE).write_text(json.dumps(choice, indent=1) + "\n")
    return choice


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


def available(listing: str) -> dict[str, dict[str, str]]:
    """Every Wikipedia language on Kiwix with the size of its newest file per flavour:
    {"de": {"maxi": "47G", "nopic": "19G", "mini": "5.4G"}, …}."""
    newest: dict[tuple[str, str], tuple[str, str]] = {}
    for lang, flavour, month, size in _LISTED_RE.findall(listing):
        if (lang, flavour) not in newest or month > newest[lang, flavour][0]:
            newest[lang, flavour] = (month, size)
    found: dict[str, dict[str, str]] = {}
    for (lang, flavour), (_, size) in sorted(newest.items()):
        found.setdefault(lang, {})[flavour] = size
    return found


def add_language(wiki_dir: Path, lang: str, flavour: str) -> dict:
    """The family wants *lang* in *flavour* (another size replaces the one they had)."""
    choice = chosen(wiki_dir)
    return choose(wiki_dir, {**choice["wikipedia"], lang: flavour}, choice.get("packs", []))


def remove_language(wiki_dir: Path, lang: str) -> dict:
    """*lang* no longer wanted: off the list, out of current.json, its files deleted."""
    choice = chosen(wiki_dir)
    wikipedia = {k: v for k, v in choice["wikipedia"].items() if k != lang}
    choice = choose(wiki_dir, wikipedia, choice.get("packs", []))
    files = current(wiki_dir)
    if lang in files:
        _set_current(wiki_dir, {k: v for k, v in files.items() if k != lang})
    for path in wiki_dir.glob(f"wikipedia_{lang}_all_*.zim*"):
        path.unlink(missing_ok=True)   # the server reopens on its next search
    return choice


def running(wiki_dir: Path) -> bool:
    """Is an update (a download) going on right now?"""
    lock_path = wiki_dir / ".update.lock"
    if not lock_path.exists():
        return False
    with lock_path.open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(lock, fcntl.LOCK_UN)
    return False


def state(wiki_dir: Path) -> dict:
    """What Settings shows: the chosen languages, the file in use, bytes of a download under way."""
    files = current(wiki_dir) if wiki_dir.exists() else {}
    partial = {}
    for part in wiki_dir.glob("wikipedia_*.zim.part") if wiki_dir.exists() else []:
        found = re.match(r"wikipedia_(.+?)_all_", part.name)
        if found:
            partial[found.group(1)] = part.stat().st_size
    choice = chosen(wiki_dir)
    return {"chosen": choice["wikipedia"], "packs": choice.get("packs", []), "files": files,
            "downloading": partial, "running": running(wiki_dir),
            "free_gb": round(shutil.disk_usage(next(p for p in (wiki_dir, *wiki_dir.parents) if p.exists()))
                             .free / 1024**3)}


def adopt_local(wiki_dir: Path) -> dict[str, str]:
    """Register finished downloads nobody pointed current.json at yet (first install)."""
    files = current(wiki_dir)
    for lang, flavour in chosen(wiki_dir)["wikipedia"].items():
        local = sorted(p.name for p in wiki_dir.glob(f"wikipedia_{lang}_all_{flavour}_*.zim"))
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


def fetch_packs(packs: list[str], directory: Path = COLLECTIONS_DIR, check_only: bool = False, get=None) -> None:
    """Download the newest release of each chosen pack's collections that is not here yet."""
    get = get or (lambda url: _get(url).decode())
    listings: dict[str, str] = {}
    have = {found.group(1) for path in directory.glob("*.zim") if (found := _DATED.match(path.name))} \
        if directory.exists() else set()
    for folder, stem in [item for pack in packs for item in PACKS.get(pack, [])]:
        if stem in have:
            continue
        try:
            if folder not in listings:
                listings[folder] = get(f"{ZIM}{folder}/")
            newest = max(re.findall(rf"{re.escape(stem)}_\d{{4}}-\d{{2}}\.zim(?=[\"<])", listings[folder]), default=None)
            if not newest:
                log.warning("%s: na Kiwixe sa nenašla", stem)
                continue
            log.info("%s: sťahujem %s", stem, newest)
            if not check_only:
                directory.mkdir(parents=True, exist_ok=True)
                download(newest, directory, f"{ZIM}{folder}/")
        except Exception as exc:  # noqa: BLE001 - the other collections still come
            log.warning("%s: stiahnutie zlyhalo: %s", stem, exc)


def update(wiki_dir: Path = WIKI_DIR, check_only: bool = False) -> None:
    # A 120 GB download can outlast the night: never let two runs append to the same file.
    wiki_dir.mkdir(parents=True, exist_ok=True)
    with (wiki_dir / ".update.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("iná aktualizácia ešte beží")
            return
        _update(wiki_dir, check_only)
        fetch_packs(chosen(wiki_dir).get("packs", []), check_only=check_only)
        update_collections(check_only=check_only)


def _update(wiki_dir: Path, check_only: bool) -> None:
    files = adopt_local(wiki_dir)
    listing = _get(BASE).decode()
    for lang, flavour in chosen(wiki_dir)["wikipedia"].items():
        newest, have = latest(listing, lang, flavour), files.get(lang)
        # Another size than before (the family chose again) is replaced even when it is older.
        same = bool(have) and have.rsplit("_", 1)[0] == newest.rsplit("_", 1)[0] if newest else True
        if not newest or (same and newest <= have):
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
    parser.add_argument("--choose", metavar="LANG:SIZE", nargs="*",
                        help="save the family's choice, e.g. --choose sk:maxi en:nopic --packs health")
    parser.add_argument("--packs", nargs="*", default=[], choices=sorted(PACKS))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.choose is not None:
        print(json.dumps(choose(WIKI_DIR, dict(item.split(":", 1) for item in args.choose), args.packs)))
        return
    update(check_only=args.check)


if __name__ == "__main__":
    main()
