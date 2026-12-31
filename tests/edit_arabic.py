"""How well does Documental edit Arabic? (Arabic must be as familiar to it as
English.) For every Arabic paragraph of each page (up to N), on a fresh copy each time, three
edits with Documental's own text_edit, then the page is listed again and the paragraph's text
read back:
  append  - a word added at the end
  replace - the middle word replaced by another
  delete  - the first word removed
Each edit is:
  ok       - done, and the text read back is the text typed (letters, order and spaces)
  wrong    - done, but the text read back differs (reversed, lost or extra letters)
  refused  - Documental would not edit it (the error is shown)
And the drawn letters are checked to be in the font they landed in (edit_check.drawn).

Usage: python -X utf8 tests/edit_arabic.py <file.pdf> [paragraphs per page, default 8] [-v]
"""
import json
import re
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edit_check import ARABIC, drawn, run  # noqa: E402

FITZ = threading.Lock()   # PyMuPDF is not for several threads at once


def norm(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"[ً-ٰٟـ]", "", text)   # tashkeel and tatweel
    return re.sub(r"\s+", " ", text).strip()


def edits(text):
    words = text.split()
    out = [("append", text + " ظغض")]
    if len(words) >= 3:
        mid = len(words) // 2
        out.append(("replace", " ".join(words[:mid] + ["تجربة"] + words[mid + 1:])))
    if len(words) >= 2:
        out.append(("delete", " ".join(words[1:])))
    return out


def differ(want, got):
    """Where the text read back parts from the text typed: the first difference, with context."""
    import difflib
    out = []
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
        if op != "equal":
            out.append(f"{op} {want[max(0, a0 - 8):a1 + 8]!r} -> {got[max(0, b0 - 8):b1 + 8]!r}")
    return "; ".join(out[:3])


def readback(out, page, rect):
    """The text of the paragraph at rect in the saved copy (the one overlapping it most)."""
    got = run([{"tool": "doc_open", "args": {"path": str(out)}},
               {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}}], Path(out).parent)
    paras = (got[1].get("result") or [{}])[0].get("paragraphs", []) if len(got) > 1 else []

    def over(r):
        ix = min(r[2], rect[2]) - max(r[0], rect[0])
        iy = min(r[3], rect[3]) - max(r[1], rect[1])
        return max(0, ix) * max(0, iy)
    best = max(paras, key=lambda p: over(p["rect"]), default=None)
    return "" if best is None or over(best["rect"]) <= 0 else best["text"]


def attempt(src, tmp, job):
    """One edit on a copy of its own: (row, letters missing from the font)."""
    number, page, p, kind, want = job
    out = Path(tmp) / f"out{number}.pdf"
    st = run([{"tool": "doc_open", "args": {"path": str(src)}},
              {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}},
              {"tool": "text_edit", "args": {"doc": 1, "page": page, "paragraph": p["paragraph"], "text": want}},
              {"tool": "doc_save", "args": {"doc": 1, "path": str(out)}}], tmp)
    res = st[2] if len(st) > 2 else {}
    missing = False
    if res.get("status") != "ok" or not out.exists():
        verdict, note = "refused", (res.get("error") or "")[:120]
    else:
        back = readback(out, page, p["rect"])
        verdict = "ok" if norm(back) == norm(want) else "wrong"
        note = "" if verdict == "ok" else "differs: " + differ(norm(want), norm(back))
        font = ((res.get("result") or [{}])[0].get("paragraph") or {}).get("font", "")
        if kind != "delete" and font:
            with FITZ:
                missing = not drawn(out, page, "ظغض" if kind == "append" else "تجربة", font)
        if missing:
            note += " (letters missing from the font)"
    out.unlink(missing_ok=True)
    return (page, kind, verdict, p["font"], p["text"][:40], note), missing


def check(pdf, per_page=8):
    """Every edit is a process of its own, so several run at once: a paper of 30 pages
    took the better part of an hour one after another."""
    import os
    from concurrent.futures import ThreadPoolExecutor

    import pymupdf
    counts = {"ok": 0, "wrong": 0, "refused": 0, "missing_glyphs": 0}
    rows = []
    with tempfile.TemporaryDirectory(prefix="pfar") as tmp, ThreadPoolExecutor(min(8, (os.cpu_count() or 2) // 2 or 1)) as pool:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(Path(pdf).read_bytes())
        with pymupdf.open(src) as doc:
            pages = range(1, len(doc) + 1)

        def listed(page):
            got = run([{"tool": "doc_open", "args": {"path": str(src)}},
                       {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}}], tmp)
            paras = (got[1].get("result") or [{}])[0].get("paragraphs", [])
            return [p for p in paras if ARABIC.search(p["text"]) and len(p["text"].strip()) >= 3][:per_page]
        jobs = [(page, p, kind, want) for page, paras in zip(pages, pool.map(listed, pages)) for p in paras for kind, want in edits(p["text"])]
        for row, missing in pool.map(lambda j: attempt(src, tmp, j), [(n, *j) for n, j in enumerate(jobs)]):
            counts[row[2]] += 1
            counts["missing_glyphs"] += missing
            rows.append(row)
    return counts, rows


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    counts, rows = check(args[0], int(args[1]) if len(args) > 1 else 8)
    for r in rows:
        if "-v" in sys.argv or r[2] != "ok":
            print(*r, sep=" | ")
    print(json.dumps(counts))
