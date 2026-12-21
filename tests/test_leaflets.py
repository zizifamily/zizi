"""Official leaflets of the family's own country: the list, the download, and their use in answers."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import zizi_leaflets
from zizi_core import connect, documents, holidays, leaflets, settings

SLOVAK = [{"item": "pil-ibuprofen-deti.pdf", "title": "Nurofen pre deti 20 mg/ml (ibuprofén, suspenzia)",
           "publisher": "ŠÚKL", "source_url": "https://example.org/sk/nurofen.pdf", "format": "pdf"},
          {"item": "pil-paracetamol-capiky.pdf", "title": "Paralen 100 čapíky (paracetamol)",
           "publisher": "ŠÚKL", "source_url": "https://example.org/sk/paralen.pdf", "format": "pdf"}]
GERMAN = [{"item": "pil-ibuprofen-deti.pdf", "product": "Kinderfiebersaft 20 mg/ml Suspension",
           "substance": "Ibuprofen", "same": False, "otc": True, "url": "https://example.org/de/saft.txt",
           "format": "txt", "publisher": "Hersteller (Gebrauchsinformation)"},
          {"item": "pil-paracetamol-capiky.pdf", "missing": "no 100 mg suppository marketed"}]
LEAFLET = ("Was ist der Saft\nEin Mittel gegen Fieber und Schmerzen.\n"
           "== Wie ist der Saft einzunehmen ==\nDosierung: Kinder 10 – 15 kg: 2,5 ml dreimal täglich. "
           "Kinder 16 – 20 kg: 5 ml dreimal täglich.\n== Nebenwirkungen ==\nSelten Bauchschmerzen.\n")


class ListAndDownloadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        content = self.root / "content"
        content.mkdir()
        (content / "sk.json").write_text(json.dumps(SLOVAK), encoding="utf-8")
        (content / "de.json").write_text(json.dumps(GERMAN), encoding="utf-8")
        for name, value in (("CONTENT", content), ("FOLDER", self.root / "data")):
            patcher = mock.patch.object(zizi_leaflets, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.conn = connect(":memory:")

    def test_the_country_list_names_the_local_product_and_the_slovak_one(self):
        self.assertEqual(zizi_leaflets.countries(), ["DE", "SK"])
        [entry] = zizi_leaflets.entries("DE")
        self.assertEqual(entry["file"], "de--pil-ibuprofen-deti.txt")
        self.assertIn("Kinderfiebersaft", entry["title"])
        self.assertIn("na Slovensku obdobne Nurofen pre deti 20 mg/ml", entry["title"])
        self.assertEqual([e["file"] for e in zizi_leaflets.entries("SK")],
                         ["pil-ibuprofen-deti.pdf", "pil-paracetamol-capiky.pdf"])
        self.assertEqual(zizi_leaflets.entries("FR"), [])

    def test_word_leaflets_are_kept_as_text_and_prescription_is_said(self):
        hungarian = [{"item": "pil-ibuprofen-deti.pdf", "product": "Gyermek szirup", "substance": "ibuprofén",
                      "same": False, "otc": False, "url": "https://example.org/hu/a.doc", "format": "doc"}]
        (zizi_leaflets.CONTENT / "hu.json").write_text(json.dumps(hungarian), encoding="utf-8")
        [entry] = zizi_leaflets.entries("HU")
        self.assertEqual(entry["file"], "hu--pil-ibuprofen-deti.txt")
        self.assertIn("len na lekársky predpis", entry["title"])

    def test_sync_downloads_imports_and_remembers_the_day(self):
        settings.put(self.conn, {holidays.COUNTRY: "DE"})
        self.assertTrue(zizi_leaflets.due(self.conn, date.today()))

        def download(url, target, fmt=""):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(LEAFLET, encoding="utf-8")

        def store(conn, path, title, source, category):
            return documents.add_document(conn, title, source, path.name, [(None, None, path.read_text())], category)

        with mock.patch.object(zizi_leaflets, "_download", side_effect=download) as fetched, \
                mock.patch("zizi_docs.import_file", side_effect=store):
            # the two Slovak leaflets (searched in Slovak) and the German one
            self.assertEqual(zizi_leaflets.sync(self.conn, pause=0, log=lambda _: None), 3)
            self.assertEqual(zizi_leaflets.sync(self.conn, pause=0, log=lambda _: None), 0)
        self.assertEqual(fetched.call_count, 3)
        self.assertIn("de--pil-ibuprofen-deti.txt", zizi_leaflets.imported(self.conn))
        self.assertFalse(zizi_leaflets.due(self.conn, date.today()))

    def test_an_unreachable_leaflet_is_tried_again_another_day(self):
        settings.put(self.conn, {holidays.COUNTRY: "DE"})
        with mock.patch.object(zizi_leaflets, "_download", side_effect=OSError):
            self.assertEqual(zizi_leaflets.sync(self.conn, pause=0, log=lambda _: None), 0)
        self.assertFalse(zizi_leaflets.due(self.conn, date.today()))
        self.assertTrue(zizi_leaflets.due(self.conn, date.fromordinal(date.today().toordinal() + 1)))


class LocalLeafletTest(unittest.TestCase):
    def setUp(self):
        from zizi_docs import text_chunks
        self.conn = connect(":memory:")
        documents.add_document(self.conn, SLOVAK[0]["title"], "ŠÚKL", "pil-ibuprofen-deti.pdf",
                               [(2, None, "Dávkovanie: deti 10 – 15 kg 2,5 ml trikrát denne.")], "health")
        documents.add_document(self.conn, "Kinderfiebersaft 20 mg/ml (Ibuprofen) – leták DE", "Hersteller",
                               "de--pil-ibuprofen-deti.txt", text_chunks(LEAFLET, "Kinderfiebersaft"), "health")

    def found(self):
        return documents.search(self.conn, "koľko nurofenu pre deti 15 kg", category="health")

    def test_abroad_the_dosage_comes_from_the_local_leaflet(self):
        settings.put(self.conn, {holidays.COUNTRY: "DE"})
        lines = leaflets.local_lines(self.conn, self.found(), "koľko nurofenu pre deti 15 kg",
                                     "Wie viel Fiebersaft darf mein Kind mit 15 kg?")
        self.assertIn("krajine rodiny", lines[0])
        self.assertIn("Kinder 10 – 15 kg: 2,5 ml", lines[1])
        self.assertIn("Kinderfiebersaft", lines[1])

    def test_at_home_in_slovakia_nothing_is_added(self):
        settings.put(self.conn, {holidays.COUNTRY: "SK"})
        self.assertEqual(leaflets.local_lines(self.conn, self.found(), "koľko nurofenu", "koľko nurofenu"), [])

    def test_a_country_without_the_leaflet_adds_nothing(self):
        settings.put(self.conn, {holidays.COUNTRY: "PL"})
        self.assertEqual(leaflets.local_lines(self.conn, self.found(), "koľko nurofenu", "ile nurofenu"), [])


class NoSlovakTextInOtherLanguagesTest(unittest.TestCase):
    def chunk(self, file):
        return documents.Chunk("t", "s", None, None, "text", file)

    def test_who_gets_which_health_source(self):
        leaflet = next(iter(leaflets.slovak_leaflets()))
        article = self.chunk("wiki-chripka.html")
        self.assertTrue(leaflets.shown(article, "sk", "DE"))
        self.assertFalse(leaflets.shown(article, "de", "DE"))
        self.assertFalse(leaflets.shown(article, "hu", "SK"))
        self.assertFalse(leaflets.shown(self.chunk(leaflet), "de", "DE"))
        self.assertTrue(leaflets.shown(self.chunk(leaflet), "hu", "SK"))   # the packs sold in Slovakia
        self.assertTrue(leaflets.shown(self.chunk("de--" + leaflet), "de", "DE"))


class CountryListsTest(unittest.TestCase):
    """The real lists in content/leaflets: one entry per Slovak item, official https links."""

    def test_every_country_list_follows_the_slovak_one(self):
        slovak = [i["item"] for i in json.loads((zizi_leaflets.CONTENT / "sk.json").read_text(encoding="utf-8"))]
        self.assertLessEqual({"NL", "IT", "BR", "UA"}, set(zizi_leaflets.countries()))
        for cc in zizi_leaflets.countries():
            items = json.loads((zizi_leaflets.CONTENT / f"{cc.lower()}.json").read_text(encoding="utf-8"))
            with self.subTest(cc=cc):
                self.assertEqual([i["item"] for i in items], slovak)
                for item in items:
                    if not item.get("missing"):
                        self.assertTrue((item.get("url") or item.get("source_url", "")).startswith("https://"),
                                        item["item"])


if __name__ == "__main__":
    unittest.main()
