"""Word, Excel, PowerPoint and text files made here become PDF inside the app, with every word and page
(no LibreOffice and no Microsoft Office).

Usage: python -X utf8 tests/run.py office_check
"""
import shutil
import tempfile
import unicodedata
from pathlib import Path

import docx
import openpyxl
import pymupdf
import suite
from pptx import Presentation

fails = []


def plain(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def check(file, words, pages=None):
    try:
        doc = pymupdf.open(suite.engine("office", [file])["output"])
        text = plain(" ".join(p.get_text() for p in doc))
        lost = [w for w in words if w not in text]
        ok = not lost and (pages is None or doc.page_count == pages)
        print(f"{'ok  ' if ok else 'FAIL'} {file.name}: {doc.page_count} page(s)" + (f", lost {lost}" if lost else ""))
        doc.close()
    except SystemExit as e:
        ok = False
        print(f"FAIL {file.name}: {e.code}")
    if not ok:
        fails.append(file.name)


def more(tmp):
    """Rich text with its looks, and the books, pages and messages."""
    arabic = "".join(f"\\u{ord(c)}?" for c in "عنوان عربي")
    (tmp / "rich.rtf").write_text(
        r"{\rtf1\ansi\ansicpg1256{\fonttbl{\f0 Arial;}}{\*\generator Hidden words;}\f0\fs24 Plain start {\b Bold part} and {\i slanted}\par "
        r"\pard\qc\fs40 " + arabic + r"\par \pard\fs24 \'e3\'d1\'cd\'c8\'c7\par "
        r"\trowd\cellx3000\cellx6000\intbl Item\cell Count\cell\row\trowd\cellx3000\cellx6000\intbl Ropes\cell 48\cell\row\pard After table\par}",
        encoding="ascii")
    check(tmp / "rich.rtf", ["Plain start", "Bold part", "slanted", "عنوان عربي", "مرحبا", "Ropes", "48", "After table"], 1)
    made = pymupdf.open(tmp / "rich - converted.pdf")
    spans = [s for b in made[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]]
    bold = any("Bold" in s["text"] and (s["flags"] & 16 or "bold" in s["font"].lower()) for s in spans)
    hidden = "Hidden" in made[0].get_text()
    ruled = len(made[0].get_drawings()) >= 4
    made.close()
    for name, ok in (("rtf keeps bold", bold), ("rtf leaves out what is not text", not hidden), ("rtf draws its table", ruled)):
        print(("ok   " if ok else "FAIL ") + name)
        if not ok:
            fails.append(name)
    (tmp / "page.html").write_text(
        "<html><head><meta charset='utf-8'><title>t</title><style>p{color:red}</style><script>var hidden = 'Scripted';</script></head>"
        "<body><h1>صفحة محفوظة</h1><p>Saved page 2032 with a <b>bold</b> word.</p><table><tr><td>Lamp</td><td>12</td></tr></table></body></html>",
        encoding="utf-8")
    check(tmp / "page.html", ["صفحة محفوظة", "Saved page 2032", "Lamp", "12"], 1)
    import zipfile
    with zipfile.ZipFile(tmp / "book.epub", "w") as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata/>'
                   '<manifest><item id="a" href="text/one.xhtml" media-type="application/xhtml+xml"/>'
                   '<item id="b" href="text/two.xhtml" media-type="application/xhtml+xml"/></manifest>'
                   '<spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
        z.writestr("OEBPS/text/one.xhtml", "<html><body><h1>الفصل الأول</h1><p>بدأت الرحلة عند الفجر.</p></body></html>")
        z.writestr("OEBPS/text/two.xhtml", "<html><body><h1>Chapter Two</h1><p>The harbour was quiet in 1931.</p></body></html>")
    check(tmp / "book.epub", ["الفصل الأول", "الرحلة", "Chapter Two", "1931"], 2)
    (tmp / "letter.eml").write_bytes(
        "From: Sara <sara@example.com>\r\nTo: omar@example.com\r\nSubject: =?utf-8?b?2YXZiNi52K8g2KfZhNin2KzYqtmF2KfYuQ==?=\r\n"
        "Date: Mon, 01 Dec 2031 10:00:00 +0300\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n"
        "Content-Transfer-Encoding: 8bit\r\n\r\nنلتقي يوم الخميس.\r\nRoom 14 at noon.\r\n".encode("utf-8"))
    check(tmp / "letter.eml", ["sara@example.com", "موعد الاجتماع", "الخميس", "Room 14"], 1)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="dc_"))
    try:
        d = docx.Document()
        d.add_heading("تقرير الرحلة", 1)
        d.add_paragraph("وصل القارب إلى الميناء عند الفجر، and the crew slept until noon.")
        t = d.add_table(2, 2)
        t.style = "Table Grid"
        for c, v in zip((c for r in t.rows for c in r.cells), ("البند", "العدد", "Ropes", "48")):
            c.text = v
        d.add_page_break()
        d.add_paragraph("الصفحة الثانية")
        d.save(tmp / "word.docx")
        check(tmp / "word.docx", ["Ropes", "48", "crew slept", "القارب", "الثانية"], 2)
        wb = openpyxl.Workbook()
        for row in (("الصنف", "السعر"), ("Lamp", 12.5), ("مصباح", 30)):
            wb.active.append(row)
        wb.save(tmp / "sheet.xlsx")
        check(tmp / "sheet.xlsx", ["Lamp", "12.5", "مصباح", "30"], 1)
        # A form whose unused rows and columns are hidden states the last row and column of the sheet, with borders
        # there; a million rows were once laid out and the memory ran out (the user's grade sheets).
        from openpyxl.styles import Border, Side
        hidden, edge = wb.create_sheet("hidden"), Border(bottom=Side(style="thin"))
        hidden.append(["Sail", 44])
        hidden.cell(1048576, 3).border = hidden.cell(2, 16384).border = edge
        hidden.row_dimensions[1048576].hidden = True
        hidden.sheet_format.zeroHeight, hidden.sheet_format.customHeight = True, True
        hidden.column_dimensions.group("D", "XFD", hidden=True)
        wb.save(tmp / "hidden.xlsx")
        check(tmp / "hidden.xlsx", ["Lamp", "Sail", "44"], 2)
        p = Presentation()
        for title in ("خطة الأسبوع", "Second slide"):
            s = p.slides.add_slide(p.slide_layouts[1])
            s.shapes.title.text = title
            s.placeholders[1].text = "Harbour visit 2031"
        p.save(tmp / "slides.pptx")
        check(tmp / "slides.pptx", ["خطة", "Second slide", "2031"], 2)
        (tmp / "note.txt").write_text("سطر أول\nLine two 77\n", encoding="utf-8")
        check(tmp / "note.txt", ["Line two 77", "سطر أول"], 1)
        (tmp / "list.csv").write_text("name,count\nقارب,5\n", encoding="utf-8")
        check(tmp / "list.csv", ["name", "قارب", "5"], 1)
        (tmp / "page.rtf").write_text(r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0\fs28 Rich text 31\par}", encoding="ascii")
        check(tmp / "page.rtf", ["Rich text 31"], 1)
        more(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("OK" if not fails else "FAIL " + ", ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
