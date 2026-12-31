"""What the app makes ready at its start (suite.warm) is what a first file would have built itself, and a
file asked for meanwhile is made whole.

Usage: python -X utf8 tests/run.py warm_check
"""
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import pdf_normalize_text as copy
import pymupdf
import suite

fails = []


def check(name, cond, why=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(why)))
    if not cond:
        fails.append(name)


def names():
    return [(n, f.name) for n, f in copy._system_fonts]


def main():
    copy._system_fonts = None
    whole = [(n, f.name) for n, f in copy.system_fonts()]
    copy._system_fonts = None
    suite.warm()
    check("the fonts made ready are the ones a first file lists, in its order", names() == whole, f"{len(names())} against {len(whole)}")
    check("and the modules of a first opening are read", all(m in sys.modules for m in suite.WARM))
    tmp = Path(tempfile.mkdtemp(prefix="dcwarm", dir="C:\\Temp" if Path("C:\\Temp").is_dir() else None))
    try:
        src = tmp / "paper.pdf"
        shutil.copy(Path(__file__).resolve().parent / "samples" / "lo-arabic.pdf", src)
        copy._system_fonts = None
        behind = threading.Thread(target=suite.warm)
        behind.start()
        time.sleep(0.2)                      # the list is half built
        made = suite.editable(str(src))
        behind.join()
        ok = Path(made["output"]).is_file() and pymupdf.open(made["output"]).page_count == pymupdf.open(src).page_count
        check("a file asked for meanwhile is made whole", ok and made["made"], made)
        check("and the list is whole after both", names() == whole)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
