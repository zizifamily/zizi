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
        self.assertEqual(wiki.search_terms("Wie was Annie M.G. Schmidt?", "nl"), "Annie M G Schmidt")
        self.assertEqual(wiki.search_terms("Quem foi Santos Dumont?", "pt"), "Santos Dumont")
        self.assertEqual(wiki.search_terms("Chi era Leonardo da Vinci?", "it"), "Leonardo da Vinci")
        self.assertEqual(wiki.search_terms("Хто був Тарас Шевченко?", "uk"), "Тарас Шевченко")
        self.assertEqual(wiki.search_terms("Kdo je bil France Prešeren?", "sl"), "France Prešeren")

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

    def test_a_german_speaker_gets_the_german_wikipedia_first_with_their_own_words(self):
        asked = []

        def get(url):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            asked.append((query["lang"][0], query["q"][0]))
            return {"results": [{"title": "Johann Wolfgang von Goethe", "text": "Dichter.",
                                 "url": "https://de.wikipedia.org/wiki/Goethe"}]} if query["lang"][0] == "de" else {}

        lines = wiki.lookup("Kto bol Goethe?", get=get, asked="Wer war Goethe?", lang="de")
        self.assertEqual(asked, [("de", "Goethe")])
        self.assertIn("Dichter", lines[1])
        asked.clear()
        wiki._cache.clear()
        get_nothing = lambda url: (asked.append(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["lang"][0]),
                                   {"results": []})[1]
        wiki.lookup("Kto bol Goethe?", get=get_nothing, asked="Wer war Goethe?", lang="de")
        self.assertEqual(asked, ["de", "en"])   # no German copy here: English, never Slovak

    def test_english_wikipedia_gets_english_words_translated_only_when_needed(self):
        asked, translated = [], []

        def get(url):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            asked.append((query["lang"][0], query["q"][0]))
            return {"results": []}

        def to_english(sk):
            translated.append(sk)
            return "Who was Goethe?"

        wiki.lookup("Kto bol Goethe?", get=get, asked="Kim był Goethe?", lang="pl", to_english=to_english)
        self.assertEqual(asked, [("pl", "Goethe"), ("en", "Goethe")])
        self.assertEqual(translated, ["Kto bol Goethe?"])
        wiki._cache.clear()
        asked.clear()
        wiki.lookup("Kto bol Štefánik?", get=get, lang="sk", to_english=to_english)
        self.assertEqual([lang for lang, _ in asked], ["sk", "en"])
        asked.clear()
        wiki.lookup("Kto bol Štefánik?", get=get, asked="Who was Štefánik?", lang="en")
        self.assertEqual(asked, [("en", "Štefánik")])   # English speakers: English only


LISTING = """
<a href="wikipedia_de_all_maxi_2026-10.zim">wikipedia_de_all_maxi_2026-10.zim</a>   2026-10-02 19:22   44G
<a href="wikipedia_de_all_maxi_2026-12.zim">wikipedia_de_all_maxi_2026-12.zim</a>   2026-12-03 10:05   47G
<a href="wikipedia_de_all_mini_2026-12.zim">wikipedia_de_all_mini_2026-12.zim</a>   2026-12-03 10:05  5.4G
<a href="wikipedia_bar_all_nopic_2026-11.zim">wikipedia_bar_all_nopic_2026-11.zim</a> 2026-11-01 01:00  120M
<a href="wikipedia_de_top_maxi_2026-12.zim">wikipedia_de_top_maxi_2026-12.zim</a>   2026-12-03 10:05  1.1G
"""


class WikiLanguagesTest(unittest.TestCase):
    def test_every_kiwix_language_is_offered_with_its_newest_sizes(self):
        from zizi_wiki import update
        self.assertEqual(update.available(LISTING), {"bar": {"nopic": "120M"}, "de": {"maxi": "47G", "mini": "5.4G"}})

    def test_a_language_is_added_and_removed_with_its_file(self):
        import json
        import tempfile
        from pathlib import Path
        from zizi_wiki import update
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            update.choose(folder, {"sk": "maxi"}, ["health"])
            update.add_language(folder, "de", "mini")
            update.add_language(folder, "zh-classical", "nopic")
            self.assertEqual(update.chosen(folder)["wikipedia"], {"sk": "maxi", "de": "mini", "zh-classical": "nopic"})
            with self.assertRaises(ValueError):
                update.add_language(folder, "../x", "maxi")
            with self.assertRaises(ValueError):
                update.add_language(folder, "de", "huge")
            (folder / "wikipedia_de_all_mini_2026-12.zim").write_bytes(b"zim")
            (folder / "wikipedia_sk_all_maxi_2026-12.zim").write_bytes(b"zim")
            (folder / "current.json").write_text(json.dumps({"sk": "wikipedia_sk_all_maxi_2026-12.zim",
                                                             "de": "wikipedia_de_all_mini_2026-12.zim"}))
            (folder / "wikipedia_zh-classical_all_nopic_2026-12.zim.part").write_bytes(b"12345")
            state = update.state(folder)
            self.assertEqual(state["downloading"], {"zh-classical": 5})
            self.assertFalse(state["running"])
            update.remove_language(folder, "de")
            self.assertEqual(update.chosen(folder), {"wikipedia": {"sk": "maxi", "zh-classical": "nopic"},
                                                     "packs": ["health"]})
            self.assertEqual(update.current(folder), {"sk": "wikipedia_sk_all_maxi_2026-12.zim"})
            self.assertFalse((folder / "wikipedia_de_all_mini_2026-12.zim").exists())
            self.assertTrue((folder / "wikipedia_sk_all_maxi_2026-12.zim").exists())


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


class UnsureTest(unittest.TestCase):
    def test_a_name_or_year_not_found_is_not_stated_as_sure(self):
        from zizi_core.wiki import unsure_lines
        self.assertIn("Nie som si istá", unsure_lines("Kto napísal Hájnikovu ženu?")[0])
        self.assertIn("Nie som si istá", unsure_lines("V ktorom roku vznikla Bratislava?")[0])
        self.assertEqual(unsure_lines("Čo je fotosyntéza?"), [])
