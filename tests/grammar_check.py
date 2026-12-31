"""Is the grammar checker good in Arabic and in English? (excellent in both)

Asks the checker the window asks (LanguageTool inside the app) about tests/grammar/ar.tsv and en.tsv: wrong sentences with the right word (* = any mark will do), and right sentences where nothing may be marked.
Prints what was missed and a last line "OK ..." or "FAIL ...". No network, no model.

Usage: python -X utf8 tests/run.py "grammar_check [-v] [--text=<a clean text file> --lang=ar|en-US]"
       --text counts what is marked in a long correct text (false alarms), each with its place
"""
import json
import re
import sys
from pathlib import Path

import documental

ROOT = Path(__file__).resolve().parents[1]
LEAST = {"ar": 0.9, "en": 0.9}     # share of the wrong sentences caught with the right word


def marks(text, code):
    """Grammar alone: where the computer has no speller for the language, LanguageTool's own marks words too (test_writing)."""
    return [m for m in json.loads(documental.grammar(text, code)) if not m["rule"].startswith(("HUNSPELL_", "MORFOLOGIK_"))]


def bare(text):
    return re.sub("[ً-ْ]", "", text)


def cases(lang):
    for line in (ROOT / "tests" / "grammar" / f"{lang}.tsv").read_text(encoding="utf-8").splitlines():
        if line.startswith("=") and line[1:].strip():
            yield line[1:], None
        elif line.strip() and not line.startswith("#"):
            wrong, right = line.split("\t")
            yield wrong, right


def fixed(text, match, value):
    return text[:match["offset"]] + value + text[match["offset"] + match["length"]:]


def run(lang, code, verbose):
    caught = marked = total = 0
    lost, false = [], []
    for text, right in cases(lang):
        got = marks(text, code)
        if right is None:
            if got:
                false.append(f"{text}  <- {[(m['rule'], text[m['offset']:m['offset'] + m['length']]) for m in got]}")
            continue
        total += 1
        want = re.compile(rf"(?<!\w){re.escape(bare(right))}(?!\w)")
        good = got if right == "*" else [m for m in got for r in m["replacements"][:5]
                if want.search(bare(fixed(text, m, r))) and not want.search(bare(text))]
        caught += bool(good)
        marked += bool(got)
        if not good:
            lost.append(f"{text} ({right})  <- {[(m['rule'], m['replacements'][:3]) for m in got]}")
        elif verbose:
            print("   ", text, "->", good[0]["rule"])
    for x in lost:
        print("missed ", x)
    for x in false:
        print("false  ", x)
    print(f"{lang}: {caught} of {total} caught with the right word, {marked} marked, {len(false)} right sentences marked")
    return caught / total >= LEAST[lang] and not false


def main():
    opt = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
    if "text" in opt:
        text = Path(opt["text"]).read_text(encoding="utf-8")
        count = 0
        for part in (text[i:i + 15000] for i in range(0, len(text), 15000)):
            for m in marks(part, opt.get("lang", "ar")):
                count += 1
                a, b = m["offset"], m["offset"] + m["length"]
                print(m["rule"], "|", (part[max(0, a - 30):a] + "[" + part[a:b] + "]" + part[b:b + 20]).replace("\n", " "), "|", m["replacements"][:2])
        print(f"{count} marks in {len(text.split())} words")
        return 0
    ok = [run("ar", "ar", "-v" in sys.argv), run("en", "en-US", "-v" in sys.argv)]
    print("OK grammar in Arabic and English" if all(ok) else "FAIL the grammar checker misses too much")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
