"""Turns the scanned pages of a PDF (pictures of paper, with or without a scanner's hidden
text layer) into pages whose text can be edited: "<name> - text.pdf".

Each scanned page is turned upright and read with Windows' own OCR (inside Documental: Arabic
and English, on this machine, no network), twice, at two resolutions. A line whose words
both readings mostly agree on becomes real text in Arial at its place, and its ink is
removed from the picture; everything else (rules, logos, stamps, signatures, form bubbles,
and any line read differently each time) stays as the picture under the text. The page is
written by Documental's own page writer, its Arabic shaped and in reading order. Pages that
already have text are kept, and go through pdf_normalize_text as any PDF does.
Details and what was tried: docs/scan-to-text.md.

OCR is reading, not copying: a letter can be misread, so the result needs reviewing and is
not for official papers (their scanner-like copy is "<name> - clean.pdf", untouched).

Usage: python -X utf8 scan_to_text.py <file.pdf> [out.pdf]
"""
import base64
import json
import re
import statistics
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pymupdf

import places
from words import say

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import font_rescue  # noqa: E402
import page_writer  # noqa: E402

DPI = 300           # the reading the text comes from
SECOND_DPI = 220    # the reading that confirms it
THIRD_DPI = 400     # a third reading: two of three agreeing make a word sure
FONT = "Arial"
ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
ARABIC_LETTER = re.compile(r"[\u0621-\u064A\u0671-\u06D3]")


# ---------- which pages are scans ----------

def scanned_pages(doc):
    """Pages with (almost) no visible text and a picture over much of the page. A scanner's
    hidden OCR layer (render mode 3) does not count as text: Draw shows it as black text
    on top of the picture, and editing it does not change what is printed."""
    out = []
    for page in doc:
        visible = sum(len(t["chars"]) for t in page.get_texttrace() if t.get("type") != 3)
        if visible > 10:
            continue
        area = page.rect.width * page.rect.height
        covered = sum(pymupdf.Rect(i["bbox"]).intersect(page.rect).get_area()
                      for i in page.get_image_info())
        if covered >= 0.3 * area:
            out.append(page.number)
    return out


# ---------- reading ----------

def tidy(text):
    """A word without the runs of tatweel the OCR adds from a printed line beside it."""
    return re.sub(r"^\u0640{2,}|\u0640{2,}$", "", text)


_lacks = set()     # the languages this system's reader does not have


def _carried(png, lang):
    """The words as the reader the app carries (Tesseract, on Windows) reads them; None when it has no data for the language."""
    import rebuild
    data = {"ar-SA": "ara", "en-US": "eng"}[lang]
    if not (rebuild.TESSERACT / rebuild.TESSERACT_FILE).exists() or not (rebuild.TESSERACT / f"{data}.traineddata").exists():
        return None
    img = cv2.imdecode(np.fromfile(str(png), np.uint8), cv2.IMREAD_COLOR)
    words = [{**w, "text": tidy(w["text"])} for w in rebuild.tesseract_words(img, None, 0, data)]
    if data == "ara":     # it reads Latin print as Arabic letters: where its English data is surer of the place, that is no Arabic
        latin = [w for w in rebuild.tesseract_words(img, None, 0, "eng") if re.search(r"[A-Za-z0-9]", w["text"])]
        words = [w for w in words if not any(v["conf"] > w["conf"] and overlap(v, w) > 0.3 for v in latin)]
    return words


def ocr(png, lang):
    """The words of a picture in one language, by the system's own reader, or by the one the app carries when the
    system's lacks the language (Windows without an Arabic language pack reads no Arabic)."""
    import documental   # the program itself: the reader runs inside it
    try:
        data = json.loads(documental.ocr(str(png), lang))
    except RuntimeError as e:
        if "language not installed" not in str(e):
            raise
        read = _carried(png, lang)
        if read is not None:
            return read
        _lacks.add(lang)
        if {"ar-SA", "en-US"} <= _lacks:
            raise SystemExit(say("This computer reads no text in pictures yet: add English or Arabic with its text recognition in your system's language settings")) from None
        return []
    words = []
    for line in data.get("lines") or []:
        for w in line.get("words") or []:
            words.append({"text": tidy(w["text"]), "x": w["x"], "y": w["y"], "w": w["w"], "h": w["h"]})
    return words


def overlap(a, b):
    ix = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    iy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if ix <= 0 or iy <= 0:
        return 0.0
    return ix * iy / max(1.0, min(a["w"] * a["h"], b["w"] * b["h"]))


def plausible(text):
    """A word the OCR read as letters and digits, not noise from a stamp or a logo."""
    core = [c for c in text if not c.isspace()]
    if not core:
        return False
    good = sum(c.isalnum() or c in ".,:;/-()%+'\"&#@*_=<>[]" or ARABIC.match(c) is not None for c in core)
    odd = sum(c in "•…‘’“”¦|~^`" or (ord(c) > 0x7F and not ARABIC.match(c) and not c.isalnum()) for c in core)
    # and at least one letter or digit: a row of tatweels or dashes is a printed line
    has = any(c.isalnum() and c != "\u0640" for c in core) or (len(core) == 1 and core[0] in "()[]{}:-/%")
    return has and good / len(core) >= 0.8 and odd <= len(core) // 6


def merge(ar_words, en_words):
    """One set of words from both languages: Arabic from the Arabic reading, Latin and digits
    from the English one (it reads them better); where they cover the same ink, Arabic
    letters win, otherwise the English word."""
    arabic = [w for w in ar_words if ARABIC_LETTER.search(w["text"])]
    out = list(arabic)
    for w in en_words:
        if ARABIC.search(w["text"]) or any(overlap(w, a) > 0.3 for a in arabic):
            continue
        out.append(w)
    for w in ar_words:  # Latin read only by the Arabic reading (the English one missed it)
        if w in arabic or any(overlap(w, o) > 0.3 for o in out):
            continue
        out.append(w)
    return [w for w in out if plausible(w["text"])]


def fold(text):
    return re.sub(r"\s+", "", text).casefold()


def confirm(words, second):
    """Marks the words the second reading read the same at the same place ("ok"). A clean
    word reads the same twice; a logo, a stylised letterhead or a grey band reads as
    different noise each time."""
    for w in words:
        same = [v for v in second if overlap(w, v) > 0.3]
        joined = "".join(v["text"] for v in sorted(same, key=lambda v: v["x"]))
        w["ok"] = any(fold(v["text"]) == fold(w["text"]) for v in same) or bool(
            same and fold(joined) in (fold(w["text"]), fold(w["text"])[::-1]))  # read split in two
    return words


def same_word(w, others):
    """The text `others` read at w's place, when it reads the same as w (or w split in two)."""
    same = [v for v in others if overlap(w, v) > 0.3]
    joined = "".join(v["text"] for v in sorted(same, key=lambda v: v["x"]))
    return any(fold(v["text"]) == fold(w["text"]) for v in same) or bool(
        same and fold(joined) in (fold(w["text"]), fold(w["text"])[::-1]))


def vote(words, second, third, tess=()):
    """Two of three readings agree. A word the first reading read as the second
    or the third did is sure; one it misread, where the second and third read the same as each
    other, takes their text. A clean word reads the same in any two; a logo or a grey band
    reads as different noise each time, so the standard is the same as before, only a single
    misreading no longer leaves a clean word a picture."""
    for w in words:
        if w.get("ok"):
            continue
        if same_word(w, third):
            w["ok"] = True
            continue
        alike = [v for v in second if overlap(w, v) > 0.3]
        if len(alike) == 1 and overlap(alike[0], w) > 0.6 and same_word(alike[0], third)                 and plausible(alike[0]["text"]):
            w["text"], w["ok"] = alike[0]["text"], True
            continue
        # Latin and digits: Tesseract, another reader altogether, agreeing with one of
        # Windows' readings of the place (as rebuild.py's Latin readers vote)
        if tess and not ARABIC_LETTER.search(w["text"]):
            readings = [w] + [v for v in list(second) + list(third) if overlap(w, v) > 0.6]
            for v in readings:
                if plausible(v["text"]) and same_word(v, tess):
                    w["text"], w["ok"] = v["text"], True
                    break
    return words


def on_ink(img, words):
    """The words with boxes that hold their own ink. Apple's reader gives a word a share of its line, not its place:
    on a page a little askew the box begins in the word before. Each line's ink is cut at its widest gaps, one fewer
    than its words, and every word takes the piece it covers; a line that does not part so keeps its boxes."""
    ink = ink_mask(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img) > 0
    lines = []
    for w in sorted(words, key=lambda w: w["y"]):
        mate = next((n for n in lines if abs(n[0]["y"] + n[0]["h"] / 2 - w["y"] - w["h"] / 2) < 0.3 * min(n[0]["h"], w["h"])), None)
        mate.append(w) if mate else lines.append([w])
    for line in lines:
        line.sort(key=lambda w: w["x"])
        tall = statistics.median(w["h"] for w in line)
        y0, y1 = int(max(0, min(w["y"] for w in line) - 0.15 * tall)), int(max(w["y"] + w["h"] for w in line) + 0.15 * tall)
        x0, x1 = int(max(0, line[0]["x"] - 0.5 * tall)), int(line[-1]["x"] + line[-1]["w"] + 0.5 * tall)
        band = ink[y0:y1, x0:x1]
        full = np.nonzero(band.any(0))[0]
        if not len(full):
            continue
        steps = np.diff(full)
        cuts = sorted(np.argsort(steps, kind="stable")[::-1][:len(line) - 1])
        if len(cuts) < len(line) - 1 or any(steps[c] < 0.12 * tall for c in cuts):
            continue
        edges = [0, *(c + 1 for c in cuts), len(full)]
        pieces = [(full[a], full[b - 1] + 1) for a, b in zip(edges, edges[1:])]
        if any(min(x0 + b, w["x"] + w["w"]) - max(x0 + a, w["x"]) < 0.5 * min(b - a, w["w"]) for (a, b), w in zip(pieces, line)):
            continue
        for (a, b), w in zip(pieces, line):
            rows = np.nonzero(band[:, a:b].any(1))[0]
            w.update(x=float(x0 + a), w=float(b - a), y=float(y0 + rows[0]), h=float(rows[-1] + 1 - rows[0]))
    return words


def reading(img, path, scale=1.0):
    """Both languages read from `img` (saved to `path`), boxes scaled by `scale`."""
    cv2.imwrite(str(path), img)
    words = merge(ocr(path, "ar-SA"), ocr(path, "en-US"))
    if places.MAC:
        words = on_ink(img, words)
    for w in words:
        for key in ("x", "y", "w", "h"):
            w[key] *= scale
    return words


def score(words):
    return sum(len(re.sub(r"\W", "", w["text"])) >= 3 for w in words)


def upright(img, tmp):
    """Quarter turns (0-3, counter-clockwise) that stand the page's text upright: the turn
    whose quick reading finds the most real words. A certificate scanned sideways was read
    as noise otherwise."""
    small = cv2.resize(img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    scores = [score(reading(np.ascontiguousarray(np.rot90(small, k)), Path(tmp) / f"turn{k}.png"))
              for k in range(4)]
    # sideways text still yields "words" (1089 on a sideways certificate), so every turn is
    # compared, and the page is turned only when another turn reads clearly better
    best = max(range(4), key=lambda k: scores[k])
    return best if scores[best] > 1.3 * scores[0] + 5 else 0


def read_page(page, tmp):
    """Two readings of the page, at DPI and SECOND_DPI, each in Arabic and English. Returns
    the upright picture at DPI, its quarter turns, and the first reading's words (in its
    pixels), each marked "ok" when the second reading agrees."""
    pix = page.get_pixmap(dpi=DPI)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
    img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR if pix.n == 4 else cv2.COLOR_RGB2BGR if pix.n == 3
                       else cv2.COLOR_GRAY2BGR)
    turn = upright(img, tmp)
    img = np.ascontiguousarray(np.rot90(img, turn))
    first = reading(img, Path(tmp) / f"p{page.number}_a.png")
    k = SECOND_DPI / DPI
    second = reading(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA),
                     Path(tmp) / f"p{page.number}_b.png", 1 / k)
    words = confirm(first, second)
    if all(w["ok"] for w in words):
        return img, turn, words
    k3 = THIRD_DPI / DPI
    third = reading(cv2.resize(img, None, fx=k3, fy=k3, interpolation=cv2.INTER_CUBIC),
                    Path(tmp) / f"p{page.number}_c.png", 1 / k3)
    tess = []
    if any(not w["ok"] and not ARABIC_LETTER.search(w["text"]) for w in words):
        try:
            from rebuild import tesseract_words   # installed with winget; [] without it
            tess = tesseract_words(img, tmp, page.number)
        except Exception:
            tess = []
    return img, turn, vote(words, second, third, tess)


def boxes(words, vrules=None):
    """Words grouped into text boxes: same line, no gap wider than a column gap, and no
    table rule between them."""
    words = sorted(words, key=lambda w: w["y"] + w["h"] / 2)
    lines = []
    for w in words:
        cy = w["y"] + w["h"] / 2
        for line in lines:
            ly = statistics.median(v["y"] + v["h"] / 2 for v in line)
            lh = statistics.median(v["h"] for v in line)
            if abs(cy - ly) < 0.45 * max(lh, w["h"]) and 0.5 < w["h"] / lh < 2.0:
                line.append(w)
                break
        else:
            lines.append([w])
    out = []
    for line in lines:
        line.sort(key=lambda w: w["x"])
        h = statistics.median(w["h"] for w in line)
        group = [line[0]]
        for w in line[1:]:
            prev = group[-1]
            g0, g1 = int(prev["x"] + prev["w"]), int(w["x"])
            ys = slice(int(min(prev["y"], w["y"])), int(max(prev["y"] + prev["h"], w["y"] + w["h"])))
            ruled = vrules is not None and g1 > g0 and vrules[ys, g0:g1].any()
            if w["x"] - (prev["x"] + prev["w"]) > 1.6 * h or ruled:
                out.append(group)
                group = [w]
            else:
                group.append(w)
        out.append(group)
    return out


# a bracket standing alone is read by its shape; in right-to-left text the character stored
# is its mirror (inside an Arabic word the OCR already gives the stored one)
MIRROR = str.maketrans("()[]{}<>", ")(][}{><")


def reading_order(group):
    """The box's text in logical order. Left to right, unless it holds Arabic: then right to
    left, with each run of Latin words or numbers kept left to right (as bidi shows them)."""
    ws = sorted(group, key=lambda w: w["x"])
    if not any(ARABIC_LETTER.search(w["text"]) for w in ws):
        return " ".join(w["text"] for w in ws), False
    ws = [dict(w, text=w["text"].translate(MIRROR)) if w["text"] in "()[]{}<>" else w for w in ws[::-1]]
    out, run = [], []
    for w in ws:
        if ARABIC.search(w["text"]):
            out += run[::-1] + [w]
            run = []
        else:
            run.append(w)
    out += run[::-1]
    return " ".join(w["text"] for w in out), True


# ---------- measuring Arial ----------

class Metrics:
    """Arial's advance widths and ink heights in em, Arabic letters in their joined forms."""

    def __init__(self):
        from fontTools.ttLib import TTFont
        tt = TTFont(str(places.font("arial.ttf")), lazy=True)
        self.upm = tt["head"].unitsPerEm
        self.cmap = tt.getBestCmap()
        self.hmtx = tt["hmtx"]
        self.glyf = tt["glyf"]

    def adv(self, cp):
        g = self.cmap.get(cp)
        return self.hmtx[g][0] / self.upm if g else 0.55

    def ink_height(self, text):
        """Height in em from the highest to the lowest ink of the text's letters."""
        top = bottom = None
        for c in text:
            g = self.cmap.get(ord(c))
            gl = self.glyf[g] if g else None
            if gl is None or not getattr(gl, "numberOfContours", 0):
                continue
            top = gl.yMax if top is None else max(top, gl.yMax)
            bottom = gl.yMin if bottom is None else min(bottom, gl.yMin)
        return 0.0 if top is None else (top - bottom) / self.upm

    def width(self, text):
        words = text.split(" ")
        return sum(self.word(w) for w in words) + self.adv(32) * (len(words) - 1)

    def word(self, word):
        cps = [ord(c) for c in word]
        total, i = 0.0, 0
        while i < len(cps):
            cp = cps[i]
            prev_joins = i > 0 and cps[i - 1] in font_rescue.CAN_JOIN_NEXT
            if cp == font_rescue.LAM and i + 1 < len(cps) and cps[i + 1] in font_rescue.ALEFS:
                pf = font_rescue.presentation(chr(cp) + chr(cps[i + 1]), "final" if prev_joins else "isolated")
                total += self.adv(pf) if pf else self.adv(cp) + self.adv(cps[i + 1])
                i += 2
                continue
            next_joins = i + 1 < len(cps) and cps[i + 1] in font_rescue.CAN_JOIN_PREV
            joins_prev = prev_joins and cp in font_rescue.CAN_JOIN_PREV
            joins_next = next_joins and cp in font_rescue.CAN_JOIN_NEXT
            form = {(True, True): "medial", (True, False): "final",
                    (False, True): "initial", (False, False): "isolated"}[(joins_prev, joins_next)]
            pf = font_rescue.presentation(chr(cp), form) if ARABIC.match(chr(cp)) else None
            total += self.adv(pf if pf else cp)
            i += 1
        return total


# ---------- the page ----------

def ink_mask(gray):
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 41, 18)


def rules_mask(ink):
    """Long straight rules (table lines, underlines): kept in the picture even where a word
    box crosses them. Returns (all rules, vertical rules)."""
    h, w = ink.shape
    hor = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, w // 25), 1)))
    ver = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, h // 40))))
    return cv2.dilate(hor | ver, np.ones((3, 3), np.uint8)), ver > 0


def text_colour(img, ink, x0, y0, x1, y1):
    """The ink's colour, or None when it is not plain ink (a logo's colours)."""
    sel = ink[y0:y1, x0:x1] > 0
    if sel.sum() < 5:
        return "#000000"
    px = img[y0:y1, x0:x1][sel].astype(int)
    # the darkest third: in thin print most of the ink is a letter's soft edge, and lines came out pale
    dark = px[np.argsort(px.sum(1))[:max(5, len(px) // 3)]]
    b, g, r = (int(np.median(dark[:, c])) for c in range(3))
    if max(r, g, b) < 110 and max(r, g, b) - min(r, g, b) < 40:
        return "#000000"
    if np.median(px.max(1) - px.min(1)) > 60 and np.std(px, 0).mean() > 35:
        return None
    return f"#{r:02x}{g:02x}{b:02x}"


def without_marks(group):
    """An Arabic line cut where an empty tick box was read as a lone foreign letter (Ü): the box stays picture."""
    if not any(ARABIC.search(w["text"]) for w in group):
        return [group]
    parts = [[]]
    for w in sorted(group, key=lambda w: w["x"]):
        if len(w["text"]) == 1 and "\u00c0" <= w["text"] <= "\u024f" and w["text"].isalpha():
            parts.append([])
        else:
            parts[-1].append(w)
    return [p for p in parts if p]


def bold_lines(groups, letters):
    """Which lines are printed bold (headings came out in the regular weight): the stroke of
    each line over the stroke of the same words drawn in Arial, split in two groups over the page. A page
    in one weight stays regular."""
    import rebuild   # which imports this file
    regular = rebuild.Font("arial.ttf")
    strokes = []
    for group in groups:
        seen = []
        for w in group:
            x, y = max(0, int(w["x"])), max(0, int(w["y"]))
            a = letters[y:int(w["y"] + w["h"]) + 1, x:int(w["x"] + w["w"]) + 1]
            ys, xs = np.nonzero(a)
            d = regular.draw(w["text"]) if len(w["text"]) >= 2 and regular.has(w["text"]) and len(ys) else None
            if d is None or np.ptp(ys) < 8:
                continue
            a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            seen.append(rebuild.thickness(a) / max(0.5, rebuild.thickness(rebuild.at_height(d, a.shape[0]))))
        strokes.append(statistics.median(seen) if seen else None)
    limit = rebuild.two_groups([v for v in strokes if v is not None])
    return [limit is not None and v is not None and v > limit for v in strokes]


def enclosed(ink, w):
    """Whether the word's marks sit inside other marks: letters in circles or boxes (a form's
    answer bubbles), which the OCR reads as "0000" both times."""
    x0, y0 = max(0, int(w["x"])), max(0, int(w["y"]))
    x1, y1 = int(w["x"] + w["w"]) + 1, int(w["y"] + w["h"]) + 1
    n, _, st, _ = cv2.connectedComponentsWithStats(ink[y0:y1, x0:x1])
    parts = [s for s in st[1:] if s[4] >= 6]
    if len(parts) < 2:
        return False

    def ring(o, p):
        """o is a round or square mark with p in its middle (not in a corner, like % has)."""
        if not 0.7 <= o[2] / max(1, o[3]) <= 1.4 or o[2] * o[3] < 3 * p[2] * p[3]:
            return False
        mx, my = 0.12 * o[2], 0.12 * o[3]
        return (o[0] + mx <= p[0] and p[0] + p[2] <= o[0] + o[2] - mx
                and o[1] + my <= p[1] and p[1] + p[3] <= o[1] + o[3] - my)
    inside = sum(any(o is not p and ring(o, p) for o in parts) for p in parts)
    return inside >= max(1, len(parts) // 4)


def build_page(img, words, page_w_pt, page_h_pt, metrics):
    """Returns (picture with the read words removed, text boxes in points)."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = ink_mask(gray)
    keep, vrules = rules_mask(ink)
    n_rules, rule_label, rule_box, _ = cv2.connectedComponentsWithStats(keep)
    erase = np.zeros_like(ink)
    if words:
        # lettering much larger than the page's text is a logo or a letterhead, and letters
        # inside circles are a form's bubbles: both stay picture
        body = statistics.median(w["h"] for w in words)
        words = [w for w in words if w["h"] <= 2.0 * body
                 and (ARABIC.search(w["text"]) or not enclosed(ink, w))]  # bubbles read as Latin
    sx, sy = page_w_pt / img.shape[1], page_h_pt / img.shape[0]
    groups = []
    for group in (part for whole in boxes(words, vrules) for part in without_marks(whole)):
        if len(group) == 1 and len(group[0]["text"]) == 1 and not group[0]["text"].isdigit():
            continue  # a lone letter is mostly a piece of a logo or a mark read as one
        # a line is text or picture as a whole: Arial words beside words left as picture
        # overlapped them. Unconfirmed words at its ends (a decorative border, a stray mark)
        # are left out; then it is text when most of its letters were read the same twice
        group = sorted(group, key=lambda w: w["x"])
        while group and not group[0]["ok"]:
            group.pop(0)
        while group and not group[-1]["ok"]:
            group.pop()
        if not group:
            continue
        letters = sum(len(w["text"]) for w in group)
        if sum(len(w["text"]) for w in group if w["ok"]) < 0.75 * letters:
            continue
        groups.append(group)
    out = []
    for group, bold in zip(groups, bold_lines(groups, (ink > 0) & (keep == 0))):
        text, rtl = reading_order(group)
        x0 = min(w["x"] for w in group)
        x1 = max(w["x"] + w["w"] for w in group)
        y0 = min(w["y"] for w in group)
        y1 = max(w["y"] + w["h"] for w in group)
        h = statistics.median(w["h"] for w in group)
        pad = max(2, int(0.18 * h))
        X0, Y0 = max(0, int(x0) - pad), max(0, int(y0) - pad)
        X1, Y1 = min(img.shape[1], int(x1) + pad), min(img.shape[0], int(y1) + pad)
        colour = text_colour(img, ink, X0, Y0, X1, Y1)
        if colour is None:
            continue  # a logo: stays picture
        # size: each word's ink height over the height its letters have in Arial
        sizes = [w["h"] * sy / e for w in group if (e := metrics.ink_height(w["text"])) > 0.3]
        size = statistics.median(sizes) if sizes else h * sy / 0.72
        em = metrics.width(text) * (1.07 if bold else 1.0)   # Arial Bold is that much wider
        if em > 0 and rtl:
            # Arabic: as wide as the text read (letter heights differ much between fonts)
            size = float(np.clip((x1 - x0) * sx / em, 0.7 * size, 1.3 * size))
        elif em > 0:  # Latin: not much wider than the text read (Arial is wider than most fonts)
            size = max(0.8 * size, min(size, (x1 - x0) * sx / em * 1.05))
        for w in group:  # word by word: a word between them that was not read stays
            # wider sideways: the OCR's box can miss a letter's tail (a kashida, a bracket)
            p, q = max(2, int(0.18 * w["h"])), max(3, int(0.4 * w["h"]))
            a0, b0 = max(0, int(w["x"]) - q), max(0, int(w["y"]) - p)
            a1, b1 = int(w["x"] + w["w"]) + q, int(w["y"] + w["h"]) + p
            # a rule is kept only where it runs past the word; a long stroke wholly inside
            # it is a letter's (the base of a large "يشهد" was taken for a rule and stayed)
            lab = rule_label[b0:b1, a0:a1]
            inside = [i for i in np.unique(lab) if i and rule_box[i][0] >= a0 and rule_box[i][1] >= b0
                      and rule_box[i][0] + rule_box[i][2] <= a1 and rule_box[i][1] + rule_box[i][3] <= b1]
            guard = keep[b0:b1, a0:a1] & ~np.isin(lab, inside)
            erase[b0:b1, a0:a1] |= ink[b0:b1, a0:a1] & ~guard
        out.append({"text": text, "rtl": rtl, "size": size, "colour": colour, "bold": bold,
                    "x0": x0 * sx, "x1": x1 * sx, "cy": (y0 + y1) / 2 * sy})
    erase = cv2.dilate(erase, np.ones((3, 3), np.uint8))
    clean = cv2.inpaint(img, erase, 3, cv2.INPAINT_TELEA)
    return clean, out


# ---------- the page written ----------

def picture(img):
    """The page picture as JPEG or PNG, whichever is smaller."""
    _, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    _, png = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    return base64.b64encode((jpg if len(jpg) <= len(png) else png).tobytes()).decode()


def written(pages):
    """pages: [(width_pt, height_pt, picture_b64, boxes)] -> the PDF. A line stands so that the middle
    of its line box (Arial's: 0.905 above the baseline, 0.212 below) is the middle of what was read."""
    return page_writer.write([page_writer.Page(
        w, h, [(0, 0, w, h, pic)], [],
        [page_writer.Text(b["text"], b["x0"], b["x1"], b["cy"] + 0.3465 * b["size"], b["size"], FONT,
                          bold=b["bold"], colour=b["colour"], rtl=b["rtl"]) for b in bx]) for w, h, pic, bx in pages])


# ---------- the whole file ----------

def convert(src, dst, normalize=True):
    import pdf_normalize_text
    doc = pymupdf.open(src)
    scans = scanned_pages(doc)
    if not scans:
        return []
    metrics = Metrics()
    notes = []
    with tempfile.TemporaryDirectory(prefix="pfscan") as tmp:
        pages = []
        for n in scans:
            page = doc[n]
            img, turn, words = read_page(page, tmp)
            # a page scanned sideways is turned upright, so its text can be edited
            w, h = (page.rect.height, page.rect.width) if turn % 2 else (page.rect.width, page.rect.height)
            clean, bx = build_page(img, words, w, h, metrics)
            pages.append((w, h, picture(clean), bx))
            notes.append(f"page {n + 1}: {sum(w['ok'] for w in words)} of {len(words)} words read the same twice, "
                         f"{len(bx)} lines made text"
                         + (f", turned {turn * 90} degrees" if turn else ""))
        built = pymupdf.open("pdf", written(pages))
        # pages that already had text go through the normal fix; the pages written here do
        # not (they are already as they should be, and the fix merged their Arabic words)
        if normalize and len(scans) < len(doc):
            notes += pdf_normalize_text.process(doc)
        out = pymupdf.open()
        k = 0
        for n in range(len(doc)):
            if n in scans:
                out.insert_pdf(built, from_page=k, to_page=k)
                k += 1
            else:
                out.insert_pdf(doc, from_page=n, to_page=n)
        built.close()
        out.set_metadata({**(doc.metadata or {}), "producer": "Documental"})
        out.save(dst, garbage=3, deflate=True)
        out.close()
    doc.close()
    return notes


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    src = Path(args[0])
    dst = Path(args[1]) if len(args) > 1 else src.with_name(src.stem + " - text.pdf")
    if dst.resolve() == src.resolve():
        sys.exit("Output must differ from input.")
    notes = convert(src, dst, normalize="--raw" not in sys.argv)
    if not notes:
        sys.exit("No scanned pages in this file.")
    for note in notes:
        print(note)
    print(f"-> {dst}")


if __name__ == "__main__":
    main()
