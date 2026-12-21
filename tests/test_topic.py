"""Whether a message is about school is the model's reading, with the message before it."""

import unittest

from zizi_core import topic


class AboutSchoolTest(unittest.TestCase):
    def setUp(self):
        topic._CACHE.clear()
        self.asked = []

    def ask(self, answer):
        def ask(system, user):
            self.asked.append(user)
            return answer
        return ask

    def test_the_models_reading_decides(self):
        self.assertFalse(topic.about_school("Odpovedz po anglicky", "Horí!", ask=self.ask("NO")))
        self.assertIn("Earlier message: Horí!", self.asked[0])
        self.assertTrue(topic.about_school("A čo Bertka?", "Aké úlohy má Kamilka?", ask=self.ask("YES.")))

    def test_the_same_message_asks_once(self):
        topic.about_school("Aký má priemer?", ask=self.ask("YES"))
        topic.about_school("Aký má priemer?", ask=self.ask("NO"))
        self.assertEqual(len(self.asked), 1)

    def test_no_answer_leaves_it_to_the_words(self):
        def down(system, user):
            raise OSError("Ollama down")
        self.assertIsNone(topic.about_school("Kde je taška?", ask=down))
        self.assertIsNone(topic.about_school("Kde je taška?", ask=self.ask("Maybe")))
        self.assertEqual(len(topic._CACHE), 0)


if __name__ == "__main__":
    unittest.main()
