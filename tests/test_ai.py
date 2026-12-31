"""The translation, the summary and the correction of dictation, with the local model mocked (llm.Model): their
method, not the model's language, which only a person judges on real files.

Usage: python -X utf8 tests/run.py test_ai
"""
import re
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

import pymupdf

import llm
import pdf_ai
import writing

SUMMARY = "## الغرض\nهذا ملخص تجريبي للملف (ص 1).\n- النقطة الأولى (ص 2)"


class Model:
    """Answers as a model would; a text that says "lost" loses its number the first time."""
    cut = False
    answer = SUMMARY

    def __init__(self, kind):
        self.kind = kind

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def count(self, text):
        return len(text) // 3 + 1

    def write(self, _prompt, most=2048, temperature=None, seed=1):
        return Model.answer

    def write_many(self, prompts, most, temperature=None, seed=1, done=lambda _n: None):
        out = []
        for i, p in enumerate(prompts):
            text = p.rsplit("\n\n", 1)[1]
            numbers = " ".join(re.findall(r"\d+", text)) if seed > 1 or "lost" not in text else ""
            out.append((f"نص عربي مترجم من الأصل {numbers}", False))
            done(i + 1)
        return out


def text_of(path):
    return unicodedata.normalize("NFKC", "".join(p.get_text() for p in pymupdf.open(path)))


class Base(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(llm, "Model", Model)
        p.start()
        self.addCleanup(p.stop)
        Model.answer = SUMMARY


class Files(Base):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory(prefix="dc_")
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name) / "small.pdf"
        d = pymupdf.open()
        for i in range(3):
            p = d.new_page()
            p.insert_textbox((50, 50, 545, 390), f"Page {i + 1} tells of a harbour with {40 + i} ships. "
                             + "The old captain waited for the evening tide. " * 12, fontsize=11)
            p.insert_textbox((50, 400, 545, 500), f"A second paragraph that lost its number {700 + i} once, near the end of the page.", fontsize=11)
        d.save(self.src)
        d.close()

    def test_translation_keeps_every_page_and_its_numbers(self):
        out = pdf_ai.translate(str(self.src), {"to": "ar"})
        self.assertEqual(Path(out).name, "small - translated (ar).pdf")
        t = text_of(out).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
        for n in ("40", "41", "42", "700", "701", "702"):   # those lost the first time were asked again
            self.assertIn(n, t)

    def test_summary(self):
        out = pdf_ai.summarize(str(self.src), {"pages": "1"})
        self.assertEqual(Path(out).name, "small - summary.pdf")
        t = text_of(out)
        self.assertIn("ملخص", t)
        self.assertIn("النقطة", t)

    def test_lost_numbers_are_named(self):
        self.assertEqual(list(pdf_ai.lost_numbers("المبلغ ١٬٧٥٠ وقيمة 5.6 في 2026", "1,750 and 5.6")), ["2026"])

    def test_an_arabic_line_is_read_in_its_own_order(self):
        path = Path(self.tmp.name) / "arabic.pdf"
        pdf_ai.write_pdf(path, "ورقة", [(None, "<p>ذهب الولد إلى المدرسة في الصباح الباكر ثم عاد إلى البيت</p>")], "ar")
        doc = pymupdf.open(path)
        page = pdf_ai.read(doc, [0])[0]
        doc.close()
        text = page.text() if callable(page.text) else page.text
        self.assertIn("ذهب الولد إلى المدرسة في الصباح", " ".join(text.split()))


class Correction(Base):
    def improve(self, said, answer, level="fix"):
        Model.answer = answer
        return writing.improve(said, level)

    def test_a_wrong_spelling_is_put_right_by_itself(self):
        self.assertEqual(self.improve("ذهبت الى المدرسه في الصباح", "ذهبت إلى المدرسة في الصباح.")["text"], "ذهبت إلى المدرسة في الصباح.")

    def test_a_number_or_another_word_waits_for_the_owner(self):
        got = self.improve("دفعت 1750 ريالا في السوق", "دفعت 1570 ريالا في المتجر")
        self.assertEqual(got["text"], "دفعت 1750 ريالا في السوق")
        self.assertEqual(len([c for c in got["changes"] if c["ask"]]), 2)

    def test_an_answer_that_is_not_the_text_is_no_correction(self):
        said = "هذا نص طويل قليلا قيل في التسجيل ولا خطأ فيه أبدا"
        self.assertEqual(self.improve(said, "حسنًا")["text"], said)

    def test_long_speech_is_cut_between_words(self):
        said = " ".join(f"كلمة{i}" for i in range(900))
        parts = writing.blocks(said)
        self.assertEqual("".join(parts), said)
        self.assertLess(max(map(len, parts)), 1500)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
