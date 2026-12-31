"""Names the glyphs of a font that lost every map, for the editable copy, by their shape alone.

Some PDFs embed a subset font with no cmap, no glyph names and no usable ToUnicode map (the second
certificate): font_rescue cannot tell what its glyphs are, so the line cannot be edited or
even read. Here each such glyph is drawn from its own outline and laid over every letter of Arabic and
Latin in several installed fonts, in every joining form:
- it must look like the letter (rebuild.likeness), plainly, and more than like any other;
- it must have as many separate marks (body and dots) as the letter has in at least one of those fonts.
A glyph that fails stays unnamed. The page's look never depends on this: viewers draw the embedded
glyphs, and only the text behind them is named. Nothing here raises into a conversion.
"""

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import places

PX = 64          # glyphs are drawn this tall (em)
MIN_LIKE = 0.55  # the glyph must look at least this much like the claimed letter
SURE, CLEAR = 0.8, 0.04   # with no reader to claim a letter first, its shape must say it more plainly
LEAD = 0.02      # ... and more than any other letter of its script, by this much
MAX_GLYPHS = 80  # glyphs named in one font
DOT_LOW, DOT_HIGH = 0.5, 2.0   # dots weigh about as much as the letter's (one dot against two is 2x)
PLACE = 0.1      # the glyph's top and bottom (em, from the baseline) within this of the letter's
REFS = ["arial.ttf", "times.ttf", "tahoma.ttf", "segoeui.ttf", "trado.ttf", "majalla.ttf",
        "simpo.ttf", "arialbd.ttf", "timesbd.ttf", "tahomabd.ttf"]
ARABIC_POOL = ([chr(c) for c in range(0x0621, 0x063B)] + [chr(c) for c in range(0x0641, 0x064B)]
               + ["لا", "لأ", "لإ", "لآ"] + [chr(c) for c in range(0x0660, 0x066A)])
LATIN_POOL = ([chr(c) for c in range(0x41, 0x5B)] + [chr(c) for c in range(0x61, 0x7B)]
              + [chr(c) for c in range(0x30, 0x3A)] + list(r".,:;-_/\()[]%+=&@#'!*^<>|~$") + ['"'])

class _Flat:
    """A fontTools pen that flattens outlines to polygons, in font units."""

    def __init__(self, glyphset):
        from fontTools.pens.basePen import BasePen

        class Pen(BasePen):
            def __init__(pen):
                BasePen.__init__(pen, glyphset)
                pen.contours, pen.cur = [], []

            def _moveTo(pen, p):
                pen.cur = [p]

            def _lineTo(pen, p):
                pen.cur.append(p)

            def _curveToOne(pen, p1, p2, p3):
                p0 = pen.cur[-1]
                for i in range(1, 9):
                    t = i / 8
                    pen.cur.append(tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                                         for a, b, c, d in zip(p0, p1, p2, p3)))

            def _qCurveToOne(pen, p1, p2):
                p0 = pen.cur[-1]
                for i in range(1, 7):
                    t = i / 6
                    pen.cur.append(tuple((1 - t) ** 2 * a + 2 * (1 - t) * t * b + t * t * c for a, b, c in zip(p0, p1, p2)))

            def _closePath(pen):
                if len(pen.cur) > 2:
                    pen.contours.append(pen.cur)
                pen.cur = []

            _endPath = _closePath
        self.pen = Pen()


def crop_ink(mask):
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return None
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def glyph_mask(tt, gid, px=PX):
    """The glyph's own outline filled (even-odd), cropped to its ink, with where its ink sits:
    (bool array, top, bottom) in em above the baseline, or None."""
    try:
        order = tt.getGlyphOrder()
        gs = tt.getGlyphSet()
        flat = _Flat(gs)
        gs[order[gid]].draw(flat.pen)
        contours = flat.pen.contours
    except Exception:
        return None
    if not contours:
        return None
    k = px / float(tt["head"].unitsPerEm)
    xs = [x for c in contours for x, _y in c]
    ys = [y for c in contours for _x, y in c]
    x0, y1 = min(xs), max(ys)
    w = int((max(xs) - x0) * k) + 4
    h = int((y1 - min(ys)) * k) + 4
    if w < 2 or h < 2 or w > 20 * px or h > 20 * px:
        return None
    out = np.zeros((h, w), bool)
    for c in contours:
        img = Image.new("1", (w, h), 0)
        ImageDraw.Draw(img).polygon([((x - x0) * k + 2, (y1 - y) * k + 2) for x, y in c], fill=1)
        out ^= np.array(img, bool)
    m = crop_ink(out)
    upm = float(tt["head"].unitsPerEm)
    return None if m is None else (m, y1 / upm, min(ys) / upm)


def marks(mask):
    """Separate marks of a glyph (its body and its dots), specks under 2% of the ink left out."""
    n, _lab, sts, _c = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    total = max(1, int(mask.sum()))
    return sum(1 for i in range(1, n) if sts[i][4] >= 0.02 * total)


def dots(mask):
    """The marks beside a letter's body (dots, hamza), as (count above, count below, ink above,
    ink below) in pixels at PX per em: what tells ب from ي and ت from ث."""
    n, lab, sts, cen = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    total = max(1, int(mask.sum()))
    parts = [i for i in range(1, n) if sts[i][4] >= 0.02 * total]
    if len(parts) < 2:
        return 0, 0, 0, 0
    body = max(parts, key=lambda i: sts[i][4])
    mid = sts[body][1] + sts[body][3] / 2
    up = [i for i in parts if i != body and cen[i][1] < mid]
    down = [i for i in parts if i != body and cen[i][1] >= mid]
    import rebuild
    t2 = max(1.0, rebuild.thickness(lab == body)) ** 2   # weighed by the stroke: bold dots are bigger
    return len(up), len(down), sum(sts[i][4] for i in up) / t2, sum(sts[i][4] for i in down) / t2


def same_dots(a, b):
    """The dots sit on the same sides with about as much ink (two dots printed as one mark,
    as some fonts do, still weigh as two)."""
    for k in (2, 3):
        if (a[k] > 0) != (b[k] > 0):
            return False
        if a[k] and not DOT_LOW <= a[k] / b[k] <= DOT_HIGH:
            return False
    return True


_faces, _refs = {}, {}


def _face(file):
    if file not in _faces:
        try:
            _faces[file] = ImageFont.truetype(str(places.font(file)), PX)
        except Exception:
            _faces[file] = None
    return _faces[file]


def forms_of(text):
    """The characters that draw `text`: itself, and each joining form of an Arabic letter."""
    import font_rescue
    out = [text] if len(text) == 1 else []
    for form in ("isolated", "initial", "medial", "final"):
        cp = font_rescue.presentation(text, form)
        if cp and chr(cp) not in out:
            out.append(chr(cp))
    return out


def references(text):
    """The letter drawn in the reference fonts, every form: [bool masks]."""
    if text not in _refs:
        got = []
        for file in REFS:
            face = _face(file)
            if face is None:
                continue
            for ch in forms_of(text):
                try:
                    img = Image.new("L", (4 * PX, 3 * PX), 0)
                    base = 2 * PX
                    ImageDraw.Draw(img).text((PX // 2, base), ch, font=face, fill=255, anchor="ls")
                    a = np.array(img) > 127
                    m = crop_ink(a)
                    rows = np.nonzero(a.any(1))[0]
                except Exception:
                    m = None
                # a font without the letter draws its "missing" box: a box has one mark and
                # fills its frame's edges; skip what looks like one
                if m is not None and m.shape[0] > 3 and not _is_box(m):
                    got.append((m, (base - rows.min()) / PX, (base - rows.max() - 1) / PX, dots(m)))
        _refs[text] = got
    return _refs[text]


def _is_box(m):
    """The hollow box a font draws for a letter it lacks (a solid bar, a hyphen, is not one)."""
    edge = np.concatenate([m[0], m[-1], m[:, 0], m[:, -1]])
    inner = m[2:-2, 2:-2]
    return marks(m) == 1 and edge.mean() > 0.9 and inner.size > 0 and inner.mean() < 0.5


def score(glyph, text):
    """How much the glyph looks like the letter (0-1), over the reference drawings whose ink
    sits where the glyph's does (so "o" is not "O", "." not "-"); None if none does."""
    import rebuild
    mask, top, bottom = glyph
    mine = dots(mask)
    best = None
    for ref, rtop, rbottom, rdots in references(text):
        if abs(rtop - top) > PLACE or abs(rbottom - bottom) > PLACE or not same_dots(mine, rdots):
            continue
        # with a margin of paper: a solid mark (a dot, a bar) has no contrast of its own
        v = rebuild.likeness(np.pad(mask, 3), np.pad(ref, 3))
        if v is not None and (best is None or v > best):
            best = v
    return best


def verify(glyph, text):
    """Is `text` what the glyph draws, by its shape? glyph: (mask, top, bottom) from
    glyph_mask. (see the module's note)"""
    import rebuild
    mask = glyph[0]
    pool = ARABIC_POOL if rebuild.ARABIC_LETTER.search(text) or "\u0660" <= text[0] <= "\u0669" else LATIN_POOL
    if text not in pool:
        return False
    mine = score(glyph, text)
    if mine is None or mine < MIN_LIKE:
        return False
    if not any(marks(r) == marks(mask) for r, _t, _b, _d in references(text)):
        return False
    for other in pool:
        if other != text:
            s = score(glyph, other)
            if s is not None and s > mine - LEAD:
                return False
    return True


def spaces(tt, gids):
    """{gid: " "} for glyphs that draw nothing and move the pen (a space): told by code alone,
    with no model, so offline too."""
    out = {}
    try:
        order, upm = tt.getGlyphOrder(), float(tt["head"].unitsPerEm)
        gs = tt.getGlyphSet()
        for g in gids:
            flat = _Flat(gs)
            gs[order[g]].draw(flat.pen)
            if not flat.pen.contours and 0.15 * upm <= tt["hmtx"][order[g]][0] <= 1.2 * upm:
                out[g] = " "
    except Exception:
        pass
    return out


def name(tt, gids):
    """gids: [gid] of glyphs nothing else could name. Returns {gid: text} for those whose shape says
    which letter they draw; a glyph two letters fit stays unnamed."""
    out = {}
    try:
        for g in list(dict.fromkeys(gids))[:MAX_GLYPHS]:
            m = glyph_mask(tt, g)
            if m is None:
                continue
            scored = sorted(((v, t) for t in ARABIC_POOL + LATIN_POOL if (v := score(m, t)) is not None), reverse=True)
            if scored and scored[0][0] >= SURE and (len(scored) < 2 or scored[0][0] - scored[1][0] >= CLEAR) \
                    and verify(m, scored[0][1]):
                out[g] = scored[0][1]
    except Exception:
        return out
    return out
