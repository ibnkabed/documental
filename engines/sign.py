"""My signature: the user's own signature pictures, from the signatures folder under the app's data
(or the one DOCUMENTAL_SIGNATURES names; read only), put on a PDF.

    python -X utf8 sign.py list
    python -X utf8 sign.py preview <file.pdf> <page> <out.png>        a page as it is seen, for placing
    python -X utf8 sign.py place --sig=<png> --page=N --at=x0,y0,x1,y1 <file.pdf>
            the signature, clear, in that box (fractions 0..1 of the page as seen) -> "<name> - signed.pdf"
    python -X utf8 sign.py mark --sig=<png> --width=0.8 --opacity=1 [--pages=1-3] <file.pdf>
            a mark on every page (or the pages given), centred, its width a share of the page's,
            over the content (the faint signatures are see-through) -> "<name> - marked.pdf"

Nothing leaves the machine; the original is never touched. Prints "-> <file>".
"""
import json
import os
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_tools import Refuse, open_pdf, out_path, pages_of, visible_to_unrotated  # noqa: E402
from words import say  # noqa: E402
import places  # noqa: E402


def folder():
    """Where the user keeps signature pictures; made when first asked for."""
    named = os.environ.get("DOCUMENTAL_SIGNATURES")
    where = Path(named) if named else places.data_dir() / "signatures"
    where.mkdir(parents=True, exist_ok=True)
    return where


def signatures():
    return sorted(str(p) for p in folder().iterdir() if p.is_file() and p.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg"))


def add(src):
    """A signature picture into the folder, as a PNG. One without a see-through background is taken for ink on
    paper: the paper goes, by how light it is, and the ink keeps its colour."""
    import numpy as np
    from PIL import Image, ImageOps

    import image_open
    im = ImageOps.exif_transpose(image_open.open_image(src)).convert("RGBA")
    im.thumbnail((2400, 2400))
    a = np.asarray(im).copy()
    if a[:, :, 3].min() > 250:
        light = a[:, :, :3].astype(np.float32).mean(2)
        paper = np.percentile(light, 90)
        ink = np.clip((paper - 18 - light) / max(paper * 0.35, 1), 0, 1)
        if ink.max() < 0.2:
            raise SystemExit(say("No ink was found in this picture"))
        a[:, :, 3] = (ink * 255).astype(np.uint8)
        rows, cols = np.where(a[:, :, 3] > 40)
        a = a[max(rows.min() - 8, 0):rows.max() + 9, max(cols.min() - 8, 0):cols.max() + 9]
    dst, n = folder() / f"{src.stem}.png", 2
    while dst.exists():
        dst, n = folder() / f"{src.stem} ({n}).png", n + 1
    Image.fromarray(a).save(dst)
    return str(dst)


def picture(sig, opacity=1.0):
    """The signature as PNG bytes, its transparency kept and multiplied by opacity."""
    pix = pymupdf.Pixmap(str(sig))
    if not pix.alpha:
        pix = pymupdf.Pixmap(pix, 1)
    if opacity < 0.999:
        a = bytearray(pix.samples_mv[pix.n - 1::pix.n])
        pix.set_alpha(bytes(int(v * opacity) for v in a))
    return pix.tobytes("png"), pix.width, pix.height


def fit(box, w, h):
    """The largest rectangle of the picture's shape inside box, centred."""
    k = min(box.width / w, box.height / h)
    cw, ch = w * k, h * k
    x, y = box.x0 + (box.width - cw) / 2, box.y0 + (box.height - ch) / 2
    return pymupdf.Rect(x, y, x + cw, y + ch)


def stamp(page, seen_box, data):
    """The picture in seen_box (the page as it is seen), upright as it is seen: a turned page is drawn unturned
    and turned back, as pdf_tools' watermark does."""
    turn = page.rotation
    box = visible_to_unrotated(page, seen_box)
    page.set_rotation(0)
    page.insert_image(box, stream=data, rotate=turn, overlay=True)
    page.set_rotation(turn)


def preview(pdf, page, out):
    doc = open_pdf(pdf)
    if not 1 <= page <= doc.page_count:
        raise Refuse(say("The page number is outside the file"))
    pix = doc[page - 1].get_pixmap(dpi=110)
    pix.save(out)
    print(json.dumps({"pages": doc.page_count, "width": pix.width, "height": pix.height}))


def place(pdf, opt):
    sig = Path(opt["sig"])
    doc = open_pdf(pdf)
    n = int(opt.get("page", 1))
    if not 1 <= n <= doc.page_count:
        raise Refuse(say("The page number is outside the file"))
    page = doc[n - 1]
    x0, y0, x1, y1 = (float(v) for v in opt["at"].split(","))
    seen = page.rect   # the page as it is seen (after its rotation)
    box = pymupdf.Rect(seen.x0 + x0 * seen.width, seen.y0 + y0 * seen.height, seen.x0 + x1 * seen.width, seen.y0 + y1 * seen.height)
    data, w, h = picture(sig)
    stamp(page, fit(box, w, h), data)
    out = out_path(pdf, "signed")
    doc.save(out, garbage=3, deflate=True)
    return out


def mark(pdf, opt):
    sig = Path(opt["sig"])
    doc = open_pdf(pdf)
    share = min(1.0, max(0.1, float(opt.get("width", 0.8))))
    data, w, h = picture(sig, min(1.0, max(0.05, float(opt.get("opacity", 1)))))
    for i in pages_of(opt.get("pages", ""), doc.page_count):
        page = doc[i]
        seen = page.rect
        cw = seen.width * share
        ch = cw * h / w
        if ch > seen.height * 0.9:
            ch = seen.height * 0.9
            cw = ch * w / h
        box = pymupdf.Rect(seen.x0 + (seen.width - cw) / 2, seen.y0 + (seen.height - ch) / 2,
                           seen.x0 + (seen.width + cw) / 2, seen.y0 + (seen.height + ch) / 2)
        stamp(page, box, data)
    out = out_path(pdf, "marked")
    doc.save(out, garbage=3, deflate=True)
    return out


def main():
    args = sys.argv[1:]
    try:
        if args[:1] == ["list"]:
            print(json.dumps(signatures(), ensure_ascii=False))
            return
        if args[:1] == ["preview"] and len(args) == 4:
            preview(args[1], int(args[2]), args[3])
            return
        if args[:1] in (["place"], ["mark"]):
            opt = {a[2:].split("=", 1)[0]: a.split("=", 1)[1] for a in args[1:] if a.startswith("--") and "=" in a}
            files = [a for a in args[1:] if not a.startswith("--")]
            if len(files) != 1 or "sig" not in opt or not Path(opt["sig"]).is_file():
                raise Refuse(say("Choose one PDF file and a signature"))
            out = (place if args[0] == "place" else mark)(files[0], opt)
            print(f"-> {out}")
            return
        print(__doc__)
        sys.exit(2)
    except Refuse as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
