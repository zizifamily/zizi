"""Behaviour contracts for school news, on a synthetic family and made-up EduPage items."""

import unittest
from datetime import date

from zizi_core import add_member, connect, link_identity, resolve
from zizi_core.school import is_school_news_question, link_child, lines, store

TODAY = date(2026, 9, 30)


def item(event_id, kind, recipient, text, ts="2026-09-29T08:00", due=None, author="Učiteľka"):
    return {"event_id": event_id, "kind": kind, "recipient": recipient, "text": text, "ts": ts, "due": due,
            "author": author}


class SchoolNewsTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        link_identity(self.db, add_member(self.db, "Otec", "parent"), "cli", "otec")
        for name in ("Livia", "Kamila"):
            link_identity(self.db, add_member(self.db, name, "child"), "cli", name.lower())
        self.who = {n: resolve(self.db, "cli", n) for n in ("otec", "livia", "kamila")}
        link_child(self.db, "zs", "1", "Lívia", "3.B")
        link_child(self.db, "zs", "2", "Kamila", "4.A")
        store(self.db, "zs", [
            item(10, "grade", "Kamila Nováková", "Známka - Informatika: 1"),
            item(11, "homework", "3.B · Matematika", "Príklady 1–5", due="2026-10-01"),
            item(12, "message", "4.A - 2.skupina", "Zajtra výlet."),
            item(13, "message", "Rodičia", "Rodičovské združenie v utorok."),
        ])

    def test_items_go_to_the_named_child_or_the_class(self):
        livia = lines(self.db, self.who["livia"], "co mam za ulohy", TODAY)
        self.assertIn("Na štvrtok 1. októbra 2026 má Livia zadané: Matematika – Príklady 1–5.", livia)
        self.assertFalse(any("Informatika" in l or "výlet" in l for l in livia))
        self.assertFalse(any(l.startswith("Známky") for l in lines(self.db, self.who["kamila"], "ake mam ulohy", TODAY)))
        kamila = lines(self.db, self.who["kamila"], "aku mam znamku", TODAY)
        self.assertIn("Informatika: 1 (29.9.)", kamila[0])
        self.assertTrue(any(l.startswith("- KAMILA: ") and "Zajtra výlet." in l for l in kamila))

    def test_the_asked_day_is_answered_for_each_child_even_with_nothing(self):
        found = lines(self.db, self.who["otec"], "ake maju deti ulohy na zajtra", TODAY)
        self.assertIn("Na štvrtok 1. októbra 2026 má Livia zadané: Matematika – Príklady 1–5.", found)
        self.assertIn("Na štvrtok 1. októbra 2026 má Kamila zadané: nič (v EduPage nie je nič zadané).", found)

    def test_homework_today_means_the_next_two_school_days(self):
        # Wednesday: "today's homework" is for Thursday, then Friday.
        found = lines(self.db, self.who["otec"], "ake maju dnes ulohy", TODAY)
        self.assertIn("Na štvrtok 1. októbra 2026 má Livia zadané: Matematika – Príklady 1–5.", found)
        self.assertIn("Na piatok 2. októbra 2026 má Livia zadané: nič (v EduPage nie je nič zadané).", found)
        self.assertFalse(any(l.startswith("Na streda") for l in found))
        # Friday: the weekend is skipped, and so is a holiday on Monday.
        self.db.execute("INSERT INTO calendar_events (title, kind, start_date, created_at, updated_at, source) "
                        "VALUES ('Sviatok', 'vacation', '2026-10-05', '2026-09-01', '2026-09-01', 'holidays:x')")
        friday = lines(self.db, self.who["otec"], "ake ulohy ma kamila", date(2026, 10, 2))
        self.assertTrue(any(l.startswith("Na utorok 6. októbra 2026 má Kamila") for l in friday))
        self.assertTrue(any(l.startswith("Na streda 7. októbra 2026 má Kamila") for l in friday))
        # A Saturday asked for homework becomes the next school day too.
        saturday = lines(self.db, self.who["otec"], "ake ulohy maju na sobotu", TODAY)
        self.assertTrue(any(l.startswith("Na štvrtok 1. októbra") for l in saturday))

    def test_teachers_messages_of_the_last_week_are_tagged_and_parents_own_left_out(self):
        link_identity(self.db, add_member(self.db, "Jana", "parent"), "cli", "jana")
        store(self.db, "zs", [
            item(40, "message", "Rodičia 4.A", "Prosím, vytlačte priložené tlačivo a podpísané pošlite do 5.10.",
                 ts="2026-09-28T10:00", author="Eva Malá"),
            item(41, "message", "Otec Novák", "Prosím pošlite 2€ na čip.", ts="2026-09-29T09:00", author="Eva Malá"),
            item(42, "message", "Otec Novák", "Dobre, pošleme.", ts="2026-09-29T10:00", author="Jana Nováková"),
            item(43, "message", "Rodičia 4.A", "Stará správa o plávaní.", ts="2026-09-20T10:00", author="Eva Malá"),
        ])
        found = lines(self.db, self.who["otec"], "nieco nove v edupage", TODAY)
        text = "\n".join(found)
        self.assertIn("[vytlačiť, podpísať / vyplniť / prihlásiť, termín / stretnutie]", text)
        self.assertIn("[zaplatiť]", text)
        self.assertNotIn("Dobre, pošleme.", text)
        self.assertNotIn("plávaní", text)
        self.assertIn("Dôležité zo školy", text)

    def test_messages_for_parents_are_for_parents_only(self):
        self.assertFalse(any("Rodičovské" in l for l in lines(self.db, self.who["kamila"], "spravy zo skoly", TODAY)))
        self.assertTrue(any("Rodičovské" in l for l in lines(self.db, self.who["otec"], "spravy zo skoly", TODAY)))

    def test_marks_cover_the_asked_period_and_name_it(self):
        store(self.db, "zs", [item(30, "grade", "Kamila N.", "Známka - Dejepis: 3", ts="2026-09-21T08:00")])
        week = lines(self.db, self.who["kamila"], "ake znamky som dostala tento tyzden", TODAY)[0]
        self.assertTrue(week.startswith("Známky Kamila za tento týždeň (od pondelka 28.9.)"))
        self.assertNotIn("Dejepis", week)
        last = lines(self.db, self.who["kamila"], "znamky za minuly tyzden", TODAY)[0]
        self.assertTrue(last.startswith("Známky Kamila za minulý týždeň (21.9.–27.9.)"))
        self.assertIn("Dejepis", last)
        self.assertNotIn("Informatika", last)
        self.assertEqual(lines(self.db, self.who["kamila"], "aku znamku som dostala dnes", TODAY)[0],
                         "Známky Kamila dnes (30.9.): žiadne (v EduPage nie je nová známka).")

    def test_parent_asking_about_one_child_gets_that_child(self):
        found = lines(self.db, self.who["otec"], "ake znamky ma kamila", TODAY)
        self.assertTrue(found[0].startswith("Známky Kamila"))
        self.assertFalse(any("Livia" in l for l in found))

    def test_point_grades_are_shown_as_the_grade_or_points(self):
        store(self.db, "zs", [item(20, "grade", "Kamila N.", "Známka - Matematika: {#1826}: 94 / 39 = 241% → 1 → 37 / 39 = 94.9% → 2"),
                              item(21, "grade", "Kamila N.", "Známka - Slovenský jazyk: 6/10")])
        found = lines(self.db, self.who["kamila"], "znamky", TODAY)[0]
        self.assertIn("Matematika: 2 (29.9.)", found)
        self.assertIn("Slovenský jazyk: 6/10 b. (29.9.)", found)

    def test_marks_are_counted_and_averaged_without_points_or_deleted_ones(self):
        store(self.db, "zs", [item(30 + n, "grade", "Kamila N.", f"Známka - Matematika: {text}") for n, text in enumerate(
            ("1", "2", "1", "{#1826}: 1 → 1 (Vstupná písomná práca)", "Zmazané: 1 (Vstupná písomná práca) → –",
             "17 / 19 = 89.5% → 2", "1", "8/10"))])
        found = lines(self.db, self.who["kamila"], "kolko jednotiek z matematiky", TODAY)[0]
        self.assertIn("[spočítané: 6 známok – 4× jednotka, 2× dvojka; priemer 8 ÷ 6 = 1,33]", found)

    def test_same_item_twice_is_kept_once(self):
        self.assertEqual(store(self.db, "zs", [item(10, "grade", "Kamila Nováková", "Známka - Informatika: 1")]), 0)

    def test_school_words(self):
        self.assertTrue(is_school_news_question("ake znamky dostala bertka"))
        self.assertFalse(is_school_news_question("bude prsat"))
        for question in ("kolko jednotiek dostala kamilka", "co ma jurko zajtra z dejepisu", "aky ma priemer"):
            self.assertTrue(is_school_news_question(question), question)

    def test_a_school_word_inside_another_word_is_not_school(self):
        from zizi_core.timetable import is_school_question
        # "prístroje" holds "troj" (a mark), "protest" holds "test".
        for q in ("kde mame hasiace pristroje?", "kde je nastroj na odvzdusnenie?", "bol tam protest"):
            self.assertFalse(is_school_news_question(q), q)
            self.assertFalse(is_school_question(q), q)
        for q in ("dostala trojku?", "ma zajtra test?", "co ma na hodine?"):
            self.assertTrue(is_school_news_question(q) or is_school_question(q), q)


class ParentalControlIsNotSchoolTest(unittest.TestCase):
    def test_a_phones_parental_control_is_not_a_school_question(self):
        from zizi_core.school import is_school_news_question
        for q in ("vyskocila mi vyzva na rodicovsku kontrolu, co mam robit?", "ako vypnem rodicovsky zamok v chrome",
                  "nastavim family link pre filipa?"):
            self.assertFalse(is_school_news_question(q), q)
        for q in ("kedy je rodicovske zdruzenie?", "kedy je rodicovska?", "co pisala ucitelka?"):
            self.assertTrue(is_school_news_question(q), q)


class TranslationIsNotSchoolTest(unittest.TestCase):
    def test_a_language_to_translate_into_is_not_the_subject(self):
        for q in ("preloz do anglictiny: zajtra ideme na vylet.", "ako sa povie po nemecky pes?"):
            self.assertFalse(is_school_news_question(q), q)
        for q in ("ake ma ulohy do anglictiny?", "co dostala z anglictiny?", "preloz mi ulohu z anglictiny"):
            self.assertTrue(is_school_news_question(q), q)


class GradeScaleTest(unittest.TestCase):
    def test_marks_are_counted_on_the_familys_scale(self):
        from zizi_core.school import _counted, scale
        self.assertIn("2× jednotka", _counted(["1", "1", "3"], "SK"))
        hungarian = _counted(["5", "5", "4"], "HU")
        self.assertIn("2× 5", hungarian)
        self.assertNotIn("päťka", hungarian)
        self.assertIn("5 je najlepšia", scale("HU")[2])
        self.assertIn("1× 10", _counted(["10", "7"], "ES"))
        self.assertIn("priemer 13,5 ÷ 2 = 6,75", _counted(["7,5", "6"], "NL"))
        self.assertIn("6 je najlepšia", scale("PL")[2])

    def test_ukrainian_marks_go_up_to_twelve(self):
        from zizi_core.school import _counted, scale
        self.assertEqual(scale("UA")[:2], (1, 12))
        self.assertIn("12 je najlepšia", scale("UA")[2])
        ukrainian = _counted(["12", "10", "11 (Тематична)", "н"], "UA")
        self.assertIn("3 známky – 1× 12, 1× 11, 1× 10", ukrainian)
        self.assertIn("priemer 33 ÷ 3 = 11,00", ukrainian)
        self.assertNotIn("12", _counted(["12"], "SK"))   # off the Slovak scale

    def test_italian_marks_count_their_half_plus_and_minus(self):
        from zizi_core.school import _counted
        italian = _counted(["8+", "7½", "6-", "7½ (orale)", "G"], "IT")
        self.assertIn("4 známky – 1× 8+, 2× 7½, 1× 6-", italian)
        self.assertIn("priemer 29 ÷ 4 = 7,25", italian)   # 8.25 + 7.5 + 7.5 + 5.75
        self.assertIn("1× 10", _counted(["10+"], "IT"))   # no higher than the scale
        self.assertNotIn("známky", _counted(["1-", "2+"], "CZ"))   # a Czech 1- is not a quarter less
        self.assertIn("1 známka", _counted(["4+", "5"], "PL"))   # nor is a Polish 4+ counted
        self.assertIn("priemer 7,8 ÷ 1 = 7,80", _counted(["7,8"], "NL"))
