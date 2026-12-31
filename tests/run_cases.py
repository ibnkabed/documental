"""Makes the editable copy of every test PDF and measures it: does it still look like its original in two viewers
(MuPDF, and Documental's own drawing, which is what the user sees), and does it read the same or better.

Usage: python -X utf8 tests/run_cases.py <folder of PDFs, or files>     (tests/make_cases.py makes a folder of cases)
"""
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import CLI, HOME  # noqa: E402


def cli(*args, data):
    env = {**os.environ, "DOCUMENTAL_HOME": str(HOME), "DOCUMENTAL_DATA": str(data)}
    r = subprocess.run([str(CLI), *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout)[-400:])


def pixels(pix):
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(int)


def off(a, b):
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    return float((np.abs(a[:h, :w] - b[:h, :w]) > 60).mean())


def drawn(path, page, tmp):
    out = Path(tmp) / "page.png"
    cli("render", path, "--page", page + 1, "--dpi", 100, "--out", out, data=tmp)
    return pixels(pymupdf.Pixmap(str(out)))


def letters(path):
    text = unicodedata.normalize("NFKC", "".join(p.get_text() for p in pymupdf.open(path)))
    return sum(c.isalnum() for c in text), text.count(chr(0xFFFD))


def main():
    files = []
    for a in map(Path, sys.argv[1:]):
        files += [f for f in sorted(a.glob("*.pdf")) if " - " not in f.stem] if a.is_dir() else [a]
    bad = []
    with tempfile.TemporaryDirectory(prefix="dc_") as tmp:
        print(f"{'case':16} {'MuPDF':>8} {'own':>8}   letters before/after   unread before/after")
        for f in files:
            out = Path(tmp) / f"{f.stem} - editable.pdf"
            cli("engine", "run", json.dumps({"module": "pdf_normalize_text", "argv": [str(f), str(out)]}), data=tmp)
            n = min(pymupdf.open(f).page_count, 6)
            mu = max(off(*(pixels(pymupdf.open(x)[i].get_pixmap(dpi=100)) for x in (f, out))) for i in range(n))
            own = max(off(drawn(f, i, tmp), drawn(out, i, tmp)) for i in range(n))
            (a, u), (b, v) = letters(f), letters(out)
            print(f"{f.stem[:16]:16} {mu:8.3%} {own:8.3%}   {a:>6}/{b:<6}   {u:>5}/{v}", flush=True)
            if max(mu, own) > 0.003 or b < 0.97 * a or v > u:
                bad.append(f.stem)
    print("OK" if not bad else "FAIL " + ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
