"""Text drawn inside forms (a table cell, a header, a whole page drawn as one) opens to editing.

Usage: python -X utf8 tests/run.py test_forms
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import documental
import make_cases
import numpy as np
import open_forms
import pymupdf


def paragraphs(pdf):
    steps = [{"tool": "doc_open", "args": {"path": str(pdf)}}, {"tool": "text_paragraphs", "args": {"doc": 1, "page": 1}}]
    return json.loads(documental.craft(json.dumps(steps), str(Path(pdf).parent)))["steps"][1]["result"][0]["paragraphs"]


def drawn(pdf):
    with pymupdf.open(pdf) as doc:
        pix = doc[0].get_pixmap(dpi=100, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).astype(int)


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="docform-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_a_table_whose_cells_are_forms(self):
        src, dst = self.dir / "a.pdf", self.dir / "b.pdf"
        make_cases.case_arabic(str(src))
        doc = pymupdf.open(src)
        for page in doc:
            page.clean_contents(sanitize=False)
        self.assertEqual(open_forms.open_text_forms(doc), 40)
        doc.save(dst)
        doc.close()
        self.assertEqual((len(paragraphs(src)), len(paragraphs(dst))), (0, 20))
        self.assertLess((np.abs(drawn(src) - drawn(dst)) > 40).mean(), 0.0001)

    def test_a_form_without_text_or_half_seen_stays(self):
        inner = pymupdf.open()
        inner.new_page(width=200, height=100).draw_rect((10, 10, 90, 60), fill=(1, 0, 0))
        doc = pymupdf.open()
        doc.new_page().show_pdf_page(pymupdf.Rect(50, 50, 250, 150), inner)
        doc[0].clean_contents(sanitize=False)
        before = doc.xref_stream(doc[0].get_contents()[0])
        self.assertEqual(open_forms.open_text_forms(doc), 0)
        self.assertEqual(doc.xref_stream(doc[0].get_contents()[0]), before)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
