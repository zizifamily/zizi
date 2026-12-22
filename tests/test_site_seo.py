import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "service"))
import site_languages  # noqa: E402
import site_seo  # noqa: E402


class SiteSeoTest(unittest.TestCase):
    def test_robots_lets_everyone_in_and_names_the_sitemap(self):
        text = site_seo.robots()
        self.assertIn("User-agent: *\nAllow: /", text)
        self.assertNotIn("Disallow", text)
        self.assertIn("Sitemap: https://zizifamily.com/sitemap.xml", text)

    def test_sitemap_lists_every_page_with_its_languages(self):
        text = site_seo.sitemap()
        locs = re.findall(r"<loc>([^<]+)</loc>", text)
        self.assertEqual(len(locs), len(site_languages.LANGUAGES) * 3 + len(site_languages.COUNTRY_PAGES))
        self.assertEqual(len(set(locs)), len(locs))
        self.assertIn("https://zizifamily.com/de/anleitung", locs)
        self.assertIn('hreflang="uk" href="https://zizifamily.com/uk"', text)

    def test_every_page_carries_a_current_block(self):
        for lang, (_, *entries) in site_languages.LANGUAGES.items():
            for kind, (address, file) in enumerate(entries):
                text = (site_seo.SITE / file).read_text()
                with self.subTest(file=file):
                    self.assertIn(site_seo.block(text, lang, kind, address), text,
                                  "run .venv/bin/python service/site_seo.py")

    def test_every_country_page_exists_with_its_block(self):
        for country, (lang, address, file) in site_languages.COUNTRY_PAGES.items():
            text = (site_seo.SITE / file).read_text()
            with self.subTest(country=country):
                self.assertIn(f'<html lang="{lang}"', text)
                self.assertIn(site_seo.block(text, lang, "country", address), text)
                self.assertIn('"@type":"SoftwareApplication"', text)
                self.assertIn("https://zizifamily.com/install.sh", text)

    def test_main_pages_have_valid_structured_data_with_their_questions(self):
        for lang, (_, (address, file), *_rest) in site_languages.LANGUAGES.items():
            text = (site_seo.SITE / file).read_text()
            data = [json.loads(s) for s in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text)]
            with self.subTest(file=file):
                app, faq = data
                self.assertEqual(app["offers"]["price"], "0")
                self.assertTrue(app["description"])
                self.assertEqual(faq["inLanguage"], lang)
                self.assertGreaterEqual(len(faq["mainEntity"]), 5)
                self.assertNotIn("<", json.dumps(faq))

    def test_llms_txt_points_to_the_install_command(self):
        text = (site_seo.SITE / "llms.txt").read_text()
        self.assertTrue(text.startswith("# Zizi\n\n> "))
        self.assertIn("curl -fsSL https://zizifamily.com/install.sh | bash", text)


if __name__ == "__main__":
    unittest.main()
