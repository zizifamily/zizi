"""Behaviour contracts for recognising which offline collections a question needs."""

import unittest

from zizi_core.knowledge import topics


class TopicTest(unittest.TestCase):
    def test_everyday_questions_find_their_topic(self):
        self.assertEqual(topics("ako osetrit popaleninu od horucej vody"), ["health"])
        self.assertEqual(topics("pracka nevypusta vodu, co s tym"), ["repair"])
        self.assertIn("garden", topics("kedy sadit cesnak"))
        self.assertIn("health", topics("dieta ma teplotu 39, co robit"))

    def test_small_talk_needs_no_collection(self):
        self.assertEqual(topics("ahoj zizi, ako sa mas"), [])
        self.assertEqual(topics("kto bol stefanik"), [])
