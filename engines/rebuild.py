"""Rebuilds a photo or a scan of a paper as a new PDF whose every part can be edited in
Documental: "<name> - rebuilt.pdf". For papers that are not official (the user's
decision). No misread letter is typed: a word becomes text
only when two readers agree and it looks like its print in the chosen font; any other word
stays as its own picture. Official papers keep "<name> - clean.pdf".

Each page is laid out anew on white paper:
- the table rules and underlines are drawn as lines, at their place and thickness;
- the text is read with Windows' own OCR (scan_to_text: Arabic and English, on this
  machine), Latin words checked again with RapidOCR and Tesseract (two of the three must
  agree; Tesseract reads the photo before it is cleaned), and written at its place, in the font
  that looks most like it (each word drawn in every candidate font, Windows' own and the
  Google Fonts families get_fonts.py installs, and compared with the print), at its size;
- printing faults leave the page: a smeared dotted rule is drawn clean, ink joined to a
  typed word outside its box (a line printed over another) and specks are dropped;
- what is not text or rule (logos, stamps, signatures, grey boxes, lettering the OCR could
  not read) is cut from the picture and placed as it is.
A photo is first flattened and cleaned as for "clean" (photo_to_table). Documental's own page
writer (page_writer.py) writes the PDF, and the open-licence fonts the page uses are loaded
whole into it, so typing there keeps the typeface (editor_fonts.py). No model, no network.
Details: docs/rebuild.md.

Usage: python -X utf8 rebuild.py <photo or scan.pdf> [out.pdf]
"""
import base64
import io
import json
import logging
import os
import re
import statistics
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

import places

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import editor_fonts  # noqa: E402
import font_rescue  # noqa: E402
import page_writer  # noqa: E402
import scan_to_text as st  # noqa: E402

DPI = 300
ARABIC, ARABIC_LETTER = st.ARABIC, st.ARABIC_LETTER

# candidate fonts: file -> (family, bold, scripts: l = Latin, a = Arabic)
FONTS = {
    "arial.ttf": ("Arial", False, "la"), "arialbd.ttf": ("Arial", True, "la"),
    "ARIALN.TTF": ("Arial Narrow", False, "l"), "ARIALNB.TTF": ("Arial Narrow", True, "l"),
    "times.ttf": ("Times New Roman", False, "la"), "timesbd.ttf": ("Times New Roman", True, "la"),
    "calibri.ttf": ("Calibri", False, "l"), "calibrib.ttf": ("Calibri", True, "l"),
    "tahoma.ttf": ("Tahoma", False, "la"), "tahomabd.ttf": ("Tahoma", True, "la"),
    "verdana.ttf": ("Verdana", False, "l"), "verdanab.ttf": ("Verdana", True, "l"),
    "georgia.ttf": ("Georgia", False, "l"), "georgiab.ttf": ("Georgia", True, "l"),
    # Courier New's Arabic is a fixed-width fallback no paper is printed in (it won
    # a letterhead's address line); it is kept for Latin
    "cour.ttf": ("Courier New", False, "l"), "courbd.ttf": ("Courier New", True, "l"),
    "segoeui.ttf": ("Segoe UI", False, "la"), "segoeuib.ttf": ("Segoe UI", True, "la"),
    "trado.ttf": ("Traditional Arabic", False, "a"), "tradbdo.ttf": ("Traditional Arabic", True, "a"),
    "simpo.ttf": ("Simplified Arabic", False, "a"), "simpbdo.ttf": ("Simplified Arabic", True, "a"),
    "majalla.ttf": ("Sakkal Majalla", False, "a"), "majallab.ttf": ("Sakkal Majalla", True, "a"),
    "arabtype.ttf": ("Arabic Typesetting", False, "a"),
    "DUBAI-REGULAR.TTF": ("Dubai", False, "a"), "DUBAI-BOLD.TTF": ("Dubai", True, "a"),
}
FONT_PATH = {f: places.font(f) for f in FONTS}
# and the open families a paper is printed in, from the app's own library (print_fonts.json)
LIBRARY = HERE.parent / "fonts"
for _f, _v in json.loads((HERE / "print_fonts.json").read_text(encoding="utf-8")).items():
    if (LIBRARY / _f).exists():
        FONTS[_f] = (_v["family"], _v["bold"], _v["scripts"])
        FONT_PATH[_f] = LIBRARY / _f


# ---------- fonts ----------

class Font(st.Metrics):
    """One candidate font: its metrics (as scan_to_text measures Arial) and a PIL face to
    draw words with for comparing them with the print."""

    def __init__(self, file):
        from fontTools.ttLib import TTFont
        self.file = file
        self.path = FONT_PATH[file]
        self.family, self.bold, self.scripts = FONTS[file]
        tt = TTFont(str(FONT_PATH[file]), lazy=True, recalcBBoxes=False, recalcTimestamp=False)
        self.face = ImageFont.truetype(self.formed(tt) or str(FONT_PATH[file]), 96)
        self.upm = tt["head"].unitsPerEm
        self.cmap = tt.getBestCmap()
        self.hmtx = tt["hmtx"]
        self.glyf = tt["glyf"] if "glyf" in tt else None
        os2 = tt["OS/2"]
        self.ascent, self.descent = os2.usWinAscent / self.upm, os2.usWinDescent / self.upm

    def formed(self, tt):
        """The font with its Arabic joined forms reachable (with_forms), or None when it needs
        nothing. Only its cmap is written anew and the rest is copied as it is in the file:
        writing every glyph of 48 fonts again took a third of a page's time."""
        if "a" not in self.scripts or not with_forms(tt):
            return None
        for tag in [t for t in tt.tables if t != "cmap"]:
            del tt.tables[tag]   # read again from the file when asked for
        buf = io.BytesIO()
        logging.getLogger("fontTools").setLevel(logging.ERROR)   # old OS/2 versions warn on save
        tt.save(buf)
        buf.seek(0)
        return buf

    def has(self, text):
        return all(ord(c) in self.cmap or c.isspace() or (shaped_cp(c) or 0) in self.cmap for c in text)

    def ink_bottom(self, text):
        """Lowest ink of the text's letters, in em below the baseline (negative: below)."""
        low = None
        for c in shaped(text):
            g = self.cmap.get(ord(c))
            gl = self.glyf[g] if g and self.glyf is not None else None
            if gl is not None and getattr(gl, "numberOfContours", 0):
                low = gl.yMin if low is None else min(low, gl.yMin)
        return 0.0 if low is None else low / self.upm

    def ink_height(self, text):
        return super().ink_height(shaped(text))

    def draw(self, text):
        """The word drawn black on white, cropped to its ink (a bool array), or None."""
        s = shaped(text)
        box = self.face.getbbox(s)
        if box[2] <= box[0] or box[3] <= box[1]:
            return None
        im = Image.new("L", (box[2] - box[0] + 4, box[3] - box[1] + 4), 0)
        ImageDraw.Draw(im).text((2 - box[0], 2 - box[1]), s, font=self.face, fill=255)
        a = np.asarray(im) > 110
        ys, xs = np.nonzero(a)
        if not len(xs):
            return None
        return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


FEATURE_FORM = {"isol": "isolated", "init": "initial", "medi": "medial", "fina": "final"}


def with_forms(tt):
    """Puts the font's Arabic joined forms at their presentation code points (FB50-FEFF)
    where its cmap lacks them, taken from its own GSUB, so a word drawn from presentation
    forms (shaped) looks as the font draws it. Fonts from Google Fonts (Cairo...) carry few
    of these code points, so their words drew as empty boxes and were all refused as unlike
    the print. Changes tt in memory only; returns how many were added."""
    if "GSUB" not in tt or tt["GSUB"].table.FeatureList is None or tt["GSUB"].table.LookupList is None:
        return 0
    g = tt["GSUB"].table
    cmap = tt.getBestCmap()

    def subtables(lookup):
        for t in lookup.SubTable:
            yield getattr(t, "ExtSubTable", t)
    forms, ligs = {}, []
    for rec in g.FeatureList.FeatureRecord:
        form = FEATURE_FORM.get(rec.FeatureTag)
        for i in rec.Feature.LookupListIndex if form else ():
            for t in subtables(g.LookupList.Lookup[i]):
                for k, v in (getattr(t, "mapping", None) or {}).items():
                    if isinstance(v, str):   # single substitutions only
                        forms.setdefault(form, {}).setdefault(k, v)
    for lookup in g.LookupList.Lookup:
        for t in subtables(lookup):
            if getattr(t, "ligatures", None):
                ligs.append(t.ligatures)
    add = {}
    for cp, glyph in cmap.items():
        if not 0x0620 <= cp <= 0x06FF:
            continue
        for form in ("isolated", "initial", "medial", "final"):
            p = font_rescue.FORMS.get(((cp,), form))
            if p and p not in cmap:
                got = forms.get(form, {}).get(glyph, glyph if form == "isolated" else None)
                if got:
                    add[p] = got
    lam = cmap.get(font_rescue.LAM)
    for alef in font_rescue.ALEFS:
        a = cmap.get(alef)
        for lam_form, form in (("initial", "isolated"), ("medial", "final")):
            p = font_rescue.FORMS.get(((font_rescue.LAM, alef), form))
            if not (lam and a and p) or p in cmap:
                continue
            first = forms.get(lam_form, {}).get(lam, lam)
            for table in ligs:
                for lig in table.get(first, []):
                    if lig.Component in ([forms.get("final", {}).get(a, a)], [a]):
                        add.setdefault(p, lig.LigGlyph)
    if add:
        for t in tt["cmap"].tables:
            if t.isUnicode():
                t.cmap.update(add)
    return len(add)


def shaped_cp(c):
    return font_rescue.presentation(c, "isolated") if ARABIC_LETTER.match(c) else None


def shaped(text):
    """Text as it is seen: Arabic letters in their joined forms (presentation forms) and in
    visual order, for drawing without a shaping engine. Latin is left as it is."""
    if not ARABIC_LETTER.search(text):
        return text
    cps = [ord(c) for c in text]
    out, i = [], 0
    while i < len(cps):
        cp = cps[i]
        prev_joins = i > 0 and cps[i - 1] in font_rescue.CAN_JOIN_NEXT
        if cp == font_rescue.LAM and i + 1 < len(cps) and cps[i + 1] in font_rescue.ALEFS:
            pf = font_rescue.presentation(chr(cp) + chr(cps[i + 1]), "final" if prev_joins else "isolated")
            out.append(chr(pf) if pf else chr(cp) + chr(cps[i + 1]))
            i += 2
            continue
        next_joins = i + 1 < len(cps) and cps[i + 1] in font_rescue.CAN_JOIN_PREV
        jp = prev_joins and cp in font_rescue.CAN_JOIN_PREV
        jn = next_joins and cp in font_rescue.CAN_JOIN_NEXT
        form = {(True, True): "medial", (True, False): "final",
                (False, True): "initial", (False, False): "isolated"}[(jp, jn)]
        pf = font_rescue.presentation(chr(cp), form) if ARABIC.match(chr(cp)) else None
        out.append(chr(pf) if pf else chr(cp))
        i += 1
    return "".join(out)[::-1]


def likeness(print_ink, drawn):
    """How much a word drawn in a font looks like the printed word (0-1): the shapes
    compared at the print's size, and their proportions (a narrow font is narrow)."""
    ph, pw = print_ink.shape
    dh, dw = drawn.shape
    if ph < 6 or pw < 4:
        return None
    aspect = abs(np.log((dw / dh) / (pw / ph)))
    a = cv2.GaussianBlur(print_ink.astype(np.float32), (0, 0), max(1.0, ph / 14))
    b = cv2.resize(drawn.astype(np.float32), (pw, ph), interpolation=cv2.INTER_AREA)
    b = cv2.GaussianBlur(b, (0, 0), max(1.0, ph / 14))
    a, b = a - a.mean(), b - b.mean()
    corr = float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))
    return corr * float(np.exp(-2.0 * aspect))


def thickness(a):
    """Mean stroke thickness of a bool mask, in pixels: twice its area over its outline."""
    a = a.astype(np.uint8)
    cs, _ = cv2.findContours(a, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    return 2.0 * a.sum() / max(1.0, sum(cv2.arcLength(c, True) for c in cs))


def at_height(drawn, h):
    w = max(1, int(round(drawn.shape[1] * h / drawn.shape[0])))
    return cv2.resize(drawn.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA) > 0.5


def two_groups(values):
    """Splits values in two (1-D k-means on their logs): returns the threshold, or None when
    they are one group (centres closer than 15%)."""
    v = np.log(np.asarray(values, float))
    if len(v) < 3:
        return None
    lo, hi = v.min(), v.max()
    for _ in range(20):
        t = (lo + hi) / 2
        a, b = v[v <= t], v[v > t]
        if not len(a) or not len(b):
            return None
        lo, hi = a.mean(), b.mean()
    return float(np.exp((lo + hi) / 2)) if hi - lo > np.log(1.15) else None


def script_of(text):
    """"a" for text with Arabic letters or Arabic-Indic digits, else "l"."""
    return "a" if ARABIC.search(text) else "l"


def style_words(groups, fonts):
    """Gives each word a font. The family is chosen for the whole page, for each script
    (Latin, Arabic), as the one whose drawn words look most like the print; a line keeps
    its own family only when it clearly looks more like another (a letterhead). Bold is
    told by stroke thickness: each word's strokes over those of the family's regular face
    drawn at its height, split in two groups over the page when they clearly differ."""
    words = [w for g in groups for w in g if w.get("ink") is not None]
    for w in words:
        w["script"] = script_of(w["text"])
        w["like"] = {}
        for f in fonts:
            if w["script"] in f.scripts and f.has(w["text"]) and len(w["text"]) >= 2:
                d = f.draw(w["text"])
                s = likeness(w["ink"], d) if d is not None else None
                # a full stop or colon at its end can fall outside the word's ink ("No."): the
                # word is compared without it too
                core = w["text"].strip(".,:;")
                if core != w["text"] and len(core) >= 2 and (d2 := f.draw(core)) is not None:
                    s2 = likeness(w["ink"], d2)
                    s = s2 if s is None or (s2 is not None and s2 > s) else s
                if s is not None:
                    w["like"][f.file] = s
    families = {}
    for f in fonts:
        families.setdefault(f.family, {})[f.bold] = f

    def fam_score(ws, fam):
        got = [max(w["like"].get(f.file, -1) for f in families[fam].values()) for w in ws]
        got = [g for g in got if g > -1]
        return (float(np.mean(got)), len(got)) if got else (-1.0, 0)

    page_family = {}
    for script in "la":
        ws = [w for w in words if w["script"] == script and w["like"]]
        cands = [fam for fam, fs in families.items() if any(script in f.scripts for f in fs.values())]
        scored = [(fam_score(ws, fam), fam) for fam in cands]
        full = [s for s in scored if s[0][1] >= 0.8 * len(ws)] or scored
        page_family[script] = max(full)[1] if full and ws else ("Arial" if script == "a" else "Times New Roman")
    # a printed line's parts, apart across the page ("Hail - AL- Montaza ... Geddah Street"),
    # are one row: they share one family (the letterhead line came out in two)
    rows = []
    for g in sorted(groups, key=lambda g: statistics.median(w["y"] + w["h"] / 2 for w in g)):
        cy, h = statistics.median(w["y"] + w["h"] / 2 for w in g), statistics.median(w["h"] for w in g)
        for row in rows:
            if abs(cy - row["cy"]) < 0.4 * min(h, row["h"]) and 0.77 < h / row["h"] < 1.3:
                row["words"] += g
                break
        else:
            rows.append({"cy": cy, "h": h, "words": list(g)})
    for g in [row["words"] for row in rows]:
        for script in "la":
            ws = [w for w in g if w.get("script") == script and w["like"]]
            fam = page_family[script]
            if ws and sum(len(w["text"]) for w in ws) >= 8:
                own = max((fam_score(ws, f), f) for f in families
                          if any(script in x.scripts for x in families[f].values()))
                if own[0][1] == len(ws) and own[0][0] > fam_score(ws, fam)[0] + 0.15:
                    fam = own[1]
            # the family must keep the line's words: one that leaves read words looking unlike
            # their print (dropped, so left as pictures) gives way to the family that keeps the
            # most of them ("Arial" for the diagnosis line, printed in Times,
            # dropped every "DIAGNOSIS"; "Hail" lost to Times in an Arial Narrow letterhead)
            if ws:
                def kept(f):
                    return sum(max((w["like"].get(x.file, -1) for x in families[f].values()), default=-1) >= 0.35 for w in ws)
                if kept(fam) < len(ws):
                    # the page's family first: small print is too coarse to tell typefaces apart,
                    # and it stays while it keeps two words in three ("105.0" alone did not turn
                    # the Height line to Crimson Text)
                    if fam != page_family[script] and kept(page_family[script]) >= kept(fam):
                        fam = page_family[script]
                    if not (fam == page_family[script] and kept(fam) >= 0.67 * len(ws)):
                        best = max(((kept(f), fam_score(ws, f)[0]), f) for f in families
                                   if any(script in x.scripts for x in families[f].values()))
                        if best[0][0] > kept(fam):
                            fam = best[1]
            for w in g:
                if script_of(w["text"]) == script:
                    w["family"] = fam
    # bold, per family and script, by stroke thickness
    by = {}
    for w in words:
        regular = families[w["family"]].get(False) or families[w["family"]][True]
        d = regular.draw(w["text"]) if regular.has(w["text"]) else None
        if d is None or w["ink"].shape[0] < 8:
            continue
        w["thick"] = thickness(w["ink"]) / max(0.5, thickness(at_height(d, w["ink"].shape[0])))
        by.setdefault((w["family"], w["script"]), []).append(w)
    for (fam, _script), ws in by.items():
        t = two_groups([w["thick"] for w in ws]) if True in families[fam] and False in families[fam] else None
        tall = statistics.median(w["ink"].shape[0] for w in ws)
        for w in ws:
            if t is not None:   # small print thickens more in a photo or a scan
                w["bold"] = w["thick"] > (t if w["ink"].shape[0] >= 0.75 * tall else 1.35 * t)
            else:   # one weight on the page: the one the drawn words look more like
                lr = np.mean([v["like"].get(families[fam][False].file, 0) for v in ws]) if False in families[fam] else -1
                lb = np.mean([v["like"].get(families[fam][True].file, 0) for v in ws]) if True in families[fam] else -1
                w["bold"] = lb > lr + 0.05
    for g in groups:
        for w in g:
            fam = w.get("family") or page_family[script_of(w["text"])]
            fs = families[fam]
            w["font"] = fs.get(bool(w.get("bold"))) or next(iter(fs.values()))


def likeness_of(w):
    """How much the word looks like its print in the font it was given; a word too short to
    compare (a colon, one digit) passes."""
    if w.get("ink") is None:
        return 0.0
    v = w.get("like", {}).get(w["font"].file)
    return 1.0 if v is None and len(w["text"]) < 2 else (v if v is not None else 0.0)


def runs(group):
    """A line split where the font, weight or size changes, or at a gap wider than a space:
    each run becomes its own text box, so it stays where it was printed."""
    group = sorted(group, key=lambda w: w["x"])
    out = [[group[0]]]
    for w in group[1:]:
        prev = out[-1][-1]
        h = min(prev["h"], w["h"])
        gap = w["x"] - (prev["x"] + prev["w"])
        if (w["font"] is not prev["font"] or gap > 1.0 * h or max(prev["h"], w["h"]) > 1.35 * h):
            out.append([w])
        else:
            out[-1].append(w)
    return out


# ---------- the page ----------

def segments(ink):
    """Straight rules as lines: [(x0, y0, x1, y1, thickness px, mask of its pixels)]."""
    h, w = ink.shape
    out = []
    for horizontal in (True, False):
        k = (max(40, w // 25), 1) if horizontal else (1, max(40, h // 40))
        m = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, k))
        n, lab, sts, _ = cv2.connectedComponentsWithStats(m)
        for i in range(1, n):
            x, y, bw, bh, area = sts[i]
            length = bw if horizontal else bh
            thick = area / max(1, length)
            if thick > 14:   # a filled band, not a rule: stays picture
                continue
            ys, xs = np.nonzero(lab[y:y + bh, x:x + bw] == i)
            if horizontal:
                c = float(np.polyfit(xs, ys, 1)[1]) + y if len(set(xs)) > 1 else y + bh / 2
                slope = float(np.polyfit(xs, ys, 1)[0]) if len(set(xs)) > 1 else 0.0
                seg = (x, c, x + bw, c + slope * bw)
            else:
                c = float(np.polyfit(ys, xs, 1)[1]) + x if len(set(ys)) > 1 else x + bw / 2
                slope = float(np.polyfit(ys, xs, 1)[0]) if len(set(ys)) > 1 else 0.0
                seg = (c, y, c + slope * bh, y + bh)
            out.append((*seg, max(1.0, thick), (x, y, bw, bh), lab == i))
    return out


def word_ink(ink, w, rules):
    """The word's printed ink, cropped tight (rules crossing it left out), and its box."""
    x0, y0 = max(0, int(w["x"]) - 2), max(0, int(w["y"]) - 2)
    x1, y1 = int(w["x"] + w["w"]) + 3, int(w["y"] + w["h"]) + 3
    a = (ink[y0:y1, x0:x1] > 0) & ~rules[y0:y1, x0:x1]
    ys, xs = np.nonzero(a)
    if len(xs) < 8:
        return None, None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1], (x0 + xs.min(), y0 + ys.min(),
                                                             x0 + xs.max() + 1, y0 + ys.max() + 1)


def accepted(words, ink):
    """The lines that become text: every line the OCR read as words, except lettering in
    circles (a form's bubbles) and, unless read the same twice, lettering much larger than
    the page's text (a letterhead: kept as picture when unsure). A line read differently
    each time is noise from a logo or a stamp; in a line read mostly the same, every word
    is kept, misread or not, for the user to correct."""
    if not words:
        return []
    body = statistics.median(w["h"] for w in words)
    words = [w for w in words if (w["h"] <= 2.0 * body or w.get("sure", w["ok"]))
             and (ARABIC.search(w["text"]) or not st.enclosed(ink, w))]
    out = []
    for group in st.boxes(words):
        if len(group) == 1 and len(group[0]["text"]) == 1 and not group[0]["text"].isdigit():
            continue
        letters = sum(len(w["text"]) for w in group)
        if sum(len(w["text"]) for w in group if w.get("sure", w["ok"])) < 0.4 * letters:
            continue   # read differently each time: noise from a logo or a stamp
        group = [w for w in group if w.get("sure", w["ok"])]
        # a label much larger than the print beside it on the line (DIAGNOSIS, bold, before the
        # small diagnosis text) is its own line: it takes its own font
        group.sort(key=lambda w: w["h"])
        parts, start = [], 0
        for i in range(1, len(group)):
            if group[i]["h"] > 1.35 * group[i - 1]["h"]:
                parts.append(group[start:i])
                start = i
        parts.append(group[start:])
        out += [sorted(p, key=lambda w: w["x"]) for p in parts if p]   # an unsure word stays its picture
    return out


def build_page(img, words, page_w, page_h, fonts):
    """Returns (pictures [(x, y, w, h pt, b64)], lines, text boxes), all in points."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = st.ink_mask(gray)
    sx, sy = page_w / img.shape[1], page_h / img.shape[0]
    segs = segments(ink)
    rules = np.zeros(ink.shape, bool)
    for s in segs:
        rules |= s[6]

    groups = accepted(words, ink)
    for group in groups:
        for w in group:
            w["ink"], w["inkbox"] = word_ink(ink, w, rules)
    # a "rule" wholly inside a word is a letter's stroke (a long kashida)
    boxes_ = [(w["x"] - 2, w["y"] - 2, w["x"] + w["w"] + 2, w["y"] + w["h"] + 2) for g in groups for w in g]
    keep_segs = []
    for s in segs:
        x, y, bw, bh = s[5]
        if any(a <= x and b <= y and x + bw <= c and y + bh <= d for a, b, c, d in boxes_):
            continue
        keep_segs.append(s)
    rules = np.zeros(ink.shape, bool)
    for s in keep_segs:
        rules |= s[6]

    style_words(groups, fonts)
    # the last check: the word typed in its font must look like the print. A misreading
    # two passes agreed on ("رتت" for a logo's letters, digits in the wrong order) does
    # not, and stays picture.
    groups = [[w for w in g if likeness_of(w) >= 0.35] for g in groups]
    groups = [g for g in groups if g]
    texts, spans, erase = [], [], np.zeros(ink.shape, np.uint8)
    for line, group in [(li, r) for li, g in enumerate(groups) for r in runs(g)]:
        X0, Y0 = int(min(w["x"] for w in group)), int(min(w["y"] for w in group))
        X1, Y1 = int(max(w["x"] + w["w"] for w in group)), int(max(w["y"] + w["h"] for w in group))
        colour = st.text_colour(img, ink, X0, Y0, X1, Y1)
        if colour is None:
            continue   # coloured lettering: a logo, stays picture
        font = group[0]["font"]
        text, rtl = st.reading_order(group)
        inked = [w for w in group if w["inkbox"] is not None]
        if not inked:
            continue
        # size from the ink height of each word in the chosen font
        sizes = [(w["inkbox"][3] - w["inkbox"][1]) * sy / e for w in inked
                 if (e := font.ink_height(w["text"])) > 0.3]
        size = statistics.median(sizes) if sizes else (Y1 - Y0) * sy / 0.72
        x0 = min(w["inkbox"][0] for w in inked)
        x1 = max(w["inkbox"][2] for w in inked)
        em = font.width(text)
        if em > 0:   # and as wide as the print, within reason
            # (narrower rather than wider: a run wider than its print runs into its neighbour)
            size = float(np.clip((x1 - x0) * sx / em, 0.75 * size, 1.12 * size))
        # baseline: the bottom of each word's ink, raised by how far its letters go below
        base = statistics.median(w["inkbox"][3] * sy + font.ink_bottom(w["text"]) * size for w in inked)
        for w in group:   # the word's ink leaves the picture (rules crossing it stay)
            p, q = max(2, int(0.18 * w["h"])), max(3, int(0.4 * w["h"]))
            a0, b0 = max(0, int(w["x"]) - q), max(0, int(w["y"]) - p)
            a1, b1 = int(w["x"] + w["w"]) + q, int(w["y"] + w["h"]) + p
            erase[b0:b1, a0:a1] |= ink[b0:b1, a0:a1] & ~(rules[b0:b1, a0:a1] * np.uint8(255))
        ty0, ty1 = min(w["inkbox"][1] for w in inked), max(w["inkbox"][3] for w in inked)
        spans.append((x0, ty0, x1, ty1))
        texts.append({"text": text, "rtl": rtl, "size": size, "colour": colour, "font": font,
                      "x0": x0 * sx, "x1": x1 * sx, "base": base, "line": line})
    # one size for a printed line: its runs (a bold label, a regular value) measured apart
    # came out a point or two apart ("Account" and "No."); runs within 25% take the median ("Tel." measured 20% small).
    # The line is the printed one, across its parts apart on the page ("Gender Male Age 36"),
    # and only runs in one family share it
    rows = []
    for t in sorted(texts, key=lambda t: t["base"]):
        for row in rows:
            if abs(t["base"] - row[0]["base"]) < 0.3 * min(t["size"], row[0]["size"]) and t["font"].family == row[0]["font"].family:
                row.append(t)
                break
        else:
            rows.append([t])
    for same in rows:
        mid = statistics.median(t["size"] for t in same)
        for t in same:
            if abs(t["size"] - mid) <= 0.25 * mid:
                t["size"] = mid

    # the words left as pictures keep every letter: a typed neighbour's margin must not
    # take their first letter ("Prescription" lost its P, "Age" its g)
    typed = {id(w) for g in groups for w in g}
    keep = np.zeros(ink.shape, bool)
    for w in words:
        if id(w) not in typed:
            keep[max(0, int(w["y"])):int(w["y"] + w["h"]) + 1, max(0, int(w["x"])):int(w["x"] + w["w"]) + 1] = True
    erase[keep] = 0
    # ink joined to a typed word but outside its box is not print of its own: a line printed
    # over another (the prescription's title printed again over its drug line), or a smudge
    # (printing faults leave the rebuilt copy)
    loose = ((ink > 0) & ~rules).astype(np.uint8)
    _n, lab = cv2.connectedComponents(loose, connectivity=8)
    touched = np.unique(lab[(erase > 0) & (lab > 0)])
    erase |= (np.isin(lab, touched) & (lab > 0) & ~keep).astype(np.uint8)
    erase = (cv2.dilate(erase, np.ones((5, 5), np.uint8)) > 0) & ~(keep & (ink > 0))
    rules_d = cv2.dilate(rules.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    filled = cv2.inpaint(img, ((erase | rules_d) * 255).astype(np.uint8), 3, cv2.INPAINT_TELEA)

    # what is left on the paper: logos, stamps, signatures, grey boxes, unread lettering
    fg = cv2.cvtColor(filled, cv2.COLOR_BGR2GRAY)
    paper = float(np.percentile(fg, 90))
    hsv = cv2.cvtColor(filled, cv2.COLOR_BGR2HSV)
    rest = ((fg < paper - 35) | ((hsv[:, :, 1] > 60) & (hsv[:, :, 2] < 240))).astype(np.uint8)
    rest[erase | rules_d] = 0
    near = cv2.morphologyEx(rest, cv2.MORPH_CLOSE, np.ones((31, 31), np.uint8))
    n, lab, sts, _ = cv2.connectedComponentsWithStats(near)
    pictures = []
    for i in range(1, n):
        x, y, bw, bh, _ = sts[i]
        marks = int(rest[y:y + bh, x:x + bw][lab[y:y + bh, x:x + bw] == i].sum())
        if marks < 12:
            continue
        if marks < 150 or max(bw, bh) < 25:
            # small: punctuation the OCR did not read when it sits in a line of text
            # (the colon after "MRN"), otherwise a speck
            if not any(min(y + bh, b1) - max(y, b0) > 0.3 * bh
                       and max(0, a0 - (x + bw), x - a1) < 2 * (b1 - b0) for a0, b0, a1, b1 in spans):
                continue
        pad = 4
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(img.shape[1], x + bw + pad), min(img.shape[0], y + bh + pad)
        crop = filled[y0:y1, x0:x1].copy()
        # paper inside the crop is pure white, so it does not show as a box
        cg = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        crop[cg > paper - 12] = 255
        pictures.append((x0 * sx, y0 * sy, (x1 - x0) * sx, (y1 - y0) * sy, png(crop)))
    lines = []
    for x0, y0, x1, y1, thick, _box, mask in keep_segs:
        px = img[mask]
        c = np.median(px, 0).astype(int) if len(px) else (0, 0, 0)
        b, g, r = (int(v) for v in c)
        colour = "#000000" if max(r, g, b) < 120 and max(r, g, b) - min(r, g, b) < 40 else f"#{r:02x}{g:02x}{b:02x}"
        lines.append((x0 * sx, y0 * sy, x1 * sx, y1 * sy, max(0.4, thick * sx), colour, False))
    return pictures, lines, texts


def png(img):
    _, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    return base64.b64encode(buf.tobytes()).decode()


# ---------- the page written ----------

def written(pages):
    """pages: [(w pt, h pt, pictures, lines, texts)] -> the PDF."""
    return page_writer.write([page_writer.Page(
        w, h, pics, lines,
        [page_writer.Text(b["text"], b["x0"], b["x1"], b["base"], b["size"], b["font"].family, b["font"].bold,
                          b["colour"], b["rtl"]) for b in texts]) for w, h, pics, lines, texts in pages],
        sorted({b["font"].path for p in pages for b in p[4]}))


# ---------- the whole file ----------

def photo_page(path):
    """A phone photo flattened and cleaned as for "clean": the 300-dpi A4 page (BGR), its size
    in points, and the same page before cleaning (the photo only flattened), which Tesseract
    reads better: cleaning thins small print ("ı" for i)."""
    import photo_to_table as ptt
    img, _turn = ptt.load_upright(path)
    flat, H = ptt.flatten_sheet(img)
    page, _angle, M = ptt.deskew(flat)
    page, maps = ptt.dewarp(page)
    snap = ptt.snap_fields(page)
    raw = ptt.scan_resample(img, H, M, maps, snap=snap)
    out = ptt.scan(page, raw)
    bgr = lambda a: a if a.ndim == 3 else cv2.cvtColor(a, cv2.COLOR_GRAY2BGR)  # noqa: E731
    return bgr(out), 595.28, 841.89, bgr(raw)


def pdf_pages(path):
    doc = pymupdf.open(path)
    for page in doc:
        pix = page.get_pixmap(dpi=DPI)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
        img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR if pix.n == 4 else cv2.COLOR_RGB2BGR if pix.n == 3
                           else cv2.COLOR_GRAY2BGR)
        yield img, page.rect.width, page.rect.height, img


TESSERACT = HERE.parent / "runtime" / "tesseract"
TESSERACT_FILE = "libtesseract.dylib" if places.MAC else "libtesseract-5.dll"


def _tesseract_tsv(img, language="eng"):
    """Tesseract's table for the picture, from its library inside this process."""
    import ctypes as c
    if places.WINDOWS:
        os.add_dll_directory(str(TESSERACT))
    lib = c.CDLL(str(TESSERACT / TESSERACT_FILE))
    lib.TessBaseAPICreate.restype = c.c_void_p
    lib.TessBaseAPIInit3.argtypes = [c.c_void_p, c.c_char_p, c.c_char_p]
    lib.TessBaseAPISetVariable.argtypes = [c.c_void_p, c.c_char_p, c.c_char_p]
    lib.TessBaseAPISetPageSegMode.argtypes = [c.c_void_p, c.c_int]
    lib.TessBaseAPISetImage.argtypes = [c.c_void_p, c.c_char_p, c.c_int, c.c_int, c.c_int, c.c_int]
    lib.TessBaseAPIRecognize.argtypes = [c.c_void_p, c.c_void_p]
    lib.TessBaseAPIGetTsvText.argtypes = [c.c_void_p, c.c_int]
    lib.TessBaseAPIGetTsvText.restype = c.c_void_p
    lib.TessDeleteText.argtypes = lib.TessBaseAPIDelete.argtypes = [c.c_void_p]
    api = lib.TessBaseAPICreate()
    try:
        if lib.TessBaseAPIInit3(api, str(TESSERACT).encode("utf-8"), language.encode()):
            raise OSError(f"tesseract: its data for {language} did not load")
        lib.TessBaseAPISetVariable(api, b"debug_file", os.devnull.encode())
        lib.TessBaseAPISetPageSegMode(api, 3)
        rgb = np.ascontiguousarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        h, w = rgb.shape[:2]
        lib.TessBaseAPISetImage(api, rgb.tobytes(), w, h, 3, w * 3)
        if lib.TessBaseAPIRecognize(api, None):
            raise OSError("tesseract: the picture was not read")
        text = lib.TessBaseAPIGetTsvText(api, 0)
        out = c.string_at(text).decode("utf-8", "replace")
        lib.TessDeleteText(text)
        return out
    finally:
        lib.TessBaseAPIDelete(api)


def tesseract_words(img, tmp, n, language="eng"):
    """Tesseract's words (English unless told) on the page, each with its box: the third reader, read on the page before cleaning. [] when it is missing, then Latin words
    are checked by Windows and RapidOCR alone."""
    if not (TESSERACT / TESSERACT_FILE).exists():
        return []
    try:
        out = _tesseract_tsv(img, language)
    except (OSError, AttributeError) as e:
        print(f"third reader left out: {e}")
        return []
    words = []
    for row in out.splitlines():
        f = row.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        try:
            x, y, w, h, conf = (float(v) for v in f[6:11])
        except ValueError:
            continue
        if conf >= 0 and w > 0 and h > 0:
            words.append({"x": x, "y": y, "w": w, "h": h, "text": f[11].strip(), "conf": conf})
    return words


def read(img, tmp, n, raw=None):
    """The page turned upright, and its words. A word becomes text only when two readers
    agree on it ("sure"); any other word stays as its own picture, so no misread letter is
    typed. Arabic: Windows' reader at two sizes. Latin and digits: the
    first Windows reading against RapidOCR's recogniser on the word's own crop, or against
    the second Windows reading when RapidOCR agrees with that one."""
    turn = st.upright(img, tmp)
    img = np.ascontiguousarray(np.rot90(img, turn))
    raw = img.copy() if raw is None else np.ascontiguousarray(np.rot90(raw, turn))
    first = st.reading(img, Path(tmp) / f"p{n}_a.png")
    cleaned, dotted = rough_rules(img, first)
    raw[(cleaned != img).any(2)] = 255   # the smeared rule leaves the photo Tesseract reads too
    img = cleaned
    if dotted:   # read again without the smeared line over the text
        first = st.reading(img, Path(tmp) / f"p{n}_c.png")
    k = st.SECOND_DPI / st.DPI
    second = st.reading(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA),
                        Path(tmp) / f"p{n}_b.png", 1 / k)
    st.confirm(first, second)
    tess = tesseract_words(raw, tmp, n)
    rapid, ink = None, st.ink_mask(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)) > 0

    def tess_at(w):   # Tesseract's readings of the place: each word, and those joined
        same = [v for v in tess if st.overlap(w, v) > 0.3]
        got = {settle(v["text"]) for v in same}
        got.add(settle("".join(v["text"] for v in sorted(same, key=lambda v: v["x"]))))
        return got - {""}
    for w in first:
        if ARABIC_LETTER.search(w["text"]) or re.search("[٠-٩]", w["text"]):
            w["sure"] = w["ok"]
            if not w["sure"]:
                same = [v for v in second if st.overlap(w, v) > 0.3]
                w["alts"] = {w["text"]} | {v["text"] for v in same} | {
                    "".join(v["text"] for v in sorted(same, key=lambda v: -v["x"]))} - {""}
            continue
        if rapid is None:
            from photo_to_table import rapid_reader
            rapid = rapid_reader()
        same = [v for v in second if st.overlap(w, v) > 0.3]
        seconds = {settle(v["text"]) for v in same}
        seconds.add(settle("".join(v["text"] for v in sorted(same, key=lambda v: v["x"]))))
        r = settle(recognise(rapid, img, ink, w))
        mine = settle(w["text"])
        t = tess_at(w)
        windows = {mine} | seconds
        # two of the three readers (Windows, RapidOCR, Tesseract) read the same
        agreed = ({r} & windows) or ({r} & t) or (windows & t)
        if agreed and r == mine:
            w["sure"], w["text"] = True, mine
        elif agreed:
            w["sure"], w["text"] = True, sorted(agreed)[0] if r not in agreed else r
        else:
            w["sure"] = False
            w["alts"] = windows | {r} | t
    # Latin words Windows missed or misread, that RapidOCR reads as Tesseract does: added at
    # Tesseract's box, in place of Windows' unsure readings there (a printed line Windows read
    # as noise: "RFäFe%TTiifii" for Request Num)
    for v in tess:
        text = settle(v["text"])
        if len(text) < 1 or ARABIC_LETTER.search(text) or not re.search(r"[A-Za-z0-9]", text):
            continue
        if any(u.get("sure") and st.overlap(u, v) > 0.3 for u in first):
            continue
        if rapid is None:
            from photo_to_table import rapid_reader
            rapid = rapid_reader()
        if settle(recognise(rapid, img, ink, v)) != text:
            continue
        first = [u for u in first if u.get("sure") or ARABIC_LETTER.search(u["text"]) or st.overlap(u, v) <= 0.3]
        first.append({**v, "text": text, "ok": True, "sure": True, "tess": True})
    first = reread(img, raw, first, tess, tmp, n, rapid, ink)
    return img, turn, first, dotted


def article(text):
    """A word read with "آل" for the article "ال" (Windows reads the letterhead's "الطبي" as
    "آلطبي" at every size): the article, when three letters or more follow it. Words that do
    begin with "آل" are short after it (آلة، آلام، آلاف، آلية)."""
    return "ال" + text[2:] if text.startswith("آل") and len(text) >= 5 else text


def reread(img, raw, words, tess, tmp, n, rapid, ink):
    """Lines the page's reading left unread (a letterhead's Arabic lines: Windows saw none of
    them on the whole page) are read again on their own, cut out and enlarged 1.5 and 2 times,
    from the cleaned page and from the photo before cleaning. An Arabic word
    becomes sure only when all four readings agree: two sizes of one picture agree on a
    misreading ("حاتل" for حائل, "إمحمد" for د/محمد) that the other picture does not make. A
    Latin word, when RapidOCR or Tesseract reads it as one of the readings does. It replaces
    the unsure readings at its place."""
    sure = np.zeros(ink.shape, np.uint8)
    for w in words:
        if w.get("sure"):
            sure[max(0, int(w["y"]) - 4):int(w["y"] + w["h"]) + 5, max(0, int(w["x"]) - 4):int(w["x"] + w["w"]) + 5] = 1
    rules = np.zeros(ink.shape, bool)
    for seg in segments(ink.astype(np.uint8) * 255):
        rules |= seg[6]
    left = (ink & ~rules & (sure == 0)).astype(np.uint8)
    blobs = cv2.morphologyEx(left, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 9)))
    count, lab, sts, _ = cv2.connectedComponentsWithStats(blobs)
    added, unread = [], []
    for i in range(1, count):
        x, y, bw, bh, _a = sts[i]
        if bh < 18 or bh > 140 or bw < 3 * bh or left[y:y + bh, x:x + bw].sum() < 300:
            continue   # a line of print: wider than tall, not a speck, not a picture
        pad = max(6, bh // 3)
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(img.shape[1], x + bw + pad), min(img.shape[0], y + bh + pad)
        readings = []
        for src_n, src in enumerate((img, raw)):
            for k in (1.5, 2.0):
                crop = cv2.resize(src[y0:y1, x0:x1], None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
                got = st.reading(crop, Path(tmp) / f"p{n}_r{i}_{src_n}_{k}.png", 1 / k)
                for w in got:
                    w["x"] += x0
                    w["y"] += y0
                readings.append(got)
        for w in readings[0]:
            text = w["text"]
            if ARABIC_LETTER.search(text) or re.search("[٠-٩]", text):
                word = st.fold(article(text))
                if all(word in {st.fold(article(v["text"])) for v in other if st.overlap(w, v) > 0.3}
                       for other in readings[1:]):
                    added.append({**w, "text": article(text), "ok": True, "sure": True})
                continue
            if rapid is None:
                from photo_to_table import rapid_reader
                rapid = rapid_reader()
            mine = {settle(text)} | {settle(v["text"]) for v in readings[1] if st.overlap(w, v) > 0.3}
            others = {settle(recognise(rapid, img, ink, w))} | {settle(v["text"]) for v in tess if st.overlap(w, v) > 0.3}
            agreed = (mine & others) - {""}
            if agreed:
                added.append({**w, "text": sorted(agreed)[0], "ok": True, "sure": True})
        # what the readings did not agree on stays on the paper as its picture: it is listed
        # unsure, so the margin a typed neighbour's ink is erased with does not take it
        # ("المنتزة" vanished beside a typed "حي")
        for w in readings[0]:
            if not any(st.overlap(w, a) > 0.3 for a in added) and not any(st.overlap(w, u) > 0.3 for u in words):
                alts = {v["text"] for other in readings for v in other if st.overlap(w, v) > 0.3}
                if not ARABIC_LETTER.search(w["text"]):
                    alts |= {v["text"] for v in tess if st.overlap(w, v) > 0.3}
                unread.append({**w, "ok": False, "sure": False, "alts": alts | {w["text"]}})
    words = words + unread
    if not added:
        return words
    kept = [w for w in words if w.get("sure") or not any(st.overlap(w, a) > 0.3 for a in added)]
    return kept + [a for a in added if not any(u.get("sure") and st.overlap(u, a) > 0.3 for u in kept)]


def rough_rules(img, words):
    """A dotted or dashed rule printed smeared (a worn ribbon, a fax): a long thin band of
    broken ink, often running into the text beside it. It is a printing fault, not print
    to keep: its ink leaves the page, and a clean dotted line is drawn
    in its place. A text line is told apart by the reading: almost all of its band lies
    inside read words. Returns the page without them and [(x0, y, x1, thickness px)]."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = (st.ink_mask(gray) > 0).astype(np.uint8)
    h, w = ink.shape
    inside = np.zeros(ink.shape, bool)
    for v in words:   # a reading of the band itself is noise: only clean words count
        if not re.fullmatch(r"[\w.,:;/()'&%#@+-]+", v["text"]) or len(v["text"]) > 30:
            continue
        inside[max(0, int(v["y"])):int(v["y"] + v["h"]) + 1, max(0, int(v["x"])):int(v["x"] + v["w"]) + 1] = True
    closed = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 5)))
    band = cv2.morphologyEx(closed, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (w // 5, 1)))
    n, lab, sts, _ = cv2.connectedComponentsWithStats(band)
    out, img = [], img.copy()
    for i in range(1, n):
        x, y, bw, bh, area = sts[i]
        thick = area / max(1, bw)
        mine = lab == i
        free = mine & ~inside
        # across most of the page, thin, and inked between a text line (under 0.55: letters
        # and their gaps) and a solid rule (over 0.8); measured on the prescription
        # (bands 0.61-0.64 wide 0.66-0.98 of the page; text lines 0.39-0.51)
        fill = ink[mine].mean()
        if bw < 0.6 * w or thick > 16 or free.sum() < 0.5 * mine.sum() or not 0.55 <= fill <= 0.8:
            continue
        zone = cv2.dilate(mine.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        # where letters stand right under (or over) the band, its specks stay on their tops:
        # erasing there took the tops of "Request Num" with it
        b0, b1 = y + bh, min(h, y + bh + 30)
        lettered = ink[b0:b1].any(0) | ink[max(0, y - 30):max(0, y - 2)].any(0)
        lettered = cv2.dilate(lettered.astype(np.uint8)[None], np.ones((1, 15), np.uint8))[0] > 0
        zone[:, lettered] = False
        gone = zone & (ink > 0) & ~inside
        img[gone] = 255
        ys = np.nonzero(mine.any(1))[0]
        out.append((x, float(ys.mean()), x + bw, max(2.0, min(6.0, thick / 3))))
    return img, out


def recognise(rapid, img, ink, w):
    """RapidOCR's reading of one word's crop (its spaces dropped), or "". The crop reaches
    to the blank space around the word, so a word Windows boxed short ("uantit" of
    Quantity) is read whole here, and the two disagree."""
    y0, y1 = max(0, int(w["y"])), int(w["y"] + w["h"]) + 1
    cols = ink[y0:y1].any(0)
    gap = max(3, int(0.35 * w["h"]))
    x0, x1 = max(0, int(w["x"])), min(len(cols), int(w["x"] + w["w"]) + 1)
    while x0 > 0 and cols[max(0, x0 - gap):x0].any():
        x0 -= 1
    while x1 < len(cols) and cols[x1:x1 + gap].any():
        x1 += 1
    p = max(4, int(0.25 * w["h"]))
    crop = img[max(0, y0 - p):y1 + p, max(0, x0 - p):x1 + p]
    if crop.size == 0:
        return ""
    res, _ = rapid(crop, use_det=False, use_cls=False, use_rec=True)
    return "".join(res[0][0].split()) if res and res[0][1] > 0.5 else ""


def settle(text):
    """A Latin word with the look-alikes settled by their neighbours, so two readers that
    saw the same print agree: O and 0, l, I and 1 among digits are digits, 0 among
    letters is O."""
    t = "".join(text.split())
    out = list(t)
    for i, c in enumerate(t):
        rest = t[:i] + t[i + 1:]
        nb = [x for x in (t[i - 1] if i else "", t[i + 1] if i + 1 < len(t) else "") if x]
        digits_by = any(x.isdigit() for x in nb) and not any(x.isalpha() for x in nb)
        if c in "Oo" and (digits_by or (rest and not any(x.isalpha() for x in rest))):
            out[i] = "0"
        elif c in "lI|" and digits_by:
            out[i] = "1"
        elif c == "0" and not digits_by and any(x.isalpha() for x in rest) and not any(x.isdigit() for x in rest):
            out[i] = "O"
    return "".join(out)


def convert(src, dst):
    src = Path(src)
    fonts = [Font(f) for f in FONTS if FONT_PATH[f].exists()]
    notes = []
    with tempfile.TemporaryDirectory(prefix="pfrb") as tmp:
        pages = []
        sources = pdf_pages(src) if src.suffix.lower() == ".pdf" else [photo_page(src)]
        for n, (img, w, h, raw) in enumerate(sources):
            img, turn, words, dotted = read(img, tmp, n, raw)
            if turn % 2:
                w, h = h, w
            pics, lines, texts = build_page(img, words, w, h, fonts)
            sx, sy = w / img.shape[1], h / img.shape[0]
            lines += [(a * sx, y * sy, b * sx, y * sy, t * sx, "#000000", True) for a, y, b, t in dotted]
            pages.append((w, h, pics, lines, texts))
            used = {}
            for t in texts:
                name = t["font"].family + (" Bold" if t["font"].bold else "")
                used[name] = used.get(name, 0) + 1
            notes.append(f"page {n + 1}: {len(texts)} lines of text, {len(lines)} rules, {len(pics)} pictures; "
                         f"fonts {used}")
        out = pymupdf.open("pdf", written(pages))
        out.set_metadata({"producer": "Documental", "title": src.stem})
        out.save(dst, garbage=3, deflate=True)
        out.close()
    try:
        note = editor_fonts.complete(dst, [str(t["font"].path) for p in pages for t in p[4]])
    except Exception:
        note = None
    if note:
        notes.append(note)
    try:   # back to the size its letters need
        import pdf_shrink
        small = pdf_shrink.shrink_file(dst)
        if small:
            notes.append(f"size: {small[0] // 1024} KB -> {small[1] // 1024} KB")
    except Exception:
        pass
    return notes


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    src = Path(args[0]).resolve()
    dst = Path(args[1]) if len(args) > 1 else src.with_name(src.stem + " - rebuilt.pdf")
    if dst.resolve() == src:
        sys.exit("Output must differ from input.")
    for note in convert(src, dst):
        print(note)
    print(f"-> {dst}")


if __name__ == "__main__":
    main()
