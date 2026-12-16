"""Family calendar: entries and birthdays by date, the lines Zizi gets for a question, who may
change what, and "zapíš do kalendára …" in the chat only after confirming."""

import os
import tempfile
import unittest
from datetime import date

from zizi_core import add_member, connect, link_identity, resolve
from zizi_core import family_calendar as fc

TODAY = date(2026, 11, 27)   # a Friday


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        db = connect(self.path)
        link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
        child = add_member(db, "Kamila", "child")
        db.execute("UPDATE members SET display_name = 'Kamilka', birth_date = '2016-12-05' WHERE id = ?", (child,))
        link_identity(db, child, "cli", "kamila")
        self.otec, self.kamila = resolve(db, "cli", "otec"), resolve(db, "cli", "kamila")
        self.child_id = child
        self.db = db

    def tearDown(self):
        self.db.close()

    def add(self, who=None, **fields):
        data = {"title": "Koncert", "kind": "activity", "start_date": "2026-12-13", **fields}
        return fc.save(self.db, who or self.otec, data)

    def test_one_off_multi_day_weekly_and_birthday(self):
        self.add(title="Hory", kind="vacation", start_date="2026-12-27", end_date="2027-01-02")
        self.add(title="Plávanie", start_date="2026-12-01", start_time="16:30", recurrence="weekly")
        found = fc.occurrences(self.db, date(2026, 12, 1), date(2026, 12, 31))
        titles = [(e["start"], e["title"]) for e in found]
        self.assertIn(("2026-12-05", "Narodeniny – Kamilka (10 rokov)"), titles)
        self.assertEqual(sum(1 for _, t in titles if t == "Plávanie"), 5)
        self.assertIn(("2026-12-27", "Hory"), titles)
        # A holiday that started before the asked days still shows.
        self.assertEqual([e["title"] for e in fc.occurrences(self.db, date(2027, 1, 1), date(2027, 1, 1))], ["Hory"])

    def test_lines_for_a_date_and_for_the_weekend(self):
        self.add(start_time="17:00", members=[self.child_id], place="ZUŠ")
        lines = fc.lines(self.db, "čo máme 13.12.?", TODAY)
        self.assertIn("nedeľa 13. decembra 2026 o 17:00 (o 16 dní) – Koncert (Kamilka; ZUŠ)", lines[1])
        weekend = fc.lines(self.db, "aký máme program cez víkend?", TODAY)
        self.assertIn("28.11.–29.11.2026: nič zapísané", weekend[0])

    def test_named_entry_is_found_far_ahead(self):
        self.add(title="Dovolenka v Chorvátsku", kind="vacation", start_date="2027-07-10", end_date="2027-07-20")
        lines = fc.lines(self.db, "kedy ideme do Chorvátska?", TODAY)
        self.assertTrue(any("Chorvátsku" in line for line in lines))

    def test_unrelated_question_gets_nothing(self):
        self.assertEqual(fc.lines(self.db, "ako sa varí guláš?", TODAY), [])

    def test_child_changes_only_own_entries(self):
        mine = self.add(who=self.kamila, title="Pyžamová párty")
        theirs = self.add(title="Rodičovské")
        fc.save(self.db, self.kamila, {"id": mine, "title": "Párty", "kind": "celebration", "start_date": "2026-12-12"})
        with self.assertRaises(PermissionError):
            fc.remove(self.db, self.kamila, theirs)
        fc.remove(self.db, self.otec, mine)   # a parent may change anything
        self.assertEqual([e["title"] for e in fc.occurrences(self.db, date(2026, 12, 1), date(2026, 12, 31))
                          if e["id"]], ["Rodičovské"])

    def test_invalid_entries_are_refused(self):
        with self.assertRaises(ValueError):
            self.add(title=" ")
        with self.assertRaises(ValueError):
            self.add(end_date="2026-12-01")
        with self.assertRaises(ValueError):
            self.add(start_time="25:00")

    def test_chat_entry_takes_the_date_from_words(self):
        saved, text = fc.add_from_chat(self.db, self.otec, "vianočný koncert", "13.12. o 17:00", TODAY, ["Kamilka"])
        self.assertTrue(saved)
        self.assertEqual(text, "nedeľa 13. decembra 2026 o 17:00 – Vianočný koncert (Kamilka; aktivita)")
        [entry] = [e for e in fc.occurrences(self.db, TODAY, date(2026, 12, 31)) if e["id"]]
        self.assertEqual((entry["start_time"], entry["members"]), ("17:00", [self.child_id]))
        # Asked twice (or about something already there): not written again.
        self.assertFalse(fc.add_from_chat(self.db, self.otec, "Vianočný koncert", "2026-12-13", TODAY)[0])
        self.assertEqual(len([e for e in fc.occurrences(self.db, TODAY, date(2026, 12, 31)) if e["id"]]), 1)

    def test_command_with_a_date_is_written_by_the_app(self):
        saved, text = fc.add_command(self.db, self.otec, "Zapíš do kalendára 13.12. o 17:00 vianočný koncert Kamilky", TODAY)
        self.assertTrue(saved)
        self.assertEqual(text, "nedeľa 13. decembra 2026 o 17:00 – Vianočný koncert Kamilky (Kamilka; aktivita)")
        self.assertFalse(fc.add_command(self.db, self.otec, "zapíš do kalendára 13.12. vianočný koncert", TODAY)[0])
        # Without a date the model takes it from the conversation; not a command at all: nothing.
        self.assertIsNone(fc.add_command(self.db, self.otec, "zapíš to do kalendára", TODAY))
        self.assertIsNone(fc.add_command(self.db, self.otec, "13.12. je koncert", TODAY))

    def test_chat_vacation_from_until_and_bad_dates(self):
        saved, text = fc.add_from_chat(self.db, self.otec, "dovolenka na horách", "od 27.12. do 2.1.", TODAY)
        self.assertIn("nedeľa 27. decembra 2026 až sobota 2. januára 2027 – Dovolenka na horách (dovolenka)", text)
        with self.assertRaisesRegex(ValueError, "Chýba dátum"):
            fc.add_from_chat(self.db, self.otec, "koncert", "niekedy", TODAY)
        with self.assertRaisesRegex(ValueError, "už bol"):
            fc.add_from_chat(self.db, self.otec, "koncert", "1.1.2020", TODAY)


if __name__ == "__main__":
    unittest.main()
