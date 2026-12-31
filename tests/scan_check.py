"""Measures scan_to_text on scanned PDFs: how the text copy looks next to the scan, and (when the scan was made from a PDF with real text) how many
words were read right.

Usage: python -X utf8 tests/run.py scan_check <workdir> <scan.pdf> [truth=<text.pdf>] [...]
Pairs: each scan may be followed by the text PDF it was made from (a page picture of each
of its pages), e.g. scan.pdf truth=report.pdf.
Writes <workdir>/cmp_<name>.png (scan | text copy) and prints, with a truth, the words read right, missed and misread.
"""
import collections
import re
import sys
import unicodedata
from pathlib import Path

import pymupdf
from PIL import Image

import scan_to_text


def image(path, i=0, dpi=70):
    p = pymupdf.open(path)[i].get_pixmap(dpi=dpi)
    return Image.frombytes("RGB", (p.width, p.height), p.samples)


def words(page):
    """The words without their stretching marks and punctuation, which each file spaces in its own way."""
    text = unicodedata.normalize("NFKC", page.get_text("text", sort=True)).replace("\u0640", "")
    return collections.Counter(re.findall(r"\w+", text))


def check(work, scan, truth=None):
    work = Path(work)
    out = work / (Path(scan).stem + " - text.pdf")
    for note in scan_to_text.convert(scan, out):
        print(" ", note)
    ims = [image(scan), image(out)]
    sheet = Image.new("RGB", (sum(i.width for i in ims) + 10, ims[0].height), "red")
    x = 0
    for im in ims:
        sheet.paste(im, (x, 0))
        x += im.width + 10
    sheet.save(work / f"cmp_{Path(scan).stem}.png")
    if truth:
        t, g = pymupdf.open(truth), pymupdf.open(out)
        right = total = read = 0
        for i in range(min(len(t), len(g))):
            a, b = words(t[i]), words(g[i])
            right += sum((a & b).values())
            total += sum(a.values())
            read += sum(b.values())
            print(f"  page {i + 1} missed: {list((a - b).elements())[:25]}")
            print(f"  page {i + 1} not in truth: {list((b - a).elements())[:25]}")
        print(f" words: {right} of {total} right ({right / total:.1%}); {read - right} read words not in the truth")


if __name__ == "__main__":
    work, rest = sys.argv[1], sys.argv[2:]
    for n, a in enumerate(rest):
        if a.startswith("truth="):
            continue
        after = rest[n + 1] if n + 1 < len(rest) else ""
        print(Path(a).name)
        check(work, a, after[6:] if after.startswith("truth=") else None)
