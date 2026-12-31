"""The likeness of a copy to its original: an identical one gives 100%, and one known change each lowers the
figure and is named in its own line.

Usage: python -X utf8 tests/run.py likeness_check
"""
import sys
import tempfile
import time
from pathlib import Path

import likeness
import pymupdf

fails = []


def check(name, cond, why=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(why)), flush=True)
    if not cond:
        fails.append(name)


def picture(shade):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), False)
    pix.set_rect(pix.irect, shade)
    pix.set_rect(pymupdf.IRect(10, 10, 30, 30), (20, 40, 160))
    return pix.tobytes("png")


def paper(out, word="quarterly", size=12, font="helv", colour=(0, 0, 0), at=(320, 300), icon=True, line=(0, 0, 0), shift=0, tall=842, pages=1):
    doc = pymupdf.open()
    for n in range(pages):
        page = doc.new_page(width=595, height=tall)
        for i in range(25):
            page.insert_text((60, 80 + 16 * i), f"Line {i + 1} of the report, page {n + 1}, with several plain words in it.", fontsize=11)
        page.insert_text((60 + shift, 560), f"The {word} figures", fontsize=size, fontname=font, color=colour)
        page.insert_image(pymupdf.Rect(*at, at[0] + 120, at[1] + 80), stream=picture((230, 120, 40)))
        page.draw_line((60, 600), (500, 600), color=line, width=1.5)
        if icon:
            page.draw_circle((100, 660), 18, color=(0, 0.4, 0.2), fill=(0.2, 0.7, 0.4), width=1)
    doc.save(out)
    return out


def main():
    with tempfile.TemporaryDirectory(prefix="dclc-") as tmp:
        tmp = Path(tmp)
        first = paper(tmp / "a.pdf")
        same = likeness.measure(first, paper(tmp / "b.pdf"))
        check("an identical copy is 100%", same["figure"] == "100%" and not same["properties"] and not same["pages"], same)
        changes = {
            "a letter": (dict(word="quarterlx"), "letters"),
            "a size": (dict(size=13), "size"),
            "a typeface": (dict(font="tiro"), "typeface"),
            "a colour": (dict(colour=(0.8, 0, 0)), "colour"),
            "a place": (dict(shift=3), "place"),
            "a moved picture": (dict(at=(330, 310)), "pictures"),
            "a missing icon": (dict(icon=False), "lines"),
            "a line's colour": (dict(line=(0, 0, 0.9)), "colour"),
            "a page's size": (dict(tall=800), "page"),
        }
        for name, (change, line) in changes.items():
            got = likeness.measure(first, paper(tmp / "c.pdf", **change))
            check(f"{name} lowers it and is named", got["figure"] != "100%" and line in got["properties"] and got["pages"] == [1], got)
        check("the figure is rounded down", [likeness.shown(b, 100000) for b in (0, 1, 60, 940, 1400, 100000)]
              == ["100%", "99.9%", "99.9%", "99.0%", "98%", "0%"], [likeness.shown(b, 100000) for b in (0, 1, 60, 940, 1400, 100000)])
        lost = likeness.measure(paper(tmp / "d.pdf", pages=3), paper(tmp / "e.pdf", pages=2))
        check("a missing page is told", 3 in lost["pages"] and lost["figure"] != "100%", lost)
        long = paper(tmp / "f.pdf", pages=10)
        t = time.time()
        likeness.measure(long, long)
        took = (time.time() - t) / 10
        print(f"     {took:.2f} s a page")
        check("a page takes less than two seconds", took < 2, took)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
