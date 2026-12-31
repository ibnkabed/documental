"""Runs Documental's checks inside Documental itself: its command line starts, loads the same Python, Java and
readers the window loads, and runs the check in its own process.

Usage: python -X utf8 tests/run.py <name>[ args] ...    e.g.  tests/run.py smoke  |  tests/run.py "tools_check --keep"
       tests/run.py --lanes 3 all     three at once, those that measure speed alone after them
       tests/run.py all     every check that needs no file of the user's and loads no large model
Prints each check's lines and a last line "OK ..." or "FAIL ...". DOCUMENTAL_CLI names another build.
"""
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = HERE.parent
EXE = ".exe" if sys.platform == "win32" else ""
CLI = Path(os.environ.get("DOCUMENTAL_CLI") or HOME / "app" / "target" / "release" / f"documental-cli{EXE}")
ALL = ["smoke", "warm_check", "tools_check", "pictures_check", "convert_check", "drawing_check", "pdf_more_check", "formats_check", "office_check", "office_look_check", "save_back_check words", "save_back_check rules", "grammar_check", "test_raw", "test_shrink",
       "test_speed", "test_fonts", "test_ai", "test_writing", "likeness_check", "test_forms", "test_window"]


def run(name, args=(), show=print):
    """(did it pass, its lines)"""
    with tempfile.TemporaryDirectory(prefix="dc_") as data:   # a data folder of its own: the user's is not touched
        env = {**os.environ, "DOCUMENTAL_HOME": str(HOME), "DOCUMENTAL_DATA": os.environ.get("DOCUMENTAL_DATA") or data, "PYTHONUTF8": "1"}
        ask = json.dumps({"path": str(HERE / f"{name}.py"), "argv": list(args)})
        p = subprocess.Popen([str(CLI), "engine", "script", ask], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = []
        for line in p.stdout:
            lines.append(line.rstrip())
            show(lines[-1])
        return p.wait() == 0, lines


TIMED = {"test_speed", "warm_check", "likeness_check"}    # they measure time, so nothing runs beside them


def one(n, show):
    name, *args = n.split()
    t = time.time()
    ok, lines = run(name, args, show)
    if not ok and show is not print:
        lines = [f"    {line}" for line in lines[-25:]]
        print("\n".join(lines), flush=True)
    print(f"{'ok  ' if ok else 'FAIL'} {name} ({time.time() - t:.0f} s)", flush=True)
    return ok


def main():
    names, lanes = sys.argv[1:], 1
    if names[:1] == ["--lanes"]:
        lanes, names = int(names[1]), names[2:]
    if names == ["all"]:
        names = ALL
    if not names:
        raise SystemExit(__doc__)
    together = [n for n in names if n.split()[0] not in TIMED] if lanes > 1 else []
    with concurrent.futures.ThreadPoolExecutor(lanes) as pool:
        passed = dict(zip(together, pool.map(lambda n: one(n, lambda _line: None), together)))
    for n in names:
        if n not in passed:
            passed[n] = one(n, print)
    bad = [n for n in names if not passed[n]]
    print("FAIL " + ", ".join(bad) if bad else "OK " + ", ".join(n.split()[0] for n in names))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
