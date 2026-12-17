"""Updates from Zizi's public repository (the "origin" the installer cloned), applied by a parent.

Settings → System shows when a newer Zizi is out and what changed. "Update" does it safely:
the new code is merged in a separate worktree first (keeping the family's own changes from
Own Claude), its Python libraries installed and the tests run there; only when all of that
works does Zizi's folder move to the result and Zizi restart. Anything that fails leaves Zizi
exactly as it was and says why. Nothing is updated without a parent pressing the button.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from zizi_core.paths import REPO, TOOLS

BRANCH = "main"
FETCH_SECONDS = 120
TEST_SECONDS = 900
INSTALL_SECONDS = 900
# What the last check found; the app checks every few hours, a parent can check now.
STATE: dict = {"checked": 0.0, "behind": 0, "changes": [], "error": ""}
_IDENTITY = ["-c", "user.name=Zizi", "-c", "user.email=zizi@localhost"]


class UpdateError(Exception):
    """The update was not applied; the message is safe to show the parent."""


def _git(*args: str, cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *_IDENTITY, *args], cwd=cwd or REPO, capture_output=True, text=True, timeout=timeout)


def source() -> str:
    """The repository updates come from, or "" when this Zizi was not installed from one."""
    return _git("remote", "get-url", "origin").stdout.strip()


def check() -> dict:
    """Fetch the newest Zizi and count what is new; STATE is updated and returned."""
    STATE.update(checked=time.time(), error="")
    if not source():
        STATE.update(behind=0, changes=[], error="no-source")
        return dict(STATE)
    try:
        fetched = _git("fetch", "--quiet", "origin", BRANCH, timeout=FETCH_SECONDS)
    except subprocess.TimeoutExpired:
        fetched = None
    if fetched is None or fetched.returncode != 0:
        STATE.update(error="offline")
        return dict(STATE)
    log = _git("log", "--format=%s", f"HEAD..origin/{BRANCH}").stdout.strip().splitlines()
    STATE.update(behind=len(log), changes=log[:10])
    return dict(STATE)


def _python() -> str:
    venv = REPO / ".venv" / "bin" / "python"
    return str(venv if venv.exists() else sys.executable)


def _tail(proc: subprocess.CompletedProcess, lines: int = 6) -> str:
    return "\n".join((proc.stderr or proc.stdout).strip().splitlines()[-lines:])


def apply() -> str:
    """Merge, install and test in a worktree, then move Zizi to the result. The caller
    restarts Zizi afterwards. Raises UpdateError and leaves Zizi unchanged on any failure."""
    if not source():
        raise UpdateError("Táto Zizi nebola nainštalovaná z GitHubu, aktualizácie sa jej netýkajú.")
    if _git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise UpdateError("V priečinku Zizi sú neuložené úpravy; najprv ich dokončite (vlastný Claude) alebo odložte.")
    if check()["error"]:
        raise UpdateError("Novú verziu sa nepodarilo stiahnuť (bez internetu?). Skúste to neskôr.")
    if not STATE["behind"]:
        raise UpdateError("Zizi je aktuálna.")
    start = _git("rev-parse", "HEAD").stdout.strip()
    work = Path(tempfile.mkdtemp(prefix="zizi-update-"))
    try:
        added = _git("worktree", "add", "--detach", str(work / "zizi"), start)
        if added.returncode != 0:
            raise UpdateError(f"Aktualizáciu sa nepodarilo pripraviť:\n{_tail(added)}")
        tree = work / "zizi"
        merged = _git("merge", "--no-edit", "-m", "Aktualizácia Zizi", f"origin/{BRANCH}", cwd=tree)
        if merged.returncode != 0:
            _git("merge", "--abort", cwd=tree)
            raise UpdateError("Nová verzia koliduje s vašimi vlastnými úpravami. Požiadajte vlastného Clauda, "
                              "nech ich zlúči s aktualizáciou.")
        uv = TOOLS / "uv" / "uv"
        if uv.exists():
            installed = subprocess.run([str(uv), "pip", "install", "--quiet", "--python", _python(),
                                        "-r", str(tree / "requirements.txt")],
                                       capture_output=True, text=True, timeout=INSTALL_SECONDS)
            if installed.returncode != 0:
                raise UpdateError(f"Knižnice novej verzie sa nepodarilo nainštalovať:\n{_tail(installed)}")
        tests = subprocess.run([_python(), "-m", "unittest", "discover", "-s", "tests"], cwd=tree,
                               capture_output=True, text=True, timeout=TEST_SECONDS)
        if tests.returncode != 0:
            raise UpdateError(f"Testy novej verzie neprešli, Zizi ostáva, ako bola:\n{_tail(tests)}")
        result = _git("rev-parse", "HEAD", cwd=tree).stdout.strip()
        if _git("rev-parse", "HEAD").stdout.strip() != start:
            raise UpdateError("Medzitým sa Zizi zmenila; skúste aktualizáciu znova.")
        moved = _git("merge", "--ff-only", result)
        if moved.returncode != 0:
            raise UpdateError(f"Aktualizáciu sa nepodarilo použiť:\n{_tail(moved)}")
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("Aktualizácia trvala príliš dlho; Zizi ostáva, ako bola.") from exc
    finally:
        _git("worktree", "remove", "--force", str(work / "zizi"))
        shutil.rmtree(work, ignore_errors=True)
    # Hermes' persona and settings from the new version (deploy/configure_hermes.py is idempotent).
    subprocess.run([_python(), str(REPO / "deploy" / "configure_hermes.py")], cwd=REPO,
                   capture_output=True, text=True, timeout=120)
    count = STATE["behind"]
    STATE.update(behind=0, changes=[])
    return f"Zizi je aktualizovaná ({count} zmien). Reštartuje sa."
