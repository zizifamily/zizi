"""Behaviour contracts for offline reference documents, on a synthetic handbook."""

import unittest

from zizi_core import connect
from zizi_core.documents import add_document, is_preparedness_question, search

try:
    from zizi_docs import chunks
except ImportError:  # pypdf lives only in the app virtualenv
    chunks = None


class DocumentSearchTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        add_document(self.db, "Príručka", "Vydavateľ, 2026", "prirucka.pdf", [
            (3, "Časť 2: Výpadok elektriny", "Pri výpadku prúdu vypnite spotrebiče a použite čelovku."),
            (4, "Časť 3: Voda", "Majte 3 až 5 litrov vody na osobu a deň."),
            (5, None, "Prúd ako slovo v inom kontexte, rieka a jej prúd."),
        ])

    def test_chunk_matching_most_of_the_question_comes_first_with_its_page(self):
        found = search(self.db, "Čo robiť pri výpadku prúdu?")
        self.assertEqual(found[0].page, 3)
        self.assertIn("(Vydavateľ, 2026, s. 3)", found[0].line())

    def test_unrelated_question_finds_nothing(self):
        self.assertEqual(search(self.db, "Kto vyhral futbal?"), [])

    def test_reimport_replaces_the_document(self):
        add_document(self.db, "Príručka", "Vydavateľ, 2027", "prirucka.pdf", [(1, None, "Nová voda verzia.")])
        self.assertEqual([c.source for c in search(self.db, "voda")], ["Vydavateľ, 2027"])

    def test_long_case_ending_still_finds_the_base_form(self):
        add_document(self.db, "ORS", "Výrobca", "ors.html", [(None, None, "Rehydratačný roztok riedime podľa návodu.")],
                     category="health")
        found = search(self.db, "Ako pripraviť rehydratačného roztoku?", category="health")
        self.assertEqual([c.title for c in found], ["ORS"])

    def test_preparedness_words_trigger_the_lookup(self):
        self.assertTrue(is_preparedness_question("co robit pri vypadku prudu"))
        self.assertTrue(is_preparedness_question("kolko vody mame mat v zasobe"))
        self.assertFalse(is_preparedness_question("kto bol stefanik"))

    def test_war_terror_and_crisis_mind_words_trigger_the_lookup(self):
        for question in ("co robit ked zaznie vzdusny poplach", "nasiel som trosky dronu", "musim narukovat pri mobilizacii",
                         "ako upokojit dieta po utoku strelca", "ake je cislo na linku dovery"):
            self.assertTrue(is_preparedness_question(question), question)


@unittest.skipIf(chunks is None, "pypdf not installed")
class PdfChunkTest(unittest.TestCase):
    def test_cards_become_one_chunk_each_and_parts_head_their_pages(self):
        pages = ["ÚVOD Text úvodu.",
                 "PRÍRUČKA KARTIČKA P02-01 ULOŽTE SI Signály sirén. KARTIČKA P02-02 ULOŽTE SI Dôležité čísla.",
                 "PRÍRUČKA PRIPRAVENÍ · ČASŤ 2 Z 14 VÝPADOK ELEKTRINY Pri výpa-\ndku prúdu…"]
        found = chunks(pages)
        self.assertEqual([c[1] for c in found[1:3]], ["Kartička P02-01", "Kartička P02-02"])
        self.assertEqual(found[3][0], 3)
        self.assertTrue(found[3][1].startswith("Časť 2: Výpadok elektriny"))
        self.assertIn("výpadku", found[3][2])


@unittest.skipIf(chunks is None, "pypdf not installed")
class MarkdownGuideTest(unittest.TestCase):
    def test_sections_head_chunks_without_list_marks_and_sources_are_left_out(self):
        from zizi_docs import markdown_chunks
        found = markdown_chunks("# Povodeň\n\n## Keď voda stúpa\n\n- Choďte **vyššie**.\n- Nie do pivnice.\n\n"
                                "## Zdroje\n\n- https://www.minv.sk\n", "Príručka – Povodeň")
        self.assertEqual(found, [(None, "Keď voda stúpa", "Choďte vyššie. Nie do pivnice.")])

    def test_own_guide_manifest_reads_files_next_to_it_with_its_own_source(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        import zizi_docs
        db = connect(":memory:")
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "povoden.md").write_text("## Keď voda stúpa\n\n- Choďte vyššie.\n", encoding="utf-8")
            manifest = Path(folder, "manifest.json")
            manifest.write_text(json.dumps([{"file": "povoden.md", "title": "Príručka – Povodeň",
                                             "source": "Naša príručka, 2026"}]), encoding="utf-8")
            with mock.patch.object(zizi_docs, "connect", return_value=db):
                zizi_docs.import_manifest(manifest, "preparedness")
                zizi_docs.import_manifest(manifest, "preparedness")
        self.assertEqual([c.source for c in search(db, "kam ísť keď voda stúpa")], ["Naša príručka, 2026"])
