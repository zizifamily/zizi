"""The family's own Claude: Claude Code on this Mac, driven from claude.ai/code or the Claude app.

A parent installs Claude Code and signs in with their own Claude subscription once, on this
Mac (Remote Control works only with a claude.ai sign-in, never with tokens Zizi could hold).
With the switch on in Settings, the app keeps `claude remote-control` running in the Zizi
folder. Every session the parent opens works in a git worktree of its own, so Zizi itself
keeps running unchanged; a parent then applies a finished change in Settings (tests first,
then a merge and a restart) or sets it aside. The rules the sessions get are in
deploy/claude/settings.json and CLAUDE.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from zizi_core import settings
from zizi_core.paths import DATA

log = logging.getLogger("zizi_app.own_claude")

REPO = Path(__file__).resolve().parent.parent
CLAUDE = Path.home() / ".local" / "bin" / "claude"
RULES = REPO / "deploy" / "claude" / "settings.json"
ENABLED = "claude.enabled"
LOG = Path.home() / "Library" / "Logs" / "zizi-own-claude.log"
PID = DATA / "own-claude.pid"   # so a restarted app finds the Remote Control it left running
CHECK_SECONDS = 60
TEST_SECONDS = 600
_BRANCH_RE = re.compile(r"^\w[\w./-]{0,119}$")


def _run(args: list[str], cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd or REPO, capture_output=True, text=True, timeout=timeout)


def installed() -> bool:
    return CLAUDE.exists()


def signed_in() -> bool:
    """Signed in with a claude.ai account (the only kind Remote Control accepts)."""
    if not installed():
        return False
    try:
        found = json.loads(_run([str(CLAUDE), "auth", "status"], timeout=20).stdout or "{}")
    except (json.JSONDecodeError, subprocess.SubprocessError, OSError):
        return False
    return bool(found.get("loggedIn")) and found.get("authMethod") == "claude.ai"


class OwnClaude:
    """Keeps `claude remote-control` running while the switch is on."""

    def __init__(self, claude: Path = CLAUDE):
        self.claude = claude
        self.process: subprocess.Popen | None = None

    @property
    def running(self) -> bool:
        if self.process is not None:
            return self.process.poll() is None
        return _leftover() is not None

    def _pid(self) -> int | None:
        if self.process is not None and self.process.poll() is None:
            return self.process.pid
        return _leftover()

    def start(self, family: str) -> None:
        if self.running:   # also one left from before Zizi restarted: its sessions keep going
            return
        LOG.parent.mkdir(parents=True, exist_ok=True)
        out = open(LOG, "a")
        self.process = subprocess.Popen(
            [str(self.claude), "remote-control", "--name", f"Zizi {family}".strip(),
             "--remote-control-session-name-prefix", "zizi", "--spawn", "worktree",
             "--settings", str(RULES)],
            cwd=REPO, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        PID.write_text(str(self.process.pid))
        log.info("own Claude: remote control started (pid %s)", self.process.pid)

    def stop(self) -> None:
        pid = self._pid()
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGTERM)
                if self.process is not None:
                    self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
            log.info("own Claude: remote control stopped")
        self.process = None
        PID.unlink(missing_ok=True)


def _leftover() -> int | None:
    """The Remote Control process an earlier run of the app started, if it still runs."""
    try:
        pid = int(PID.read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    command = _run(["ps", "-o", "command=", "-p", str(pid)]).stdout
    return pid if "remote-control" in command else None


async def keep_running(conn_factory, family: str, own: OwnClaude | None = None) -> None:
    """The app's loop: start Remote Control when the switch is on and Claude is ready."""
    own = own or OwnClaude()
    while True:
        try:
            conn = conn_factory()
            try:
                wanted = settings.get(conn, ENABLED) == "1"
            finally:
                conn.close()
            ready = wanted and await asyncio.to_thread(signed_in)
            if ready and not own.running:
                own.start(family)
            elif not ready and own.running:
                own.stop()
        except Exception as exc:   # the loop must outlive any single failure
            log.warning("own Claude: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_SECONDS)


def _main_branch() -> str:
    return _run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() or "master"


def changes() -> list[dict]:
    """The changes Claude sessions made: each worktree's branch with commits Zizi's branch lacks."""
    main = _main_branch()
    listed = _run(["git", "worktree", "list", "--porcelain"]).stdout
    found = []
    for block in listed.strip().split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        path, branch = Path(fields.get("worktree", "")), fields.get("branch", "").removeprefix("refs/heads/")
        if not branch or path == REPO:
            continue
        log_lines = _run(["git", "log", "--format=%h %s", f"{main}..{branch}"]).stdout.strip().splitlines()
        dirty = bool(_run(["git", "status", "--porcelain"], cwd=path).stdout.strip()) if path.exists() else False
        found.append({"branch": branch, "path": str(path), "commits": log_lines, "unfinished": dirty})
    return found


def _worktree(branch: str) -> dict:
    if not _BRANCH_RE.match(branch):
        raise ValueError("Neplatná vetva.")
    for change in changes():
        if change["branch"] == branch:
            return change
    raise ValueError("Takú zmenu nepoznám.")


def apply(branch: str) -> str:
    """Test the change in its worktree, then merge it into Zizi's branch. Returns what happened;
    the caller restarts the app and Hermes afterwards."""
    change = _worktree(branch)
    if change["unfinished"]:
        raise ValueError("Claude na tejto zmene ešte pracuje (neuložené súbory). Nech ju najprv dokončí a uloží.")
    if not change["commits"]:
        raise ValueError("Táto zmena nemá nič nové.")
    if _run(["git", "status", "--porcelain", "--untracked-files=no"]).stdout.strip():
        raise ValueError("V hlavnom priečinku Zizi sú neuložené úpravy; zmenu teraz nepoužijem.")
    python = REPO / ".venv" / "bin" / "python"
    tests = _run([str(python if python.exists() else sys.executable), "-m", "unittest", "discover", "-s", "tests"],
                 cwd=Path(change["path"]), timeout=TEST_SECONDS)
    if tests.returncode != 0:
        tail = "\n".join((tests.stderr or tests.stdout).strip().splitlines()[-6:])
        raise ValueError(f"Testy neprešli, zmenu som nepoužila:\n{tail}")
    merged = _run(["git", "merge", "--no-ff", "-m", f"Zmena od vlastného Claude: {branch}", branch])
    if merged.returncode != 0:
        _run(["git", "merge", "--abort"])
        raise ValueError("Zmenu sa nepodarilo zlúčiť (koliduje s inou). Požiadaj Claude, nech ju prispôsobí.")
    return f"Použité: {len(change['commits'])} úprav z {branch}."


def set_aside(branch: str) -> str:
    """Keep the change under archive/ and remove its worktree; nothing is deleted."""
    change = _worktree(branch)
    if change["unfinished"]:   # unsaved work is kept in the archived branch too
        _run(["git", "add", "-A"], cwd=Path(change["path"]))
        _run(["git", "commit", "-m", "Nedokončené, odložené v Nastaveniach"], cwd=Path(change["path"]))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    archived = f"archive/{branch.replace('/', '-')}-{stamp}"
    _run(["git", "worktree", "remove", "--force", change["path"]])
    renamed = _run(["git", "branch", "-m", branch, archived])
    if renamed.returncode != 0:
        raise ValueError("Zmenu sa nepodarilo odložiť.")
    return f"Odložené ako {archived}."
