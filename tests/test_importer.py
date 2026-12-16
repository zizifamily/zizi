"""Behaviour contracts for import packages, on a synthetic family and an in-memory DB."""

import copy
import os
import sqlite3
import tempfile
import unittest

from zizi_core import ZiziError, add_member, connect, find, link_identity, resolve
from zizi_core.db import _MIGRATIONS, snapshot
from zizi_core.importer import apply, decide, validate

PROV = {"source": "test-kb §1", "verification": "USER_PROVIDED_UNVERIFIED", "updated_at": "2026-10-23"}

PACKAGE = {
    "package": "test-kb-v1",
    "family_members": [
        {"id": "M1", "name": "Otec", "role": "parent", "display_name": "Tato", "relation": "otec",
         "scope": "shared", **PROV},
        {"id": "M2", "name": "Dieta", "role": "child", "display_name": "Dietatko", "relation": "dcéra",
         "scope": "shared", **PROV},
    ],
    "family_facts": [{"id": "F1", "text": "Rodina býva pri lese.", "scope": "shared", **PROV}],
    "family_preferences": [
        {"id": "P1", "member": "Otec", "topic": "odpovede", "value": "stručne", "scope": "private",
         "owner": "Otec", **PROV},
    ],
    "family_interests": [
        {"id": "I1", "member": "Dieta", "interest": "kreslenie", "category": "personal", "scope": "private",
         "owner": "Dieta", **PROV},
    ],
    "household_assets": [
        {"id": "A1", "name": "Termostat", "category": "kúrenie", "allowed_operations": [], "scope": "shared", **PROV},
    ],
    "import_review": [
        {"id": "R1", "target": "family_profiles", "reason": "profesijné",
         "record": {"member": "Otec", "attribute": "povolanie", "value": "pekár", "scope": "shared", **PROV}},
        {"id": "R2", "target": "family_events", "reason": "treba potvrdiť dátum",
         "record": {"title": "Výročie", "date": "2026-08-19", "scope": "shared", **PROV}},
    ],
}


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        link_identity(self.db, add_member(self.db, "Otec", "parent"), "cli", "otec")
        self.otec = resolve(self.db, "cli", "otec")

    def scalar(self, sql, *params):
        return self.db.execute(sql, params).fetchone()[0]

    def test_records_about_the_approver_become_owner_confirmed_the_rest_stay_unverified(self):
        apply(self.db, PACKAGE, self.otec)
        self.assertEqual(self.scalar("SELECT verification FROM members WHERE name = 'Otec'"), "OWNER_CONFIRMED")
        self.assertEqual(self.scalar("SELECT verification FROM family_preferences WHERE topic = 'odpovede'"),
                         "OWNER_CONFIRMED")
        self.assertEqual(self.scalar("SELECT verification FROM members WHERE name = 'Dieta'"),
                         "USER_PROVIDED_UNVERIFIED")
        self.assertEqual(self.scalar("SELECT verification FROM family_interests"), "USER_PROVIDED_UNVERIFIED")
        self.assertEqual(self.scalar("SELECT source FROM household_assets"), "test-kb §1")

    def test_imported_fact_is_recalled_through_family_memory(self):
        apply(self.db, PACKAGE, self.otec)
        self.assertEqual([f.text for f in find(self.db, self.otec, "kde byva rodina")], ["Rodina býva pri lese."])

    def test_review_items_wait_unless_approved(self):
        apply(self.db, PACKAGE, self.otec, approve={"R2"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM family_profiles"), 0)
        self.assertEqual(self.scalar("SELECT status FROM import_review WHERE record_ref = 'R1'"), "pending")
        self.assertEqual(self.scalar("SELECT title FROM family_events"), "Výročie")
        self.assertEqual(self.scalar("SELECT status FROM import_review WHERE record_ref = 'R2'"), "approved")

    def test_pending_items_can_be_decided_after_import(self):
        apply(self.db, PACKAGE, self.otec)
        decide(self.db, "test-kb-v1", self.otec, approve={"R1"}, reject={"R2"})
        self.assertEqual(self.scalar("SELECT value FROM family_profiles"), "pekár")
        self.assertEqual(self.scalar("SELECT verification FROM family_profiles"), "OWNER_CONFIRMED")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM family_events"), 0)
        with self.assertRaises(ZiziError):
            decide(self.db, "test-kb-v1", self.otec, approve={"R1"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM family_profiles"), 1)

    def test_rejected_record_is_not_imported(self):
        apply(self.db, PACKAGE, self.otec, reject={"A1", "R1"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM household_assets"), 0)
        self.assertEqual(self.scalar("SELECT status FROM import_review WHERE record_ref = 'R1'"), "rejected")

    def test_package_imports_only_once(self):
        apply(self.db, PACKAGE, self.otec)
        with self.assertRaises(ZiziError):
            apply(self.db, PACKAGE, self.otec)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM members"), 2)

    def test_only_a_reliably_identified_parent_may_approve(self):
        apply(self.db, {"package": "deti", "family_members": PACKAGE["family_members"]}, self.otec)
        dieta = self.scalar("SELECT id FROM members WHERE name = 'Dieta'")
        link_identity(self.db, dieta, "cli", "dieta")
        link_identity(self.db, self.otec.member_id, "voice", "otec", assurance="medium")
        for who in (resolve(self.db, "cli", "dieta"), resolve(self.db, "voice", "otec")):
            with self.assertRaises(ZiziError):
                apply(self.db, PACKAGE, who)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM facts"), 0)

    def test_invalid_package_is_refused_without_writing(self):
        bad = copy.deepcopy(PACKAGE)
        bad["family_facts"][0]["scope"] = "private"
        bad["household_assets"][0]["verification"] = "PUBLIC_VERIFIED"
        errors = validate(bad, self.db)
        self.assertTrue(any(e.startswith("F1:") for e in errors))
        self.assertTrue(any(e.startswith("A1:") and "URL" in e for e in errors))
        with self.assertRaises(ZiziError):
            apply(self.db, bad, self.otec)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM members"), 1)


class MigrationTest(unittest.TestCase):
    def v1_database(self):
        path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        db = sqlite3.connect(path, isolation_level=None)
        db.executescript(f"BEGIN; {_MIGRATIONS[0]}; PRAGMA user_version = 1; COMMIT;")
        db.execute("INSERT INTO members (name, role, created_at) VALUES ('Otec', 'parent', 'x')")
        db.execute("INSERT INTO facts (text, scope, author_id, created_at) VALUES ('Starý fakt.', 'shared', 1, 'x')")
        db.close()
        return path

    def test_existing_facts_survive_upgrade_as_unverified_conversation_facts(self):
        db = connect(self.v1_database())
        row = db.execute("SELECT text, source, verification, kind FROM facts").fetchone()
        self.assertEqual(tuple(row), ("Starý fakt.", "conversation", "USER_PROVIDED_UNVERIFIED", "permanent"))

    def test_snapshot_never_touches_the_file(self):
        path = self.v1_database()
        db = snapshot(path)
        db.execute("INSERT INTO facts (text, scope, author_id, created_at) VALUES ('Nový.', 'shared', 1, 'x')")
        file_db = sqlite3.connect(path)
        self.assertEqual(file_db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(file_db.execute("SELECT COUNT(*) FROM facts").fetchone()[0], 1)
