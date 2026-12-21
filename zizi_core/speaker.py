"""Speaker check on parents' phones: is the voice on this turn the parent the device belongs to?

A device is paired with one member, so a child talking into a parent's phone would otherwise
get the parent's rights. A parent who opts in records a few sentences in Settings; their mean
speaker embedding (the fingerprint) is kept here, never the recordings. On each voice turn from
that parent's device the app compares the utterance with the fingerprint: if it does not match,
or the recording is too short to tell, the turn runs with child rights (stand_in), in a
conversation of its own that stays restricted (restricted_sessions), never with more.

Stdlib only: the Hermes plugin uses stand_in and effective. The embedding model itself is in
zizi_app/speaker_model.py.
"""

from __future__ import annotations

import math
import sqlite3
from array import array
from datetime import date

from . import policy, settings
from .db import now
from .identity import Identity

# Cosine similarity of an utterance to the fingerprint (WeSpeaker ResNet34). Same speaker on
# test sentences scored 0.69–0.90, different speakers at most 0.29; real phone microphones
# score a parent lower than clean audio, so the line sits nearer the strangers: a parent is
# rarely taken for a child, and a child (another voice, often an octave higher) scores far
# below it. Parents can change it (setting voice.speaker_threshold) after a look at the log.
THRESHOLD = 0.40
THRESHOLD_SETTING = "voice.speaker_threshold"
# Below this much speech a score says little ("Áno."): such a turn counts as unclear.
MIN_SECONDS = 0.7
MIN_SECONDS_SETTING = "voice.speaker_min_seconds"

# Enrollment: a few sentences, each long enough, all clearly one voice.
SENTENCES = 5
MIN_SAMPLES = 3
ENROLL_MIN_SECONDS = 1.5
ENROLL_AGREEMENT = 0.5   # each recording against the mean of the others
KEEP_CHECKS = 2000

MATCH, MISMATCH, UNCLEAR = "match", "mismatch", "unclear"
STAND_IN_NAME = "neoverený hlas"


class EnrollError(ValueError):
    """The fingerprint cannot be made; code names the reason for the app's texts."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def unpack(blob: bytes) -> list[float]:
    values = array("f")
    values.frombytes(blob)
    return values.tolist()


def unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    na, nb = math.sqrt(sum(v * v for v in a)), math.sqrt(sum(v * v for v in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def mean(vectors: list[list[float]]) -> list[float]:
    return unit([sum(column) / len(vectors) for column in zip(*vectors)])


def can_enroll(who: Identity | None) -> bool:
    """Only a parent on their own device (not a shared room device) has a fingerprint."""
    return who is not None and who.role == "parent" and who.assurance == "high"


def save(conn: sqlite3.Connection, who: Identity, embeddings: list[list[float]], model: str) -> None:
    """The parent's fingerprint from their recordings' embeddings, replacing an older one."""
    if not can_enroll(who):
        raise PermissionError("Hlasový odtlačok si nahráva len rodič na svojom zariadení.")
    if len(embeddings) < MIN_SAMPLES:
        raise EnrollError("few")
    for i, one in enumerate(embeddings):
        others = mean([e for j, e in enumerate(embeddings) if j != i])
        if cosine(one, others) < ENROLL_AGREEMENT:
            raise EnrollError("inconsistent")
    stamp = now()
    conn.execute(
        "INSERT INTO voiceprints (member_id, embedding, samples, model, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (member_id) DO UPDATE SET embedding = excluded.embedding, "
        "samples = excluded.samples, model = excluded.model, updated_at = excluded.updated_at",
        (who.member_id, pack(mean(embeddings)), len(embeddings), model, stamp, stamp))


def delete(conn: sqlite3.Connection, member_id: int) -> bool:
    found = conn.execute("DELETE FROM voiceprints WHERE member_id = ?", (member_id,)).rowcount
    conn.execute("DELETE FROM speaker_checks WHERE member_id = ?", (member_id,))
    return bool(found)


def fingerprint(conn: sqlite3.Connection, member_id: int, model: str) -> list[float] | None:
    """The member's fingerprint, if made with this model (another model's would not compare)."""
    row = conn.execute("SELECT embedding FROM voiceprints WHERE member_id = ? AND model = ?",
                       (member_id, model)).fetchone()
    return unpack(row["embedding"]) if row else None


def enrolled(conn: sqlite3.Connection, member_id: int) -> dict | None:
    row = conn.execute("SELECT samples, model, created_at, updated_at FROM voiceprints WHERE member_id = ?",
                       (member_id,)).fetchone()
    return dict(row) if row else None


def threshold(conn: sqlite3.Connection) -> float:
    try:
        return float(settings.get(conn, THRESHOLD_SETTING, THRESHOLD))
    except (TypeError, ValueError):
        return THRESHOLD


def min_seconds(conn: sqlite3.Connection) -> float:
    try:
        return float(settings.get(conn, MIN_SECONDS_SETTING, MIN_SECONDS))
    except (TypeError, ValueError):
        return MIN_SECONDS


def decide(conn: sqlite3.Connection, score: float | None, seconds: float) -> str:
    if score is None or seconds < min_seconds(conn):
        return UNCLEAR
    return MATCH if score >= threshold(conn) else MISMATCH


def log(conn: sqlite3.Connection, member_id: int, device_id: str | None, verdict: str,
        score: float | None, seconds: float | None) -> None:
    """One decision, for tuning the threshold; the oldest go once there are many."""
    conn.execute("INSERT INTO speaker_checks (member_id, device_id, verdict, score, seconds, threshold, created_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (member_id, device_id, verdict, None if score is None else round(score, 4),
                  None if seconds is None else round(seconds, 2), threshold(conn), now()))
    conn.execute("DELETE FROM speaker_checks WHERE id <= (SELECT max(id) FROM speaker_checks) - ?", (KEEP_CHECKS,))


def recent(conn: sqlite3.Connection, member_id: int, limit: int = 5) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT verdict, score, seconds, created_at FROM speaker_checks WHERE member_id = ? "
        "ORDER BY id DESC LIMIT ?", (member_id, limit))]


def stand_in(conn: sqlite3.Connection, today: date) -> Identity:
    """Who a turn runs as when the voice is not the parent's: the family's most restricted
    child per policy (least web, then youngest; unknown age counts as youngest), on a shared
    footing (medium assurance: shared memory only, no changes), never anything more. A family
    without children gets the same with no age at all, which policy treats as youngest."""
    children = [Identity(r["id"], r["name"], "child", "high") for r in conn.execute(
        "SELECT id, COALESCE(display_name, name) AS name FROM members WHERE role = 'child' ORDER BY id")]

    def strictness(child: Identity) -> tuple[int, int]:
        years = policy.member_age(conn, child, today)
        return policy._RANK[policy.web_access(conn, child, today)], -1 if years is None else years

    strictest = min(children, key=strictness, default=None)
    return Identity(strictest.member_id if strictest else 0, STAND_IN_NAME, "child", "medium")


def restrict(conn: sqlite3.Connection, session_id: str, member_id: int, reason: str) -> None:
    conn.execute("INSERT OR IGNORE INTO restricted_sessions (session_id, member_id, reason, created_at) "
                 "VALUES (?, ?, ?, ?)", (session_id, member_id, reason, now()))


def restricted(conn: sqlite3.Connection, session_id: str | None) -> bool:
    return bool(session_id) and conn.execute(
        "SELECT 1 FROM restricted_sessions WHERE session_id = ?", (session_id,)).fetchone() is not None


def effective(conn: sqlite3.Connection, who: Identity | None, session_id: str | None, today: date) -> Identity | None:
    """*who*, or the child stand-in in a conversation the speaker check restricted."""
    if who is None or not restricted(conn, session_id):
        return who
    return stand_in(conn, today)


def lines(conn: sqlite3.Connection, session_id: str | None) -> list[str]:
    """The turn's note for the model in a restricted conversation."""
    if not restricted(conn, session_id):
        return []
    return ["Hlas sa nezhoduje s rodičom, ktorému patrí toto zariadenie, alebo bol príliš krátky: hovor ako "
            "s dieťaťom, nič rodičovské neprezrádzaj a nič nezapisuj. Ak je to rodič, nech to povie znova "
            "dlhšou vetou alebo napíše."]
