"""Behaviour contracts for app device pairing, on a synthetic family and an in-memory DB."""

import unittest

from zizi_core import ZiziError, add_member, connect, find, link_identity, remember, resolve
from zizi_core.devices import create_pairing_code, device_identity, pair_device, revoke_device


class DevicePairingTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        link_identity(self.db, add_member(self.db, "Otec", "parent"), "cli", "otec")
        link_identity(self.db, add_member(self.db, "Dieta", "child"), "cli", "dieta")
        self.otec, self.dieta = resolve(self.db, "cli", "otec"), resolve(self.db, "cli", "dieta")

    def test_paired_device_speaks_as_its_member(self):
        token, who = pair_device(self.db, create_pairing_code(self.db, self.otec, "Dieta"), "Bertkin iPhone")
        public_id, again = device_identity(self.db, token)
        self.assertEqual((who.name, who.role, who.assurance), ("Dieta", "child", "high"))
        self.assertEqual(again, who)
        self.assertEqual(resolve(self.db, "app", public_id), who)

    def test_code_works_once(self):
        code = create_pairing_code(self.db, self.otec, "Otec")
        pair_device(self.db, code, "MacBook")
        with self.assertRaises(ZiziError):
            pair_device(self.db, code, "cudzí telefón")

    def test_expired_code_is_refused(self):
        code = create_pairing_code(self.db, self.otec, "Otec")
        self.db.execute("UPDATE pairing_codes SET expires_at = '2000-01-01T00:00:00+00:00'")
        with self.assertRaises(ZiziError):
            pair_device(self.db, code, "MacBook")

    def test_only_a_reliably_identified_parent_creates_codes(self):
        link_identity(self.db, self.otec.member_id, "voice", "otec", assurance="medium")
        for who in (self.dieta, resolve(self.db, "voice", "otec")):
            with self.assertRaises(ZiziError):
                create_pairing_code(self.db, who, "Dieta")

    def test_room_device_sees_shared_facts_only(self):
        remember(self.db, self.dieta, "Moje tajné heslo do denníka je drak.", "private")
        remember(self.db, self.dieta, "Pes sa volá Bimbo.")
        token, who = pair_device(self.db, create_pairing_code(self.db, self.otec, "Dieta", "medium"), "izba")
        self.assertEqual([f.text for f in find(self.db, who)], ["Pes sa volá Bimbo."])

    def test_revoked_or_unknown_token_has_no_identity(self):
        token, _ = pair_device(self.db, create_pairing_code(self.db, self.otec, "Otec"), "MacBook")
        public_id, _ = device_identity(self.db, token)
        revoke_device(self.db, public_id)
        self.assertIsNone(device_identity(self.db, token))
        self.assertIsNone(resolve(self.db, "app", public_id))
        self.assertIsNone(device_identity(self.db, "uhádnutý-token"))

    def test_database_keeps_no_usable_secret(self):
        code = create_pairing_code(self.db, self.otec, "Otec")
        token, _ = pair_device(self.db, code, "MacBook")
        dump = "\n".join(self.db.iterdump())
        self.assertNotIn(token, dump)
        self.assertNotIn(f"'{code}'", dump)
