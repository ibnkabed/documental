"""Does the tool still do its job? Every task on a small paper made here, in a short temporary folder.

Nothing here loads a large model. The source file must stay byte for byte, and each
output must be a PDF with the page and, where the task keeps text, the text in it.

Usage: python -X utf8 tests/run.py smoke    (prints a last line "OK ..." or "FAIL ...")
"""
import hashlib
import shutil
import tempfile
from pathlib import Path

import faces
import pymupdf
import suite

LINES = ["Invoice Number 48213", "Total Amount 1750 SAR", "Delivery Date 2026-11-07", "Customer Service Department"]


def paper(path):
    """A small typed paper with a table frame, in a font every viewer has."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    arial = faces.file("arial.ttf")
    for i, line in enumerate(LINES):
        page.insert_text((80, 140 + 60 * i), line, fontsize=22, fontname="ar", fontfile=arial)
    page.draw_rect(pymupdf.Rect(60, 100, 535, 340), width=1.5)
    doc.save(path)
    doc.close()


def photo_of(pdf, path, dpi=200):
    doc = pymupdf.open(pdf)
    doc[0].get_pixmap(dpi=dpi).save(path)
    doc.close()


def scan_of(image, path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(image))
    doc.save(path)
    doc.close()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(module, *args):
    try:
        suite.engine(module, args)
        return ""
    except SystemExit as e:
        return str(e.code)


def task(bad, name, script, source, output, *args, words=(), some=()):
    before = sha(source)
    text = run(script, source, *args)
    if sha(source) != before:
        bad.append(f"{name}: the source changed")
    if text or not output.is_file():
        bad.append(f"{name}: no output: {text[-300:]}")
        return
    doc = pymupdf.open(output)
    found = " ".join(p.get_text() for p in doc)
    pages = doc.page_count
    doc.close()
    missing = [w for w in words if w not in found]
    if some and not any(w in found for w in some):   # rebuild leaves a word its readers disagree on as its picture, by design
        missing.append("any of " + ", ".join(some))
    if pages < 1 or missing:
        bad.append(f"{name}: pages {pages}, missing {missing}")
    else:
        print(f"ok   {name}")


def main():
    bad = []
    folder = Path(tempfile.mkdtemp(prefix="pf_"))
    try:
        pdf, image, scan = folder / "paper.pdf", folder / "photo.png", folder / "scan.pdf"
        paper(pdf)
        photo_of(pdf, image)
        scan_of(image, scan)
        task(bad, "editable", "pdf_normalize_text", pdf, folder / "paper - editable.pdf", words=("Invoice", "48213"))
        task(bad, "text", "pdf_normalize_text", scan, folder / "scan - text.pdf", words=("Invoice", "48213"))
        task(bad, "clean", "photo_to_table", image, folder / "photo - clean.pdf")
        doc = folder / "letter.rtf"   # a document, read by the app itself
        doc.write_text(r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0\fs28 " + r"\par ".join(LINES) + "}", encoding="ascii")
        task(bad, "converted", "office", doc, folder / "letter - converted.pdf", words=("Invoice", "48213"))
        task(bad, "rebuilt", "rebuild", image, folder / "photo - rebuilt.pdf", some=("Invoice", "Total", "Delivery", "Customer"))
    except Exception as exc:  # noqa: BLE001 — a crash here is a failed check, with its reason
        bad.append(f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print("OK every task works" if not bad else "FAIL " + " | ".join(bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
