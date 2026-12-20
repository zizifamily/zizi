"""Zizi's crisis handbook shown in the asker's language."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zizi_core import handbook
from zizi_core.documents import Chunk

SK = "# Výpadok\n\n## Svetlo\n\n- Majte baterku.\n- Sviečky len pod dozorom.\n\n## Voda\n\nNatočte vodu.\n"
DE = "# Stromausfall\n\n## Licht\n\n- Halten Sie eine Taschenlampe bereit.\n- Kerzen nur unter Aufsicht.\n\n## Wasser\n\nFüllen Sie Wasser ab.\n"


class LocalizeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "de").mkdir()
        (root / "p-01.md").write_text(SK, encoding="utf-8")
        (root / "de" / "p-01.md").write_text(DE, encoding="utf-8")
        (root / "de" / "manifest.json").write_text(json.dumps(
            [{"file": "p-01.md", "title": "Krisenratgeber – Stromausfall", "source": "Krisenratgeber von Zizi"}]))
        patcher = mock.patch.object(handbook, "ROOT", root)
        patcher.start()
        self.addCleanup(patcher.stop)
        handbook._sections.cache_clear()
        handbook._titles.cache_clear()

    def chunk(self, heading="Svetlo", text="Majte baterku."):
        return Chunk("Krízová príručka – Výpadok", "Krízová príručka Zizi", None, heading, text, "p-01.md")

    def test_the_same_section_in_the_askers_language(self):
        found = handbook.localize(self.chunk(), "de")
        self.assertEqual(found.heading, "Licht")
        self.assertIn("Taschenlampe", found.text)
        self.assertNotIn("- ", found.text)
        self.assertEqual(found.title, "Krisenratgeber – Stromausfall")
        self.assertEqual(found.source, "Krisenratgeber von Zizi")

    def test_slovak_and_untranslated_stay_as_they_are(self):
        chunk = self.chunk()
        self.assertIs(handbook.localize(chunk, "sk"), chunk)
        self.assertIs(handbook.localize(chunk, "pl"), chunk)
        self.assertEqual(handbook.localize(self.chunk(heading="Iné"), "de").heading, "Iné")
        family_doc = Chunk("Návod ku kotlu", "rodina", 3, "Svetlo", "…", None)
        self.assertIs(handbook.localize(family_doc, "de"), family_doc)

    def test_no_slovak_text_for_a_member_speaking_another_language(self):
        self.assertEqual(handbook.localized([self.chunk()], "pl"), [])
        self.assertEqual(handbook.localized([self.chunk()], "sk"), [self.chunk()])
        own = Chunk("Rodinný návod", "rodina", 1, "Svetlo", "…", "nas-kotol.pdf")
        self.assertEqual(handbook.localized([own], "pl"), [own])

    def test_a_translation_with_other_headings_is_not_used(self):
        (handbook.ROOT / "de" / "p-01.md").write_text("# Stromausfall\n\n## Licht\n\nText.\n", encoding="utf-8")
        handbook._sections.cache_clear()
        self.assertEqual(handbook.localize(self.chunk(), "de").heading, "Svetlo")

    def test_two_pieces_of_one_section_are_shown_once(self):
        found = handbook.localized([self.chunk(text="Majte baterku."), self.chunk(text="Sviečky len pod dozorom."),
                                    self.chunk(heading="Voda", text="Natočte vodu.")], "de")
        self.assertEqual([c.heading for c in found], ["Licht", "Wasser"])


class TranslationsTest(unittest.TestCase):
    """Every translation of Zizi's own handbook matches the Slovak original section by section."""

    def test_translations_match_the_original(self):
        root = Path(handbook.__file__).resolve().parents[1] / "content" / "krizova-prirucka"
        original = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        for manifest in root.glob("*/manifest.json"):
            lang = manifest.parent.name
            items = json.loads(manifest.read_text(encoding="utf-8"))
            with self.subTest(lang=lang):
                self.assertEqual([i["file"] for i in items], [i["file"] for i in original])
                for item in original:
                    sk = (root / item["file"]).read_text(encoding="utf-8")
                    other = (manifest.parent / item["file"]).read_text(encoding="utf-8")
                    heads = lambda text: re.findall(r"^#{1,4} ", text, re.M)
                    self.assertEqual(heads(other), heads(sk), item["file"])
                    for url in re.findall(r"https?://\S+", sk):
                        self.assertIn(url.rstrip(").,"), other, item["file"])


if __name__ == "__main__":
    unittest.main()
