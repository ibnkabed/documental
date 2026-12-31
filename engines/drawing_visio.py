"""A Visio drawing (.vsdx and its kin) read whole and drawn as vector pages ([MS-VSDX]): pages with their
backgrounds, shapes with what they take from their masters, styles and theme, groups, connectors, text, pictures.

Visio measures in inches with y going up; a shape's matrix here takes its own inches to the page's points.
"""
import colorsys
import math
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

from drawing_canvas import Canvas, Gradient, Hatch, Para, Pen, Run, arc, at, ellipse, mul, pdf, rounded
from words import say

PALETTE = ["000000", "FFFFFF", "FF0000", "00FF00", "0000FF", "FFFF00", "FF00FF", "00FFFF", "800000", "008000", "000080", "808000",
           "800080", "008080", "C0C0C0", "E6E6E6", "CDCDCD", "B3B3B3", "9A9A9A", "808080", "666666", "4D4D4D", "333333", "1A1A1A"]
# line patterns: drawn and left out by turns, in line widths
DASHES = {2: (6, 3), 3: (1, 3), 4: (6, 3, 1, 3), 5: (6, 3, 1, 3, 1, 3), 6: (6, 3, 6, 3, 1, 3), 7: (14, 2, 6, 2), 8: (14, 2, 6, 2, 6, 2),
          9: (3.5, 1.5), 10: (1, 1.5), 11: (3.5, 1.5, 1, 1.5), 12: (3.5, 1.5, 1, 1.5, 1, 1.5), 13: (3.5, 1.5, 3.5, 1.5, 1, 1.5),
          14: (7.5, 1.5, 3.5, 1.5), 15: (7.5, 1.5, 3.5, 1.5, 3.5, 1.5), 16: (11, 5), 17: (1, 5), 18: (11, 5, 1, 5), 19: (11, 5, 1, 5, 1, 5),
          20: (11, 5, 11, 5, 1, 5), 21: (27, 5, 11, 5), 22: (27, 5, 11, 5, 11, 5), 23: (2, 2)}
HATCHES = {2: (45,), 3: (0, 90), 4: (45, 135), 5: (135,), 6: (0,), 7: (90,), 8: (45,), 9: (135,), 10: (0, 90), 11: (45, 135), 12: (45, 135),
           13: (0,), 14: (90,), 15: (135,), 16: (45,), 17: (0, 90), 18: (45, 135), 19: (0,), 20: (90,), 21: (135,), 22: (45,), 23: (0, 90), 24: (45, 135)}
GRADIENTS = {25: (0, 0), 26: (0, 1), 27: (180, 0), 28: (90, 0), 29: (90, 1), 30: (270, 0)}
CORNERS = {31: (0, 0), 32: (1, 0), 33: (0, 1), 34: (1, 1), 35: (0.5, 0.5), 36: (0, 0), 37: (1, 0), 38: (0, 1), 39: (1, 1), 40: (0.5, 0.5)}
ARROWS = {1: "open", 3: "open", 7: "open", 9: "bar", 10: "round", 11: "diamond", 12: "open", 14: "hollow", 15: "hollow", 16: "hollow",
          17: "barb", 20: "ring", 22: "gem", 23: "bar", 24: "bar", 25: "bar", 41: "ring", 42: "round"}


def name(node):
    return node.tag.rsplit("}", 1)[-1]


def kids(node, tag):
    return [c for c in node if name(c) == tag] if node is not None else []


def kid(node, tag):
    return next(iter(kids(node, tag)), None)


def cells(node):
    return {c.get("N"): (c.get("V"), c.get("F")) for c in kids(node, "Cell")}


def number(v, other=0.0):
    try:
        got = float(v)
        return got if math.isfinite(got) else other
    except (TypeError, ValueError):
        return other


def rel(node):
    return next((v for k, v in node.attrib.items() if k.endswith("}id")), None) if node is not None else None


class Package:
    def __init__(self, path):
        self.zip = zipfile.ZipFile(path)
        self.names = {n.lower(): n for n in self.zip.namelist()}

    def read(self, part):
        real = self.names.get(part.lstrip("/").lower())
        return self.zip.read(real) if real else None

    def xml(self, part):
        data = self.read(part)
        return ET.fromstring(data) if data else None

    def targets(self, part):
        folder, leaf = posixpath.split(part)
        root = self.xml(f"{folder}/_rels/{leaf}.rels")
        out = {}
        for r in root if root is not None else ():
            if r.get("TargetMode") == "External":
                continue
            to = r.get("Target", "")
            out[r.get("Id")] = (to.lstrip("/") if to.startswith("/") else posixpath.normpath(posixpath.join(folder, to)), r.get("Type", ""))
        return out


# ---------- colours of the theme ----------

def hexed(v):
    v = v.lstrip("#")
    return tuple(int(v[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (1.0,)


def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gamma(c):
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def changed(colour, node):
    """A theme colour after the changes written inside it (tint, shade, lumMod...)."""
    r, g, b, a = colour
    for step in node:
        v = number(step.get("val")) / 100000
        what = name(step)
        if what == "tint":
            r, g, b = (_gamma(_lin(c) * v + 1 - v) for c in (r, g, b))
        elif what == "shade":
            r, g, b = (_gamma(_lin(c) * v) for c in (r, g, b))
        elif what == "alpha":
            a = v
        elif what in ("lumMod", "lumOff", "satMod", "satOff", "hueMod", "hueOff"):
            h, l, s = colorsys.rgb_to_hls(r, g, b)
            if what == "hueOff":
                h = (h + v * 100000 / 21600000) % 1
            elif what == "hueMod":
                h = (h * v) % 1
            elif what[:3] == "lum":
                l = l * v if what == "lumMod" else l + v
            else:
                s = s * v if what == "satMod" else s + v
            r, g, b = colorsys.hls_to_rgb(h, max(0, min(1, l)), max(0, min(1, s)))
    return r, g, b, a


def bright(c):
    return 0.2126 * _lin(c[0]) + 0.7152 * _lin(c[1]) + 0.0722 * _lin(c[2])


class Theme:
    def __init__(self, root):
        self.named, self.varied, self.styles = {}, [], []
        self.enum = None
        scheme = next((n for n in root.iter() if name(n) == "clrScheme"), None)
        for c in scheme if scheme is not None else ():
            if len(c) and name(c) != "extLst":
                self.named[name(c)] = self._plain(c[0])
        for n in root.iter():
            what = name(n)
            if what == "schemeID" and self.enum is None:
                self.enum = n.get("schemeEnum")
            elif what == "bkgnd" and len(n):
                self.named["bkgnd"] = self._plain(n[0])
            elif what == "variationClrScheme":
                self.varied.append([self._plain(c[0]) for c in n if len(c)])
            elif what == "variationStyleScheme":
                self.styles.append([{k: int(number(v)) for k, v in s.attrib.items()} for s in n])
        first = lambda tag: next((n for n in root.iter() if name(n) == tag), None)   # noqa: E731
        shape, line = first("fmtScheme"), first("fmtConnectorScheme")
        self.fills = {False: self._list(shape, "fillStyleLst"), True: self._list(line, "fillStyleLst")}
        self.lines = {False: self._list(shape, "lnStyleLst"), True: self._list(line, "lnStyleLst")}
        fonts = first("fontStylesGroup")
        self.letters = {False: [], True: []}
        for side in fonts if fonts is not None else ():
            if name(side) in ("fontStyles", "connectorFontStyles"):
                self.letters[name(side) == "connectorFontStyles"] = [next((c for c in s.iter() if name(c) == "color"), None) for s in side]
        minor = first("minorFont")
        latin = kid(minor, "latin")
        self.font = latin.get("typeface") if latin is not None else None

    @staticmethod
    def _list(node, tag):
        return list(kid(node, tag) if node is not None and kid(node, tag) is not None else ())

    @staticmethod
    def _plain(c):
        return hexed(c.get("val") if name(c) == "srgbClr" else c.get("lastClr", "000000")) if name(c) in ("srgbClr", "sysClr") else (0, 0, 0, 1)

    def pick(self, code, variation=0):
        """The colour a QuickStyle...Color number names."""
        order = ["dk1", "lt1", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "bkgnd"]
        if 100 <= code <= 106 and self.varied:
            set_ = self.varied[min(variation, len(self.varied) - 1)]
            return set_[min(code - 100, len(set_) - 1)]
        if 200 <= code <= 208:
            code -= 200
        return self.named.get(order[code] if 0 <= code < len(order) else "accent1", (0, 0, 0, 1))

    def colour(self, node, base):
        """The colour inside a solidFill or a stop; `base` is what phClr stands for."""
        c = next((n for n in node if name(n) in ("srgbClr", "schemeClr", "sysClr")), None)
        if c is None:
            return None
        if name(c) == "schemeClr":
            val = {"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}.get(c.get("val"), c.get("val"))
            got = base if val == "phClr" else self.named.get(val, base)
        else:
            got = self._plain(c)
        return changed(got, c)

    def style(self, matrix, variation, key):
        """The number in the theme's list a QuickStyle...Matrix number stands for, from 1."""
        if matrix >= 100:
            if not self.styles:
                return 0
            set_ = self.styles[min(variation, len(self.styles) - 1)]
            return set_[min(matrix - 100, len(set_) - 1)].get(key, 0) if set_ else 0
        return matrix


# ---------- the drawing ----------

class Shape:
    """A shape with where it takes what it does not say itself: its master's shape, then its styles."""

    def __init__(self, node, master=None, home=None, up=None):
        self.node, self.master, self.home, self.up = node, master, home, up    # home: the master its children are named in
        self.cells = cells(node)
        self.sections = {}
        for s in kids(node, "Section"):
            self.sections.setdefault(s.get("N"), []).append(s)


class Drawing:
    def __init__(self, path):
        self.pack = Package(path)
        top = self.pack.targets("")
        self.main = next((to for to, kind in top.values() if kind.endswith("/document")), "visio/document.xml")
        doc = self.pack.xml(self.main)
        if doc is None:
            raise KeyError("document.xml")
        self.lost = set()
        self.colours = {int(number(c.get("IX"))): c.get("RGB") for c in kids(kid(doc, "Colors"), "ColorEntry")}
        self.faces = {f.get("ID"): f.get("NameU") or f.get("Name") for f in kids(kid(doc, "FaceNames"), "FaceName")}
        self.styles = {s.get("ID"): Shape(s) for s in kids(kid(doc, "StyleSheets"), "StyleSheet")}
        self.sheet = cells(kid(doc, "DocumentSheet")) if kid(doc, "DocumentSheet") is not None else {}
        links = self.pack.targets(self.main)
        self.themes = []
        for to, kind in links.values():
            if kind.endswith("/theme") and (root := self.pack.xml(to)) is not None:
                self.themes.append(Theme(root))
        self.masters = {}
        part = next((to for to, kind in links.values() if kind.endswith("/masters")), None)
        if part:
            to = self.pack.targets(part)
            for m in kids(self.pack.xml(part), "Master"):
                where = to.get(rel(kid(m, "Rel")), (None,))[0]
                if where and (root := self.pack.xml(where)) is not None:
                    self.masters[m.get("ID")] = (where, root)
        self.pages = []
        part = next((to for to, kind in links.values() if kind.endswith("/pages")), None)
        if part:
            to = self.pack.targets(part)
            for p in kids(self.pack.xml(part), "Page"):
                where = to.get(rel(kid(p, "Rel")), (None,))[0]
                root = self.pack.xml(where) if where else None
                self.pages.append((p, where, root))

    # -- what a shape says --

    def cell(self, shape, key, style="LineStyle"):
        """(value, formula) of a cell, from the shape, its master, then the styles of its kind."""
        seen, at_ = 0, shape
        formula = None
        while at_ is not None and seen < 40:
            got = at_.cells.get(key)
            if got and got[0] is not None:
                value, f = got
                if f == "Inh" and at_.master is not None:
                    up = self.cell(at_.master, key, style)
                    formula = up[1] if up else None
                    return value, formula
                return value, f
            if at_.master is not None:
                at_ = at_.master
            else:
                return self._styled(at_, key, style)
            seen += 1
        return None

    def _styled(self, shape, key, style):
        node, seen = shape.node, set()
        while True:
            to = node.get(style)
            if to is None or to in seen or to not in self.styles:
                return None
            seen.add(to)
            sheet = self.styles[to]
            got = sheet.cells.get(key)
            if got and got[0] is not None:
                return got
            node = sheet.node

    def value(self, shape, key, other=0.0, style="LineStyle"):
        got = self.cell(shape, key, style)
        return number(got[0], other) if got else other

    def said(self, shape, key, style="LineStyle"):
        got = self.cell(shape, key, style)
        return got[0] if got else None

    def row(self, shape, section, ix, key, style="TextStyle"):
        """A cell of a row of a section (Character, Paragraph), from the shape, its master, then its text style."""
        at_ = shape
        while at_ is not None:
            for s in at_.sections.get(section, ()):
                for r in kids(s, "Row"):
                    if r.get("IX") == str(ix) and (got := cells(r).get(key)) and got[0] is not None:
                        return got[0]
            if at_.master is None:
                break
            at_ = at_.master
        node, seen = at_.node, set()
        while (to := node.get(style)) in self.styles and to not in seen:
            seen.add(to)
            sheet = self.styles[to]
            for s in sheet.sections.get(section, ()):
                for r in kids(s, "Row"):
                    if (got := cells(r).get(key)) and got[0] is not None:
                        return got[0]
            if (got := sheet.cells.get(key)) and got[0] is not None:
                return got[0]
            node = sheet.node
        return None

    def rows(self, shape, section, ix):
        """The rows of a geometry (or gradient) section, the shape's own laid over its master's: (cells, rows)."""
        head, rows = ({}, {}) if shape.master is None else self.rows(shape.master, section, ix)
        for s in shape.sections.get(section, ()):
            if (s.get("IX") or "0") != str(ix):
                continue
            if s.get("Del") == "1":
                return {"gone": ("1", None)}, {}
            head.update(cells(s))
            for n, r in enumerate(kids(s, "Row")):
                key = int(number(r.get("IX"), n + 1))
                if r.get("Del") == "1":
                    rows.pop(key, None)
                    continue
                kind, had = rows.get(key, (None, {}))
                if r.get("T") and r.get("T") != kind:
                    had = {} if kind and r.get("T") != kind else had
                    kind = r.get("T")
                rows[key] = (kind, {**had, **cells(r)})
        return head, rows

    def numbers(self, shape, section):
        """The numbers of the sections of a kind the shape has, with its master's."""
        out = set() if shape.master is None else set(self.numbers(shape.master, section))
        return sorted(out | {int(number(s.get("IX"))) for s in shape.sections.get(section, ())})

    def theme(self, shape):
        """(theme, variation of colours, variation of styles) in force for the shape, or None."""
        if not self.themes:
            return None
        got = {}
        for key in ("ColorSchemeIndex", "ThemeIndex", "VariationColorIndex", "VariationStyleIndex"):
            at_ = shape
            while at_ is not None and key not in got:
                v = self.cell(at_, key)
                if v and v[0] not in (None, "Themed"):
                    got[key] = int(number(v[0]))
                at_ = at_.up
            got.setdefault(key, None)
            if got[key] is None and key in self.page:
                got[key] = int(number(self.page[key][0]))
        index = got["ColorSchemeIndex"] if got["ColorSchemeIndex"] is not None else got["ThemeIndex"]
        if index == 0:
            return None
        theme = next((t for t in self.themes if t.enum == str(index)), self.themes[0])
        colour, style = (0 if v is None or v > 100 or v < 0 else v for v in (got["VariationColorIndex"], got["VariationStyleIndex"]))
        return theme, colour, style

    def colour(self, v, other=None):
        if v is None or v == "Themed":
            return other
        v = v.strip()
        if v.startswith("#") and len(v) >= 7:
            return hexed(v[:7])
        n = int(number(v, -1))
        if n in self.colours and self.colours[n]:
            return hexed(self.colours[n])
        return hexed(PALETTE[n]) if 0 <= n < len(PALETTE) else other

    # -- how it is painted --

    def quick(self, shape, what):
        """(theme, base colour, number in its list, is a line) of the shape's quick style for Fill, Line or Font."""
        found = self.theme(shape)
        if not found:
            return None
        theme, colour, style = found
        kind = {"Fill": "FillStyle", "Line": "LineStyle", "Font": "TextStyle"}[what]
        line = self.cell(shape, "BeginX") is not None
        base = theme.pick(int(self.value(shape, f"QuickStyle{what}Color", 100, kind)), colour)
        matrix = int(self.value(shape, f"QuickStyle{what}Matrix", 100, kind))
        return theme, base, theme.style(matrix, style, {"Fill": "fillIdx", "Line": "lineIdx", "Font": "fontIdx"}[what]), line

    def fill(self, shape):
        pattern = self.said(shape, "FillPattern", "FillStyle")
        clear = 1 - self.value(shape, "FillForegndTrans", 0, "FillStyle")
        quick = None
        if "Themed" in (pattern, self.said(shape, "FillForegnd", "FillStyle")):
            quick = self.quick(shape, "Fill")
        base = (1, 1, 1, 1)
        if quick:
            theme, colour, n, line = quick
            styles = theme.fills[line] or theme.fills[False]
            node = styles[min(n, len(styles)) - 1] if n > 0 and styles else None
            if pattern == "Themed" and n > 0 and node is not None and name(node) == "noFill":
                return None
            base = colour
            if node is not None and name(node) == "solidFill":
                base = theme.colour(node, colour) or colour
            elif node is not None and name(node) == "gradFill":
                stops = [(number(s.get("pos")) / 100000, theme.colour(s, colour) or colour) for s in node.iter() if name(s) == "gs"]
                lin = next((s for s in node if name(s) == "lin"), None)
                if stops and self.said(shape, "FillForegnd", "FillStyle") == "Themed":
                    return Gradient([(p, (*c[:3], c[3] * clear)) for p, c in stops], number(lin.get("ang")) / 60000 if lin is not None else 90, lin is None)
        front = self.colour(self.said(shape, "FillForegnd", "FillStyle"), base)
        n = int(number(pattern, 1))
        if n == 0:
            return None
        front = (*front[:3], front[3] * clear)
        ground = self.colour(self.said(shape, "FillBkgnd", "FillStyle"), (1, 1, 1, 1))
        ground = (*ground[:3], ground[3] * (1 - self.value(shape, "FillBkgndTrans", 0, "FillStyle")))
        if self.value(shape, "FillGradientEnabled", 0, "FillStyle"):
            _, rows = self.rows(shape, "FillGradient", 0)
            stops = []
            for _, r in rows.values():
                c = self.colour(r.get("GradientStopColor", (None,))[0], front)
                stops.append((number(r.get("GradientStopPosition", (0,))[0]), (*c[:3], c[3] * (1 - number(r.get("GradientStopColorTrans", (0,))[0])))))
            if len(stops) > 1:
                way = int(self.value(shape, "FillGradientDir", 0, "FillStyle"))
                return Gradient(stops, math.degrees(self.value(shape, "FillGradientAngle", 0, "FillStyle")), way > 0,
                                {1: (1, 1), 2: (0, 1), 3: (0.5, 0.5), 4: (1, 0), 5: (0, 0)}.get((way - 1) % 5 + 1, (0.5, 0.5)) if way else (0.5, 0.5))
        if n in GRADIENTS:
            angle, both = GRADIENTS[n]
            return Gradient([(0, ground), (0.5, front), (1, ground)] if both else [(0, ground), (1, front)], angle)
        if n in CORNERS:
            return Gradient([(0, front), (1, ground)], 0, True, CORNERS[n])
        if n in HATCHES:
            return Hatch(front, ground, HATCHES[n], 4.5 if n > 12 else 7, 0.7)
        return front

    def pen(self, shape):
        pattern = self.said(shape, "LinePattern")
        colour, width = self.said(shape, "LineColor"), self.said(shape, "LineWeight")
        base, thick, dashed = (0, 0, 0, 1), 0.75, 1
        if "Themed" in (pattern, colour, width) and (quick := self.quick(shape, "Line")):
            theme, base, n, line = quick
            styles = theme.lines[line] or theme.lines[False]
            node = styles[min(n, len(styles)) - 1] if n > 0 and styles else None
            if node is not None:
                thick = number(node.get("w"), 9525) / 12700
                inside = next((c for c in node if name(c) in ("solidFill", "noFill", "gradFill")), None)
                if inside is not None and name(inside) == "noFill" and pattern == "Themed":
                    return None
                if inside is not None and name(inside) == "solidFill":
                    base = theme.colour(inside, base) or base
                dash = next((c.get("val") for c in node if name(c) == "prstDash"), "solid")
                dashed = {"solid": 1, "sysDot": 10, "dot": 3, "dash": 2, "sysDash": 9, "dashDot": 4, "lgDash": 16}.get(dash, 2)
        n = int(number(pattern, dashed))
        if n == 0:
            return None
        thick = number(width, thick / 72) * 72
        c = self.colour(colour, base)
        c = (*c[:3], c[3] * (1 - self.value(shape, "LineColorTrans", 0)))
        cap = {0: "round", 1: "butt", 2: "square"}.get(int(self.value(shape, "LineCap", 0)), "round")
        dash = tuple(d * max(thick, 0.5) for d in DASHES.get(n, ()))
        pen = Pen(c, thick, dash, "butt" if dash else cap, "round")
        for side in ("Begin", "End"):
            kind = int(self.value(shape, f"{side}Arrow", 0))
            if kind:
                w = thick / 72
                size = {0: 0.6, 1: 0.8, 2: 1.0, 3: 1.25, 4: 1.6, 5: 2.2, 6: 3.0}.get(int(self.value(shape, f"{side}ArrowSize", 2)), 1.0)
                long = size * (0.075 / (w * w + 1) + 2.54 * w) * 72
                setattr(pen, "start" if side == "Begin" else "end", (ARROWS.get(kind, "full"), long, long * (0.7 if ARROWS.get(kind) != "open" else 0.8)))
        return pen

    # -- its outline --

    def outlines(self, shape, w, h):
        """(path, filled, drawn) for each geometry of the shape, in its own inches."""
        for ix in self.numbers(shape, "Geometry"):
            head, rows = self.rows(shape, "Geometry", ix)
            flag = lambda key: number(head.get(key, (0,))[0]) != 0   # noqa: E731
            if "gone" in head or flag("NoShow"):
                continue
            path = self.trace([rows[k] for k in sorted(rows)], w, h)
            if path:
                yield path, not flag("NoFill"), not flag("NoLine")

    def trace(self, rows, w, h):
        out, x, y = [], 0.0, 0.0
        spline = None

        def ends():
            nonlocal spline
            if spline:
                out.extend(curve(spline["points"], spline["knots"] + [spline["last"]], spline["degree"]))
                spline = None
        for kind, c in rows:
            v = {k: number(got[0]) for k, got in c.items()}
            g = lambda k: v.get(k, 0.0)   # noqa: E731, B023
            if kind != "SplineKnot":
                ends()
            if kind and kind.startswith("Rel"):
                sx, sy, kind = w, h, kind[3:]
            else:
                sx = sy = 1.0
            nx, ny = g("X") * sx, g("Y") * sy
            if kind == "MoveTo":
                out.append(("M", nx, ny))
            elif kind == "LineTo":
                out.append(("L", nx, ny))
            elif kind == "ArcTo":
                out += bow(x, y, nx, ny, g("A"))
            elif kind == "EllipticalArcTo":
                out += through(x, y, nx, ny, g("A") * sx, g("B") * sy, g("C"), v.get("D", 1.0) or 1.0)
            elif kind == "CubBezTo":
                out.append(("C", g("A") * sx, g("B") * sy, g("C") * sx, g("D") * sy, nx, ny))
            elif kind == "QuadBezTo":
                a, b = g("A") * sx, g("B") * sy
                out.append(("C", x + 2 / 3 * (a - x), y + 2 / 3 * (b - y), nx + 2 / 3 * (a - nx), ny + 2 / 3 * (b - ny), nx, ny))
            elif kind == "Ellipse":
                a, b = math.dist((nx, ny), (g("A"), g("B"))), math.dist((nx, ny), (g("C"), g("D")))
                out += ellipse(nx, ny, a, b, math.atan2(g("B") - ny, g("A") - nx))
                continue
            elif kind == "InfiniteLine":
                dx, dy = g("A") - nx, g("B") - ny
                far = 100 / (math.hypot(dx, dy) or 1)
                out += [("M", nx - dx * far, ny - dy * far), ("L", nx + dx * far, ny + dy * far)]
                continue
            elif kind == "PolylineTo":
                said = numbers_in(c.get("A", ("",))[0])
                if len(said) >= 2:
                    fx, fy = (w if said[0] == 0 else 1), (h if said[1] == 0 else 1)
                    out += [("L", said[i] * fx, said[i + 1] * fy) for i in range(2, len(said) - 1, 2)]
                out.append(("L", nx, ny))
            elif kind == "NURBSTo":
                said = numbers_in(c.get("E", ("",))[0])
                if len(said) >= 4:
                    last, degree = said[0], max(1, int(said[1]))
                    fx, fy = (w if said[2] == 0 else 1), (h if said[3] == 0 else 1)
                    inner = [said[i:i + 4] for i in range(4, len(said) - 3, 4)]
                    points = [(x, y, g("D") or 1.0), *((p[0] * fx, p[1] * fy, p[3]) for p in inner), (nx, ny, g("B") or 1.0)]
                    knots = [g("C"), *(p[2] for p in inner), g("A"), last]
                    out += curve(points, knots, degree)
                else:
                    out.append(("L", nx, ny))
            elif kind == "SplineStart":
                spline = {"points": [(x, y, 1.0), (nx, ny, 1.0)], "knots": [g("B"), g("A")], "last": g("C"), "degree": max(1, int(g("D")))}
            elif kind == "SplineKnot" and spline:
                spline["points"].append((nx, ny, 1.0))
                spline["knots"].append(g("A"))
            elif kind is None:
                continue
            else:
                self.lost.add(say("a curve of an unknown kind"))
                continue
            if len(out) and out[0][0] != "M":
                out.insert(0, ("M", x, y))
            x, y = nx, ny
        ends()
        closed = []
        for i, s in enumerate(out):       # an outline that comes back to its start is closed, so its corners join
            closed.append(s)
            if s[0] in "LC" and (i + 1 == len(out) or out[i + 1][0] == "M"):
                start = next(o for o in reversed(out[:i + 1]) if o[0] == "M")
                if math.dist(start[1:3], s[-2:]) < 1e-6:
                    closed.append(("Z",))
        return closed

    # -- drawing --

    def children(self, shape):
        own = kids(kid(shape.node, "Shapes"), "Shape")
        if not own and shape.master is not None:
            return [Shape(n, Shape(n, home=shape.home), shape.home, shape) for n in kids(kid(shape.master.node, "Shapes"), "Shape")]
        return [self.made(n, shape) for n in own]

    def made(self, node, up=None):
        home, master = (up.home if up else None), None
        if node.get("Master") in self.masters:
            home = self.masters[node.get("Master")]
            top = kids(kid(home[1], "Shapes"), "Shape")
            if top:
                master = self.within(home, top[0])
        if node.get("MasterShape") and home:
            found = next((n for n in home[1].iter() if name(n) == "Shape" and n.get("ID") == node.get("MasterShape")), None)
            if found is not None:
                master = self.within(home, found)
        return Shape(node, master, home, up)

    def within(self, home, node):
        """A shape of a master, which may itself come from another master."""
        inner = self.masters.get(node.get("Master"))
        if inner and inner is not home:
            top = kids(kid(inner[1], "Shapes"), "Shape")
            if top:
                return Shape(node, Shape(top[0], home=inner), home)
        return Shape(node, home=home)

    def draw(self, canvas, shape, m, part, hidden):
        if shape.node.get("Del") == "1":
            return
        layers = [n for n in re.split(r"[;,\s]+", self.said(shape, "LayerMember") or "") if n]
        if layers and all(n in hidden for n in layers):
            return
        w, h = self.value(shape, "Width"), self.value(shape, "Height")
        c, s = math.cos(self.value(shape, "Angle")), math.sin(self.value(shape, "Angle"))
        fx, fy = (-1 if self.value(shape, "FlipX") else 1), (-1 if self.value(shape, "FlipY") else 1)
        own = mul((c * fx, s * fx, -s * fy, c * fy, self.value(shape, "PinX"), self.value(shape, "PinY")),
                  (1, 0, 0, 1, -self.value(shape, "LocPinX", w / 2), -self.value(shape, "LocPinY", h / 2)))
        m = mul(m, own)
        kind = shape.node.get("Type") or (shape.master.node.get("Type") if shape.master else "Shape")
        if kind == "Foreign":
            self.foreign(canvas, shape, m, w, h, part)
        fill, pen = self.fill(shape), self.pen(shape)
        round_ = self.value(shape, "Rounding")
        if not (kind == "Group" and self.value(shape, "DisplayMode", 2) == 0):
            for path, filled, drawn in self.outlines(shape, w, h):
                self.outline(canvas, m, rounded(path, round_), fill if filled else None, pen if drawn else None)
        for child in self.children(shape):
            self.draw(canvas, child, m, part, hidden)
        if not self.value(shape, "HideText"):
            self.words(canvas, shape, m, w, h)

    def outline(self, canvas, m, path, fill, pen):
        if isinstance(fill, Gradient) and not fill.radial:
            fill = Gradient(fill.stops, fill.angle + math.degrees(math.atan2(m[1], m[0])))
        if fill and any(s[0] == "Z" for s in path):
            closed = [s for s in path]
        else:
            closed = path
        canvas.path(m, closed, fill if len(path) > 2 else None, pen)

    def foreign(self, canvas, shape, m, w, h, part):
        at_ = shape
        while at_ is not None:
            data = kid(at_.node, "ForeignData")
            if data is not None:
                home = part if at_ is shape else at_.home[0] if at_.home else part
                to = self.pack.targets(home).get(rel(kid(data, "Rel")), (None,))[0]
                got = self.pack.read(to) if to else None
                if got:
                    iw, ih = self.value(shape, "ImgWidth", w) or w, self.value(shape, "ImgHeight", h) or h
                    ox, oy = self.value(shape, "ImgOffsetX"), self.value(shape, "ImgOffsetY")
                    l, r = max(0.0, -ox / iw), min(1.0, (w - ox) / iw)
                    b, t = max(0.0, -oy / ih), min(1.0, (h - oy) / ih)
                    if r > l and t > b:
                        crop = None if (l, r, b, t) == (0, 1, 0, 1) or r - l > 0.999 and t - b > 0.999 else (l, 1 - t, r, 1 - b)
                        x, y = ox + l * iw, oy + b * ih
                        pw, ph = (r - l) * iw, (t - b) * ih
                        canvas.picture(mul(m, (1, 0, 0, -1, x, y + ph)), pw, ph, got, crop)
                else:
                    self.lost.add(say("an embedded object from another program"))
                return
            at_ = at_.master

    # -- its text --

    def words(self, canvas, shape, m, w, h):
        at_, text = shape, None
        while at_ is not None and text is None:
            text = kid(at_.node, "Text")
            at_ = at_.master
        if text is None:
            return
        paras = self.paragraphs(shape, text)
        if not paras:
            return
        get = lambda key, other: self.value(shape, key, other, "TextStyle")   # noqa: E731
        tw, th = get("TxtWidth", w), get("TxtHeight", h)
        c, s = math.cos(get("TxtAngle", 0)), math.sin(get("TxtAngle", 0))
        own = mul((c, s, -s, c, get("TxtPinX", w / 2), get("TxtPinY", h / 2)), (1, 0, 0, 1, -get("TxtLocPinX", tw / 2), -get("TxtLocPinY", th / 2)))
        left, right, top, bottom = (get(k, 4 / 72) for k in ("LeftMargin", "RightMargin", "TopMargin", "BottomMargin"))
        formula = (self.cell(shape, "TxtWidth", "TextStyle") or (None, None))[1] or ""
        box = mul(m, mul(own, (1, 0, 0, -1, left, th - top)))      # y down from the top left corner of the text
        back = None
        ground = self.said(shape, "TextBkgnd", "TextStyle")
        if ground and ground not in ("0", "255", "Themed") and self.value(shape, "TextBkgndTrans", 0, "TextStyle") < 1:
            back = self.colour(ground) if ground.startswith("#") else self.colour(str(int(number(ground)) - 1))
        valign = {0: "top", 1: "center", 2: "bottom"}.get(int(get("VerticalAlign", 1)), "center")
        way = int(get("TextDirection", 0))
        if way == 1:       # letters set from top to bottom
            box = mul(box, (0, 1, -1, 0, tw - left - right, 0))
            tw, th, left, right, top, bottom = th, tw, top, bottom, left, right
        canvas.text(box, max(0.01, tw - left - right), max(0.0, th - top - bottom), paras, valign, back, "TEXTWIDTH" in formula)

    def paragraphs(self, shape, text):
        runs, chars, para = [], 0, 0
        paras = []

        def put(piece):
            nonlocal runs
            for n, bit in enumerate((piece or "").replace("\r\n", "\n").split("\n")):
                if n:
                    paras.append((para, runs))
                    runs = []
                if bit:
                    runs.append((chars, bit))
        put(text.text)
        for c in text:
            what = name(c)
            if what == "cp":
                chars = int(number(c.get("IX")))
            elif what == "pp":
                para = int(number(c.get("IX")))
            elif what == "fld":
                put("".join(c.itertext()))
            put(c.tail)
        if runs:
            paras.append((para, runs))
        if not any(bit.strip() for _, r in paras for _, bit in r):
            return []
        styled = {}

        def style(ix):
            if ix not in styled:
                styled[ix] = self.letters(shape, ix)
            return styled[ix]
        out = []
        for ix, bits in paras:
            get = lambda key, other=0.0: number(self.row(shape, "Paragraph", ix, key), other)   # noqa: E731, B023
            line = get("SpLine", -1.2)
            p = Para([Run(bit, **style(c)) for c, bit in bits],
                     {0: "left", 1: "center", 2: "right", 3: "justify", 4: "justify"}.get(int(get("HorzAlign", 1)), "center"),
                     True if get("Flags") == 1 else None, get("SpBefore") * 72, get("SpAfter") * 72, get("IndLeft") * 72, get("IndRight") * 72,
                     get("IndFirst") * 72, size=style(bits[0][0] if bits else 0)["size"])
            if line > 0:
                p.pitch = line * 72
            else:
                p.spread = -line or 1.0
            if int(get("Bullet")):
                p.bullet = {1: "•", 2: "◦", 3: "▪", 4: "▫", 5: "❖", 6: "➢", 7: "✓"}.get(int(get("Bullet")), self.row(shape, "Paragraph", ix, "BulletStr") or "•")
            out.append(p)
        return out

    def letters(self, shape, ix):
        get = lambda key: self.row(shape, "Character", ix, key)   # noqa: E731
        style = int(number(get("Style")))
        colour = get("Color")
        base = (0, 0, 0, 1)
        if colour == "Themed" and (quick := self.quick(shape, "Font")):
            theme, base, n, line = quick
            styles = theme.letters[line] or theme.letters[False]
            node = styles[min(n, len(styles)) - 1] if n > 0 and styles else None
            ink = (theme.colour(node, base) if node is not None else None) or theme.named.get("dk1", base)
            if int(self.value(shape, "QuickStyleVariation", 0, "FillStyle")) & 1:      # the letters keep apart from what is behind them
                ground = self.fill(shape)
                ground = ground.stops[0][1] if isinstance(ground, Gradient) else ground if isinstance(ground, tuple) else (1, 1, 1, 1)
                own = self.quick(shape, "Fill")[1]
                ink = next((c for c in (ink, own, theme.named.get("dk1", base)) if abs(bright(c) - bright(ground)) > 0.17), ink)
            base = ink
        c = self.colour(colour, base)
        face = get("Font")
        if face is None or face == "Themed":
            found = self.theme(shape)
            face = found[0].font if found and found[0].font else "Calibri"
        elif face.isdigit():
            face = self.faces.get(face) or "Arial"
        pos = int(number(get("Pos")))
        return {"size": number(get("Size"), 12 / 72) * 72, "family": face, "bold": bool(style & 1), "italic": bool(style & 2), "underline": bool(style & 4),
                "strike": number(get("Strikethru")) != 0, "colour": (*c[:3], c[3] * (1 - number(get("ColorTrans")))), "raised": {1: 0.33, 2: -0.15}.get(pos, 0.0)}

    # -- pages --

    def page_of(self, node, part, root, canvas, scale, height):
        self.page = cells(kid(node, "PageSheet"))
        sheet = Shape(kid(node, "PageSheet")) if kid(node, "PageSheet") is not None else None
        hidden = set()
        for s in sheet.sections.get("Layer", ()) if sheet else ():
            for r in kids(s, "Row"):
                if number(cells(r).get("Visible", (1,))[0], 1) == 0:
                    hidden.add(r.get("IX"))
        m = (72 * scale, 0, 0, -72 * scale, 0, height)
        for s in kids(kid(root, "Shapes"), "Shape"):
            self.draw(canvas, self.made(s), m, part, hidden)

    def canvases(self):
        by_id = {p.get("ID"): (p, part, root) for p, part, root in self.pages}
        for node, part, root in self.pages:
            if node.get("Background") == "1" or root is None:
                continue
            sheet = cells(kid(node, "PageSheet")) if kid(node, "PageSheet") is not None else {}
            get = lambda key, other: number(sheet.get(key, (other,))[0], other)   # noqa: E731, B023
            scale = (get("PageScale", 1) or 1) / (get("DrawingScale", 1) or 1)
            w, h = get("PageWidth", 8.5) * 72 * scale, get("PageHeight", 11) * 72 * scale
            canvas = Canvas(w, h)
            behind, back, seen = [], node.get("BackPage"), set()
            while back in by_id and back not in seen:
                seen.add(back)
                behind.insert(0, by_id[back])
                back = by_id[back][0].get("BackPage")
            for p, where, r in [*behind, (node, part, root)]:
                if r is not None:
                    self.page_of(p, where, r, canvas, scale, h)
            self.lost |= canvas.lost
            yield canvas


# ---------- curves ----------

def numbers_in(text):
    return [float(n) for n in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text or "")]


def bow(x0, y0, x1, y1, height):
    """The circular arc between two points whose middle stands `height` off their straight line."""
    far = math.dist((x0, y0), (x1, y1))
    if abs(height) < 1e-9 or far < 1e-9:
        return [("L", x1, y1)]
    ux, uy = (y1 - y0) / far, -(x1 - x0) / far
    return through(x0, y0, x1, y1, (x0 + x1) / 2 + ux * height, (y0 + y1) / 2 + uy * height, 0, 1)


def through(x0, y0, x1, y1, xm, ym, tilt, ratio):
    """The arc of an ellipse (its long side turned by `tilt`, long to short `ratio`) from a point to another through a third."""
    c, s = math.cos(-tilt), math.sin(-tilt)
    flat = lambda x, y: ((x * c - y * s) / ratio, x * s + y * c)   # noqa: E731
    (ax, ay), (bx, by), (mx, my) = flat(x0, y0), flat(x1, y1), flat(xm, ym)
    d = 2 * (ax * (my - by) + mx * (by - ay) + bx * (ay - my))
    if abs(d) < 1e-10:
        return [("L", x1, y1)]
    a2, m2, b2 = ax * ax + ay * ay, mx * mx + my * my, bx * bx + by * by
    cx = (a2 * (my - by) + m2 * (by - ay) + b2 * (ay - my)) / d
    cy = (a2 * (bx - mx) + m2 * (ax - bx) + b2 * (mx - ax)) / d
    r = math.dist((cx, cy), (ax, ay))
    a, b, mid = (math.atan2(py - cy, px - cx) for px, py in ((ax, ay), (bx, by), (mx, my)))
    sweep = (b - a) % (2 * math.pi)
    if (mid - a) % (2 * math.pi) > sweep:
        sweep -= 2 * math.pi
    back = (ratio * math.cos(tilt), ratio * math.sin(tilt), -math.sin(tilt), math.cos(tilt), 0, 0)
    out = []
    for step in arc(cx, cy, r, r, a, sweep):
        out.append(("C", *at(back, *step[1:3]), *at(back, *step[3:5]), *at(back, *step[5:7])))
    out[-1] = (*out[-1][:-2], x1, y1)
    return out


def curve(points, knots, degree):
    """A weighted B-spline as short straight steps, close enough to look like the curve."""
    n = len(points)
    degree = min(degree, n - 1)
    if degree < 1:
        return [("L", p[0], p[1]) for p in points[1:]]
    knots = list(knots)[:n + degree + 1]
    knots += [knots[-1]] * (n + degree + 1 - len(knots))
    for i in range(1, len(knots)):
        knots[i] = max(knots[i], knots[i - 1])
    lo, hi = knots[degree], knots[n]
    if hi - lo < 1e-12:
        return [("L", p[0], p[1]) for p in points[1:]]

    def spot(t):
        k = next((i for i in range(degree, n) if knots[i] <= t < knots[i + 1]), None)
        if k is None:
            k = max(i for i in range(degree, n) if knots[i] < knots[i + 1])
        d = [(points[j][0] * points[j][2], points[j][1] * points[j][2], points[j][2]) for j in range(k - degree, k + 1)]
        for r in range(1, degree + 1):
            for j in range(degree, r - 1, -1):
                i = j + k - degree
                wide = knots[i + degree - r + 1] - knots[i]
                a = (t - knots[i]) / wide if wide > 1e-12 else 0.0
                d[j] = tuple((1 - a) * d[j - 1][q] + a * d[j][q] for q in range(3))
        x, y, w = d[degree]
        return x / (w or 1), y / (w or 1)
    count = min(200, 12 * max(1, n - degree))
    return [*(("L", *spot(lo + (hi - lo) * i / count)) for i in range(1, count)), ("L", points[-1][0], points[-1][1])]


def read(path):
    """(the drawing's pages as a PDF, what was not drawn)"""
    drawing = Drawing(path)
    pages = list(drawing.canvases())
    return (pdf(pages) if pages else None), drawing.lost
