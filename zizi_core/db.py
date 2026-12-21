"""SQLite storage for Zizi: schema, migrations, connections.

The database is the single source of truth for family data. Nothing here depends on
Hermes, so the agent framework can be replaced without touching stored facts.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from .paths import DATA

DEFAULT_DB_PATH = DATA / "zizi.db"

# Each entry migrates user_version N -> N+1. Append only; never edit a shipped step.
_MIGRATIONS = [
    """
    CREATE TABLE members (
        id           INTEGER PRIMARY KEY,
        name         TEXT NOT NULL UNIQUE,
        display_name TEXT,
        role         TEXT NOT NULL CHECK (role IN ('parent', 'child')),
        created_at   TEXT NOT NULL
    );

    -- How a channel-level identity maps to a member. Phone/app/CLI identities are
    -- 'high'; probabilistic ones (voice, face, shared home station) are 'medium'.
    CREATE TABLE identities (
        id          INTEGER PRIMARY KEY,
        member_id   INTEGER NOT NULL REFERENCES members(id),
        source      TEXT NOT NULL,
        external_id TEXT NOT NULL,
        assurance   TEXT NOT NULL CHECK (assurance IN ('high', 'medium')),
        created_at  TEXT NOT NULL,
        UNIQUE (source, external_id)
    );

    CREATE TABLE facts (
        id          INTEGER PRIMARY KEY,
        text        TEXT NOT NULL,
        scope       TEXT NOT NULL CHECK (scope IN ('shared', 'private')),
        owner_id    INTEGER REFERENCES members(id),   -- whose private fact; NULL when shared
        author_id   INTEGER NOT NULL REFERENCES members(id),
        created_at  TEXT NOT NULL,
        deleted_at  TEXT,
        deleted_by  INTEGER REFERENCES members(id),
        replaces_id INTEGER REFERENCES facts(id),
        CHECK ((scope = 'private') = (owner_id IS NOT NULL))
    );
    CREATE INDEX facts_live ON facts(deleted_at, scope, owner_id);

    CREATE VIRTUAL TABLE facts_fts USING fts5(
        text, content='facts', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    );
    CREATE TRIGGER facts_ai AFTER INSERT ON facts BEGIN
        INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text);
    END;
    CREATE TRIGGER facts_ad AFTER DELETE ON facts BEGIN
        INSERT INTO facts_fts(facts_fts, rowid, text) VALUES ('delete', old.id, old.text);
    END;

    CREATE TABLE audit_log (
        id        INTEGER PRIMARY KEY,
        ts        TEXT NOT NULL,
        member_id INTEGER REFERENCES members(id),
        action    TEXT NOT NULL,
        fact_id   INTEGER REFERENCES facts(id),
        detail    TEXT
    );
    """,
]

# Provenance and visibility carried by every structured record (family KB v0.2 §10):
# where it came from, whether its owner confirmed it, when it last changed, who sees it.
_VERIFICATION = "('USER_PROVIDED_UNVERIFIED', 'OWNER_CONFIRMED', 'PUBLIC_VERIFIED')"
_PROVENANCE = f"""
        source       TEXT NOT NULL,
        verification TEXT NOT NULL CHECK (verification IN {_VERIFICATION}),
        verified_at  TEXT,
        updated_at   TEXT NOT NULL,
        scope        TEXT NOT NULL CHECK (scope IN ('shared', 'private')),
        owner_id     INTEGER REFERENCES members(id),
        deleted_at   TEXT,
        CHECK ((scope = 'private') = (owner_id IS NOT NULL)),
        CHECK (verification = 'USER_PROVIDED_UNVERIFIED' OR verified_at IS NOT NULL),
        CHECK (verification != 'PUBLIC_VERIFIED' OR source LIKE 'http%')
"""

_MIGRATIONS.append(f"""
    ALTER TABLE members ADD COLUMN full_name TEXT;
    ALTER TABLE members ADD COLUMN relation TEXT;
    ALTER TABLE members ADD COLUMN source TEXT;
    ALTER TABLE members ADD COLUMN verification TEXT NOT NULL DEFAULT 'USER_PROVIDED_UNVERIFIED'
        CHECK (verification IN {_VERIFICATION});
    ALTER TABLE members ADD COLUMN verified_at TEXT;
    ALTER TABLE members ADD COLUMN updated_at TEXT;

    -- Facts are never edited in place (update = new row), so created_at is their update date.
    ALTER TABLE facts ADD COLUMN kind TEXT NOT NULL DEFAULT 'permanent'
        CHECK (kind IN ('permanent', 'temporary'));
    ALTER TABLE facts ADD COLUMN valid_until TEXT;
    ALTER TABLE facts ADD COLUMN source TEXT NOT NULL DEFAULT 'conversation';
    ALTER TABLE facts ADD COLUMN verification TEXT NOT NULL DEFAULT 'USER_PROVIDED_UNVERIFIED'
        CHECK (verification IN {_VERIFICATION});
    ALTER TABLE facts ADD COLUMN verified_at TEXT;

    CREATE TABLE family_profiles (
        id          INTEGER PRIMARY KEY,
        member_id   INTEGER NOT NULL REFERENCES members(id),
        attribute   TEXT NOT NULL,
        value       TEXT NOT NULL,
        kind        TEXT NOT NULL DEFAULT 'permanent' CHECK (kind IN ('permanent', 'temporary')),
        valid_until TEXT,{_PROVENANCE}
    );

    -- member_id NULL = applies to the whole family.
    CREATE TABLE family_preferences (
        id        INTEGER PRIMARY KEY,
        member_id INTEGER REFERENCES members(id),
        topic     TEXT NOT NULL,
        value     TEXT NOT NULL,{_PROVENANCE}
    );

    CREATE TABLE family_interests (
        id        INTEGER PRIMARY KEY,
        member_id INTEGER NOT NULL REFERENCES members(id),
        interest  TEXT NOT NULL,
        category  TEXT NOT NULL CHECK (category IN ('personal', 'professional')),{_PROVENANCE}
    );

    -- allowed_operations: JSON list of control operations Zizi may run; empty = read-only.
    CREATE TABLE household_assets (
        id                 INTEGER PRIMARY KEY,
        name               TEXT NOT NULL,
        category           TEXT NOT NULL,
        model              TEXT,
        room               TEXT,
        manual             TEXT,
        service_info       TEXT,
        allowed_operations TEXT NOT NULL DEFAULT '[]',
        notes              TEXT,{_PROVENANCE}
    );

    CREATE TABLE family_events (
        id         INTEGER PRIMARY KEY,
        title      TEXT NOT NULL,
        date       TEXT NOT NULL,
        recurrence TEXT CHECK (recurrence IS NULL OR recurrence = 'yearly'),
        notes      TEXT,{_PROVENANCE}
    );

    -- Imported data held back until someone with the right to decide approves it.
    CREATE TABLE import_review (
        id         INTEGER PRIMARY KEY,
        batch      TEXT NOT NULL,
        record_ref TEXT NOT NULL,
        target     TEXT NOT NULL,
        payload    TEXT NOT NULL,
        reason     TEXT NOT NULL,
        status     TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
        created_at TEXT NOT NULL,
        decided_by INTEGER REFERENCES members(id),
        decided_at TEXT,
        UNIQUE (batch, record_ref)
    );
""")

_MIGRATIONS.append("""
    -- An app device acts as identity ('app', public_id). Only hashes of the secrets are
    -- stored: a copied database cannot be used to log in.
    CREATE TABLE devices (
        id           INTEGER PRIMARY KEY,
        public_id    TEXT NOT NULL UNIQUE,
        member_id    INTEGER NOT NULL REFERENCES members(id),
        name         TEXT NOT NULL,
        token_hash   TEXT NOT NULL UNIQUE,
        created_at   TEXT NOT NULL,
        last_seen_at TEXT,
        revoked_at   TEXT
    );

    -- One-time codes a parent hands out to pair a new device.
    CREATE TABLE pairing_codes (
        id         INTEGER PRIMARY KEY,
        code_hash  TEXT NOT NULL,
        member_id  INTEGER NOT NULL REFERENCES members(id),
        assurance  TEXT NOT NULL CHECK (assurance IN ('high', 'medium')),
        created_by INTEGER NOT NULL REFERENCES members(id),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at    TEXT
    );
""")

_MIGRATIONS.append("""
    -- Age decides what a child may do (policy.py); NULL is treated as the youngest age.
    ALTER TABLE members ADD COLUMN birth_date TEXT;

    -- Household-wide settings, e.g. home.place / home.lat / home.lon for the weather.
    CREATE TABLE settings (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
""")

_MIGRATIONS.append("""
    -- Reference documents the family keeps offline (crisis handbooks, device manuals),
    -- split into short chunks so the relevant part fits the model's context.
    CREATE TABLE documents (
        id          INTEGER PRIMARY KEY,
        title       TEXT NOT NULL,
        source      TEXT NOT NULL,     -- publisher and date, shown when Zizi cites it
        file        TEXT NOT NULL UNIQUE,
        imported_at TEXT NOT NULL
    );
    CREATE TABLE document_chunks (
        id          INTEGER PRIMARY KEY,
        document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        page        INTEGER,
        heading     TEXT,
        text        TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE document_chunks_fts USING fts5(
        heading, text, content='document_chunks', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    );
    CREATE TRIGGER document_chunks_ai AFTER INSERT ON document_chunks BEGIN
        INSERT INTO document_chunks_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
    END;
    CREATE TRIGGER document_chunks_ad AFTER DELETE ON document_chunks BEGIN
        INSERT INTO document_chunks_fts(document_chunks_fts, rowid, heading, text)
        VALUES ('delete', old.id, old.heading, old.text);
    END;
""")

_MIGRATIONS.append("""
    -- A child's school timetable read from a photo; the newest live one is in force.
    -- data: {"periods": [{"number", "start", "end"}], "days": {"pondelok": ["MAT", ""], ...}}
    CREATE TABLE timetables (
        id         INTEGER PRIMARY KEY,
        member_id  INTEGER NOT NULL REFERENCES members(id),
        data       TEXT NOT NULL,
        image      TEXT,
        created_by INTEGER NOT NULL REFERENCES members(id),
        created_at TEXT NOT NULL,
        deleted_at TEXT
    );
""")

_MIGRATIONS.append("""
    -- A child's account at a school's EduPage: which student and class it is.
    CREATE TABLE school_links (
        id         INTEGER PRIMARY KEY,
        member_id  INTEGER NOT NULL REFERENCES members(id),
        school     TEXT NOT NULL,
        student_id TEXT NOT NULL,
        class_name TEXT,
        UNIQUE (school, student_id)
    );
    -- What the schools post: grades, homework, tests, messages. member_id NULL means it
    -- is for the parents or the whole school; then only parents see it.
    CREATE TABLE school_events (
        id        INTEGER PRIMARY KEY,
        school    TEXT NOT NULL,
        event_id  TEXT NOT NULL,
        member_id INTEGER REFERENCES members(id),
        kind      TEXT NOT NULL CHECK (kind IN ('grade', 'homework', 'test', 'event', 'message')),
        ts        TEXT NOT NULL,
        due       TEXT,
        author    TEXT,
        recipient TEXT,
        text      TEXT NOT NULL,
        UNIQUE (school, event_id)
    );
    CREATE INDEX school_events_member ON school_events(member_id, kind, ts);
""")

_MIGRATIONS.append("""
    -- Files attached to a school item (slides, notes, a flyer) and the text read from them.
    -- file and text are empty for formats Zizi cannot read yet (photos): the name is kept.
    CREATE TABLE school_attachments (
        id    INTEGER PRIMARY KEY,
        event INTEGER NOT NULL REFERENCES school_events(id),
        name  TEXT NOT NULL,
        file  TEXT NOT NULL,
        text  TEXT NOT NULL,
        UNIQUE (event, name)
    );
""")

_MIGRATIONS.append("""
    -- Heating programs run by Zizi (the thermostats' own week program cannot be set locally):
    -- at `at` (local HH:MM) on `days` the room's thermostat is set to `target`. last_due is
    -- the local time of the last point already applied, so a point missed while the Mac was
    -- off is applied once when it is back.
    CREATE TABLE heating_schedules (
        id          INTEGER PRIMARY KEY,
        room        TEXT NOT NULL,
        at          TEXT NOT NULL,
        days        TEXT NOT NULL CHECK (days IN ('all', 'workdays', 'weekend')),
        target      INTEGER NOT NULL,
        created_by  INTEGER REFERENCES members(id),
        created_at  TEXT NOT NULL,
        deleted_at  TEXT,
        last_due    TEXT,
        last_result TEXT
    );
""")

_MIGRATIONS.append("""
    -- The app's conversations as the family sees them, so history follows a person from
    -- one device to another. Kept by the app (heating answers never reach Hermes); a chat
    -- someone removes is only hidden.
    CREATE TABLE app_chats (
        session_id TEXT PRIMARY KEY,
        member_id  INTEGER NOT NULL REFERENCES members(id),
        device_id  TEXT NOT NULL,
        title      TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        hidden_at  TEXT
    );
    CREATE INDEX app_chats_member ON app_chats(member_id, updated_at);
    CREATE TABLE app_messages (
        id         INTEGER PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES app_chats(session_id),
        role       TEXT NOT NULL CHECK (role IN ('me', 'zizi')),
        text       TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX app_messages_session ON app_messages(session_id, id);
""")

_MIGRATIONS.append("""
    -- The family calendar: plans, holidays, celebrations. Dates are local (YYYY-MM-DD),
    -- end_date is inclusive, times are optional (HH:MM). members holds member ids as
    -- ",1,3," (empty for the whole family). Birthdays come from members.birth_date.
    CREATE TABLE calendar_events (
        id         INTEGER PRIMARY KEY,
        title      TEXT NOT NULL,
        kind       TEXT NOT NULL CHECK (kind IN ('activity', 'vacation', 'celebration', 'school', 'other')),
        start_date TEXT NOT NULL,
        end_date   TEXT,
        start_time TEXT,
        end_time   TEXT,
        recurrence TEXT CHECK (recurrence IS NULL OR recurrence IN ('weekly', 'yearly')),
        until      TEXT,
        members    TEXT NOT NULL DEFAULT '',
        place      TEXT NOT NULL DEFAULT '',
        notes      TEXT NOT NULL DEFAULT '',
        created_by INTEGER REFERENCES members(id),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    );
    CREATE INDEX calendar_events_start ON calendar_events(start_date);
""")

_MIGRATIONS.append("""
    -- The house guide: where things are and what to do (the water main, the fuse box, the
    -- medicines), with photos. Parents write it; visibility 'parents' hides an item from
    -- the children. guide_key ties an item to a step of the "Prejdime dom" walk-through.
    CREATE TABLE home_items (
        id         INTEGER PRIMARY KEY,
        title      TEXT NOT NULL,
        category   TEXT NOT NULL,
        location   TEXT NOT NULL DEFAULT '',
        steps      TEXT NOT NULL DEFAULT '',
        notes      TEXT NOT NULL DEFAULT '',
        visibility TEXT NOT NULL DEFAULT 'family' CHECK (visibility IN ('family', 'parents')),
        check_date TEXT,
        guide_key  TEXT,
        created_by INTEGER REFERENCES members(id),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    );
    CREATE TABLE home_photos (
        id         INTEGER PRIMARY KEY,
        item_id    INTEGER NOT NULL REFERENCES home_items(id),
        file       TEXT NOT NULL,
        caption    TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        deleted_at TEXT
    );
    CREATE INDEX home_photos_item ON home_photos(item_id);
""")

_MIGRATIONS.append("""
    -- Notifications Zizi sends on her own (web push to the app on a phone): where each
    -- device asked to receive them, what was sent to whom (shown in full when tapped), and
    -- which daily rule already ran on which day.
    CREATE TABLE push_subscriptions (
        id         INTEGER PRIMARY KEY,
        device_id  TEXT NOT NULL,
        member_id  INTEGER NOT NULL REFERENCES members(id),
        endpoint   TEXT NOT NULL UNIQUE,
        p256dh     TEXT NOT NULL,
        auth       TEXT NOT NULL,
        created_at TEXT NOT NULL,
        removed_at TEXT
    );
    CREATE TABLE notices (
        id         INTEGER PRIMARY KEY,
        member_id  INTEGER NOT NULL REFERENCES members(id),
        kind       TEXT NOT NULL,
        title      TEXT NOT NULL,
        body       TEXT NOT NULL,
        created_at TEXT NOT NULL,
        delivered  INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE notify_runs (
        rule TEXT NOT NULL,
        day  TEXT NOT NULL,
        PRIMARY KEY (rule, day)
    );
""")

_MIGRATIONS.append("""
    -- Reference documents come in kinds: the crisis handbooks, and health sources (first aid,
    -- medicine leaflets, common illnesses) searched only for health questions.
    ALTER TABLE documents ADD COLUMN category TEXT NOT NULL DEFAULT 'preparedness';
""")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_MIGRATIONS.append("""
    -- Calendar entries Zizi imports (school holidays and public holidays of the family's
    -- country and region): source names where one came from ("holidays:<id>"), so the
    -- monthly update changes or removes its own entries and never touches the family's.
    ALTER TABLE calendar_events ADD COLUMN source TEXT;
    CREATE INDEX calendar_events_source ON calendar_events(source);
""")

_MIGRATIONS.append("""
    -- Each member's contacts, entered by a parent in Settings: mobile numbers, e-mails, the
    -- school a child goes to and where a parent works (label = name, value = number/address).
    -- A removed contact is only archived.
    CREATE TABLE member_contacts (
        id          INTEGER PRIMARY KEY,
        member_id   INTEGER NOT NULL REFERENCES members(id),
        kind        TEXT NOT NULL CHECK (kind IN ('mobile', 'email', 'school', 'work', 'other')),
        label       TEXT,
        value       TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        archived_at TEXT
    );
    CREATE INDEX member_contacts_member ON member_contacts(member_id);
""")

_MIGRATIONS.append("""
    -- Speaker check on parents' phones (zizi_core/speaker.py). A parent's voice fingerprint:
    -- the mean of a few recordings' speaker embeddings (float32), never the recordings. Opt-in:
    -- no row, no check. Removing the member removes it.
    CREATE TABLE voiceprints (
        member_id   INTEGER PRIMARY KEY REFERENCES members(id) ON DELETE CASCADE,
        embedding   BLOB NOT NULL,
        samples     INTEGER NOT NULL,
        model       TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    -- Each decision on a voice turn, for tuning the threshold: the score, never the audio.
    CREATE TABLE speaker_checks (
        id          INTEGER PRIMARY KEY,
        member_id   INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
        device_id   TEXT,
        verdict     TEXT NOT NULL CHECK (verdict IN ('match', 'mismatch', 'unclear')),
        score       REAL,
        seconds     REAL,
        threshold   REAL NOT NULL,
        created_at  TEXT NOT NULL
    );
    CREATE INDEX speaker_checks_member ON speaker_checks(member_id, id);
    -- App conversations that run with child rights because the voice did not match the
    -- parent the device belongs to; every turn of such a conversation stays restricted.
    CREATE TABLE restricted_sessions (
        session_id  TEXT PRIMARY KEY,
        member_id   INTEGER REFERENCES members(id) ON DELETE CASCADE,
        reason      TEXT NOT NULL,
        created_at  TEXT NOT NULL
    );
""")

def connect(path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open (creating and migrating if needed) the Zizi database."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _wal(conn)
    _migrate(conn)
    return conn


def _wal(conn: sqlite3.Connection) -> None:
    """Switch a new database file to WAL; connections opened together race for it and the
    switch does not wait for the busy timeout, so the loser tries again (WAL then stays)."""
    for attempt in range(50):
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == 49:
                raise
            time.sleep(0.05)


def snapshot(path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """A migrated in-memory copy of the database; the file itself is opened read-only."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    if Path(path).exists():
        source = sqlite3.connect(f"{Path(path).as_uri()}?mode=ro", uri=True)
        source.backup(conn)
        source.close()
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= len(_MIGRATIONS):
        return
    # The app opens several connections at start; the first to take the write lock migrates,
    # the others wait for it and then find nothing left to do. A step that fails must not leave
    # its transaction open: that held the database locked for the whole app (2026-12-06).
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for step, script in enumerate(_MIGRATIONS[version:], start=version + 1):
            for statement in _statements(script):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {step}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _statements(script: str) -> list[str]:
    """The statements of a migration script, for running them inside one open transaction."""
    out, current = [], ""
    for line in script.splitlines(keepends=True):
        current += line
        if sqlite3.complete_statement(current):
            if current.strip().strip(";").strip():
                out.append(current)
            current = ""
    if current.strip():
        out.append(current)
    return out
