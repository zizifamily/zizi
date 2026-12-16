"""Notifications: each child gets their own school day, the parents everyone's; birthdays
remind everyone else and wish the one; each rule runs once a day at its set time."""

import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from zizi_core import add_member, connect, family_calendar, link_identity, notify, resolve, settings

FRIDAY = date(2026, 11, 27)


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "zizi.db")
        db = connect(self.path)
        self.otec = add_member(db, "Otec", "parent")
        link_identity(db, self.otec, "cli", "otec")
        self.berta = add_member(db, "Berta", "child")
        self.filip = add_member(db, "Filip", "child")
        db.execute("UPDATE members SET display_name = 'Bertka', birth_date = '2013-11-28' WHERE id = ?", (self.berta,))
        db.execute("INSERT INTO school_links (school, student_id, member_id, class_name) VALUES ('zs', '1', ?, '6.A')",
                   (self.berta,))
        rows = [("1", self.berta, "homework", "2026-11-27T08:00", "2026-11-30", "6.A · Matematika", "PZ str. 12"),
                ("2", self.berta, "event", "2026-11-26T08:00", "2026-12-01", "6.A · Dejepis", "Udalosť: písomka"),
                ("3", self.berta, "message", "2026-11-27T11:30", None, "6.A · Dejepis", "V pondelok píšeme."),
                ("4", None, "message", "2026-11-27T12:00", None, "Rodičia 6.A", "Rodičovské združenie v utorok.")]
        for event_id, member, kind, ts, due, recipient, text in rows:
            db.execute("INSERT INTO school_events (school, event_id, member_id, kind, ts, due, author, recipient, text) "
                       "VALUES ('zs', ?, ?, ?, ?, ?, 'Učiteľka', ?, ?)", (event_id, member, kind, ts, due, recipient, text))
        self.db = db

    def tearDown(self):
        self.db.close()

    def test_child_gets_own_school_day_and_parent_everyones(self):
        notices = {m: (t, b) for m, t, b in notify.school_notices(self.db, FRIDAY)}
        title, body = notices[self.berta]
        self.assertEqual(title, "Škola – pondelok 30. novembra")
        self.assertTrue(body.startswith("1 úloha, 1 písomka/akcia, 1 správa.\n\nÚlohy na pondelok 30. novembra:\n"))
        self.assertIn("• Matematika – PZ str. 12", body)
        self.assertIn("• utorok 1. decembra, Dejepis – písomka", body)
        self.assertIn("Nové správy zo školy:\n• Učiteľka: V pondelok píšeme.", body)
        self.assertNotIn("Rodičovské", body)
        parent = notices[self.otec][1]
        self.assertTrue(parent.startswith("Bertka: 1 úloha, 1 písomka/akcia, 1 správa · 1 správa pre rodičov\n\n## Bertka\n"))
        self.assertIn("## Pre rodičov a celú školu\n• Učiteľka: Rodičovské združenie v utorok.", parent)
        self.assertNotIn(self.filip, notices)

    def test_links_are_shortened_and_repeated_dates_dropped(self):
        self.assertEqual(notify._clean("Hlasujte: https://www.example.sk/les/?fbclid=IwVERTSAV3gHxleHRuA2Fl"),
                         "Hlasujte: (odkaz: example.sk)")
        self.assertEqual(notify._clean("Udalosť: Test - 1.lekcia - 01.12.2026"), "Test - 1.lekcia")
        self.assertEqual(notify._clean("slovo " * 50, 30), "slovo slovo slovo slovo slovo…")

    def test_birthday_reminds_others_and_wishes_the_one(self):
        before = notify.birthday_notices(self.db, FRIDAY, ahead=True)
        self.assertEqual({m for m, _, _ in before}, {self.otec, self.filip})
        self.assertEqual(before[0][1], "Zajtra má narodeniny Bertka")
        on_day = {m: t for m, t, _ in notify.birthday_notices(self.db, date(2026, 11, 28), ahead=False)}
        self.assertEqual(on_day[self.berta], "Všetko najlepšie! 🎂")
        self.assertEqual(on_day[self.otec], "Dnes má narodeniny Bertka")

    def test_calendar_goes_to_whom_it_concerns(self):
        who = resolve(self.db, "cli", "otec")
        family_calendar.save(self.db, who, {"title": "Zubár", "kind": "other", "start_date": "2026-11-28",
                                            "start_time": "09:00", "members": [self.filip]})
        [(member, title, body)] = notify.calendar_notices(self.db, FRIDAY)
        self.assertEqual((member, body), (self.filip, "Plány na zajtra: 09:00 Zubár."))

    def test_rules_run_once_at_their_time_and_can_be_off(self):
        settings.put(self.db, {"notify.calendar": ""})
        self.assertEqual(notify.due_rules(self.db, datetime(2026, 11, 27, 14, 59)), [])
        self.assertEqual(notify.due_rules(self.db, datetime(2026, 11, 27, 15, 0)), ["school"])
        notify.mark_run(self.db, "school", FRIDAY)
        self.assertEqual(notify.due_rules(self.db, datetime(2026, 11, 27, 15, 30)), [])
        self.assertEqual(notify.due_rules(self.db, datetime(2026, 11, 27, 18, 5)), ["birthday_before", "holidays"])
        self.assertEqual(notify.due_rules(self.db, datetime(2026, 11, 27, 21, 0)), [])   # too late to catch up

    def test_weekend_summary_is_in_the_morning_and_weekday_one_only_on_weekdays(self):
        saturday = datetime(2026, 11, 28, 8, 0)
        self.assertIn("school_weekend", notify.due_rules(self.db, saturday))
        self.assertNotIn("school", notify.due_rules(self.db, saturday.replace(hour=15)))
        self.assertNotIn("school_weekend", notify.due_rules(self.db, datetime(2026, 11, 27, 8, 0)))   # Friday
        [(_, title, body)] = [n for n in notify.compose(self.db, "school_weekend", saturday.date()) if n[0] == self.berta]
        self.assertEqual(title, "Škola – pondelok 30. novembra")

    def test_due_rules_are_pushed_to_subscribed_devices(self):
        from zizi_app import push
        self.db.execute("INSERT INTO push_subscriptions (device_id, member_id, endpoint, p256dh, auth, created_at) "
                        "VALUES ('d1', ?, 'https://push.example/1', 'k', 'a', 'now')", (self.berta,))
        sent = []
        keys = Path(tempfile.mkdtemp())
        count = push.run_due_rules(lambda: connect(self.path), keys, datetime(2026, 11, 27, 15, 1),
                                   send=lambda sub, payload, **kw: sent.append((sub["endpoint"], payload)))
        self.assertEqual(count, 1)
        self.assertIn('"title": "Škola – pondelok 30. novembra"', sent[0][1])
        self.assertIn('"body": "1 úloha, 1 písomka/akcia, 1 správa."', sent[0][1])   # the summary line only
        self.assertIn('"url": "/?oznamenie=', sent[0][1])
        self.assertTrue((keys / "vapid_private.pem").exists())
        again = push.run_due_rules(lambda: connect(self.path), keys, datetime(2026, 11, 27, 15, 2),
                                   send=lambda *a, **kw: sent.append(a))
        self.assertEqual(again, 0)


if __name__ == "__main__":
    unittest.main()
