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
            self.assertEqual([text[a:a + n] for a, n in documental.misspelled(text)], [wrong])
            self.assertIn(right, documental.suggestions(wrong))

    def test_a_file_page_by_page(self):
        got = writing.check_pages([(1, "The childern goes to school every day."), (2, "ذهبت إلى المدرسة في الصباح الباكر.")])
        self.assertIn(("childern", 1, "spelling"), [(g["word"], g["page"], g["kind"]) for g in got])
        self.assertFalse([g for g in got if g["page"] == 2], got)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
