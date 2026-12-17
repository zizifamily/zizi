"""Connecting Home Assistant from Settings: thermostats found by themselves, rooms named by a parent."""

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import zizi_hass

STATES = [
    {"entity_id": "climate.obyvacka", "state": "heat", "attributes": {"friendly_name": "Obývačka", "current_temperature": 21.5}},
    {"entity_id": "climate.detska", "state": "off", "attributes": {"friendly_name": "Detská"}},
    {"entity_id": "light.kuchyna", "state": "on", "attributes": {"friendly_name": "Kuchyňa"}},
]


class ConnectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name) / "homeassistant"
        self.saved = {}
        self.patches = [
            mock.patch.object(zizi_hass, "FOLDER", folder),
            mock.patch.object(zizi_hass, "THERMOSTATS", folder / "thermostats.json"),
            mock.patch.object(zizi_hass, "CONNECTION", folder / "connection.json"),
            mock.patch.object(zizi_hass.credentials, "put", self.saved.update),
            mock.patch.object(zizi_hass.credentials, "get", lambda key, *a: self.saved.get(key)),
        ]
        for p in self.patches:
            p.start()
        self.calls = []

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def fake(self, path, data=None, method=None, base=None, token=None):
        self.calls.append((base, path, token))
        if token != "good":
            raise urllib.error.HTTPError(base + path, 401, "Unauthorized", {}, io.BytesIO())
        return STATES

    def test_only_thermostats_are_offered(self):
        with mock.patch.object(zizi_hass, "_call", self.fake):
            found = zizi_hass.discover("homeassistant.local:8123/", "good")
        self.assertEqual([t["entity"] for t in found], ["climate.detska", "climate.obyvacka"])
        self.assertEqual(self.calls[0][0], "http://homeassistant.local:8123")

    def test_a_wrong_token_says_where_to_make_one(self):
        with mock.patch.object(zizi_hass, "_call", self.fake), self.assertRaisesRegex(zizi_hass.HassError, "token"):
            zizi_hass.discover("http://ha:8123", "bad")

    def test_saved_rooms_drive_the_heating(self):
        with mock.patch.object(zizi_hass, "_call", self.fake):
            zizi_hass.connect("http://ha:8123", "good", {"obývačka ": "climate.obyvacka"})
        self.assertEqual(self.saved, {zizi_hass.TOKEN: "good"})
        self.assertEqual(json.loads(zizi_hass.THERMOSTATS.read_text()), {"obývačka": "climate.obyvacka"})
        self.assertEqual(zizi_hass.url(zizi_hass.CONNECTION), "http://ha:8123")
        with mock.patch.object(zizi_hass, "_call", self.fake):
            zizi_hass.connect("http://ha:8123", None, {})          # no rooms: heating not through HA any more
        self.assertFalse(zizi_hass.THERMOSTATS.exists())
        self.assertTrue(zizi_hass.THERMOSTATS.with_suffix(".json.off").exists())   # kept aside, not deleted

    def test_unknown_entities_are_refused(self):
        with mock.patch.object(zizi_hass, "_call", self.fake), self.assertRaises(zizi_hass.HassError):
            zizi_hass.connect("http://ha:8123", "good", {"Garáž": "climate.garaz"})
        self.assertFalse(zizi_hass.THERMOSTATS.exists())


if __name__ == "__main__":
    unittest.main()
