"""What the window asks of the engines, in the window's own way: JSON in (its numbers are decimals), JSON out.

Usage: python -X utf8 tests/run.py test_window
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
import suite


def ask(task, **args):
    got = json.loads(suite.call(task, json.dumps(args), lambda line: None))
    if "error" in got:
        raise AssertionError(f"{task}: {got['error']}")
    return got["value"]


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="docwin-")
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        d = pymupdf.open()
        d.new_page(width=600, height=300).insert_htmlbox((40, 40, 560, 260), "<p style='font:36px sans-serif'>Grand Opening Sale</p>")
        d[0].get_pixmap(dpi=144).save(self.dir / "board.png")
        d.save(self.dir / "board.pdf")

    def test_words_of_a_picture_are_changed(self):
        file = str(self.dir / "board.png")
        line = next(w for w in ask("picture_words", file=file) if "Opening" in w["text"])
        area = [float(v) for v in line["box"]]
        found = ask("picture_match", file=file, box=area, text=line["text"])
        face = found["faces"][0]
        change = {"file": file, "box": area, "text": line["text"], "new": "Winter Book Fair", "face": face,
                  "colour": found["colour"], "size": float(face["size"])}
        self.assertTrue(Path(ask("picture_preview", out=str(self.dir / "p.png"), **change)["path"]).exists())
        made = ask("picture_change", **change)["output"]
        self.assertIn("Winter", " ".join(w["text"] for w in ask("picture_words", file=made)))
        self.assertNotEqual(Path(made).name, "board.png")

    def folder(self):
        return {f.name: f.read_bytes() for f in self.dir.iterdir() if f.is_file()}

    def test_a_document_is_seen_with_nothing_written_beside_it(self):
        import docx
        d = docx.Document()
        d.add_paragraph("تقرير قصير")
        file = self.dir / "a.docx"
        d.save(file)
        before = self.folder()
        first = ask("view_document", file=str(file))
        again = ask("view_document", file=str(file))
        self.assertEqual((first["made"], again["made"], again["output"]), (True, False, first["output"]))
        self.assertEqual(self.folder(), before)
        self.assertEqual(Path(first["output"]).with_name("source.txt").read_text(encoding="utf-8"), str(file))
        d.add_paragraph("وسطر بعده")
        d.save(file)
        self.assertTrue(ask("view_document", file=str(file))["made"])
        copy = ask("editable", file=str(file), view=first["output"])
        self.assertEqual((copy["made"], Path(copy["output"]).name), (True, "a - converted.pdf"))

    def test_a_copy_is_made_once_and_never_over_the_owners_work(self):
        import shutil
        import pymupdf
        src = self.dir / "paper.pdf"
        shutil.copy(Path(__file__).resolve().parent / "samples" / "lo-arabic.pdf", src)
        whole = src.read_bytes()
        first = ask("editable", file=str(src))
        self.assertEqual((first["made"], Path(first["output"]).name), (True, "paper - editable.pdf"))
        again = ask("editable", file=str(src))
        self.assertEqual((again["made"], again["edited"], again["output"]), (False, False, first["output"]))
        doc = pymupdf.open(first["output"])          # the user works on it
        doc[0].add_text_annot((90, 90), "x")
        doc.saveIncr()
        doc.close()
        work = Path(first["output"]).read_bytes()
        again = ask("editable", file=str(src))
        self.assertEqual((again["made"], again["edited"]), (False, True))
        state = self.dir / "state.pdf"               # unsaved work in the tab: a copy of its own, made of it
        doc = pymupdf.open(src)
        doc[0].add_text_annot((50, 50), "note")
        doc.save(state)
        doc.close()
        new = ask("editable", file=str(src), state=str(state))
        self.assertEqual((new["made"], Path(new["output"]).name), (True, "paper - editable (2).pdf"))
        self.assertEqual(len(list(pymupdf.open(new["output"])[0].annots())), 1)
        self.assertEqual((Path(first["output"]).read_bytes(), src.read_bytes(), state.exists()), (work, whole, False))
        self.assertFalse([f for f in self.dir.iterdir() if f.suffix == ".part"])
        self.assertIsNone(ask("closeness", copy=first["output"]))   # worked on before it was measured
        said = ask("closeness", copy=new["output"])                  # against the tab it was made of
        self.assertEqual((said["count"], said["unmeasured"]), (1, []))
        Path(new["output"]).write_bytes(b"%PDF edited since")
        self.assertEqual(ask("closeness", copy=new["output"]), said)   # of the copy as made, not of his edits

    def test_the_window_knows_the_names_documental_gives(self):
        import re
        import suite
        text = (Path(__file__).resolve().parent.parent / "app/crates/ui-egui/src/suite/copy.rs").read_text(encoding="utf-8")
        said = re.search(r"const OURS: [^=]*= \[(.*?)\];", text, re.S)[1]
        self.assertEqual(tuple(re.findall(r'"([^"]*)"', said)), suite.OURS)

    def test_a_page_and_a_picture_to_look_at(self):
        self.assertEqual(ask("page_picture", file=str(self.dir / "board.pdf"), page=1, out=str(self.dir / "v.png"))["pages"], 1)
        self.assertTrue(Path(ask("picture_page", file=str(self.dir / "board.png"))["path"]).exists())

    def test_windows_is_told_of_every_kind_that_opens(self):
        import re
        import image_open
        import office
        text = (Path(__file__).resolve().parent.parent / "packaging/Documental.iss").read_text(encoding="utf-8-sig")
        told = set(re.search(r"Kinds = (.*?);\n", text, re.S)[1].replace("'", "").replace("+", "").split())
        self.assertEqual(told, {".pdf"} | image_open.EXTS | office.KINDS)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
