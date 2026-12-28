"""The plugin keeps Zizi off the web where the family's own data answers."""

import sys
import types
import unittest

_stub = types.ModuleType("agent.memory_provider")
_stub.MemoryProvider = type("MemoryProvider", (), {})
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules.setdefault("agent.memory_provider", _stub)

import hermes_plugin  # noqa: E402


class GuardTest(unittest.TestCase):
    def test_school_questions_do_not_search_the_web(self):
        hermes_plugin._TURN_TEXT["s1"] = "Aké úlohy má Kamilka na zajtra?"
        hermes_plugin._SCHOOL_TURN["s1"] = True   # the model read it as school (Zizi.prefetch)
        blocked = hermes_plugin._guard_tools("web_search", "s1")
        self.assertEqual(blocked["action"], "block")
        self.assertIn("EduPage", blocked["message"])
        self.assertEqual(hermes_plugin._guard_tools("zizi_find", "s1")["action"], "block")   # memory is all there
        self.assertIsNone(hermes_plugin._guard_tools("zizi_remember", "s1"))

    def test_a_school_word_the_model_read_otherwise_does_not_block(self):
        hermes_plugin._TURN_TEXT["s4"] = "Odpovedz po anglicky"
        hermes_plugin._SCHOOL_TURN["s4"] = False
        self.assertFalse(hermes_plugin._answered_at_home("s4"))

    def test_health_questions_stay_with_the_vetted_sources(self):
        hermes_plugin._TURN_TEXT["s3"] = "Mám horúčku 38,5, čo mám robiť?"
        self.assertIn("155", hermes_plugin._guard_tools("web_search", "s3")["message"])

    def test_calendar_words_about_the_world_may_search_the_web(self):
        hermes_plugin._TURN_TEXT["s5"] = "Aký je zajtra program v zoo?"
        hermes_plugin._SCHOOL_TURN["s5"] = False
        self.assertFalse(hermes_plugin._answered_at_home("s5", web=True))
        self.assertTrue(hermes_plugin._answered_at_home("s5"))   # the family calendar is in the context

    def test_where_a_pharmacy_is_open_may_search_the_web(self):
        hermes_plugin._TURN_TEXT["s6"] = "Ktorá lekáreň má dnes pohotovosť v Bratislave?"
        self.assertFalse(hermes_plugin._health_question("s6"))
        hermes_plugin._TURN_TEXT["s7"] = "Koľko paracetamolu môže dieťa s horúčkou?"
        self.assertTrue(hermes_plugin._health_question("s7"))

    def test_other_questions_go_on_to_the_age_rules(self):
        hermes_plugin._TURN_TEXT["s2"] = "Aké sú otváracie hodiny Lidla v Malinove?"
        self.assertFalse(hermes_plugin._answered_at_home("s2"))


class GuessedSiteTest(unittest.TestCase):
    """Zizi opens only pages a search found or the family wrote, never a guessed address."""

    def test_a_guessed_address_is_not_opened(self):
        args = {"urls": ["https://www.galeriaxy.sk/otvaracie-hodiny"]}
        self.assertTrue(hermes_plugin._guessed_site("g1", args))

    def test_a_page_the_search_found_may_be_opened(self):
        hermes_plugin._note_search("web_search", '{"results": [{"url": "https://www.galeria-xy.sk/navsteva"}]}', "g2")
        self.assertFalse(hermes_plugin._guessed_site("g2", {"urls": ["https://galeria-xy.sk/otvaracie-hodiny"]}))
        self.assertTrue(hermes_plugin._guessed_site("g2", {"urls": ["https://galeriaxy.sk/"]}))

    def test_an_address_the_family_wrote_may_be_opened(self):
        hermes_plugin._SEEN_SITES.setdefault("g3", set()).update(hermes_plugin._sites("Pozri www.priklad.sk, prosím"))
        self.assertFalse(hermes_plugin._guessed_site("g3", {"urls": "https://priklad.sk/kontakt"}))

    def test_other_tools_are_not_checked(self):
        hermes_plugin._note_search("zizi_find", "https://nieco.sk", "g4")
        self.assertNotIn("g4", hermes_plugin._SEEN_SITES)


class UnseenSiteTest(unittest.TestCase):
    """A reply names only web addresses a search found, the family wrote or Zizi's context had."""

    def test_a_made_up_address_is_left_out(self):
        hermes_plugin._note_search("web_search", '{"url": "https://www.lekarne-priklad.sk/pohotovost"}', "u1")
        reply = ("Pohotovosť má dnes Lekáreň Centrum (zdroj: lekarne-priklad.sk).\n"
                 "- Web: https://www.vymyslena-stranka.sk/ – zadaj mesto\n"
                 "- Ústredie: http://www.ina-vymyslena.sk/\n"
                 "Ak treba, volaj 155.")
        out = hermes_plugin._without_unseen_sites(reply, "u1")
        self.assertIn("lekarne-priklad.sk", out)
        self.assertNotIn("vymyslena", out)
        self.assertNotIn("Ústredie", out)
        self.assertIn("volaj 155", out)
        self.assertIn("nenašla", out)
        self.assertIsNotNone(hermes_plugin._without_unseen_sites("Pozri pohotovosť.sk.", "u1"))

    def test_known_addresses_and_emails_stay(self):
        hermes_plugin._SEEN_SITES["u2"] = {"priklad.sk"}
        reply = "Pozri www.priklad.sk alebo zizifamily.com, napíš na info@niekde.sk. Cena 8.50 €."
        self.assertIsNone(hermes_plugin._without_unseen_sites(reply, "u2"))


if __name__ == "__main__":
    unittest.main()
