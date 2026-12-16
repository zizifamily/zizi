"""Behaviour contracts for family memory, on a synthetic family and an in-memory DB."""

import os
import tempfile
import unittest

from zizi_core import (
    ZiziError, add_member, connect, find, forget, link_identity, remember, resolve, unique_match, update)


class FamilyMemoryTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        mama = add_member(self.db, "Mama", "parent")
        dieta = add_member(self.db, "Dieta", "child")
        surodenec = add_member(self.db, "Surodenec", "child")
        link_identity(self.db, mama, "whatsapp", "+421900000001")
        link_identity(self.db, dieta, "whatsapp", "+421900000002")
        link_identity(self.db, surodenec, "whatsapp", "+421900000003")
        link_identity(self.db, dieta, "voice", "speaker-2", assurance="medium")
        self.mama = resolve(self.db, "whatsapp", "+421900000001")
        self.dieta = resolve(self.db, "whatsapp", "+421900000002")
        self.surodenec = resolve(self.db, "whatsapp", "+421900000003")
        self.dieta_hlasom = resolve(self.db, "voice", "speaker-2")

    def texts(self, who, query=""):
        return [f.text for f in find(self.db, who, query)]

    def test_unknown_identity_resolves_to_nothing(self):
        self.assertIsNone(resolve(self.db, "whatsapp", "+421999999999"))
        self.assertIsNone(resolve(self.db, "whatsapp", None))

    def test_remembered_fact_is_found_by_inflected_query_without_diacritics(self):
        remember(self.db, self.mama, "Obľúbená farba rodiny je oranžová.")
        self.assertEqual(self.texts(self.dieta, "aku farbu mame radi?"), ["Obľúbená farba rodiny je oranžová."])

    def test_fact_survives_reconnect(self):
        path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        db = connect(path)
        member = add_member(db, "Otec", "parent")
        link_identity(db, member, "cli", "local")
        who = resolve(db, "cli", "local")
        remember(db, who, "Kľúč od pivnice visí v predsieni.")
        db.close()
        db = connect(path)
        self.assertEqual([f.text for f in find(db, resolve(db, "cli", "local"), "kde je kluc")],
                         ["Kľúč od pivnice visí v predsieni."])

    def test_update_replaces_text_and_keeps_history(self):
        old, _ = remember(self.db, self.mama, "Tréning je v utorok.")
        new = update(self.db, self.mama, old.id, "Tréning je v stredu.")
        self.assertNotEqual(new.id, old.id)
        self.assertEqual(self.texts(self.mama, "trening"), ["Tréning je v stredu."])
        history = self.db.execute("SELECT text FROM facts WHERE id = ?", (old.id,)).fetchone()["text"]
        self.assertEqual(history, "Tréning je v utorok.")

    def test_forget_hides_fact(self):
        fact, _ = remember(self.db, self.mama, "Heslo na wifi je v šuplíku.")
        forget(self.db, self.mama, fact.id)
        self.assertEqual(self.texts(self.mama, "wifi"), [])
        with self.assertRaises(ZiziError):
            forget(self.db, self.mama, fact.id)

    def test_child_private_fact_visible_to_child_and_parent_not_sibling(self):
        remember(self.db, self.dieta, "Mám rád dinosaury.", scope="private")
        self.assertEqual(self.texts(self.dieta, "dinosaury"), ["Mám rád dinosaury."])
        self.assertEqual(self.texts(self.mama, "dinosaury"), ["Mám rád dinosaury."])
        self.assertEqual(self.texts(self.surodenec, "dinosaury"), [])

    def test_parent_private_fact_hidden_from_children(self):
        remember(self.db, self.mama, "Darček k narodeninám je skrytý v garáži.", scope="private")
        self.assertEqual(self.texts(self.dieta, "darcek"), [])

    def test_medium_assurance_sees_only_shared(self):
        remember(self.db, self.dieta, "Moje tajomstvo je modrý kameň.", scope="private")
        remember(self.db, self.mama, "Večera je o šiestej.")
        self.assertEqual(self.texts(self.dieta_hlasom), ["Večera je o šiestej."])

    def test_medium_assurance_cannot_change_facts(self):
        fact, _ = remember(self.db, self.dieta, "Bicykel je v garáži.")
        with self.assertRaises(ZiziError):
            forget(self.db, self.dieta_hlasom, fact.id)

    def test_child_cannot_change_others_shared_fact_but_parent_can(self):
        fact, _ = remember(self.db, self.surodenec, "Pes sa volá Bobík.")
        with self.assertRaises(ZiziError):
            update(self.db, self.dieta, fact.id, "Pes sa volá Rex.")
        update(self.db, self.mama, fact.id, "Pes sa volá Bobo.")

    def test_child_cannot_touch_hidden_fact_even_by_id(self):
        fact, _ = remember(self.db, self.mama, "Prekvapenie: výlet do Tatier.", scope="private")
        with self.assertRaises(ZiziError):
            forget(self.db, self.dieta, fact.id)

    def test_remember_reports_similar_existing_facts(self):
        remember(self.db, self.mama, "Babka má narodeniny 3. mája.")
        _, similar = remember(self.db, self.mama, "Babka má narodeniny 5. mája.")
        self.assertEqual([f.text for f in similar], ["Babka má narodeniny 3. mája."])

    def test_unique_match_needs_a_word_owned_by_one_fact(self):
        remember(self.db, self.mama, "Testovacie heslo je MODRÝ DELFÍN.")
        pes, _ = remember(self.db, self.mama, "Testovací pes sa volá Bimbo.")
        self.assertEqual(unique_match(self.db, self.mama, "testovacom psovi Bimbo").id, pes.id)
        self.assertIsNone(unique_match(self.db, self.mama, "ten testovací"))
        self.assertIsNone(unique_match(self.db, self.mama, "Bimbo a delfín"))

    def test_unique_match_ignores_facts_the_speaker_cannot_see(self):
        remember(self.db, self.mama, "Darček Lego je v garáži.", scope="private")
        self.assertIsNone(unique_match(self.db, self.dieta, "darček Lego"))

    def test_every_operation_is_audited(self):
        fact, _ = remember(self.db, self.mama, "Smeti sa vynášajú v piatok.")
        fact = update(self.db, self.mama, fact.id, "Smeti sa vynášajú v štvrtok.")
        forget(self.db, self.mama, fact.id)
        actions = [r["action"] for r in self.db.execute("SELECT action FROM audit_log ORDER BY id")]
        self.assertEqual(actions, ["remember", "update", "forget"])

    def test_empty_and_oversized_text_rejected(self):
        with self.assertRaises(ZiziError):
            remember(self.db, self.mama, "   ")
        with self.assertRaises(ZiziError):
            remember(self.db, self.mama, "x" * 501)


if __name__ == "__main__":
    unittest.main()
