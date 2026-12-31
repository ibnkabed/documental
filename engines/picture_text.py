"""Change words written in a picture: the text is read on this machine, the typeface
nearest to it is found by its shape, and the new words are drawn in the same size, colour, weight and
slant where the old ones stood, after the old ones are filled in from around them (LaMa).

    read(path)                                  -> the picture's lines, each with its place
    match(path, box, text)                      -> the five nearest typefaces, colour, size, slant
    change(path, box, text, new, face=...)      -> "<name> - text.png" beside the original
"""
import re
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

import image_tools
import typeface
from words import say

ARABIC = typeface.ARABIC
SAME = 0.80   # a face this alike is the print's own, as far as the eye goes; below it the user is told


def opened(path):
    return ImageOps.exif_transpose(image_tools.load(Path(path)))


def _flat(im):
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB")


def read(path):
    """[{"text", "rtl", "box": [x0, y0, x1, y1], "words": [...]}], in the picture's own pixels."""
    import scan_to_text as st
    im = _flat(opened(path))
    k = 1.0
    if max(im.size) > 3000:
        k = 3000 / max(im.size)
    elif max(im.size) < 1400:   # Windows' reader misses small print
        k = min(3.0, 1400 / max(im.size))
    img = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    if k != 1.0:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    with tempfile.TemporaryDirectory(prefix="docpic") as tmp:
        words = st.reading(img, Path(tmp) / "a.png", 1 / k)
    out = []
    for group in st.boxes(words):
        text, rtl = st.reading_order(group)
        if not re.search(r"\w", text):
            continue
        out.append({"text": text, "rtl": rtl, "box": _around(group), "words": [
            {"text": w["text"], "box": _around([w])} for w in sorted(group, key=lambda w: w["x"], reverse=rtl)]})
    out.sort(key=lambda b: (b["box"][1], b["box"][0]))
    return out


def _around(ws):
    return [round(min(w["x"] for w in ws)), round(min(w["y"] for w in ws)),
            round(max(w["x"] + w["w"] for w in ws)), round(max(w["y"] + w["h"] for w in ws))]


def letters(img, box):
    """The ink inside a box grown a little: (coverage 0..1 over the whole grown box, its corner, the ink's
    colour, the ground's colour). Works for dark on light and light on dark."""
    x0, y0, x1, y1 = (round(v) for v in box)   # the window sends them as it holds them, in decimals
    h = max(6, y1 - y0)
    p = max(2, round(0.22 * h))
    X0, Y0, X1, Y1 = max(0, x0 - p), max(0, y0 - p), min(img.shape[1], x1 + p), min(img.shape[0], y1 + p)
    part = img[Y0:Y1, X0:X1].astype(np.float32)
    edge = np.concatenate([part[:2].reshape(-1, 3), part[-2:].reshape(-1, 3), part[:, :2].reshape(-1, 3), part[:, -2:].reshape(-1, 3)])
    ground = np.median(edge, 0)
    away = np.sqrt(((part - ground) ** 2).sum(2))
    level = away.max()
    if level < 25:
        return None
    t, _ = cv2.threshold((away / level * 255).astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    strong = away > max(20, t / 255 * level)
    core = away >= np.percentile(away[strong], 60) if strong.any() else strong
    ink = np.median(part[core], 0)
    span = max(1.0, float(np.sqrt(((ink - ground) ** 2).sum())))
    cover = np.clip(((part - ground) @ (ink - ground)) / span**2, 0, 1)
    # strokes only: what touches the edge of the box alone is a neighbour's
    n, lab, stats, _ = cv2.connectedComponentsWithStats((cover > 0.4).astype(np.uint8))
    keep = np.zeros(cover.shape, bool)
    for i in range(1, n):
        x, y, w, hh, area = stats[i]
        cx, cy = x + w / 2 + X0, y + hh / 2 + Y0
        if area >= 3 and x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1:
            keep |= lab == i
    near = cv2.dilate(keep.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    return np.where(near, cover, 0), (X0, Y0), ink, ground


def _crop(mask):
    ys, xs = np.nonzero(mask)
    return (slice(ys.min(), ys.max() + 1), slice(xs.min(), xs.max() + 1)) if len(xs) else None


def slanted(mask):
    """How far upright strokes lean (0 upright, about 0.2 italic): the lean that stands them straightest."""
    a = mask.astype(np.float32)
    h, w = a.shape
    best = (-1.0, 0.0)
    for s in np.arange(-0.05, 0.36, 0.05):
        m = np.float32([[1, s, -s * h / 2], [0, 1, 0]])
        cols = cv2.warpAffine(a, m, (w + h, h)).sum(0)
        v = float((np.diff(cols) ** 2).sum())
        if v > best[0]:
            best = (v, float(s))
    return best[1] if best[1] >= 0.1 else 0.0


def match(path, box, text):
    img = cv2.cvtColor(np.asarray(_flat(opened(path))), cv2.COLOR_RGB2BGR)
    return _match(img, box, text)


def _match(img, box, text):
    got = letters(img, box)
    if got is None:
        raise image_tools.Refuse(say("The writing could not be told from its background here"))
    cover, corner, colour, ground = got
    where = _crop(cover > 0.5)
    if where is None:
        raise image_tools.Refuse(say("The writing could not be told from its background here"))
    mask = cover[where] > 0.5
    k = 96 / mask.shape[0]
    big = cv2.resize(cover[where].astype(np.float32), None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC) > 0.5
    lean = 0.0 if ARABIC.search(text) else slanted(big)
    found = typeface.nearest(big, text)
    if not found:
        raise image_tools.Refuse(say("No font on this computer has all the letters of this text"))
    out = []
    for like, f in found:
        size = _size(f, text, mask.shape, lean and not f.italic)
        out.append({"family": f.family, "bold": f.bold, "italic": f.italic, "path": f.path, "index": f.index,
                    "likeness": round(like, 3), "size": round(size, 2)})
    b, g, r = (int(round(float(c))) for c in colour)
    return {"faces": out, "colour": f"#{r:02x}{g:02x}{b:02x}", "slant": round(lean, 2), "same": out[0]["likeness"] >= SAME,
            "ink": [corner[0] + where[1].start, corner[1] + where[0].start, corner[0] + where[1].stop, corner[1] + where[0].stop]}


def _size(face, text, shape, _lean):
    """Pixels an em at which the face's drawing of the text has the print's height and width."""
    a = typeface.ink(face, text, 200)
    return 200 * float(np.sqrt((shape[0] / a.shape[0]) * (shape[1] / a.shape[1]))) if a is not None else shape[0]


def _find(face, faces):
    for f in faces:
        if f.path == face["path"] and f.index == face["index"]:
            return f
    raise image_tools.Refuse(say("The chosen font was not found"))


def made(path, box, text, new, face=None, colour=None, size=None):
    """The picture with the words in `box` changed: (PIL picture, what match found)."""
    im = opened(path)
    img = cv2.cvtColor(np.asarray(_flat(im)), cv2.COLOR_RGB2BGR)
    found = _match(img, box, text)
    chosen = face or found["faces"][0]
    f = _find(chosen, typeface.faces())
    slant = found["slant"] if not f.italic else 0.0
    ix0, iy0, ix1, iy1 = found["ink"]
    size = float(size or chosen.get("size") or _size(f, text, (iy1 - iy0, ix1 - ix0), 0))
    # the old words out: their ink, a little wider, filled from around it
    cover, (X0, Y0), ink_, ground = letters(img, box)
    hole = np.zeros(img.shape[:2], np.uint8)
    grown = cv2.dilate((cover > 0.12).astype(np.uint8), np.ones((5, 5), np.uint8))
    hole[Y0:Y0 + cover.shape[0], X0:X0 + cover.shape[1]] = grown * 255
    part = img[Y0:Y0 + cover.shape[0], X0:X0 + cover.shape[1]]
    smooth = _smooth(part, grown)
    if smooth is not None:   # an even or evenly shaded ground needs no model
        # the whole place, not the letters alone: a JPEG leaves faint marks around them; its rim fades in
        h, w = grown.shape
        rim = max(2.0, min(h, w) * 0.08)
        yy, xx = np.mgrid[0:h, 0:w]
        soft = np.clip(np.minimum(np.minimum(yy, h - 1 - yy), np.minimum(xx, w - 1 - xx)) / rim, 0, 1)
        soft = np.maximum(soft, grown)[..., None]
        clean = img.copy()
        clean[Y0:Y0 + h, X0:X0 + w] = np.round(smooth * soft + part * (1 - soft)).astype(np.uint8)
        clean = Image.fromarray(clean[:, :, ::-1])
    else:
        clean = image_tools.fill(Image.fromarray(img[:, :, ::-1]), Image.fromarray(hole))
    if new.strip():
        rtl = bool(ARABIC.search(new)) if ARABIC.search(new) or ARABIC.search(text) else False
        old, drawn = typeface.draw(f, text, size, slant), typeface.draw(f, new, size, slant)
        if drawn is None:
            raise image_tools.Refuse(say("The font {0} does not have all the letters of the new text; choose another", f.family))
        ys, xs = np.nonzero(old[0] > 110)
        base = iy0 - ys.min() + old[2]          # the old words' baseline on the picture
        a, start, up = drawn
        nx = np.nonzero(a.max(0) > 110)[0]
        centred = _centred(box, img.shape[1])
        if centred:
            x = (ix0 + ix1) / 2 - (nx.min() + nx.max() + 1) / 2
        elif rtl:
            x = ix1 - (nx.max() + 1)
        else:
            x = ix0 - nx.min()
        x, y = int(round(x)), int(round(base - up))
        ink = np.array(_rgb(colour or found["colour"]), np.float32)
        canvas = np.asarray(clean).astype(np.float32).copy()
        a = _as_soft(a, cover)
        h, w = canvas.shape[:2]
        sx, sy = max(0, -x), max(0, -y)
        ex, ey = min(a.shape[1], w - x), min(a.shape[0], h - y)
        if ex <= sx or ey <= sy:
            raise image_tools.Refuse(say("The new text falls outside the picture"))
        cov = (a[sy:ey, sx:ex].astype(np.float32) / 255)[..., None]
        spot = canvas[y + sy:y + ey, x + sx:x + ex]
        canvas[y + sy:y + ey, x + sx:x + ex] = spot * (1 - cov) + ink * cov
        clean = Image.fromarray(canvas.clip(0, 255).astype(np.uint8))
        found["overflow"] = bool(x < 0 or x + a.shape[1] > w)
    if im.mode == "RGBA":
        clean = clean.convert("RGBA")
        clean.putalpha(im.getchannel("A"))
    return clean, found


def _smooth(part, grown):
    """The ground under the words when it is one colour or a plain shading, continued from what shows
    around them; None when it holds more than that (a photo, a texture), which the model fills."""
    h, w = grown.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    yy, xx = yy / h - 0.5, xx / w - 0.5
    terms = np.stack([np.ones_like(xx), xx, yy, xx * yy, xx * xx, yy * yy], -1)
    bare = grown == 0
    if bare.sum() < 60:
        return None
    a, b = terms[bare], part[bare].astype(np.float32)
    k, *_ = np.linalg.lstsq(a, b, rcond=None)
    off = np.abs(a @ k - b).max(1)
    if float(np.percentile(off, 98)) > 8 or float(off.mean()) > 3:
        return None
    return (terms @ k).clip(0, 255).astype(np.uint8)


def _as_soft(drawn, cover):
    """The new letters' edges as soft as the old ones': a photographed print is not sharp."""
    edge = float(((cover > 0.15) & (cover < 0.85)).sum()) / max(1.0, float((cover > 0.5).sum()))
    a = drawn.astype(np.float32)
    mine = float(((a > 38) & (a < 217)).sum()) / max(1.0, float((a > 128).sum()))
    if edge <= mine * 1.2:
        return drawn
    best = drawn
    for s in (0.4, 0.6, 0.8, 1.0, 1.3, 1.6, 2.0):
        b = cv2.GaussianBlur(a, (0, 0), s)
        best = b
        if float(((b > 38) & (b < 217)).sum()) / max(1.0, float((b > 128).sum())) >= edge:
            break
    return best


def _centred(box, width):
    """Words standing in the middle of the picture stay in its middle."""
    return abs((box[0] + box[2]) / 2 - width / 2) < 0.02 * width


def _rgb(colour):
    c = colour.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def change(path, box, text, new, face=None, colour=None, size=None):
    src = Path(path)
    print("STAGE: " + say("Changing the text in the picture"), flush=True)
    im, found = made(src, box, text, new, face, colour, size)
    chosen = face or found["faces"][0]
    if (face is None and not found["same"]) or chosen.get("likeness", 1) < SAME:
        print("WARN: " + say("The exact font was not found; the text was written in the nearest: {0}", chosen['family']), flush=True)
    if found.get("overflow"):
        print("WARN: " + say("The new text is longer than its place and part of it left the picture"), flush=True)
    out = image_tools.save(im, image_tools.out_path(src.with_name(re.sub(r" - text( \(\d+\))?$", "", src.stem) + src.suffix), "text", image_tools.keep_ext(src)))
    print(f"-> {out}", flush=True)
    return str(out)
