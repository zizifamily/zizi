"""Behaviour contracts for what each member may do on the web, on a synthetic family."""

import unittest
from datetime import date

from zizi_core import add_member, connect, link_identity, resolve
from zizi_core.policy import WEB_FULL, WEB_NONE, WEB_SEARCH, allows, child_guidance, web_access

TODAY = date(2026, 10, 25)


class WebPolicyTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        link_identity(self.db, add_member(self.db, "Otec", "parent"), "cli", "otec")
        for name, born in (("Male", "2019-03-01"), ("Stredne", "2014-01-10"), ("Velke", "2011-10-25"),
                           ("Nezname", None)):
            link_identity(self.db, add_member(self.db, name, "child"), "cli", name.lower())
            self.db.execute("UPDATE members SET birth_date = ? WHERE name = ?", (born, name))

    def level(self, who):
        return web_access(self.db, resolve(self.db, "cli", who), TODAY)

    def test_web_widens_with_age(self):
        self.assertEqual(self.level("male"), WEB_NONE)        # 7
        self.assertEqual(self.level("stredne"), WEB_SEARCH)   # 12
        self.assertEqual(self.level("velke"), WEB_FULL)       # 15 today
        self.assertEqual(self.level("otec"), WEB_FULL)

    def test_parents_can_move_the_age_limits(self):
        from zizi_core import settings
        settings.put(self.db, {"web.from_age": 6, "web.pages_from_age": 12})
        self.assertEqual(self.level("male"), WEB_SEARCH)      # 7
        self.assertEqual(self.level("stredne"), WEB_FULL)     # 12

    def test_unknown_age_or_speaker_gets_no_web(self):
        self.assertEqual(self.level("nezname"), WEB_NONE)
        self.assertEqual(web_access(self.db, None, TODAY), WEB_NONE)

    def test_room_device_never_opens_pages(self):
        link_identity(self.db, 1, "app", "kuchyna", assurance="medium")
        self.assertEqual(web_access(self.db, resolve(self.db, "app", "kuchyna"), TODAY), WEB_SEARCH)

    def test_search_only_allows_search_but_not_pages(self):
        self.assertTrue(allows(WEB_SEARCH, "web_search"))
        self.assertFalse(allows(WEB_SEARCH, "web_extract"))
        self.assertFalse(allows(WEB_NONE, "web_search"))
        self.assertTrue(allows(WEB_NONE, "zizi_find"))

    def test_child_is_addressed_by_age_and_parent_is_not(self):
        lines = child_guidance(self.db, resolve(self.db, "cli", "male"), TODAY)
        self.assertIn("(7 r.)", lines[0])
        self.assertTrue(any("nevyhľadávaj" in line for line in lines))
        self.assertEqual(child_guidance(self.db, resolve(self.db, "cli", "otec"), TODAY), [])
