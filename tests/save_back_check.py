"""One word changed in a document opened in Documental is changed alone in the saved file.

Arabic and English Word, Excel and PowerPoint files are made here; a word is edited on the PDF they are seen
through, with the app's own editor, and engines/save_back.py writes the document. Every part of the package but
the one that holds the word must keep its bytes, that part must differ by the word alone, and the file must open
again with the same look. What cannot be followed (a picture added, pages turned round, a formula) must be said.

Usage: python -X utf8 tests/run.py "save_back_check [words | rules | --real <file> <old> <new> ...]"
(`words` and `rules` are its two halves, which may run side by side; with neither named, both run.)
"""
import io
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import documental
import docx
import office
import openpyxl
import pymupdf
import save_back
from PIL import Image
from pptx import Presentation

fails = []


def check(what, ok, seen=""):
    print(f"{'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f": {str(seen)[:600]}"), flush=True)
    if not ok:
        fails.append(what)


def craft(steps, folder):
    report = json.loads(documental.craft(json.dumps(steps), str(folder)))["steps"]
    bad = [r for r in report if r["status"] != "ok"]
    if bad:
        raise SystemExit(f"{bad[0]}")
    return [r["result"][0] for r in report]


def edited(view, old, new, tmp, nth=0):
    """The PDF with the nth paragraph that holds `old` edited, as the user edits it."""
    f, out = tmp / "view.pdf", tmp / "edited.pdf"
    f.write_bytes(view)
    many = pymupdf.open(f).page_count
    open_ = {"tool": "doc_open", "args": {"path": str(f)}}
    lists = craft([open_] + [{"tool": "text_paragraphs", "args": {"doc": 1, "page": n + 1}} for n in range(many)], tmp)[1:]
    found = [(n + 1, p) for n, r in enumerate(lists) for p in r["paragraphs"] if old in p["text"]]
    page, p = found[nth]
    craft([open_, {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}},
           {"tool": "text_edit", "args": {"doc": 1, "page": page, "paragraph": p["paragraph"], "text": p["editor_text"].replace(old, new, 1)}},
           {"tool": "doc_save", "args": {"doc": 1, "path": str(out)}}], tmp)
    return out


def parts(file):
    with zipfile.ZipFile(file) as z:
        return {n: z.read(n) for n in z.namelist()}


def plain(data):
    """A part as text, its numbered characters written out."""
    import html
    return html.unescape(data.decode("utf-8")) if data[:1] == b"<" else data


def shape(pdf):
    """Where everything stands on every page, words left out."""
    doc = pymupdf.open("pdf", pdf)
    return [(len(p.get_image_info()), len(p.get_drawings()), [round(v) for v in p.rect]) for p in doc]


def one_word(file, old, new, tmp, nth=0, inside=None):
    name = f"{file.name}: «{old}» → «{new}»"
    view = office.pdf_of(file)[0]
    copy = edited(view, old, new, tmp, nth)
    dst = tmp / f"{file.stem} - edited{file.suffix}"
    done = save_back.save(copy, file, view, dst)
    check(f"{name}, written into the document itself", done["way"] == "own", done["notes"])
    if done["way"] != "own":
        return done
    a, b = parts(file), parts(dst)
    changed = [n for n in a if a[n] != b.get(n)]
    check(f"{name}, in one part", list(a) == list(b) and len(changed) == 1, changed)
    x, y = plain(a[changed[0]]), plain(b[changed[0]])
    i = next((i for i, (m, n) in enumerate(zip(x, y)) if m != n), 0)
    j = next((j for j, (m, n) in enumerate(zip(x[::-1], y[::-1])) if m != n), 0)
    was, now = x[max(i - 60, 0):len(x) - j + 40], y[max(i - 60, 0):len(y) - j + 40]
    if file.suffix == ".xlsx":      # a cell of a shared text now holds its own
        w = openpyxl.load_workbook(file), openpyxl.load_workbook(dst)
        cells = [(c.value, d.value) for s in w[0].sheetnames for r, q in zip(w[0][s], w[1][s]) for c, d in zip(r, q) if c.value != d.value]
        check(f"{name}, that cell alone", len(cells) == 1 and str(cells[0][1]).replace(str(new), "", 1) == str(cells[0][0]).replace(str(old), "", 1)
              or (len(cells) == 1 and isinstance(cells[0][1], (int, float))), cells)
    else:
        check(f"{name}, that word alone", x.replace(old, new, 1) == y or sum(x[:k] + new + x[k + len(old):] == y for k in range(len(x)) if x.startswith(old, k)) == 1, (was, now))
    again = office.pdf_of(dst)[0]
    check(f"{name}, the same look when opened again", shape(again) == shape(view), (shape(again), shape(view)))
    words = " ".join(p.get_text() for p in pymupdf.open("pdf", again))
    check(f"{name}, seen when opened again", save_back.key(new) in save_back.key(words), words[:300])
    return done


def picture():
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), (20, 120, 60)).save(buf, "PNG")
    buf.seek(0)
    return buf


def make(tmp):
    for lang, t in (("ar", ("تقرير الرحلة", "وصل القارب إلى الميناء عند الفجر ونام البحارة حتى الظهر", "البند", "حبال", "رأس التقرير")),
                    ("en", ("Trip report", "The boat reached the harbour at dawn and the crew slept until noon", "Item", "Ropes", "Report header"))):
        d = docx.Document()
        d.sections[0].header.paragraphs[0].text = t[4]
        d.add_heading(t[0], 1)
        p = d.add_paragraph(t[1])
        p.add_run(" (2031)").bold = True
        d.add_picture(picture())
        table = d.add_table(3, 2)
        table.style = "Table Grid"
        for c, v in zip((c for r in table.rows for c in r.cells), (t[2], "48", t[3], "48", "x", "7")):
            c.text = v
        d.add_paragraph(t[1])
        d.save(tmp / f"{lang}.docx")
        w = openpyxl.Workbook()
        s = w.active
        for row in ((t[2], 12.5, 3, "=B1*C1"), (t[3], 1250, 2, "=B2*C2"), (t[2], 0.25, 7, None), (t[0], None, None, "=SUM(D1:D2)")):
            s.append(row)
        s["B1"].number_format = s["B2"].number_format = "#,##0.00"
        s["B3"].number_format = "0%"
        w.save(tmp / f"{lang}.xlsx")
        q = Presentation()
        for title in (t[0], t[4]):
            page = q.slides.add_slide(q.slide_layouts[1])
            page.shapes.title.text = title
            page.placeholders[1].text = t[1]
        q.save(tmp / f"{lang}.pptx")


def main(argv):
    tmp = Path(tempfile.mkdtemp(prefix="docback-"))
    try:
        if "--real" in argv:
            rest = argv[argv.index("--real") + 1:]
            for file, old, new in zip(rest[::3], rest[1::3], rest[2::3]):
                old, _, nth = old.partition("#")
                one_word(Path(file), old, new, tmp, int(nth or 0))
            return 1 if fails else 0
        make(tmp)
        if "rules" not in argv:
            words(tmp)
        if "words" not in argv:
            rules(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL OK' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 1 if fails else 0


def words(tmp):
    one_word(tmp / "ar.docx", "القارب", "المركب", tmp, 1)      # the sentence stands twice: the second one
    one_word(tmp / "en.docx", "harbour", "port", tmp)
    one_word(tmp / "en.docx", "48", "52", tmp, 1)
    one_word(tmp / "ar.xlsx", "حبال", "أشرعة", tmp)
    one_word(tmp / "en.xlsx", "Item", "Thing", tmp, 1)         # a shared text of two cells
    one_word(tmp / "ar.pptx", "الظهر", "المساء", tmp, 1)
    one_word(tmp / "en.pptx", "noon", "night", tmp)
    # a new letter the page's own font does not hold, and a list's point in the text's font
    for lang, old, new in (("en", "noon", "night"), ("ar", "الظهر", "المساء")):
        q = Presentation(tmp / f"{lang}.pptx")
        for page in q.slides:
            for r in (r for s in page.shapes for p in s.text_frame.paragraphs for r in p.runs):
                r.font.name = "Carlito"
        q.save(tmp / f"{lang}-carlito.pptx")
        one_word(tmp / f"{lang}-carlito.pptx", old, new, tmp)


def rules(tmp):
    # A number in a cell that formulas read: it is written as a number, and they are worked out again.
    file = tmp / "en.xlsx"
    view = office.pdf_of(file)[0]
    done = save_back.save(edited(view, "1,250.00", "1,300.50", tmp), file, view, tmp / "n.xlsx")
    w = openpyxl.load_workbook(tmp / "n.xlsx")
    check("a number stays a number", done["way"] == "own" and w.active["B2"].value == 1300.5 and w.active["B2"].number_format == "#,##0.00", (done, w.active["B2"].value))
    check("what formulas make of it is worked out again", w.calculation.fullCalcOnLoad and w.active["D2"].value == "=B2*C2" and done["notes"], done)
    done = save_back.save(edited(view, "25%", "30%", tmp), file, view, tmp / "p.xlsx")
    check("a percentage", abs(openpyxl.load_workbook(tmp / "p.xlsx").active["B3"].value - 0.3) < 1e-9, done)

    # A formula's cell is left, and said.
    book = parts(file)
    with zipfile.ZipFile(tmp / "f.xlsx", "w") as z:
        for n, data in book.items():
            z.writestr(n, data.replace(b"<f>B1*C1</f><v></v>", b"<f>B1*C1</f><v>37.5</v>").replace(b"<f>B1*C1</f><v/>", b"<f>B1*C1</f><v>37.5</v>"))
    view = office.pdf_of(tmp / "f.xlsx")[0]
    done = save_back.save(edited(view, "37.5", "99", tmp), tmp / "f.xlsx", view, tmp / "f2.xlsx")
    check("a formula is left as it is and said", openpyxl.load_workbook(tmp / "f2.xlsx").active["D1"].value == "=B1*C1"
          and any("formula" in n for n in done["notes"]), done)

    # What has no sure place goes the other way, with its reason.
    file = tmp / "en.docx"
    view = office.pdf_of(file)[0]
    for what, change in (("a picture", lambda d: d[0].insert_image(pymupdf.Rect(300, 600, 360, 640), stream=picture().getvalue())),
                         ("a shape", lambda d: d[0].draw_rect(pymupdf.Rect(300, 600, 360, 640), fill=(1, 0, 0))),
                         ("the number of pages", lambda d: d.new_page())):
        d = pymupdf.open("pdf", view)
        change(d)
        (tmp / "e.pdf").write_bytes(d.tobytes())
        done = save_back.save(tmp / "e.pdf", file, view, tmp / "o.docx")
        check(f"«{what}» goes by the pages, and is said", done["way"] == "export" and what in done["notes"][0] and docx.Document(tmp / "o.docx"), done)
    try:
        save_back.save(tmp / "e.pdf", file, view, file)
        check("the original is refused as a place", False)
    except office.Refuse:
        check("the original is refused as a place", True)
    (tmp / "old.rtf").write_text(r"{\rtf1\ansi Old text\par}", encoding="ascii")
    check("the kinds and their endings", [save_back.format_of(f"a{e}") for e in (".doc", ".odt", ".xls", ".ods", ".ppt", ".odp", ".docm", ".rtf")]
          == [".docx", ".docx", ".xlsx", ".xlsx", ".pptx", ".pptx", ".docm", None])


raise SystemExit(main(sys.argv[1:]))
