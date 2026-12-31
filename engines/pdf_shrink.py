"""A PDF back to the size its content needs (a 367 KB paper edited in Documental
came out at 6 MB; an edited or converted file must stay about the size of its original).

What made it grow was fonts embedded whole. the editor writes every face it types in with its whole
program (so more letters can be typed), editor_fonts.py loads whole look-alikes beside it, and
some makers (Gradal's papers) embed whole Windows fonts: a few hundred KB to over 1 MB each, for
a few dozen letters. Here:
  - a whole face no page uses is taken out of the page;
  - a whole face that is used keeps only the letters on the pages (MuPDF's subsetter, which
    keeps the glyph numbers, so the editor completes it again from the same face on this machine);
  - every stream is compressed, and what nothing points to is dropped.

Only faces that can be had again here are cut: the editor's own (marked PCFullFont) and whole
Windows fonts installed on this machine. A subset, a rescued font (PF...) and a whole font this
machine lacks stay as they are, so no letter the user could type is lost.

Nothing changes unless it is proven the same: every page of the result must draw the same and
read the same, or the file is left as it was. A signed or encrypted file is never touched, and a
file with form fields keeps its fonts (what is typed in a field needs them).

the editor runs this on what it is about to write at every save (crates/platform/src/shrink.rs);
the document open in it keeps its whole faces, so editing and undo go on as before.

Usage: python -I pdf_shrink.py <in.pdf> <out.pdf>
  exit 0: out.pdf written, smaller than in.pdf. exit 3: nothing to gain, or left alone.
"""
import re
import sys
from pathlib import Path

import pymupdf

import places

TAG = re.compile(r"^[A-Z]{6}\+")
RESCUED = re.compile(r"^PF[A-Za-z0-9]+?[0-9a-f]{8}$")
CHECK_DPI = 72
MIN_SOURCE = 64 * 1024     # smaller files have nothing to lose
WORTH = 0.95               # rewritten only when at least 5% goes


def key(name):
    return re.sub(r"[^a-z0-9]", "", TAG.sub("", name or "").lower())


def windows_faces():
    """The full names of the fonts installed on this machine, as the system lists them."""
    out = set()
    if places.MAC:
        import typeface
        for f in typeface.faces():
            style = " ".join(w for w, on in (("Bold", f.bold), ("Italic", f.italic)) if on)
            if not f.ours:
                out.update((key(f"{f.family} {style}"), key(Path(f.path).stem)))
        return out
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as k:
                    for i in range(winreg.QueryInfoKey(k)[1]):
                        name = re.sub(r"\s*\((TrueType|OpenType)\)$", "", winreg.EnumValue(k, i)[0])
                        out.update(key(n) for n in name.split(" & "))
            except OSError:
                continue
    except ImportError:
        pass
    return out


def ref(doc, xref, name):
    kind, value = doc.xref_get_key(xref, name)
    if kind == "array":
        value = value.strip("[] ")
    m = re.match(r"(\d+) 0 R", value) if kind in ("xref", "array") else None
    return int(m.group(1)) if m else 0


def parts(doc, xref):
    """(descendant, descriptor, program stream) of the font at xref; 0 for what it lacks."""
    down = ref(doc, xref, "DescendantFonts") or xref
    desc = ref(doc, down, "FontDescriptor")
    prog = 0
    if desc:
        prog = next((p for p in (ref(doc, desc, k) for k in ("FontFile2", "FontFile3", "FontFile")) if p), 0)
    return down, desc, prog


def fonts_of(doc):
    out = {}
    for page in doc:
        for f in page.get_fonts(full=True):
            if f[0] and f[0] not in out:
                out[f[0]] = f[3]
    return out


def names_in_program(data):
    """(full name, PostScript name) the font program gives itself."""
    import io
    from fontTools.ttLib import TTFont
    try:
        t = TTFont(io.BytesIO(data), lazy=True)["name"]
        return t.getDebugName(4) or "", t.getDebugName(6) or ""
    except Exception:
        return "", ""


def unicode_map(cmap):
    """{code: UTF-16BE hex} of a two-byte ToUnicode map."""
    out = {}
    text = cmap.decode("latin-1")
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for code, uni in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f\s]+)>", block):
            out[int(code, 16)] = re.sub(r"\s", "", uni)
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for a, b, one, many in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[(.*?)\])", block, re.S):
            a, b = int(a, 16), int(b, 16)
            if one:
                for i in range(b - a + 1):
                    out[a + i] = f"{int(one, 16) + i:0{len(one)}X}"
            else:
                for i, uni in enumerate(re.findall(r"<([0-9A-Fa-f]+)>", many)):
                    out[a + i] = uni
    return out


def cut_unicode(doc, xref):
    """Leaves in the ToUnicode map of a cut font only the letters it still draws (without this
    the editor believes the font has every letter, and what is typed comes out blank), and gives
    the program a character map of the same letters, which the subsetter dropped (without it
    the editor cannot match it with the whole face on this machine, and types in another one)."""
    import io
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables._c_m_a_p import CmapSubtable
    down, _desc, prog = parts(doc, xref)
    tt = TTFont(io.BytesIO(doc.xref_stream(prog)), lazy=True, recalcBBoxes=False, recalcTimestamp=False)
    glyf, order = tt["glyf"], tt.getGlyphOrder()
    to = ref(doc, down, "CIDToGIDMap")
    gids = doc.xref_stream(to) if to else None

    def glyph(code):
        gid = code if gids is None else int.from_bytes(gids[2 * code:2 * code + 2], "big")
        return order[gid] if 0 < gid < len(order) else None

    def drawn(code, uni):
        return bool(glyph(code)) and (uni.upper() in ("0020", "00A0") or glyf[glyph(code)].numberOfContours != 0)

    ux = ref(doc, xref, "ToUnicode")
    left = {c: u for c, u in sorted(unicode_map(doc.xref_stream(ux)).items()) if drawn(c, u)}
    rows = [f"<{c:04X}> <{u}>" for c, u in left.items()]
    table = CmapSubtable.newSubtable(4)
    table.platformID, table.platEncID, table.language = 3, 1, 0
    table.cmap = {int(u, 16): glyph(c) for c, u in left.items() if len(u) == 4}
    # two PDF fonts may share the program: the letters of both stay in its map
    if "cmap" in tt:
        table.cmap = {**(tt.getBestCmap() or {}), **table.cmap}
        table.cmap = {c: g for c, g in table.cmap.items() if c <= 0xFFFF}
    tt["cmap"] = newTable("cmap")
    tt["cmap"].tableVersion, tt["cmap"].tables = 0, [table]
    buf = io.BytesIO()
    tt.save(buf)
    doc.update_stream(prog, buf.getvalue())
    doc.xref_set_key(prog, "Length1", str(len(buf.getvalue())))
    if doc.xref_get_key(prog, "PCFullFont")[0] != "null":
        doc.xref_set_key(prog, "PCFullFont", "null")   # it is whole no more
    body = "".join(f"{len(rows[i:i + 100])} beginbfchar\n" + "\n".join(rows[i:i + 100]) + "\nendbfchar\n"
                   for i in range(0, len(rows), 100))
    new = doc.get_new_xref()   # its own map: another font may share the old one
    doc.update_object(new, "<<>>")
    doc.update_stream(new, ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CMapName /DocumentalUnicode def\n"
                            "/CMapType 2 def\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n" + body +
                            "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n").encode("latin-1"), new=True)
    doc.xref_set_key(xref, "ToUnicode", f"{new} 0 R")


def cuttable(doc, xref, base, installed):
    """Whether this font's program is whole and can be had again on this machine: a two-byte
    TrueType font with a Unicode map, the only kind whose missing letters the editor can tell.
    Returns (yes, PostScript name)."""
    _down, desc, prog = parts(doc, xref)
    if not prog or RESCUED.match(TAG.sub("", base)):
        return False, ""
    if (doc.xref_get_key(xref, "Subtype")[1] != "/Type0" or doc.xref_get_key(xref, "Encoding")[1] != "/Identity-H"
            or not ref(doc, xref, "ToUnicode") or ref(doc, desc, "FontFile2") != prog):
        return False, ""
    if doc.xref_get_key(prog, "PCFullFont")[0] != "null":
        return True, ""
    if TAG.match(base):
        return False, ""
    full, ps = names_in_program(doc.xref_stream(prog))
    return (key(full) in installed or key(base) in installed), ps


def font_dict(doc, page):
    """[(xref, key path)] of the page's own Font resources, wherever they are written."""
    kind, value = doc.xref_get_key(page.xref, "Resources")
    owner, path = page.xref, "Resources/"
    if kind == "xref":
        owner, path = int(value.split()[0]), ""
    elif kind != "dict":
        return None
    kind, value = doc.xref_get_key(owner, path + "Font")
    if kind == "xref":
        return int(value.split()[0]), ""
    return (owner, path + "Font/") if kind == "dict" else None


def drop_unused(doc):
    """Takes the editor's whole faces (PCFull...) that a page never sets out of its fonts. A
    name used anywhere that shares the dictionary, or inside a form of the page, stays."""
    used, where = {}, {}
    for page in doc:
        at = font_dict(doc, page)
        if not at:
            continue
        data = b" ".join(doc.xref_stream(x) or b"" for x in page.get_contents())
        for form in page.get_xobjects():
            data += b" " + (doc.xref_stream(form[0]) or b"")
        used.setdefault(at, set()).update(re.findall(rb"/(PCFull\d+)\b", data))
        where.setdefault(at, set()).update(f[4] for f in page.get_fonts() if f[4].startswith("PCFull"))
    n = 0
    for (xref, path), names in where.items():
        for name in names - {u.decode() for u in used[(xref, path)]}:
            if doc.xref_get_key(xref, path + name)[0] != "null":
                doc.xref_set_key(xref, path + name, "null")
                n += 1
    return n


def cut_fonts(doc):
    """Cuts the whole faces that can be had again to the letters used; returns their xrefs. The rest are put back
    exactly as they were (MuPDF cuts every font of the file, or none)."""
    installed = windows_faces()
    keep, cut = [], {}
    for xref, base in fonts_of(doc).items():
        yes, ps = cuttable(doc, xref, base, installed)
        if yes:
            cut[xref] = ps
        else:
            keep.append(xref)
    if not cut:
        return set()
    saved, shared = {}, set()
    for xref in keep:
        down, desc, prog = parts(doc, xref)
        extra = [ref(doc, down, "CIDToGIDMap"), ref(doc, down, "W"), ref(doc, xref, "Widths"), ref(doc, xref, "ToUnicode"),
                 ref(doc, xref, "Encoding")]
        for x in {xref, down, desc, prog, *extra} - {0}:
            if x not in saved:
                saved[x] = (doc.xref_object(x), doc.xref_stream_raw(x) if doc.xref_is_stream(x) else None)
        shared.add(prog)
    doc.subset_fonts()
    for x, (obj, raw) in saved.items():
        if raw is not None:
            doc.update_stream(x, raw, new=True, compress=False)
        doc.update_object(x, obj)
    for xref, ps in cut.items():
        # a whole font named by its full name ("Calibri Regular") takes its PostScript name, by
        # which the editor finds the same face again
        now = doc.xref_get_key(xref, "BaseFont")[1].lstrip("/")
        tag = TAG.match(now)
        if ps and re.fullmatch(r"[A-Za-z0-9\-]+", ps):
            down, desc, _prog = parts(doc, xref)
            name = "/" + (tag.group(0) if tag else "DOCMTL+") + ps
            doc.xref_set_key(xref, "BaseFont", name)
            if down != xref:
                doc.xref_set_key(down, "BaseFont", name)
            if desc:
                doc.xref_set_key(desc, "FontName", name)
        cut_unicode(doc, xref)
    return set(cut)


LINE = re.compile(rb"^q (?:-?[\d.]+ ){6}cm BT /\S+ [\d.]+ Tf .* Tm \[.*\] TJ ET Q$", re.M)   # pdf_normalize_text's own


def tighten(doc):
    """Writes the text lines of pdf_normalize_text.py shorter: positions to a thousandth of a
    point, no shift under a hundredth of a thousandth of the letter's size, and the strongest
    compression. On a 119-page Chrome paper they were most of what the copy had grown by."""
    import zlib

    def line(m):
        s = re.sub(rb"(-?[\d.]+) (-?[\d.]+) Tm", lambda k: b" ".join(
            (b"%.3f" % float(v)).rstrip(b"0").rstrip(b".") for v in k.groups()) + b" Tm", m.group(0))
        return re.sub(rb" -?0\.00\d* (?=<)", b" ", s)

    for page in doc:
        for x in page.get_contents():
            raw = doc.xref_stream(x)
            new = LINE.sub(line, raw)
            if new != raw:
                doc.update_stream(x, zlib.compress(new, 9), new=True, compress=False)
                doc.xref_set_key(x, "Filter", "/FlateDecode")
                doc.xref_set_key(x, "DecodeParms", "null")


def same(a, b, pages=None, share=0.0, step=0):
    """Every page reads the same in both, and pages (all by default) draw the same. For the
    positions tighten rounds, up to share of the samples may differ, by at most step levels (an
    edge drawn a quarter of a pixel aside; a lost letter differs by far more)."""
    import numpy as np
    if len(a) != len(b):
        return False
    for n, (p, q) in enumerate(zip(a, b)):
        if p.get_text("text") != q.get_text("text"):
            return False
        if pages is not None and n not in pages:
            continue
        s, t = p.get_pixmap(dpi=CHECK_DPI), q.get_pixmap(dpi=CHECK_DPI)
        if (s.width, s.height) != (t.width, t.height):
            return False
        if s.samples != t.samples:
            u, v = (np.frombuffer(k.samples, np.uint8).astype(np.int16) for k in (s, t))
            d = abs(u - v)
            if d.max() > step or (d > 0).mean() > share:
                return False
    return True


def shrink(data, tight=False):
    """The smaller PDF (bytes) for data (bytes), or None when it is left alone. tight: the text
    lines of a new editable copy are written shorter too (not at a save, which must be quick)."""
    if len(data) < MIN_SOURCE or b"/ByteRange" in data:
        return None
    src = pymupdf.open(stream=data, filetype="pdf")
    if src.is_encrypted or src.needs_pass or src.metadata.get("encryption") or src.is_repaired or src.get_sigflags() > 0:
        return None

    def attempt(data, change, worth, share=0.0, step=0):
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
            pages = change(doc)
            out = doc.tobytes(garbage=3, deflate=True, use_objstms=1)
            ok = len(out) < len(data) * worth and same(src, pymupdf.open(stream=out, filetype="pdf"), pages, share, step)
            return out if ok else None
        except Exception:
            return None

    def fonts(doc):
        drop_unused(doc)
        cut = cut_fonts(doc)
        return {p.number for p in doc if any(f[0] in cut for f in p.get_fonts())}   # no other page can draw otherwise

    out = None
    if not src.is_form_pdf:
        out = attempt(data, fonts, WORTH)
    if not out:
        out = attempt(data, lambda doc: None, WORTH)
    if tight:
        out = attempt(out or data, tighten, 1.0 if out else WORTH, 0.001, 96) or out
    return out


def shrink_file(path, tight=False):
    """Shrinks the file in place (through a file beside it). Returns (before, after) or None."""
    import os
    path = Path(path)
    data = path.read_bytes()
    out = shrink(data, tight)
    if not out:
        return None
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(out)
    os.replace(tmp, path)
    return len(data), len(out)


def main():
    pymupdf.TOOLS.mupdf_display_errors(False)
    src, dst = sys.argv[1:3]
    out = shrink(Path(src).read_bytes())
    if not out:
        sys.exit(3)
    Path(dst).write_bytes(out)


if __name__ == "__main__":
    main()
