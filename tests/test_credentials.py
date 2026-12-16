"""Behaviour contracts for stored credentials."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

from zizi_core import credentials


class CredentialsTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "credentials.json"

    def test_stored_only_for_the_owner_and_deletable(self):
        credentials.put({"edupage.password": "tajne"}, self.path)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertTrue(credentials.is_set("edupage.password", self.path))
        credentials.put({"edupage.password": None}, self.path)
        self.assertIsNone(credentials.get("edupage.password", self.path))

    def test_unset_key_is_none_without_a_file(self):
        self.assertFalse(credentials.is_set("edupage.username", self.path))
