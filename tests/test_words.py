"""Both languages are whole: every sentence the user can meet is in English in the source and has its Arabic,
with the same places to fill in, and no Arabic sentence is left inside the program's own code.

    python -m unittest tests.test_words
"""
import ast
import json
import re
import unittest
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
UI = HOME / "app" / "crates" / "ui-egui" / "src"
ENGINES = HOME / "engines"
LETTER = re.compile("[\u0621-\u064a]")
LITERAL = r'"((?:[^"\\]|\\.)*)"'


def rows(path):
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            cells = line.split("\t")
            out[cells[-2]] = cells[-1]
    return out


def holes(text):
    return sorted(re.findall(r"\{\w+\}", text))


def suite_files():
    return [UI / "suite.rs", *(f for f in (UI / "suite").rglob("*.rs") if "tests" not in f.stem)]


def window_sentences():
    found = set()
    for f in suite_files():
        code = f.read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests")[0]
        found |= {m[1] for m in re.finditer(r"(?:tl|say)!\(\s*" + LITERAL, code)}
        # tables shown through tl!: a card's name and hint, a row's name, a property, a model's use
        for table in re.finditer(r"^(?:pub\(super\) )?const \w+: \[\(.*?^\];", code, re.M | re.S):
            found |= {s for s in re.findall(LITERAL, table[0]) if s[:1].isupper()}
    listed = json.loads((ENGINES / "tools.json").read_text(encoding="utf-8"))

    def walk(v, key=""):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif isinstance(v, str) and key in ("group", "name", "hint", "label", "names", "needed"):
            found.add(v)
    walk(listed)
    return {s.replace('\\"', '"') for s in found if re.search("[A-Za-z]{2}", re.sub(r"\{\w+\}", "", s))}


def engine_sentences():
    found = {}
    for f in ENGINES.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("say", "arabic") and node.args:
                first = node.args[0]
                for part in ast.walk(first):
                    if isinstance(part, ast.Constant) and isinstance(part.value, str) and re.search("[A-Za-z]{2}", part.value):
                        found.setdefault(part.value, f.name)
    return found


class Words(unittest.TestCase):
    def test_every_sentence_of_the_window_has_its_arabic(self):
        have = rows(UI / "i18n" / "ar.tsv")
        # names of formats, of papers and of languages in themselves
        same = {"PDF", "DPI", "QR", "JPG", "PNG", "WebP", "WEBP", "AVIF", "BMP", "GIF", "TIFF", "Markdown", "Letter", "Legal",
                "Bahasa Indonesia", "Deutsch", "Español", "Français", "Italiano", "Türkçe"}
        lacks = sorted(s for s in window_sentences() if s not in have and s not in same)
        self.assertEqual(lacks, [])
        wrong = sorted(s for s in window_sentences() if s in have and holes(s) != holes(have[s]))
        self.assertEqual(wrong, [])

    def test_every_sentence_of_the_engines_has_its_arabic(self):
        import sys
        sys.path.insert(0, str(ENGINES))
        import words
        have = words.catalog("ar")
        said = engine_sentences()
        self.assertGreater(len(said), 200)
        self.assertEqual(sorted((s, f) for s, f in said.items() if s not in have), [])
        self.assertEqual(sorted(s for s in said if holes(s) != holes(have[s])), [])

    def test_the_language_changes_what_is_said(self):
        import sys
        sys.path.insert(0, str(ENGINES))
        import words
        try:
            words.language = "en"
            self.assertEqual(words.say("The file is empty"), "The file is empty")
            words.language = "ar"
            self.assertTrue(LETTER.search(words.say("The file is empty")))
            self.assertEqual(words.say("a sentence nobody wrote {0}", 3), "a sentence nobody wrote 3")
        finally:
            words.language = "en"

    def test_no_arabic_sentence_is_left_in_the_window_code(self):
        # An Arabic letter alone is the text being worked on; a phrase would be a sentence to the user.
        for f in suite_files():
            code = f.read_text(encoding="utf-8").split("#[cfg(test)]\nmod tests")[0]
            for line in code.splitlines():
                self.assertNotRegex(line, "[\u0621-\u064a]{2,}", f.name)


if __name__ == "__main__":
    unittest.main()
