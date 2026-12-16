"""Tréner: parents teach Zizi anything, children see only what is for the family, Zizi gets the
lessons a question is about with links to their photos."""

import unittest

from zizi_core import add_member, connect, link_identity, resolve
from zizi_core import home_guide as hg


class HomeGuideTest(unittest.TestCase):
    def setUp(self):
        db = connect(":memory:")
        link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
        link_identity(db, add_member(db, "Dieta", "child"), "cli", "dieta")
        self.otec, self.dieta, self.db = resolve(db, "cli", "otec"), resolve(db, "cli", "dieta"), db

    def add(self, **fields):
        return hg.save(self.db, self.otec, {"title": "Hlavný uzáver vody", "category": "Dom",
                                            "location": "pivnica, za práčkou", "steps": "otočiť doprava", **fields})

    def test_only_parents_write(self):
        with self.assertRaises(PermissionError):
            hg.save(self.db, self.dieta, {"title": "x", "category": "Dom"})
        item = self.add()
        with self.assertRaises(PermissionError):
            hg.remove(self.db, self.dieta, item)

    def test_children_do_not_see_parents_items_or_their_photos(self):
        self.add()
        meds = self.add(title="Lieky", category="Zdravie a lieky", location="horná skrinka", visibility="parents")
        photo = hg.add_photo(self.db, self.otec, meds, "a.jpg")
        self.assertEqual([i["title"] for i in hg.items(self.db, self.dieta)], ["Hlavný uzáver vody"])
        self.assertIsNone(hg.photo_file(self.db, self.dieta, photo))
        self.assertEqual(hg.photo_file(self.db, self.otec, photo), "a.jpg")

    def test_zizi_gets_the_asked_item_with_photo_links(self):
        item = self.add()
        photo = hg.add_photo(self.db, self.otec, item, "a.jpg", "detail páky")
        self.add(title="Hlavný istič", category="Dom", location="garáž")
        lines = hg.lines(self.db, self.dieta, "Kde sa vypína voda?")
        self.assertEqual(len(lines), 3)   # heading, the lesson, the emergency numbers
        self.assertIn("Hlavný uzáver vody (Dom) – kde: pivnica, za práčkou – postup: otočiť doprava", lines[1])
        self.assertIn(f"/dom/foto/{photo}", lines[1])
        self.assertIn("Hlavný istič", hg.lines(self.db, self.otec, "vypadol prúd, čo mám robiť?")[1])

    def test_unwritten_house_question_says_nothing_is_written(self):
        self.assertIn("zatiaľ nič nie je", hg.lines(self.db, self.otec, "Kde je hasiaci prístroj?")[0])
        self.assertEqual(hg.lines(self.db, self.otec, "Kde je Paríž?"), [])

    def test_anything_can_be_taught_under_the_parents_own_topic(self):
        hg.save(self.db, self.otec, {"title": "Babkine buchty", "category": "Recepty od babky",
                                     "notes": "Tvarohové buchty pečieme vždy v nedeľu, 180 stupňov 25 minút."})
        lines = hg.lines(self.db, self.dieta, "Ako dlho sa pečú buchty?")
        self.assertIn("Babkine buchty (Recepty od babky) – Tvarohové buchty pečieme vždy v nedeľu", lines[1])
        self.assertEqual(hg.items(self.db, self.otec)[0]["topic"], "Recepty od babky")

    def test_walk_through_marks_written_steps(self):
        item = self.add(guide_key="water_main")
        steps = {g["key"]: g["item_id"] for g in hg.guide(self.db, self.otec)}
        self.assertEqual(steps["water_main"], item)
        self.assertIsNone(steps["gas_valve"])


if __name__ == "__main__":
    unittest.main()
