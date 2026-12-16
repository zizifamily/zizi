"""Behaviour contracts for school timetables, on a synthetic family."""

import unittest
from datetime import datetime

from zizi_core import ZiziError, add_member, connect, link_identity, resolve
from zizi_core.timetable import day_lines, owner, save, school_day

DATA = {"periods": [{"number": 1, "start": "8:00", "end": "8:45"}, {"number": 2, "start": "8:55", "end": "9:40"}],
        "days": {"pondelok": ["MAT", "SJL"], "utorok": ["", "ANJ"], "streda": [], "stvrtok": ["XYZ"], "piatok": ["TŠV"]}}
SUNDAY_EVENING = datetime(2026, 10, 25, 19, 0)


class TimetableTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        for name, role in (("Otec", "parent"), ("Dieta", "child"), ("Brat", "child")):
            link_identity(self.db, add_member(self.db, name, role), "cli", name.lower())
        self.who = {n: resolve(self.db, "cli", n) for n in ("otec", "dieta", "brat")}

    def test_evening_question_on_sunday_gives_mondays_lessons_in_full(self):
        save(self.db, self.who["otec"], self.who["dieta"].member_id, DATA)
        self.assertEqual(day_lines(self.db, self.who["dieta"], "co mam zbalit do tasky", SUNDAY_EVENING),
                         ["Rozvrh Dieta – pondelok 26.10.: 1. matematika (8:00–8:45); "
                          "2. slovenský jazyk a literatúra (8:55–9:40)."])

    def test_named_day_free_period_and_unknown_subject(self):
        save(self.db, self.who["dieta"], self.who["dieta"].member_id, DATA)
        self.assertIn("2. anglický jazyk", day_lines(self.db, self.who["dieta"], "co mam v utorok", SUNDAY_EVENING)[0])
        self.assertIn("1. XYZ", day_lines(self.db, self.who["dieta"], "rozvrh na stvrtok", SUNDAY_EVENING)[0])

    def test_abbreviation_with_diacritics_is_named_in_full(self):
        save(self.db, self.who["dieta"], self.who["dieta"].member_id, DATA)
        self.assertIn("telesná a športová výchova", day_lines(self.db, self.who["dieta"], "v piatok", SUNDAY_EVENING)[0])

    def test_parent_sees_children_sibling_does_not(self):
        save(self.db, self.who["otec"], self.who["dieta"].member_id, DATA)
        self.assertEqual(len(day_lines(self.db, self.who["otec"], "zajtra skola", SUNDAY_EVENING)), 1)
        self.assertEqual(day_lines(self.db, self.who["brat"], "zajtra skola", SUNDAY_EVENING), [])

    def test_week_question_gets_the_whole_week_with_lessons_counted(self):
        save(self.db, self.who["otec"], self.who["dieta"].member_id,
             {"days": {"pondelok": ["MAT", "TSV"], "utorok": ["MAT"], "streda": [], "stvrtok": ["TŠV"], "piatok": ["MAT"]}})
        found = day_lines(self.db, self.who["otec"], "kolko hodin telesnej ma za tyzden", SUNDAY_EVENING)[0]
        self.assertIn("streda: voľno", found)
        self.assertIn("matematika 3, telesná a športová výchova 2", found)

    def test_parent_asking_about_one_child_gets_only_that_childs_timetable(self):
        for child in ("dieta", "brat"):
            save(self.db, self.who["otec"], self.who[child].member_id, DATA)
        found = day_lines(self.db, self.who["otec"], "co ma brat zajtra", SUNDAY_EVENING)
        self.assertEqual([line.split(" – ")[0] for line in found], ["Rozvrh Brat"])

    def test_child_cannot_set_a_siblings_timetable(self):
        with self.assertRaises(ZiziError):
            save(self.db, self.who["brat"], self.who["dieta"].member_id, DATA)

    def test_new_photo_replaces_the_old_timetable(self):
        save(self.db, self.who["otec"], self.who["dieta"].member_id, DATA)
        save(self.db, self.who["otec"], self.who["dieta"].member_id, {"days": {"pondelok": ["INF"]}})
        self.assertIn("informatika", day_lines(self.db, self.who["dieta"], "pondelok", SUNDAY_EVENING)[0])

    def test_weekend_rolls_to_monday_and_day_words_win(self):
        self.assertEqual(school_day("zajtra", datetime(2026, 10, 30, 18)).isoformat(), "2026-11-02")
        self.assertEqual(school_day("dnes", datetime(2026, 10, 27, 18)).isoformat(), "2026-10-27")
        self.assertEqual(school_day("v piatok", datetime(2026, 10, 27, 9)).isoformat(), "2026-10-30")

    def test_owner_from_the_name_on_the_photo_then_the_message(self):
        dieta, brat = self.who["dieta"].member_id, self.who["brat"].member_id
        self.assertEqual(owner(self.db, self.who["otec"], "DIETA NOVÁKOVÁ, 4.B", ""), dieta)
        self.assertEqual(owner(self.db, self.who["otec"], "", "toto je Bratov rozvrh"), brat)
        self.assertIsNone(owner(self.db, self.who["otec"], "", "rozvrh pre Dietu aj Brata"))
        self.assertIsNone(owner(self.db, self.who["otec"], "", "nový rozvrh"))
        self.assertEqual(owner(self.db, self.who["brat"], "Dieta", ""), brat)   # a child only sets their own
