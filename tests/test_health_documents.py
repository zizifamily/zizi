"""Health sources sit apart from the crisis handbooks and are found for health questions,
also when a question only names a medicine."""

import unittest

from zizi_core import connect, documents
from zizi_docs import text_chunks


class HealthDocumentsTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        documents.add_document(self.db, "Príručka Pripravení", "SME", "pripraveni.pdf",
                               [(3, None, "Pri výpadku prúdu majte baterky a zásobu vody.")])
        documents.add_document(self.db, "Nurofen pre deti 20 mg/ml perorálna suspenzia – písomná informácia",
                               "ŠÚKL", "pil-ibuprofen-deti.pdf",
                               [(2, None, "Dávkovanie: deti 3 – 6 rokov (15 – 20 kg) 5 ml trikrát denne.")], "health")

    def test_health_search_finds_leaflets_only(self):
        found = documents.search(self.db, "dávkovanie nurofenu pre deti", category="health")
        self.assertEqual([c.title[:7] for c in found], ["Nurofen"])
        self.assertEqual(documents.search(self.db, "výpadok prúdu baterky", category="health"), [])
        self.assertEqual(documents.search(self.db, "výpadok prúdu baterky")[0].title, "Príručka Pripravení")

    def test_naming_the_medicine_is_enough(self):
        found = documents.search(self.db, "Koľko Nurofenu môže Filipko", category="health", ignore={"filip"})
        self.assertEqual(len(found), 1)
        self.assertEqual(documents.search(self.db, "koľko môže Filipko spať", category="health", ignore={"filip"}), [])

    def test_a_weight_brings_the_table_by_weight(self):
        documents.add_document(self.db, "Paralen sus", "ŠÚKL", "pil-paralen.pdf", [
            (1, None, "Ako vyzerá Paralen a obsah balenia: dávkovač s piestom."),
            (2, None, "denná dávka 13 – 15 kg 180 mg paracetamolu 7,5 ml suspenzie")], "health")
        [first] = documents.search(self.db, "Koľko Paralenu môže Filipko, má 15 kg?", limit=1, category="health",
                                   ignore={"filip"})
        self.assertIn("13 – 15 kg", first.text)

    def test_a_medicine_name_makes_it_a_health_question(self):
        self.assertTrue(documents.names_a_title(self.db, "kolko nurofenu moze filipko", "health"))
        self.assertFalse(documents.names_a_title(self.db, "potrebujem informaciu o pomoci", "health"))

    def test_wikipedia_sections_become_headed_chunks_without_references(self):
        found = text_chunks("Úvod.\n\n== Liečba ==\nOdpočinok a tekutiny.\n\n== Externé odkazy ==\nweb", "Chrípka")
        self.assertEqual(found, [(None, "Chrípka", "Úvod."), (None, "Liečba", "Odpočinok a tekutiny.")])


if __name__ == "__main__":
    unittest.main()
