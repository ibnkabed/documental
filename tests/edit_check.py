"""Does Documental keep a paragraph's typeface when the user types into it?

For up to N paragraphs of each page, types letters the paragraph does not have yet (Latin
or Arabic, as the paragraph is) with Documental's own text_edit, on a fresh copy each time,
and reports the font Documental wrote them in:
  kept     - the paragraph's own family (its embedded font, completed if needed)
  fallback - another font (Helvetica, Times, the app's own faces)
  refused  - Documental would not edit it (the error is shown)
  picked   - not by itself, but it does in a whole open face loaded into the page, when
             the user picks that face in the font list

Usage: python -X utf8 tests/edit_check.py <file.pdf> [paragraphs per page, default 6]
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

CLI = Path(os.environ.get("DOCUMENTAL_CLI") or Path(__file__).resolve().parent.parent / "app" / "bin" / "documental-cli.exe")
ARABIC = re.compile("[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufefc]")   # and the joined shapes some files store


def run(steps, root):
    script = Path(root) / f"steps-{threading.get_ident()}.json"   # several run at once
    script.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
    out = subprocess.run([str(CLI), "run", "--script", str(script), "--root", str(root), "--report"],
                         capture_output=True, text=True, encoding="utf-8").stdout
    return json.loads(out[:out.rfind("}") + 1])["steps"]


def family(name):
    name = re.sub(r"^[A-Z]{6}\+", "", name or "")
    return re.split(r"[-,]", name)[0].lower().replace(" ", "")


def drawn(pdf, page, letters, font):
    """Does the font the typed letters landed in (font, as Documental named it) hold a glyph
    for each of them? Other spans are not looked at: a subset without a Unicode map (most
    Type0 subsets) cannot say what it holds."""
    import pymupdf
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines"))
    import font_rescue
    doc = pymupdf.open(pdf)
    fonts = {}
    for f in doc[page - 1].get_fonts(full=True):
        try:
            fonts[f[3].split("+")[-1]] = pymupdf.Font(fontbuffer=doc.extract_font(f[0])[3])
        except Exception:
            pass
    for block in doc[page - 1].get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                text = "".join(c["c"] for c in span["chars"])
                if span["font"].split("+")[-1] != font.split("+")[-1]:
                    continue
                f = fonts.get(span["font"].split("+")[-1])
                for ch in letters:
                    if ch in text and f is not None:
                        forms = [ord(ch)] + [v for (b, _form), v in font_rescue.FORMS.items() if b == (ord(ch),)]
                        if not any(f.has_glyph(cp) for cp in forms):
                            return False
    return True


def typed_font(pdf, page, letters):
    """The font of the span holding the typed letters, when Documental's reply names none."""
    import pymupdf
    for block in pymupdf.open(pdf)[page - 1].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if letters in span["text"] or letters[::-1] in span["text"]:
                    return span["font"]
    return ""


def check(pdf, per_page=6):
    import pymupdf
    pdf = str(Path(pdf).resolve())
    counts = {"kept": 0, "fallback": 0, "refused": 0}
    rows = []
    with tempfile.TemporaryDirectory(prefix="pfpc") as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(Path(pdf).read_bytes())
        pages = len(pymupdf.open(src))
        for page in range(1, pages + 1):
            got = run([{"tool": "doc_open", "args": {"path": str(src)}},
                       {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}}], tmp)
            paras = (got[1].get("result") or [{}])[0].get("paragraphs", [])
            paras = [p for p in paras if len(p["text"].strip()) >= 4][:per_page]
            for p in paras:
                arabic = bool(ARABIC.search(p["text"]))
                extra = " ظغض" if arabic else " Qzxj"
                out = Path(tmp) / "out.pdf"
                st = run([{"tool": "doc_open", "args": {"path": str(src)}},
                          {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}},
                          {"tool": "text_edit", "args": {"doc": 1, "page": page, "paragraph": p["paragraph"],
                                                         "text": p["text"] + extra}},
                          {"tool": "doc_save", "args": {"doc": 1, "path": str(out)}}], tmp)
                res = st[2]
                if res.get("status") != "ok":
                    kind, used = "refused", (res.get("error") or "")[:110]
                else:
                    used = (res["result"][0].get("paragraph") or res["result"][0].get("line") or {}).get("font", "")
                    if not used:   # the typed letters wrapped to a row of their own: read their font from the copy
                        used = typed_font(out, page, extra.strip())
                    kind = "kept" if family(used) == family(p["font"]) else "fallback"
                    if kind == "kept" and not drawn(out, page, extra.strip(), used):
                        kind, used = "fallback", used + " (letters missing from the font)"
                if kind != "kept":   # can the user pick a whole face loaded into the page?
                    fl = run([{"tool": "doc_open", "args": {"path": str(src)}},
                              {"tool": "text_fonts", "args": {"doc": 1, "page": page}}], tmp)
                    full = [f["resource"] for f in (fl[1].get("result") or [{}])[0].get("fonts", []) if f.get("full_face")]
                    for res_name in full:
                        st = run([{"tool": "doc_open", "args": {"path": str(src)}},
                                  {"tool": "text_paragraphs", "args": {"doc": 1, "page": page}},
                                  {"tool": "text_edit", "args": {"doc": 1, "page": page, "paragraph": p["paragraph"],
                                                                 "text": p["text"] + extra, "font_resource": res_name}},
                                  {"tool": "doc_save", "args": {"doc": 1, "path": str(out)}}], tmp)
                        got = (st[2].get("result") or [{}])[0].get("paragraph") or {}
                        if st[2].get("status") == "ok" and drawn(out, page, extra.strip(), got.get("font", "")):
                            kind, used = "picked", got.get("font", res_name)
                            break
                counts[kind] = counts.get(kind, 0) + 1
                rows.append((page, p["font"], kind, used, p["text"][:30]))
    return counts, rows


if __name__ == "__main__":
    counts, rows = check(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 6)
    for r in rows:
        print(*r, sep=" | ")
    print(json.dumps(counts))
