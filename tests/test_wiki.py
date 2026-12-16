"""Behaviour contracts for Wikipedia lookups, on fixed API answers (no network)."""

import unittest
import urllib.parse

from zizi_core import wiki

FAMILY = ["Martin", "Bertka", "Berta", "Filipko", "Filip"]


def page(title, extract, index=1, lang="sk"):
    return {"title": title, "extract": extract, "index": index,
            "fullurl": f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}"}


class WikiTest(unittest.TestCase):
    def setUp(self):
        wiki._cache.clear()
        self.urls = []

    def answer(self, by_lang):
        def get(url):
            if url.startswith(wiki.OFFLINE):
                raise OSError("offline copy not running")
            self.urls.append(url)
            lang = urllib.parse.urlparse(url).netloc.split(".")[0]
            return {"query": {"pages": by_lang.get(lang, [])}} if by_lang.get(lang) else {}
        return get

    def test_world_questions_are_recognised_family_ones_are_not(self):
        for text in ("Kto bol Milan Rastislav Štefánik?", "čo je fotosyntéza", "Ako vysoký je Gerlach?"):
            self.assertTrue(wiki.is_world_question(text, FAMILY), text)
        for text in ("Kedy má Bertka narodeniny?", "Kto patrí do našej rodiny?", "Zapamätaj si: pes sa volá Bimbo.",
                     "Dobrú noc.", "Filipko je chorý?", "Koľko je 17 krát 23?", "Koľko je 15 % z 240 eur?",
                     "Aká je odmocnina zo 144?"):
            self.assertFalse(wiki.is_world_question(text, FAMILY), text)

    def test_question_words_are_left_out_of_the_search(self):
        self.assertEqual(wiki.search_terms("Kto bol Milan Rastislav Štefánik?"), "Milan Rastislav Štefánik")

    def test_article_intros_with_links_go_into_the_context(self):
        get = self.answer({"sk": [page("Čierna diera", "Čierna diera je oblasť   časopriestoru."),
                                  page("Kerrova čierna diera", "Rotujúca čierna diera.", index=2)]})
        lines = wiki.lookup("Čo je to čierna diera?", get=get)
        self.assertEqual(lines[1], "- Čierna diera: Čierna diera je oblasť časopriestoru. "
                                   "(https://sk.wikipedia.org/wiki/Čierna_diera)")
        self.assertEqual(len(lines), 3)

    def test_english_wikipedia_when_slovak_has_nothing(self):
        get = self.answer({"en": [page("Rayleigh scattering", "Scattering of light.", lang="en")]})
        lines = wiki.lookup("Prečo je obloha modrá?", get=get)
        self.assertIn("en.wikipedia.org", lines[1])
        self.assertEqual(len(self.urls), 2)

    def test_offline_or_nothing_found_adds_nothing(self):
        def offline(url):
            raise OSError("no route")
        self.assertEqual(wiki.lookup("Kto bol Štefánik?", get=offline), [])
        self.assertEqual(wiki.lookup("Čo je xyzzy?", get=self.answer({})), [])

    def test_same_question_is_looked_up_once_a_day(self):
        get = self.answer({"sk": [page("Fotosyntéza", "Biochemický proces.")]})
        wiki.lookup("Čo je fotosyntéza?", get=get)
        wiki.lookup("čo je fotosyntéza", get=get)
        self.assertEqual(len(self.urls), 1)


class OfflineFirstTest(unittest.TestCase):
    def setUp(self):
        wiki._cache.clear()

    def test_offline_copy_answers_without_the_internet(self):
        urls = []

        def get(url):
            urls.append(url)
            if not url.startswith(wiki.OFFLINE):
                raise AssertionError("went online")
            lang = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["lang"][0]
            return {"results": [{"title": "Rayleigh scattering", "text": "Scattering.",
                                 "url": "https://en.wikipedia.org/wiki/Rayleigh_scattering"}]} if lang == "en" else {"results": []}

        lines = wiki.lookup("Prečo je obloha modrá?", get=get)
        self.assertIn("Rayleigh scattering", lines[1])
        self.assertEqual(len(urls), 2)   # sk had nothing, en had the article


class CollectionUpdateTest(unittest.TestCase):
    def test_a_newer_collection_replaces_the_old_one_and_the_others_stay(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from zizi_wiki import update
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("diy.stackexchange.com_en_all_2026-10.zim", "ifixit_en_all_2025-12.zim"):
                (folder / name).write_text("x")
            listings = {update.ZIM + "stack_exchange/": '<a href="diy.stackexchange.com_en_all_2026-12.zim">'
                        '<a href="diy.stackexchange.com_en_all_maxi_2027-01.zim">',
                        update.ZIM + "ifixit/": '<a href="ifixit_en_all_2025-12.zim">'}
            fetched = []

            def download(name, directory, base):
                fetched.append(base + name)
                (directory / name).write_text("new")

            with mock.patch.object(update, "download", download):
                update.update_collections(folder, get=listings.__getitem__)
            self.assertEqual(fetched, [update.ZIM + "stack_exchange/diy.stackexchange.com_en_all_2026-12.zim"])
            self.assertEqual(sorted(p.name for p in folder.iterdir()),
                             ["diy.stackexchange.com_en_all_2026-12.zim", "ifixit_en_all_2025-12.zim"])

    def test_kiwix_folders(self):
        from zizi_wiki.update import kiwix_dir
        self.assertEqual([kiwix_dir(s) for s in ("medlineplus.gov_en_all", "mdwiki_en_all", "wiktionary_sk_all_nopic")],
                         ["zimit", "other", "wiktionary"])
