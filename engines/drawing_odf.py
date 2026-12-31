"""An OpenDocument drawing (.odg and its template .otg) read whole and drawn as vector pages (ODF 1.3): pages with
their master pages, shapes of every kind, connectors, groups, text boxes, tables and pictures.

ODF measures with units and y goes down, as the canvas does; a matrix takes a shape's points to the page's.
"""
import io
import math
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

from drawing_canvas import IDENTITY, Canvas, Gradient, Hatch, Para, Pen, Run, arc, ellipse, mul, pdf, shift, svg_path, turn
from words import say

KINDS = {".odg", ".otg"}
UNITS = {"cm": 72 / 2.54, "mm": 7.2 / 2.54, "in": 72, "inch": 72, "pt": 1, "pc": 12, "px": 0.75, "": 1}
SPACES = {"drawing:1.0": "draw", "svg-compatible:1.0": "svg", "office:1.0": "office", "style:1.0": "style", "text:1.0": "text",
          "table:1.0": "table", "xsl-fo-compatible:1.0": "fo", "presentation:1.0": "presentation", "dr3d:1.0": "dr3d", "datastyle:1.0": "number"}
SKIPPED = {"draw:glue-point", "draw:enhanced-geometry", "svg:title", "svg:desc", "office:event-listeners", "draw:image-map", "office:forms",
           "presentation:notes", "draw:layer-set", "svg:linearGradient", "office:annotation", "draw:contour-polygon", "draw:contour-path"}


def short(tag):
    if not tag.startswith("{"):
        return tag
    space, leaf = tag[1:].split("}", 1)
    if space.endswith("xlink"):
        return "xlink:" + leaf
    return next((v + ":" + leaf for k, v in SPACES.items() if space.endswith(":" + k)), leaf)


class Node:
    """An element with short names: `n["svg:width"]`, `n.kids`."""

    def __init__(self, e):
        self.name, self.text, self.tail = short(e.tag), e.text or "", e.tail or ""
        self.at = {short(k): v for k, v in e.attrib.items()}
        self.kids = [Node(c) for c in e if isinstance(c.tag, str)]

    def __getitem__(self, key):
        return self.at.get(key)

    def kid(self, name):
        return next((k for k in self.kids if k.name == name), None)

    def all(self, name):
        for k in self.kids:
            if k.name == name:
                yield k
            yield from k.all(name)


def size(v, other=0.0, whole=None):
    m = re.fullmatch(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-z%]*)\s*", v or "")
    if not m:
        return other
    if m[2] == "%":
        return float(m[1]) / 100 * (whole if whole is not None else 1)
    return float(m[1]) * UNITS.get(m[2], 1)


def share(v, other=1.0):
    return size(v, other) if v and v.endswith("%") else float(v) if v and re.fullmatch(r"[\d.]+", v) else other


def colour(v, clear=1.0, other=None):
    if not v or not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return other
    return (*(int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)), clear)


def angle_of(v):
    """An angle in degrees: ODF 1.2 writes tenths without a unit."""
    m = re.fullmatch(r"\s*([-+]?[\d.]+)\s*(deg|grad|rad)?\s*", v or "")
    if not m:
        return 0.0
    n = float(m[1])
    return n if m[2] == "deg" else n * 0.9 if m[2] == "grad" else math.degrees(n) if m[2] == "rad" else n / 10


def box_of(v, w, h):
    got = [float(n) for n in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", v or "")]
    return got if len(got) == 4 and got[2] and got[3] else [0, 0, w or 1, h or 1]


class Sums:
    """The formulas of a custom shape: numbers, $n, ?name, the shape's own words, and + - * / with functions."""

    TOKEN = re.compile(r"\s*(?:(\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+)|(\$\d+)|(\?[\w-]+)|([A-Za-z_]\w*)|([-+*/(),]))")
    CALLS = {"abs": abs, "sqrt": lambda x: math.sqrt(max(0, x)), "sin": math.sin, "cos": math.cos, "tan": math.tan, "atan": math.atan,
             "atan2": math.atan2, "min": min, "max": max, "if": lambda c, a, b: a if c > 0 else b}

    def __init__(self, words, given, formulas):
        self.words, self.given, self.formulas, self.known = words, given, formulas, {}

    def __call__(self, text):
        tokens, i = [], 0
        while i < len(text) and (m := self.TOKEN.match(text, i)):
            tokens.append(m.groups())
            i = m.end()
        self_, spot = self, 0

        def sign():
            return tokens[spot][4] if spot < len(tokens) else None

        def total():
            nonlocal spot
            got = product()
            while sign() in ("+", "-"):
                plus = sign() == "+"
                spot += 1
                other = product()
                got = got + other if plus else got - other
            return got

        def product():
            nonlocal spot
            got = one()
            while sign() in ("*", "/"):
                times = sign() == "*"
                spot += 1
                other = one()
                got = got * other if times else got / other if other else 0.0
            return got

        def one():
            nonlocal spot
            if spot >= len(tokens):
                return 0.0
            digits, given, name, word, mark = tokens[spot]
            spot += 1
            if mark in ("-", "+"):
                return -one() if mark == "-" else one()
            if mark == "(":
                got = total()
                spot += 1
                return got
            if digits:
                return float(digits)
            if given:
                n = int(given[1:])
                return self_.given[n] if n < len(self_.given) else 0.0
            if name:
                return self_.named(name[1:])
            if word in self_.CALLS and sign() == "(":
                spot += 1
                got = [total()]
                while sign() == ",":
                    spot += 1
                    got.append(total())
                spot += 1
                return float(self_.CALLS[word](*got))
            return self_.words.get(word, 0.0)
        return total()

    def named(self, name):
        if name not in self.known:
            self.known[name] = 0.0       # a formula that names itself ends here
            self.known[name] = self(self.formulas.get(name, "0"))
        return self.known[name]


class Drawing:
    def __init__(self, path):
        self.zip = zipfile.ZipFile(path)
        names = set(self.zip.namelist())
        self.lost = set()
        self.content = Node(ET.fromstring(self.zip.read("content.xml")))
        self.sheet = Node(ET.fromstring(self.zip.read("styles.xml"))) if "styles.xml" in names else None
        self.styles, self.defaults, self.named, self.faces = {}, {}, {}, {}
        self.masters, self.layouts, self.lists = {}, {}, {}
        for n, root in enumerate((self.sheet, self.content)):     # the content's own automatic styles come last and win
            for part in root.kids if root else ():
                if part.name == "office:font-face-decls":
                    for f in part.kids:
                        self.faces[f["style:name"]] = (f["svg:font-family"] or f["style:name"] or "").strip("'\"")
                if part.name in ("office:styles", "office:automatic-styles", "office:master-styles"):
                    auto = part.name == "office:automatic-styles"
                    for s in part.kids:
                        if s.name == "style:style":
                            self.styles[(s["style:family"], s["style:name"], n if auto else 2)] = s
                        elif s.name == "style:default-style":
                            self.defaults[s["style:family"]] = s
                        elif s.name == "style:master-page":
                            self.masters[s["style:name"]] = s
                        elif s.name == "style:page-layout":
                            self.layouts[s["style:name"]] = s
                        elif s.name == "text:list-style":
                            self.lists[s["style:name"]] = s
                        else:
                            self.named[(s.name, s["draw:name"] or s["style:name"])] = s
        self.home = 1        # where names are looked for first: 1 the content, 0 the master pages

    # -- styles --

    def props(self, family, name, seen=None):
        """Every property of a style with its parents' and the default's, by short name."""
        out = {}
        chain, s = [], self.find(family, name)
        while s is not None and s not in chain:
            chain.append(s)
            s = self.find(family, s["style:parent-style-name"])
        if family in self.defaults:
            chain.append(self.defaults[family])
        for s in reversed(chain):
            if s["style:list-style-name"] is not None:
                out["list"] = s["style:list-style-name"]
            for group in s.kids:
                if group.name.endswith("-properties"):
                    out = over(out, group.at)
                    for k in group.kids:
                        if k.name == "text:list-style":
                            out["list-node"] = k
        return out

    def find(self, family, name):
        if not name:
            return None
        for where in (self.home, 2, 1 - self.home):
            if (family, name, where) in self.styles:
                return self.styles[(family, name, where)]
        return None

    def look(self, node):
        name = node["draw:style-name"] or node["presentation:style-name"]
        return self.props("graphic" if node["draw:style-name"] else "presentation", name)

    # -- paint --

    def fill(self, p, bare=False):
        how = p.get("draw:fill", "none" if bare else "solid")
        clear = share(p.get("draw:opacity"), 1.0)
        base = colour(p.get("draw:fill-color"), clear, (0.447, 0.624, 0.812, clear))
        if how == "none":
            return None
        if how == "gradient" and (g := self.named.get(("draw:gradient", p.get("draw:fill-gradient-name")))):
            return self.gradient(g, clear, p) or base
        if how == "hatch" and (h := self.named.get(("draw:hatch", p.get("draw:fill-hatch-name")))):
            a = -angle_of(h["draw:rotation"])
            turns = {"double": (a, a + 90), "triple": (a, a + 90, a + 45)}.get(h["draw:style"], (a,))
            ground = base if p.get("draw:fill-hatch-solid") == "true" else None
            return Hatch(colour(h["draw:color"], clear, (0, 0, 0, clear)), ground, tuple(180 - t % 180 if t % 180 else 0 for t in turns), max(2.0, size(h["draw:distance"], 5)), 0.4)
        if how == "bitmap":
            return "bitmap"
        return base

    def gradient(self, g, clear, p):
        one = colour(g["draw:start-color"], clear, (0, 0, 0, clear))
        two = colour(g["draw:end-color"], clear, (1, 1, 1, clear))
        a, b = (share(g[f"draw:{k}-intensity"], 1.0) for k in ("start", "end"))
        one, two = (*(v * a for v in one[:3]), clear), (*(v * b for v in two[:3]), clear)
        edge = share(g["draw:border"], 0.0)
        stops = [(float(s["svg:offset"] or 0), colour(s["loext:color-value"] or s["color-value"], clear, one)) for s in g.kids if s.name.endswith("gradient-stop")]
        if len(stops) < 2:
            stops = [(0, one), (1, two)]
        stops = [(edge + v * (1 - edge), c) for v, c in sorted(stops, key=lambda s: s[0])]
        if stops[0][0] > 0:
            stops.insert(0, (0, stops[0][1]))
        # ODF turns a gradient against the clock and starts from the top
        down = (90 - angle_of(g["draw:angle"])) % 360
        how = g["draw:style"] or "linear"
        if how == "linear":
            return Gradient(stops, down)
        if how == "axial":        # from the middle to both sides
            half = [(0.5 + v / 2, c) for v, c in ((1 - v, c) for v, c in reversed(stops))]
            both = [(1 - v, c) for v, c in reversed(half)]
            return Gradient([*both, *half], down)
        return Gradient([(1 - v, c) for v, c in reversed(stops)], 0, True, (share(g["draw:cx"], 0.5), share(g["draw:cy"], 0.5)), 0.7071)

    def pen(self, p, bare=False):
        how = p.get("draw:stroke", "none" if bare else "solid")
        if how == "none":
            return None
        w = size(p.get("svg:stroke-width"), 0.0)
        pen = Pen(colour(p.get("svg:stroke-color"), share(p.get("svg:stroke-opacity"), 1.0), (0.2, 0.396, 0.643, 1)), max(w, 0.28),
                  cap=p.get("svg:stroke-linecap") or "butt", join={"miter": "miter", "bevel": "bevel"}.get(p.get("draw:stroke-linejoin"), "round"))
        if how == "dash" and (d := self.named.get(("draw:stroke-dash", p.get("draw:stroke-dash")))):
            thick, dash = max(w, 0.28), []
            space = size(d["draw:distance"], thick, thick) or thick
            for n in ("1", "2"):
                for _ in range(int(d[f"draw:dots{n}"] or 0)):
                    dash += [size(d[f"draw:dots{n}-length"], thick, thick) or thick, space]
            pen.dash = tuple(dash)
        for side in ("start", "end"):
            m = self.named.get(("draw:marker", p.get(f"draw:marker-{side}")))
            if not m:
                continue
            try:
                shape = svg_path(m["svg:d"] or "")
            except ValueError:
                shape = []
            spots = [s[i:i + 2] for s in shape for i in range(1, len(s), 2)]
            if len(spots) < 3:
                continue
            x0, x1, y0, y1 = min(s[0] for s in spots), max(s[0] for s in spots), min(s[1] for s in spots), max(s[1] for s in spots)
            if x1 - x0 <= 0 or y1 - y0 <= 0:
                continue
            wide = size(p.get(f"draw:marker-{side}-width"), 8.5)
            long = wide * (y1 - y0) / (x1 - x0)
            flat = [(s[0], *(v for i in range(1, len(s), 2) for v in ((s[i] - (x0 + x1) / 2) / (x1 - x0), (s[i + 1] - y0) / (y1 - y0)))) for s in shape]
            setattr(pen, side, (flat, long, wide))
        return pen

    # -- places --

    def place(self, node, w, h):
        """The matrix of a shape `w` by `h`: its place, or its draw:transform."""
        x, y = size(node["svg:x"]), size(node["svg:y"])
        said = node["draw:transform"]
        if not said:
            return shift(x, y)
        m = shift(x, y)
        for what, inside in re.findall(r"(\w+)\s*\(([^)]*)\)", said):      # carried out from the first to the last
            got = [g for g in re.split(r"[\s,]+", inside.strip()) if g]
            n = [size(g) for g in got]
            if what == "rotate":
                step = turn(-float(got[0]))
            elif what == "translate":
                step = shift(n[0], n[1] if len(n) > 1 else 0)
            elif what == "scale":
                step = (n[0], 0, 0, n[1] if len(n) > 1 else n[0], 0, 0)
            elif what == "skewX":
                step = (1, 0, -math.tan(float(got[0])), 1, 0, 0)
            elif what == "skewY":
                step = (1, -math.tan(float(got[0])), 0, 1, 0, 0)
            elif what == "matrix" and len(n) == 6:
                step = tuple(float(g) for g in got[:4]) + tuple(n[4:])
            else:
                continue
            m = mul(step, m)
        return m

    # -- shapes --

    def draw(self, canvas, node, m=IDENTITY):
        what = node.name
        if what in SKIPPED or node["draw:layer"] in self.hidden:
            return
        if what in ("draw:g", "draw:a"):
            for k in node.kids:
                self.draw(canvas, k, m)
            return
        does = getattr(self, "_" + what.replace(":", "_").replace("-", "_"), None)
        if does:
            does(canvas, node, m, self.look(node))
        elif what.startswith("dr3d:"):
            self.lost.add(say("a 3-D object"))
        elif what.startswith(("draw:", "svg:")):
            self.lost.add(say("an item of an unknown kind"))

    def shape(self, canvas, node, m, p, path, w, h, bare=False, area=None, filled=True):
        fill = self.fill(p, bare) if filled else None
        if fill == "bitmap":
            fill = None
            self.tiles(canvas, m, w, h, p)
        if isinstance(fill, Gradient) and not fill.radial:
            fill = Gradient(fill.stops, fill.angle + math.degrees(math.atan2(m[1], m[0])))
        canvas.path(m, path, fill, self.pen(p, bare))
        self.words(canvas, node, m, w, h, p, area)

    def tiles(self, canvas, m, w, h, p):
        image = self.named.get(("draw:fill-image", p.get("draw:fill-image-name")))
        data = self.file(image["xlink:href"]) if image else None
        if not data:
            return
        if p.get("style:repeat") == "stretch":
            canvas.picture(m, w, h, data)
            return
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(data))
            tw = size(p.get("draw:fill-image-width"), im.width * 0.75, w) or im.width * 0.75
            th = size(p.get("draw:fill-image-height"), im.height * 0.75, h) or im.height * 0.75
            if w * h / (tw * th) > 4000:
                raise ValueError("too many")
            k = min(4.0, 3000 / max(w, h))
            one = im.convert("RGBA").resize((max(1, round(tw * k)), max(1, round(th * k))))
            sheet = Image.new("RGBA", (max(1, round(w * k)), max(1, round(h * k))))
            for y in range(0, sheet.height, one.height):
                for x in range(0, sheet.width, one.width):
                    sheet.paste(one, (x, y))
            buf = io.BytesIO()
            sheet.save(buf, "PNG")
            canvas.picture(m, w, h, buf.getvalue())
        except (OSError, ValueError):
            self.lost.add(say("a picture background"))

    def file(self, href):
        name = posixpath.normpath((href or "").lstrip("./"))
        try:
            return self.zip.read(name)
        except KeyError:
            return None

    def _draw_rect(self, canvas, node, m, p):
        w, h = size(node["svg:width"]), size(node["svg:height"])
        r = min(size(node["draw:corner-radius"] or node["svg:rx"]), w / 2, h / 2)
        self.shape(canvas, node, mul(m, self.place(node, w, h)), p, box(w, h, r), w, h)

    def _draw_ellipse(self, canvas, node, m, p):
        w, h = size(node["svg:width"], 2 * size(node["svg:rx"] or node["svg:r"])), size(node["svg:height"], 2 * size(node["svg:ry"] or node["svg:r"]))
        own = self.place(node, w, h)
        if node["svg:cx"] and not node["svg:x"]:
            own = mul(own, shift(size(node["svg:cx"]) - w / 2, size(node["svg:cy"]) - h / 2))
        kind = node["draw:kind"] or "full"
        cx, cy = w / 2, h / 2
        if kind == "full":
            path = ellipse(cx, cy, cx, cy)
        else:
            a, b = math.radians(angle_deg(node["draw:start-angle"])), math.radians(angle_deg(node["draw:end-angle"]))
            sweep = -((b - a) % (2 * math.pi))
            path = [("M", cx + cx * math.cos(-a), cy + cy * math.sin(-a)), *arc(cx, cy, cx, cy, -a, sweep)]
            if kind == "section":
                path += [("L", cx, cy), ("Z",)]
            elif kind == "cut":
                path.append(("Z",))
        self.shape(canvas, node, mul(m, own), p, path, w, h, filled=kind != "arc")

    _draw_circle = _draw_ellipse

    def _draw_line(self, canvas, node, m, p):
        x1, y1, x2, y2 = (size(node[f"svg:{k}"]) for k in ("x1", "y1", "x2", "y2"))
        own = mul(m, self.place(node, 0, 0)) if node["draw:transform"] else m
        canvas.path(own, [("M", x1, y1), ("L", x2, y2)], None, self.pen(p))
        self.words(canvas, node, mul(own, shift(min(x1, x2), min(y1, y2))), abs(x2 - x1), abs(y2 - y1), p, natural=True)

    def _draw_measure(self, canvas, node, m, p):
        x1, y1, x2, y2 = (size(node[f"svg:{k}"]) for k in ("x1", "y1", "x2", "y2"))
        far = math.dist((x1, y1), (x2, y2)) or 1
        off = size(p.get("draw:line-distance"), 14)
        nx, ny = (y2 - y1) / far * off, -(x2 - x1) / far * off
        pen = self.pen(p)
        canvas.path(m, [("M", x1 + nx, y1 + ny), ("L", x2 + nx, y2 + ny)], None, pen)
        if pen:
            thin = Pen(pen.colour, pen.width)
            for x, y in ((x1, y1), (x2, y2)):
                canvas.path(m, [("M", x, y), ("L", x + nx * 1.15, y + ny * 1.15)], None, thin)
        own = mul(m, mul(shift(x1 + nx, y1 + ny), turn(math.atan2(y2 - y1, x2 - x1))))
        self.words(canvas, node, mul(own, shift(0, -14)), far, 14, p, natural=True)

    def _draw_path(self, canvas, node, m, p):
        w, h = size(node["svg:width"]), size(node["svg:height"])
        x, y, bw, bh = box_of(node["svg:viewBox"], w, h)
        try:
            if node["draw:points"]:
                n = [float(v) for v in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", node["draw:points"])]
                path = [("L" if i else "M", n[i], n[i + 1]) for i in range(0, len(n) - 1, 2)]
                if node.name == "draw:polygon":
                    path.append(("Z",))
            else:
                path = svg_path(node["svg:d"] or "")
        except ValueError:
            self.lost.add(say("a path that cannot be read"))
            return
        fit = (w / bw if w else 1, 0, 0, h / bh if h else 1, -x * (w / bw if w else 1), -y * (h / bh if h else 1))
        path = [(s[0], *(s[i] * fit[0] + fit[4] if i % 2 else s[i] * fit[3] + fit[5] for i in range(1, len(s)))) for s in path]
        closed = node.name == "draw:polygon" or any(s[0] == "Z" for s in path)
        self.shape(canvas, node, mul(m, self.place(node, w, h)), p, path, w, h, filled=closed and node.name != "draw:polyline")

    _draw_polygon = _draw_polyline = _draw_path

    def _draw_regular_polygon(self, canvas, node, m, p):
        w, h = size(node["svg:width"]), size(node["svg:height"])
        n = max(3, int(node["draw:corners"] or 3))
        inner = 1 - share(node["draw:sharpness"], 0.0) if node["draw:concave"] == "true" else None
        spots = []
        for i in range(n):
            a = -math.pi / 2 + 2 * math.pi * i / n
            spots.append((w / 2 * (1 + math.cos(a)), h / 2 * (1 + math.sin(a))))
            if inner is not None:
                a += math.pi / n
                spots.append((w / 2 * (1 + inner * math.cos(a)), h / 2 * (1 + inner * math.sin(a))))
        path = [("L" if i else "M", *s) for i, s in enumerate(spots)] + [("Z",)]
        self.shape(canvas, node, mul(m, self.place(node, w, h)), p, path, w, h)

    def _draw_connector(self, canvas, node, m, p):
        x1, y1, x2, y2 = (size(node[f"svg:{k}"]) for k in ("x1", "y1", "x2", "y2"))
        path = None
        if node["svg:d"]:
            try:        # its numbers are hundredths of a millimetre from the box named beside them
                path = svg_path(node["svg:d"])
                k = 72 / 2540
                path = [(s[0], *(v * k for v in s[1:])) for s in path]
                dx, dy = (x1 - path[0][1], y1 - path[0][2])
                path = [(s[0], *(v + (dx if i % 2 == 0 else dy) for i, v in enumerate(s[1:]))) for s in path]
            except (ValueError, IndexError):
                path = None
        if not path:
            path = [("M", x1, y1), ("L", x2, y2)]
            if (node["draw:type"] or "standard") == "standard" and abs(x1 - x2) > 0.5 and abs(y1 - y2) > 0.5:
                path = [("M", x1, y1), ("L", (x1 + x2) / 2, y1), ("L", (x1 + x2) / 2, y2), ("L", x2, y2)]
        canvas.path(m, path, None, self.pen(p))
        self.words(canvas, node, mul(m, shift(min(x1, x2), min(y1, y2))), abs(x2 - x1), abs(y2 - y1), p, natural=True)

    def _draw_custom_shape(self, canvas, node, m, p):
        w, h = size(node["svg:width"]), size(node["svg:height"])
        own = mul(m, self.place(node, w, h))
        g = node.kid("draw:enhanced-geometry")
        if g is None or not g["draw:enhanced-path"]:
            path = ellipse(w / 2, h / 2, w / 2, h / 2) if g is not None and g["draw:type"] == "ellipse" else box(w, h, 0)
            self.shape(canvas, node, own, p, path, w, h)
            return
        x, y, bw, bh = box_of(g["svg:viewBox"], w * 2540 / 72, h * 2540 / 72)
        given = [float(v) for v in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", g["draw:modifiers"] or "")]
        words = {"left": x, "top": y, "right": x + bw, "bottom": y + bh, "width": bw, "height": bh, "logwidth": w * 2540 / 72, "logheight": h * 2540 / 72,
                 "pi": math.pi, "xstretch": float(g["draw:path-stretchpoint-x"] or 0), "ystretch": float(g["draw:path-stretchpoint-y"] or 0),
                 "hasstroke": float(p.get("draw:stroke") != "none"), "hasfill": float(p.get("draw:fill") != "none")}
        sums = Sums(words, given, {e["draw:name"]: e["draw:formula"] or "0" for e in g.kids if e.name == "draw:equation"})
        sx, sy = w / bw, h / bh
        if g["draw:mirror-horizontal"] == "true":
            own = mul(own, (-1, 0, 0, 1, w, 0))
        if g["draw:mirror-vertical"] == "true":
            own = mul(own, (1, 0, 0, -1, 0, h))
        fit = lambda path: [(s[0], *((s[i] - x) * sx if i % 2 else (s[i] - y) * sy for i in range(1, len(s)))) for s in path]   # noqa: E731
        fill = self.fill(p)
        if fill == "bitmap":
            fill = None
            self.tiles(canvas, own, w, h, p)
        if isinstance(fill, Gradient) and not fill.radial:
            fill = Gradient(fill.stops, fill.angle + math.degrees(math.atan2(own[1], own[0])))
        pen = self.pen(p)
        for path, filled, drawn in enhanced(g["draw:enhanced-path"], sums):
            canvas.path(own, fit(path), fill if filled else None, pen if drawn else None)
        area = None
        spots = re.findall(r"\?[\w-]+|\$\d+|[-+]?[\d.]+|[a-z]+", (g["draw:text-areas"] or "").split(",")[0])
        if len(spots) >= 4:
            l, t, r, b = (sums(s) for s in spots[:4])
            area = ((l - x) * sx, (t - y) * sy, (r - l) * sx, (b - t) * sy)
        self.words(canvas, node, mul(m, self.place(node, w, h)), w, h, p, area)

    def _draw_page_thumbnail(self, canvas, node, m, p):
        pass

    def _draw_control(self, canvas, node, m, p):
        self.lost.add(say("a form control"))

    def _draw_caption(self, canvas, node, m, p):
        w, h = size(node["svg:width"]), size(node["svg:height"])
        px, py = size(node["draw:caption-point-x"]), size(node["draw:caption-point-y"])
        own = mul(m, self.place(node, w, h))
        canvas.path(own, [("M", 0 if px < w / 2 else w, max(0, min(h, h / 2))), ("L", px, py)], None, self.pen(p))
        self.shape(canvas, node, own, p, box(w, h, min(size(node["draw:corner-radius"]), w / 2, h / 2)), w, h)

    def _draw_frame(self, canvas, node, m, p):
        w, h = size(node["svg:width"], size(node["style:rel-width"])), size(node["svg:height"])
        inside = node.kid("draw:text-box")
        if inside is not None:
            h = max(h, size(inside["fo:min-height"]))
            own = mul(m, self.place(node, w, h))
            fill, pen = self.fill(p, True), self.pen(p, True)
            if fill == "bitmap":
                fill = None
                self.tiles(canvas, own, w, h, p)
            canvas.path(own, box(w, h, min(size(inside["draw:corner-radius"]), w / 2, h / 2)), fill, pen)
            self.words(canvas, inside, own, w, h, p, style=node["draw:text-style-name"])
            return
        own = mul(m, self.place(node, w, h))
        table = node.kid("table:table")
        if table is not None:
            self.table(canvas, table, own, w, h)
            return
        for k in node.kids:
            if k.name in ("draw:image", "draw:object", "draw:object-ole"):
                if k.name != "draw:image":
                    if node.kid("draw:image") is None:
                        self.lost.add(say("an embedded object from another program"))
                    continue
                data = self.file(k["xlink:href"])
                if not data and k.kid("office:binary-data") is not None:
                    import base64
                    data = base64.b64decode(k.kid("office:binary-data").text)
                if data:
                    canvas.path(own, box(w, h, 0), self.fill(p, True) if p.get("draw:fill") not in (None, "bitmap") else None, None)
                    canvas.picture(own, w, h, data, crop(p.get("fo:clip"), data))
                    canvas.path(own, box(w, h, 0), None, self.pen(p, True))
                    self.words(canvas, k, own, w, h, p, natural=True)      # beside a picture the text is not wrapped
                    return
            elif k.name == "draw:plugin":
                self.lost.add(say("sound or moving pictures"))
        if any(k.name == "draw:image" for k in node.kids):
            self.lost.add(say("a picture outside the file"))

    def table(self, canvas, table, m, w, h):
        columns, rows = [], []
        for c in table.all("table:table-column"):
            columns += [size(self.props("table-column", c["table:style-name"]).get("style:column-width"))] * int(c["table:number-columns-repeated"] or 1)
        for r in table.all("table:table-row"):
            rows += [(r, size(self.props("table-row", r["table:style-name"]).get("style:row-height") or self.props("table-row", r["table:style-name"]).get("style:min-row-height")))] * int(r["table:number-rows-repeated"] or 1)
        if not columns or not rows:
            return
        k = w / sum(columns) if sum(columns) else 1
        columns = [c * k for c in columns] if sum(columns) else [w / len(columns)] * len(columns)
        high = [r[1] or h / len(rows) for r in rows]
        y = 0.0
        for n, (row, _) in enumerate(rows):
            x, i = 0.0, 0
            for cell in row.kids:
                if cell.name not in ("table:table-cell", "table:covered-table-cell"):
                    continue
                for _ in range(int(cell["table:number-columns-repeated"] or 1)):
                    if i >= len(columns):
                        break
                    if cell.name == "table:table-cell":
                        cw = sum(columns[i:i + int(cell["table:number-columns-spanned"] or 1)])
                        ch = sum(high[n:n + int(cell["table:number-rows-spanned"] or 1)])
                        p = self.props("table-cell", cell["table:style-name"] or row["table:default-cell-style-name"] or table["table:default-cell-style-name"])
                        own = mul(m, shift(x, y))
                        fill = self.fill(p, True)
                        canvas.path(own, box(cw, ch, 0), (0.447, 0.624, 0.812, 1) if fill == "bitmap" else fill, None)
                        for side, line in (("left", (0, 0, 0, ch)), ("right", (cw, 0, cw, ch)), ("top", (0, 0, cw, 0)), ("bottom", (0, ch, cw, ch))):
                            said = (p.get(f"fo:border-{side}") or p.get("fo:border") or "none").split()
                            if len(said) == 3 and said[1] != "none":
                                canvas.path(own, [("M", *line[:2]), ("L", *line[2:])], None, Pen(colour(said[2], 1, (0, 0, 0, 1)), size(said[0], 0.5)))
                        self.words(canvas, cell, own, cw, ch, p)
                    x += columns[i]
                    i += 1
            y += high[n]

    # -- text --

    def words(self, canvas, node, m, w, h, p, area=None, natural=False, style=None):
        texts = [k for k in node.kids if k.name in ("text:p", "text:h", "text:list")]
        if not texts:
            return
        base = over(p, self.props("paragraph", style or node["draw:text-style-name"]))
        paras = []
        for t in texts:
            self.block(t, base, paras, 0, base.get("list-node"))
        if not any(r.text.strip() for q in paras for r in q.runs):
            return
        x, y, tw, th = area or (0, 0, w, h)
        left, right, top, bottom = (size(p.get(f"fo:padding-{s}") or p.get("fo:padding"), other)
                                    for s, other in (("left", 7.087), ("right", 7.087), ("top", 3.543), ("bottom", 3.543)))
        valign = {"top": "top", "bottom": "bottom", "middle": "center", "center": "center"}.get(
            p.get("draw:textarea-vertical-align") or p.get("style:vertical-align"), "center" if node.name in ("draw:custom-shape", "draw:line", "draw:connector") else "top")
        across = p.get("draw:textarea-horizontal-align")
        fit = p.get("draw:fit-to-size") in ("true", "all") or p.get("style:shrink-to-fit") == "true" and p.get("draw:fit-to-size") == "true"
        natural = natural or p.get("fo:wrap-option") == "no-wrap" or (p.get("draw:auto-grow-width") == "true" and node.name != "draw:text-box")
        if across == "center" and node.name == "draw:text-box" and p.get("draw:auto-grow-width") == "true":
            natural = True
        turned = base.get("style:writing-mode", "")
        own = mul(m, shift(x + left, y + top))
        tw, th = max(0.5, tw - left - right), max(0.0, th - top - bottom)
        if turned.startswith("tb"):
            own, tw, th = mul(own, (0, 1, -1, 0, tw, 0)), max(th, 0.5), tw
        if angle_deg(p.get("draw:text-rotate-angle")) or p.get("style:rotation-angle"):
            self.lost.add(say("text turned inside its shape"))
        columns = int(float(p.get("fo:column-count") or 0)) or 0
        if columns > 1 and len(paras):
            gap = size(p.get("fo:column-gap"), 0)
            for n, part in enumerate(split(paras, columns)):
                wide = (tw - gap * (columns - 1)) / columns
                canvas.text(mul(own, shift(n * (wide + gap), 0)), wide, th, part, valign)
            return
        canvas.text(own, tw, th, paras, valign, None, natural, fit)

    def block(self, t, base, paras, level, bullets):
        """The paragraphs of a text:p or, item by item, of a text:list."""
        if t.name == "text:list":
            own = self.lists.get(t["text:style-name"]) or bullets
            n = 0
            for item in t.kids:
                first = True
                n = int(item["text:start-value"] or n + 1) if item.name == "text:list-item" else n
                for k in item.kids:
                    if k.name == "text:list":
                        self.block(k, base, paras, level + 1, own)
                    elif k.name in ("text:p", "text:h"):
                        self.block(k, base, paras, level, own)
                        if item.name == "text:list-item":
                            self.mark(paras[-1], own, level, n if first else None)
                        first = False
            return
        if t.name not in ("text:p", "text:h"):
            return
        p = over(base, self.own("paragraph", t["text:style-name"]))
        q = Para()
        mode = p.get("style:writing-mode", "")
        rtl = mode.startswith("rl") or None
        way = p.get("fo:text-align", "start")
        q.rtl = rtl
        self.runs(t, p, q.runs)
        said = "".join(r.text for r in q.runs)
        if rtl is None and mode in ("", "page") and re.search(r"[\u0590-\u08ff]", said) and not re.search("[A-Za-z]", said):
            rtl = q.rtl = True
        q.align = {"center": "center", "right": "right", "left": "left", "justify": "justify", "end": "left" if rtl else "right"}.get(way, "right" if rtl else "left")
        letters = self.letters(p, said)
        q.size = letters["size"]
        q.before, q.after = size(p.get("fo:margin-top")), size(p.get("fo:margin-bottom"))
        q.left, q.right, q.first = size(p.get("fo:margin-left")), size(p.get("fo:margin-right")), size(p.get("fo:text-indent"))
        line = p.get("fo:line-height")
        if line and line.endswith("%"):
            q.spread *= share(line)
        elif line and line != "normal":
            q.pitch = size(line)
        paras.append(q)

    def mark(self, q, own, level, n):
        """The bullet or number of a list's item, and how far it stands in."""
        style = next((k for k in own.kids if k["text:level"] == str(level + 1)), None) if own else None
        if style is None:
            return
        props = {}
        for k in style.kids:
            props.update(k.at)
            for inner in k.kids:
                props.update(inner.at)
        space, wide = size(props.get("text:space-before")), size(props.get("text:min-label-width"))
        if props.get("fo:margin-left"):
            space, wide = size(props["fo:margin-left"]) + size(props.get("fo:text-indent")), -size(props.get("fo:text-indent"))
        q.left, q.first = space, -wide
        if n is None:
            q.left, q.first = space + wide, 0
        elif style.name == "text:list-level-style-bullet":
            c = style["text:bullet-char"] or "•"
            q.bullet = {"\uf0b7": "•", "\uf0a7": "▪", "\uf0d8": "➢", "\uf0fc": "✓", "●": "•"}.get(c, c)
        elif style.name == "text:list-level-style-number" and style["style:num-format"]:
            q.bullet = (style["style:num-prefix"] or "") + counted(n, style["style:num-format"]) + (style["style:num-suffix"] or "")

    def own(self, family, name):
        """A style's properties without the family's default ones, which the shape has already."""
        kept, self.defaults = self.defaults, {}
        try:
            return self.props(family, name)
        finally:
            self.defaults = kept

    def runs(self, node, p, out):
        def put(text):
            if text:
                text = re.sub(r"[ \t\r\n]+", " ", text)
                if out and out[-1].text.endswith(" ") and text.startswith(" ") and out[-1].text != "\u00a0":
                    text = text[1:]
                if text:
                    out.append(Run(text, **self.letters(p, text)))
        put(node.text)
        for k in node.kids:
            if k.name == "text:span":
                self.runs(k, over(p, self.own("text", k["text:style-name"])), out)
            elif k.name == "text:s":
                out.append(Run("\u00a0" * int(k["text:c"] or 1), **self.letters(p, " ")))
            elif k.name == "text:tab":
                out.append(Run("\u00a0\u00a0\u00a0\u00a0", **self.letters(p, " ")))
            elif k.name == "text:line-break":
                out.append(Run("\n", **self.letters(p, " ")))
            elif k.name == "text:page-number":
                out.append(Run(str(self.number), **self.letters(p, "1")))
            elif k.name == "text:page-count":
                out.append(Run(str(self.count), **self.letters(p, "1")))
            elif k.name not in ("text:note", "office:annotation", "text:bookmark"):
                self.runs(k, p, out)
            put(k.tail)

    def letters(self, p, text):
        side = "-complex" if re.search(r"[\u0590-\u08ff\ufb1d-\ufefc]", text) else ""
        get = lambda key: p.get(f"{'style' if side else 'fo'}:{key}{side}")   # noqa: E731
        tall = size(get("font-size"), 18.0, 18.0)
        face = p.get(f"style:font-name{side}")
        face = self.faces.get(face) or (p.get(f"{'style' if side else 'fo'}:font-family{side}") or face or "Liberation Sans").strip("'\"")
        weight = get("font-weight") or "normal"
        place = p.get("style:text-position", "").split()
        raised = 0.0
        if place and place[0] not in ("0%",):
            raised = {"super": 0.33, "sub": -0.15}.get(place[0], share(place[0].lstrip("-"), 0.0) * (-1 if place[0].startswith("-") else 1) if place[0].endswith("%") else 0.0)
        under, struck = p.get("style:text-underline-style", "none"), p.get("style:text-line-through-style", "none")
        ink = colour(p.get("fo:color"), 1, (0, 0, 0, 1)) if p.get("style:use-window-font-color") != "true" else (0, 0, 0, 1)
        return {"size": tall, "family": SAME.get(face.split(";")[0], face.split(";")[0]), "bold": weight == "bold" or weight.isdigit() and int(weight) >= 600,
                "italic": get("font-style") in ("italic", "oblique"), "underline": under != "none", "strike": struck != "none",
                "colour": ink, "raised": raised, "back": colour(p.get("fo:background-color")) if p.get("fo:background-color") != "transparent" else None}

    # -- pages --

    def canvases(self):
        body = self.content.kid("office:body")
        pages = [n for part in (body.kids if body else ()) for n in part.kids if n.name == "draw:page"]
        self.count = len(pages)
        self.hidden = {n["draw:name"] for root in (self.sheet, self.content) if root for n in root.all("draw:layer") if n["draw:display"] in ("none", "printer") and n["draw:display"] == "none"}
        for self.number, page in enumerate(pages, 1):
            master = self.masters.get(page["draw:master-page-name"])
            layout = self.layouts.get(master["style:page-layout-name"]) if master else None
            p = next((k.at for k in layout.kids if k.name == "style:page-layout-properties"), {}) if layout else {}
            canvas = Canvas(size(p.get("fo:page-width"), 595.3), size(p.get("fo:page-height"), 841.9))
            look = self.props("drawing-page", page["draw:style-name"])
            self.home = 0
            under = self.props("drawing-page", master["draw:style-name"]) if master else {}
            ground, w, h = IDENTITY, canvas.width, canvas.height
            if {**under, **look}.get("draw:background-size") == "border":      # inside the margins alone
                edge = lambda k: size(p.get(f"fo:margin-{k}") or p.get("fo:margin"))   # noqa: E731, B023
                ground = shift(edge("left"), edge("top"))
                w, h = w - edge("left") - edge("right"), h - edge("top") - edge("bottom")
            q = look if look.get("draw:fill", "none") != "none" else under
            if q.get("draw:fill", "none") != "none":
                fill = self.fill(q, True)
                if fill == "bitmap":
                    self.tiles(canvas, ground, w, h, q)
                else:
                    canvas.path(ground, box(w, h, 0), fill, None)
            if master and look.get("presentation:background-objects-visible") != "false":
                for n in master.kids:
                    if n["presentation:placeholder"] != "true":
                        self.draw(canvas, n)
            self.home = 1
            for n in page.kids:
                self.draw(canvas, n)
            self.lost |= canvas.lost
            yield canvas


SAME = {"Liberation Sans": "Arial", "Liberation Serif": "Times New Roman", "Liberation Mono": "Courier New", "Carlito": "Calibri", "Caladea": "Cambria"}


def over(under, own):
    """Properties laid over others: a colour named later ends an earlier «the window's own colour»."""
    out = {**under, **own}
    if "fo:color" in own and "style:use-window-font-color" not in own:
        out.pop("style:use-window-font-color", None)
    return out


def angle_deg(v):
    m = re.match(r"\s*([-+]?[\d.]+)", v or "")
    return float(m[1]) if m else 0.0


def counted(n, how):
    if how in ("a", "A"):
        out = ""
        while n:
            n, r = divmod(n - 1, 26)
            out = chr(97 + r) + out
        return out.upper() if how == "A" else out
    if how in ("i", "I"):
        out = ""
        for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            out += s * (n // v)
            n %= v
        return out.upper() if how == "I" else out
    return str(n)


def split(paras, columns):
    """The paragraphs shared out over columns by their length."""
    total = sum(len(r.text) for q in paras for r in q.runs) or 1
    out, have = [[] for _ in range(columns)], 0
    for q in paras:
        out[min(columns - 1, int(have * columns / total))].append(q)
        have += sum(len(r.text) for r in q.runs)
    return [part for part in out if part]


def crop(said, data):
    """fo:clip="rect(top, right, bottom, left)" as shares of the picture left, top, right, bottom."""
    got = re.findall(r"[-\d.]+(?:cm|mm|in|pt)", said or "")
    if len(got) != 4 or not any(size(g) for g in got):
        return None
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        dx, dy = im.info.get("dpi", (96, 96))
        w, h = im.width / (dx or 96) * 72, im.height / (dy or 96) * 72
    except (OSError, ValueError):
        return None
    t, r, b, l = (max(0.0, size(g)) for g in got)
    if l + r >= w or t + b >= h:
        return None
    return l / w, t / h, 1 - r / w, 1 - b / h


def box(w, h, r):
    if r <= 0:
        return [("M", 0, 0), ("L", w, 0), ("L", w, h), ("L", 0, h), ("Z",)]
    k = r * 0.4477
    return [("M", r, 0), ("L", w - r, 0), ("C", w - k, 0, w, k, w, r), ("L", w, h - r), ("C", w, h - k, w - k, h, w - r, h), ("L", r, h),
            ("C", k, h, 0, h - k, 0, h - r), ("L", 0, r), ("C", 0, k, k, 0, r, 0), ("Z",)]


TAKES = {"M": 2, "L": 2, "C": 6, "Q": 4, "T": 6, "U": 6, "A": 8, "B": 8, "W": 8, "V": 8, "X": 2, "Y": 2, "G": 4}


def enhanced(text, sums):
    """The outlines of a draw:enhanced-path: (path, filled, drawn)."""
    tokens = re.findall(r"[A-Z]|\?[\w-]+|\$\d+|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[a-z]+", text)
    path, filled, drawn = [], True, True
    x = y = sx = sy = 0.0
    i, word = 0, "M"
    across = True
    while i < len(tokens):
        t = tokens[i]
        if len(t) == 1 and t.isupper():
            word, across = t, t == "X"
            i += 1
            if word == "Z":
                path.append(("Z",))
                x, y = sx, sy
            elif word == "N":
                if path:
                    yield path, filled, drawn
                path, filled, drawn = [], True, True
            elif word == "F":
                filled = False
            elif word == "S":
                drawn = False
            continue
        need = TAKES.get(word)
        if not need or i + need > len(tokens):
            i += 1
            continue
        v = [sums(t) for t in tokens[i:i + need]]
        i += need
        if word != "M" and not path:
            path.append(("M", x, y))
        if word == "M":
            path.append(("M", *v))
            sx, sy = v
            x, y = v
            word = "L"
        elif word == "L":
            path.append(("L", *v))
            x, y = v
        elif word == "C":
            path.append(("C", *v))
            x, y = v[4:]
        elif word == "Q":
            a, b, e, f = v
            path.append(("C", x + 2 / 3 * (a - x), y + 2 / 3 * (b - y), e + 2 / 3 * (a - e), f + 2 / 3 * (b - f), e, f))
            x, y = e, f
        elif word in "TU":
            cx, cy, rx, ry, a, b = v
            a, b = math.radians(a), math.radians(b)
            go = b - a
            if abs(go) < 1e-9:
                go = 0.0
            begin = (cx + rx * math.cos(a), cy + ry * math.sin(a))
            if word == "U" and path[-1][0] == "M" and len(path) == 1 and path[0][1:] == (x, y) and (x, y) == (0.0, 0.0):
                path.pop()
            path.append(("M" if word == "U" else "L", *begin))
            if word == "U":
                sx, sy = begin
            path += arc(cx, cy, rx, ry, a, go)
            x, y = path[-1][-2:]
        elif word in "ABWV":
            x1, y1, x2, y2, x3, y3, x4, y4 = v
            cx, cy, rx, ry = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1) / 2, abs(y2 - y1) / 2
            a = math.atan2((y3 - cy) / (ry or 1), (x3 - cx) / (rx or 1))
            b = math.atan2((y4 - cy) / (ry or 1), (x4 - cx) / (rx or 1))
            go = (b - a) % (2 * math.pi)
            if word in "AB":        # against the clock
                go -= 2 * math.pi
            if abs(go) < 1e-9:
                go = 2 * math.pi
            begin = (cx + rx * math.cos(a), cy + ry * math.sin(a))
            path.append(("M" if word in "BV" else "L", *begin))
            path += arc(cx, cy, rx, ry, a, go)
            x, y = path[-1][-2:]
        elif word == "G":
            rx, ry, a, go = v
            a, go = math.radians(a), math.radians(go)
            cx, cy = x - rx * math.cos(a), y - ry * math.sin(a)
            path += arc(cx, cy, rx, ry, a, go)
            x, y = path[-1][-2:]
        elif word in "XY":       # a quarter of an ellipse; the next one leaves the other way
            nx, ny = v
            k = 0.5523
            if across:
                path.append(("C", x + (nx - x) * k, y, nx, ny - (ny - y) * k, nx, ny))
            else:
                path.append(("C", x, y + (ny - y) * k, nx - (nx - x) * k, ny, nx, ny))
            across = not across
            x, y = nx, ny
    if path:
        yield path, filled, drawn


def read(path):
    """(the drawing's pages as a PDF, what was not drawn)"""
    drawing = Drawing(path)
    pages = list(drawing.canvases())
    return (pdf(pages) if pages else None), drawing.lost
