"""Behaviour contracts for the thermostats: everyone reads them, only a parent changes them,
only after confirming the exact change, and every answer about a change is the app's own."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zizi_core import add_member, connect, heating, link_identity, resolve

ROOMS = ("Obyvacka", "Hostovska izba", "Filipkov")


class FakeThermostats:
    """Stands in for ``python -m zizi_tuya``; records every change."""

    def __init__(self):
        self.state = {n: {"name": n, "ok": True, "current": 19.5, "target": 18, "on": True, "mode": "manual"} for n in ROOMS}
        self.changes = []

    def __call__(self, command, *args):
        if command == "status":
            return [dict(t) for t in self.state.values()]
        self.changes.append(args)
        name, t = args[0], self.state[args[0]]
        if "--target" in args:
            t.update(target=int(args[args.index("--target") + 1]), mode="manual")
        if "--off" in args:
            t["on"] = False
        return dict(t)


class HeatingTest(unittest.TestCase):
    def setUp(self):
        heating._PENDING.clear()
        heating._DONE.clear()
        heating._STATUS = None
        devices = Path(tempfile.mkdtemp()) / "devices.json"
        devices.write_text(json.dumps([{"name": f"{n} termostat"} for n in ROOMS]))
        hass = mock.patch.object(heating, "HASS_THERMOSTATS", Path(tempfile.mkdtemp()) / "none.json")
        hass.start()
        self.addCleanup(hass.stop)
        patcher = mock.patch.object(heating, "DEVICES", devices)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Never the family database: programs live in a throwaway one.
        programs = Path(tempfile.mkdtemp()) / "zizi.db"
        db_patcher = mock.patch.object(heating, "_db", lambda: connect(programs))
        db_patcher.start()
        self.addCleanup(db_patcher.stop)
        db = connect(":memory:")
        link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
        link_identity(db, add_member(db, "Dieta", "child"), "cli", "dieta")
        self.otec, self.dieta = resolve(db, "cli", "otec"), resolve(db, "cli", "dieta")
        self.fake = FakeThermostats()

    def say(self, who, text):
        return heating.handle(who, ("cli", who.name), text, run=self.fake)

    def test_anyone_gets_the_readings_of_the_asked_room(self):
        found = heating.lines(self.dieta, "aka je teplota v obyvacke", run=self.fake)
        self.assertIn("Obyvacka: v miestnosti 19,5 °C, nastavené 18 °C", found[0])
        self.assertNotIn("Filipkov", found[0])
        self.assertIn("Deti cez Zizi kúrenie nemenia", found[1])

    def test_heating_questions(self):
        names = list(ROOMS)
        self.assertTrue(heating.is_heating_question("kolko stupnov je u filipka", names))
        self.assertTrue(heating.is_heating_question("kuri sa doma?", names))
        self.assertFalse(heating.is_heating_question("aka bude zajtra teplota vonku", names))

    def test_parent_command_changes_nothing_until_confirmed(self):
        self.assertEqual(self.say(self.otec, "Nastav obývačku na 21 stupňov"),
                         "Mám zmeniť kúrenie – Obyvacka: z 18 °C na 21 °C? Odpíš áno alebo nie.")
        self.assertEqual(self.fake.changes, [])
        self.assertEqual(self.say(self.otec, "áno"),
                         "Hotovo. Termostat teraz hlási – Obyvacka: v miestnosti 19,5 °C, nastavené 21 °C.")
        self.assertEqual(self.fake.changes, [("Obyvacka", "--target", "21")])

    def test_raise_by_two_and_switch_off(self):
        self.assertIn("z 18 °C na 20 °C", self.say(self.otec, "zvýš kúrenie v hosťovskej o 2"))
        self.assertEqual(self.say(self.otec, "nie"), "Dobre, kúrenie som nemenila.")
        self.say(self.otec, "vypni kúrenie u Filipka")
        self.say(self.otec, "ok")
        self.assertEqual(self.fake.changes, [("Filipkov", "--off")])

    def test_a_typo_in_the_verb_is_still_a_command(self):
        self.assertIn("z 18 °C na 19 °C", self.say(self.otec, "nastacv teplotu v obyvacke na 19 stupnov"))

    def test_put_back_restores_what_the_last_change_replaced(self):
        self.say(self.otec, "nastav obyvacku na 21")
        self.say(self.otec, "áno")
        self.assertIn("Obyvacka: z 21 °C na 18 °C", self.say(self.otec, "vráť na pôvodnú hodnotu"))
        self.say(self.otec, "áno")
        self.assertEqual(self.fake.changes[-1], ("Obyvacka", "--target", "18"))

    def test_nothing_to_put_back(self):
        self.assertIn("Nemám čo vrátiť", self.say(self.otec, "vráť kúrenie späť"))

    def test_back_at_a_clock_time_is_a_program_not_a_put_back(self):
        self.assertEqual(self.say(self.otec, "na noc po 23:00 by obyvacka mohla ist o stupen nizsie a spat o 6:00"),
                         "Mám uložiť program kúrenia – Obyvacka: každý deň 6:00 → 18 °C, 23:00 → 17 °C? Odpíš áno alebo nie.")

    def test_check_right_after_a_change_reads_the_thermostat_again(self):
        self.say(self.otec, "nastav obyvacku na 21")
        self.say(self.otec, "áno")
        self.fake.state["Obyvacka"]["target"] = 20
        self.assertEqual(self.say(self.otec, "over"), "Termostat hlási – Obyvacka: v miestnosti 19,5 °C, nastavené 20 °C.")

    def test_other_messages_are_left_to_the_model(self):
        self.assertIsNone(self.say(self.otec, "aká je teplota v obývačke?"))
        self.assertIsNone(self.say(self.otec, "áno"))

    def test_child_cannot_change_the_heating_even_by_saying_yes(self):
        self.assertIn("len rodičia", self.say(self.dieta, "nastav filipkov termostat na 25"))
        self.assertIn("len rodičia", self.say(self.dieta, "vrat kurenie spat"))
        self.say(self.dieta, "áno")
        self.assertEqual(self.fake.changes, [])

    def test_another_message_drops_the_pending_change(self):
        self.say(self.otec, "nastav obyvacku na 22")
        self.say(self.otec, "aké bude počasie?")
        self.say(self.otec, "áno")
        self.assertEqual(self.fake.changes, [])

    def test_a_thermostat_that_did_not_answer_is_asked_again(self):
        self.fake.state["Obyvacka"] = {"name": "Obyvacka", "ok": False, "error": "busy"}
        self.assertIn("Obyvacka: nedostupný", heating.lines(self.otec, "teplota v obyvacke", run=self.fake)[0])
        self.fake.state["Obyvacka"] = {"name": "Obyvacka", "ok": True, "current": 20, "target": 18, "on": True, "mode": "manual"}
        self.assertIn("Obyvacka: v miestnosti 20 °C", heating.lines(self.otec, "teplota v obyvacke", run=self.fake)[0])

    def test_out_of_range_is_refused(self):
        self.assertIn("mimo rozsahu", self.say(self.otec, "nastav obyvacku na 45 stupnov"))
        self.say(self.otec, "áno")
        self.assertEqual(self.fake.changes, [])
