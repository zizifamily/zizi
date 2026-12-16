"""Behaviour contracts for the structured family context, on a synthetic family."""

import unittest
from datetime import date, datetime

from zizi_core import add_member, connect, forget, link_identity, remember, resolve
from zizi_core.family import (gone_line, named_lines, now_line, preferences, records, roster, section_lines, stable_lines,
                              stable_section, upcoming_birthdays)
from zizi_core.importer import apply

PROV = {"source": "test", "verification": "USER_PROVIDED_UNVERIFIED", "updated_at": "2026-10-23"}


def member(rid, name, role, nick, relation):
    return {"id": rid, "name": name, "role": role, "display_name": nick, "relation": relation, "scope": "shared", **PROV}


PACKAGE = {
    "package": "test-family",
    "family_members": [member("M1", "Otec", "parent", "Tato", "otec"), member("M2", "Mama", "parent", "Mamka", "mama"),
                       member("M3", "Dieta", "child", "Dietatko", "dcéra"), member("M4", "Brat", "child", "Bracek", "syn")],
    "family_preferences": [
        {"id": "P1", "topic": "jazyk", "value": "po slovensky", "scope": "shared", **PROV},
        {"id": "P2", "member": "Otec", "topic": "štýl", "value": "stručne", "scope": "private", "owner": "Otec", **PROV},
    ],
    "family_interests": [
        {"id": "I1", "member": "Dieta", "interest": "kreslenie", "category": "personal", "scope": "private",
         "owner": "Dieta", **PROV},
    ],
    "household_assets": [
        {"id": "A1", "name": "Termostat v obývačke", "category": "kúrenie", "allowed_operations": [], "scope": "shared", **PROV},
        {"id": "A2", "name": "Závlaha", "category": "záhrada", "allowed_operations": [], "scope": "shared", **PROV},
    ],
    "family_events": [
        {"id": "E1", "title": "Narodeniny babky", "date": "1950-11-10", "recurrence": "yearly", "scope": "shared", **PROV},
        {"id": "E2", "title": "Výlet", "date": "2026-01-05", "scope": "shared", **PROV},
    ],
}


class FamilyContextTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        link_identity(self.db, add_member(self.db, "Otec", "parent"), "cli", "otec")
        apply(self.db, PACKAGE, resolve(self.db, "cli", "otec"))
        for name in ("Mama", "Dieta", "Brat"):
            link_identity(self.db, self.db.execute("SELECT id FROM members WHERE name = ?", (name,)).fetchone()[0],
                          "cli", name.lower())
        link_identity(self.db, 1, "voice", "otec", assurance="medium")
        self.who = {name: resolve(self.db, "cli", name) for name in ("otec", "mama", "dieta", "brat")}

    def test_stable_lines_round_trip_through_a_stored_prompt(self):
        fact, _ = remember(self.db, self.who["otec"], "Pes sa volá Bimbo.", "shared")
        lines = stable_lines(self.db, self.who["otec"], date(2026, 6, 1), all_facts_up_to=20)
        self.assertEqual(lines[0], "Hovorí: Tato (rodič).")
        self.assertIn(fact.line(), lines)
        self.assertTrue(any("stručne" in line for line in lines))
        prompt = f"Úvod\n\n{stable_section(lines)}\n\n# Hermes runtime environment\nModel: x"
        self.assertEqual(section_lines(prompt), lines)
        self.assertIsNone(section_lines("Úvod bez rodiny"))

    def test_a_fact_deleted_since_the_start_is_marked_as_no_longer_valid(self):
        fact, _ = remember(self.db, self.who["otec"], "Pes sa volá Bimbo.", "shared")
        start = stable_lines(self.db, self.who["otec"], date(2026, 6, 1), all_facts_up_to=20)
        self.assertEqual(gone_line(start, start), [])
        forget(self.db, self.who["otec"], fact.id)
        now = stable_lines(self.db, self.who["otec"], date(2026, 6, 1), all_facts_up_to=20)
        self.assertIn(fact.line(), gone_line(start, now)[0])

    def test_facts_stay_out_of_the_stable_lines_when_memory_is_too_big_to_show_whole(self):
        remember(self.db, self.who["otec"], "Pes sa volá Bimbo.", "shared")
        self.assertFalse(any("Bimbo" in l for l in stable_lines(self.db, self.who["otec"], date(2026, 6, 1), 0)))

    def test_roster_uses_home_names_and_relations(self):
        self.assertEqual(roster(self.db), "Rodina: Tato (otec), Mamka (mama), Dietatko (dcéra), Bracek (syn).")

    def test_a_name_heard_slightly_wrong_is_tied_to_the_member_and_their_gender(self):
        self.assertEqual(named_lines(self.db, "Koľko má Mamko rokov?"),
                         ["„Mamko“ v otázke je Mamka (mama), žena: hovor o nej v ženskom rode."])
        self.assertEqual(named_lines(self.db, "A čo Bracel?"),
                         ["„Bracel“ v otázke je Bracek (syn), muž: hovor o ňom v mužskom rode."])
        self.assertEqual(named_lines(self.db, "A čo Bracekovi?"), [])
        self.assertEqual(named_lines(self.db, "Koľko je hodín?"), [])

    def test_speaker_gets_family_rules_and_own_private_preferences_only(self):
        self.assertEqual(len(preferences(self.db, self.who["otec"])), 2)
        self.assertTrue(any("stručne" in p for p in preferences(self.db, self.who["otec"])))
        for other in (self.who["mama"], self.who["dieta"], resolve(self.db, "voice", "otec")):
            self.assertEqual([p for p in preferences(self.db, other) if "stručne" in p], [])

    def test_records_matching_the_message_are_shown_with_their_status(self):
        found = records(self.db, self.who["dieta"], "aké zariadenia na kúrenie máme?", today=date(2026, 6, 1))
        self.assertEqual(found, ["Zariadenie: Termostat v obývačke (kúrenie); Zizi ho neovláda [neoverené]"])
        self.assertEqual(records(self.db, self.who["dieta"], "čo je na obed?", today=date(2026, 6, 1)), [])

    def test_child_private_record_is_hidden_from_sibling_but_not_from_parent(self):
        self.assertEqual(records(self.db, self.who["brat"], "čo rada kreslí?", today=date(2026, 6, 1)), [])
        self.assertTrue(any("kreslenie" in r for r in records(self.db, self.who["mama"], "kreslenie",
                                                                 today=date(2026, 6, 1))))

    def test_yearly_event_in_the_next_month_is_shown_unasked(self):
        found = records(self.db, self.who["brat"], "ahoj", today=date(2026, 10, 23))
        self.assertEqual([r for r in found if "babky" in r], ["Udalosť: Narodeniny babky, 1950-11-10 (každý rok) [neoverené]"])
        self.assertFalse(any("Výlet" in r for r in found))


class NowLineTest(unittest.TestCase):
    def test_date_is_spelled_out_in_slovak(self):
        self.assertEqual(now_line(datetime(2026, 10, 25, 19, 5)), "Teraz je nedeľa 25. októbra 2026, 19:05.")


class BirthdayTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        add_member(self.db, "Otec", "parent")
        add_member(self.db, "Dieta", "child")
        self.db.execute("UPDATE members SET birth_date = '2022-12-27' WHERE name = 'Dieta'")

    def test_roster_carries_computed_age(self):
        self.assertEqual(roster(self.db, date(2026, 10, 25)), "Rodina: Otec (rodič), Dieta (dieťa, nar. 27.12.2022, 3 r.).")

    def test_next_birthdays_come_in_order_with_days_left(self):
        self.db.execute("UPDATE members SET birth_date = '1977-07-31' WHERE name = 'Otec'")
        self.assertEqual(upcoming_birthdays(self.db, date(2026, 10, 25)),
                         ["Najbližšie narodeniny: Dieta 27.12. (o 63 dní, bude mať 4 r.), "
                          "potom Otec 31.7. (o 279 dní, bude mať 50 r.)."])
        self.assertIn("(dnes, bude mať 4 r.)", upcoming_birthdays(self.db, date(2026, 12, 27))[0])
