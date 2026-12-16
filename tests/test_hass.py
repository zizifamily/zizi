"""The thermostats through Home Assistant answer as zizi_tuya does."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import zizi_hass


class FakeHomeAssistant:
    def __init__(self):
        self.entity = {"state": "auto", "attributes": {"current_temperature": 19.0, "temperature": 21}}
        self.calls = []

    def __call__(self, path, data=None):
        if data is None:
            return self.entity
        self.calls.append((path.rsplit("/", 1)[-1], {k: v for k, v in data.items() if k != "entity_id"}))
        if "hvac_mode" in data:
            self.entity["state"] = data["hvac_mode"]
        if "temperature" in data:
            self.entity["attributes"]["temperature"] = data["temperature"]


class HassTest(unittest.TestCase):
    def setUp(self):
        path = Path(tempfile.mkdtemp()) / "thermostats.json"
        path.write_text(json.dumps({"Obyvacka": "climate.obyvacka"}))
        self.ha = FakeHomeAssistant()
        for target, value in (("THERMOSTATS", path), ("_call", self.ha)):
            self.enterContext(mock.patch.object(zizi_hass, target, value))
        self.enterContext(mock.patch("zizi_hass.thermostats", lambda: json.loads(path.read_text())))
        self.enterContext(mock.patch("zizi_hass.time.sleep", lambda s: None))

    def test_status_reads_program_and_manual(self):
        self.assertEqual(zizi_hass.status(), [{"name": "Obyvacka", "ok": True, "current": 19.0, "target": 21,
                                               "on": True, "mode": "program"}])

    def test_a_set_temperature_means_manual_and_back_to_program(self):
        state = zizi_hass.change("Obyvacka", target=22)
        self.assertEqual((state["mode"], state["target"]), ("manual", 22))
        self.assertEqual(self.ha.calls, [("set_hvac_mode", {"hvac_mode": "heat"}), ("set_temperature", {"temperature": 22})])
        self.assertEqual(zizi_hass.change("Obyvacka", mode="program")["mode"], "program")

    def test_switching_on_keeps_the_program_and_off_is_off(self):
        zizi_hass.change("Obyvacka", on=True)
        self.assertEqual(self.ha.calls[-1], ("set_hvac_mode", {"hvac_mode": "auto"}))
        self.assertFalse(zizi_hass.change("Obyvacka", on=False)["on"])
        self.assertEqual(zizi_hass.change("Kuchyna", target=20)["error"], "unknown thermostat")


class ReaddressTest(unittest.TestCase):
    """After a power cut the thermostats get new addresses; Home Assistant gets them back."""

    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.keys = folder / "devices.json"
        self.keys.write_text(json.dumps([{"id": "dev-obyvacka", "key": "k1"}, {"id": "dev-spalna", "key": "k2"}]))
        self.entries = [{"entry_id": "e1", "domain": "tuya_local", "title": "Obyvacka", "state": "setup_retry"},
                        {"entry_id": "e2", "domain": "tuya_local", "title": "Spalna", "state": "loaded"},
                        {"entry_id": "e3", "domain": "met", "title": "Domov", "state": "setup_retry"}]
        self.hosts = {"e1": "192.168.1.76", "e2": "192.168.1.64"}
        self.available = {"climate.spalna": True}
        self.calls = []
        self.enterContext(mock.patch.object(zizi_hass, "_call", self.call))
        self.enterContext(mock.patch("zizi_hass.thermostats",
                                     lambda: {"Obyvacka": "climate.obyvacka", "Spalna": "climate.spalna"}))

    def call(self, path, data=None, method=None):
        self.calls.append((method or ("POST" if data is not None else "GET"), path, data))
        if path == "/api/config/config_entries/entry":
            return self.entries
        if path.startswith("/api/states/"):
            ok = self.available.get(path.rsplit("/", 1)[-1], False)
            return {"state": "heat" if ok else "unavailable", "attributes": {}}
        if path == "/api/config/config_entries/options/flow":
            entry = data["handler"]
            return {"flow_id": "f-" + entry, "data_schema": [
                {"name": "local_key", "default": {"e1": "k1", "e2": "k2"}[entry]},
                {"name": "host", "default": self.hosts[entry]}, {"name": "protocol_version", "default": "3.4"}]}
        if path.startswith("/api/config/config_entries/options/flow/") and data is not None:
            return {"type": "create_entry"}

    def test_a_lost_thermostat_gets_its_new_address_and_reloads(self):
        moved = zizi_hass.readdress(scan=lambda: {"dev-obyvacka": "192.168.1.58", "dev-spalna": "192.168.1.64"},
                                    keys=self.keys)
        self.assertEqual(moved, ["Obyvacka"])
        self.assertIn(("POST", "/api/config/config_entries/options/flow/f-e1",
                       {"local_key": "k1", "host": "192.168.1.58", "protocol_version": "3.4"}), self.calls)
        self.assertIn(("POST", "/api/config/config_entries/entry/e1/reload", {}), self.calls)
        self.assertFalse(any("e2" in path or "e3" in path for _, path, _ in self.calls))

    def test_unavailable_while_loaded_counts_and_same_address_is_left_alone(self):
        self.entries[0]["state"] = "loaded"
        self.hosts["e1"] = "192.168.1.58"
        moved = zizi_hass.readdress(scan=lambda: {"dev-obyvacka": "192.168.1.58"}, keys=self.keys)
        self.assertEqual(moved, [])
        self.assertIn(("DELETE", "/api/config/config_entries/options/flow/f-e1", None), self.calls)

    def test_nothing_lost_means_no_scan(self):
        self.available["climate.obyvacka"] = True
        self.entries[0]["state"] = "loaded"
        self.assertEqual(zizi_hass.readdress(scan=lambda: self.fail("scanned"), keys=self.keys), [])


if __name__ == "__main__":
    unittest.main()
