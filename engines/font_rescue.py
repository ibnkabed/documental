"""Makes the fonts of a PDF usable for editing when this machine does not have them.

The causes below were first measured in LibreOffice, which this app no longer uses; the same
copy is what Documental's editor completes and types into, so the comments keep its name as evidence.

LibreOffice's PDF import does not draw with the font embedded in the PDF: it takes the
text (from the font's ToUnicode map) and lays it out again with an installed font of the
same name. So a font that is not installed is replaced by another one, with other shapes
and widths, and a font whose ToUnicode map is wrong shows wrong or no text at all. Both are
common in Arabic PDFs (subset fonts such as Cairo, Neo Sans Arabic, 29LT Bukra, Samim;
Word's lam-alef ligatures; certificates whose map is random).

For each such font this module:
1. finds what every glyph used on the pages really is: from the font program itself
   (its cmap, then its GSUB substitutions) when it can, otherwise from the PDF's map;
2. gives each Arabic letter glyph the presentation-form code point of the shape it has
   (initial, medial, final, isolated), worked out from the letters beside it on the page,
   and lam-alef ligatures their own code points, so no shaping is needed to show it;
3. builds a complete font from the embedded program with a cmap of exactly those code
   points, under a unique family name (nothing is installed in Windows);
4. rewrites the font's ToUnicode map in the copy to the same code points and gives the
   font the unique name, so LibreOffice finds that font and draws the very same glyphs.

Viewers keep drawing with the embedded program, so the page does not change.
"""
import hashlib
import io
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from fontTools.ttLib import TTFont, newTable

import places

LIBRARY = Path(__file__).resolve().parent.parent / "fonts"   # the app's own font library
ARABIC = re.compile("[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufeff]")  # letters and their drawn forms


def print_faces():
    """The open families papers are printed in, as files of the library (print_fonts.json)."""
    names = json.loads((Path(__file__).resolve().parent / "print_fonts.json").read_text(encoding="utf-8"))
    return [LIBRARY / n for n in names if (LIBRARY / n).exists()]


# ---------- Unicode presentation forms ----------

FORMS = {}        # ((base code points), form) -> presentation code point
for cp in list(range(0xFB00, 0xFE00)) + list(range(0xFE70, 0xFF00)):
    d = unicodedata.decomposition(chr(cp))
    if d.startswith("<"):
        tag, *codes = d.split()
        FORMS.setdefault((tuple(int(c, 16) for c in codes), tag[1:-1]), cp)
CAN_JOIN_PREV = {b[0] for (b, f) in FORMS if len(b) == 1 and f in ("final", "medial")}   # has a final form
CAN_JOIN_NEXT = {b[0] for (b, f) in FORMS if len(b) == 1 and f in ("initial", "medial")}  # dual-joining
LAM, ALEFS = 0x0644, {0x0622, 0x0623, 0x0625, 0x0627}
# variation selectors that tell a rebuilt font's alternates of one form apart (rescue())
VS = list(range(0xFE00, 0xFE10)) + list(range(0xE0100, 0xE01F0))
VS_CHARS = re.compile("[\ufe00-\ufe0f\U000e0100-\U000e01ef]")


def presentation(text, form):
    """Code point that shows `text` (one letter, or lam + alef in any order) in `form`."""
    cps = tuple(ord(c) for c in text)
    if len(cps) == 2 and LAM in cps and (set(cps) - {LAM}) <= ALEFS:   # Word writes lam-alef reversed
        cps = (LAM, next(c for c in cps if c != LAM))
        form = "final" if form in ("final", "medial") else "isolated"
    if len(cps) == 1 and cps[0] not in CAN_JOIN_PREV and cps[0] not in CAN_JOIN_NEXT:
        return None                                   # not a joining letter: stays itself
    if len(cps) > 1 and cps[0] != LAM and (cps[1:], form) in FORMS and cps[0] == 0x0627:
        cps = cps[1:]                                 # "الله" drawn as one glyph is the ﷲ ligature
    for f in (form, "isolated", "final", "initial", "medial"):
        if (cps, f) in FORMS:
            return FORMS[(cps, f)]
    if len(cps) > 1 and (cps, "compat") in FORMS:      # Latin ligatures such as fi
        return FORMS[(cps, "compat")]
    return None


# ---------- what each glyph is ----------

def font_truth(tt):
    """gid -> text known from the font program: its cmap, then GSUB single and ligature
    substitutions traced back to cmapped glyphs (so 'ain.init' -> U+0639)."""
    order = tt.getGlyphOrder()
    gid_of = {g: i for i, g in enumerate(order)}
    truth = {}
    try:
        # one glyph for ه and Urdu's ھ, or for ك and Persian's ک, is the Arabic letter
        for cp, g in sorted((tt.getBestCmap() or {}).items(), key=lambda x: (0xFB50 <= x[0] <= 0xFDFF or 0x064B <= x[0] <= 0x06FF, x[0])):
            if 0xE000 <= cp <= 0xF8FF:
                continue  # private use (symbol fonts): no meaning
            truth.setdefault(gid_of.get(g), chr(cp))
    except Exception:
        pass
    if "GSUB" in tt:
        lookups = tt["GSUB"].table.LookupList.Lookup if tt["GSUB"].table.LookupList else []
        for _ in range(3):  # substitutions of substitutions
            for lk in lookups:
                for st in lk.SubTable:
                    st = getattr(st, "ExtSubTable", st)
                    if getattr(st, "mapping", None):                          # single
                        for src, dst in st.mapping.items():
                            # a multiple substitution maps to a list (whole Amiri writes its
                            # forms so, and this raised): only a list of one glyph
                            # is that glyph alone
                            if not isinstance(dst, str):
                                if len(dst) != 1:
                                    continue
                                dst = dst[0]
                            s, d = gid_of.get(src), gid_of.get(dst)
                            if s in truth and d is not None and d not in truth:
                                truth[d] = truth[s]
                    if getattr(st, "ligatures", None):                        # ligature
                        for first, ligs in st.ligatures.items():
                            for lig in ligs:
                                parts = [gid_of.get(first)] + [gid_of.get(c) for c in lig.Component]
                                d = gid_of.get(lig.LigGlyph)
                                if d is not None and d not in truth and all(p in truth for p in parts):
                                    truth[d] = "".join(truth[p] for p in parts)
    truth.pop(None, None)
    return truth


FORM_FEATURES = {"isol": "isolated", "init": "initial", "medi": "medial", "fina": "final"}


def glyph_forms(tt):
    """gid -> joining form, from the font's own init/medi/fina/isol substitutions, carried
    through its other substitutions (Amiri's contextual alternates keep their letter's form)."""
    if "GSUB" not in tt or not tt["GSUB"].table.LookupList or not tt["GSUB"].table.FeatureList:
        return {}
    order = tt.getGlyphOrder()
    gid_of = {g: i for i, g in enumerate(order)}
    table = tt["GSUB"].table
    lookups = table.LookupList.Lookup
    of_lookup = {}
    for rec in table.FeatureList.FeatureRecord:
        if rec.FeatureTag in FORM_FEATURES:
            for i in rec.Feature.LookupListIndex:
                of_lookup.setdefault(i, FORM_FEATURES[rec.FeatureTag])
    def singles(lk):
        for st in lk.SubTable:
            st = getattr(st, "ExtSubTable", st)
            for src, dst in (getattr(st, "mapping", None) or {}).items():
                # Amiri writes its forms as multiple substitutions: the first glyph is the
                # letter's body, the rest its dots
                yield gid_of.get(src), gid_of.get(dst if isinstance(dst, str) else (dst[0] if dst else None))
            for src, alts in (getattr(st, "alternates", None) or {}).items():
                for dst in alts:
                    yield gid_of.get(src), gid_of.get(dst)
    form = {}
    if not of_lookup:
        return form
    import unicodedata
    cmap = tt.getBestCmap() or {}
    # a glyph the font maps a presentation form to is that form, exactly
    for cp, g in cmap.items():
        tag = unicodedata.decomposition(chr(cp)).split(" ")[0].strip("<>")
        if (0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFF) and tag in FORM_FEATURES.values():
            if gid_of.get(g) is not None:
                form.setdefault(gid_of[g], tag)
    for i, f in of_lookup.items():
        for _s, d in singles(lookups[i]):
            if d is not None:
                form.setdefault(d, f)
    # alternates of a joined form keep it. Not from the plain letter: contextual lookups swap
    # it for glyphs used in any position ("كيف" came out in isolated forms)
    joined = set(form)
    for _ in range(3):
        for i, lk in enumerate(lookups):
            if i in of_lookup:
                continue
            for s, d in singles(lk):
                if s in joined and d is not None and d not in form:
                    form[d] = form[s]
                    joined.add(d)
    for cp, g in cmap.items():   # the plain letter itself is drawn alone
        if 0x0620 <= cp <= 0x06FF and gid_of.get(g) is not None:
            form.setdefault(gid_of[g], "isolated")
    form.pop(None, None)
    return form


_LIBRARY = {}
# Windows' own faces papers are typed in, (regular, bold): a subset of one that lost every map is told by the
# whole face on this machine, outline for outline
WINDOWS = {"arial": ("arial.ttf", "arialbd.ttf"), "timesnewroman": ("times.ttf", "timesbd.ttf"), "calibri": ("calibri.ttf", "calibrib.ttf"),
           "tahoma": ("tahoma.ttf", "tahomabd.ttf"), "segoeui": ("segoeui.ttf", "segoeuib.ttf"), "couriernew": ("cour.ttf", "courbd.ttf"),
           "cambria": ("cambria.ttc", "cambriab.ttf"), "verdana": ("verdana.ttf", "verdanab.ttf"), "sakkalmajalla": ("majalla.ttf", "majallab.ttf"),
           "simplifiedarabic": ("simpo.ttf", "simpbdo.ttf"), "traditionalarabic": ("trado.ttf", "tradbdo.ttf")}


def windows_face(base, bold):
    import editor_fonts
    files = WINDOWS.get(editor_fonts.stem(base))
    path = places.font(files[bool(bold)]) if files else None
    return path if path and path.suffix == ".ttf" and path.is_file() else None


def _outline(gs, name):
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    pen = DecomposingRecordingPen(gs)   # a letter made of parts, by its drawing: a subset names its parts otherwise
    try:
        gs[name].draw(pen)
    except Exception:
        return None
    return repr(pen.value) if pen.value else None


def windows_face_by_glyphs(tt):
    """The face a renamed subset was cut from: its glyphs, at the same numbers, are that face's own."""
    gs, order = tt.getGlyphSet(), tt.getGlyphOrder()
    probe = []
    for gid in range(3, len(order)):
        o = _outline(gs, order[gid])
        if o and len(o) > 200:   # a dot or a bar tells no face
            probe.append((gid, o))
            if len(probe) == 6:
                break
    if len(probe) < 2:
        return None
    for files in WINDOWS.values():
        for file in files:
            path = places.font(file)
            try:
                whole = TTFont(str(path), lazy=True, fontNumber=0)
                names, shapes = whole.getGlyphOrder(), whole.getGlyphSet()
                if path.suffix == ".ttf" and probe[-1][0] < len(names) and all(_outline(shapes, names[g]) == o for g, o in probe):
                    return path
            except Exception:
                continue
    return None


def library_forms(base, tt, mapless=False):
    """(gid -> form, gid -> text) for an embedded subset stripped of its substitutions, from the
    whole face of the same family in the app's font library (Chrome keeps no GSUB).
    A glyph is matched by its outline, so another version of the face cannot mislead it."""
    try:
        import editor_fonts
        bold = "bold" in base.lower() or ("OS/2" in tt and tt["OS/2"].usWeightClass >= 600)
        path = editor_fonts.library_face(re.sub(r"^[A-Z]{6}\+", "", base), bold) or (windows_face(base, bold) or windows_face_by_glyphs(tt) if mapless else None)
    except Exception:
        return {}, {}
    if not path:
        return {}, {}
    key = str(path)
    if key not in _LIBRARY:
        try:
            whole = TTFont(key, lazy=False)
            form, truth = glyph_forms(whole), font_truth(whole)
            gs = whole.getGlyphSet()
            by_outline = {}
            for gid, name in enumerate(whole.getGlyphOrder()):
                o = _outline(gs, name)
                if o and (gid in form or gid in truth):
                    by_outline.setdefault(o, []).append(gid)
            _LIBRARY[key] = (form, truth, by_outline)
        except Exception:
            _LIBRARY[key] = ({}, {}, {})
    form, truth, by_outline = _LIBRARY[key]
    if not by_outline:
        return {}, {}
    gs = tt.getGlyphSet()
    forms, texts = {}, {}
    for gid, name in enumerate(tt.getGlyphOrder()):
        same = by_outline.get(_outline(gs, name))
        if not same:
            continue
        w = gid if gid in same else same[0]   # Arial draws ﻟ and ﻠ alike: a subset that kept its numbers says which
        if w in form:
            forms[gid] = form[w]
        if w in truth:
            texts[gid] = truth[w]
    return forms, texts


def infer_forms(runs, text_of):
    """font xref -> code -> Counter of the joining form each Arabic letter glyph shows,
    from the letters beside it: on the page the logical previous letter is to its right."""
    forms = defaultdict(lambda: defaultdict(Counter))
    for font, size, glyphs in runs:
        texts = text_of.get(font.xref)
        if not texts:
            continue
        glyphs = sorted(glyphs, key=lambda g: g[1])  # left to right on the page
        for i, (code, x) in enumerate(glyphs):
            ch = texts.get(code, "")
            if not ch or not ARABIC.match(ch):
                continue
            c = ord(ch[0])
            near = lambda j: texts.get(glyphs[j][0], "") if 0 <= j < len(glyphs) and abs(glyphs[j][1] - x) < 2.5 * size else ""
            p, n = near(i + 1), near(i - 1)
            jp = bool(p) and c in CAN_JOIN_PREV and ord(p[-1]) in CAN_JOIN_NEXT
            jn = bool(n) and c in CAN_JOIN_NEXT and ord(n[0]) in CAN_JOIN_PREV
            forms[font.xref][code]["medial" if jp and jn else "final" if jp else "initial" if jn else "isolated"] += 1
    return forms


# ---------- building and installing the font ----------

def cff_to_ttf(program):
    """A bare CFF program (JasperReports embeds 29LT Bukra so) as a TrueType
    font with the same glyphs in the same order: outlines turned to quadratic curves,
    advances from the charstrings. Returns (TrueType bytes, CID -> gid or None)."""
    from fontTools.cffLib import CFFFontSet
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    cff = CFFFontSet()
    cff.decompile(io.BytesIO(program), None)
    top = cff[cff.fontNames[0]]
    names = list(top.charset)
    cid_gid = {int(n[3:]): i for i, n in enumerate(names) if re.fullmatch(r"cid\d+", n)} \
        if hasattr(top, "ROS") else None
    upm = int(round(1 / top.FontMatrix[0])) if top.FontMatrix and top.FontMatrix[0] else 1000
    order, glyphs, metrics, seen = [], {}, {}, set()
    for i, n in enumerate(names):
        name = n if n not in seen and (i or n == ".notdef") else (".notdef" if not i else f"g{i}")
        seen.add(name)
        pen = TTGlyphPen(None)
        cs = top.CharStrings[n]
        cs.draw(Cu2QuPen(pen, upm / 1000, reverse_direction=True))
        g = pen.glyph()
        g.recalcBounds(None)
        order.append(name)
        glyphs[name] = g
        metrics[name] = (int(round(getattr(cs, "width", 0) or 0)), getattr(g, "xMin", 0) if g.numberOfContours else 0)
    fb = FontBuilder(upm, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({})
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    ys = [v for g in glyphs.values() if g.numberOfContours for v in (g.yMin, g.yMax)] or [0, upm]
    fb.setupHorizontalHeader(ascent=max(ys), descent=min(ys))
    fb.setupNameTable({"familyName": cff.fontNames[0], "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=max(ys), sTypoDescender=min(ys), usWinAscent=max(ys), usWinDescent=-min(ys))
    fb.setupPost()
    out = io.BytesIO()
    fb.save(out)
    return out.getvalue(), cid_gid


def build_font(program, cmap, family, viewer_map=None, variants=None):
    """viewer_map (simple TrueType fonts): code point -> gid as viewers look glyphs up in
    the program (WinAnsi code -> Unicode -> cmap). These entries win over ours, and the
    program's own Unicode entries are kept, so the page draws exactly as before."""
    tt = TTFont(io.BytesIO(program), recalcBBoxes=False, recalcTimestamp=False)
    order = tt.getGlyphOrder()
    if viewer_map is not None:
        gid_of = {g: i for i, g in enumerate(order)}
        old = {}
        if "cmap" in tt:
            for t in tt["cmap"].tables:
                if (t.platformID, t.platEncID) in ((3, 1), (3, 10), (0, 3), (0, 4)):
                    old.update({cp: gid_of[g] for cp, g in t.cmap.items() if g in gid_of})
        cmap = {**cmap, **old, **viewer_map}
    table = newTable("cmap")
    table.tableVersion = 0
    from fontTools.ttLib.tables._c_m_a_p import cmap_format_4, cmap_format_12
    bmp = {cp: order[g] for cp, g in cmap.items() if cp <= 0xFFFF and g < len(order)}
    full = {cp: order[g] for cp, g in cmap.items() if g < len(order)}
    sub4 = cmap_format_4(4); sub4.platformID, sub4.platEncID, sub4.language, sub4.cmap = 3, 1, 0, bmp
    sub12 = cmap_format_12(12); sub12.platformID, sub12.platEncID, sub12.language, sub12.cmap = 3, 10, 0, full
    sub12.format, sub12.reserved, sub12.length, sub12.nGroups = 12, 0, 0, 0
    table.tables = [sub4, sub12]
    if variants:   # (cp, selector) -> gid: the other alternates of one form (rescue())
        from fontTools.ttLib.tables._c_m_a_p import cmap_format_14
        sub14 = cmap_format_14(14); sub14.platformID, sub14.platEncID, sub14.language = 0, 5, 0xFF
        sub14.cmap = {}
        sub14.uvsDict = {}
        for (cp, vs), g in variants.items():
            if g < len(order):
                sub14.uvsDict.setdefault(vs, []).append((cp, order[g]))
        table.tables.append(sub14)
    # keep the program's own symbol and Mac subtables: viewers use them to find the glyph
    # of each code of a simple TrueType font, so the page still draws the same
    if "cmap" in tt:
        table.tables += [t for t in tt["cmap"].tables if (t.platformID, t.platEncID) in ((3, 0), (1, 0))]
    tt["cmap"] = table
    for t in ("GSUB", "GPOS", "kern", "morx", "mort"):  # glyphs are already shaped and placed
        if t in tt:
            del tt[t]
    if "name" not in tt:
        tt["name"] = newTable("name"); tt["name"].names = []
    tt["name"].names = [n for n in tt["name"].names if n.nameID not in (1, 2, 3, 4, 6, 16, 17)]
    for nid, val in ((1, family), (2, "Regular"), (3, family), (4, family), (6, family)):
        tt["name"].setName(val, nid, 3, 1, 0x409)
    if "OS/2" not in tt or "post" not in tt:
        template = TTFont(str(places.font("arial.ttf")), lazy=True)
        for t in ("OS/2", "post"):
            if t not in tt:
                tt[t] = template[t]
        tt["post"].formatType = 3.0
    os2 = tt["OS/2"]
    os2.usFirstCharIndex = min(bmp) if bmp else 32
    os2.usLastCharIndex = max(bmp) if bmp else 32
    os2.fsSelection = (os2.fsSelection & ~0b1100001) | 0b1000000   # plain "Regular" of its own family
    os2.ulUnicodeRange1 |= (1 << 13)                              # Arabic
    os2.ulCodePageRange1 = getattr(os2, "ulCodePageRange1", 0) | 1 | (1 << 6)
    if "head" in tt:
        tt["head"].macStyle = 0
    out = io.BytesIO()
    tt.save(out)
    return out.getvalue()


# ---------- the PDF side ----------

def code_to_gid(doc, xref, font, tt):
    """For the codes the PDF uses with this font: code -> gid of the embedded program."""
    if font.two:
        d = None
        from pdf_normalize_text import descendant_xref
        d = descendant_xref(doc, xref)
        kind, val = doc.xref_get_key(d, "CIDToGIDMap") if d else ("null", "")
        if kind == "xref":
            raw = doc.xref_stream(int(val.split()[0]))
            return lambda c: int.from_bytes(raw[2 * c:2 * c + 2], "big") if 2 * c + 1 < len(raw) else None
        return lambda c: c
    cmaps = {(t.platformID, t.platEncID): t.cmap for t in tt["cmap"].tables} if "cmap" in tt else {}
    gid_of = {g: i for i, g in enumerate(tt.getGlyphOrder())}

    def simple(c):
        for key, val in (((3, 0), 0xF000 + c), ((3, 0), c), ((1, 0), c),
                         ((3, 1), ord(bytes([c]).decode("cp1252", "replace")))):
            g = cmaps.get(key, {}).get(val)
            if g is not None:
                return gid_of.get(g)
        return None
    return simple


def embed(doc, xref, font, data):
    """Put the rebuilt program in the copy too: LibreOffice reads a simple font's family from
    the embedded program, not from its PDF name. Glyph ids and outlines are unchanged."""
    from pdf_normalize_text import descendant_xref
    holder = descendant_xref(doc, xref) if font.two else xref
    kind, val = doc.xref_get_key(holder, "FontDescriptor") if holder else ("null", "")
    if kind != "xref":
        return
    fd = int(val.split()[0])
    kind, val = doc.xref_get_key(fd, "FontFile2")
    if kind == "xref":
        ff = int(val.split()[0])
        doc.update_stream(ff, data)
        doc.xref_set_key(ff, "Length1", str(len(data)))


def write_tounicode(doc, xref, font, code_text):
    width = 4 if font.two else 2
    lines = [f"<{c:0{width}X}> <{''.join(f'{ord(ch):04X}' for ch in t)}>" for c, t in sorted(code_text.items())]
    body = []
    for i in range(0, len(lines), 100):
        chunk = lines[i:i + 100]
        body.append(f"{len(chunk)} beginbfchar\n" + "\n".join(chunk) + "\nendbfchar")
    rng = "<0000> <FFFF>" if font.two else "<00> <FF>"
    cmap = ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            f"1 begincodespacerange\n{rng}\nendcodespacerange\n" + "\n".join(body) +
            "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n")
    kind, val = doc.xref_get_key(xref, "ToUnicode")
    if kind == "xref":
        doc.update_stream(int(val.split()[0]), cmap.encode())
    else:
        new = doc.get_new_xref()
        doc.update_object(new, "<<>>")
        doc.update_stream(new, cmap.encode())
        doc.xref_set_key(xref, "ToUnicode", f"{new} 0 R")


def replace_entry(doc, xref, font, code, old, new):
    """Changes one bfchar entry of the font's ToUnicode stream in place, leaving every other
    entry as the file wrote it (the whole map rewritten from what this tool parses lost the
    entries it does not read: Word's ي and ال came out Greek)."""
    kind, val = doc.xref_get_key(xref, "ToUnicode")
    if kind != "xref":
        return False
    x = int(val.split()[0])
    data = doc.xref_stream(x).decode("latin1")
    hexes = lambda t: t.encode("utf-16-be").hex().upper()
    entry = re.compile(r"<0*%X>(\s*)<%s>" % (code, hexes(old)), re.I)
    for block in re.finditer(r"beginbfchar(.*?)endbfchar", data, re.S):
        m = entry.search(data, block.start(1), block.end(1))
        if m:
            width = 4 if font.two else 2
            data = data[:m.start()] + f"<{code:0{width}X}>{m.group(1)}<{hexes(new)}>" + data[m.end():]
            doc.update_stream(x, data.encode("latin1"))
            return True
    return False


def ligature_forms(doc, fonts, runs):
    """An Arabic ligature glyph (lam-alef, the word Allah) whose ToUnicode names several
    letters gets the one presentation-form code point it shows (U+FEFB, U+FEFC, U+FDF2...).
    LibreOffice reverses a glyph's letters along a right-to-left piece, so "لا" standing as a
    word of its own came out "ال"; one code point cannot be reversed. The form (isolated or
    final) comes from the letters beside it, as for rebuilt fonts. Only where the font
    LibreOffice will draw with has that form."""
    from pdf_normalize_text import installed_font
    texts = {x: f.uni for x, f in fonts.items() if any(len(t) > 1 and ARABIC.match(t) for t in f.uni.values())}
    if not texts:
        return []
    forms = infer_forms(runs, texts)
    notes = []
    for xref, uni in texts.items():
        font = fonts[xref]
        have = installed_font(font.base)
        changed = 0
        for code, text in list(uni.items()):
            if len(text) < 2 or not ARABIC.match(text) or not forms[xref].get(code):
                continue
            # a vowel mark LibreOffice put inside the cluster ("لًا") is left out: the
            # presentation form names the letters, and the mark would be reversed with them
            base = VS_CHARS.sub("", re.sub("[\u064B-\u065F\u0670]", "", text))
            cp = presentation(base, forms[xref][code].most_common(1)[0][0]) if len(base) > 1 else None
            if cp and (have is None or have.has_glyph(cp)) and replace_entry(doc, xref, font, code, text, chr(cp)):
                uni[code] = chr(cp)
                changed += 1
        if changed:
            notes.append(f"font {font.base}: {changed} Arabic ligature(s) given their presentation form")
    return notes


def rescue(doc, fonts, runs, rename_font):
    """fonts: xref -> pdf_normalize_text.Font; runs: (Font, size, [(code, x)]) for every
    text run of the document, from the rewriter's collect pass."""
    codes_used = defaultdict(set)
    uses = defaultdict(Counter)   # font xref -> code -> times drawn
    for font, _size, glyphs in runs:
        codes_used[font.xref].update(c for c, _x in glyphs)
        uses[font.xref].update(c for c, _x in glyphs)
    plans = {}
    notes = []
    # first decide what each glyph is (so letters next to a repaired glyph read right too)
    for xref, font in fonts.items():
        if not codes_used.get(xref):
            continue
        try:
            name, ext, _typ, program = doc.extract_font(xref)
        except Exception:
            continue
        if not program or ext not in ("ttf", "otf", "cid", "cff"):
            continue  # not embedded, or a Type1 program
        cid_gid = None
        try:
            if ext in ("cid", "cff") or program[:4] == b"OTTO":
                if program[:4] == b"OTTO":   # OpenType with CFF outlines: its CFF table
                    program = TTFont(io.BytesIO(program)).reader["CFF "]
                program, cid_gid = cff_to_ttf(program)
            tt = TTFont(io.BytesIO(program), lazy=False)
            truth = font_truth(tt)
            if "glyf" not in tt and "CFF " not in tt:
                continue
        except Exception:
            continue
        own_form = glyph_forms(tt)
        if not own_form:   # a subset without its substitutions: the library's whole face knows
            own_form, lib_truth = library_forms(font.base, tt, mapless=not truth)
            for g, t in lib_truth.items():
                truth.setdefault(g, t)
        g2c = code_to_gid(doc, xref, font, tt)
        if cid_gid is not None:   # CID-keyed CFF: Identity-H codes are CIDs, named in its charset
            g2c = lambda c, m=cid_gid: m.get(c)
        # does the PDF's own map disagree with the font? then the map is broken
        used = {c: font.uni.get(c, "") for c in codes_used[xref]}
        gid = {c: g2c(c) for c in used}
        # broken means no text, or text that cannot be right (Latin or private-use where the
        # font says Arabic, as in certificates whose map is random). Mere differences in which
        # base letter a shaped glyph names are not counted: Word and the font's own
        # substitutions legitimately disagree there
        def wrong(c):
            u, t = used[c], truth.get(gid[c], "")
            if not u or u == "�" or 0xE000 <= ord(u[0]) <= 0xF8FF:
                return bool(t)
            return bool(t) and bool(ARABIC.match(t)) and not ARABIC.match(u)
        # (a few codes without text are filled in below without calling the map broken)
        checked = [c for c in used if gid[c] in truth]
        bad = sum(map(wrong, checked))
        broken = bad >= 3 and bad > 0.5 * len(checked)
        # an installed font is only rebuilt when it lacks letters this text uses (Word sets
        # Arabic in Calibri, which has none, so LibreOffice falls back to another font)
        from pdf_normalize_text import installed_font
        have = installed_font(font.base)
        lacking = have is not None and any(
            t and not all(have.has_glyph(ord(ch)) for ch in t) for t in used.values())
        # glyphs nothing names: no text in the PDF's map and none in the font program (a
        # subset stripped of its cmap and glyph names)
        blank = [c for c, ch in used.items() if (not ch or ch == "�") and gid[c] is not None
                 and gid[c] not in truth]
        if not (font.lo_missing or broken or lacking or len(blank) >= 3):
            continue
        code_text = {}
        for c, ch in used.items():
            text = truth.get(gid[c]) if (broken or not ch or ch == "�") else ch
            if text:
                code_text[c] = text
        if blank:
            # named from their own outlines, by the letter whose shape they match (glyphs.py)
            try:
                import glyphs
                gaps = glyphs.spaces(tt, [gid[c] for c in blank])   # by code: a blank glyph is a space
                named = glyphs.name(tt, [gid[c] for c in blank if gid[c] not in gaps])
            except Exception:
                gaps, named = {}, {}
            for c in blank:
                if gid[c] in gaps or gid[c] in named:
                    code_text[c] = gaps.get(gid[c]) or named[gid[c]]
            if named:
                notes.append(f"font {font.base}: shapes named {len(named)} of {len(set(gid[c] for c in blank))} "
                             f"glyphs no map named")
        plans[xref] = (font, program, tt, broken, code_text, gid, own_form)
    forms = infer_forms(runs, {x: p[4] for x, p in plans.items()})
    for xref, (font, program, tt, broken, code_text, gid, own_form) in plans.items():
        code_cp = {}
        taken = {}  # code point -> gid already given it
        variants, var_of, code_vs = {}, {}, {}   # (cp, selector) -> gid; code -> selector
        # the glyph used most keeps the plain code point, so the fewest letters need a selector
        for c, text in sorted(code_text.items(), key=lambda kv: -uses[xref][kv[0]]):
            # the font's own word for the glyph's form beats guessing it from its neighbours
            form = own_form.get(gid[c]) or (
                forms[xref][c].most_common(1)[0][0] if forms[xref].get(c) else "isolated")
            if ARABIC.match(text[0]):
                cp = presentation(text, form) or (ord(text) if len(text) == 1 else None)
            else:
                cp = ord(text) if len(text) == 1 else presentation(text, "compat")
            if cp and gid[c] is not None and taken.get(cp, gid[c]) == gid[c]:
                code_cp[c] = cp
                taken[cp] = gid[c]
            elif cp and gid[c] is not None and ARABIC.match(text[0]):
                # another glyph of the same letter in the same form (Amiri's contextual
                # alternates: up to 19 per form in a Chrome print). Without the
                # form's code point the letter kept its base one, which the rebuilt font lacks,
                # and Draw drew it in a fallback font, unjoined. The form's code point alone made
                # Draw draw the first alternate, of another width and shape ("لها", "الأول" and
                # "ما" came apart): each further alternate is that code point followed by a
                # variation selector, which the rebuilt font maps to the glyph itself (cmap
                # format 14, read by LibreOffice). the editor drops the selector when it reads.
                code_cp[c] = cp
                k = var_of.setdefault((cp, gid[c]), sum(1 for q, _g in var_of if q == cp))
                code_vs[c] = VS[k] if k < len(VS) else None
                if code_vs[c]:
                    variants[(cp, code_vs[c])] = gid[c]
        if not code_cp:
            continue
        # "lo": the installed copy differs from the embedded one (below), so it gets its own
        # name and is never confused with one installed before that split
        clash_tag = b"lo" if (not font.two and any(
            bytes([c]).decode("cp1252", "replace") != chr(cp) for c, cp in code_cp.items())) else b""
        tag = hashlib.sha1(program + repr(sorted(taken.items())).encode() + repr(sorted(variants.items())).encode() + clash_tag).hexdigest()[:8]
        # LibreOffice reads style words in a font name (Bold, Regular...) and then asks for
        # another family or a synthetic weight: the name carries none, and ends in the tag
        stem = re.sub(r"^[A-Z]{6}\+", "", font.base)
        stem = re.sub(r"(?i)regular|bold|italic|oblique|black|light|medium|semi|demi|thin|heavy|book|"
                      r"identity|[-,_ ]h$|mt$|ps", "", stem)
        family = "PF" + re.sub(r"[^A-Za-z0-9]", "", stem)[:16] + tag
        try:
            viewer_map = None
            if not font.two:
                g2c = code_to_gid(doc, xref, font, tt)
                viewer_map = {}
                for code in range(256):
                    g = g2c(code)
                    ch = bytes([code]).decode("cp1252", "replace")
                    if g is not None and ch != "�":
                        viewer_map[ord(ch)] = g
            data = build_font(program, taken, family, viewer_map, variants)
        except Exception as e:
            notes.append(f"font {font.base}: could not rebuild ({str(e)[:60]})")
            continue
        if not font.two:
            embed(doc, xref, font, data)  # Type0 fonts are found by their PDF name already
        new_map = dict(font.uni)          # codes not drawn on these pages keep their old text
        new_map.update(code_text)
        new_map.update({c: chr(cp) + (chr(code_vs[c]) if code_vs.get(c) else "") for c, cp in code_cp.items()})
        write_tounicode(doc, xref, font, new_map)
        rename_font(doc, xref, font, family)
        font.uni = new_map
        font.lo_missing = False
        notes.append(f"font {font.base} -> {family} ({len(code_cp)} glyphs{', map rebuilt' if broken else ''})")
    return notes
