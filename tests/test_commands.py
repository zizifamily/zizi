"""Explicit remember commands are recognised deterministically, everything else is not."""

import unittest

from zizi_core import (
    add_member, connect, is_bare_remember, link_identity, parse_forget_command, parse_remember_command, remember,
    resolve)


class RememberCommandTest(unittest.TestCase):
    def test_recognised_forms_keep_diacritics(self):
        cases = {
            "Zapamätaj si: testovací pes rodiny sa volá Fifo.": "Testovací pes rodiny sa volá Fifo.",
            "zapamataj si ze babka ma narodeniny 3. maja": "Babka ma narodeniny 3. maja.",
            "Zizi, ulož si, že smeti sú v piatok": "Smeti sú v piatok.",
            "Ahoj Zizi, prosím zapíš si: kľúč je v šuplíku!": "Kľúč je v šuplíku!",
        }
        for message, fact in cases.items():
            self.assertEqual(parse_remember_command(message), (fact, "shared"), message)

    def test_private_phrase_sets_private_scope(self):
        self.assertEqual(parse_remember_command("Zapamätaj si súkromne, že mám rád dinosaury"),
                         ("Mám rád dinosaury.", "private"))
        self.assertEqual(parse_remember_command("Ulož si len pre mňa: PIN od trezoru hľadaj v zápisníku"),
                         ("PIN od trezoru hľadaj v zápisníku.", "private"))

    def test_questions_and_ordinary_sentences_are_not_commands(self):
        for message in ("Čo si si zapamätala?", "Pamätáš si, ako sa volá pes?",
                        "Aké je naše heslo?", "Zapamätaj si", "Zapamätám si to sám."):
            self.assertIsNone(parse_remember_command(message), message)

    def test_remember_without_content_means_what_was_just_said(self):
        for message in ("Zapamätaj si.", "Výborné, zapamätaj si to.", "Zapísi to, vždy to urob.", "Zapamätaj si",
                        "zizi ulož si to prosím", "Dobre, zapíš si to ako pravidlo."):
            self.assertTrue(is_bare_remember(message), message)
        for message in ("Zapamätaj si: smeti sú v piatok.", "Čo si si zapamätala?", "Pamätáš si, ako sa volá pes?",
                        "Zapamätám si to sám.", "Zapíš do kalendára 13.12. koncert", "Aké má Bertka úlohy?"):
            self.assertFalse(is_bare_remember(message), message)

    def test_offers_to_remember_are_not_claims(self):
        from zizi_core import claims_memory_change
        self.assertFalse(claims_memory_change("Ak chcete, môžete ma naučiť, kde je skriňa – napíšte to v chate "
                                              "alebo v časti Tréner, a zapíšem si to do rodinnej pamäte."))
        self.assertFalse(claims_memory_change("Chceš, aby som si to zapamätala?"))
        self.assertTrue(claims_memory_change("Dobre, zapísala som si to."))

    def test_forget_command_extracts_target(self):
        self.assertEqual(parse_forget_command("Vymaž z pamäti fakt o testovacom psovi Bimbo."), "testovacom psovi Bimbo")
        self.assertEqual(parse_forget_command("Zizi, zabudni heslo na wifi"), "heslo na wifi")
        for message in ("Čo si vymazala?", "Vymaž", "Ako sa volá pes?"):
            self.assertIsNone(parse_forget_command(message), message)

    def test_copied_fact_line_metadata_is_stripped(self):
        db = connect(":memory:")
        link_identity(db, add_member(db, "Mama", "parent"), "cli", "mama")
        fact, _ = remember(db, resolve(db, "cli", "mama"),
                           "[#3] Pes sa volá Bimbo. (zdieľané; zadal Martin, 2026-10-20)")
        self.assertEqual(fact.text, "Pes sa volá Bimbo.")

    def test_repeated_remember_does_not_duplicate(self):
        db = connect(":memory:")
        link_identity(db, add_member(db, "Mama", "parent"), "cli", "mama")
        who = resolve(db, "cli", "mama")
        first, _ = remember(db, who, "Pes sa volá Fifo.")
        second, _ = remember(db, who, "pes sa volá fifo.")
        self.assertEqual(first.id, second.id)


if __name__ == "__main__":
    unittest.main()


class MemoryClaimTest(unittest.TestCase):
    def test_announced_saves_and_corrections_are_claims(self):
        from zizi_core import claims_memory_change
        for reply in ("Skvelé! Uložím ti to.", "Chybu opravím – hneď to uloím správne", "Oprava bola vykonaná správne.",
                      "Kamilkine narodeniny som si uložila.", "Zapamätám si to."):
            self.assertTrue(claims_memory_change(reply), reply)

    def test_recalling_or_answering_is_not_a_claim(self):
        from zizi_core import claims_memory_change
        for reply in ("V rodinnej pamäti mám zaznamenané toto výročie.", "Zajtra bude pršať.",
                      "Filipko má 3 roky.", "V pamäti mám uložené narodeniny detí.",
                      "Chceš, aby som si rozvrh uložil do pamäti?"):
            self.assertFalse(claims_memory_change(reply), reply)
