"""Rewrite PDF text so editors (Documental's own, and others) place it exactly.

The comments name LibreOffice, where each cause was first measured; the app no longer uses it
and Documental's editor needs the same whole, well-mapped runs.

Viewers draw PDF text glyph by glyph, but LibreOffice's PDF import turns each run of text
into a text box laid out again with its own font metrics. Anything in the PDF that moves
glyphs apart from their natural widths is then lost and the text drifts away from its
table cell. This tool writes a copy where those runs are rebuilt in forms LibreOffice
places exactly; the page looks the same in every viewer. Causes handled (tests/ holds a
sample of each):

- mirrored text: negative font size and "-100 Tz" under a flipped page matrix
- per-glyph positioning: TJ kerning arrays (browser "print to PDF"), character and word
  spacing (Tc, Tw) and horizontal scaling (Tz): such runs are split into words, each word
  placed on its own, so no drift can build up along the line
- text inside Form XObjects (many generators draw every page from a form)
- soft hyphens: a drawn hyphen mapped to U+00AD is invisible in LibreOffice
- fonts it cannot find: an anonymous embedded font ("CIDFont+F1") or a font that is not
  embedded and not installed gets the name of the installed font with the same widths

The original file is never modified.

Usage: python -X utf8 pdf_normalize_text.py input.pdf [output.pdf] [--check] [--no-ai]
"""
import re
import sys
from pathlib import Path

import pymupdf

import font_rescue

import places

DELIM = b"()<>[]{}/%"
WS = b" \t\r\n\f\x00"
WORD_GAP = 250   # a TJ adjustment wider than this (1/1000 em) separates words
# LibreOffice lays a run out with advances rounded at its own resolution, about 0.6 to 0.8% short
# (or long) of the PDF's, so a long line drifts up to 3-4 pt by its end, whatever the font
# (measured: Arial, Calibri, Helvetica). Font size and horizontal scale only move in
# coarse steps there, so a run longer than this (points on the page) is cut at spaces into
# pieces placed exactly, each short enough that its end stays within 1 pt.
LONG_RUN = 120.0
RTL = re.compile("[֐-ࣿיִ-﷿ﹰ-﻿]")  # Hebrew, Arabic and their forms


# ---------- content stream syntax ----------

def tokenize(data):
    i, n = 0, len(data)
    while i < n:
        c = data[i]
        if c in WS:
            i += 1
        elif c == 0x25:  # % comment
            while i < n and data[i] not in b"\r\n":
                i += 1
        elif c == 0x28:  # literal string
            j, depth = i + 1, 1
            while j < n and depth:
                if data[j] == 0x5C:
                    j += 2
                    continue
                if data[j] == 0x28:
                    depth += 1
                elif data[j] == 0x29:
                    depth -= 1
                j += 1
            yield ("str", data[i:j]); i = j
        elif data[i:i + 2] == b"<<" or data[i:i + 2] == b">>":
            yield ("delim", data[i:i + 2]); i += 2
        elif c == 0x3C:  # hex string
            j = data.index(b">", i) + 1
            yield ("str", data[i:j]); i = j
        elif c in b"[]{}":
            yield ("delim", data[i:i + 1]); i += 1
        else:
            j = i + 1 if c == 0x2F else i
            while j < n and data[j] not in WS and data[j] not in DELIM:
                j += 1
            tok = data[i:j]
            if c == 0x2F:
                yield ("name", tok)
            elif re.fullmatch(rb"[+-]?(\d+\.?\d*|\.\d+)", tok):
                yield ("num", tok)
            else:
                yield ("op", tok)
                if tok == b"ID":  # inline image data: copy raw up to EI
                    k = data.index(b"EI", j + 1)
                    while not (data[k - 1] in WS and (k + 2 >= n or data[k + 2] in WS)):
                        k = data.index(b"EI", k + 2)
                    yield ("raw", data[j:k])
                    j = k
            i = j


def string_bytes(tok):
    """Raw bytes of a PDF string token, hex or literal."""
    if tok.startswith(b"<"):
        h = re.sub(rb"\s", b"", tok[1:-1])
        return bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
    body, out, i = tok[1:-1], bytearray(), 0
    esc = {b"n": 10, b"r": 13, b"t": 9, b"b": 8, b"f": 12}
    while i < len(body):
        ch = body[i:i + 1]
        if ch == b"\\" and i + 1 < len(body):
            nxt = body[i + 1:i + 2]
            if nxt in esc:
                out.append(esc[nxt]); i += 2
            elif nxt.isdigit():
                m = re.match(rb"[0-7]{1,3}", body[i + 1:])
                out.append(int(m.group(0), 8) & 255); i += 1 + len(m.group(0))
            elif nxt in b"\r\n":
                i += 2
            else:
                out += nxt; i += 2
        else:
            out += ch; i += 1
    return bytes(out)


def mul(a, b):
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def inv(m):
    a, b, c, d, e, f = m
    det = a * d - b * c
    return [d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det]


def fmt(x):
    s = f"{x:.5f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def mat(m):
    return " ".join(fmt(v) for v in m).encode()


# ---------- fonts ----------

def obj_ref(doc, xref, key):
    """(kind, value) of a key, following one level of indirection for dictionaries."""
    kind, val = doc.xref_get_key(xref, key)
    if kind == "xref":
        return "xref", int(val.split()[0])
    return kind, val


def resource_map(doc, owner, category):
    """Name -> xref for one resource category (Font, XObject) of a page or form."""
    kind, val = doc.xref_get_key(owner, "Resources")
    if kind == "null":
        return {}
    if kind == "xref":
        owner = int(val.split()[0])
        kind, val = doc.xref_get_key(owner, category)
    else:
        kind, val = doc.xref_get_key(owner, f"Resources/{category}")
    if kind == "xref":
        val = doc.xref_object(int(val.split()[0]), compressed=True)
    return {m.group(1): int(m.group(2)) for m in re.finditer(r"/([^\s/<>\[\]()]+)\s+(\d+)\s+0\s+R", val or "")}


def descendant_xref(doc, font_xref):
    """xref of a Type0 font's CIDFont; an inline CIDFont dict is moved into its own object."""
    kind, val = doc.xref_get_key(font_xref, "DescendantFonts")
    if kind == "xref":  # array stored as its own object
        val = doc.xref_object(int(val.split()[0]), compressed=True)
    m = re.fullmatch(r"\[\s*(\d+) 0 R\s*\]", (val or "").strip())
    if m:
        return int(m.group(1))
    if kind == "array" and val.strip().startswith("[<<"):
        new = doc.get_new_xref()
        doc.update_object(new, val.strip()[1:-1])
        doc.xref_set_key(font_xref, "DescendantFonts", f"[{new} 0 R]")
        return new
    return None


def to_unicode_map(doc, font_xref):
    """code -> unicode text from the font's ToUnicode CMap (bfchar and bfrange)."""
    k = doc.xref_get_key(font_xref, "ToUnicode")
    if k[0] != "xref":
        return {}
    cmap = doc.xref_stream(int(k[1].split()[0])).decode("latin1")
    res = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", cmap, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            # a ligature names several letters (lam-alef, the word Allah, fi): they were dropped
            #, so the copy lost their text and LibreOffice drew nothing there
            if len(dst) % 4 == 0 and dst:
                text = bytes.fromhex(dst).decode("utf-16-be", "replace")
                if text and "�" not in text:
                    res[int(src, 16)] = text
    for block in re.findall(r"beginbfrange(.*?)endbfrange", cmap, re.S):
        for a, b, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            if len(dst) == 4:
                for i, c in enumerate(range(int(a, 16), int(b, 16) + 1)):
                    res[c] = chr(int(dst, 16) + i)
    return res


BASE14 = {"helvetica": "helv", "arial": "helv", "times": "tiro", "courier": "cour", "symbol": "symb",
          "zapfdingbats": "zadb"}


class Font:
    """What the rewriter needs of one font: code length, widths and which codes are spaces."""

    def __init__(self, doc, xref):
        self.xref = xref
        self.subtype = doc.xref_get_key(xref, "Subtype")[1].lstrip("/")
        self.base = doc.xref_get_key(xref, "BaseFont")[1].lstrip("/")
        self.uni = to_unicode_map(doc, xref)
        self.two = self.subtype == "Type0"
        self.lo_missing = not installed(self.base)  # LibreOffice will substitute it
        self.widths, self.dw, self.first = {}, 1000.0, 0
        if self.two:
            d = descendant_xref(doc, xref)
            if d:
                if doc.xref_get_key(d, "DW")[0] == "int":
                    self.dw = float(doc.xref_get_key(d, "DW")[1])
                kind, text = doc.xref_get_key(d, "W")
                if kind == "xref":
                    text = doc.xref_object(int(text.split()[0]))
                toks = re.findall(r"\[|\]|[-\d.]+", text or "")[1:-1]
                i = 0
                while i < len(toks):
                    start = int(float(toks[i]))
                    if toks[i + 1] == "[":
                        j = i + 2
                        while toks[j] != "]":
                            self.widths[start] = float(toks[j]); start += 1; j += 1
                        i = j + 1
                    else:
                        end, wv = int(float(toks[i + 1])), float(toks[i + 2])
                        for c in range(start, end + 1):
                            self.widths[c] = wv
                        i += 3
        else:
            kind, text = doc.xref_get_key(xref, "Widths")
            if kind == "xref":
                text = doc.xref_object(int(text.split()[0]))
            vals = [float(v) for v in re.findall(r"[-\d.]+", text or "")]
            first = doc.xref_get_key(xref, "FirstChar")
            self.first = int(first[1]) if first[0] == "int" else 0
            self.widths = {self.first + i: w for i, w in enumerate(vals)}
            self.dw = 0.0
            if not self.uni:  # no ToUnicode: a simple font's text is its encoding (WinAnsi)
                self.uni = {c: bytes([c]).decode("cp1252") for c in range(32, 256)
                            if c not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)}
            if not vals:  # standard 14 fonts carry no widths: take them from the built-in font
                key = next((v for k, v in BASE14.items() if k in self.base.lower()), "helv")
                f = pymupdf.Font(key)
                self.widths = {c: f.glyph_advance(ord(bytes([c]).decode("cp1252", "replace"))) * 1000
                               for c in range(32, 256)}

    def codes(self, raw):
        if self.two:
            return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw) - 1, 2)]
        return list(raw)

    def width(self, code):
        return self.widths.get(code, self.dw)

    def is_rtl(self, code):
        u = self.uni.get(code)
        return bool(u) and any(RTL.match(ch) for ch in u)

    def is_space(self, code):
        u = self.uni.get(code)
        if u is not None:
            return u in (" ", "\xa0")
        return not self.two and code == 32

    def encode(self, codes):
        return b"<" + b"".join(f"{c:04x}".encode() if self.two else f"{c:02x}".encode() for c in codes) + b">"


# ---------- the rewriter ----------

class Rewriter:
    """Rewrites the text of one content stream (a page or a form).

    If the stream uses any feature LibreOffice does not reproduce, every text object in it
    is dissolved: each run becomes self-contained 'q <inverse CTM> cm BT ... Tm ... ET Q'
    pieces with a positive, unmirrored font, one piece per word when the run's glyph
    spacing is not natural. Other drawing is copied as it is."""

    def __init__(self, doc, fonts, collect=None, hidden=()):
        self.doc = doc
        self.fonts = fonts          # resource name -> Font
        self.changed = False
        self.forms = []             # names of XObjects drawn by this stream
        self.pieces = 0
        # collect mode: nothing is rewritten; every text run is appended to this list as
        # (font, size, [(code, x on the page)]) for font_rescue
        self.collect = collect
        # boxes (PDF space) of text a later opaque fill covers: viewers do not show it, but
        # LibreOffice lays text over shapes and shows it, so it is left out of the copy
        self.hidden = list(hidden)

    def merge_glyph_runs(self, data):
        """Text placed glyph by glyph with "dx 0 Td <glyphs> Tj" (Chrome's Skia)
        becomes one TJ array whose adjustments put every glyph where it was. LibreOffice
        joins such Tj's into one box and lays it out with its own widths, so letters drift
        along the line; as a kerned TJ the run is split into words by run(), each placed
        exactly. The line matrix the merged Td's left behind is carried into the next Td,
        and nothing is merged when a later operator depends on the text position."""
        ops, operands, array = [], [], None
        for kind, tok in tokenize(data):
            if kind == "raw":
                ops.append(("raw", tok)); continue
            if kind == "delim" and tok == b"[":
                array = []; continue
            if kind == "delim" and tok == b"]" and array is not None:
                operands.append(("array", array)); array = None; continue
            if array is not None:
                array.append((kind, tok)); continue
            if kind != "op":
                operands.append((kind, tok)); continue
            ops.append((tok, operands)); operands = []
        if operands:
            return data
        # an operator's numbers are read once (reading them again at every step
        # was half of a 30-page Chrome paper's two minutes)
        nv = [[float(t) for k, t in o if k == "num"] if tok != "raw" else [] for tok, o in ops]
        nums = lambda o: [float(t) for k, t in o if k == "num"]
        font, fs, tc, tw, th = None, 0.0, 0.0, 0.0, 1.0
        out, i, merged = [], 0, 0
        while i < len(ops):
            tok, o = ops[i]
            if tok == b"Tf" and o:
                font = self.fonts.get(o[0][1][1:].decode("latin1")); fs = (nv[i] or [fs])[-1]
            elif tok in (b"Tc", b"Tw", b"Tz") and nv[i]:
                tc, tw, th = (nv[i][-1] if tok == b"Tc" else tc, nv[i][-1] if tok == b"Tw" else tw,
                              nv[i][-1] / 100 if tok == b"Tz" else th)
            # a run: Td Tj, then (dx 0 Td, Tj) at least twice more
            j, pairs = i, []
            while (font is not None and fs and j + 1 < len(ops) and ops[j][0] == b"Td" and len(nv[j]) == 2
                   and ops[j + 1][0] == b"Tj" and any(k == "str" for k, _ in ops[j + 1][1])
                   and (not pairs or nv[j][1] == 0)):
                pairs.append((nv[j], [t for k, t in ops[j + 1][1] if k == "str"][-1]))
                j += 2
            nxt = ops[j][0] if j < len(ops) else b"ET"
            if len(pairs) >= 3 and nxt in (b"Td", b"TD", b"Tm", b"ET", b"T*", b"BT"):
                elems, offset = [pairs[0][1]], 0.0
                for (dx_prev, s_prev), (dxy, s) in zip(pairs, pairs[1:]):
                    adv = sum((font.width(c) / 1000.0 * fs + tc + (tw if (not font.two and c == 32) else 0))
                              * th for c in font.codes(string_bytes(s_prev)))
                    adj = -(dxy[0] - adv) * 1000.0 / (fs * th)   # Td is unscaled, TJ scaled by Tz
                    elems += [fmt(adj).encode(), s]
                    offset += dxy[0]
                out.append(fmt(pairs[0][0][0]).encode() + b" " + fmt(pairs[0][0][1]).encode() + b" Td\n")
                out.append(b"[" + b" ".join(elems) + b"] TJ\n")
                if nxt in (b"Td", b"TD"):
                    v = nv[j]
                    ops[j] = (nxt, [("num", fmt(v[0] + offset).encode()), ("num", fmt(v[1]).encode())])
                    nv[j] = nums(ops[j][1])
                elif nxt == b"T*" and offset:
                    out.append(fmt(offset).encode() + b" 0 Td\n")
                merged += 1
                i = j
                continue
            if tok == "raw":
                out.append(o); i += 1; continue
            for k, t in o:
                out.append((b"[" + b" ".join(x for _, x in t) + b"] ") if k == "array" else t + b" ")
            out.append(tok + b"\n")
            i += 1
        return b"".join(out) if merged else data

    @staticmethod
    def needs_rewrite(data):
        if re.search(rb"-[\d.]+\s+T[fz]\b", data):                 # mirrored
            return True
        if re.search(rb"\[[^\]]*?[>)]\s*-?[\d.]+\s*[<(][^\]]*\]\s*TJ", data):  # kerning arrays
            return True
        for v in re.findall(rb"([-\d.]+)\s+Tz\b", data):
            if abs(float(v) - 100) > 0.01:
                return True
        for v in re.findall(rb"([-\d.]+)\s+T[cw]\b", data):
            if abs(float(v)) > 1e-4:
                return True
        return False

    def risky_text(self, data):
        """Does the stream show right-to-left text, or text in a font LibreOffice does not
        have (it substitutes another with other widths, so long runs drift)?"""
        font, last_name = None, None
        for kind, tok in tokenize(data):
            if kind == "name":
                last_name = tok
            elif kind == "op" and tok == b"Tf" and last_name:
                font = self.fonts.get(last_name[1:].decode("latin1"))
            elif kind == "str" and font is not None:
                if font.lo_missing:
                    return True
                if font.uni and any(font.is_rtl(c) for c in font.codes(string_bytes(tok))):
                    return True
        return False

    def long_text(self, data):
        """Does the stream show a run (text between two positioning operators) wider than
        LONG_RUN at its font size? Matrices are not followed: a rough guess is enough to
        decide that the stream is rewritten, and show() measures exactly."""
        font, size, last_name, last_num, width = None, 0.0, None, 0.0, 0.0
        for kind, tok in tokenize(data):
            if kind == "name":
                last_name = tok
            elif kind == "num":
                last_num = float(tok)
            elif kind == "op" and tok == b"Tf" and last_name:
                font, size = self.fonts.get(last_name[1:].decode("latin1")), abs(last_num)
            elif kind == "op" and tok in (b"Td", b"TD", b"Tm", b"T*", b"BT", b"ET", b"'", b'"'):
                width = 0.0
            elif kind == "str" and font is not None:
                width += sum(font.width(c) for c in font.codes(string_bytes(tok))) / 1000.0 * size
                if width > LONG_RUN * 1.25:
                    return True
        return False

    def run(self, data):
        collecting = self.collect is not None
        try:
            data = self.merge_glyph_runs(data)
        except Exception:
            pass   # an odd stream is rewritten as it is
        rewrite = collecting or bool(self.hidden) or self.needs_rewrite(data) or self.risky_text(data)             or self.long_text(data)
        out = []
        ctm = [1, 0, 0, 1, 0, 0]
        stack = []
        gs = {"Tz": 100.0, "Tc": 0.0, "Tw": 0.0, "TL": 0.0, "Ts": 0.0, "font": None, "fs": 0.0}
        gstack = []
        operands = []
        in_bt = False
        tm = lm = [1, 0, 0, 1, 0, 0]

        def emit_piece(start, items, font, squeeze=False):
            """items: ('c', code) glyphs and ('n', adjustment) kept between them."""
            fs, th = gs["fs"], gs["Tz"] / 100.0
            ptm = mul([1, 0, 0, 1, start, 0], tm)
            trm = mul(mul([fs * th, 0, 0, fs, 0, gs["Ts"]], ptm), ctm)
            # LibreOffice merges neighbouring runs of the same font size on one line into one
            # text box and lays the box out again itself, losing each run's exact position.
            # Alternate sizes differ by 0.2%, which no one can see, and keeps them apart.
            self.pieces += 1
            jitter = 1.002 if self.pieces % 2 else 1.0
            trm = [v * jitter for v in trm[:4]] + trm[4:]
            size = (trm[2] ** 2 + trm[3] ** 2) ** 0.5
            hscale = (trm[0] ** 2 + trm[1] ** 2) ** 0.5 / size * 100
            # horizontal scaling goes into the text matrix, not Tz: LibreOffice ignores Tz but
            # honours a squeezed matrix (the drawing is the same either way)
            unit = [trm[0] / size, trm[1] / size, trm[2] / size, trm[3] / size, trm[4], trm[5]]
            # a piece of a long line cut by LONG_RUN that is 0.2% larger is squeezed back along the
            # line, so viewers draw its letters where they were (LibreOffice ignores a squeeze
            # under 1%). Only those: the editor takes a squeezed piece for another style, and the
            # words of an Arabic row then fell apart into paragraphs (Word file)
            if squeeze:
                unit[0], unit[1] = unit[0] / jitter, unit[1] / jitter
            hscale = 100.0
            # glyph advances are fs*Tz in the old form and size*hscale in the new one, so
            # character spacing rescales by size/fs
            # adjustments are in 1/1000 of the font size along the run, which is the same
            # product of size and scaling before and after, so they are copied as they are
            # LibreOffice ignores both Tc and TJ adjustments inside a run; a letter-spaced run
            # is therefore split glyph by glyph in show(), and Tc is kept for other viewers
            tc_new = gs["Tc"] * size / fs if fs else 0.0
            arr, codes = [], []
            for kind, v in items:
                if kind == "c":
                    codes.append(v)
                    continue
                if codes:
                    arr.append(font.encode(codes)); codes = []
                arr.append(fmt(v).encode())
            if codes:
                arr.append(font.encode(codes))
            run_w = sum(font.width(v) / 1000.0 * size * hscale / 100 if k == "c" else -v / 1000.0 * size
                        for k, v in items)
            xa, xb = sorted((trm[4], trm[4] + run_w * unit[0]))
            hide = any(r[0] - 1 <= xa and xb <= r[2] + 1 and r[1] - 0.4 * size <= trm[5] <= r[3] + 1
                       for r in self.hidden)
            if hide:   # LibreOffice shows even invisible (3 Tr) text, so it is left out
                return
            out.append(b"q " + mat(inv(ctm)) + b" cm BT " + gs["font"] + b" " + fmt(size).encode()
                       + b" Tf " + fmt(hscale).encode() + b" Tz " + fmt(tc_new).encode()
                       + b" Tc 0 Tw " + mat(unit) + b" Tm [" + b" ".join(arr) + b"] TJ ET Q\n")

        def show(elements):
            """elements: list of ('str', bytes) and ('num', float) from Tj/TJ/'/\"."""
            nonlocal tm
            font = self.fonts.get(gs["font"][1:].decode("latin1"))
            fs, th = gs["fs"], gs["Tz"] / 100.0
            if font is None or fs == 0:
                return False
            # A run is kept whole when nothing in it spaces glyphs unnaturally. Right-to-left
            # text is always split into words, spaces left out: LibreOffice moves a space to
            # the other side of an Arabic word (shifting it by one space) and reverses Latin
            # words that share a text box with Arabic. Shaped text that is placed glyph by
            # glyph moves backwards (positive adjustments); there only spaces split words.
            if self.collect is not None:  # collect mode: record where each glyph lands
                pen, glyphs = 0.0, []
                for kind, val in elements:
                    if kind == "num":
                        pen -= val / 1000.0 * fs * th
                        continue
                    for code in font.codes(val):
                        glyphs.append((code, mul(mul([1, 0, 0, 1, pen, 0], tm), ctm)[4]))
                        pen += (font.width(code) / 1000.0 * fs + gs["Tc"]
                                + (gs["Tw"] if (not font.two and code == 32) else 0)) * th
                size = abs(mul(mul([fs, 0, 0, fs, 0, 0], tm), ctm)[3]) or abs(fs)
                self.collect.append((font, size, glyphs))
                tm = mul([1, 0, 0, 1, pen, 0], tm)
                return False
            rtl = any(k == "str" and any(font.is_rtl(c) for c in font.codes(v)) for k, v in elements)
            backwards = any(k == "num" and v > 100 for k, v in elements)
            natural = not rtl and not font.lo_missing and gs["Tc"] == 0 and gs["Tw"] == 0 \
                and gs["Tz"] == 100 and all(k == "str" for k, _ in elements)
            # visible letter spacing: every glyph is placed on its own (see emit_piece)
            per_glyph = abs(gs["Tc"]) > 0.02 * abs(fs)
            # a natural run is cut at the first space after LONG_RUN points on the page
            page_scale = (lambda m: (m[0] ** 2 + m[1] ** 2) ** 0.5)(mul(tm, ctm)) or 1.0
            long_cut = LONG_RUN / page_scale
            pen, start, piece = 0.0, 0.0, []
            pieces = []
            piece_kind = ""
            for kind, val in elements:
                if kind == "num":
                    if piece and -val > WORD_GAP and not natural and not backwards:
                        pieces.append((start, piece)); piece = []   # a gap between words
                    elif piece:
                        piece.append(("n", val))                       # kerning inside a word
                    pen -= val / 1000.0 * fs * th
                    continue
                for code in font.codes(val):
                    space = font.is_space(code)
                    adv = (font.width(code) / 1000.0 * fs + gs["Tc"]
                           + (gs["Tw"] if (not font.two and code == 32) else 0)) * th
                    if space and rtl:
                        if piece:
                            pieces.append((start, piece)); piece = []
                        pen += adv
                        continue
                    # in a right-to-left run, Latin letters or digits drawn in one piece with
                    # Arabic ("الطباعة17", Word) become a piece of their own, so an editor
                    # reads the number with the date or figure it belongs to
                    kind_now = "r" if font.is_rtl(code) else "l" if (font.uni.get(code) or "").isascii()                         and (font.uni.get(code) or "").isalnum() else ""
                    if not piece:
                        piece_kind = ""
                    if rtl and piece and kind_now and piece_kind and kind_now != piece_kind:
                        pieces.append((start, piece)); piece = []
                    if kind_now:
                        piece_kind = kind_now
                    if not piece:
                        start = pen
                    piece.append(("c", code))
                    if (space and not natural) or per_glyph or (space and natural and pen + adv - start >= long_cut):
                        # the space ends its word's piece, so text copied or merged keeps it
                        pieces.append((start, piece)); piece = []
                    pen += adv
            if piece:
                pieces.append((start, piece))
            for s, items in pieces:
                while items and items[-1][0] == "n":  # a trailing adjustment moves nothing drawn
                    items.pop()
                if any(k == "c" for k, _ in items):
                    emit_piece(s, items, font, squeeze=natural and len(pieces) > 1)
            tm = mul([1, 0, 0, 1, pen, 0], tm)
            return True

        array = None
        for kind, tok in tokenize(data):
            if kind == "raw":
                out.append(tok); continue
            if kind == "delim" and tok == b"[":
                array = []; continue
            if kind == "delim" and tok == b"]" and array is not None:
                operands.append(("array", array)); array = None; continue
            if array is not None:
                array.append((kind, tok)); continue
            if kind != "op":
                operands.append((kind, tok)); continue
            vals = [float(t) for k, t in operands if k == "num"]
            text_op = in_bt and tok in (b"Tj", b"TJ", b"'", b'"')
            if tok == b"q":
                stack.append(ctm[:]); gstack.append(dict(gs))
            elif tok == b"Q":
                ctm = stack.pop() if stack else [1, 0, 0, 1, 0, 0]
                gs = gstack.pop() if gstack else gs
            elif tok == b"cm" and len(vals) == 6:
                ctm = mul(vals, ctm)
            elif tok == b"BT":
                in_bt = True; tm = [1, 0, 0, 1, 0, 0]; lm = tm[:]
            elif tok == b"ET":
                in_bt = False
            elif tok == b"Tf" and operands:
                gs["font"] = operands[0][1]; gs["fs"] = vals[-1] if vals else gs["fs"]
            elif tok in (b"Tz", b"Tc", b"Tw", b"TL", b"Ts") and vals:
                gs[tok.decode()] = vals[-1]
            elif tok in (b"Td", b"TD") and len(vals) == 2:
                lm = mul([1, 0, 0, 1, vals[0], vals[1]], lm); tm = lm[:]
                if tok == b"TD":
                    gs["TL"] = -vals[1]
            elif tok == b"Tm" and len(vals) == 6:
                lm = vals[:]; tm = lm[:]
            elif tok == b"T*" or tok in (b"'", b'"'):
                if tok == b'"' and len(vals) >= 2:
                    gs["Tw"], gs["Tc"] = vals[0], vals[1]
                lm = mul([1, 0, 0, 1, 0, -gs["TL"]], lm); tm = lm[:]
            elif tok == b"Do" and operands and operands[0][0] == "name":
                self.forms.append(operands[0][1][1:].decode("latin1"))

            if rewrite and tok in (b"BT", b"ET", b"Td", b"TD", b"Tm", b"T*"):
                operands = []
                continue
            if rewrite and text_op and gs["font"] is not None:
                if tok == b"TJ" and operands and operands[-1][0] == "array":
                    elements = [("str", string_bytes(t)) if k == "str" else ("num", float(t))
                                for k, t in operands[-1][1] if k in ("str", "num")]
                else:
                    strs = [t for k, t in operands if k == "str"]
                    elements = [("str", string_bytes(strs[-1]))] if strs else []
                if show(elements):
                    self.changed = True
                    operands = []
                    continue
            for k, t in operands:
                if k == "array":
                    out.append(b"[" + b" ".join(x for _, x in t) + b"] ")
                else:
                    out.append(t + b" ")
            out.append(tok + b"\n")
            operands = []
        return b"".join(out)


# ---------- font names and soft hyphens ----------

_system_fonts = None


def font_files():
    """The files system_fonts reads, in its order: the system's fonts, then the open families of the app's
    library papers are printed in."""
    return sorted(f for d in places.font_folders() for f in d.glob("*.tt[fc]")) + font_rescue.print_faces()


def font_of(path):
    """(postscript-style name without spaces, pymupdf.Font) of one of those files; None when it is no text face."""
    try:
        # read whole first: MuPDF asks the disk for a face in small pieces, and on a computer that has not opened
        # them since it started the installed fonts took a minute (measured; two or three seconds this way)
        Path(path).read_bytes()
        f = pymupdf.Font(fontfile=str(path))
    except Exception:
        return None
    return (f.name.replace(" ", ""), f) if f.has_glyph(ord("a")) else None


def system_fonts():
    """(postscript-style name without spaces, pymupdf.Font) for installed TrueType fonts. Built once, whole:
    the app builds it at its start, before a first file asks (suite.warm)."""
    global _system_fonts
    if _system_fonts is None:
        _system_fonts = [f for f in map(font_of, font_files()) if f]
    return _system_fonts


def installed_font(base):
    """The installed font LibreOffice will pick for this PDF font name, or None."""
    name = re.sub(r"^[A-Z]{6}\+", "", base)
    family = re.sub(r"(ps)?mt$|ps$", "", re.split(r"[,\-]", name)[0].lower().replace(" ", "").replace("#20", ""))
    family = {"helvetica": "arial", "times": "timesnewroman", "courier": "couriernew"}.get(family, family)
    for n, f in system_fonts():
        if n.lower().startswith(family):
            return f
    return None


def installed(base):
    """Is a font of this family installed (so LibreOffice finds it by name)?"""
    return installed_font(base) is not None


def best_match(font):
    """Installed font whose widths match this font's, as (mean error per glyph, name)."""
    sample = []
    for code, w in font.widths.items():
        ch = font.uni.get(code)
        if ch is None and not font.two:
            ch = bytes([code]).decode("cp1252", "replace") if code < 256 else None
        if ch and len(ch) == 1 and ch.isprintable() and ch != " " and w > 0:
            sample.append((ch, w))
    if len(sample) < 5:
        return None
    best = None
    for name, f in system_fonts():
        if not all(f.has_glyph(ord(ch)) for ch, _ in sample):
            continue
        err = sum(abs(f.glyph_advance(ord(ch)) * 1000 - w) for ch, w in sample) / len(sample)
        err += 0.5 if name.startswith("Liberation") else 0  # prefer the original Windows font
        if best is None or err < best[0]:
            best = (err, name)
    return best


def rename_font(doc, xref, font, new):
    doc.xref_set_key(xref, "BaseFont", "/" + new)
    holder = descendant_xref(doc, xref) if font.two else xref
    if holder and holder != xref:
        doc.xref_set_key(holder, "BaseFont", "/" + new)
    kind, val = doc.xref_get_key(holder, "FontDescriptor") if holder else ("null", "")
    if kind == "xref":
        doc.xref_set_key(int(val.split()[0]), "FontName", "/" + new)


def fix_font_names(doc, fonts):
    """Anonymous embedded fonts, and fonts neither embedded nor installed, get the name of
    the installed font with the same widths. Embedded glyphs still draw the page."""
    notes = []
    for xref, font in fonts.items():
        stem = re.sub(r"^[A-Z]{6}\+", "", font.base).split("+")[-1]
        anonymous = re.fullmatch(r"F\d+|Font\d*|T\d+_\d+|C\d+_\d+|TT\d+|", stem) is not None
        if not (anonymous or font.lo_missing):
            continue
        match = best_match(font)
        # a font LibreOffice lacks is substituted anyway: the nearest installed one is best
        limit = 5 if anonymous else 40
        if match and match[0] < limit:
            rename_font(doc, xref, font, match[1])
            notes.append(f"font {font.base} -> {match[1]} (width error {match[0]:.1f})")
    return notes


def fix_soft_hyphens(doc, fonts):
    """A drawn hyphen mapped to U+00AD (soft hyphen) is invisible in LibreOffice."""
    fixed = 0
    for xref in fonts:
        k = doc.xref_get_key(xref, "ToUnicode")
        if k[0] != "xref":
            continue
        tu = int(k[1].split()[0])
        cmap = doc.xref_stream(tu)
        # only the unicode side of a "<code> <unicode>" pair; the code side may be 00AD too
        pair = re.compile(rb"^([ \t]*<[0-9A-Fa-f]+>[ \t]*)<00[aA][dD]>", re.M)  # one pair per line
        new = re.sub(rb"(beginbfchar.*?endbfchar)", lambda m: pair.sub(rb"\1<002D>", m.group(1)), cmap, flags=re.S)
        if new != cmap:
            doc.update_stream(tu, new)
            fixed += 1
    return fixed


# ---------- driver ----------

def hidden_text(page):
    """Boxes (PDF space) of the text a later opaque rectangle covers whole: a number
    whited out and printed anew over it (a certificate edited with iText)."""
    try:
        fills = [(d["seqno"], d["rect"]) for d in page.get_drawings()
                 if d.get("fill") is not None and (d.get("fill_opacity") or 1) >= 1 and d.get("type") == "f"
                 and d.get("items") and all(it[0] == "re" for it in d["items"])]
        if not fills:
            return []
        back = ~page.transformation_matrix
        out = []
        for t in page.get_texttrace():
            if t.get("opacity", 1) < 1 or t.get("type") == 3:
                continue
            box = pymupdf.Rect(t["bbox"])
            if any(seq > t["seqno"] and (r + (-1, -1, 1, 1)).contains(box) for seq, r in fills):
                q = box * back
                out.append((q.x0, min(q.y0, q.y1), q.x1, max(q.y0, q.y1)))
        return out
    except Exception:
        return []

LINE_CLIP = re.compile(rb"(-?[\d.]+) (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) re\s+W\*?\s+n")


def drop_line_clips(doc):
    """LibreOffice clips each line of text to a band as wide as the page and as high as the
    line. the editor joins such lines into one paragraph and writes the edited paragraph inside
    the band of one of them, so every other row was cut away and the paragraph vanished
   . The text lies inside its band, so the band is dropped and the page looks the
    same; other clips (pictures, table cells, page-sized ones) stay."""
    dropped = 0
    for page in doc:
        width = page.rect.width
        for x in page.get_contents():
            data = doc.xref_stream(x)

            def keep(m):
                nonlocal dropped
                w, h = abs(float(m.group(3))), abs(float(m.group(4)))
                if w >= 0.95 * width and h < 60:
                    dropped += 1
                    return m.group(1) + b" " + m.group(2) + b" " + m.group(3) + b" " + m.group(4) + b" re n"
                return m.group(0)
            new = LINE_CLIP.sub(keep, data)
            if new != data:
                doc.update_stream(x, new)
    return dropped


def process(doc):
    notes = []
    all_fonts = {}
    done_forms = set()

    def fonts_of(owner, fallback):
        m = dict(fallback)
        for name, x in resource_map(doc, owner, "Font").items():
            if x not in all_fonts:
                try:
                    all_fonts[x] = Font(doc, x)
                except Exception:
                    continue
            m[name] = all_fonts[x]
        return m

    def handle(owner, data, fonts, is_page, forms_seen, collect=None):
        rw = Rewriter(doc, fonts, collect, hidden_text(doc[owner]) if is_page and collect is None else ())
        new = rw.run(data)
        if rw.changed and collect is None:
            if is_page:
                doc.update_stream(doc[owner].get_contents()[0], new)
            else:
                doc.update_stream(owner, new)
        xobjs = resource_map(doc, doc[owner].xref if is_page else owner, "XObject")
        for name in rw.forms:
            x = xobjs.get(name)
            if not x or x in forms_seen or doc.xref_get_key(x, "Subtype")[1] != "/Form":
                continue
            forms_seen.add(x)  # rewritten in its own space, so every use of it is right
            handle(x, doc.xref_stream(x), fonts_of(x, fonts), False, forms_seen, collect)
        return rw.changed

    for page in doc:
        page.clean_contents(sanitize=False)  # one content stream per page
    import open_forms
    opened = open_forms.open_text_forms(doc)
    if opened:
        notes.append(f"{opened} form(s) holding text opened into the page")

    # pass 1: where every glyph of every font lands (fonts are told apart by object, not by
    # name: one file can hold several fonts of the same name)
    runs = []
    seen = set()
    for page in doc:
        if page.get_contents():
            handle(page.number, doc.xref_stream(page.get_contents()[0]), fonts_of(page.xref, {}), True, seen, runs)
    # fonts LibreOffice lacks, or whose character map is broken, are rebuilt and installed
    # under their own name first: the rewriter then sees their true text
    notes += font_rescue.rescue(doc, all_fonts, runs, rename_font)
    notes += font_rescue.ligature_forms(doc, all_fonts, runs)

    # pass 2: rewrite
    for page in doc:
        if not page.get_contents():
            continue
        fonts = fonts_of(page.xref, {})
        if handle(page.number, doc.xref_stream(page.get_contents()[0]), fonts, True, done_forms):
            notes.append(f"page {page.number + 1}: text rebuilt")
    lc = drop_line_clips(doc)
    if lc:
        notes.append(f"{lc} line clip(s) dropped (edited rows would be cut at them)")
    notes += fix_font_names(doc, all_fonts)
    sh = fix_soft_hyphens(doc, all_fonts)
    if sh:
        notes.append(f"soft hyphens made visible in {sh} font(s)")
    # LibreOffice shows the whole MediaBox; viewers show only the CropBox. Cutting the
    # MediaBox to the CropBox makes both show the same page (nothing outside it is seen)
    cropped = 0
    for page in doc:
        kind, crop = doc.xref_get_key(page.xref, "CropBox")
        if kind == "array" and crop != doc.xref_get_key(page.xref, "MediaBox")[1]:
            doc.xref_set_key(page.xref, "MediaBox", crop)
            cropped += 1
    if cropped:
        notes.append(f"{cropped} page(s) cut to what viewers show")
    return notes


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    args = [a for a in sys.argv[1:] if not a.startswith("--")]  # flags such as --no-open are for other tools
    src = Path(args[0])
    doc = pymupdf.open(src)
    import scan_to_text
    if len(args) == 1 and scan_to_text.scanned_pages(doc):
        # scanned pages: their text is only a picture, so the copy is read with OCR instead
        doc.close()
        dst = src.with_name(src.stem + " - text.pdf")
        if dst.resolve() == src.resolve():
            sys.exit("Output must differ from input.")
        for note in scan_to_text.convert(src, dst):
            print(note)
        print(f"-> {dst}")
        return
    dst = Path(args[1]) if len(args) > 1 else src.with_name(src.stem + " - editable.pdf")
    if dst.resolve() == src.resolve():
        sys.exit("Output must differ from input.")
    for note in process(doc):
        print(note)
    doc.save(dst, garbage=3, deflate=True)
    doc.close()
    # open fonts loaded whole, and look-alikes for the rest, so typing keeps the typeface. Never breaks the copy.
    import editor_fonts
    for note in editor_fonts.prepare(dst):
        print(note)
    # back to the size of the original: only the letters used of whole fonts
    import pdf_shrink
    try:
        small = pdf_shrink.shrink_file(dst, tight=True)
        if small:
            print(f"size: {small[0] // 1024} KB -> {small[1] // 1024} KB")
    except Exception as e:
        print(f"size left as it is: {type(e).__name__}")
    print(f"-> {dst}")


if __name__ == "__main__":
    main()
