"""Spelling and grammar as the window asks for them: Windows' speller and LanguageTool, inside the app.

Usage: python -X utf8 tests/run.py test_writing
"""
import sys
import unittest

import documental
import writing


class Check(unittest.TestCase):
    def test_a_wrong_word_is_marked_with_its_right_one(self):
        for text, wrong, right in (("ذهبت إلى المدرسسة في الصباح", "المدرسسة", "المدرسة"),
                                   ("The childern went to school", "childern", "children")):
            found = [(text[a:a + n], documental.suggestions(text[a:a + n])) for a, n in documental.misspelled(text)]
            if not found:      # this computer has no speller for the language: the checker the app carries spells it
                found = [(g["word"], g["offers"]) for g in writing.check_pages([(1, text)])]
            self.assertEqual([w for w, _ in found], [wrong])
            self.assertIn(right, found[0][1])

    def test_a_file_page_by_page(self):
        got = writing.check_pages([(1, "The childern goes to school every day."), (2, "ذهبت إلى المدرسة في الصباح الباكر.")])
        self.assertIn(("childern", 1, "spelling"), [(g["word"], g["page"], g["kind"]) for g in got])
        self.assertFalse([g for g in got if g["page"] == 2], got)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
