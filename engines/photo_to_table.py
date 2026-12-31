"""Turn a phone photo of a paper document into a clean A4 PDF, like a flatbed scan.

The sheet is found and flattened to A4, straightened, its lighting evened out, the paper
pushed to white and the ink to black (colour kept where the print is coloured), and specks
removed. Nothing is re-typed, so the layout and every value stay exactly as printed.
Which way is up is decided locally (RapidOCR); no network and no AI model are used.

Usage: python -X utf8 photo_to_table.py photo.jpg [--no-open]
Writes "<name> - clean.pdf" next to the photo. The photo is never modified.
"""
import functools
import io
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))  # image_open (-I drops the script folder)
import image_open  # noqa: E402
from words import say  # noqa: E402

PAGE_W, PAGE_H = 1654, 2339          # A4 at 200 dpi
SHEET_MARGIN = 90                     # the sheet is mapped this far inside the page (px, ~11 mm,
                                      # room for print near its edge when the bend is undone)
EDGE = SHEET_MARGIN - 10              # page border (px) blanked: outside the sheet only
MAX_BEND = 60                         # largest paper-bend correction (px, about 7.5 mm)


ROTATIONS = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


@functools.lru_cache(maxsize=1)
def rapid_reader():
    """RapidOCR, loaded once for the whole run, on six cores at most. By default it splits each
    reading over every core and waits for the slowest, so other work on the machine made it
    three times slower (7.5 s against 2.4 for one page, read the same)."""
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=min(6, os.cpu_count() or 1))


def upright_turn(img):
    """Clockwise turn (0/90/180/270) that makes the text read upright, decided locally.

    1. Lines of text are found; if most are taller than wide the page lies sideways.
       (The reader itself cannot tell: it turns tall lines upright before reading them.)
    2. Of the two turns left, the one whose text is read more confidently wins: upside-down
       text reads as low-confidence noise (on the test photo 445 against 4)."""
    h, w = img.shape[:2]
    k = 1400 / max(h, w)
    small = cv2.resize(img, (int(w * k), int(h * k)))
    eng = rapid_reader()
    boxes, _ = eng(small, use_det=True, use_cls=False, use_rec=False)
    wide = tall = 0
    for quad in boxes or []:
        q = np.array(quad)
        bw, bh = q[:, 0].max() - q[:, 0].min(), q[:, 1].max() - q[:, 1].min()
        if bw > 1.5 * bh:
            wide += 1
        elif bh > 1.5 * bw:
            tall += 1
    candidates = (90, 270) if tall > wide else (0, 180)

    def score(turn):
        view = cv2.rotate(small, ROTATIONS[turn]) if turn else small
        res, _ = eng(view, use_cls=False)
        return sum(len(text) * float(conf) ** 2 for _box, text, conf in res or [])

    a, b = candidates
    return a if score(a) >= score(b) else b


def load_upright(path):
    img = np.array(image_open.open_image(path).convert("RGB"))[:, :, ::-1].copy()
    turn = upright_turn(img)
    return (cv2.rotate(img, ROTATIONS[turn]) if turn else img), turn


def flatten_sheet(img):
    """Find the paper (largest bright quadrilateral) and warp it to an A4 page."""
    h, w = img.shape[:2]
    k = max(1, max(h, w) // 1000)
    small = cv2.resize(img, (w // k, h // k))
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (7, 7), 0)
    _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.3 * small.shape[0] * small.shape[1]:
        # no clear sheet edge (a scan or a tight crop): the whole photo is the page
        H = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]),
                                        np.float32([[0, 0], [PAGE_W, 0], [PAGE_W, PAGE_H], [0, PAGE_H]]))
        return cv2.warpPerspective(img, H, (PAGE_W, PAGE_H)), H
    quad = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True).reshape(-1, 2)
    pts = (quad if len(quad) == 4 else cv2.boxPoints(cv2.minAreaRect(c))).astype(np.float32) * k
    s, df = pts.sum(1), np.diff(pts, axis=1).ravel()
    src = np.array([pts[np.argmin(s)], pts[np.argmin(df)], pts[np.argmax(s)], pts[np.argmax(df)]])
    # the sheet lands inside a margin, so print near its edge (a table's right border) stays
    # clear of the blanked page border; only what lies outside the sheet falls in it
    m = SHEET_MARGIN
    dst = np.array([[m, m], [PAGE_W - m, m], [PAGE_W - m, PAGE_H - m], [m, PAGE_H - m]], np.float32)
    H = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(img, H, (PAGE_W, PAGE_H), borderMode=cv2.BORDER_REPLICATE), H


def deskew(page):
    """Rotate by the median angle of long near-horizontal strokes (rules and text baselines)."""
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray[EDGE:-EDGE, EDGE:-EDGE], 50, 150)
    segs = cv2.HoughLinesP(edges, 1, np.pi / 720, 120, minLineLength=PAGE_W // 6, maxLineGap=10)
    angles = [np.degrees(np.arctan2(y2 - y1, x2 - x1)) for x1, y1, x2, y2 in segs.reshape(-1, 4)] \
        if segs is not None else []
    angles = [a for a in angles if abs(a) < 5]
    angle = float(np.median(angles)) if len(angles) >= 3 else 0.0
    M = cv2.getRotationMatrix2D((PAGE_W / 2, PAGE_H / 2), angle, 1.0)
    return cv2.warpAffine(page, M, (PAGE_W, PAGE_H), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255)), angle, M


def line_quads(page):
    res, _ = rapid_reader()(page, use_det=True, use_cls=False, use_rec=False)
    return [np.array(q, np.float64) for q in res or []]


def fit_field(samples, along):
    """Least-squares smooth displacement for curved lines.

    samples: [(line_id, x, y, observed, weight)], where `observed` is the coordinate that
    should be constant along the line (y for text lines, x for vertical rules). Fits
    observed = f(x, y) + c_line, with one free constant per line and f a cubic without
    terms in `along`'s cross-coordinate alone (those are what the constants absorb), so f
    is exactly the bend of the paper. Coordinates are scaled to [-1, 1]."""
    ids = sorted({s[0] for s in samples})
    col = {i: n for n, i in enumerate(ids)}
    u = np.array([(s[1] - PAGE_W / 2) / (PAGE_W / 2) for s in samples])
    v = np.array([(s[2] - PAGE_H / 2) / (PAGE_H / 2) for s in samples])
    obs = np.array([s[3] for s in samples])
    w = np.sqrt(np.array([s[4] for s in samples]))

    # beyond the measured lines the bend is held at its edge value, never extrapolated
    lo_u, hi_u, lo_v, hi_v = u.min(), u.max(), v.min(), v.max()

    def basis(u, v):
        u, v = np.clip(u, lo_u, hi_u), np.clip(v, lo_v, hi_v)
        a, b = (u, v) if along == "x" else (v, u)   # a runs along the line
        if along == "y":
            # vertical rules are few and short: only a lean that changes smoothly across the
            # page, or the fit shears the regions between them (text came out italic)
            return np.stack([a, a * b], 1)
        return np.stack([a, a * a, a ** 3, a * b, a * a * b, a * b * b, a ** 3 * b], 1)

    B = basis(u, v)
    C = np.zeros((len(samples), len(ids)))
    C[np.arange(len(samples)), [col[s[0]] for s in samples]] = 1
    A = np.hstack([B, C]) * w[:, None]
    keep = np.ones(len(samples), bool)
    for _ in range(2):  # refit once without outliers (a misread box, a slanted stamp)
        coef, *_ = np.linalg.lstsq(A[keep], obs[keep] * w[keep], rcond=None)
        resid = np.abs(np.hstack([B, C]) @ coef - obs)
        keep = resid < max(2.0, 3 * np.median(resid[keep]))
    poly = coef[:B.shape[1]]
    # a sheet held flat bends by a few millimetres; anything larger is a bad fit
    return lambda X, Y: np.clip(basis(((X - PAGE_W / 2) / (PAGE_W / 2)).ravel(),
                                      ((Y - PAGE_H / 2) / (PAGE_H / 2)).ravel()) @ poly, -MAX_BEND, MAX_BEND)


def dewarp(page):
    """Make every text line horizontal and every vertical rule vertical: fits the paper's
    bend from the detected text lines (and long vertical strokes) and remaps the page."""
    rows = []
    for i, q in enumerate(line_quads(page)):
        tl, tr, br, bl = q
        left, right = (tl + bl) / 2, (tr + br) / 2
        length, height = np.linalg.norm(right - left), np.linalg.norm(bl - tl)
        if length < 3 * height or length < 60:
            continue  # too short to tell its direction
        for t in np.linspace(0, 1, 9):
            p = left + (right - left) * t
            rows.append((i, p[0], p[1], p[1], length))
    # printed rules are the best evidence of the bend: long, thin and straight on paper, so
    # they weigh three times a text line of the same length
    hs, vs = rules(page)
    for j, pts in enumerate(hs):
        length = pts[-1][0] - pts[0][0]
        for x, y in pts[::3]:
            rows.append((100000 + j, x, y, y, 3 * length))
    if len(rows) < 40:
        return page, None
    fy = fit_field(rows, "x")
    cols = []
    for j, pts in enumerate(vs):
        length = pts[-1][1] - pts[0][1]
        for x, y in pts[::3]:
            cols.append((j, x, y, x, length))
    fx = fit_field(cols, "y") if len(vs) >= 2 else None

    Y, X = np.mgrid[0:PAGE_H, 0:PAGE_W].astype(np.float32)
    sy, sx = Y.copy(), X.copy()
    for _ in range(2):  # the field is fitted in photo coordinates: iterate to land on them
        sy = (Y.ravel() + fy(sx, sy)).reshape(Y.shape).astype(np.float32)
        if fx is not None:
            sx = (X.ravel() + fx(sx, sy)).reshape(X.shape).astype(np.float32)
    out = cv2.remap(page, sx, sy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    return out, (sx, sy)


def snap_fields(page, band=10.0, max_dev=8.0):
    """Local straightening of the printed rules a wrinkle still bends after dewarp().

    For every rule, its deviation from a straight line is measured along it; pixels within
    about `band` px of the rule are then shifted by that deviation, fading with distance, so
    the rule and what touches it come out straight. Shifts are a few pixels: glyph shapes do
    not change. Returns (dx, dy) fields on the 200-dpi page, to add to output coordinates."""
    hs, vs = rules(page)
    fields = []
    for group, horizontal in ((vs, False), (hs, True)):
        num = np.zeros((PAGE_H, PAGE_W), np.float32)
        den = np.zeros((PAGE_H, PAGE_W), np.float32)
        for pts in group:
            a = np.array(pts, np.float64)
            t, s = (a[:, 0], a[:, 1]) if horizontal else (a[:, 1], a[:, 0])
            k, c = np.polyfit(t, s, 1)
            dev = s - (k * t + c)
            if np.abs(dev).max() > max_dev or np.abs(dev).max() < 0.5:
                continue  # not a bent rule, or bent beyond a wrinkle: leave it
            tt = np.arange(int(t.min()), int(t.max()) + 1)
            d = np.interp(tt, t, dev)
            base = k * tt + c                                 # where the rule should be
            for off in range(-int(3 * band), int(3 * band) + 1):
                w = np.exp(-(off ** 2) / (2 * band ** 2)).astype(np.float32)
                across = np.round(base + off).astype(int)
                ok = (across >= 0) & (across < (PAGE_H if horizontal else PAGE_W))
                if horizontal:
                    num[across[ok], tt[ok]] += w * d[ok]; den[across[ok], tt[ok]] += w
                else:
                    num[tt[ok], across[ok]] += w * d[ok]; den[tt[ok], across[ok]] += w
        f = num / np.maximum(den, 1e-6) * np.clip(den, 0, 1)
        fields.append(cv2.GaussianBlur(f, (0, 0), 1.5))
    return fields[0], fields[1]   # dx (from vertical rules), dy (from horizontal rules)


def scan_resample(photo, H, M, maps, dpi=300, snap=None):
    """The final page, taken from the photo in one resampling: every step before only
    measured (sheet outline H, tilt M, bend maps), and resampling once keeps the photo's
    sharpness. Returns the page at `dpi` (A4)."""
    k = dpi / 200.0
    W3, H3 = int(round(PAGE_W * k)), int(round(PAGE_H * k))
    Y, X = np.mgrid[0:H3, 0:W3].astype(np.float32)
    # the margin is only room for the work: the sheet itself fills the finished A4 page,
    # edge to edge, as a scanner gives it (the margin made the paper look shrunken)
    m = SHEET_MARGIN
    u = m + X * (PAGE_W - 2 * m) / W3                      # in the 200-dpi page
    v = m + Y * (PAGE_H - 2 * m) / H3
    if snap is not None:                                   # straighten wrinkled rules
        dx, dy = snap
        u, v = u + cv2.remap(dx, u, v, cv2.INTER_LINEAR), v + cv2.remap(dy, u, v, cv2.INTER_LINEAR)
    if maps is not None:                                   # undo the bend
        sx, sy = maps
        u, v = cv2.remap(sx, u, v, cv2.INTER_LINEAR), cv2.remap(sy, u, v, cv2.INTER_LINEAR)
    Mi = cv2.invertAffineTransform(M)                      # undo the tilt
    u, v = Mi[0, 0] * u + Mi[0, 1] * v + Mi[0, 2], Mi[1, 0] * u + Mi[1, 1] * v + Mi[1, 2]
    Hi = np.linalg.inv(H)                                  # back into the photo
    w = Hi[2, 0] * u + Hi[2, 1] * v + Hi[2, 2]
    px = ((Hi[0, 0] * u + Hi[0, 1] * v + Hi[0, 2]) / w).astype(np.float32)
    py = ((Hi[1, 0] * u + Hi[1, 1] * v + Hi[1, 2]) / w).astype(np.float32)
    return cv2.remap(photo, px, py, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)


def rules(page):
    """Printed rules (table borders, separators) as sampled centre lines:
    ([(x, y), ...] for each horizontal rule, [(x, y), ...] for each vertical rule)."""
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 41, 15)
    ink[:EDGE, :] = ink[-EDGE:, :] = 0
    ink[:, :EDGE] = ink[:, -EDGE:] = 0
    out = ([], [])
    for horizontal, kernel in ((True, (61, 1)), (False, (1, 61))):
        m = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, kernel))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(
            cv2.MORPH_RECT, (25, 3) if horizontal else (3, 25)))   # bridge small gaps
        n, labels, stats, _ = cv2.connectedComponentsWithStats(m)
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            long_side, thin_side = (w, h) if horizontal else (h, w)
            if long_side < (200 if horizontal else 120) or thin_side > 25:
                continue
            # printed rules are dark; the sheet's own edge and its shadow are grey
            if np.median(gray[y:y + h, x:x + w][labels[y:y + h, x:x + w] == i]) > 0.55 * np.percentile(gray, 70):
                continue
            ys, xs = np.nonzero(labels[y:y + h, x:x + w] == i)
            pts = []
            if horizontal:
                for cx in range(0, w, 10):
                    sel = ys[xs == cx]
                    if len(sel):
                        pts.append((x + cx, y + sel.mean()))
            else:
                for cy in range(0, h, 10):
                    sel = xs[ys == cy]
                    if len(sel):
                        pts.append((x + sel.mean(), y + cy))
            if len(pts) >= 10:
                out[0 if horizontal else 1].append(pts)
    return out


def rule_report(page):
    """How straight the printed rules are: the largest bow (px off the straight line through
    a rule's ends' fit) and the largest tilt (degrees) of horizontal and vertical rules."""
    hs, vs = rules(page)
    def stats(group, horizontal):
        bows, tilts = [], []
        for pts in group:
            a = np.array(pts)
            t, s = (a[:, 0], a[:, 1]) if horizontal else (a[:, 1], a[:, 0])
            k, c = np.polyfit(t, s, 1)
            bows.append(float(np.abs(s - (k * t + c)).max()))
            tilts.append(abs(float(np.degrees(np.arctan(k)))))
        return {"n": len(group), "bow_px": round(max(bows), 1) if bows else 0,
                "tilt_deg": round(max(tilts), 2) if tilts else 0}
    return {"horizontal": stats(hs, True), "vertical": stats(vs, False)}


def straightness(page):
    """Angles (degrees) of the long text lines: 0 means perfectly level."""
    out = []
    for q in line_quads(page):
        tl, tr, br, bl = q
        left, right = (tl + bl) / 2, (tr + br) / 2
        d = right - left
        if np.linalg.norm(d) > 200:
            out.append(float(np.degrees(np.arctan2(d[1], d[0]))))
    return out


def paper_background(page):
    """The paper alone, without ink: ink is masked out and filled from the paper around it,
    so dense text does not darken the estimate (that left grey-yellow halos round words)."""
    # the ink mask is found at full size so small marks (a colon, a dot) are masked too;
    # left in, they become part of the "paper" and are divided away
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 41, 8)
    ink = cv2.dilate(ink, np.ones((13, 13), np.uint8))
    small = cv2.resize(page, (PAGE_W // 4, PAGE_H // 4), interpolation=cv2.INTER_AREA)
    ink = cv2.resize(ink, (PAGE_W // 4, PAGE_H // 4), interpolation=cv2.INTER_AREA)
    ink = (ink > 0).astype(np.uint8) * 255
    bg = cv2.inpaint(small, ink, 7, cv2.INPAINT_TELEA)
    bg = cv2.GaussianBlur(bg, (0, 0), 6)
    return cv2.resize(bg, (PAGE_W, PAGE_H), interpolation=cv2.INTER_CUBIC)


def render(page, bg, opening=5):
    """Even out the lighting, paper to white, ink to black, keep real colour."""
    # dividing each channel by the paper also removes the yellow cast of a warm lamp
    norm = np.clip(page.astype(np.float32) / np.maximum(bg.astype(np.float32), 1) * 255, 0, 255)
    # below lo is ink, above hi is paper. hi stays high enough to keep faint print (a pale
    # colon, a light stamp): at 205 the colon after "Account No." faded
    lo, hi = 105.0, 218.0
    tone = (np.clip((norm - lo) / (hi - lo), 0, 1) ** 1.3 * 255).astype(np.uint8)
    out = cv2.cvtColor(cv2.cvtColor(tone, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    # colour only where the print itself is clearly coloured, never yellow-to-orange tints
    hsv = cv2.cvtColor(norm.astype(np.uint8), cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0]
    coloured = (hsv[:, :, 1] > 110) & (hsv[:, :, 2] < 235) & ~((hue >= 10) & (hue <= 40))
    coloured = cv2.morphologyEx(coloured.astype(np.uint8), cv2.MORPH_OPEN, np.ones((opening, opening), np.uint8)) > 0
    out[coloured] = tone[coloured]
    return out


def grey_regions(page, bg):
    """Printed grey areas (a stamp or photo printed in grey, shading): there most pixels are
    mid-grey, while text is black on white. On the prescription the stamp is 91% mid-grey
    in a 61 px window, a bold heading 26%, table text 9%. Returns a mask (200-dpi page)."""
    norm = cv2.cvtColor(np.clip(page.astype(np.float32) / np.maximum(bg.astype(np.float32), 1) * 255,
                                0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY)
    mid = ((norm > 100) & (norm < 225)).astype(np.float32)
    dense = (cv2.blur(mid, (61, 61)) > 0.55).astype(np.uint8)
    s = SHEET_MARGIN + 45                     # not the strip along the sheet's edge
    dense[:s, :] = dense[-s:, :] = 0
    dense[:, :s] = dense[:, -s:] = 0
    n, labels, stats, _ = cv2.connectedComponentsWithStats(dense)
    mask = np.zeros(dense.shape, np.uint8)
    for i in range(1, n):
        w, h = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        # a stamp or picture is broad both ways; a thin band is the sheet edge's shadow
        if stats[i, cv2.CC_STAT_AREA] > 5000 and min(w, h) >= 80:
            mask[labels == i] = 1
    return cv2.dilate(mask, np.ones((15, 15), np.uint8)) > 0


def soft_tone(page, bg):
    """Grey kept as grey: a gentle, linear curve (paper still turns white)."""
    norm = np.clip(page.astype(np.float32) / np.maximum(bg.astype(np.float32), 1) * 255, 0, 255)
    g = cv2.cvtColor(norm.astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)
    out = np.clip((g - 30.0) / (240.0 - 30.0), 0, 1) * 255
    return cv2.cvtColor(out.astype(np.uint8), cv2.COLOR_GRAY2BGR)


def scan(page200, page300):
    """The finished page at 300 dpi: what to erase is decided on the 200-dpi page (all the
    sizes below were measured there), and drawn on the 300-dpi one."""
    bg = paper_background(page200)
    out200, erase = clean(page200, bg)
    m = SHEET_MARGIN   # the finished page is the sheet alone (see scan_resample)
    size = (page300.shape[1], page300.shape[0])
    bg300 = cv2.resize(bg[m:PAGE_H - m, m:PAGE_W - m], size, interpolation=cv2.INTER_CUBIC)
    out = render(page300, bg300, opening=7)
    # printed grey (a stamp) keeps its own shade; the ink curve made it far too dark
    grey = cv2.resize(grey_regions(page200, bg)[m:PAGE_H - m, m:PAGE_W - m].astype(np.uint8), size,
                      interpolation=cv2.INTER_NEAREST) > 0
    out[grey] = soft_tone(page300, bg300)[grey]
    erase300 = cv2.resize(erase[m:PAGE_H - m, m:PAGE_W - m].astype(np.uint8), size,
                          interpolation=cv2.INTER_NEAREST) > 0
    out[erase300 & ~grey] = 255
    return out


def clean(page, bg=None):
    """Clean the 200-dpi page: returns it with specks and background removed, and the mask
    of what was removed (outside the protected print)."""
    bg = paper_background(page) if bg is None else bg
    out = render(page, bg)
    # specks: tiny dark blobs with no writing beside them on their row. The neighbourhood is
    # wide so a colon, a full stop or a decimal point next to its word is never taken
    # (a 15 px neighbourhood erased the colon after "Account No.")
    # every removal below only marks pixels in `erase`; nothing inside `protect` (detected
    # text lines and solid graphics such as the logo) is ever erased
    erase = np.zeros((PAGE_H, PAGE_W), bool)
    ink = (cv2.cvtColor(out, cv2.COLOR_BGR2GRAY) < 160).astype(np.uint8)
    # the margin outside the sheet is blanked anyway; left in, its background would join
    # every mark on the page into one cluster
    ink[:EDGE, :] = ink[-EDGE:, :] = 0
    ink[:, :EDGE] = ink[:, -EDGE:] = 0
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    near = cv2.dilate(ink, np.ones((21, 121), np.uint8))
    n2, labels2 = cv2.connectedComponents(near)
    sizes = np.bincount(labels2.ravel(), weights=ink.ravel())
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        alone = sizes[labels2[y + h // 2, x + w // 2]] <= area + 20
        # near the sheet's edge (curl, tear, dust) larger lone marks go too
        at_edge = min(x, y, PAGE_W - x - w, PAGE_H - y - h) < SHEET_MARGIN + 30
        if (area < 40 and sizes[labels2[y + h // 2, x + w // 2]] < 60) or (at_edge and alone and area < 400):
            erase |= labels == i
    # marks in the strip along the sheet's edge are the table it lay on, seen where the
    # paper curls (printers leave this strip empty); print_mask still guards real print
    # The strip is narrower at the sides: a printed line can start close to a side (the
    # dotted line above the letterhead begins 60 px in), while a curled top or bottom edge
    # shows the table, and its corner, up to 45 px in
    ends, sides = SHEET_MARGIN + 20, SHEET_MARGIN + 10   # 45 at the ends took a letterhead's R
    band = np.zeros((PAGE_H, PAGE_W), bool)
    band[:ends, :] = band[-ends:, :] = True
    band[:, :sides] = band[:, -sides:] = True
    # Only marks lying wholly inside the strip go. A mark that runs on into the sheet is
    # print: on a flat sheet the letterhead can start 4 mm from the edge ("RA" of RAYAN was
    # erased). Connectivity is on the pixels themselves, not widened, so table grain is not
    # chained to the print by specks
    nb, lb, sb, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    inside = np.zeros(nb, bool)
    for i in range(1, nb):
        x, y, w, h, _a = sb[i]
        inside[i] = (y + h <= ends or y >= PAGE_H - ends or x + w <= sides or x >= PAGE_W - sides)
    strip_erase = inside[lb] & (ink > 0)
    strip_erase = cv2.dilate(strip_erase.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    erase[:EDGE, :] = erase[-EDGE:, :] = True
    erase[:, :EDGE] = erase[:, -EDGE:] = True
    # background left inside the sheet outline (a curled edge, the table under it):
    # areas clearly darker than the paper on a coarse scale, connected to
    # the page border, are the surface the sheet lay on
    gray = cv2.blur(cv2.cvtColor(page, cv2.COLOR_BGR2GRAY), (25, 25)).astype(np.float32)
    # the paper's own level, from the middle of the sheet: the whole page can be mostly a
    # light background (a grey carpet was lighter than the paper and both rules below took
    # the sheet itself for background; "DIAGNOSIS" was erased)
    level = float(np.percentile(gray[PAGE_H // 4:3 * PAGE_H // 4, PAGE_W // 4:3 * PAGE_W // 4], 60))
    # region rules act only near the sheet's edge: a thin strip (about 4 mm) at the top and
    # bottom, where letterheads and footers are printed close to the edge (a shaded corner
    # took the R of "RAYAN"), and a wider one (about 10 mm) at the sides, where a curled
    # edge leaves the table under it and print rarely comes that close
    ends, sides = SHEET_MARGIN + 30, SHEET_MARGIN + 80

    outer = np.zeros((PAGE_H, PAGE_W), bool)
    outer[:ends, :] = outer[-ends:, :] = True
    outer[:, :sides] = outer[:, -sides:] = True

    def safe(mask):
        """Region rules act only near the sheet's edge, never on ink well inside it."""
        return mask & outer

    dark = (gray < 0.88 * level).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(dark)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if x <= 2 or y <= 2 or x + w >= PAGE_W - 2 or y + h >= PAGE_H - 2:
            erase |= safe(cv2.dilate((labels == i).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0)
    # and everything outside the sheet itself: the largest bright region, holes filled,
    # a little inside its edge (a curled edge leaves slivers of table and shadow there)
    bright = (gray > 0.80 * level).astype(np.uint8)
    bright = cv2.morphologyEx(bright, cv2.MORPH_OPEN, np.ones((15, 15), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(bright)
    if n > 1:
        big = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        sheet = (labels == big).astype(np.uint8)
        cnts, _ = cv2.findContours(sheet, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        sheet = np.zeros_like(sheet)
        cv2.drawContours(sheet, cnts, -1, 1, -1)
        sheet = cv2.erode(sheet, np.ones((7, 7), np.uint8))  # wider ate print near the edge
        if sheet.mean() > 0.7:  # trust it only when it is clearly the page
            erase |= safe(sheet == 0)
    # shadows of the sheet's own edge: thin grey bands hugging a page side
    band = EDGE + 25
    out_gray = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
    grey = (out_gray < 235).astype(np.uint8)
    grey[erase] = 0  # judge the bands as they will look after the border is blanked
    for kernel, is_side in (((31, 3), True), ((3, 31), False)):  # bridge gaps along the band
        n, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(grey, np.ones(kernel, np.uint8)))
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            side = is_side and (x < band or x + w > PAGE_W - band) and w <= 80 and h > 0.03 * PAGE_H
            end = not is_side and (y < band or y + h > PAGE_H - band) and h <= 40 and w > 0.03 * PAGE_W
            if not (side or end):
                continue
            # a shadow is grey; a black line along the edge is print (a box's border)
            here = (labels == i) & (grey > 0)
            if np.percentile(out_gray[here], 20) < 90:
                continue
            erase |= labels == i
    erase &= ~print_mask(page, out)
    # the strip rule above judges by extent, which already spares print; the shape-based
    # protection would keep table grain in rows there (it looks like writing)
    erase |= strip_erase
    out[erase] = 255
    return out, erase


def writing_like(ink):
    """Ink that looks like a line of writing, found by shape alone (the text detector can
    miss a word near the sheet's edge: "DIAGNOSIS" was erased there): three or more marks of
    letter height (8 to 60 px) side by side on one horizontal line. The grain of a wooden
    table runs in long streaks, a carpet's in scattered dots; neither forms such a row."""
    n, labels, stats, cent = cv2.connectedComponentsWithStats(ink)
    letters = np.zeros(ink.shape, np.uint8)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if 8 <= h <= 60 and w <= 3 * h and area >= 12:
            letters[labels == i] = 1
    rows = cv2.dilate(letters, np.ones((3, 25), np.uint8))       # join letters along a line
    m2, l2, st2, _ = cv2.connectedComponentsWithStats(rows)
    keep = np.zeros(ink.shape, np.uint8)
    for j in range(1, m2):
        x, y, w, h, _a = st2[j]
        if w >= 2.5 * h and h <= 70:
            members = np.unique(labels[(l2 == j) & (letters > 0)])
            if len(members) >= 3:
                keep[(l2 == j) & (ink > 0)] = 1
    return cv2.dilate(keep, np.ones((5, 5), np.uint8))


def print_mask(page, out):
    """What must survive cleaning: every detected text line, and solid dark graphics that do
    not touch the page border (logos, stamps). The edge-shadow rule once erased the whole
    letterhead and logo; this mask makes such a mistake impossible."""
    keep = np.zeros((PAGE_H, PAGE_W), np.uint8)
    for q in line_quads(page):
        x0, y0 = q.min(0)
        x1, y1 = q.max(0)
        if min(x0, y0, PAGE_W - x1, PAGE_H - y1) < EDGE + 15:
            continue  # "text" on the sheet's edge is the grain of the table it lay on
        cv2.fillPoly(keep, [q.astype(np.int32)], 1)
    keep = cv2.dilate(keep, np.ones((9, 9), np.uint8))
    ink = (cv2.cvtColor(out, cv2.COLOR_BGR2GRAY) < 140).astype(np.uint8)
    keep |= writing_like(ink)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(ink, np.ones((7, 7), np.uint8)))
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        touches = x <= EDGE + 5 or y <= EDGE + 5 or x + w >= PAGE_W - EDGE - 5 or y + h >= PAGE_H - EDGE - 5
        compact = min(w, h) > 40 and max(w, h) < 8 * min(w, h)  # a logo, not an edge shadow line
        if area > 1500 and compact and not touches:
            keep[labels == i] = 1
    return keep > 0


def photo_warnings(page, H, bg):
    """Reasons the photo cannot give a clear copy, in Arabic for the user (empty if fine).
    Limits measured on a good phone photo of a prescription: sharpness 1049 (a slight blur,
    sigma 1, drops it to 123), paper brightness 170, sheet 2800 px wide."""
    notes = []
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
    m = SHEET_MARGIN + 60
    sharp = cv2.Laplacian(gray[m:-m, m:-m], cv2.CV_64F).var()
    if sharp < 300:
        notes.append(say("The photo is shaken or out of focus, so small letters may not be read. Take it again with the phone held still."))
    if cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY).mean() < 110:
        notes.append(say("The photo is dark. Take it again in stronger light, daylight if you can."))
    Hi = np.linalg.inv(H)
    corners = cv2.perspectiveTransform(np.float32([[[SHEET_MARGIN, SHEET_MARGIN]], [[PAGE_W - SHEET_MARGIN, SHEET_MARGIN]]]), Hi)
    if np.linalg.norm(corners[1, 0] - corners[0, 0]) < 1400:
        notes.append(say("The paper is small in the photo. Move closer until it nearly fills the frame."))
    return notes


def to_pdf(page, out_pdf):
    doc = pymupdf.open()
    pg = doc.new_page(width=595.28, height=841.89)
    gray = len(page.shape) == 2 or np.allclose(page[:, :, 0], page[:, :, 2], atol=8)
    im = Image.fromarray(cv2.cvtColor(page, cv2.COLOR_BGR2RGB))
    if gray and not np.any(cv2.cvtColor(page, cv2.COLOR_BGR2HSV)[:, :, 1] > 70):
        im = im.convert("L")
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    pg.insert_image(pg.rect, stream=buf.getvalue())
    doc.set_metadata({"producer": "Documental", "title": Path(out_pdf).stem})
    doc.save(out_pdf, garbage=3, deflate=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    src = Path(args[0]).resolve()
    out_pdf = src.with_name(src.stem + " - clean.pdf")
    img, turn = load_upright(src)
    flat, H = flatten_sheet(img)
    page, angle, M = deskew(flat)
    report = {"pdf": str(out_pdf), "rotated": turn, "deskew_deg": round(angle, 2)}
    measure = "--measure" in sys.argv

    def angles(p):
        a = np.abs(straightness(p))
        return {"lines": len(a), "median": round(float(np.median(a)), 3), "max": round(float(a.max()), 3)}

    if measure:
        report["before_dewarp"] = angles(page)
        report["rules_before"] = rule_report(page)
    page, maps = dewarp(page)
    snap = snap_fields(page)
    if measure:
        report["after_dewarp"] = angles(page)
        report["rules_after"] = rule_report(page)
        # the 200-dpi page as the snap leaves it, to measure the rules once more
        Y, X = np.mgrid[0:PAGE_H, 0:PAGE_W].astype(np.float32)
        snapped = cv2.remap(page, X + snap[0], Y + snap[1], cv2.INTER_CUBIC, borderValue=(255, 255, 255))
        report["rules_snapped"] = rule_report(snapped)
    to_pdf(scan(page, scan_resample(img, H, M, maps, snap=snap)), str(out_pdf))
    print(json.dumps(report, ensure_ascii=False))
    for note in photo_warnings(page, H, paper_background(page)):
        print("WARN: " + note)
    print(f"-> {out_pdf}")


if __name__ == "__main__":
    main()
