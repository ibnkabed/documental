"""The page Visio and Draw files are drawn on: paths, pictures and blocks of text, each placed through a matrix,
set as a vector PDF by the app's own typesetter (documental.typeset). drawing_visio.py and drawing_odf.py fill it.

Everything is in points from the top left corner of the page. A matrix is (a, b, c, d, e, f): x' = a*x + c*y + e,
y' = b*x + d*y + f.
"""
import io
import math
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from page_writer import quoted
import places
from words import say

ARABIC = re.compile(r"[\u0590-\u08ff\ufb1d-\ufefc]")
LATIN = re.compile(r"[A-Za-z]")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m, n):
    """First n, then m."""
    a, b, c, d, e, f = m
    g, h, i, j, k, o = n
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j, a * k + c * o + e, b * k + d * o + f)


def at(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def shift(x, y):
    return (1.0, 0.0, 0.0, 1.0, x, y)


def turn(angle):
    """A turn by `angle` radians, clockwise on a page whose y goes down."""
    c, s = math.cos(angle), math.sin(angle)
    return (c, s, -s, c, 0.0, 0.0)


@dataclass
class Gradient:
    stops: list            # (place 0..1, (r, g, b, a))
    angle: float = 0.0     # degrees, 0 = left to right, 90 = top to bottom
    radial: bool = False
    centre: tuple = (0.5, 0.5)
    reach: float = 0.0     # a radial one's radius in shares of the shape; 0 reaches its far side


@dataclass
class Hatch:
    colour: tuple
    ground: tuple = None
    angles: tuple = (45,)
    gap: float = 5.0
    width: float = 0.6


@dataclass
class Pen:
    colour: tuple
    width: float = 0.75
    dash: tuple = ()       # lengths in points, drawn and left out by turns
    cap: str = "butt"
    join: str = "miter"
    start: tuple = None    # an arrow: (kind, length, width)
    end: tuple = None


@dataclass
class Run:
    text: str
    size: float = 10.0
    family: str = "Arial"
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    colour: tuple = (0, 0, 0, 1)
    raised: float = 0.0    # above the line in shares of the size; below it when negative
    back: tuple = None


@dataclass
class Para:
    runs: list = field(default_factory=list)
    align: str = "left"    # left, right, center, justify
    rtl: bool = None       # None: from its letters
    before: float = 0.0
    after: float = 0.0
    left: float = 0.0
    right: float = 0.0
    first: float = 0.0
    pitch: float = 0.0     # points from line to line; 0 takes `spread`
    spread: float = 1.17   # line to line in shares of the size
    bullet: str = ""
    size: float = 10.0     # of an empty line


def paint(c):
    r, g, b, a = (*c, 1) if len(c) == 3 else c
    return f'rgb({_byte(r)}, {_byte(g)}, {_byte(b)}, {_byte(a)})'


def _byte(v):
    return max(0, min(255, round(v * 255)))


def pt(v):
    return f"{v:.3f}pt" if math.isfinite(v) else "0pt"


# ---------- curves ----------

def arc(cx, cy, rx, ry, start, sweep, tilt=0.0):
    """Points of an elliptical arc as cubic pieces; angles in radians, in the plane's own direction."""
    out, n = [], max(1, math.ceil(abs(sweep) / (math.pi / 2) - 1e-9))
    step = sweep / n
    k = 4 / 3 * math.tan(step / 4)
    ct, st = math.cos(tilt), math.sin(tilt)

    def put(x, y):
        return cx + x * ct - y * st, cy + x * st + y * ct
    for i in range(n):
        a, b = start + i * step, start + (i + 1) * step
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        out.append(("C", *put(rx * (ca - k * sa), ry * (sa + k * ca)), *put(rx * (cb + k * sb), ry * (sb - k * cb)), *put(rx * cb, ry * sb)))
    return out


def ellipse(cx, cy, rx, ry, tilt=0.0):
    x, y = cx + rx * math.cos(tilt), cy + rx * math.sin(tilt)
    return [("M", x, y), *arc(cx, cy, rx, ry, 0, 2 * math.pi, tilt), ("Z",)]


def moved(m, path):
    out = []
    for step in path:
        flat = []
        for i in range(1, len(step), 2):
            flat += at(m, step[i], step[i + 1])
        out.append((step[0], *flat))
    return out


def rounded(path, radius):
    """The same path with the corners between its straight lines turned into curves."""
    if radius <= 0:
        return path
    out = []
    for piece in _pieces(path):
        closed = piece[-1][0] == "Z"
        body = piece[:-1] if closed else piece
        if any(s[0] == "C" for s in body) or len(body) < 3:
            out += piece
            continue
        points = [s[1:] for s in body]
        if math.dist(points[0], points[-1]) < 1e-6:
            points.pop()
            closed = True
        n = len(points)
        new = []
        for i, p in enumerate(points):
            if not closed and i in (0, n - 1):
                new.append(("L", *p))
                continue
            a, b = points[i - 1], points[(i + 1) % n]
            da, db = math.dist(p, a), math.dist(p, b)
            if min(da, db) < 1e-9:
                continue
            r = min(radius, da / 2, db / 2)
            p1 = tuple(p[j] + (a[j] - p[j]) * r / da for j in (0, 1))
            p2 = tuple(p[j] + (b[j] - p[j]) * r / db for j in (0, 1))
            k = 0.5523
            new += [("L", *p1), ("C", *(p1[j] + (p[j] - p1[j]) * k for j in (0, 1)), *(p2[j] + (p[j] - p2[j]) * k for j in (0, 1)), *p2)]
        if new:
            out += [("M", *new[0][-2:]), *new[1:]]
            if closed:
                out.append(("Z",))
    return out


def _pieces(path):
    piece = []
    for step in path:
        if step[0] == "M" and piece:
            yield piece
            piece = []
        piece.append(step)
    if piece:
        yield piece


def svg_path(d):
    """An SVG path's text as M, L, C and Z steps."""
    tokens = re.findall(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    out, i, word = [], 0, "M"
    x = y = sx = sy = 0.0
    last = None

    def take(n):
        nonlocal i
        got = [float(t) for t in tokens[i:i + n]]
        i += n
        if len(got) < n:
            raise ValueError("short path")
        return got
    while i < len(tokens):
        if tokens[i].isalpha():
            word = tokens[i]
            i += 1
            if word in "zZ":
                out.append(("Z",))
                x, y, last = sx, sy, None
                continue
        up, rel = word.upper(), word.islower()
        ox, oy = (x, y) if rel else (0.0, 0.0)
        ctrl = None
        if up == "M":
            a, b = take(2)
            x, y = a + ox, b + oy
            sx, sy = x, y
            out.append(("M", x, y))
            word = "l" if rel else "L"
        elif up in "LHV":
            if up == "L":
                a, b = take(2)
                x, y = a + ox, b + oy
            elif up == "H":
                x = take(1)[0] + ox
            else:
                y = take(1)[0] + oy
            out.append(("L", x, y))
        elif up in "CS":
            if up == "C":
                a, b = take(2)
                a, b = a + ox, b + oy
            else:
                a, b = (2 * x - last[1], 2 * y - last[2]) if last and last[0] == "C" else (x, y)
            c, d2, e, f = take(4)
            out.append(("C", a, b, c + ox, d2 + oy, e + ox, f + oy))
            ctrl = ("C", c + ox, d2 + oy)
            x, y = e + ox, f + oy
        elif up in "QT":
            if up == "Q":
                a, b = take(2)
                a, b = a + ox, b + oy
            else:
                a, b = (2 * x - last[1], 2 * y - last[2]) if last and last[0] == "Q" else (x, y)
            e, f = take(2)
            e, f = e + ox, f + oy
            out.append(("C", x + 2 / 3 * (a - x), y + 2 / 3 * (b - y), e + 2 / 3 * (a - e), f + 2 / 3 * (b - f), e, f))
            ctrl = ("Q", a, b)
            x, y = e, f
        elif up == "A":
            rx, ry, tilt, large, sweep, e, f = take(7)
            e, f = e + ox, f + oy
            out += _svg_arc(x, y, abs(rx), abs(ry), math.radians(tilt), large != 0, sweep != 0, e, f)
            x, y = e, f
        else:
            raise ValueError(f"path step {word}")
        last = ctrl
    return out


def _svg_arc(x1, y1, rx, ry, tilt, large, sweep, x2, y2):
    if rx < 1e-9 or ry < 1e-9 or math.dist((x1, y1), (x2, y2)) < 1e-9:
        return [("L", x2, y2)]
    c, s = math.cos(tilt), math.sin(tilt)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    px, py = c * dx + s * dy, -s * dx + c * dy
    big = math.sqrt(px * px / rx / rx + py * py / ry / ry)
    if big > 1:
        rx, ry = rx * big, ry * big
    under = max(0.0, (rx * rx * ry * ry - rx * rx * py * py - ry * ry * px * px) / (rx * rx * py * py + ry * ry * px * px))
    k = math.sqrt(under) * (-1 if large == sweep else 1)
    qx, qy = k * rx * py / ry, -k * ry * px / rx
    cx, cy = c * qx - s * qy + (x1 + x2) / 2, s * qx + c * qy + (y1 + y2) / 2
    a = math.atan2((py - qy) / ry, (px - qx) / rx)
    b = math.atan2((-py - qy) / ry, (-px - qx) / rx)
    go = b - a
    if sweep and go < 0:
        go += 2 * math.pi
    elif not sweep and go > 0:
        go -= 2 * math.pi
    return arc(cx, cy, rx, ry, a, go, tilt)


# ---------- Windows' own drawings ----------

def metafile(data, w, h):
    """An EMF picture `w` by `h` inches drawn by Windows at 300 dots an inch, clear where it draws nothing; None for another kind."""
    if data[:4] != b"\x01\0\0\0" or data[40:44] != b" EMF" or not places.WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes as wt

    import numpy as np
    from PIL import Image
    gdi = ctypes.WinDLL("gdi32")
    gdi.SetEnhMetaFileBits.restype = gdi.CreateCompatibleDC.restype = gdi.CreateDIBSection.restype = gdi.SelectObject.restype = wt.HANDLE
    gdi.SetEnhMetaFileBits.argtypes = [wt.UINT, ctypes.c_char_p]
    gdi.CreateCompatibleDC.argtypes = gdi.DeleteDC.argtypes = gdi.DeleteObject.argtypes = gdi.DeleteEnhMetaFile.argtypes = [wt.HANDLE]
    gdi.CreateDIBSection.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
    gdi.SelectObject.argtypes = [wt.HANDLE, wt.HANDLE]
    gdi.PlayEnhMetaFile.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.RECT)]
    k = min(1.0, 3000 / max(1.0, 300 * max(w, h)))
    wide, high = max(1, round(w * 300 * k)), max(1, round(h * 300 * k))
    picture = gdi.SetEnhMetaFileBits(len(data), data)
    if not picture:
        return None
    head = np.zeros(10, np.uint32)      # BITMAPINFOHEADER: 32 bits a pixel, from the top down
    head[0], head[1], head[2], head[3] = 40, wide, (-high) & 0xFFFFFFFF, 1 | 32 << 16
    seen = []
    dc = gdi.CreateCompatibleDC(None)
    try:
        for ground in (255, 0):
            bits = ctypes.c_void_p()
            sheet = gdi.CreateDIBSection(dc, head.ctypes.data, 0, ctypes.byref(bits), None, 0)
            if not sheet:
                return None
            had = gdi.SelectObject(dc, sheet)
            ctypes.memset(bits, ground, wide * high * 4)
            gdi.PlayEnhMetaFile(dc, picture, ctypes.byref(wt.RECT(0, 0, wide, high)))
            gdi.GdiFlush()
            seen.append(np.frombuffer(ctypes.string_at(bits, wide * high * 4), np.uint8).reshape(high, wide, 4)[..., 2::-1].astype(np.int32))
            gdi.SelectObject(dc, had)
            gdi.DeleteObject(sheet)
    finally:
        gdi.DeleteDC(dc)
        gdi.DeleteEnhMetaFile(picture)
    on_white, on_black = seen
    clear = np.clip((on_white - on_black).max(axis=2), 0, 255)      # what the ground shows through
    alpha = 255 - clear
    colour = np.where(alpha[..., None] > 0, on_black * 255 // np.maximum(alpha, 1)[..., None], 0)
    return Image.fromarray(np.dstack([np.clip(colour, 0, 255), alpha]).astype(np.uint8), "RGBA")


# ---------- the page ----------

class Canvas:
    def __init__(self, width, height):
        self.width, self.height = max(1.0, width), max(1.0, height)
        self.body = []
        self.files = []     # (name, bytes)
        self.lost = set()   # what could not be drawn, in the user's words

    # -- paths --

    def path(self, m, path, fill=None, pen=None, even_odd=True):
        path = [s for s in moved(m, path) if all(math.isfinite(v) for v in s[1:])]
        points = [s[i:i + 2] for s in path for i in range(1, len(s), 2)]
        if len(points) < 2 or not (fill or pen):
            return
        if pen and (pen.start or pen.end) and not any(s[0] == "Z" for s in path):
            path, heads = self._arrows(path, pen)
        else:
            heads = []
        x0, y0 = min(p[0] for p in points), min(p[1] for p in points)
        steps, start = [], None
        for s in path:
            spots = [f"({pt(s[i] - x0)}, {pt(s[i + 1] - y0)})" for i in range(1, len(s), 2)]
            if s[0] == "Z":
                steps.append('curve.close(mode: "straight")')
                if start:
                    steps.append(f"curve.move({start})")
            else:
                steps.append({"M": "curve.move", "L": "curve.line", "C": "curve.cubic"}[s[0]] + f"({', '.join(spots)})")
                if s[0] == "M":
                    start = spots[0]
        while steps and steps[-1].startswith("curve.move"):
            steps.pop()
        if not steps:
            return
        rule = "even-odd" if even_odd else "non-zero"
        room = (max(p[0] for p in points) - x0, max(p[1] for p in points) - y0)

        def put(inside, line):
            self.body.append(f'#place(top + left, dx: {pt(x0)}, dy: {pt(y0)}, curve(fill: {inside}, fill-rule: "{rule}", stroke: {line}, {", ".join(steps)}))')
        line = self._pen(pen) if pen else "none"
        if isinstance(fill, Hatch):
            if fill.ground:
                put(paint(fill.ground), "none")
            put(self._hatch(fill), line)
        else:
            put(self._fill(fill, room) if fill else "none", line)
        for shape, inside in heads:
            self.path(IDENTITY, shape, fill=pen.colour if inside else None, pen=None if inside else Pen(pen.colour, pen.width))

    @staticmethod
    def _fill(fill, room):
        if not isinstance(fill, Gradient):
            return paint(fill)
        if min(room) < 0.01:
            return paint(fill.stops[0][1])
        stops = sorted(fill.stops, key=lambda s: s[0])
        said = ", ".join(f"({paint(c)}, {max(0, min(1, p)) * 100:.2f}%)" for p, c in stops)
        if fill.radial:
            x, y = fill.centre
            return f"gradient.radial({said}, space: rgb, center: ({x * 100:.1f}%, {y * 100:.1f}%), radius: {(fill.reach or 0.5 + max(abs(x - 0.5), abs(y - 0.5))) * 100:.1f}%)"
        return f"gradient.linear({said}, space: rgb, angle: {fill.angle % 360:.2f}deg)"

    @staticmethod
    def _hatch(h):
        lines = []
        for angle in h.angles:
            a = angle % 180
            g = pt(h.gap)
            pen = f"stroke: {pt(h.width)} + {paint(h.colour)}"
            if a == 0:
                lines.append(f"#place(line(start: (0pt, 50%), end: (100%, 50%), {pen}))")
            elif a == 90:
                lines.append(f"#place(line(start: (50%, 0pt), end: (50%, 100%), {pen}))")
            elif a < 90:
                lines.append(f"#place(line(start: (0pt, 100%), end: (100%, 0pt), {pen}))")
            else:
                lines.append(f"#place(line(start: (0pt, 0pt), end: (100%, 100%), {pen}))")
        return f"tiling(size: ({g}, {g}))[{' '.join(lines)}]"

    @staticmethod
    def _pen(pen):
        said = f'paint: {paint(pen.colour)}, thickness: {pt(max(0.1, pen.width))}, cap: "{pen.cap}", join: "{pen.join}"'
        if pen.dash:
            dash = pen.dash if len(pen.dash) % 2 == 0 else pen.dash * 2
            said += f", dash: (array: ({', '.join(pt(max(0.05, d)) for d in dash)},), phase: 0pt)"
        return f"({said})"

    @staticmethod
    def _arrows(path, pen):
        """The path cut short under its arrow heads, and the heads: (shape, filled)."""
        heads, path = [], list(path)
        for arrow, last in ((pen.start, False), (pen.end, True)):
            if not arrow or len(path) < 2:
                continue
            kind, length, wide = arrow
            if last:
                tip, before = path[-1][-2:], path[-1][-4:-2] if path[-1][0] == "C" else path[-2][-2:]
                if math.dist(tip, before) < 1e-6 and len(path) > 2:
                    before = path[-2][-2:]
            else:
                tip, before = path[0][1:3], path[1][1:3]
                if math.dist(tip, before) < 1e-6:
                    before = path[1][-2:]
            far = math.dist(tip, before)
            if far < 1e-6:
                continue
            ux, uy = (before[0] - tip[0]) / far, (before[1] - tip[1]) / far

            def spot(along, aside, tip=tip, ux=ux, uy=uy):
                return tip[0] + ux * along - uy * aside, tip[1] + uy * along + ux * aside
            half, cut = wide / 2, 0.0
            if kind == "open":
                heads.append(([("M", *spot(length, half)), ("L", *tip), ("L", *spot(length, -half))], False))
            elif kind in ("round", "ring"):
                heads.append((ellipse(*spot(length / 2, 0), length / 2, length / 2), kind == "round"))
                cut = length if kind == "ring" else 0
            elif kind in ("diamond", "gem"):
                shape = [("M", *tip), ("L", *spot(length / 2, half)), ("L", *spot(length, 0)), ("L", *spot(length / 2, -half)), ("Z",)]
                heads.append((shape, kind == "diamond"))
                cut = length if kind == "gem" else length / 2
            elif kind == "bar":
                heads.append(([("M", *spot(0, half)), ("L", *spot(0, -half))], False))
            elif kind == "barb":
                heads.append(([("M", *tip), ("L", *spot(length, half)), ("L", *spot(length * 0.7, 0)), ("L", *spot(length, -half)), ("Z",)], True))
                cut = length * 0.7
            elif isinstance(kind, list):     # a shape of the file's own, its tip at 0,0 and its length and width 1
                heads.append(([(s[0], *(v for i in range(1, len(s), 2) for v in spot(s[i + 1] * length, s[i] * wide))) for s in kind], True))
                cut = length * 0.7
            else:
                heads.append(([("M", *tip), ("L", *spot(length, half)), ("L", *spot(length, -half)), ("Z",)], kind != "hollow"))
                cut = length * (1 if kind == "hollow" else 0.8)
            cut = min(cut, far * 0.95)
            end = spot(cut, 0)
            if last:
                path[-1] = (*path[-1][:-2], *end)
            else:
                path[0] = ("M", *end)
        return path, heads

    # -- pictures --

    def picture(self, m, w, h, data, crop=None):
        """A picture filling 0,0..w,h of the matrix. `crop`: the part shown, as shares left, top, right, bottom."""
        import pymupdf
        from PIL import Image
        kind = "jpg" if data[:3] == b"\xff\xd8\xff" else "png" if data[:4] == b"\x89PNG" else "gif" if data[:4] == b"GIF8" else ""
        if not kind and (b"<svg" in data[:4000]):
            kind = "svg"
        if kind != "svg" and (crop or not kind):
            try:
                im = metafile(data, w * math.hypot(m[0], m[1]) / 72, h * math.hypot(m[2], m[3]) / 72)
                if im is None:
                    im = Image.open(io.BytesIO(data))
                    if im.format in ("EMF", "WMF"):
                        im.load(dpi=300)
                if crop:
                    l, t, r, b = crop
                    im = im.crop((round(im.width * l), round(im.height * t), max(1, round(im.width * r)), max(1, round(im.height * b))))
                buf = io.BytesIO()
                (im if im.mode in ("RGB", "RGBA", "L") else im.convert("RGBA" if "transparency" in im.info else "RGB")).save(buf, "PNG")
                data, kind = buf.getvalue(), "png"
            except Exception:
                try:
                    data, kind = pymupdf.Pixmap(data).tobytes("png"), "png"
                except Exception:
                    self.lost.add(say("a picture in a format that cannot be read"))
                    return
        name = f"d{id(self)}-{len(self.files)}.{kind}"
        self.files.append((name, data))
        cx, cy = at(m, w / 2, h / 2)
        across, down = math.hypot(m[0], m[1]), math.hypot(m[2], m[3])
        angle = math.degrees(math.atan2(m[1], m[0]))
        w, h = w * across, h * down
        if w < 0.01 or h < 0.01:
            return
        shown = f'image("{name}", width: {pt(w)}, height: {pt(h)}, fit: "stretch")'
        if m[0] * m[3] - m[1] * m[2] < 0:
            shown = f"scale(y: -100%, {shown})"
        if abs(angle) > 0.01:
            shown = f"rotate({angle:.3f}deg, {shown})"
        self.body.append(f"#place(top + left, dx: {pt(cx - w / 2)}, dy: {pt(cy - h / 2)}, {shown})")

    # -- text --

    def text(self, m, w, h, paras, valign="center", back=None, natural=False, fit=False):
        """Paragraphs in the box 0,0..w,h of the matrix, turned with it and never mirrored. `natural`: the box
        widens to its longest line. `fit`: the letters grow or shrink to the box."""
        if not any(r.text.strip() for p in paras for r in p.runs):
            return
        angle = math.atan2(m[1], m[0])
        if m[0] * m[3] - m[1] * m[2] < 0:
            angle = math.atan2(-m[1], -m[0])
        cx, cy = at(m, w / 2, h / 2)
        w, h = w * math.hypot(m[0], m[1]), h * math.hypot(m[2], m[3])
        body = "\n".join(self._para(p) for p in paras)
        place = {"top": "0pt", "bottom": "room - tall", "center": "(room - tall) / 2"}[valign]
        free = "\n".join(self._para(p, "auto") for p in paras) if natural or fit else ""     # as wide as its longest line
        wide = f"calc.max({pt(w)}, measure([{free}]).width + 0.5pt)" if natural else pt(max(1.0, w))
        fill = f"place(top + left, dy: {place}, rect(width: wide, height: tall, fill: {paint(back)}))" if back else "none"
        shown = f"place(top + left, dy: {place}, block(width: wide, said))"
        if fit:
            shown = (f"{{ let own = calc.max(0.1pt, measure([{free}]).width + 0.5pt); let body = block(width: own, said); let high = calc.max(0.1pt, measure(body).height); "
                     "place(top + left, scale(origin: top + left, x: wide / own * 100%, y: room / high * 100%, body)) }")
        self.body.append(
            f"#context {{ let said = [{body}]\n let wide = {wide}\n let room = {pt(max(0.0, h))}\n let tall = measure(block(width: wide, said)).height\n"
            f" place(top + left, dx: {pt(cx)} - wide / 2, dy: {pt(cy)} - room / 2, rotate({math.degrees(angle):.3f}deg, box(width: wide, height: room, {{ {fill}; {shown} }}))) }}")

    @staticmethod
    def _para(p, wide="100%"):
        said = "".join(r.text for r in p.runs)
        rtl = p.rtl if p.rtl is not None else bool(ARABIC.search(said)) and len(ARABIC.findall(said)) >= len(LATIN.findall(said))
        size = max((r.size for r in p.runs if r.text), default=p.size)
        pitch = p.pitch or size * p.spread
        edges = f"top-edge: {pt(pitch * 0.79)}, bottom-edge: {pt(-pitch * 0.21)}"
        runs = []
        for r in p.runs:
            for n, bit in enumerate(r.text.split("\n")):
                if n:
                    runs.append("#linebreak()")
                if not bit:
                    continue
                bit = re.sub(r"[\x00-\x08\x0b-\x1f]", "", bit.replace("\t", "    ").replace("\u2028", " "))
                style = (f'font: ({quoted(r.family)}, "Arial"), size: {pt(max(0.5, r.size * (0.65 if r.raised else 1)))}, fill: {paint(r.colour)}, '
                         f'weight: {700 if r.bold else 400}, style: "{"italic" if r.italic else "normal"}", {edges}')
                if r.raised:
                    style += f", baseline: {pt(-r.raised * r.size)}"
                shown = f"text({style}, {quoted(bit)})"
                if r.back:
                    shown = f"highlight(fill: {paint(r.back)}, {shown})"
                if r.underline:
                    shown = f"underline({shown})"
                if r.strike:
                    shown = f"strike({shown})"
                runs.append(f"#{shown}")
        body = "".join(runs) or f"#v({pt(pitch)})"
        side = {"left": "left", "right": "right", "center": "center", "justify": "right" if rtl else "left"}[p.align]
        if p.bullet:
            edge = "right" if rtl else "left"
            mark = f"#text(size: {pt(size)}, {edges}, {quoted(p.bullet)})"
            stand = max(size * 0.9, -p.first)
            body = f"#grid(columns: ({pt(stand)}, 1fr), align: ({edge}, {side}), [{mark}], [{body}])"
            first = 0.0
        else:
            first = p.first
        hang = f"first-line-indent: (amount: {pt(first)}, all: true), " if first > 0 else f"hanging-indent: {pt(-first)}, " if first < 0 else ""
        inset = f"inset: (left: {pt(p.left + min(0.0, first))}, right: {pt(p.right)}), " if p.left or p.right else ""
        return (f"#v({pt(p.before)}, weak: false)" if p.before else "") + (
            f"#block(width: {wide}, {inset}spacing: 0pt, breakable: false)[#set par({hang}leading: 0pt, spacing: 0pt, justify: {str(p.align == 'justify').lower()})\n"
            f"#set text(dir: {'rtl' if rtl else 'ltr'}, lang: \"{'ar' if rtl else 'en'}\", hyphenate: false)\n#set align({side})\n{body}]"
        ) + (f"#v({pt(p.after)}, weak: false)" if p.after else "")


def pdf(pages):
    """The canvases as one PDF, a page for each."""
    import documental
    out = ["#set par(leading: 0pt, spacing: 0pt)", "#set block(spacing: 0pt)"]
    with tempfile.TemporaryDirectory(prefix="docdraw-") as folder:
        for n, page in enumerate(pages):
            if n:
                out.append("#pagebreak()")
            out.append(f"#set page(width: {pt(page.width)}, height: {pt(page.height)}, margin: 0pt)")
            out.append("\n".join(page.body) or "#h(0pt)")
            for name, data in page.files:
                (Path(folder) / name).write_bytes(data)
        return bytes(documental.typeset("\n".join(out), folder, []))
