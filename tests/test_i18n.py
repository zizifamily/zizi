"""The web app's texts: every language file matches Slovak, and every key the app uses exists."""

import json
import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "zizi_app" / "static"
I18N = STATIC / "i18n"
# Counted texts end in an Intl.PluralRules form; languages need different forms of the same text.
PLURAL_FORMS = {"zero", "one", "two", "few", "many", "other"}
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def load(path: Path) -> dict:
    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise ValueError(f"{path.name}: duplicate keys {sorted(dupes)}")
        return dict(pairs)
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)


def base(key: str) -> str:
    stem, _, last = key.rpartition(".")
    return stem if last in PLURAL_FORMS else key


def grouped(texts: dict) -> dict:
    """Key (plural forms folded into one) -> the set of placeholders over all its forms."""
    out: dict = {}
    for key, text in texts.items():
        out.setdefault(base(key), set()).update(PLACEHOLDER_RE.findall(text))
    return out


def used_keys() -> tuple[set, set]:
    """Keys the app asks for: (plain and list texts, counted texts)."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    plain = set(re.findall(r'\bt\(\s*"([^"]+)"', js)) | set(re.findall(r'\btl\(\s*"([^"]+)"', js))
    # Chosen by a condition: t(x ? "a.b" : "c.d"); and keys passed around before reaching t().
    plain |= {k for k in re.findall(r'"([a-z][a-zA-Z]*(?:\.[a-zA-Z]+)+)"', js) if not k.startswith("zizi.")}
    plain |= set(re.findall(r'data-i18n(?:-[a-z-]+)?="([^"]+)"', html))
    counted = set(re.findall(r'\btp\(\s*"([^"]+)"', js))
    return plain - counted, counted


def contact_keys() -> set:
    """Built in app.js from the kind: contact.<kind>.kind, .labelHint, .valueHint."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    kinds = re.findall(r'"(\w+)"', re.search(r"CONTACT_KINDS = \[([^\]]+)\]", js).group(1))
    return {f"contact.{kind}.{part}" for kind in kinds for part in ("kind", "labelHint", "valueHint")}


class I18nTest(unittest.TestCase):
    def setUp(self):
        self.sk = load(I18N / "sk.json")
        self.others = {p.stem: load(p) for p in sorted(I18N.glob("*.json")) if p.stem != "sk"}

    def test_english_exists(self):
        self.assertIn("en", self.others)

    def test_same_keys_as_slovak(self):
        for lang, texts in self.others.items():
            with self.subTest(lang=lang):
                self.assertEqual(set(grouped(texts)), set(grouped(self.sk)))

    def test_counted_texts_have_the_other_form(self):
        for lang, texts in {"sk": self.sk, **self.others}.items():
            for key in {base(k) for k in texts if base(k) != k}:
                with self.subTest(lang=lang, key=key):
                    self.assertIn(f"{key}.other", texts)

    def test_placeholders_kept(self):
        sk = grouped(self.sk)
        for lang, texts in self.others.items():
            for key, names in grouped(texts).items():
                with self.subTest(lang=lang, key=key):
                    self.assertEqual(names, sk.get(key, names))

    def test_lists_have_as_many_items(self):
        for lang, texts in self.others.items():
            for key in (k for k in self.sk if ".list." in k):
                with self.subTest(lang=lang, key=key):
                    self.assertEqual(len(texts[key].split(",")), len(self.sk[key].split(",")))

    def test_every_used_key_exists(self):
        plain, counted = used_keys()
        self.assertEqual(sorted(k for k in plain if k not in self.sk), [])
        self.assertEqual(sorted(k for k in counted if f"{k}.other" not in self.sk), [])
        for key in contact_keys():
            self.assertIn(key, self.sk)

    def test_every_slovak_key_is_used(self):
        plain, counted = used_keys()
        unused = [k for k in grouped(self.sk) if k not in plain | counted | contact_keys()]
        self.assertEqual(unused, [])


if __name__ == "__main__":
    unittest.main()
