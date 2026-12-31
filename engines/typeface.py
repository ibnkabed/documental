"""Which typeface is this print set in? Told from its shape alone, on this machine (in place
of asking a model): the words are drawn in every face at hand and the drawings are laid over the print.

The faces are the app's library (fonts\\) and the fonts installed on this machine. Drawing goes through
HarfBuzz, so Arabic is joined as the face itself joins it.
"""
import functools
import json
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import places

HERE = Path(__file__).resolve().parent
LIBRARY = HERE.parent / "fonts"
ARABIC = re.compile("[؀-ۿݐ-ݿ]")
SYMBOLS = re.compile(r"wingding|webding|symbol|marlett|emoji|mdl2|fluent|icon|holomdl|barcode", re.I)


@dataclass(frozen=True)
class Face:
    path: str
    index: int
    family: str
    bold: bool
    italic: bool
    arabic: bool
    latin: bool
    ours: bool      # from the app's library: an open licence, so it may go whole into a file


def _describe(path, ours):
    from fontTools.ttLib import TTCollection, TTFont
    path = str(path)
    if path.lower().endswith((".ttc", ".otc")):
        fonts = TTCollection(path, lazy=True).fonts
    else:
        fonts = [TTFont(path, lazy=True)]
    out = []
    for i, tt in enumerate(fonts):
        name = tt["name"]
        family = name.getDebugName(16) or name.getDebugName(1) or Path(path).stem
        style = (name.getDebugName(17) or name.getDebugName(2) or "").lower()
        os2 = tt["OS/2"] if "OS/2" in tt else None
        cmap = tt.getBestCmap() or {}
        out.append(Face(path, i, family, bool(os2 and os2.usWeightClass >= 600) or "bold" in style,
                        "italic" in style or "oblique" in style, all(c in cmap for c in (0x627, 0x628, 0x646)),
                        all(c in cmap for c in (0x41, 0x61, 0x7A)), ours))
    return out


DESCRIBED = "faces.json"     # in the library itself, written when the app is built: a first file waits for none of it


def describe_library():
    """The library's faces described once and kept beside it, so no computer of a user does it."""
    out = {f"{f.parent.name}/{f.name}|{f.stat().st_size}": [list(x.__dict__.values())[2:] for x in _describe(f, True)] for f in sorted(LIBRARY.glob("*/*.ttf"))}
    (LIBRARY / DESCRIBED).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return len(out)


def _cache():
    import suite
    return suite.data_dir() / "faces.json"


@functools.lru_cache(maxsize=1)
def faces():
    """Every face at hand, described once and kept until its folder changes."""
    files = [(f, True) for f in LIBRARY.glob("*/*.ttf")]
    files += [(f, False) for d in places.font_folders() for f in d.glob("*.*") if f.suffix.lower() in (".ttf", ".otf", ".ttc")]
    files = [(f, o) for f, o in files if not SYMBOLS.search(f.name) and not re.match(r"PF[A-Za-z0-9]+[0-9a-f]{8}\.ttf$|PF-", f.name)]
    known = {}
    try:
        known = json.loads(_cache().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        carried = json.loads((LIBRARY / DESCRIBED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        carried = {}
    out, fresh, changed = [], {}, False
    for f, ours in files:
        st = f.stat()
        told = carried.get(f"{f.parent.name}/{f.name}|{st.st_size}") if ours else None
        if told is not None:
            out += [Face(str(f), i, *v) for i, v in enumerate(told)]
            continue
        key = f"{f}|{int(st.st_mtime)}|{st.st_size}"
        if key not in known:
            changed = True
            try:
                known[key] = [list(x.__dict__.values()) for x in _describe(f, ours)]
            except Exception:   # noqa: BLE001 - a face that cannot be read is no candidate
                known[key] = []
        fresh[key] = known[key]
        out += [Face(*v) for v in known[key]]
    if changed or len(fresh) != len(known):
        try:
            _cache().parent.mkdir(parents=True, exist_ok=True)
            _cache().write_text(json.dumps(fresh), encoding="utf-8")
        except OSError:
            pass
    return [f for f in out if not SYMBOLS.search(f.family)]


@functools.lru_cache(maxsize=2048)
def _hb(path, index):
    import uharfbuzz as hb
    return hb.Font(hb.Face(hb.Blob.from_file_path(path), index))


class _Pen:
    def __init__(self, steps=6):
        self.contours, self.at, self.off, self.steps = [], (0, 0), (0, 0), steps


def _outlines():
    import uharfbuzz as hb
    f = hb.DrawFuncs()

    def move(x, y, p):
        p.contours.append([(x + p.off[0], y + p.off[1])])
        p.at = (x, y)

    def line(x, y, p):
        p.contours[-1].append((x + p.off[0], y + p.off[1]))
        p.at = (x, y)

    def cubic(ax, ay, bx, by, x, y, p):
        (sx, sy), (ox, oy) = p.at, p.off
        n = p.steps + 2
        for i in range(1, n + 1):
            t = i / n
            u = 1 - t
            p.contours[-1].append((u**3 * sx + 3 * u * u * t * ax + 3 * u * t * t * bx + t**3 * x + ox,
                                   u**3 * sy + 3 * u * u * t * ay + 3 * u * t * t * by + t**3 * y + oy))
        p.at = (x, y)

    def quad(ax, ay, x, y, p):
        (sx, sy), (ox, oy) = p.at, p.off
        n = p.steps
        for i in range(1, n + 1):
            t = i / n
            u = 1 - t
            p.contours[-1].append((u * u * sx + 2 * u * t * ax + t * t * x + ox, u * u * sy + 2 * u * t * ay + t * t * y + oy))
        p.at = (x, y)
    f.set_move_to_func(move)
    f.set_line_to_func(line)
    f.set_cubic_to_func(cubic)
    f.set_quadratic_to_func(quad)
    f.set_close_path_func(lambda p: None)
    return f


@functools.lru_cache(maxsize=1)
def _funcs():
    return _outlines()


def runs(text):
    """The text's runs in the order they stand on the line: [(text, right to left)]."""
    if not ARABIC.search(text):
        return [(text, False)]
    parts = [p for p in re.findall(r"[A-Za-zÀ-ɏ0-9][A-Za-zÀ-ɏ0-9 .,:/@%&+#_()'\"-]*[A-Za-zÀ-ɏ0-9%)]|[A-Za-zÀ-ɏ0-9]"
                               r"|[^A-Za-zÀ-ɏ0-9]+", text) if p]
    first = next((c for c in text if c.isalpha()), "ا")
    out = [(p, bool(not re.match("[A-Za-zÀ-ɏ0-9]", p))) for p in parts]
    return out[::-1] if ARABIC.match(first) else out


def _shaped(face, text):
    """The text's letters where the face puts them: [(glyph, x, y)], the advance, and how many it lacks."""
    import uharfbuzz as hb
    font = _hb(face.path, face.index)
    out, x, missing = [], 0, 0
    for part, rtl in runs(text):
        buf = hb.Buffer()
        buf.add_str(part)
        buf.direction = "rtl" if rtl else "ltr"
        buf.script = "Arab" if ARABIC.search(part) else "Latn"
        buf.language = "ar" if ARABIC.search(part) else "en"
        hb.shape(font, buf)
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
            missing += info.codepoint == 0
            out.append((info.codepoint, x + pos.x_offset, pos.y_offset))
            x += pos.x_advance
    return out, x, missing


def shape(face, text):
    """Width over height of the text's ink in this face, without drawing it; None when it lacks a letter."""
    font = _hb(face.path, face.index)
    glyphs, _adv, missing = _shaped(face, text)
    boxes = [(x + e.x_bearing, y + e.y_bearing, x + e.x_bearing + e.width, y + e.y_bearing + e.height)
             for g, x, y in glyphs if (e := font.get_glyph_extents(g)) is not None and e.width]
    if missing or not boxes:
        return None
    a = np.array(boxes, float)
    w, h = a[:, 2].max() - a[:, 0].min(), a[:, 1].max() - a[:, 3].min()
    return w / h if h > 0 else None


def outline(face, text, steps=6):
    """The text's outlines in font units and its advance: ([contours], advance, units per em, lacking)."""
    font = _hb(face.path, face.index)
    glyphs, x, missing = _shaped(face, text)
    pen = _Pen(steps)
    for g, gx, gy in glyphs:
        pen.off = (gx, gy)
        font.draw_glyph(g, _funcs(), pen)
    return pen.contours, x, font.face.upem, missing


def draw(face, text, size, slant=0.0, room=4, quick=False):
    """The text in this face at `size` pixels an em: (coverage 0..255, x of its start, y of its baseline)
    in the drawing's own pixels, or None when the face lacks a letter."""
    contours, _adv, upem, missing = outline(face, text, 3 if quick else 6)
    if missing or not contours:
        return None
    k, fine = size / upem, 16
    pts = [np.array(c, np.float64) * k for c in contours if len(c) > 2]
    if slant:
        for p in pts:
            p[:, 0] += slant * p[:, 1]
    if not pts:
        return None
    every = np.concatenate(pts)
    left, top = np.floor(every[:, 0].min()) - room, np.floor(-every[:, 1].max()) - room
    w = int(np.ceil(every[:, 0].max()) - left) + room
    h = int(np.ceil(-every[:, 1].min()) - top) + room
    if w <= 0 or h <= 0 or w * h > 60_000_000:
        return None
    if not quick:
        return _filled(pts, left, top, w, h), -left, -top
    over = 4 if size < 200 else 2   # drawn finer, then averaged: smooth edges
    big = np.zeros((h * over, w * over), np.uint8)
    polys = [np.round(np.stack([(p[:, 0] - left) * over, (-p[:, 1] - top) * over], 1) * fine).astype(np.int32) for p in pts]
    # outlines may overlap (joined Arabic letters): each direction is filled, holes taken out
    solid, hole = [], []
    total = [cv2.contourArea(p, oriented=True) for p in polys]
    main = np.sign(total[int(np.argmax(np.abs(total)))]) or 1
    for p, a in zip(polys, total):
        (solid if np.sign(a) == main else hole).append(p)
    for p in solid:
        cv2.fillPoly(big, [p], 255, lineType=cv2.LINE_AA, shift=4)
    for p in hole:
        cv2.fillPoly(big, [p], 0, lineType=cv2.LINE_AA, shift=4)
    return cv2.resize(big, (w, h), interpolation=cv2.INTER_AREA), -left, -top


def _filled(pts, left, top, w, h):
    """The outlines filled as a printer fills them, also where one runs over itself (the joins of n and m
    in many families, joined Arabic): coverage 0..255."""
    import pymupdf
    path = []
    for p in pts:
        xy = np.round(p - (left, 0) + (0, h + top), 3)   # the page counts up from its foot
        path.append(f"{xy[0][0]} {xy[0][1]} m " + " ".join(f"{x} {y} l" for x, y in xy[1:]) + " h")
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((0, 0), " ")
    doc.update_stream(page.get_contents()[0], (" ".join(path) + " f").encode())
    pix = page.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False)
    return 255 - np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:h, :w]


def ink(face, text, size=64, quick=False):
    got = draw(face, text, size, quick=quick)
    if got is None:
        return None
    a = got[0] > 110
    ys, xs = np.nonzero(a)
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(xs) else None


def nearest(print_ink, text, top=5, bold=None, open_only=False, families=None):
    """The faces most like a printed text: [(likeness 0-1, Face)], best first, one of each family.
    print_ink: a bool picture of the ink alone, cropped to it."""
    import rebuild
    arabic = bool(ARABIC.search(text))
    latin = bool(re.search("[A-Za-z]", text))
    scored = []
    small = print_ink
    if small.shape[0] > 64:   # small enough to try a thousand faces in seconds
        k = 64 / small.shape[0]
        small = cv2.resize(small.astype(np.float32), (max(4, round(small.shape[1] * k)), 64), interpolation=cv2.INTER_AREA) > 0.5
    tries = []
    for f in faces():
        if (arabic and not f.arabic) or (latin and not f.latin) or (open_only and not f.ours):
            continue
        if (bold is not None and f.bold != bold) or (families and f.family not in families):
            continue
        try:
            wide = shape(f, text)
        except Exception:   # noqa: BLE001 - a broken face is no candidate
            continue
        if wide:   # what its proportions alone leave possible (rebuild.likeness), with the drawing's rounding allowed
            tries.append((float(np.exp(-2.0 * max(0.0, abs(np.log(wide / (small.shape[1] / small.shape[0]))) - 0.03))), f))
    tries.sort(key=lambda t: -t[0])
    best = {}   # each family's best so far; the rest are drawn only while they could still enter the first ones
    for most, f in tries:
        if len(best) >= top and most <= sorted(best.values())[-top]:
            break
        try:
            drawn = ink(f, text, 48, quick=True)
        except Exception:   # noqa: BLE001 - a broken face is no candidate
            continue
        v = rebuild.likeness(small, drawn) if drawn is not None else None
        if v is None:
            continue
        a = rebuild.thickness(rebuild.at_height(drawn, small.shape[0]))
        v *= float(np.exp(-0.35 * abs(np.log(max(a, 0.1) / max(rebuild.thickness(small), 0.1)))))
        scored.append((v, f))
        best[f.family] = max(v, best.get(f.family, 0.0))
    scored.sort(key=lambda s: -s[0])
    out, seen = [], set()
    for v, f in scored:
        if f.family not in seen:
            seen.add(f.family)
            out.append((v, f))
        if len(out) == top:
            break
    return out
