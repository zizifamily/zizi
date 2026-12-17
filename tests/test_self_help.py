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
        self.assertIn("Pridať zariadenie", text)
        self.assertIn("https://abc123.zizifamily.com", text)
        self.assertIn("nie je v App Store", text)

    def test_other_questions_get_nothing(self):
        for question in ("Aké bude zajtra počasie?", "Koľko stupňov je v obývačke?", "Zapamätaj si, že Filip má klavír."):
            self.assertEqual(self_help.lines(question), [], question)

    def test_a_child_is_sent_to_a_parent(self):
        child = Identity(member_id=3, name="Filip", role="child", assurance="high")
        self.assertIn("rodič", self_help.lines("Ako si dám Zizi na tablet?", child)[-1])

    def test_a_short_follow_up_keeps_the_guide(self):
        earlier = ["Ako mám Filipovi dať Zizi na telefón?"]
        for again in ("Skús ešte raz?", "A aký odkaz?"):
            text = " ".join(self_help.lines(again, earlier=earlier))
            self.assertIn("Pridať zariadenie", text, again)
            self.assertIn("hermes", text, again)   # the header forbids terminal and hermes advice

    def test_a_new_topic_after_a_zizi_question_gets_nothing(self):
        earlier = ["Ako mám Filipovi dať Zizi na telefón?"]
        self.assertEqual(self_help.lines("Aké bude zajtra počasie v meste, kam ideme na výlet s celou rodinou a babkou?",
                                         earlier=earlier), [])
        self.assertEqual(self_help.lines("Skús ešte raz?"), [])


if __name__ == "__main__":
    unittest.main()
