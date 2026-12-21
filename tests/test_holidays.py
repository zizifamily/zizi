"""Behaviour contracts for holidays in the family calendar."""

import os
import tempfile
import unittest
from datetime import date

from zizi_core import add_member, connect, holidays, notify, settings
from zizi_core import family_calendar as fc

TODAY = date(2026, 12, 1)   # a Tuesday


def _name(text):
    return [{"language": "SK", "text": text}]


class FakeSource:
    def __init__(self):
        self.school = [
            {"id": "x-vianoce", "name": _name("Vianočné prázdniny"), "startDate": "2026-12-23", "endDate": "2027-01-07",
             "nationwide": False, "subdivisions": [{"code": "SK-BL"}, {"code": "SK-KI"}]},
            {"id": "x-jarne-bl", "name": _name("Jarné prázdniny"), "startDate": "2027-03-01", "endDate": "2027-03-05",
             "nationwide": False, "subdivisions": [{"code": "SK-BL"}]},
            {"id": "x-jarne-ki", "name": _name("Jarné prázdniny"), "startDate": "2027-02-22", "endDate": "2027-02-26",
             "nationwide": False, "subdivisions": [{"code": "SK-KI"}]},
        ]
        self.public = [
            {"id": "x-stedry", "name": _name("Štedrý deň"), "startDate": "2026-12-24", "endDate": "2026-12-24",
             "type": "Public", "nationwide": True},
            {"id": "x-banka", "name": _name("Bankový deň"), "startDate": "2026-12-31", "endDate": "2026-12-31",
             "type": "Bank", "nationwide": True},
        ]
        self.asked = []

    def __call__(self, path, **params):
        self.asked.append((path, params))
        return {"SchoolHolidays": self.school, "PublicHolidays": self.public}[path]


class HolidaysTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(os.path.join(tempfile.mkdtemp(), "zizi.db"))
        self.kid = add_member(self.db, "Ema", "child")
        self.source = FakeSource()
        settings.put(self.db, {holidays.COUNTRY: "SK", holidays.REGION: "SK-BL"})

    def entries(self):
        return [(r["title"], r["start_date"]) for r in self.db.execute(
            "SELECT title, start_date FROM calendar_events WHERE deleted_at IS NULL ORDER BY start_date")]

    def test_only_the_regions_holidays_and_days_off_go_into_the_calendar(self):
        self.assertTrue(holidays.due(self.db, TODAY))
        self.assertEqual(holidays.sync(self.db, TODAY, self.source), 3)
        self.assertEqual(self.entries(), [("Vianočné prázdniny", "2026-12-23"), ("Štedrý deň", "2026-12-24"),
                                          ("Jarné prázdniny", "2027-03-01")])
        self.assertFalse(holidays.due(self.db, TODAY))
        self.assertTrue(holidays.due(self.db, date(2027, 1, 1)))
        # They show in the calendar like any entry.
        self.assertIn("Vianočné prázdniny", [e["title"] for e in fc.occurrences(self.db, TODAY, date(2026, 12, 31))])

    def test_an_update_changes_and_removes_only_its_own_entries(self):
        holidays.sync(self.db, TODAY, self.source)
        fc.save(self.db, type("Who", (), {"member_id": self.kid, "role": "parent", "assurance": "high"})(),
                {"title": "Lyžovačka", "start_date": "2027-03-01"})
        self.source.school[1]["startDate"] = "2027-03-08"   # the ministry moved them
        del self.source.public[0]
        holidays.sync(self.db, TODAY, self.source)
        self.assertEqual(self.entries(), [("Vianočné prázdniny", "2026-12-23"), ("Lyžovačka", "2027-03-01"),
                                          ("Jarné prázdniny", "2027-03-08")])
        settings.put(self.db, {holidays.COUNTRY: ""})   # switched off: the family's own entry stays
        holidays.sync(self.db, TODAY, self.source)
        self.assertEqual(self.entries(), [("Lyžovačka", "2027-03-01")])

    def test_zizi_knows_them_in_the_conversation_and_the_timetable(self):
        holidays.sync(self.db, TODAY, self.source)
        [line] = holidays.lines(self.db, TODAY)
        self.assertIn("Vianočné prázdniny: streda 23. decembra – štvrtok 7. januára", line)
        self.assertIn("Štedrý deň: štvrtok 24. decembra", line)
        self.assertNotIn("Jarné", line)   # too far off to mention every time
        self.assertIn("(práve teraz)", holidays.lines(self.db, date(2026, 12, 28))[0])
        self.assertEqual(holidays.off_on(self.db, date(2027, 1, 4)), "Vianočné prázdniny")
        self.assertIsNone(holidays.off_on(self.db, date(2027, 1, 8)))

    def test_a_week_ahead_everyone_hears_about_it(self):
        holidays.sync(self.db, TODAY, self.source)
        [(member, title, text)] = notify.compose(self.db, "holidays", date(2026, 12, 16))
        self.assertEqual((member, title), (self.kid, "O týždeň: Vianočné prázdniny"))
        self.assertEqual(text, "Vianočné prázdniny začínajú o týždeň: streda 23. decembra až štvrtok 7. januára.")
        self.assertEqual(notify.compose(self.db, "holidays", date(2026, 12, 17)), [])

    def test_brazils_national_holidays_are_computed_without_the_source(self):
        settings.put(self.db, {holidays.COUNTRY: "BR", holidays.REGION: ""})
        holidays.sync(self.db, TODAY, self.source)
        self.assertEqual(self.source.asked, [])            # the source has nothing for Brazil
        entries = dict((d, t) for t, d in self.entries())
        self.assertEqual(entries["2026-12-25"], "Vianoce")
        self.assertEqual(entries["2027-02-08"], "Karneval")          # Monday and Tuesday before Ash Wednesday
        self.assertEqual(holidays.off_on(self.db, date(2027, 2, 9)), "Karneval")
        self.assertEqual(entries["2027-03-26"], "Veľký piatok")      # Easter 2027 is 28 March
        self.assertEqual(entries["2027-05-27"], "Božie telo")
        self.assertEqual(entries["2027-11-20"], "Deň Zumbiho a čiernej uvedomelosti")
        self.assertNotIn("2026-11-20", entries)                      # before this month: not added
        self.assertNotIn("vacation", [r[0] for r in self.db.execute("SELECT kind FROM calendar_events")])

    def test_ukraines_holidays_are_computed_and_are_working_days_under_martial_law(self):
        settings.put(self.db, {holidays.COUNTRY: "UA", holidays.REGION: ""})
        holidays.sync(self.db, TODAY, self.source)
        self.assertEqual(self.source.asked, [])            # the source has nothing for Ukraine
        entries = dict((d, t) for t, d in self.entries())
        self.assertEqual(entries["2026-12-25"], "Vianoce")            # since 2023 on 25 December
        self.assertNotIn("2027-01-07", entries)
        self.assertEqual(entries["2027-05-02"], "Veľká noc (pravoslávna)")   # Orthodox Easter 2027
        self.assertEqual(entries["2027-06-20"], "Trojica")
        self.assertEqual(entries["2027-07-15"], "Deň ukrajinskej štátnosti")
        self.assertEqual(entries["2027-10-01"], "Deň obrancov a obrankýň Ukrajiny")
        # Martial law: no day off, school goes on, and the conversation says so.
        self.assertIsNone(holidays.off_on(self.db, date(2026, 12, 25)))
        [line] = holidays.lines(self.db, TODAY)
        self.assertIn("vojnového stavu", line)
        self.assertNotIn("školy sú zatvorené", line)
        self.assertIn("Vianoce", line)

    def test_ukraine_is_offered_though_the_source_does_not_list_it(self):
        listed = lambda path, **_: [{"isoCode": "SK", "name": _name("Slovensko")}]
        self.assertEqual(holidays.countries(listed), [{"code": "SK", "name": "Slovensko"},
                                                      {"code": "UA", "name": "Ukrajina"}])
        self.assertEqual(holidays.regions("UA", lambda *_, **__: self.fail("asked the source")), [])


if __name__ == "__main__":
    unittest.main()
