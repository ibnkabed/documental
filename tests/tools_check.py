"""Checks every tool of pdf_tools.py on files it makes itself, in a short temporary folder that
is deleted afterwards (or kept with --keep). No model, no network.

Usage: python -X utf8 tests/run.py "tools_check [--keep]"
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pymupdf
import suite

fails = []


def text(page):
    """Page text with Arabic presentation forms folded to plain letters."""
    import unicodedata
    return unicodedata.normalize("NFKC", page.get_text())


class Ran:
    def __init__(self, notes="", error=""):
        self.stdout, self.stderr, self.returncode = notes, error, 1 if error else 0


def run(*args, password=None, ok=True):
    lines = []
    token = suite.TELL.set(lines.append)
    try:
        r = suite.engine("pdf_tools", args, password)
        return Path(r["output"]), Ran("\n".join(lines))
    except SystemExit as e:
        if ok:
            fails.append(f"{args[0]}: {e.code}")
        return None, Ran(error=str(e.code))
    finally:
        suite.TELL.reset(token)


def check(name, cond, why=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + why))
    if not cond:
        fails.append(name + " " + why)


def make(work):
    d = pymupdf.open()
    css = "* {font-family: pf;} @font-face {font-family: pf; src: url(arial.ttf);}"
    arch = pymupdf.Archive(r"C:\Windows\Fonts")
    for i in range(4):
        p = d.new_page()
        p.insert_htmlbox(pymupdf.Rect(60, 60, 540, 300),
                         f"<h2>الصفحة {i + 1} Page</h2><p>هذا نص عربي للتجربة، and some English words.</p>"
                         "<table border=1><tr><th>الفحص</th><th>النتيجة</th></tr><tr><td>Glucose</td><td>95</td></tr>"
                         "<tr><td>HbA1c</td><td>5.4</td></tr></table>", css=css, archive=arch)
        for k in range(4):   # a ruled table, as most reports draw them
            p.draw_line((60, 320 + k * 18), (360, 320 + k * 18))
        for x in (60, 210, 360):
            p.draw_line((x, 320), (x, 374))
        for k, (u, v) in enumerate([("Test", "Result"), ("Glucose", "95"), ("HbA1c", "5.4")]):
            p.insert_text((66, 333 + k * 18), u, fontsize=10)
            p.insert_text((216, 333 + k * 18), v, fontsize=10)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 900, 600), 0)
        pix.set_rect(pix.irect, (40 * i, 120, 200))
        p.insert_image(pymupdf.Rect(60, 400, 360, 600), pixmap=pix)
    d[2].set_rotation(90)
    a = work / "a.pdf"
    d.save(str(a))
    b = pymupdf.open(str(a))
    b[1].insert_text((300, 700), "added words here", fontsize=12)
    b.save(str(work / "b.pdf"))
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 600), 0)
    pix.set_rect(pix.irect, (250, 250, 250))
    pix.save(str(work / "pic.png"))
    return a


def main():
    keep = "--keep" in sys.argv
    work = Path(tempfile.mkdtemp(prefix="pft-", dir=os.environ.get("TEMP")))
    try:
        a = make(work)
        n = 4
        out, _ = run("merge", a, work / "b.pdf", work / "pic.png")
        check("merge", out and pymupdf.open(out).page_count == 9 and len(pymupdf.open(out).get_toc()) == 3)
        out, _ = run("split", "--pages=1-2,3,4", a)
        check("split ranges", out and len(list(out.glob("*.pdf"))) == 3)
        out, _ = run("split", "--each", a)
        check("split each", out and len(list(out.glob("*.pdf"))) == n)
        out, r = run("compress", "--level=strong", a)
        check("compress", out and out.stat().st_size <= a.stat().st_size, r.stdout[-200:])
        out, _ = run("rotate", "--angle=90", "--pages=1", a)
        check("rotate", out and pymupdf.open(out)[0].rotation == 90 and pymupdf.open(out)[2].rotation == 90)
        out, _ = run("organize", "--order=4,1", a)
        check("organize order", out and pymupdf.open(out).page_count == 2 and "4" in pymupdf.open(out)[0].get_text())
        out, _ = run("organize", "--delete=2", a)
        check("organize delete", out and pymupdf.open(out).page_count == 3)
        out, _ = run("crop", "--auto", a)
        if out:
            c = pymupdf.open(out)
            check("crop auto", c[0].rect.width < 500 and "الصفحة" in text(c[0]) and c[2].rect.width < 800,
                  f"{c[0].rect} {c[2].rect}")
        out, _ = run("crop", "--mm=10,10,10,10", a)
        check("crop mm", out and abs(pymupdf.open(out)[0].rect.width - (595 - 56.7)) < 2)
        out, _ = run("images", "--dpi=50", "--format=jpg", a)
        check("images", out and len(list(out.glob("*.jpg"))) == n)
        out, _ = run("frompics", work / "pic.png", work / "pic.png")
        check("frompics", out and pymupdf.open(out).page_count == 2)
        out, _ = run("numbers", "--format=صفحة {n} من {total}", "--skip=1", a)
        if out:
            t = text(pymupdf.open(out)[3])
            check("numbers", "3" in t and "من" in t, t[-80:])
        out, _ = run("watermark", "--text=نسخة للمراجعة", a)
        check("watermark", out and "للمراجعة" in text(pymupdf.open(out)[0]) + text(pymupdf.open(out)[2]))
        out, _ = run("protect", a, password="test-1234")
        check("protect", out and pymupdf.open(out).needs_pass)
        if out:
            back, _ = run("unlock", out, password="test-1234")
            check("unlock", back and not pymupdf.open(back).needs_pass)
            _, r = run("unlock", out, password="wrong", ok=False)
            check("unlock wrong password refused", r.returncode != 0)
        broken = work / "broken.pdf"
        data = a.read_bytes()
        broken.write_bytes(data[:data.rfind(b"xref")])   # the cross-reference table cut off
        out, _ = run("repair", broken)
        check("repair", out and pymupdf.open(out).page_count == n)
        out, r = run("excel", a)
        if out:
            import openpyxl
            wb = openpyxl.load_workbook(out)
            vals = [c.value for ws in wb for row in ws.iter_rows() for c in row]
            check("excel", 95 in vals and "Glucose" in vals, str(vals[:10]))
        out, _ = run("word", a)
        if out:
            import docx
            txt = "\n".join(p.text for p in docx.Document(str(out)).paragraphs)
            tbl = " ".join(c.text for t in docx.Document(str(out)).tables for row in t.rows for c in row.cells)
            check("word", "Page" in txt + tbl and ("عربي" in txt + tbl), (txt + tbl)[:120])
        out, r = run("compare", a, work / "b.pdf")
        check("compare", out and pymupdf.open(out).page_count == n and "2" in r.stdout, r.stdout[-200:])
        _, r = run("organize", "--order=9", a, ok=False)
        check("bad page refused", r.returncode != 0 and "there is no page" in r.stderr)
        out, r = run("pdfa", a)
        if out:
            meta = pymupdf.open(out).get_xml_metadata()
            check("pdfa", "pdfaid:part" in meta and "2" in meta, r.stdout[-200:])
        out, _ = run("pptx", a)
        check("pptx", out and out.stat().st_size > 5000)
    finally:
        if keep:
            print("kept:", work)
        else:
            shutil.rmtree(work, ignore_errors=True)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED:\n" + "\n".join(fails)))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
