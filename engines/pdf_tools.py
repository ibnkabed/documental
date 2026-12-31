"""The everyday PDF tools (from what iLovePDF offers), all on this machine,
no model and no network: merge, split, compress, rotate, organize (reorder or delete pages),
crop, PDF to images, images to PDF, page numbers, watermark, protect and unlock with a
password, repair, PDF/A, PDF to Word / Excel / PowerPoint, and compare two PDFs.

Every tool writes a new file (or a new folder) beside the first input and never touches an
original. The last line "-> <path>" names what was made, as the other scripts of Documental do;
"WARN: " lines are notes for the main window's status line.

Usage: python -X utf8 pdf_tools.py <tool> [--key=value ...] <file> [<file> ...]
  merge                         files in the given order -> "<first> - merged.pdf"
  split   --pages=1-3,4,7-  | --every=N | --each   -> folder "<name> - split"
  compress --level=light|medium|strong               -> "<name> - compressed.pdf"
  rotate  --angle=90|180|270 [--pages=..]            -> "<name> - rotated.pdf"
  organize --order=3,1,2-5 | --delete=2,4            -> "<name> - organized.pdf"
  crop    --auto | --mm=top,right,bottom,left [--pages=..]  -> "<name> - cropped.pdf"
  images  --format=png|jpg --dpi=150                 -> folder "<name> - images"
  frompics [--size=a4|image]   images in order       -> "<first> - pictures.pdf"
  numbers --position=bottom-center --format="{n} / {total}" --start=1 --skip=0
                                                     -> "<name> - numbered.pdf"
  watermark --text=... --opacity=0.15 --angle=45 --size=60 [--pages=..]
                                                     -> "<name> - watermarked.pdf"
  protect  (password in DOCUMENTAL_PASSWORD)             -> "<name> - protected.pdf"
  unlock   (password in DOCUMENTAL_PASSWORD, may be empty) -> "<name> - unlocked.pdf"
  repair                                             -> "<name> - repaired.pdf"
  pdfa                                               -> "<name> - pdfa.pdf"
  word | excel | pptx                                -> "<name>.docx" / ".xlsx" / ".pptx"
  compare  two files                                 -> "<first> - compare.pdf"
"""
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # the engines beside this one

from image_open import EXTS as IMAGES  # noqa: E402 - every picture Documental opens
import places  # noqa: E402
from words import comma, say  # noqa: E402
A4 = pymupdf.paper_rect("a4")


class Refuse(Exception):
    """A message for the user, in Arabic: the tool cannot do what was asked."""


def warn(text):
    print("WARN: " + text, flush=True)


def stage(text):
    print("STAGE: " + text, flush=True)


# ---------- helpers ----------

def out_path(src, suffix, ext=".pdf"):
    """'<name> - suffix.pdf' beside src; a number is added when that name is taken, so an
    earlier result is never written over (and never the input itself)."""
    src = Path(src)
    base = src.stem + (" - " + suffix if suffix else "")
    p = src.with_name(base + ext)
    n = 2
    while p.exists() or p.resolve() == src.resolve():
        p = src.with_name(f"{base} ({n}){ext}")
        n += 1
    return p


def out_dir(src, suffix):
    p = Path(src).with_name(Path(src).stem + " - " + suffix)
    n = 2
    while p.exists():
        p = Path(src).with_name(f"{Path(src).stem} - {suffix} ({n})")
        n += 1
    p.mkdir()
    return p


def open_pdf(path):
    try:
        doc = pymupdf.open(path)
    except Exception as e:  # noqa: BLE001
        raise Refuse(say("Could not open {0}. Is the file damaged? Try “Repair a file”", Path(path).name)) from e
    if doc.needs_pass:
        pw = os.environ.get("DOCUMENTAL_PASSWORD", "")
        if not pw or not doc.authenticate(pw):
            raise Refuse(say("{0} is locked with a password: open it first with “Unlock a file”", Path(path).name))
    return doc


def pages_of(spec, count):
    """'1-3,5,8-' (1-based, '-' alone to the end, 'last' the last page) -> 0-based list in
    the given order, repeats kept. Empty spec -> every page."""
    if not spec or not spec.strip():
        return list(range(count))
    out = []
    for part in spec.replace("،", ",").replace(" ", "").split(","):
        if not part:
            continue
        part = part.lower().replace("last", str(count)).replace("آخر", str(count))
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                a = int(a) if a else 1
                b = int(b) if b else count
                step = 1 if b >= a else -1
                out.extend(range(a, b + step, step))
            else:
                out.append(int(part))
        except ValueError as e:
            raise Refuse(say("The page numbers “{0}” were not understood: write them like 1-3,5,8-", spec)) from e
    bad = [n for n in out if n < 1 or n > count]
    if bad:
        raise Refuse(say("The file has {0} page(s); there is no page {1}", count, bad[0]))
    return [n - 1 for n in out]


def save(doc, dst, **kw):
    doc.save(str(dst), garbage=3, deflate=True, **kw)
    return dst


def visible_to_unrotated(page, rect):
    """A rectangle as the page is seen (after /Rotate) -> the coordinates PyMuPDF's
    insert_* calls take (the unrotated page)."""
    return pymupdf.Rect(rect) * page.derotation_matrix


# ---------- page tools ----------

def merge(files, opt):
    out = pymupdf.open()
    for f in files:
        stage(say("Merge ") + Path(f).name)
        if Path(f).suffix.lower() in IMAGES:
            src = picture_doc([f], "image")
        else:
            src = open_pdf(f)
        start = out.page_count
        out.insert_pdf(src)
        toc = out.get_toc(simple=False)
        out.set_toc(toc + [[1, Path(f).stem, start + 1]])
    if out.page_count == 0:
        raise Refuse(say("There are no pages to merge"))
    return save(out, out_path(files[0], "merged"))


def split(files, opt):
    src = open_pdf(files[0])
    n = src.page_count
    if "each" in opt:
        groups = [[i] for i in range(n)]
    elif opt.get("every"):
        k = max(1, int(opt["every"]))
        groups = [list(range(i, min(i + k, n))) for i in range(0, n, k)]
    else:
        spec = opt.get("pages", "")
        if not spec:
            raise Refuse(say("Write the groups like 1-3,4-6, or choose “every page a file”"))
        groups = [pages_of(p, n) for p in spec.replace("،", ",").split(",") if p.strip()]
    folder = out_dir(files[0], "split")
    stem = Path(files[0]).stem
    for g in groups:
        part = pymupdf.open()
        for i in g:
            part.insert_pdf(src, from_page=i, to_page=i)
        name = f"{stem} - p{g[0] + 1}" + (f"-{g[-1] + 1}" if len(g) > 1 else "") + ".pdf"
        save(part, folder / name)
    print(say("{0} file(s)", len(groups)), flush=True)
    return folder


def compress(files, opt):
    src = Path(files[0])
    doc = open_pdf(src)
    level = opt.get("level", "medium")
    stage(say("Compressing pictures"))
    if level == "medium":
        doc.rewrite_images(dpi_threshold=180, dpi_target=150, quality=75)
    elif level == "strong":
        doc.rewrite_images(dpi_threshold=120, dpi_target=100, quality=55)
    try:
        doc.subset_fonts()
    except Exception:  # noqa: BLE001 - a font left whole only costs size
        pass
    dst = out_path(src, "compressed")
    doc.save(str(dst), garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
             clean=True, use_objstms=1)
    before, after = src.stat().st_size, dst.stat().st_size
    if after >= before:
        shutil.copyfile(src, dst)
        warn(say("The file was already compressed and did not get smaller; try a stronger level"))
    else:
        print(say("{0} MB → {1} MB ({2}% smaller)", format(before / 1048576, ".2f"), format(after / 1048576, ".2f"), 100 - after * 100 // before), flush=True)
    return dst


def rotate(files, opt):
    doc = open_pdf(files[0])
    angle = int(opt.get("angle", "90")) % 360
    if angle % 90:
        raise Refuse(say("Rotation is by multiples of 90 degrees only"))
    for i in set(pages_of(opt.get("pages", ""), doc.page_count)):
        p = doc[i]
        p.set_rotation((p.rotation + angle) % 360)
    return save(doc, out_path(files[0], "rotated"))


def organize(files, opt):
    doc = open_pdf(files[0])
    n = doc.page_count
    if opt.get("order"):
        keep = pages_of(opt["order"], n)
    elif opt.get("delete"):
        gone = set(pages_of(opt["delete"], n))
        keep = [i for i in range(n) if i not in gone]
    else:
        raise Refuse(say("Write the new order, or the pages to delete"))
    if not keep:
        raise Refuse(say("No page would be left"))
    doc.select(keep)
    return save(doc, out_path(files[0], "organized"))


def content_box(page):
    """The ink of the page as it is seen, in points, or None for a blank page."""
    pix = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
    w, h, s = pix.width, pix.height, pix.samples
    rows = [y for y in range(h) if min(s[y * w:(y + 1) * w]) < 235]
    if not rows:
        return None
    cols = [x for x in range(w) if min(s[x::w][rows[0]:rows[-1] + 1]) < 235]
    sx, sy = page.rect.width / w, page.rect.height / h
    return pymupdf.Rect(cols[0] * sx, rows[0] * sy, (cols[-1] + 1) * sx, (rows[-1] + 1) * sy)


def crop(files, opt):
    doc = open_pdf(files[0])
    mm = 72 / 25.4
    for i in pages_of(opt.get("pages", ""), doc.page_count):
        page = doc[i]
        seen = page.rect
        if "auto" in opt:
            box = content_box(page)
            if box is None:
                continue
            pad = 6 * mm
            box = pymupdf.Rect(box.x0 - pad, box.y0 - pad, box.x1 + pad, box.y1 + pad) & seen
        else:
            try:
                t, r, b, l = (float(v) * mm for v in opt.get("mm", "10,10,10,10").replace("،", ",").split(","))
            except ValueError as e:
                raise Refuse(say("Write the margins in millimetres like this: top,right,bottom,left")) from e
            box = pymupdf.Rect(seen.x0 + l, seen.y0 + t, seen.x1 - r, seen.y1 - b)
            if box.is_empty or box.width < 20 or box.height < 20:
                raise Refuse(say("The margins are larger than the page"))
        # the box is in the page as seen; the cropbox is in the unrotated page, from its top left
        un = visible_to_unrotated(page, box)
        cb = page.cropbox
        un = pymupdf.Rect(un.x0 + cb.x0, un.y0 + cb.y0, un.x1 + cb.x0, un.y1 + cb.y0) & page.mediabox
        page.set_cropbox(un)
    return save(doc, out_path(files[0], "cropped"))


def images(files, opt):
    doc = open_pdf(files[0])
    fmt = "jpg" if opt.get("format", "png").lower() in ("jpg", "jpeg") else "png"
    dpi = max(50, min(600, int(opt.get("dpi", "150"))))
    folder = out_dir(files[0], "images")
    for i, page in enumerate(doc):
        stage(say("Page {0} of {1}", i + 1, doc.page_count))
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        name = folder / f"page-{i + 1:03}.{fmt}"
        if fmt == "jpg":
            pix.save(str(name), jpg_quality=90)
        else:
            pix.save(str(name))
    return folder


def picture_doc(files, size):
    import image_open
    out = pymupdf.open()
    for f in files:
        if image_open.ext(f) in image_open.VECTOR:  # an SVG stays vector
            try:
                vec = pymupdf.open("pdf", pymupdf.open(str(f)).convert_to_pdf())
            except Exception as e:  # noqa: BLE001
                raise Refuse(say("Could not open the picture {0}", Path(f).name)) from e
            r = vec[0].rect
            rect = r if size == "image" else (A4 if r.height >= r.width else pymupdf.Rect(0, 0, A4.height, A4.width))
            page = out.new_page(width=rect.width, height=rect.height)
            margin = 0 if size == "image" else 18
            page.show_pdf_page(pymupdf.Rect(margin, margin, rect.width - margin, rect.height - margin), vec, 0)
            continue
        try:
            pages = image_open.frames(f)
        except Exception as e:  # noqa: BLE001
            raise Refuse(say("Could not open the picture {0}", Path(f).name)) from e
        for im in pages:
            _picture_page(out, im, f, size)
    return out


def _picture_page(out, im, f, size):
    if im.mode in ("RGBA", "LA", "P", "PA"):  # transparency onto white paper
        im = im.convert("RGBA")
        from PIL import Image
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        im = bg
    elif im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    buf = io.BytesIO()
    import image_open
    e = image_open.ext(f)
    photo = e in (".jpg", ".jpeg", ".jfif", ".avif") or e in image_open.HEIF or e in image_open.RAW
    im.save(buf, "JPEG", quality=92) if im.mode == "RGB" and photo else im.save(buf, "PNG")
    w, h = im.size
    if size == "image":
        dpi = (im.info.get("dpi") or (150, 150))[0] or 150
        rect = pymupdf.Rect(0, 0, w * 72 / dpi, h * 72 / dpi)
    else:
        rect = A4 if h >= w else pymupdf.Rect(0, 0, A4.height, A4.width)
    page = out.new_page(width=rect.width, height=rect.height)
    margin = 0 if size == "image" else 18
    page.insert_image(pymupdf.Rect(margin, margin, rect.width - margin, rect.height - margin),
                      stream=buf.getvalue(), keep_proportion=True)


def frompics(files, opt):
    bad = [f for f in files if Path(f).suffix.lower() not in IMAGES]
    if bad:
        raise Refuse(say("{0} is not a picture", Path(bad[0]).name))
    return save(picture_doc(files, opt.get("size", "a4")), out_path(files[0], "pictures"))


def _font_css():
    return ("@font-face {font-family: pf; src: url(arial.ttf);} "
            "@font-face {font-family: pf; src: url(arialbd.ttf); font-weight: bold;} "
            "* {font-family: pf;}")


def _fonts():
    faces = pymupdf.Archive()
    for name in ("arial.ttf", "arialbd.ttf"):
        faces.add(places.font(name).read_bytes(), name)
    return faces


def _is_arabic(text):
    return any("\u0600" <= c <= "\u06ff" or "\ufb50" <= c <= "\ufefc" for c in text)


def numbers(files, opt):
    doc = open_pdf(files[0])
    fmt = opt.get("format", "{n}")
    start = int(opt.get("start", "1"))
    skip = int(opt.get("skip", "0"))
    pos = opt.get("position", "bottom-center")
    size = float(opt.get("size", "11"))
    total = doc.page_count - skip + start - 1
    arch = _fonts()
    for i, page in enumerate(doc):
        if i < skip:
            continue
        text = fmt.replace("{n}", str(i - skip + start)).replace("{total}", str(total))
        seen = page.rect
        w, h = 200, size * 2.2
        m = 28
        y = seen.y0 + m - h / 2 if pos.startswith("top") else seen.y1 - m - h / 2
        x = seen.x0 + m if pos.endswith("left") else seen.x1 - m - w if pos.endswith("right") else (seen.width - w) / 2
        align = "left" if pos.endswith("left") else "right" if pos.endswith("right") else "center"
        html = f'<p style="text-align:{align}; font-size:{size}pt; margin:0; color:#222">{_esc(text)}</p>'
        rect = visible_to_unrotated(page, pymupdf.Rect(x, y, x + w, y + h))
        page.insert_htmlbox(rect, html, css=_font_css(), archive=arch, rotate=page.rotation)
    return save(doc, out_path(files[0], "numbered"))


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def watermark(files, opt):
    text = opt.get("text", "").strip()
    if not text:
        raise Refuse(say("Type the watermark's text"))
    doc = open_pdf(files[0])
    size = float(opt.get("size", "60"))
    opacity = max(0.03, min(1.0, float(opt.get("opacity", "0.15"))))
    angle = float(opt.get("angle", "45"))
    colour = opt.get("color", "#C0392B")
    # the text is laid out once on its own page (HarfBuzz shapes Arabic), then stamped on each page
    stamp = pymupdf.open()
    sp = stamp.new_page(width=size * max(4, len(text)) * 0.75, height=size * 1.8)
    html = (f'<p style="font-size:{size}pt; font-weight:bold; color:{colour}; text-align:center; margin:0;'
            f' direction:{"rtl" if _is_arabic(text) else "ltr"}">{_esc(text)}</p>')
    # measured on an opaque copy: a faint stamp would be too light to find its edges
    probe = pymupdf.open()
    pp = probe.new_page(width=sp.rect.width, height=sp.rect.height)
    pp.insert_htmlbox(pp.rect, html.replace(f"color:{colour}", "color:#000"), css=_font_css(), archive=_fonts())
    ink = content_box(pp) or sp.rect
    sp.insert_htmlbox(sp.rect, html, css=_font_css(), archive=_fonts(), opacity=opacity)
    sp.set_cropbox(ink)
    import math
    a = math.radians(angle)
    bw = ink.width * abs(math.cos(a)) + ink.height * abs(math.sin(a))
    bh = ink.width * abs(math.sin(a)) + ink.height * abs(math.cos(a))
    for i in pages_of(opt.get("pages", ""), doc.page_count):
        page = doc[i]
        # drawn on the page unturned, then its /Rotate put back: the stamp is turned the other way
        # by that rotation, so the reader sees it at the asked angle whatever the page's rotation
        turn = page.rotation
        page.set_rotation(0)
        full = page.rect
        side_w, side_h = (full.height, full.width) if turn in (90, 270) else (full.width, full.height)
        k = min(1.0, side_w * 0.9 / bw, side_h * 0.9 / bh)
        w, h = (bh, bw) if turn in (90, 270) else (bw, bh)
        cx, cy = full.width / 2, full.height / 2
        box = pymupdf.Rect(cx - w * k / 2, cy - h * k / 2, cx + w * k / 2, cy + h * k / 2)
        page.show_pdf_page(box, stamp, 0, rotate=angle + turn, overlay=True)
        page.set_rotation(turn)
    return save(doc, out_path(files[0], "watermarked"))


def protect(files, opt):
    pw = os.environ.get("DOCUMENTAL_PASSWORD", "")
    if len(pw) < 4:
        raise Refuse(say("The password is short: at least four characters"))
    doc = open_pdf(files[0])
    dst = out_path(files[0], "protected")
    doc.save(str(dst), garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256,
             user_pw=pw, owner_pw=pw, permissions=-1)
    return dst


def unlock(files, opt):
    src = files[0]
    try:
        doc = pymupdf.open(src)
    except Exception as e:  # noqa: BLE001
        raise Refuse(say("Could not open the file")) from e
    if doc.needs_pass and not doc.authenticate(os.environ.get("DOCUMENTAL_PASSWORD", "")):
        raise Refuse(say("The password is not right"))
    if not doc.is_encrypted and not doc.needs_pass:
        warn(say("The file was not locked"))
    return save(doc, out_path(src, "unlocked"), encryption=pymupdf.PDF_ENCRYPT_NONE)


def repair(files, opt):
    src = files[0]
    dst = out_path(src, "repaired")
    doc = None
    try:
        doc = pymupdf.open(src)
        if doc.needs_pass:
            raise Refuse(say("The file is locked with a password: unlock it first"))
        repaired = doc.is_repaired
    except Refuse:
        raise
    except Exception:  # noqa: BLE001 - MuPDF could not even open it: try pypdf, which reads loosely
        doc = None
    if doc is None:
        try:
            import pypdf
            r = pypdf.PdfReader(src, strict=False)
            w = pypdf.PdfWriter()
            for p in r.pages:
                w.add_page(p)
            buf = io.BytesIO()
            w.write(buf)
            doc = pymupdf.open("pdf", buf.getvalue())
            repaired = True
        except Exception as e:  # noqa: BLE001
            raise Refuse(say("The file is too damaged to read")) from e
    lost = []
    for i, page in enumerate(doc):
        try:
            page.get_pixmap(dpi=20)
        except Exception:  # noqa: BLE001
            lost.append(i + 1)
    doc.save(str(dst), garbage=4, deflate=True, clean=True)
    if lost:
        warn(say("Pages that were not repaired: ") + ",".join(map(str, lost)))
    if not repaired and not lost:
        warn(say("No damage was found in the file; the copy was written again cleanly"))
    return dst


# ---------- other formats ----------

def _craft(steps, folder):
    """The editor's own commands on documents in `folder`; returns each step's result."""
    import json
    import documental
    report = json.loads(documental.craft(json.dumps(steps), str(folder)))
    if not report["ok"]:
        raise Refuse(next(s["error"] for s in report["steps"] if s["status"] == "error"))
    return [s["result"] for s in report["steps"]]


def _differs(a, b):
    """Share of pixels that differ much between two PDFs' pages (at 50 dpi)."""
    try:
        da, db = pymupdf.open(a), pymupdf.open(b)
        if da.page_count != db.page_count:
            return 1.0
        bad = tot = 0
        for pa, pb in zip(da, db):
            xa = pa.get_pixmap(dpi=50, colorspace=pymupdf.csGRAY).samples
            xb = pb.get_pixmap(dpi=50, colorspace=pymupdf.csGRAY).samples
            if len(xa) != len(xb):
                return 1.0
            bad += sum(1 for u, v in zip(xa, xb) if abs(u - v) > 60)
            tot += len(xa)
        return bad / max(1, tot)
    except Exception:  # noqa: BLE001
        return 1.0


def pdfa(files, opt):
    """PDF/A-2b. The file itself is brought to the standard when only its description, colour profile and
    the like are wanting; what cannot be (a font left out of the file) is said, never passed over."""
    src = Path(files[0])
    doc = open_pdf(src)
    dst = out_path(src, "pdfa")
    with tempfile.TemporaryDirectory(prefix="docpdfa-") as work:
        stage(say("Writing PDF/A"))
        plain = Path(work) / "in.pdf"
        doc.save(str(plain), garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
        made = Path(work) / "out.pdf"

        def bring(path, out):
            got = _craft([{"tool": "doc_open", "args": {"path": str(path)}}, {"tool": "pdfa_convert", "args": {"doc": 1}},
                          {"tool": "doc_save", "args": {"doc": 1, "path": str(out)}}], work)[1]
            return got[0].get("remaining", []) if got else []
        left = bring(plain, made)
        if left:
            # pages redrawn by the page engine carry every font inside: what the rules could not mend in place
            redrawn = _embedded(plain, Path(work) / "embedded.pdf")
            if redrawn:
                again = bring(redrawn, Path(work) / "out2.pdf")
                if len(again) < len(left):
                    left, made = again, Path(work) / "out2.pdf"
        shutil.copyfile(made, dst)
    d = _differs(src, dst)
    if d > 0.01:
        warn(say("The PDF/A copy differs from the original in {0} of the dots; check it before keeping it instead of the original", format(d, ".1%")))
    if left:
        said = comma().join(dict.fromkeys(str(i.get("message") or i.get("clause") or i) if isinstance(i, dict) else str(i) for i in left))
        warn(say("This file still breaks the PDF/A standard: {0}", said[:300]))
    return dst


def _embedded(src, out):
    """The file with the fonts it only names put inside it, where this machine has them; None when none was."""
    import pdf_normalize_text as pn
    doc = pymupdf.open(src)
    changed = 0
    for page in doc:
        for f in page.get_fonts(full=True):
            xref, ext, kind, base = f[0], f[1], f[2], f[3]
            if ext != "n/a" or kind not in ("TrueType", "Type1") or doc.xref_get_key(xref, "FontDescriptor/FontFile2")[0] != "null":
                continue
            have = pn.installed_font(base)
            if have is None:
                continue
            data = have.buffer
            stream = doc.get_new_xref()
            doc.update_object(stream, "<<>>")
            doc.update_stream(stream, data)
            doc.xref_set_key(stream, "Length1", str(len(data)))
            desc = doc.xref_get_key(xref, "FontDescriptor")
            if desc[0] != "xref":
                d = doc.get_new_xref()
                doc.update_object(d, f"<</Type/FontDescriptor/FontName/{base}/Flags 32/FontBBox[-200 -250 1200 950]/ItalicAngle 0"
                                     f"/Ascent {int(have.ascender * 1000)}/Descent {int(have.descender * 1000)}/CapHeight 700/StemV 80>>")
                widths = [int(have.glyph_advance(ord(bytes([c]).decode("cp1252", "replace"))) * 1000) for c in range(32, 256)]
                doc.xref_set_key(xref, "FontDescriptor", f"{d} 0 R")
                doc.xref_set_key(xref, "FirstChar", "32")
                doc.xref_set_key(xref, "LastChar", "255")
                doc.xref_set_key(xref, "Widths", "[" + " ".join(map(str, widths)) + "]")
                if doc.xref_get_key(xref, "Encoding")[0] == "null":
                    doc.xref_set_key(xref, "Encoding", "/WinAnsiEncoding")
            else:
                d = int(desc[1].split()[0])
            doc.xref_set_key(xref, "Subtype", "/TrueType")
            doc.xref_set_key(d, "FontFile2", f"{stream} 0 R")
            changed += 1
    if not changed:
        return None
    doc.save(str(out), garbage=3, deflate=True)
    return out


def pptx(files, opt):
    """Each page a slide: its lines are text boxes where they stood, and all that is not text is one
    picture behind them."""
    import to_pptx
    src = Path(files[0])
    doc = open_pdf(src)
    dst = out_path(src, "", ".pptx")
    to_pptx.write(doc, dst, stage)
    _scanned_note(src)
    return dst


def _scanned_note(src):
    doc = pymupdf.open(src)
    empty = [i + 1 for i, p in enumerate(doc) if len(p.get_text().strip()) < 20]
    if empty:
        warn(say("Pages without text (scanned?) stayed pictures: ") + ",".join(map(str, empty[:12]))
             + say("; turn them into text first with “Editable copy”, then convert again"))


def word(files, opt):
    src = Path(files[0])
    open_pdf(src)
    dst = out_path(src, "", ".docx")
    stage(say("Converting to Word"))
    import logging
    logging.disable(logging.WARNING)
    from pdf2docx import Converter
    with tempfile.TemporaryDirectory(prefix="pfword-") as work:
        tmp = Path(work) / "in.pdf"
        shutil.copyfile(src, tmp)
        cv = Converter(str(tmp))
        try:
            cv.convert(str(Path(work) / "out.docx"), multi_processing=False)
        finally:
            cv.close()
        shutil.copyfile(Path(work) / "out.docx", dst)
    _rtl_docx(dst)
    _scanned_note(src)
    return dst


def _rtl_docx(path):
    """Paragraphs written in Arabic get right-to-left direction, which pdf2docx leaves out."""
    try:
        import docx
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
        d = docx.Document(str(path))
        paras = list(d.paragraphs)
        for t in d.tables:
            for row in t.rows:
                for cell in row.cells:
                    paras.extend(cell.paragraphs)
        changed = False
        for p in paras:
            if _is_arabic(p.text):
                ppr = p._p.get_or_add_pPr()
                if ppr.find(qn("w:bidi")) is None:
                    ppr.append(OxmlElement("w:bidi"))
                    changed = True
                for r in p.runs:
                    rpr = r._r.get_or_add_rPr()
                    if rpr.find(qn("w:rtl")) is None:
                        rpr.append(OxmlElement("w:rtl"))
        if changed:
            d.save(str(path))
    except Exception:  # noqa: BLE001 - direction is a nicety, never a failure
        pass


def excel(files, opt):
    src = Path(files[0])
    doc = open_pdf(src)
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    found = 0
    for i, page in enumerate(doc):
        stage(say("Tables of page {0}", i + 1))
        try:
            tables = page.find_tables().tables
        except Exception:  # noqa: BLE001
            tables = []
        for k, t in enumerate(tables):
            rows = t.extract()
            if not rows or len(rows) < 2:
                continue
            found += 1
            ws = wb.create_sheet(say("p{0}", i + 1) + (f"-{k + 1}" if len(tables) > 1 else ""))
            for r in rows:
                ws.append([_cell(v) for v in r])
            for c in ws[1]:
                c.font = Font(bold=True)
            if any(_is_arabic(str(v or "")) for r in rows for v in r):
                ws.sheet_view.rightToLeft = True
            for col in ws.columns:
                width = max(len(str(c.value or "")) for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(60, max(8, width + 2))
    if not found:
        # no ruled table: each line of text is a row, its words split where the gaps are wide
        ws = wb.create_sheet(say("Text"))
        for i, page in enumerate(doc):
            for line in _lines(page):
                ws.append(line)
        warn(say("No drawn table was found; each line became a row, divided at its wide gaps"))
        _scanned_note(src)
    dst = out_path(src, "", ".xlsx")
    wb.save(str(dst))
    return dst


def _cell(v):
    if v is None:
        return None
    s = str(v).replace("\n", " ").strip()
    try:
        if s and s.replace(",", "").replace(".", "", 1).lstrip("-").isdigit():
            return float(s.replace(",", "")) if "." in s else int(s.replace(",", ""))
    except ValueError:
        pass
    return s


def _lines(page):
    words = page.get_text("words", sort=True)
    rows = {}
    for w in words:
        rows.setdefault((w[5], w[6]), []).append(w)
    out = []
    for key in sorted(rows, key=lambda k: (rows[k][0][1], rows[k][0][0])):
        ws = sorted(rows[key], key=lambda w: w[0])
        cells, cur, last = [], [], None
        for w in ws:
            if last is not None and w[0] - last > 1.2 * (w[3] - w[1]):
                cells.append(" ".join(cur))
                cur = []
            cur.append(w[4])
            last = w[2]
        cells.append(" ".join(cur))
        if _is_arabic(" ".join(cells)):
            cells = cells[::-1]
        out.append([_cell(c) for c in cells])
    return out


# ---------- compare ----------

def compare(files, opt):
    if len(files) != 2:
        raise Refuse(say("Comparing takes exactly two files"))
    import difflib
    a, b = open_pdf(files[0]), open_pdf(files[1])
    out = pymupdf.open()
    changed_pages = []
    n = max(a.page_count, b.page_count)
    for i in range(n):
        stage(say("Comparing page {0} of {1}", i + 1, n))
        pa = a[i] if i < a.page_count else None
        pb = b[i] if i < b.page_count else None
        wa = pa.get_text("words", sort=True) if pa else []
        wb_ = pb.get_text("words", sort=True) if pb else []
        sm = difflib.SequenceMatcher(None, [w[4] for w in wa], [w[4] for w in wb_], autojunk=False)
        gone, new = [], []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag in ("delete", "replace"):
                gone.extend(wa[i1:i2])
            if tag in ("insert", "replace"):
                new.extend(wb_[j1:j2])
        pix_diff = False
        if not gone and not new and pa and pb and not wa:
            pix_diff = _differs_page(pa, pb)
        ra = pa.rect if pa else pb.rect
        rb = pb.rect if pb else pa.rect
        gap = 24
        head = 30
        page = out.new_page(width=ra.width + rb.width + gap, height=max(ra.height, rb.height) + head)
        la = pymupdf.Rect(0, head, ra.width, head + ra.height)
        lb = pymupdf.Rect(ra.width + gap, head, ra.width + gap + rb.width, head + rb.height)
        if pa:
            page.show_pdf_page(la, a, i)
        if pb:
            page.show_pdf_page(lb, b, i)
        for w in gone:
            r = (pymupdf.Rect(w[:4]) * pa.rotation_matrix) + (la.x0, la.y0, la.x0, la.y0)
            page.draw_rect(r, color=None, fill=(0.95, 0.3, 0.25), fill_opacity=0.35, overlay=True)
        for w in new:
            r = (pymupdf.Rect(w[:4]) * pb.rotation_matrix) + (lb.x0, lb.y0, lb.x0, lb.y0)
            page.draw_rect(r, color=None, fill=(0.2, 0.75, 0.3), fill_opacity=0.35, overlay=True)
        state = (say("No difference") if not (gone or new or pix_diff or not pa or not pb) else
                 say("A page missing from one of them") if not pa or not pb else
                 say("{0} removed and {1} added", len(gone), len(new)) if gone or new else say("A difference in the picture"))
        if state != say("No difference"):
            changed_pages.append(i + 1)
        title = say("{0}  |  {1}  —  page {2}: {3}", Path(files[0]).name, Path(files[1]).name, i + 1, state)
        page.insert_htmlbox(pymupdf.Rect(8, 4, page.rect.width - 8, head - 2),
                            f'<p style="font-size:10pt; text-align:center; margin:0">{_esc(title)}</p>',
                            css=_font_css(), archive=_fonts())
    if changed_pages:
        print(say("Pages that differ: ") + ",".join(map(str, changed_pages)), flush=True)
    else:
        warn(say("The text of the two files does not differ"))
    return save(out, out_path(files[0], "compare"))


def _differs_page(pa, pb):
    xa = pa.get_pixmap(dpi=40, colorspace=pymupdf.csGRAY)
    xb = pb.get_pixmap(dpi=40, colorspace=pymupdf.csGRAY)
    if (xa.width, xa.height) != (xb.width, xb.height):
        return True
    bad = sum(1 for u, v in zip(xa.samples, xb.samples) if abs(u - v) > 60)
    return bad > len(xa.samples) * 0.002


TOOLS = {"merge": merge, "split": split, "compress": compress, "rotate": rotate, "organize": organize,
         "crop": crop, "images": images, "frompics": frompics, "numbers": numbers, "watermark": watermark,
         "protect": protect, "unlock": unlock, "repair": repair, "pdfa": pdfa, "word": word, "excel": excel,
         "pptx": pptx, "compare": compare}
MANY = {"merge", "frompics", "compare"}   # one output from several inputs; the others run per file


def parse(argv):
    opt, files = {}, []
    for a in argv:
        if a.startswith("--"):
            k, _, v = a[2:].partition("=")
            opt[k] = v
        else:
            files.append(str(Path(a).resolve()))
    return opt, files


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in TOOLS:
        sys.exit(__doc__)
    tool = sys.argv[1]
    opt, files = parse(sys.argv[2:])
    missing = [f for f in files if not Path(f).is_file()]
    if missing or not files:
        sys.exit(say("File not found: ") + (missing[0] if missing else say("No file chosen")))
    try:
        if tool in MANY:
            made = [TOOLS[tool](files, opt)]
        else:
            made = [TOOLS[tool]([f], opt) for f in files]
    except Refuse as e:
        sys.exit(str(e))
    for m in made:
        print(f"-> {m}", flush=True)


if __name__ == "__main__":
    main()
