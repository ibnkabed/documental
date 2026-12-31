"""Letters told by their shape alone: a font with no map (glyphs.py), forms joined by GSUB, and the typeface
of a line in a picture (typeface.py). No model.

Usage: python -X utf8 tests/run.py test_fonts
"""
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

import pymupdf
from fontTools.ttLib import TTFont

import faces
import font_rescue
import glyphs
import picture_text
import rebuild

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_cases  # noqa: E402

ARIAL = Path(faces.file("arial.ttf"))
LIBRARY = Path(rebuild.__file__).resolve().parent.parent / "fonts"


def arial_glyph(text):
    tt = TTFont(str(ARIAL))
    cp = font_rescue.presentation(text, "initial") or ord(text)
    return glyphs.glyph_mask(tt, tt.getGlyphID(tt.getBestCmap()[cp])), tt


class Glyphs(unittest.TestCase):
    def test_shape_takes_the_letter_and_refuses_its_neighbours(self):
        for true, wrong in (("ب", "ت"), ("ن", "ب"), ("ع", "غ"), ("R", "P"), ("5", "S"), ("o", "O")):
            g, _tt = arial_glyph(true)
            self.assertTrue(glyphs.verify(g, true), true)
            self.assertFalse(glyphs.verify(g, wrong), (true, wrong))

    def test_joined_forms_from_gsub(self):
        tt = TTFont(str(ARIAL))
        for t in tt["cmap"].tables:
            for cp in [c for c in t.cmap if 0xFE70 <= c <= 0xFEFF]:
                del t.cmap[cp]
        self.assertGreater(rebuild.with_forms(tt), 50)
        self.assertIn(0xFEE4, tt.getBestCmap())          # meem, medial

    def test_a_font_with_no_map_is_read_from_its_shapes(self):
        import pdf_normalize_text as pnt
        with tempfile.TemporaryDirectory(prefix="dc_") as tmp:
            src = Path(tmp) / "nomap.pdf"
            make_cases.case_nomap(str(src))
            doc = pymupdf.open(src)
            self.assertNotIn("Result", doc[0].get_text())
            pnt.process(doc)
            text = pymupdf.open(stream=doc.tobytes(), filetype="pdf")[0].get_text()
            doc.close()
        for word in ("Unit", "Range", "17.6"):
            self.assertIn(word, text)
        self.assertIn("الهيموجلوبين", unicodedata.normalize("NFKC", text).replace("\n", ""))


class Rows(unittest.TestCase):
    def test_glyph_runs_merged_into_tj(self):
        import pdf_normalize_text as n

        class Face:
            two = False

            def codes(self, raw):
                return list(raw)

            def width(self, _c):
                return 500
        rw = n.Rewriter(None, {"F1": Face()})
        out = rw.merge_glyph_runs(b"BT /F1 10 Tf 1 0 0 1 50 700 Tm 0 0 Td (a) Tj 5.2 0 Td (b) Tj 5.2 0 Td (c) Tj 20 0 Td (d) Tj ET")
        self.assertIn(b"TJ", out)
        self.assertNotIn(b"Tj", out)
        self.assertIn(b"-20", out)          # 0.2 pt kerning = -20/1000 em at 10 pt


class Pictures(unittest.TestCase):
    def test_the_typeface_of_a_line_is_found(self):
        lines = [("Cairo", "افتتاح المعرض السنوي"), ("Amiri", "مواعيد الزيارة اليومية")]
        with tempfile.TemporaryDirectory(prefix="dc_") as tmp:
            for family, text in lines:
                files = sorted(LIBRARY.rglob(f"{family}*Regular*.ttf")) or sorted(LIBRARY.rglob(f"{family}*.ttf"))
                self.assertTrue(files, family)
                src = Path(tmp) / f"{family}.png"
                doc = pymupdf.open()
                doc.new_page(width=700, height=140).insert_htmlbox(
                    (20, 20, 680, 120), f'<p dir="rtl" style="font-family:one;font-size:44px;color:#14285a">{text}</p>',
                    css=f"@font-face {{font-family:one; src:url({files[0].name});}}", archive=pymupdf.Archive(str(files[0].parent)))
                doc[0].get_pixmap(dpi=144).save(src)
                doc.close()
                read = picture_text.read(src)
                self.assertTrue(read, family)
                box = max(read, key=lambda r: len(r["text"]))["box"]
                got = picture_text.match(src, box, text)
                self.assertTrue(got["faces"][0]["family"].startswith(family), (family, got["faces"]))


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
