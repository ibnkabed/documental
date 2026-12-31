"""Whole fonts in a rebuilt PDF, so the editor keeps the paper's typeface while the user types.

A page's font often holds only the letters the page uses (a subset). The editor completes a
subset itself when the full face is loaded into the page with its own tool (text_font_import),
and it takes only faces whose name table states an open licence (OFL, Apache, UFL...) in
name ID 13. Fonts from Google Fonts carry the licence only as a URL (name ID 14), so the
copy that goes into the PDF gets the licence's statement in ID 13; the font file itself is
not touched.

Faces whose licence is not open (Windows' own Times New Roman, Arial...) are left as they
are. On any failure the PDF stays exactly as it was.
"""
import json
import re
import shutil
import tempfile
from pathlib import Path

STATEMENTS = (
    (re.compile(r"open\s*font\s*licen|\bOFL\b|scripts\.sil\.org|openfontlicense", re.I),
     "This Font Software is licensed under the SIL Open Font License, Version 1.1. "
     "This license is available with a FAQ at: https://openfontlicense.org"),
    (re.compile(r"apache", re.I), "Licensed under the Apache License, Version 2.0"),
    (re.compile(r"ubuntu font licen", re.I), "Licensed under the Ubuntu Font Licence 1.0."),
)


def ps_name(tt):
    return (tt["name"].getDebugName(6) or "").strip()


def statement(tt):
    """The open-licence statement this face declares (ID 13 or the licence URL in ID 14), or None."""
    for nid in (13, 14):
        text = tt["name"].getDebugName(nid) or ""
        for pattern, words in STATEMENTS:
            if pattern.search(text):
                return words
    return None


def ready_copy(path, folder):
    """A copy of the face in folder that the editor accepts, or None when its licence is not open."""
    from fontTools.ttLib import TTFont
    tt = TTFont(str(path))
    if "glyf" not in tt or tt["OS/2"].fsType & 0x0302:   # restricted or preview-only embedding
        return None, None
    words = statement(tt)
    if not words:
        return None, None
    out = Path(folder) / f"f{len(list(Path(folder).glob('f*.ttf')))}.ttf"
    if not any(p.search(tt["name"].getDebugName(13) or "") for p, _w in STATEMENTS):
        tt["name"].setName(words, 13, 3, 1, 0x409)
        tt.save(str(out))
    else:
        shutil.copyfile(path, out)
    return out, ps_name(tt)


def complete(pdf, faces, timeout=300, extra=None):
    """Loads every open-licence face in faces (font file paths) into the pages of pdf that
    use it, through the editor, and rewrites pdf. extra: {page index: [font paths]} loaded into
    those pages whatever they use (look-alikes of fonts that cannot be had whole). Returns a
    note, or None when nothing was done."""
    import pymupdf
    extra = extra or {}
    if not (faces or extra):
        return None
    pdf = Path(pdf)
    with tempfile.TemporaryDirectory(prefix="pfed") as tmp:
        ready, by_path = {}, {}
        for f in dict.fromkeys(list(faces) + [x for v in extra.values() for x in v]):
            try:
                copy, name = ready_copy(f, tmp)
            except Exception:
                continue
            if copy and name:
                ready[name] = copy
                by_path[str(f)] = name
        if not ready:
            return None
        src, out = Path(tmp) / "in.pdf", Path(tmp) / "out.pdf"
        shutil.copyfile(pdf, src)
        steps = [{"tool": "doc_open", "args": {"path": str(src)}}]
        loaded = set()
        with pymupdf.open(src) as doc:
            pages = len(doc)
            for n, page in enumerate(doc):
                used = {f[3].split("+", 1)[-1] for f in page.get_fonts()}
                own = {by_path[str(x)] for x in extra.get(n, []) if str(x) in by_path}
                for name in sorted((used & {by_path[str(x)] for x in faces if str(x) in by_path}) | own):
                    steps.append({"tool": "text_font_import", "args": {"doc": 1, "page": n + 1, "path": str(ready[name])}})
                    loaded.add(name)
        if not loaded:
            return None
        steps.append({"tool": "doc_save", "args": {"doc": 1, "path": str(out)}})
        try:
            import documental
            if not json.loads(documental.craft(json.dumps(steps), tmp))["ok"]:
                return None
            with pymupdf.open(out) as check:
                if len(check) != pages:
                    return None
        except Exception:
            return None
        shutil.copyfile(out, pdf)
    return "whole fonts loaded: " + ", ".join(sorted(loaded))


# ---------- the editable copy  ----------

# open faces drawn to the same widths as Microsoft's own: a paragraph retyped in them keeps
# its line breaks
METRIC_TWINS = {"calibri": "Carlito", "cambria": "Caladea", "arial": "Arimo", "helvetica": "Arimo",
                "timesnewroman": "Tinos", "times": "Tinos", "couriernew": "Cousine", "courier": "Cousine",
                "liberationsans": "Arimo", "liberationserif": "Tinos",
                # the free faces most programs write for Helvetica, Times and Courier
                "nimbussans": "Arimo", "nimbussansl": "Arimo", "nimbusroman": "Tinos", "nimbusromanno9l": "Tinos",
                "nimbusmonops": "Cousine", "nimbusmonl": "Cousine"}
MAX_PAGES = 12   # the user's papers are a few pages, ten at most
SUBSET_TAG = re.compile(r"^[A-Z]{6}\+")


def stem(base):
    """'BCDEEE+TimesNewRomanPS-BoldMT' -> 'timesnewroman'."""
    name = SUBSET_TAG.sub("", base or "")
    name = re.sub(r"^PF([A-Za-z0-9]+?)[0-9a-f]{8}$", r"\1", name)   # a font rescue rebuilt
    name = re.split(r"[,\-]", name)[0].lower().replace(" ", "")
    return re.sub(r"(ps)?mt$|ps$", "", name)


def installed_open():
    """{PostScript name: path} of the open families papers are printed in (the app's library)."""
    from fontTools.ttLib import TTFont
    import font_rescue
    out = {}
    for f in font_rescue.print_faces():
        try:
            out[ps_name(TTFont(str(f), lazy=True))] = f
        except Exception:
            continue
    return out


LIBRARY = Path(__file__).resolve().parent.parent / "fonts"   # the app's font library


def library_face(name, bold=False):
    """The whole face of the app's library (fonts\\<family>\\<family>-<weight>.ttf) that a
    document font is named after, or None. A font rescue renamed the face (PFAmiric4f1b390):
    without its whole face in the page the editor cannot shape Arabic typed into it, and drew
    the letters unjoined (a Chrome-printed paper in Amiri)."""
    key = stem(name)
    if not key or not LIBRARY.is_dir():
        return None
    for fam in LIBRARY.iterdir():
        if fam.is_dir() and fam.name.lower().replace(" ", "") == key:
            faces = sorted(fam.glob("*.ttf"))
            want = [f for f in faces if f.stem.endswith("-700" if bold else "-400")]
            return (want or faces or [None])[0]
    return None


def drawn_bold(doc, xref, base):
    """Whether the embedded program is drawn bold (OS/2 weight 600+); a rescued name says
    nothing of its weight. The name decides when the program cannot be read."""
    import io
    from fontTools.ttLib import TTFont
    try:
        return TTFont(io.BytesIO(doc.extract_font(xref)[3]), lazy=True)["OS/2"].usWeightClass >= 600
    except Exception:
        return "bold" in base.lower()


def samples(doc):
    """{(font name in the PDF, arabic): (page index, box, bold, arabic, page indexes)}, with
    the longest line set in each font and script to compare by its shapes (Segoe UI and Arial
    carry Arabic too, and need an Arabic look-alike as well as a Latin one)."""
    found = {}
    for n, page in enumerate(doc):
        if n >= MAX_PAGES:
            break
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    text = span["text"].strip()
                    if len(text) < 3:
                        continue
                    name = SUBSET_TAG.sub("", span["font"])
                    arabic = bool(re.search("[؀-ۿﭐ-﻿]", text))
                    name = (name, arabic)
                    have = found.get(name)
                    pages = (have[4] if have else set()) | {n}
                    if have is None or len(text) > have[5]:
                        found[name] = (n, span["bbox"], bool(span["flags"] & 16) or "bold" in name[0].lower(),
                                       arabic, pages, len(text))
                    else:
                        found[name] = have[:4] + (pages, have[5])
    return {k: v[:5] for k, v in found.items()}


def lookalikes(doc, need):
    """{font name in the PDF: face file}: an open look-alike for each font that cannot be had whole.
    Microsoft's Latin faces have metric twins in the library; for the others the longest line set in the
    font is drawn in every open face at hand, and the nearest is taken when it is near (typeface.py)."""
    import cv2
    import numpy as np
    import pymupdf
    import typeface
    out = {}
    for name, info in list(need.items())[:8]:
        page, box, bold, arabic, _pages = info
        twin = METRIC_TWINS.get(stem(name[0]))
        face = library_face(twin, bold) if twin and not arabic else None
        if face:
            out[name] = face
            continue
        pix = doc[page].get_pixmap(dpi=200, clip=pymupdf.Rect(box) + (-1, -1, 1, 1), colorspace=pymupdf.csGRAY)
        gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
        _t, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        ys, xs = np.nonzero(ink)
        text = info_text(doc, page, box)
        if not len(xs) or not text:
            continue
        found = typeface.nearest(ink[ys.min():ys.max() + 1, xs.min():xs.max() + 1] > 0, text, top=1, bold=bold, open_only=True)
        if found and found[0][0] >= NEAR:
            out[name] = Path(found[0][1].path)
    return out


NEAR = 0.45   # a look-alike less alike than this is no help


def info_text(doc, page, box):
    """The text of a line in reading order, as its letters are typed."""
    import unicodedata
    for block in doc[page].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if tuple(span["bbox"]) == tuple(box):
                    return unicodedata.normalize("NFKC", span["text"]).strip()
    return ""


def prepare(pdf):
    """The editable copy, ready for the editor: every open font the file uses is loaded whole
    (the editor completes its subset, so typing keeps the typeface); for the others (Calibri,
    Sakkal Majalla...), whose licence the editor will not take, an open look-alike is loaded
    into the same pages, to be picked in the editor's font list. Returns notes; never raises."""
    import pymupdf
    try:
        with pymupdf.open(pdf) as doc:
            used = samples(doc)
            if not used:
                return []
            whole = installed_open()
            in_file = {SUBSET_TAG.sub("", f[3]) for p in doc for f in p.get_fonts()}
            same = [whole[ps] for ps in in_file if ps in whole]
            # a face the library holds whole goes into every page that uses it (all pages,
            # not only the first MAX_PAGES), and needs no look-alike
            own_pages, weight = {}, {}
            for n, page in enumerate(doc):
                for f in page.get_fonts():
                    base = SUBSET_TAG.sub("", f[3])
                    if base not in whole and library_face(base):
                        if f[0] not in weight:
                            weight[f[0]] = drawn_bold(doc, f[0], base)
                        face = library_face(base, weight[f[0]])
                        if face:
                            own_pages.setdefault(n, []).append(face)
                            own_pages[n] = list(dict.fromkeys(own_pages[n]))
            mine = {SUBSET_TAG.sub("", f[3]) for p in doc for f in p.get_fonts()
                    if library_face(SUBSET_TAG.sub("", f[3]))}
            need = {key: info for key, info in used.items() if key[0] not in whole and key[0] not in mine}
            twins = lookalikes(doc, need) if need else {}
        from fontTools.ttLib import TTFont

        def usable(path):   # whole into the file only under an open licence (not Windows' own)
            try:
                return Path(path).exists() and statement(TTFont(str(path), lazy=True)) is not None
            except Exception:
                return False
        extra, notes = {}, []
        for n, faces in own_pages.items():
            for face in faces:
                if usable(face):
                    extra.setdefault(n, []).append(face)
        for name, face in twins.items():
            if not usable(face):
                continue
            for p in need[name][4]:
                extra.setdefault(p, []).append(face)
            notes.append(f"{name[0]}{' (Arabic)' if name[1] else ''}: look-alike {Path(face).parent.name} loaded")
        note = complete(pdf, same, extra=extra)
        return [note] + notes if note else []
    except Exception as e:
        return [f"fonts skipped: {type(e).__name__}"]
