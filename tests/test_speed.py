"""The engines stay cheap to call and start nothing outside the app: no engine may start a
program or reach the network, a reader is made once, and a candidate font copies its glyphs.

Usage: python -X utf8 tests/run.py test_speed
"""
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

import photo_to_table
import rebuild

ENGINES = Path(rebuild.__file__).resolve().parent


class Alone(unittest.TestCase):
    def test_no_program_is_started_and_no_network_is_reached(self):
        out = re.compile(r"^\s*(?:import|from) (?:subprocess|socket|urllib|http|requests|httpx|multiprocessing)\b"
                         r"|os\.(?:system|startfile|spawn|popen)|https?://127", re.M)
        for f in ENGINES.glob("*.py"):
            text = f.read_text(encoding="utf-8")
            if f.name == "models.py":     # the one door out: a model the user presses Download for
                text = re.sub(r"^import urllib\.(?:error|request)$", "", text, flags=re.M)
            self.assertIsNone(out.search(text), f.name)

    def test_one_rapidocr(self):
        self.assertIs(photo_to_table.rapid_reader(), photo_to_table.rapid_reader())
        for f in ENGINES.glob("*.py"):
            made = f.read_text(encoding="utf-8").count("RapidOCR(")
            self.assertEqual(made, 1 if f.name == "photo_to_table.py" else 0, f.name)


class Fonts(unittest.TestCase):
    def test_glyphs_are_copied_not_written_again(self):
        from fontTools.ttLib.tables._g_l_y_f import table__g_l_y_f
        files = [f for f in list(rebuild.FONTS) if f.endswith(".ttf") and rebuild.FONT_PATH[f].exists() and rebuild.Font(f).has("السلام")][:3]
        self.assertTrue(files)
        with mock.patch.object(table__g_l_y_f, "compile", side_effect=AssertionError("every glyph written again")):
            for f in files:
                self.assertIsNotNone(rebuild.Font(f).draw("السلام"), f)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
