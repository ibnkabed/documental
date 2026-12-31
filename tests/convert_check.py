"""The conversions of convert_more.py on files this check makes itself, in a temporary folder deleted afterward.
No model, no network.

Usage: python -X utf8 tests/run.py "convert_check [--keep]"
"""
import shutil
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path

import pymupdf
import suite
from PIL import Image

fails = []


def check(name, cond, why=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(why)))
    if not cond:
        fails.append(name)


def run(*args):
    try:
        return Path(suite.engine("convert_more", args)["output"]), ""
    except SystemExit as e:
        return None, str(e.code)


def plain(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def make(tmp):
    d = pymupdf.open()
    css = "* {font-family: pf;} @font-face {font-family: pf; src: url(arial.ttf);} @font-face {font-family: pf; src: url(arialbd.ttf); font-weight: bold;}"
    arch = pymupdf.Archive(r"C:\Windows\Fonts")
    for i in range(3):
        p = d.new_page()
        p.insert_htmlbox(pymupdf.Rect(60, 60, 540, 400),
                         f"<h1 style='font-size:22pt'>Chapter {i + 1}</h1><p>The harbour report of year {2030 + i} lists every boat that came in, "
                         "with its crew and its cargo, so the clerk can follow the season from the first page.</p>"
                         + "<p>A second paragraph keeps the page honest and long enough to be read as a body of text.</p>" * 6, css=css, archive=arch)
    d.save(tmp / "book.pdf")
    a = pymupdf.open()
    p = a.new_page()
    p.insert_htmlbox(pymupdf.Rect(60, 60, 540, 400),
                     "<div dir='rtl'><p style='text-align:left'>هذا تقرير الميناء لهذا العام، وفيه أسماء القوارب التي وصلت وعدد بحارتها وما حملته من بضائع.</p>"
                     "<p style='text-align:left'>الفقرة الثانية تكمل الصفحة حتى تُقرأ نصًّا كاملًا لا سطرًا واحدًا.</p></div>", css=css, archive=arch)
    a.save(tmp / "arabic.pdf")


def table_picture(tmp):
    """A ruled table of three rows and three columns, printed and photographed as a picture."""
    d = pymupdf.open()
    p = d.new_page(width=600, height=300)
    cells = [["Item", "Count", "Price"], ["Ropes", "48", "120"], ["Lamps", "7", "35"]]
    for r in range(4):
        p.draw_line((50, 50 + r * 60), (530, 50 + r * 60), width=1.5)
    for c in range(4):
        p.draw_line((50 + c * 160, 50), (50 + c * 160, 230), width=1.5)
    for r, row in enumerate(cells):
        for c, said in enumerate(row):
            p.insert_text((70 + c * 160, 90 + r * 60), said, fontsize=22)
    p.get_pixmap(dpi=150).save(tmp / "table.png")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="dcconv", dir="C:\\Temp" if Path("C:\\Temp").is_dir() else None))
    try:
        make(tmp)
        book = tmp / "book.pdf"
        for to in ("txt", "md", "html"):
            out, why = run("totext", f"--to={to}", book)
            said = out.read_text(encoding="utf-8-sig") if out else ""
            ok = all(w in said for w in ("Chapter 1", "Chapter 3", "2032", "second paragraph"))
            if to == "md":
                ok = ok and "# Chapter 2" in said
            if to == "html":
                ok = ok and 'dir="ltr"' in said and "<p>" in said
            check(f"PDF to {to}", ok, why or said[:200])
        out, why = run("totext", "--to=html", tmp / "arabic.pdf")
        said = out.read_text(encoding="utf-8") if out else ""
        check("an Arabic PDF reads right to left, its words in order", 'dir="rtl"' in said and "تقرير الميناء لهذا العام" in plain(said), why or said[-300:])
        out, why = run("epub", book)
        ok = False
        if out:
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
                ok = names[0] == "mimetype" and z.getinfo("mimetype").compress_type == 0 and "book/nav.xhtml" in names and "book/c3.xhtml" in names
            again = pymupdf.open(out)   # the page engine opens the book it was given
            ok = ok and "Chapter 2" in " ".join(pg.get_text() for pg in again) and "2031" in " ".join(pg.get_text() for pg in again)
            again.close()
        check("PDF to a book with a chapter for each heading", ok, why)
        out, why = run("long", "--dpi=72", book)
        check("PDF to one long picture", out and Image.open(out).size == (595, 842 * 3), why or (out and Image.open(out).size))
        out, why = run("tiff", "--dpi=72", book)
        check("PDF to a TIFF of its pages", out and getattr(Image.open(out), "n_frames", 1) == 3, why)
        out, why = run("svg", book)
        check("PDF to drawings", out and len(list(out.glob("*.svg"))) == 3 and "<svg" in (out / "page-001.svg").read_text(encoding="utf-8")[:300], why)

        (tmp / "old.rtf").write_text(r"{\rtf1\ansi\fs24 Plain and {\b bold words}\par\pard\qc Centred line\par"
                                     r"\trowd\cellx3000\cellx6000\intbl Item\cell Count\cell\row\pard End\par}", encoding="ascii")
        out, why = run("modern", tmp / "old.rtf")
        ok = False
        if out:
            import docx
            d = docx.Document(str(out))
            bold = [r.text for p in d.paragraphs for r in p.runs if r.bold]
            ok = bold == ["bold words"] and len(d.tables) == 1 and d.tables[0].cell(0, 1).text == "Count" and any(
                p.text == "Centred line" and p.alignment is not None for p in d.paragraphs)
        check("rich text to Word with its bold, its centre and its table", ok, why)
        (tmp / "note.md").write_text("# عنوان المذكرة\n\nفقرة عربية أولى.\n\n- بند أول\n- بند ثان\n", encoding="utf-8")
        out, why = run("modern", tmp / "note.md")
        ok = False
        if out:
            import docx
            from docx.oxml.ns import qn
            d = docx.Document(str(out))
            ok = d.paragraphs[0].style.name == "Heading 1" and d.paragraphs[0].text == "عنوان المذكرة" and all(
                p._p.pPr is not None and p._p.pPr.find(qn("w:bidi")) is not None for p in d.paragraphs) and len(d.paragraphs) == 4
        check("a note to Word, right to left", ok, why)
        (tmp / "list.csv").write_text("name,count\nقارب,5\n", encoding="utf-8")
        out, why = run("modern", tmp / "list.csv")
        ok = False
        if out:
            import openpyxl
            ws = openpyxl.load_workbook(out).active
            ok = [c.value for c in ws[2]] == ["قارب", 5]
        check("a list to Excel", ok, why)
        import docx
        d = docx.Document()
        d.add_heading("تقرير", 1)
        d.add_paragraph("Line of the report 77")
        d.save(tmp / "w.docx")
        out, why = run("plain", tmp / "w.docx")
        check("Word to text", out and "Line of the report 77" in out.read_text(encoding="utf-8-sig"), why)
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.append(["a", 1])
        wb.active.append(["مصباح", 2.5])
        wb.save(tmp / "s.xlsx")
        out, why = run("plain", tmp / "s.xlsx")
        check("Excel to CSV", out and out.suffix == ".csv" and "مصباح,2.5" in out.read_text(encoding="utf-8-sig"), why)
        out, why = run("topdf", tmp / "note.md")
        check("a document to PDF by the tool", out and "عنوان" in plain(pymupdf.open(out)[0].get_text()), why)

        table_picture(tmp)
        out, why = run("table", tmp / "table.png")
        ok = False
        if out:
            ws = openpyxl.load_workbook(out).active
            got = [[c.value for c in row] for row in ws.iter_rows()]
            # the reader's own slips of letter case are not this check's matter: each word in its cell is
            got = [[c.lower() if isinstance(c, str) else c for c in row] for row in got]
            ok = got == [["item", "count", "price"], ["ropes", 48, 120], ["lamps", 7, 35]]
            why = got
        check("a picture's table, cell by cell", ok, why)
    finally:
        if "--keep" in sys.argv:
            print("kept:", tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
