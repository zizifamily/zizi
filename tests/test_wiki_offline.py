"""Behaviour contracts for reading article intros out of offline Wikipedia pages."""

import unittest

try:
    from zizi_wiki.library import intro
except ImportError:  # libzim lives only in the app virtualenv
    intro = None

PAGE = """<html><body>
<table class="infobox"><tr><th>Nadmorská výška</th><td>2 654,4<sup class="reference">[1]</sup> m</td></tr>
<tr><td colspan="2"><img src="x.png"></td></tr><tr><th>Pohorie</th><td>Vysoké Tatry</td></tr></table>
<p><b>Gerlachovský štít</b> je najvyšší vrch<sup class="reference"><a>[2]</a></sup> Slovenska.<br>
Leží v <a href="#">Tatrách</a>.</p>
<table><tr><td><p>Text v tabuľke.</p></td></tr></table>
<p>Druhý odsek.</p>
<h2>História<span class="mw-editsection">[upraviť]</span></h2>
<p>Toto už nie je úvod.</p>
</body></html>"""


@unittest.skipIf(intro is None, "libzim not installed")
class IntroTest(unittest.TestCase):
    def test_lead_paragraphs_and_infobox_facts_without_references(self):
        self.assertEqual(intro(PAGE),
                         "Gerlachovský štít je najvyšší vrch Slovenska. Leží v Tatrách. Druhý odsek. "
                         "Údaje: Nadmorská výška: 2 654,4 m; Pohorie: Vysoké Tatry")


try:
    from zizi_wiki import update
except ImportError:
    update = None

LISTING = """<a href="wikipedia_sk_all_maxi_2025-11.zim">x</a> <a href="wikipedia_sk_all_maxi_2026-08.zim">x</a>
<a href="wikipedia_sk_all_maxi_2026-09.zim.torrent">x</a> <a href="wikipedia_sk_all_nopic_2026-10.zim">x</a>"""


@unittest.skipIf(update is None, "libzim not installed")
class UpdateTest(unittest.TestCase):
    def test_newest_complete_file_of_the_flavour_wins(self):
        self.assertEqual(update.latest(LISTING, "sk"), "wikipedia_sk_all_maxi_2026-08.zim")
        self.assertIsNone(update.latest(LISTING, "en"))

    def test_finished_downloads_are_adopted_and_partial_ones_are_not(self):
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        (d / "wikipedia_sk_all_maxi_2026-08.zim").write_bytes(b"")
        (d / "wikipedia_en_all_maxi_2026-08.zim.part").write_bytes(b"")
        self.assertEqual(update.adopt_local(d), {"sk": "wikipedia_sk_all_maxi_2026-08.zim"})
