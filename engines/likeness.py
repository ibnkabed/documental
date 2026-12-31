"""How close an editing copy is to its original, in percent: the share of the pages' ink
whose letters, pictures and lines match in every property, never more than the drawn pages themselves allow.

Every page is drawn twice. MuPDF's drawing says which ink belongs to which letter, picture or line, and each
of those is looked for in the copy: is it there, is it the same letter, of the same size, colour and place,
and drawn with the same shape (which tells a typeface whatever its name is). Documental's own drawing of both
pages is then laid one over the other, and any ink that differs there counts as different too. So a small
change cannot hide, and a fault in reading one file cannot pass for a match.
"""
import json
import tempfile
import unicodedata
from pathlib import Path

import numpy as np
import pymupdf

DPI = 144
PROPERTIES = ("letters", "size", "typeface", "colour", "place", "pictures", "lines", "page")
FAR = 60              # a pixel this far from every neighbour in the other drawing is another colour
INK = 24              # and one this far from its page's paper is ink
PIXELS = 24_000_000   # the most a drawn page takes


# ---------- drawings ----------

def _scale(page):
    area = max(1.0, page.rect.width * page.rect.height)
    return min(DPI / 72, (PIXELS / area) ** 0.5)


def _drawn(page, k):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(k, k), alpha=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)


def _paper(img):
    """The page's commonest colour."""
    small = (img[::7, ::7].reshape(-1, 3) >> 3).astype(np.int32)
    keys, n = np.unique(small[:, 0] << 10 | small[:, 1] << 5 | small[:, 2], return_counts=True)
    top = int(keys[n.argmax()])
    return np.array([top >> 10, top >> 5 & 31, top & 31]) * 8 + 4


def _ink(img, paper):
    return np.abs(img.astype(np.int16) - paper).max(2) > INK


def differing(a, b):
    """Where neither drawing holds, within a pixel, what the other shows: edges softened otherwise are the same."""
    import cv2
    out = np.zeros(a.shape[:2], bool)
    core = np.ones((3, 3), np.uint8)
    for x, y in ((a, b), (b, a)):
        low, high = cv2.erode(y, core), cv2.dilate(y, core)
        under = np.maximum(cv2.subtract(low, x), cv2.subtract(x, high)).max(2)
        out |= under > FAR
    return out


def _same_size(a, b):
    h, w = max(a.shape[0], b.shape[0]), max(a.shape[1], b.shape[1])

    def whole(x):
        if x.shape[:2] == (h, w):
            return x
        out = np.full((h, w, 3), 255, np.uint8)
        out[:x.shape[0], :x.shape[1]] = x
        return out
    return whole(a), whole(b)


# ---------- what a page holds ----------

def _letters(page):
    """Every visible glyph: (text, box, origin, size, colour); one place holds one glyph of a kind."""
    out = []
    for span in page.get_texttrace():
        if span.get("type") == 3 or span.get("opacity", 1) == 0:
            continue
        colour = tuple(round(c, 3) for c in span["color"]) if span["color"] else ()
        for code, _gid, origin, box in span["chars"]:
            text = chr(code) if 0 < code < 0x110000 else ""
            if text.isspace():
                continue
            out.append((text, box, origin, span["size"], colour))
    return out


def _readable(text):
    return bool(text) and text != "\ufffd" and unicodedata.category(text[0]) not in ("Co", "Cc", "Cn", "Cs")


def _rgb(colour):
    if len(colour) == 1:
        return (colour[0],) * 3
    if len(colour) == 4:
        c, m, y, k = colour
        return tuple((1 - v) * (1 - k) for v in (c, m, y))
    return colour if len(colour) == 3 else (0, 0, 0)


def _far_colour(a, b):
    return max(abs(x - y) for x, y in zip(_rgb(a), _rgb(b), strict=True)) > 0.04


class _Near:
    """Things by their place."""
    def __init__(self, things, at, cell=8.0):
        self.cells, self.cell, self.at = {}, cell, at
        for t in things:
            x, y = at(t)
            self.cells.setdefault((int(x // cell), int(y // cell)), []).append(t)

    def __call__(self, x, y, reach):
        c, n = self.cell, int(reach // self.cell) + 1
        i, j = int(x // c), int(y // c)
        for a in range(i - n, i + n + 1):
            for b in range(j - n, j + n + 1):
                for t in self.cells.get((a, b), ()):
                    u, v = self.at(t)
                    if abs(u - x) <= reach and abs(v - y) <= reach:
                        yield t


def _middle(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _cut(box, k, shape, room=0):
    x0, y0 = max(0, int(box[0] * k) - room), max(0, int(box[1] * k) - room)
    x1, y1 = min(shape[1], int(np.ceil(box[2] * k)) + room), min(shape[0], int(np.ceil(box[3] * k)) + room)
    return slice(y0, max(y0, y1)), slice(x0, max(x0, x1))


def _letter_faults(a, b, wrong, k, note):
    """Marks in `wrong` where a letter of the original is not in the copy as it was."""
    near = _Near(b, lambda c: c[2])
    boxes = _Near(b, lambda c: _middle(c[1]))
    for text, box, origin, size, colour in a:
        where = _cut(box, k, wrong.shape)
        shape_differs = bool(wrong[where].any())
        reach = max(1.0, 0.6 * size)
        same = [c for c in near(*origin, 0.35) if abs(c[3] - size) <= 0.03 * size]
        if same and not shape_differs:
            if any(not _far_colour(c[4], colour) for c in same):
                continue
            fault = "colour"
        else:
            others = list(near(*origin, reach)) or list(boxes(*_middle(box), reach))
            if not others:
                fault = "letters"
            else:
                c = min(others, key=lambda c: (c[0] != text, abs(c[2][0] - origin[0]) + abs(c[2][1] - origin[1])))
                read = _readable(text) and _readable(c[0])
                if read and unicodedata.normalize("NFKC", c[0]) != unicodedata.normalize("NFKC", text) and shape_differs:
                    fault = "letters"
                elif abs(c[3] - size) > 0.03 * size:
                    fault = "size"
                elif _far_colour(c[4], colour):
                    fault = "colour"
                elif max(abs(c[2][0] - origin[0]), abs(c[2][1] - origin[1])) > 0.35:
                    # joined letters may share one origin or be drawn from another; what is seen decides
                    if not shape_differs:
                        continue
                    fault = "place"
                elif shape_differs:
                    fault = "typeface"
                else:
                    continue
        note(fault, where)


def _pictures(page):
    return [(i["digest"], i["bbox"]) for i in page.get_image_info(hashes=True)]


def _lines(page):
    out = []
    for d in page.get_drawings():
        if d["rect"].is_infinite or (not d.get("color") and not d.get("fill")):
            continue
        out.append((tuple(d["rect"]), d.get("fill"), d.get("color"), round(d.get("width") or 0, 2), len(d["items"])))
    return out


def _close(a, b, by=0.5):
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= by


def _thing_faults(a, b, wrong, k, note):
    """Pictures and lines: the same thing at the same place, or what became of it."""
    pics_a, pics_b = _pictures(a), _pictures(b)
    for digest, box in pics_a:
        where = _cut(box, k, wrong.shape)
        if any(_close(box, other, 0.6) for _, other in pics_b) and not wrong[where].any():
            continue
        if any(d == digest and _close(box, other, 0.6) for d, other in pics_b):
            continue   # whatever differs there lies over the picture and is told by itself
        note("pictures", where)
    lines_b = _lines(b)
    near = _Near(lines_b, lambda d: d[0][:2], 16.0)
    for rect, fill, colour, width, items in _lines(a):
        where = _cut(rect, k, wrong.shape, 1)
        here = [d for d in near(*rect[:2], 0.6) if _close(rect, d[0], 0.6)]
        if any(_alike(d, fill, colour, width) for d in here):
            continue
        if not here and not wrong[where].any():
            continue   # drawn by another step of the page (a clip, a form), and seen the same
        note("colour" if here else "lines", where)


def _alike(d, fill, colour, width):
    def same(x, y):
        return (not x and not y) or (bool(x) and bool(y) and not _far_colour(tuple(x), tuple(y)))
    return same(d[1], fill) and same(d[2], colour) and abs(d[3] - width) <= 0.15


# ---------- pages ----------

def _own(files, page, tmp):
    """A page of both files in Documental's own drawing, or None when it could not be drawn."""
    import cv2
    import documental
    out = []
    for n, f in enumerate(files):
        png = Path(tmp) / f"{n}.png"
        steps = [{"tool": "doc_open", "args": {"path": str(f)}},
                 {"tool": "page_render", "args": {"doc": 1, "page": page + 1, "dpi": 100}, "out": str(png)}]
        report = json.loads(documental.craft(json.dumps(steps), str(tmp)))
        if not report["ok"]:
            return None
        out.append(cv2.imread(str(png), cv2.IMREAD_COLOR))
    return out if all(x is not None for x in out) else None


def _looks(a, b, own):
    """A scan: its ink only, thick against thin and paper against paper being the reader's cleaning."""
    import cv2
    a, b = own or (a, b)
    turns = [np.rot90(a, t) for t in range(4)] if a.shape[0] != b.shape[0] or a.shape[1] != b.shape[1] else [a]
    best = None
    for t in turns:
        if abs(t.shape[0] / t.shape[1] - b.shape[0] / b.shape[1]) > 0.02:
            continue
        masks = []
        for x in (t, b):
            grey = cv2.cvtColor(cv2.resize(np.ascontiguousarray(x), (b.shape[1], b.shape[0]), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            flat = cv2.divide(grey, cv2.medianBlur(grey, 51), scale=255)
            masks.append((flat < 170).astype(np.uint8))
        wide = [cv2.dilate(m, np.ones((5, 5), np.uint8)) for m in masks]
        off = int((masks[0] & ~wide[1] & 1).sum() + (masks[1] & ~wide[0] & 1).sum())
        ink = int(masks[0].sum() + masks[1].sum())
        if best is None or off / max(ink, 1) < best[0] / max(best[1], 1):
            best = off, ink
    return best or (1, 1)


def page_measure(a, b, own=None, scan=False):
    """(ink that differs, all ink, {property: ink that differs in it}) of one page."""
    k = _scale(a)
    img_a, img_b = _drawn(a, k), _drawn(b, k)
    if scan:
        off, ink = _looks(img_a, img_b, own)
        return off, ink, {}
    sizes = max(abs(a.rect.width - b.rect.width), abs(a.rect.height - b.rect.height)) > 0.5 or a.rotation != b.rotation
    img_a, img_b = _same_size(img_a, img_b)
    paper = _paper(img_a)
    ink = _ink(img_a, paper) | _ink(img_b, paper)
    seen = differing(img_a, img_b)
    if own:
        import cv2
        both = _same_size(*own)
        other = differing(*both).astype(np.uint8)
        if other.any():
            seen |= cv2.resize(other, (ink.shape[1], ink.shape[0]), interpolation=cv2.INTER_NEAREST).astype(bool)
    bad, props, told = seen.copy(), {}, np.zeros_like(seen)

    def note(what, where):
        here = ink[where] | seen[where]
        n = int((here & ~told[where]).sum())
        if n:
            props[what] = props.get(what, 0) + n
            told[where] |= here
            bad[where] |= ink[where]
    letters_a, letters_b = _letters(a), _letters(b)
    _letter_faults(letters_a, letters_b, seen, k, note)
    _thing_faults(a, b, seen, k, note)
    # what the copy has and the original has not
    if (seen & ~told).any():
        near = _Near(letters_a, lambda c: c[2])
        for _t, box, origin, size, _c in letters_b:
            where = _cut(box, k, seen.shape)
            if (seen[where] & ~told[where]).any() and not any(near(*origin, 0.6 * size)):
                note("letters", where)
        pics = _pictures(a)
        for digest, box in _pictures(b):
            if not any(d == digest and _close(box, o, 0.6) for d, o in pics):
                note("pictures", _cut(box, k, seen.shape))
        rest = int((seen & ~told).sum())
        if rest:
            props["page"] = rest
    ink |= seen
    total = int(ink.sum())
    if sizes:
        props["page"] = max(1, total)
        return max(1, total), max(1, total), props
    return int((bad & ink).sum()), total, props


def shown(bad, total):
    """The figure as it is said: rounded down, and 100 only when nothing at all differs."""
    if not bad:
        return "100%"
    exact = 100 * (1 - bad / max(total, 1))
    if exact >= 99:
        return f"{min(99.9, int(exact * 10) / 10):.1f}%"
    return f"{max(0, int(exact))}%"


def measure(original, copy, words=None, turn=None, stop=lambda: False):
    """The likeness of two files. `turn`: a context each page is measured in, so other work gets its turn."""
    import contextlib

    import scan_to_text
    a, b = pymupdf.open(original), pymupdf.open(copy)
    bad = total = 0
    props, differ, unread = {}, [], []
    with turn or contextlib.nullcontext():
        scans = set(scan_to_text.scanned_pages(a))
        texts = set(scan_to_text.scanned_pages(b))
    scans -= {n for n in scans if n in texts and n < b.page_count and not b[n].get_text().strip()}   # left a picture: like any page
    pages = max(a.page_count, b.page_count)
    with tempfile.TemporaryDirectory(prefix="dclike-") as tmp:
        for n in range(pages):
            if stop():
                return None
            if n >= min(a.page_count, b.page_count):
                bad, total = bad + 1, total + 1
                props["page"] = props.get("page", 0) + 1
                differ.append(n + 1)
                continue
            with turn or contextlib.nullcontext():
                try:
                    files = []
                    for i, d in enumerate((a, b)):
                        one = pymupdf.open()
                        one.insert_pdf(d, from_page=n, to_page=n)
                        files.append(Path(tmp) / f"{i}.pdf")
                        one.save(files[-1])
                    off, ink, why = page_measure(a[n], b[n], _own(files, 0, tmp), n in scans)
                except (RuntimeError, ValueError, MemoryError, pymupdf.mupdf.FzErrorBase):
                    unread.append(n + 1)
                    continue
            bad, total = bad + off, total + ink
            if off:
                differ.append(n + 1)
            for p, v in why.items():
                props[p] = props.get(p, 0) + v
    measured = pages - len(unread)
    return {"figure": shown(bad, total) if measured else None, "properties": {p: shown(v, total) for p, v in props.items()},
            "pages": differ[:500], "unmeasured": unread[:500], "count": pages, "scans": len(scans), "words": words}
