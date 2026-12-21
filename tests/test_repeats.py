"""An answer written again after a tool reaches the family once."""

import unittest

from zizi_app.hermes import Repeats

ANSWER = "V dome sú dva hasiace prístroje. Prvý je v špajzi.\n\n/dom/foto/17\n/dom/foto/18"


def stream(r: Repeats, text: str, size: int = 7) -> str:
    return "".join(r.text(text[i:i + size]) for i in range(0, len(text), size))


class RepeatsTest(unittest.TestCase):
    def test_the_same_answer_after_a_tool_is_dropped(self):
        r = Repeats()
        shown = stream(r, ANSWER)
        r.tool()                                   # zizi_find, found nothing
        shown += stream(r, "\n\n" + ANSWER)
        self.assertEqual(shown, ANSWER)

    def test_only_what_is_new_follows(self):
        r = Repeats()
        shown = stream(r, ANSWER)
        r.tool()
        shown += stream(r, ANSWER + " Druhý je v detskej izbe.")
        self.assertEqual(shown, ANSWER + "\n\nDruhý je v detskej izbe.")

    def test_a_different_answer_after_a_tool_is_shown_whole(self):
        r = Repeats()
        shown = stream(r, "Pozriem sa do pamäte.")
        r.tool()
        shown += stream(r, " Prvý je v špajzi.")
        self.assertEqual(shown, "Pozriem sa do pamäte. Prvý je v špajzi.")

    def test_a_tool_before_any_words_changes_nothing(self):
        r = Repeats()
        r.tool()
        self.assertEqual(stream(r, ANSWER), ANSWER)


if __name__ == "__main__":
    unittest.main()
