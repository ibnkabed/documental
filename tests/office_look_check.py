"""What the document reader finds hard stands on the page where Word puts it: columns, nested
shapes, text boxes, diagrams, charts, drawings in headers and footers, tracked changes, right-to-left tables.
The files are made by make_office_cases.py, each in Arabic and English; words and coloured shapes are measured.

Usage: python -X utf8 tests/run.py office_look_check
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_office_cases
import office
import pymupdf

fails = []


def check(what, ok, seen=""):
    print(f"{'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f": {str(seen)[:400]}"), flush=True)
    if not ok:
        fails.append(what)


class Page:
    def __init__(self, page):
        self.w = page.rect.width
        self.words = [(w[4], pymupdf.Rect(w[:4])) for w in page.get_text("words")]
        self.text = page.get_text()
        self.fills = [("%02X%02X%02X" % tuple(round(c * 255) for c in d["fill"]), d["rect"]) for d in page.get_drawings() if d.get("fill")]
        self.pictures = len(page.get_image_info())

    def all(self, word):
        return [r for w, r in self.words if word in w or word[::-1] in w]

    def at(self, word):
        found = self.all(word)
        return found[0] if found else pymupdf.Rect(-9, -9, -9, -9)

    def fill(self, colour):
        """Where a colour stands, to a shade."""
        near = [r for c, r in self.fills if all(abs(int(c[i:i + 2], 16) - int(colour[i:i + 2], 16)) <= 2 for i in (0, 2, 4))]
        return near[0] if near else pymupdf.Rect(-9, -9, -9, -9)


def side(page, rect, rtl):
    """How far a thing stands from the edge a line of this language begins at."""
    return page.w - rect.x1 if rtl else rect.x0


def columns(p, notes, rtl, n):
    numbers = [next((r for w, r in p.words if w.strip(".") == str(i)), pymupdf.Rect()) for i in range(1, 7)]
    first, second = numbers[:3], numbers[3:]
    check(f"{n}: two columns, three paragraphs in each", all(abs(a.y0 - b.y0) < 3 for a, b in zip(first, second)) and first[0].y0 < first[1].y0 < first[2].y0, numbers)
    check(f"{n}: the first column on the side reading begins", side(p, first[0], rtl) < 90 < 200 < side(p, second[0], rtl), (first[0], second[0]))
    a, b = p.at("BREAK1"), p.at("BREAK2")
    check(f"{n}: a column break moves to the next column", abs(a.y0 - b.y0) < 3 and side(p, a, rtl) + 100 < side(p, b, rtl), (a, b))
    check(f"{n}: the sections follow one another", p.at("TWOEND").y0 < p.at("THREEEND").y0 < a.y0, "")
    check(f"{n}: nothing of the layout's own signs is printed", not any(c in p.text for c in "[]{}#"), p.text[-200:])


def shapes(p, notes, rtl, n):
    outer, inner, deep = p.fill("FCE4D6"), p.fill("E2EFDA"), p.fill("FFE699")
    check(f"{n}: a group in a group in a group", outer.is_valid and deep in inner + (-2, -2, 2, 2) and deep.width > 40, (outer, inner, deep))
    check(f"{n}: their words inside them", all(p.at(w).intersects(r) for w, r in zip(("الثاني", "الداخلي", "العميق") if rtl else ("Second", "Inner", "Deep"), (outer, inner, deep))), p.text)
    check(f"{n}: a star and a turned shape", p.fill("FFD966").width > 60 and p.fill("D9D2E9").height > 60, (p.fill("FFD966"), p.fill("D9D2E9")))
    check(f"{n}: the text goes round them in order", p.at("START").y0 < outer.y0 < p.at("MIDDLE").y0 < p.fill("FFD966").y0 < p.at("FINISH").y0, "")


def boxes(p, notes, rtl, n):
    check(f"{n}: a box is drawn once, not also as its old copy", not p.all("OLDBOX") and len(p.all("صندوق" if rtl else "box") or p.all("Box")) >= 1, p.text)
    check(f"{n}: words inside their boxes", p.at("INLINEBOX").intersects(p.fill("E2EFDA")) and p.fill("FFF2CC").width > 130, p.text)
    check(f"{n}: START, boxes, FINISH", p.at("START").y0 < p.fill("DDEEFF").y0 < p.fill("E2EFDA").y0 < p.at("FINISH").y0, "")


def changes(p, notes, rtl, n):
    check(f"{n}: what was deleted is not shown", not any(p.all(w) for w in ("MOVEDAWAY", "WHOLELINE", "DELETEDROW", "المحذوف" if rtl else "removed")), p.text)
    check(f"{n}: what was added is", all(p.all(w) for w in ("KEPT", "STAYS", "MOVEDHERE", "LIVEROW", "المضاف" if rtl else "inserted")), p.text)
    check(f"{n}: no empty row is left", p.at("FINISH").y0 - p.at("LIVEROW").y1 < 25, (p.at("LIVEROW"), p.at("FINISH")))


def table(p, notes, rtl, n):
    a, b, c = (p.at(w) for w in (("البند", "العدد", "السعر") if rtl else ("Item", "Count", "Price")))
    check(f"{n}: the first column on the side reading begins", (a.x0 > b.x0 > c.x0) if rtl else (a.x0 < b.x0 < c.x0), (a, b, c))
    check(f"{n}: the table begins at that margin", side(p, p.fill("DDEBF7"), rtl) < 80 and p.fill("DDEBF7").width > 390, p.fill("DDEBF7"))
    tall, up, down = p.at("TALL"), p.at("a1"), p.at("a2")
    check(f"{n}: a cell over two rows is in their middle", up.y0 < tall.y0 < down.y0, (tall, up, down))


def headers(p, notes, rtl, n):
    foot = p.fill("FCE4D6")
    check(f"{n}: the header's picture and shape", p.pictures >= 1 and p.at("الميناء" if rtl else "company").y0 < 72 and p.fill("E2EFDA").y0 < 60, (p.pictures, p.fill("E2EFDA")))
    check(f"{n}: the footer's group", foot.y0 > 740 and p.fill("C00000").y0 > 740 and p.at("التذييل" if rtl else "Footer").intersects(foot), foot)


def smartart(p, notes, rtl, n):
    steps = [p.all(w) for w in (("جمع", "فرز", "نقل") if rtl else ("Collect", "Sort", "Ship"))]
    check(f"{n}: the diagram as it was drawn, in the header and in the text", all(len(s) == 2 for s in steps) and p.fill("4472C4").width > 60, steps)


def charts(doc, notes, rtl, n):
    pages = [Page(x) for x in doc]
    text = "".join(p.text for p in pages)
    check(f"{n}: every chart is there", all(k.replace("_", "") in text for k in make_office_cases.KINDS), text[:300])
    check(f"{n}: the one kind not drawn is said", [x for x in notes if x.startswith("!") and "chart" in x] and len(doc) <= 8, notes)
    crowded = []
    for p in pages:
        numbers = [r for w, r in p.words if w.isdigit()]
        crowded += [(a, b) for i, a in enumerate(numbers) for b in numbers[i + 1:] if abs(a.x1 - b.x1) < 3 and 0 < abs(a.y0 - b.y0) < 5]
    check(f"{n}: no axis prints its numbers over one another", not crowded, crowded)


def slides(p, notes, rtl, n):
    words = ("المكتب", "المخزن", "الفرع") if rtl else ("Office", "Store", "Branch")
    check(f"{n}: every shape of the nested groups", all(p.all(w) for w in words) and p.fill("C0501E").width > 100, (p.text, p.fill("C0501E")))
    check(f"{n}: inside the slide", all(0 < p.at(w).x0 < p.w for w in words), [p.at(w) for w in words])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="officelook-"))
    try:
        for f in make_office_cases.make(tmp):
            what, lang = f.stem.rsplit("-", 1)
            pdf, notes = office.pdf_of(f)
            doc = pymupdf.open("pdf", pdf)
            globals()[what](doc if what == "charts" else Page(doc[0]), notes, lang == "ar", f.stem)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL OK' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 1 if fails else 0


raise SystemExit(main())
