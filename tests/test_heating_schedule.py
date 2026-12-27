"""Heating programs: a parent's sentence becomes fixed points after confirming, and the app
applies each room's latest due point once, including one missed while the Mac was off."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from zizi_core import add_member, connect, heating, link_identity, resolve
from zizi_core import heating_schedule as schedule

from test_heating import ROOMS, FakeThermostats


class ParseTest(unittest.TestCase):
    def test_lower_at_night_and_back_in_the_morning(self):
        points = schedule.parse("na noc po 23:00 by obyvacka mohla ist o stupen nizsie a spat o 6:00")
        self.assertEqual(schedule.resolve(points, 19), [("06:00", 19), ("23:00", 18)])

    def test_absolute_values(self):
        points = schedule.parse("v obyvacke o 6:30 na 21, o 22:00 na 18")
        self.assertEqual(schedule.resolve(points, 19), [("06:30", 21), ("22:00", 18)])

    def test_from_until(self):
        points = schedule.parse("v spalni od 23:00 do 5:30 o 2 stupne nizsie")
        self.assertEqual(schedule.resolve(points, 20), [("05:30", 20), ("23:00", 18)])

    def test_evening_hour_in_words(self):
        self.assertEqual(schedule.parse("o 10 vecer na 17"), [("22:00", ("target", 17))])

    def test_a_time_without_a_change_is_not_understood(self):
        self.assertIsNone(schedule.parse("v obyvacke o 23:00"))

    def test_days(self):
        self.assertEqual(schedule.days_in("cez pracovne dni"), "workdays")
        self.assertEqual(schedule.days_in("cez vikend"), "weekend")
        self.assertEqual(schedule.days_in("kazdy den"), "all")


class ProgramTest(unittest.TestCase):
    def setUp(self):
        heating._PENDING.clear()
        heating._STATUS = None
        devices = Path(tempfile.mkdtemp()) / "devices.json"
        devices.write_text(json.dumps([{"name": f"{n} termostat"} for n in ROOMS]))
        hass = mock.patch.object(heating, "HASS_THERMOSTATS", Path(tempfile.mkdtemp()) / "none.json")
        hass.start()
        self.addCleanup(hass.stop)
        patcher = mock.patch.object(heating, "DEVICES", devices)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = Path(tempfile.mkdtemp()) / "zizi.db"
        db = connect(self.path)
        link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
        link_identity(db, add_member(db, "Dieta", "child"), "cli", "dieta")
        self.otec, self.dieta = resolve(db, "cli", "otec"), resolve(db, "cli", "dieta")
        db.close()
        self.fake = FakeThermostats()

    def say(self, who, text):
        return heating.handle(who, ("cli", who.name), text, run=self.fake, db=lambda: connect(self.path))

    def rows(self):
        conn = connect(self.path)
        try:
            return [(r["room"], r["at"], r["days"], r["target"]) for r in schedule.active(conn)]
        finally:
            conn.close()

    def test_saved_only_after_yes_with_fixed_values(self):
        self.assertIn("Obyvacka: každý deň 6:00 → 18 °C, 23:00 → 17 °C",
                      self.say(self.otec, "v obývačke od 23:00 o stupeň nižšie a o 6:00 späť"))
        self.assertEqual(self.rows(), [])
        self.assertIn("Uložené", self.say(self.otec, "áno"))
        self.assertEqual(self.rows(), [("Obyvacka", "06:00", "all", 18), ("Obyvacka", "23:00", "all", 17)])
        self.assertEqual(self.fake.changes, [])

    def test_list_and_delete(self):
        self.say(self.otec, "v obyvacke o 22:00 na 17 a o 6:00 na 19")
        self.say(self.otec, "áno")
        self.assertIn("Obyvacka: každý deň 6:00 → 19 °C, 22:00 → 17 °C", self.say(self.dieta, "aké máme programy kúrenia?"))
        self.assertIn("Mám zrušiť program kúrenia – Obyvacka", self.say(self.otec, "zruš program v obývačke"))
        self.say(self.otec, "áno")
        self.assertEqual(self.rows(), [])

    def test_other_programs_are_not_the_heating(self):
        self.say(self.otec, "v obyvacke o 22:00 na 17 a o 6:00 na 19")
        self.say(self.otec, "áno")
        for text in ("Aký je zajtra program v zoo?", "aký program máme na víkend?", "zruš program na sobotu"):
            self.assertIsNone(self.say(self.otec, text), text)
        self.assertEqual(len(self.rows()), 2)

    def test_child_cannot_set_a_program(self):
        self.assertIn("len rodičia", self.say(self.dieta, "v obyvacke o 22:00 na 25"))
        self.say(self.dieta, "áno")
        self.assertEqual(self.rows(), [])

    def test_room_is_needed(self):
        self.assertIn("Pre ktorú miestnosť", self.say(self.otec, "kúrenie o 22:00 na 17"))

    def test_latest_due_point_is_applied_once_also_after_a_pause(self):
        conn = connect(self.path)
        try:
            schedule.add(conn, "Obyvacka", [("06:00", 19), ("23:00", 18)], "all", None, datetime(2026, 11, 27, 22, 0))
            self.assertEqual(schedule.due(conn, datetime(2026, 11, 27, 22, 30)), [])
            # The Mac was off over 23:00: at 1:00 the 23:00 point is applied, once.
            [(row, at)] = schedule.due(conn, datetime(2026, 11, 28, 1, 0))
            self.assertEqual((row["target"], at), (18, "2026-11-27T23:00"))
            schedule.applied(conn, row["id"], at, "ok")
            self.assertEqual(schedule.due(conn, datetime(2026, 11, 28, 1, 1)), [])
            [(row, at)] = schedule.due(conn, datetime(2026, 11, 28, 6, 0))
            self.assertEqual(row["target"], 19)
        finally:
            conn.close()

    def test_workdays_skip_the_weekend(self):
        conn = connect(self.path)
        try:
            schedule.add(conn, "Obyvacka", [("06:00", 21)], "workdays", None, datetime(2026, 11, 26, 5, 0))
            [(_, at)] = schedule.due(conn, datetime(2026, 11, 29, 7, 0))   # Sunday: Friday's point
            self.assertEqual(at, "2026-11-27T06:00")
        finally:
            conn.close()


class PauseTest(ProgramTest):
    def test_periods(self):
        thursday = datetime(2026, 12, 3, 14, 0)
        start, end, said = schedule.pause_period("vynechaj program cez vikend", thursday)
        self.assertEqual((start, end), (datetime(2026, 12, 5), datetime(2026, 12, 7)))
        self.assertIn("od soboty 5.12. do pondelka 7.12.", said)
        saturday = datetime(2026, 12, 5, 9, 0)
        self.assertEqual(schedule.pause_period("tento vikend", saturday)[:2], (saturday, datetime(2026, 12, 7)))
        self.assertEqual(schedule.pause_period("na tri dni", thursday)[1], datetime(2026, 12, 6))
        self.assertEqual(schedule.pause_period("do utorka", thursday)[1], datetime(2026, 12, 8))
        self.assertEqual(schedule.pause_period("zajtra", thursday)[:2], (datetime(2026, 12, 4), datetime(2026, 12, 5)))
        self.assertIsNone(schedule.pause_period("vypni program", thursday))

    def test_paused_rooms_get_nothing_and_the_latest_point_after(self):
        conn = connect(self.path)
        try:
            schedule.add(conn, "Obyvacka", [("06:00", 19), ("23:00", 18)], "all", None, datetime(2026, 12, 4, 22, 0))
            schedule.pause(conn, datetime(2026, 12, 5), datetime(2026, 12, 7), None)
            self.assertEqual(schedule.due(conn, datetime(2026, 12, 4, 23, 0))[0][0]["target"], 18)   # before
            self.assertEqual(schedule.due(conn, datetime(2026, 12, 5, 6, 0)), [])
            self.assertEqual(schedule.due(conn, datetime(2026, 12, 6, 23, 30)), [])
            [(row, at)] = schedule.due(conn, datetime(2026, 12, 7, 0, 1))
            self.assertEqual((row["target"], at), (18, "2026-12-06T23:00"))
        finally:
            conn.close()

    def test_parent_pauses_after_yes_and_can_resume(self):
        self.say(self.otec, "v obyvacke o 22:00 na 17 a o 6:00 na 19")
        self.say(self.otec, "áno")
        self.assertIn("len rodičia", self.say(self.dieta, "vynechaj program kúrenia cez víkend"))
        self.assertIn("Mám vynechať program kúrenia – všetky miestnosti – cez víkend",
                      self.say(self.otec, "vynechaj program kúrenia cez víkend"))
        self.assertIn("Hotovo. Program je vynechaný", self.say(self.otec, "áno"))
        self.assertEqual(self.rows(), [("Obyvacka", "06:00", "all", 19), ("Obyvacka", "22:00", "all", 17)])
        self.assertIn("Program je vynechaný", self.say(self.dieta, "aké máme programy kúrenia?"))
        self.assertIn("znova beží", self.say(self.otec, "obnov program kúrenia"))
        self.assertNotIn("vynechaný", self.say(self.otec, "aké máme programy kúrenia?"))
