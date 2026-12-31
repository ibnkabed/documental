"""The tools of pdf_more.py on files this check makes itself, in a temporary folder deleted afterward.
No model, no network.

Usage: python -X utf8 tests/run.py "pdf_more_check [--keep]"
"""
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pymupdf
import suite
from PIL import Image, ImageDraw

fails = []
os.environ["DOCUMENTAL_NO_CLIPBOARD"] = "1"   # what the user copied stays theirs


def check(name, cond, why=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(why)))
    if not cond:
        fails.append(name)


def run(*args, module="pdf_more"):
    lines = []
    token = suite.TELL.set(lines.append)
    try:
        return Path(suite.engine(module, args)["output"]), "\n".join(lines)
    except SystemExit as e:
        return None, str(e.code)
    finally:
        suite.TELL.reset(token)


def numbers(page):
    """The page numbers printed on a sheet, left to right then top to bottom."""
    words = [w for w in page.get_text("words") if w[4].startswith("P")]
    words.sort(key=lambda w: (round(w[1] / 60), w[0]))
    return [int(w[4][1:]) for w in words]


def make(tmp):
    d = pymupdf.open()
    for i in range(6):
        p = d.new_page()
        p.insert_text((200, 400), f"P{i + 1}", fontsize=60, color=(0.8, 0.1, 0.1))
    d.save(tmp / "six.pdf")
    b = pymupdf.open()
    for i in range(5):
        p = b.new_page()
        if i in (0, 2, 4):
            p.insert_text((100, 200), f"Kept page {i + 1}", fontsize=30)
        elif i == 3:   # a scanned empty sheet: a white picture with two specks
            im = Image.new("L", (600, 800), 255)
            ImageDraw.Draw(im).point([(100, 100), (400, 500)], fill=60)
            buf = io.BytesIO()
            im.save(buf, "PNG")
            p.insert_image(p.rect, stream=buf.getvalue())
    b.save(tmp / "blanks.pdf")
    m = pymupdf.open()
    m.new_page(width=300, height=400).insert_text((40, 100), "Small upright", fontsize=20)
    m.new_page(width=800, height=500).insert_text((40, 100), "Wide page", fontsize=20)
    m.save(tmp / "mixed.pdf")


def asking(tmp):
    """What “Ask the file” does before its model: the file in parts that know their pages, and the parts nearest a question."""
    import pdf_ai
    import pdf_ask
    css = "* {font-family: pf;} @font-face {font-family: pf; src: url(arial.ttf);}"
    arch = pymupdf.Archive(r"C:\Windows\Fonts")
    said = ["The rent of the warehouse is 4200 riyals a month, paid on the first day.",
            "Boats are repaired in winter, when the harbour is quiet and the crews are at home.",
            "<span dir='rtl'>تُدفع رواتب البحّارة في اليوم الخامس من كل شهر، ومقدارها 3100 ريال.</span>",
            "The lighthouse keeper writes the weather in a ledger every morning before sunrise."]
    d = pymupdf.open()
    for line in said:
        d.new_page().insert_htmlbox(pymupdf.Rect(60, 60, 540, 300), f"<p>{line}</p>", css=css, archive=arch)
    d.save(tmp / "ledger.pdf")
    doc = pymupdf.open(tmp / "ledger.pdf")
    parts = pdf_ask.passages(pdf_ai.read(doc, list(range(doc.page_count))))
    check("a file in parts, each knowing its page", [p for p, _t in parts] == [1, 2, 3, 4], parts)
    first = lambda q: parts[pdf_ask.nearest(parts, q)[0]][0]   # noqa: E731
    check("the part nearest an English question", first("How much is the warehouse rent?") == 1)
    check("the part nearest an Arabic question, its article and marks aside", first("متى يدفع راتب البحارة؟") == 3)
    check("a question of no word in the file finds nothing", pdf_ask.nearest(parts, "zeppelin airships") == [])
    # a real Arabic paper whose first line lies at the page's top and holds numbers and a Latin word
    real = pymupdf.open(Path(__file__).resolve().parent / "samples" / "lo-arabic.pdf")
    items = [t for _k, t in pdf_ai.read(real, [0])[0].items]
    check("a number inside an Arabic line at the page's edge is read, the line whole", len(items) == 2 and "V5.2.1 ناقص 3.99 نقطة" in items[0]
          and "Brier عن 0.12547 إلا قليلًا" in items[1], items)
    cells = pdf_ai.whole_lines([pdf_ai.Row("السعر ", (400, 100, 440, 112), 12, False), pdf_ai.Row("120", (380, 100, 399, 112), 12, False),
                                pdf_ai.Row("العدد", (200, 100, 230, 112), 12, False)])
    check("pieces a wide gap apart stay apart, as a table's cells", [c.text for c in cells] == ["السعر 120", "العدد"], [c.text for c in cells])
    out, why = run("ask", "--question=??", tmp / "ledger.pdf", module="pdf_ask")
    check("a question must be written", out is None and "question" in why, why)
    got = pdf_ask.pieces("One. Two! " + "Long sentence here. " * 200)
    check("a long text is said in pieces cut at sentence ends", len(got) > 1 and all(len(g) <= 1830 and g[-1] in ".!" for g in got), [len(g) for g in got])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="dcpdf", dir="C:\\Temp" if Path("C:\\Temp").is_dir() else None))
    try:
        make(tmp)
        six = tmp / "six.pdf"
        out, why = run("blank", tmp / "blanks.pdf")
        ok = False
        if out:
            d = pymupdf.open(out)
            ok = d.page_count == 3 and all("Kept" in p.get_text() for p in d) and "2,4" in why
            d.close()
        check("blank pages go, a scanned empty sheet among them", ok, why)
        out, why = run("blank", six)
        check("a file with no blank page is left alone", out is None and "no empty page" in why, why)

        out, why = run("pagesize", "--size=a4", tmp / "mixed.pdf")
        ok = False
        if out:
            d = pymupdf.open(out)
            sizes = [(round(p.rect.width), round(p.rect.height)) for p in d]
            ok = sizes == [(595, 842), (842, 595)] and "Small upright" in d[0].get_text() and "Wide" in d[1].get_text()
            d.close()
        check("every page on A4, a wide page on its side", ok, why)
        out, why = run("pagesize", "--size=same", "--margin=20", six)
        ok = False
        if out:
            d = pymupdf.open(out)
            box = pymupdf.Rect()
            for w in d[0].get_text("words"):
                box |= pymupdf.Rect(w[:4])
            before = pymupdf.Rect()
            for w in pymupdf.open(six)[0].get_text("words"):
                before |= pymupdf.Rect(w[:4])
            ok = round(d[0].rect.width) == 595 and box.width < 0.95 * before.width   # the page shrank to make the margin
            d.close()
        check("a margin is added inside the same paper", ok, why)

        out, why = run("nup", "--per=2", six)
        ok = False
        if out:
            d = pymupdf.open(out)
            ok = d.page_count == 3 and d[0].rect.width > d[0].rect.height and [numbers(p) for p in d] == [[1, 2], [3, 4], [5, 6]]
            d.close()
        check("two pages on a sheet", ok, why)
        out, why = run("nup", "--per=4", "--order=rtl", six)
        ok = False
        if out:
            d = pymupdf.open(out)
            ok = d.page_count == 2 and [numbers(p) for p in d] == [[2, 1, 4, 3], [6, 5]]
            d.close()
        check("four on a sheet, from the right", ok, why)

        out, why = run("booklet", six)
        ok = False
        if out:
            d = pymupdf.open(out)
            # 6 pages make 8: sheet 1 front 8|1, back 2|7; sheet 2 front 6|3, back 4|5 (7 and 8 are empty)
            ok = [numbers(p) for p in d] == [[1], [2], [6, 3], [4, 5]] and "empty page(s) were added" in why
            d.close()
        check("a booklet's sheets in folding order", ok, why)
        out, why = run("booklet", "--order=rtl", six)
        ok = False
        if out:
            d = pymupdf.open(out)
            ok = [numbers(p) for p in d] == [[1], [2], [3, 6], [5, 4]]
            d.close()
        check("a right-to-left booklet mirrors each sheet", ok, why)

        out, why = run("gray", six)
        ok = False
        if out:
            pix = pymupdf.open(out)[0].get_pixmap(dpi=40, colorspace=pymupdf.csRGB)
            s = pix.samples
            ok = all(abs(s[i] - s[i + 2]) < 12 for i in range(0, len(s), 3)) and min(s) < 200
        check("colours turned to grey, the ink kept", ok, why)

        photo = Image.new("RGB", (300, 200), (20, 120, 200))
        buf = io.BytesIO()
        photo.save(buf, "JPEG", quality=90)
        d = pymupdf.open()
        p = d.new_page()
        p.insert_image(pymupdf.Rect(50, 50, 350, 250), stream=buf.getvalue())
        d.new_page().insert_image(pymupdf.Rect(50, 50, 350, 250), stream=buf.getvalue())   # the same picture again
        d.save(tmp / "withpics.pdf")
        out, why = run("pictures", tmp / "withpics.pdf")
        got = sorted(out.iterdir()) if out else []
        check("the file's pictures as they are, each once", len(got) == 1 and got[0].read_bytes() == buf.getvalue(), why)
        out, why = run("pictures", six)
        check("a file with no picture says so", out is None and "no pictures" in why, why)

        code, why = run("qr", "--text=INV-2031-0042", module="image_tools")
        check("a code to print", bool(code), why)
        if code:
            held = tmp / "code.png"
            shutil.move(code, held)
            d = pymupdf.open()
            d.new_page().insert_text((100, 100), "No code here")
            d.new_page().insert_image(pymupdf.Rect(150, 200, 400, 450), filename=str(held))
            d.save(tmp / "coded.pdf")
            out, why = run("codes", tmp / "coded.pdf")
            check("the code on a page is read with its page", out and out.read_text(encoding="utf-8-sig").strip() == "Page 2: INV-2031-0042", why)

        css = "* {font-family: pf;} @font-face {font-family: pf; src: url(arial.ttf);}"
        arch = pymupdf.Archive(r"C:\Windows\Fonts")
        for name, said in (("one", "The harbour ledger names the boat Albatross and its captain for the whole season of the year."),
                           ("two", "Nothing about ships is written in this second file, only weather notes for a long winter month."),
                           ("three", "<span dir='rtl'>وصلَ القاربُ إلى الميناء عند الفجر، وكان البحّارة قد أنهوا الرحلة الطويلة بسلام هذا العام.</span>")):
            d = pymupdf.open()
            d.new_page().insert_htmlbox(pymupdf.Rect(60, 60, 540, 300), f"<p>{said}</p>", css=css, archive=arch)
            d.new_page().insert_htmlbox(pymupdf.Rect(60, 60, 540, 300), "<p>Second page with the Albatross again, at the end of this file.</p>" if name == "one"
                                        else "<p>An ordinary last page that says nothing to look for in it.</p>", css=css, archive=arch)
            d.save(tmp / f"{name}.pdf")
        out, why = run("search", "--text=albatross", tmp / "one.pdf", tmp / "two.pdf", tmp / "three.pdf")
        said = " ".join(p.get_text() for p in pymupdf.open(out)) if out else ""
        check("words found by file and page, whatever their case", "one.pdf" in said and "two.pdf" not in said and said.count("Albatross") >= 2, why or said[:300])
        out, why = run("search", "--text=القارب الى الميناء", tmp / "one.pdf", tmp / "three.pdf")
        said = " ".join(p.get_text() for p in pymupdf.open(out)) if out else ""
        check("Arabic found without its marks or hamza", "three.pdf" in said and "one.pdf" not in said, why or said[:300])
        out, why = run("search", "--text=zeppelin", tmp / "one.pdf", tmp / "two.pdf")
        check("nothing found is said, not written", out is None and "was not found" in why, why)
        asking(tmp)
    finally:
        if "--keep" in sys.argv:
            print("kept:", tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
