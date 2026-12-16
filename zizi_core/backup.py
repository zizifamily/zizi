"""Nightly backup of the family's data to a folder the parents choose (an external disk).

Each run makes a dated folder ``zizi-YYYY-MM-DD-HHMM`` in the chosen folder: the database
copied safely while Zizi runs (SQLite's backup API), everything else the family put into
``data/`` (passwords, certificates, school files, documents, the house guide, photos) and
Hermes' settings and conversations. What can be downloaded again (Wikipedia, voices) and
older local backups are left out. The newest copies are kept, the oldest removed.

A copy is written as ``….partial`` and renamed only when complete, so a folder without that
ending is always a whole backup. RESTORE.txt in the chosen folder says how to bring one back.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from . import settings
from .paths import DATA, HERMES_HOME

TARGET, KEEP, HOUR, LAST = "backup.target", "backup.keep", "backup.hour", "backup.last"
DEFAULT_KEEP, DEFAULT_HOUR = 14, 3
DB_NAME = "zizi.db"
# Downloadable again, or not the family's: never copied.
SKIP = {DB_NAME, f"{DB_NAME}-wal", f"{DB_NAME}-shm", "wiki", "voices", "backups", "voice-debug", "evals"}
HERMES_FILES = ("config.yaml", "SOUL.md", ".env", "state.db")
_NAME_RE = re.compile(r"^zizi-\d{4}-\d{2}-\d{2}-\d{4}$")

RESTORE = """Zizi – obnova zo zálohy / obnova ze zálohy / restoring a backup

Each folder zizi-YYYY-MM-DD-HHMM is one complete backup (folders ending in .partial are not).

1. Stop Zizi:   sudo launchctl bootout system/sk.zizi.app
2. Copy the folder "data" of the chosen backup over Zizi's data folder
   (~/Projects/zizi/data, or wherever Zizi is installed), e.g.:
   rsync -a zizi-2026-12-16-0300/data/ ~/Projects/zizi/data/
3. Hermes' settings and conversations are in the folder "hermes": copy them to ~/.hermes/
4. Start Zizi:  sudo launchctl bootstrap system /Library/LaunchDaemons/sk.zizi.app.plist

The backup holds the family's passwords and keys: keep the disk safe (an encrypted disk is best).
"""


class BackupError(Exception):
    """The backup could not be made; the message is safe to show the parent."""


def config(conn: sqlite3.Connection) -> dict:
    keep = settings.get(conn, KEEP)
    hour = settings.get(conn, HOUR)
    return {"target": settings.get(conn, TARGET) or "",
            "keep": int(keep) if str(keep or "").isdigit() else DEFAULT_KEEP,
            "hour": int(hour) if str(hour or "").isdigit() else DEFAULT_HOUR,
            "last": settings.get(conn, LAST) or ""}


def set_config(conn: sqlite3.Connection, target: str, keep: int, hour: int) -> None:
    target = (target or "").strip()
    if target and not Path(target).is_absolute():
        raise BackupError("Priečinok zálohy musí byť celá cesta, napríklad /Volumes/Zaloha/Zizi.")
    if target and Path(target).resolve().is_relative_to(DATA.resolve()):
        raise BackupError("Záloha nemôže byť v priečinku data samotnej Zizi.")
    if not 1 <= keep <= 365 or not 0 <= hour <= 23:
        raise BackupError("Počet záloh 1–365, hodina 0–23.")
    settings.put(conn, {TARGET: target, KEEP: str(keep), HOUR: str(hour)})


def due(conn: sqlite3.Connection, now: datetime) -> bool:
    """A target is set, it is the backup hour or later, and today has no backup yet."""
    c = config(conn)
    return bool(c["target"]) and now.hour >= c["hour"] and not c["last"].startswith(f"ok {now:%Y-%m-%d}")


def _copy_db(source: Path, dest: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def _ignore(directory: str, names: list[str]) -> set[str]:
    """Symlinks (the Wikipedia folder lives elsewhere) and sockets are not copied."""
    return {n for n in names if os.path.islink(os.path.join(directory, n))
            or not (os.path.isfile(os.path.join(directory, n)) or os.path.isdir(os.path.join(directory, n)))}


def run(target: str | Path, keep: int = DEFAULT_KEEP, data: Path = DATA, hermes: Path = HERMES_HOME,
        now: datetime | None = None) -> Path:
    """Make one backup in *target*; returns its folder. Raises BackupError."""
    now = now or datetime.now()
    target = Path(target)
    if not target.parent.exists():   # an unplugged disk: /Volumes/Disk is gone
        raise BackupError(f"Disk so zálohou nie je pripojený ({target.parent}).")
    try:
        target.mkdir(exist_ok=True)
        final = target / f"zizi-{now:%Y-%m-%d-%H%M}"
        work = target / f"{final.name}.partial"
        if work.exists():
            shutil.rmtree(work)
        (work / "data").mkdir(parents=True)
        if (data / DB_NAME).exists():
            _copy_db(data / DB_NAME, work / "data" / DB_NAME)
        for item in sorted(data.iterdir()):
            if item.name in SKIP or item.is_symlink():
                continue
            if item.is_dir():
                shutil.copytree(item, work / "data" / item.name, ignore=_ignore)
            elif item.is_file():
                shutil.copy2(item, work / "data" / item.name)
        if hermes.is_dir():
            (work / "hermes").mkdir()
            for name in HERMES_FILES:
                source = hermes / name
                if source.is_file():
                    if name.endswith(".db"):
                        _copy_db(source, work / "hermes" / name)
                    else:
                        shutil.copy2(source, work / "hermes" / name)
        if final.exists():
            shutil.rmtree(final)
        work.rename(final)
        (target / "RESTORE.txt").write_text(RESTORE)
    except OSError as exc:
        raise BackupError(f"Zálohu sa nepodarilo zapísať ({exc.strerror or type(exc).__name__}).") from exc
    prune(target, keep)
    return final


def backups(target: str | Path) -> list[Path]:
    """Complete backups in *target*, oldest first."""
    target = Path(target)
    if not target.is_dir():
        return []
    return sorted(p for p in target.iterdir() if p.is_dir() and _NAME_RE.match(p.name))


def prune(target: str | Path, keep: int) -> list[Path]:
    """Remove all but the *keep* newest complete backups, and leftover partial ones."""
    removed = backups(target)[:-keep] if keep > 0 else []
    removed += [p for p in Path(target).iterdir() if p.is_dir() and p.name.endswith(".partial")
                and _NAME_RE.match(p.name.removesuffix(".partial"))]
    for path in removed:
        shutil.rmtree(path, ignore_errors=True)
    return removed


def run_if_due(conn: sqlite3.Connection, now: datetime | None = None) -> str | None:
    """The nightly job: back up when due and record the result ("ok …" or "error …")."""
    now = now or datetime.now()
    if not due(conn, now):
        return None
    c = config(conn)
    # One try an hour: a failed night (disk unplugged) is retried, but not every minute.
    if c["last"].startswith(f"error {now:%Y-%m-%d %H}"):
        return None
    try:
        folder = run(c["target"], c["keep"], now=now)
        result = f"ok {now:%Y-%m-%d %H:%M} {folder.name}"
    except BackupError as exc:
        result = f"error {now:%Y-%m-%d %H:%M} {exc}"
    settings.put(conn, {LAST: result})
    return result
