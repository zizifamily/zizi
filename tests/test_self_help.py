"""Questions about Zizi herself get the real guide, not an invented app store or port."""

import unittest
from unittest import mock

from zizi_core import self_help
from zizi_core.identity import Identity


class SelfHelpTest(unittest.TestCase):
    def test_a_new_phone_gets_pairing_and_this_zizis_address(self):
        with mock.patch.object(self_help, "address", lambda: "https://abc123.zizifamily.com"):
            found = self_help.lines("Ako mám Filipovi dať Zizi na telefón?")
        text = " ".join(found)
        self.assertIn("+ Zariadenie", text)
        self.assertIn("https://abc123.zizifamily.com", text)
        self.assertIn("nie je v App Store", text)

    def test_other_questions_get_nothing(self):
        for question in ("Aké bude zajtra počasie?", "Koľko stupňov je v obývačke?", "Zapamätaj si, že Filip má klavír."):
            self.assertEqual(self_help.lines(question), [], question)

    def test_a_child_is_sent_to_a_parent(self):
        child = Identity(member_id=3, name="Filip", role="child", assurance="high")
        self.assertIn("rodič", self_help.lines("Ako si dám Zizi na tablet?", child)[-1])


if __name__ == "__main__":
    unittest.main()
