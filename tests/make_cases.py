"""Builds one-page test PDFs, each showing one way real PDFs write text that editors such
as LibreOffice Draw mis-place. Every page holds the same small table (rules plus text in
cells), so a shift of text against its cell is easy to measure.

Usage: python -X utf8 tests/make_cases.py <out_dir>
"""
import os
import sys
from pathlib import Path

import pymupdf

FONTS = Path(r"C:\Windows\Fonts")
ROWS = [("Test Name", "Result", "Unit", "Range"),
        ("Hemoglobin", "17.6", "g/dL", "13 - 17"),
        ("Hematocrit", "50.1", "%", "39 - 52"),
        ("Red cell count", "5.98", "x10^6/ul", "4.2 - 6"),
        ("Platelet Count", "214", "x10^3/ul", "150 - 450")]
COLS = [50, 230, 350, 450, 545]   # cell borders, points
TOP, ROW_H, SIZE = 120, 24, 10.5


def gid_hex(font, text):
    return "".join(f"{font.has_glyph(ord(c)):04x}" for c in text)


def table_rules():
    ops = ["0 0 0 RG 0.8 w"]
    for r in range(len(ROWS) + 1):
        y = 842 - (TOP + r * ROW_H)
        ops.append(f"{COLS[0]} {y} m {COLS[-1]} {y} l S")
    for x in COLS:
        ops.append(f"{x} {842 - TOP} m {x} {842 - TOP - len(ROWS) * ROW_H} l S")
    return "\n".join(ops)


def cells():
    """(x, y_baseline in PDF space, text) for every cell, left-aligned 5 pt into the cell."""
    for r, row in enumerate(ROWS):
        y = 842 - (TOP + r * ROW_H) - ROW_H + 8
        for c, text in enumerate(row):
            yield COLS[c] + 5, y, text


def new_page(fontfile="arial.ttf", name="F1"):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    # writing text makes PyMuPDF embed the font as Type0 / Identity-H with ToUnicode (plain
    # insert_font does not); the content is replaced afterwards
    page.insert_text((0, -50), "".join(sorted({c for row in ROWS for t in row for c in t})),
                     fontname=name, fontfile=str(FONTS / fontfile), fontsize=SIZE)
    return doc, page, pymupdf.Font(fontfile=str(FONTS / fontfile))


def write(doc, page, content):
    if not page.get_contents():
        page.draw_line((0, 0), (0, 0))  # make a content stream to overwrite
    page.clean_contents()
    doc.update_stream(page.get_contents()[0], content.encode())


def case_normal(out):
    doc, page, f = new_page()
    body = [table_rules(), "BT"]
    for x, y, t in cells():
        body.append(f"/F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm <{gid_hex(f, t)}> Tj")
    write(doc, page, "\n".join(body + ["ET"]))
    doc.save(out)


def case_mirrored(out, in_form=False):
    """Flipped page matrix, negative font size and -100 Tz (seen in the lab report)."""
    doc, page, f = new_page()
    body = [table_rules(), "q 1 0 0 -1 0 842 cm -100 Tz", "BT"]
    for x, y, t in cells():
        yd = 842 - y  # in the flipped space
        body.append(f"/F1 -{SIZE} Tf 1 0 0 1 {x} {yd} Tm <{gid_hex(f, t)}> Tj")
    body += ["ET", "Q"]
    if not in_form:
        write(doc, page, "\n".join(body))
    else:
        # the same text drawn from a Form XObject, as many generators do for every page
        form = doc.get_new_xref()
        fontref = page.get_fonts(full=True)[0][0]
        doc.update_object(form, f"<< /Type /XObject /Subtype /Form /BBox [0 0 595 842] "
                                f"/Resources << /Font << /F1 {fontref} 0 R >> >> >>")
        doc.update_stream(form, "\n".join(body).encode())
        write(doc, page, "q /Fm1 Do Q")
        doc.xref_set_key(page.xref, "Resources", f"<< /Font << /F1 {fontref} 0 R >> /XObject << /Fm1 {form} 0 R >> >>")
    doc.save(out)


def case_kerned(out):
    """Every glyph placed with a TJ adjustment and an anonymous font name (browser print)."""
    doc, page, f = new_page()
    fx = page.get_fonts(full=True)[0][0]
    doc.xref_set_key(fx, "BaseFont", "/CIDFont+F1")
    body = [table_rules(), "BT"]
    for x, y, t in cells():
        parts = []
        for ch in t:
            parts.append(f"<{gid_hex(f, ch)}> {'-0.15' if ch != ' ' else '-0.84'}")
        body.append(f"/F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm [{' '.join(parts)}] TJ")
    write(doc, page, "\n".join(body + ["ET"]))
    doc.save(out)


def case_spacing(out):
    """Character and word spacing set on the text (Tc, Tw)."""
    doc, page, f = new_page()
    body = [table_rules(), "BT 0.6 Tc"]
    for x, y, t in cells():
        body.append(f"/F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm <{gid_hex(f, t)}> Tj")
    write(doc, page, "\n".join(body + ["ET"]))
    doc.save(out)


def case_scaled(out):
    """Condensed text: horizontal scaling 80%."""
    doc, page, f = new_page()
    body = [table_rules(), "BT 80 Tz"]
    for x, y, t in cells():
        body.append(f"/F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm <{gid_hex(f, t)}> Tj")
    write(doc, page, "\n".join(body + ["ET"]))
    doc.save(out)


def case_unembedded(out):
    """A font that is referenced but not embedded and not installed: only its widths are
    in the file. Editors substitute another font with other widths."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    v = pymupdf.Font(fontfile=str(FONTS / "verdana.ttf"))
    widths = " ".join(str(round(v.glyph_advance(c) * 1000)) for c in range(32, 127))
    fd = doc.get_new_xref()
    doc.update_object(fd, "<< /Type /FontDescriptor /FontName /FuturaStd-Book /Flags 32 /FontBBox [-200 -250 1200 950] "
                          "/ItalicAngle 0 /Ascent 900 /Descent -250 /CapHeight 700 /StemV 80 >>")
    font = doc.get_new_xref()
    doc.update_object(font, f"<< /Type /Font /Subtype /TrueType /BaseFont /FuturaStd-Book /FirstChar 32 "
                            f"/LastChar 126 /Widths [{widths}] /Encoding /WinAnsiEncoding /FontDescriptor {fd} 0 R >>")
    body = [table_rules(), "BT"]
    for x, y, t in cells():
        s = t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        body.append(f"/F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm ({s}) Tj")
    write(doc, page, "\n".join(body + ["ET"]))
    doc.xref_set_key(page.xref, "Resources", f"<< /Font << /F1 {font} 0 R >> >>")  # after write: it resets them
    doc.save(out)


def case_arabic(out):
    """Arabic labels beside English values, shaped by MuPDF (as Word/Chrome PDFs are)."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    archive = pymupdf.Archive(str(FONTS))
    css = "@font-face {font-family: ar; src: url(arial.ttf);} * {font-family: ar; font-size: 10.5pt; margin:0}"
    labels = ["اسم الفحص", "الهيموجلوبين", "الهيماتوكريت", "عدد الكريات الحمراء", "الصفائح الدموية"]
    shape = page.new_shape()
    for r in range(len(ROWS) + 1):
        y = TOP + r * ROW_H
        shape.draw_line((COLS[0], y), (COLS[-1], y))
    for x in COLS:
        shape.draw_line((x, TOP), (x, TOP + len(ROWS) * ROW_H))
    shape.finish(width=0.8)
    shape.commit()
    for r, row in enumerate(ROWS):
        y = TOP + r * ROW_H
        page.insert_htmlbox(pymupdf.Rect(COLS[0] + 3, y + 4, COLS[1] - 3, y + ROW_H),
                            f'<p dir="rtl" style="text-align:right">{labels[r]}</p>', css=css, archive=archive)
        for c in (1, 2, 3):
            page.insert_htmlbox(pymupdf.Rect(COLS[c] + 5, y + 4, COLS[c + 1] - 3, y + ROW_H),
                                f"<p>{row[c]}</p>", css=css, archive=archive)
    doc.save(out)


def case_glyphs(out):
    """Every glyph placed on its own with "dx 0 Td <glyph> Tj", kerned slightly (Chrome's
    Skia print to PDF)."""
    doc, page, f = new_page()
    body = [table_rules()]
    for x, y, t in cells():
        body.append(f"BT /F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm")
        for i, ch in enumerate(t):
            if i:
                body.append(f"{f.glyph_advance(ord(t[i - 1])) * SIZE + 0.2:.4f} 0 Td")
            body.append(f"<{gid_hex(f, ch)}> Tj")
        body.append("ET")
    write(doc, page, "\n".join(body))
    doc.save(out)


def case_cff(out):
    """A font embedded as CFF outlines (JasperReports embeds 29LT Bukra so), not installed."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for x, y, t in cells():
        page.insert_text((x, 842 - y), t, fontname="F1", fontfile=str(FONTS / "DavidCLM-Medium.otf"), fontsize=SIZE)
    page.draw_rect(pymupdf.Rect(0, 0, 0, 0))
    fx = page.get_fonts(full=True)[0][0]
    for k in (fx,):
        doc.xref_set_key(k, "BaseFont", "/PFCaseCffSerif")
    doc.save(out)


def case_whiteout(out):
    """A value whited out with an opaque rectangle and printed anew over it (a certificate
    edited with iText): viewers show only the new value, LibreOffice showed both."""
    doc, page, f = new_page()
    body = [table_rules(), "BT"]
    for x, y, t in cells():
        body.append(f"/F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm <{gid_hex(f, t)}> Tj")
    x, y, _t = list(cells())[5]
    body += ["ET", f"1 1 1 rg {x - 2} {y - 3} 60 {SIZE + 4} re f 0 0 0 rg",
             f"BT /F1 {SIZE} Tf 1 0 0 1 {x} {y} Tm <{gid_hex(f, '18.2')}> Tj ET"]
    write(doc, page, "\n".join(body))
    doc.save(out)


def case_nomap(out):
    """The Arabic case with its fonts stripped of every map: no ToUnicode, no cmap, no glyph
    names, no substitutions (a certificate's subset). Viewers draw it by glyph
    number; no editor has text for it (font_rescue and glyphs.py name its letters by their shape)."""
    import io
    from fontTools.ttLib import TTFont
    tmp = out + ".tmp.pdf"
    case_arabic(tmp)
    doc = pymupdf.open(tmp)
    for n, f in enumerate(doc[0].get_fonts(full=True)):
        x = f[0]
        doc.xref_set_key(x, "ToUnicode", "null")
        doc.xref_set_key(x, "BaseFont", f"/PFCaseNoMap{n}")
        kind, desc = doc.xref_get_key(x, "DescendantFonts")
        d = int(desc.strip("[]").split()[0]) if kind == "array" else None
        fd = int(doc.xref_get_key(d, "FontDescriptor")[1].split()[0]) if d else None
        ff = doc.xref_get_key(fd, "FontFile2")[1] if fd else ""
        if d:
            doc.xref_set_key(d, "BaseFont", f"/PFCaseNoMap{n}")
            doc.xref_set_key(fd, "FontName", f"/PFCaseNoMap{n}")
        if not ff or ff == "null":
            continue
        fx = int(ff.split()[0])
        tt = TTFont(io.BytesIO(doc.xref_stream(fx)))
        for tag in ("cmap", "GSUB", "GPOS", "GDEF"):
            if tag in tt:
                del tt[tag]
        tt["post"].formatType = 3.0
        buf = io.BytesIO()
        tt.save(buf)
        doc.update_stream(fx, buf.getvalue())
    doc.save(out)
    doc.close()
    os.remove(tmp)


def case_long(out):
    """Long lines in one run each (ReportLab, PowerPoint): LibreOffice's rounded advances leave
    the line's end 3-4 pt short."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    line = "The quarterly report shows revenue grew steadily, while operating costs were held flat by AVAYA To Wave."
    for i in range(10):
        page.insert_text((40, 100 + i * 22), line, fontname="F1", fontfile=str(FONTS / "arial.ttf"), fontsize=10.5)
    doc.save(out)


def case_lo_arabic(out):
    """Arabic with Latin and digits, written by LibreOffice (as a Word file saved through it):
    a subset TrueType font numbering its glyphs 1..n, lam-alef and Allah ligatures whose
    ToUnicode names several letters (the engine dropped those, and the rebuilt
    font drew "V5.2" with other glyphs in Draw)."""
    Path(out).write_bytes((Path(__file__).resolve().parent / "samples" / "lo-arabic.pdf").read_bytes())


def case_alternates(out, text=None):
    """Arabic in Amiri, shaped with its contextual alternates (a Chrome print in Amiri,
    2026-12-20): one letter in one joining form is drawn by several glyphs (a medial beh
    before yeh, before meem...). The rebuilt font gave the form's code point to the first
    glyph only; the others kept their base letter, which the rebuilt font lacks, so Draw
    drew a third of the paper's Arabic in a fallback font (Handjet), unjoined and shifted."""
    amiri = Path(__file__).resolve().parent.parent / "fonts" / "Amiri" / "Amiri-400.ttf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    archive = pymupdf.Archive(str(amiri.parent))
    css = "@font-face {font-family: ar; src: url(Amiri-400.ttf);} * {font-family: ar; font-size: 13pt; margin:0}"
    text = text or ("بيان مساهمة المؤلف واستخدام الذكاء الاصطناعي في تحديد الثغرات والفجوات والأسئلة غير المجابة. "
            "نشأت القصة في مخيلة المؤلف ونمت فيها أشهرًا، ثم كتب قواعدها بنفسه وبيّن فيها مسار الحبكة "
            "ومنطق الشخصيات، وتنبّه إلى تمييز المشاهد بين البيت والمحل والمركز.")
    page.insert_htmlbox(pymupdf.Rect(50, 80, 545, 400), f'<p dir="rtl" style="text-align:right">{text}</p>',
                        css=css, archive=archive)
    for f in page.get_fonts(full=True):   # named as Chrome names it: Draw rebuilds it, as in the paper
        doc.xref_set_key(f[0], "BaseFont", "/AAAAAA+Amiri-Regular")
        kind, desc = doc.xref_get_key(f[0], "DescendantFonts")
        if kind == "array":
            d = int(desc.strip("[]").split()[0])
            doc.xref_set_key(d, "BaseFont", "/AAAAAA+Amiri-Regular")
            fd = int(doc.xref_get_key(d, "FontDescriptor")[1].split()[0])
            doc.xref_set_key(fd, "FontName", "/AAAAAA+Amiri-Regular")
        # Chrome's map: every glyph names its base letter, and a few glyphs name nothing (NUL)
        import io
        import unicodedata
        from fontTools.ttLib import TTFont
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines"))
        from font_rescue import font_truth
        from pdf_normalize_text import to_unicode_map
        tu = int(doc.xref_get_key(f[0], "ToUnicode")[1].split()[0])
        truth = font_truth(TTFont(io.BytesIO(doc.extract_font(f[0])[3])))
        lines = []
        for c in sorted(to_unicode_map(doc, f[0])):   # Identity-H: the code is the glyph id
            t = unicodedata.normalize("NFKC", truth.get(c, "")) or "\x00"
            lines.append(f"<{c:04x}> <{t.encode('utf-16-be').hex()}>")
        doc.update_stream(tu, ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
                               "/CMapName /Chrome def 1 begincodespacerange <0000> <ffff> endcodespacerange "
                               f"{len(lines)} beginbfchar\n" + "\n".join(lines) +
                               "\nendbfchar endcmap CMapName currentdict /CMap defineresource pop end end").encode())
    doc.save(out)


def case_chrome_marks(out):
    """Amiri placed as Chrome's Skia places it: every glyph by "dx 0 Td <g> Tj",
    and a vowel mark (shadda, damma) lifted a fraction of a point by "dx dy Td" right after its
    letter, dropped back after it. The words need the alternates the rebuilt font must draw one
    by one (lam-alef in "الأوّل", "ما", "لها"): drawn with the form's first alternate they came
    out wider or narrower and apart in Draw. The lift keeps the mark a piece of its own; drawing
    it in its word's piece instead was tried and put the mark on the neighbouring letter in Draw
    (docs/causes.md), so that is what this case guards too."""
    case_alternates(out, "جرى لها في اليوم الأوّل ما يُقال عنه، وما فعلته باللاسلكي في العيش الأول "
                         "من السادس، ويُخاطَب «يا حضرة النقيب»، ولا تُستعمل «القائد» رتبةً له ولا لقبَ خطّاب.")
    import io
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from fontTools.ttLib import TTFont
    from font_rescue import font_truth
    from pdf_normalize_text import Font, tokenize, string_bytes
    doc = pymupdf.open(out)
    fx = doc[0].get_fonts(full=True)[0][0]
    font = Font(doc, fx)
    truth = font_truth(TTFont(io.BytesIO(doc.extract_font(fx)[3])))
    mark = lambda g: bool(truth.get(g)) and all("\u064b" <= ch <= "\u0652" for ch in truth[g])
    form = next(x for x in range(1, doc.xref_length()) if doc.xref_get_key(x, "Subtype")[1] == "/Form")
    data = doc.xref_stream(form)
    lines, size, array = [], 13.0, None
    head, body, tail = data[:data.index(b"BT")], [], data[data.rindex(b"ET") + 2:]
    operands, used = [], set()
    for kind, tok in tokenize(data[data.index(b"BT"):data.rindex(b"ET") + 2]):
        if kind == "delim" and tok == b"[":
            array = []; continue
        if kind == "delim" and tok == b"]":
            operands.append(("array", array)); array = None; continue
        if array is not None:
            array.append((kind, tok)); continue
        if kind != "op":
            operands.append((kind, tok)); continue
        if tok == b"Tf":
            size = float(operands[-1][1]); body.append(b" ".join(t for _, t in operands) + b" Tf")
        elif tok == b"Tm":
            body.append(b" ".join(t for _, t in operands) + b" Tm")
        elif tok == b"TJ":
            # Chrome draws a line from its left end, glyph by glyph (ReversedChars), each mark
            # right after its letter
            pen, clusters = 0.0, []
            for k, t in operands[-1][1]:
                if k == "num":
                    pen -= float(t) / 1000 * size
                    continue
                for code in font.codes(string_bytes(t)):
                    if mark(code) and clusters:
                        clusters[-1].append((pen, code))
                    else:
                        clusters.append([(pen, code)])
                    used.add(code)
                    pen += font.width(code) / 1000 * size
            clusters.sort(key=lambda c: c[0][0])
            last, lifted = 0.0, 0.0
            for x, code in (g for c in clusters for g in c):
                rise = 0.2 if mark(code) else 0.0
                body.append(f"{x - last:.4f} {rise - lifted:.4f} Td <{code:04x}> Tj".encode())
                last, lifted = x, rise
        elif tok in (b"BT", b"ET"):
            body.append(tok)
        else:
            body.append(b" ".join(t for _, t in operands) + b" " + tok)
        operands = []
    doc.update_stream(form, head + b"\n".join(body) + b"\n" + tail)
    # Chrome's map: every glyph drawn names its base letter, or nothing (NUL)
    import unicodedata
    tu = int(doc.xref_get_key(fx, "ToUnicode")[1].split()[0])
    entries = [f"<{c:04x}> <{(unicodedata.normalize('NFKC', truth.get(c, '')) or chr(0)).encode('utf-16-be').hex()}>"
               for c in sorted(used)]
    doc.update_stream(tu, ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
                           "/CMapName /Chrome def 1 begincodespacerange <0000> <ffff> endcodespacerange "
                           f"{len(entries)} beginbfchar\n" + "\n".join(entries) +
                           "\nendbfchar endcmap CMapName currentdict /CMap defineresource pop end end").encode())
    doc.save(out + ".tmp")
    doc.close()
    os.replace(out + ".tmp", out)


CASES = {"normal": case_normal, "mirrored": case_mirrored,
         "mirrored-in-form": lambda o: case_mirrored(o, True), "kerned": case_kerned,
         "spacing": case_spacing, "scaled": case_scaled, "unembedded": case_unembedded,
         "arabic": case_arabic, "glyphs": case_glyphs, "cff": case_cff, "whiteout": case_whiteout,
         "nomap": case_nomap, "long": case_long, "lo-arabic": case_lo_arabic, "alternates": case_alternates,
         "chrome-marks": case_chrome_marks}

if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name, make in CASES.items():
        make(str(out / f"{name}.pdf"))
        print("made", name)
