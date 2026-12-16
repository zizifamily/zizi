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


@unittest.skipIf(update is None, "libzim not installed")
class ChoiceTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_family_picks_languages_and_sizes(self):
        self.assertEqual(update.chosen(self.dir), update.DEFAULT_CHOICE)
        update.choose(self.dir, {"cs": "nopic", "en": "mini"}, ["health"])
        self.assertEqual(update.chosen(self.dir), {"wikipedia": {"cs": "nopic", "en": "mini"}, "packs": ["health"]})
        self.assertEqual(update.latest(LISTING, "sk", "nopic"), "wikipedia_sk_all_nopic_2026-10.zim")
        for wrong in (({"sk": "huge"}, []), ({"sk": "maxi"}, ["games"]), ({"../x": "maxi"}, [])):
            with self.assertRaises(ValueError):
                update.choose(self.dir, *wrong)

    def test_another_size_replaces_the_old_file_even_if_older(self):
        from unittest import mock
        (self.dir / "wikipedia_sk_all_maxi_2026-08.zim").write_bytes(b"")
        update._set_current(self.dir, {"sk": "wikipedia_sk_all_maxi_2026-08.zim"})
        update.choose(self.dir, {"sk": "nopic"}, [])
        fetched = []
        with mock.patch.object(update, "_get", lambda url: LISTING.encode()), \
             mock.patch.object(update, "download", lambda name, d: fetched.append(name)):
            update._update(self.dir, check_only=False)
        self.assertEqual(fetched, ["wikipedia_sk_all_nopic_2026-10.zim"])
        self.assertEqual(update.current(self.dir), {"sk": "wikipedia_sk_all_nopic_2026-10.zim"})
        self.assertFalse((self.dir / "wikipedia_sk_all_maxi_2026-08.zim").exists())

    def test_packs_bring_only_what_is_missing(self):
        from unittest import mock
        (self.dir / "ifixit_en_all_2025-12.zim").write_bytes(b"")
        listing = ('<a href="diy.stackexchange.com_en_all_2026-10.zim">x</a>'
                   '<a href="diy.stackexchange.com_en_all_2026-12.zim">x</a>')
        fetched = []
        with mock.patch.object(update, "download", lambda name, d, base: fetched.append(base + name)):
            update.fetch_packs(["home"], self.dir, get=lambda url: listing)
        self.assertIn(update.ZIM + "stack_exchange/diy.stackexchange.com_en_all_2026-12.zim", fetched)
        self.assertFalse(any("ifixit" in url for url in fetched))
