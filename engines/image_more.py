"""More of «أدوات الصور»: what the first set lacked. image_tools.py is their door.

  crop       --box=l,t,r,b (shares of the picture, from the crop window) | --ratio=1:1 | --trim
  adjust     --auto | --brightness=N --contrast=N --color=N --sharp=N    (each -100..100, 0 leaves it)
  enlarge    --times=2|3|4                    no model: resampled and sharpened, so nothing is invented
  blur       --mask=<png> --how=blur|pixel|black   what is white in the mask is hidden for good
  watermark  --text=... --place=center|tile|bottom-right|... --opacity=0.3 --size=medium --color=white
  nodata     the picture without its hidden data (camera, date, place)
  text       the words in the picture -> "<name> - text.txt", and onto the clipboard
  codes      QR codes and barcodes read -> "<name> - codes.txt", and onto the clipboard
  join       --how=row|column|grid            several pictures in one            (together)
  gif        --seconds=0.7                    several pictures as a moving GIF   (together)
  tiff       several pictures as the pages of one TIFF                           (together)
  qr         --text=...                       a QR code, in Documents            (no file)
  barcode    --text=... --kind=code128|code39|ean13|ean8|upca|itf   a bar code, in Documents (no file)
"""
import ctypes
import math
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps

from image_tools import Refuse, keep_ext, load, out_path, save
import places  # noqa: E402
from words import say

LIMIT = 20000


def upright(src):
    return ImageOps.exif_transpose(load(src))


def number(opts, key, low, high, start=0.0):
    try:
        return max(low, min(high, float(opts.get(key, start) or start)))
    except ValueError:
        raise Refuse(say("“{0}” is not a number", opts.get(key))) from None


# ---------- crop ----------

def crop(src, opts):
    im = upright(src)
    w, h = im.size
    if opts.get("box"):
        try:
            l, t, r, b = (float(v) for v in opts["box"].split(","))
        except ValueError:
            raise Refuse(say("The crop frame is not clear")) from None
        box = (round(min(l, r) * w), round(min(t, b) * h), round(max(l, r) * w), round(max(t, b) * h))
    elif opts.get("ratio"):
        try:
            a, b = (float(v) for v in opts["ratio"].replace("×", ":").replace("x", ":").split(":"))
            want = a / b
        except (ValueError, ZeroDivisionError):
            raise Refuse(say("Write the ratio like 4:3")) from None
        cw, ch = (w, round(w / want)) if w / h < want else (round(h * want), h)
        box = ((w - cw) // 2, (h - ch) // 2, (w - cw) // 2 + cw, (h - ch) // 2 + ch)
    else:
        # the border has the colour of the corners: what differs from it is the picture
        rgb = im.convert("RGB")
        corner = rgb.getpixel((0, 0))
        diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, corner)).convert("L").point(lambda v: 255 if v > 18 else 0)
        box = diff.getbbox()
        if box is None or box == (0, 0, w, h):
            raise Refuse(say("There is no empty edge to crop in {0}", src.name))
    box = (max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3]))
    if box[2] - box[0] < 4 or box[3] - box[1] < 4:
        raise Refuse(say("The chosen area is too small to crop"))
    return save(im.crop(box), out_path(src, "cropped", keep_ext(src)))


# ---------- colours ----------

def adjust(src, opts):
    im = upright(src)
    alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") else None
    rgb = im.convert("RGB")
    if opts.get("auto"):
        rgb = ImageOps.autocontrast(rgb, cutoff=(0.5, 0.5), preserve_tone=True)
    for key, tool in (("brightness", ImageEnhance.Brightness), ("contrast", ImageEnhance.Contrast), ("color", ImageEnhance.Color),
                      ("sharp", ImageEnhance.Sharpness)):
        v = number(opts, key, -100, 100)
        if v:
            rgb = tool(rgb).enhance(1 + v / 100 * (2 if key == "sharp" and v > 0 else 1))
    if alpha is not None:
        rgb.putalpha(alpha)
    return save(rgb, out_path(src, "adjusted", keep_ext(src)))


def enlarge(src, opts):
    im = upright(src)
    k = int(number(opts, "times", 2, 4, 2))
    w, h = im.width * k, im.height * k
    if max(w, h) > LIMIT:
        raise Refuse(say("{0} would become larger than {1} pixels; choose a smaller enlargement", src.name, LIMIT))
    big = im.resize((w, h), Image.LANCZOS)
    alpha = big.getchannel("A") if big.mode in ("RGBA", "LA") else None
    rgb = big.convert("RGB").filter(ImageFilter.UnsharpMask(radius=0.6 * k, percent=70, threshold=2))
    if alpha is not None:
        rgb.putalpha(alpha)
    return save(rgb, out_path(src, f"x{k}", keep_ext(src)))


# ---------- hiding ----------

def blur(src, opts):
    mask = Path(opts.get("mask", ""))
    if not mask.is_file():
        raise Refuse(say("Nothing was marked to hide"))
    im = upright(src)
    hole = Image.open(mask).convert("L").resize(im.size, Image.NEAREST).point(lambda v: 255 if v >= 128 else 0)
    box = hole.getbbox()
    if box is None:
        raise Refuse(say("Nothing was marked to hide"))
    how = opts.get("how", "blur")
    alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") else None
    rgb = im.convert("RGB")
    side = max(box[2] - box[0], box[3] - box[1])
    if how == "black":
        hidden = Image.new("RGB", rgb.size, (0, 0, 0))
    elif how == "pixel":
        # blocks large enough that no letter or face is left in them
        block = max(8, side // 10, max(rgb.size) // 90)
        small = rgb.resize((max(1, rgb.width // block), max(1, rgb.height // block)), Image.BOX)
        hidden = small.resize(rgb.size, Image.NEAREST)
    else:
        hidden = rgb.filter(ImageFilter.GaussianBlur(max(12, side / 7, max(rgb.size) / 120)))
    out = rgb.copy()
    out.paste(hidden, mask=hole)
    if alpha is not None:
        out.putalpha(alpha)
    return save(out, out_path(src, "hidden", keep_ext(src)))


def nodata(src, opts):
    raw = load(src)
    had = []
    try:
        exif = raw.getexif()
        if exif:
            had.append(say("camera data and date"))
        if exif.get_ifd(0x8825):
            had.append(say("where it was taken"))
    except Exception:  # noqa: BLE001 - a picture whose data cannot be read still loses it
        pass
    had += [name for key, name in (("icc_profile", say("colour profile")), ("comment", say("comment")), ("xmp", say("program data"))) if raw.info.get(key)]
    im = ImageOps.exif_transpose(raw)
    bare = Image.new(im.mode, im.size)
    if im.mode == "P":
        bare.putpalette(im.getpalette() or [])
    bare.paste(im)
    out = save(bare, out_path(src, "no data", keep_ext(src)), quality=95)
    print("WARN: " + (say("{0}: removed ", src.name) + say(" and ").join(had) if had else say("{0}: it held no hidden data", src.name)), flush=True)
    return out


# ---------- words on a picture ----------

COLOURS = {"white": (255, 255, 255), "black": (0, 0, 0), "red": (200, 40, 40), "gray": (128, 128, 128)}


def words(text, width):
    """The text's shape as a mask `width` pixels wide (HarfBuzz lays it out, so Arabic is joined and ordered)."""
    import pdf_tools
    import pymupdf
    size = 100
    doc = pymupdf.open()
    page = doc.new_page(width=size * max(4, len(text)) * 0.75, height=size * 1.8)
    html = (f'<p style="font-size:{size}pt; font-weight:bold; color:#000; text-align:center; margin:0;'
            f' direction:{"rtl" if pdf_tools._is_arabic(text) else "ltr"}">{pdf_tools._esc(text)}</p>')
    page.insert_htmlbox(page.rect, html, css=pdf_tools._font_css(), archive=pdf_tools._fonts())
    ink = pdf_tools.content_box(page)
    if ink is None:
        raise Refuse(say("There are no letters to write in this text"))
    k = width / ink.width
    pix = page.get_pixmap(matrix=pymupdf.Matrix(k, k), clip=ink, alpha=True)
    return Image.frombuffer("RGBA", (pix.width, pix.height), pix.samples, "raw", "RGBA", pix.stride, 1).getchannel("A").copy()


def watermark(src, opts):
    text = opts.get("text", "").strip()
    if not text:
        raise Refuse(say("Type the watermark's text"))
    im = upright(src)
    place = opts.get("place", "center")
    share = {"small": 0.22, "medium": 0.4, "large": 0.65}.get(opts.get("size", "medium"), 0.4)
    opacity = number(opts, "opacity", 0.05, 1, 0.3)
    colour = COLOURS.get(opts.get("color", "white"), COLOURS["white"])
    mark = words(text, max(40, round(im.width * (share * 0.6 if place == "tile" else share))))
    layer = Image.new("L", im.size, 0)
    if place == "tile":
        mark = mark.rotate(30, expand=True, resample=Image.BICUBIC)
        step_x, step_y = round(mark.width * 1.35), round(mark.height * 1.25)
        for row, y in enumerate(range(-mark.height // 2, im.height, step_y)):
            for x in range(-(step_x // 2 if row % 2 else 0), im.width, step_x):
                layer.paste(mark, (x, y), mark)
    else:
        if place == "center":
            turned = mark.rotate(30, expand=True, resample=Image.BICUBIC)
            mark = turned if turned.width <= im.width and turned.height <= im.height else mark
        pad = round(min(im.size) * 0.03)
        x = pad if place.endswith("left") else im.width - mark.width - pad if place.endswith("right") else (im.width - mark.width) // 2
        y = pad if place.startswith("top") else im.height - mark.height - pad if place.startswith("bottom") else (im.height - mark.height) // 2
        layer.paste(mark, (x, y), mark)
    alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") else None
    rgb = im.convert("RGB")
    rgb.paste(Image.new("RGB", im.size, colour), mask=layer.point(lambda v: round(v * opacity)))
    if alpha is not None:
        rgb.putalpha(alpha)
    return save(rgb, out_path(src, "watermarked", keep_ext(src)))


# ---------- reading ----------

def to_clipboard(text):
    """The text on the clipboard; False when it could not be put there (a check leaves the user's alone)."""
    import os
    if os.environ.get("DOCUMENTAL_NO_CLIPBOARD"):
        return False
    if places.MAC:
        from documental import clipboard
        return bool(clipboard(text))
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    k.GlobalAlloc.restype = k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-16-le")
    if not u.OpenClipboard(None):
        return False
    try:
        u.EmptyClipboard()
        handle = k.GlobalAlloc(0x0002, len(data))
        if not handle:
            return False
        ctypes.memmove(k.GlobalLock(handle), data, len(data))
        k.GlobalUnlock(handle)
        return bool(u.SetClipboardData(13, handle))
    finally:
        u.CloseClipboard()


def written(src, suffix, lines, what):
    out = out_path(src, suffix, "txt")
    said = "\n".join(lines)
    out.write_text(said + "\n", encoding="utf-8-sig")
    copied = to_clipboard(said)
    print(f"WARN: {what}" + (say(", and copied to the clipboard (Ctrl+V)") if copied else ""), flush=True)
    return out


def read_lines(im):
    """The picture's lines of text, top to bottom, each in its reading order (Windows' reader, both languages)."""
    import cv2
    import scan_to_text as st
    rgb = im.convert("RGB")
    k = 2 if max(rgb.size) < 1400 else 1
    if k > 1:
        rgb = rgb.resize((rgb.width * k, rgb.height * k), Image.LANCZOS)
    img = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    with tempfile.TemporaryDirectory(prefix="docread-") as tmp:
        found = st.reading(img, Path(tmp) / "p.png")
    rows = []
    for group in st.boxes(found):
        said, _rtl = st.reading_order(group)
        if said.strip():
            rows.append((min(w["y"] for w in group), max(w["y"] + w["h"] for w in group), said.strip()))
    rows.sort(key=lambda r: r[0])
    return [r[2] for r in rows]


def text(src, opts):
    print("STAGE: " + say("Reading the text"), flush=True)
    lines = read_lines(upright(src))
    if not lines:
        raise Refuse(say("No text was read in {0}", src.name))
    return written(src, "text", lines, say("{0}: {1} line(s)", src.name, len(lines)))


def codes_in(im):
    """What the picture's QR codes and barcodes say."""
    import cv2
    import zxingcpp
    img = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    found = [c.text for c in zxingcpp.read_barcodes(img) if c.text]
    try:
        ok, said, _pts, _ = cv2.QRCodeDetector().detectAndDecodeMulti(img)
        found += [s for s in said if s] if ok else []
    except cv2.error:
        pass
    return list(dict.fromkeys(found))


def codes(src, opts):
    found = codes_in(upright(src))
    if not found:
        raise Refuse(say("No readable QR code or barcode was found in {0}", src.name))
    return written(src, "codes", found, say("{0}: {1} code(s)", src.name, len(found)))


def qr(files, opts):
    import cv2
    said = opts.get("text", "").strip()
    if not said:
        raise Refuse(say("Type the text or link the code should hold"))
    try:
        code = cv2.QRCodeEncoder_create().encode(said)
    except cv2.error:
        raise Refuse(say("The text is longer than one code can hold")) from None
    side = max(1, 900 // code.shape[0])
    im = Image.fromarray(code).resize((code.shape[1] * side, code.shape[0] * side), Image.NEAREST)
    im = ImageOps.expand(im.convert("L"), border=side * 2, fill=255)
    if codes_in(im) != [said]:
        raise Refuse(say("The code did not read back as written; shorten the text"))
    folder = Path.home() / "Documents"
    name = "".join(c for c in said if c.isalnum() or c in " -_")[:30].strip() or "code"
    return save(im, folder / _free(folder, f"QR {name}", "png"))


# each kind: zxing's name, the name the user sees, and its length in digits when that is fixed
BARS = {"code128": ("Code128", "Code 128", 0), "code39": ("Code39", "Code 39", 0), "ean13": ("EAN13", "EAN-13", 13),
        "ean8": ("EAN8", "EAN-8", 8), "upca": ("UPCA", "UPC-A", 12), "itf": ("ITF", "ITF", 0)}


def check_digit(digits):
    """The last digit of an EAN, a UPC or an ITF-14, from the digits before it."""
    return str(-sum(int(d) * (3 if n % 2 == 0 else 1) for n, d in enumerate(reversed(digits))) % 10)


def bar_text(kind, said):
    """What the code will carry, its check digit made or verified; a wrong entry is refused, never corrected."""
    said = said.strip().translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
    _, name, length = BARS[kind]
    if not said:
        raise Refuse(say("Type the number or text the barcode should hold"))
    if kind == "code128":
        if any(not " " <= c <= "~" for c in said):
            raise Refuse(say("Code 128 holds only Latin letters, digits and symbols; for other scripts make a QR code"))
        if len(said) > 80:
            raise Refuse(say("The text is longer than a readable barcode can hold; make a QR code for it"))
        return said
    if kind == "code39":
        wrong = sorted({c for c in said if c not in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-. $/+%"})
        if wrong:
            raise Refuse(say("Code 39 holds only capital A-Z, digits and -. $/+%, not: {0}", ' '.join(wrong)))
        if len(said) > 40:
            raise Refuse(say("The text is longer than a readable barcode can hold; choose Code 128 or a QR code"))
        return said
    if not (said.isascii() and said.isdigit()):
        raise Refuse(say("{0} holds digits only", name))
    if kind == "itf":
        length = 14 if len(said) in (13, 14) else 0
        if not length:
            if len(said) % 2:
                raise Refuse(say("ITF holds an even number of digits, and {0} were typed", len(said)))
            if len(said) > 40:
                raise Refuse(say("The number is longer than a readable barcode can hold"))
            return said
    if len(said) == length - 1:
        return said + check_digit(said)
    if len(said) != length:
        raise Refuse(say("{0} has {1} digits, or {2} with the last one worked out; {3} were typed", name, length, length - 1, len(said)))
    if check_digit(said[:-1]) != said[-1]:
        raise Refuse(say("The check digit is wrong: the last digit should be {0}, not {1}. Check the whole number, as the mistake may be in another digit", check_digit(said[:-1]), said[-1]))
    return said


def barcode(files, opts):
    import zxingcpp
    kind = opts.get("kind") or "code128"
    if kind not in BARS:
        raise Refuse(say("Unknown barcode type: {0}", kind))
    said = bar_text(kind, opts.get("text", ""))
    form = getattr(zxingcpp.BarcodeFormat, BARS[kind][0])
    try:
        code = zxingcpp.create_barcode(said, form)
        im = Image.fromarray(np.array(zxingcpp.write_barcode_to_image(code, scale=4, add_hrt=True, add_quiet_zones=True)))
    except (ValueError, RuntimeError) as e:
        raise Refuse(say("Could not make the barcode: {0}", e)) from None
    im = ImageOps.expand(im.convert("L"), border=16, fill=255)
    # a UPC-A is read as the EAN-13 it is, with a zero before it
    if [c.text for c in zxingcpp.read_barcodes(im, formats=form)] not in ([said], ["0" + said] if kind == "upca" else [said]):
        raise Refuse(say("The barcode did not read back as written; shorten the text"))
    folder = Path.home() / "Documents"
    name = "".join(c for c in said if c.isalnum() or c in " -_")[:30].strip() or "code"
    return save(im, folder / _free(folder, f"{BARS[kind][1]} {name}", "png"))


# ---------- faces ----------

def faces_in(im):
    """Where the picture's faces are, as [x, y, width, height] in its pixels. Found only, never recognized."""
    import cv2
    model = places.models("yunet.onnx")
    if not model.is_file():
        raise Refuse(say("The face finder's file is missing: {0}", model))
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    img = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    finder = cv2.FaceDetectorYN.create(str(model), "", (320, 320), 0.6, 0.3, 5000)
    side = max(img.shape[:2])
    found = []
    # a face that fills the picture is seen small, one in a crowd is seen large
    for want in sorted({min(480, side), min(1280, side), min(2560, max(side, 1600))}):
        k = want / side
        seen = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
        h, w = seen.shape[:2]
        # upright first; a turned one is taken only when it is surer
        for turn, least in ((None, 0.7), (cv2.ROTATE_90_CLOCKWISE, 0.85), (cv2.ROTATE_90_COUNTERCLOCKWISE, 0.85), (cv2.ROTATE_180, 0.85)):
            if turn is not None and want > 1280:
                continue
            at = seen if turn is None else cv2.rotate(seen, turn)
            finder.setInputSize((at.shape[1], at.shape[0]))
            got = finder.detect(at)[1]
            for row in got if got is not None else []:
                x, y, fw, fh, score = *map(float, row[:4]), float(row[-1])
                if score < least:
                    continue
                if turn == cv2.ROTATE_90_CLOCKWISE:
                    x, y, fw, fh = y, h - x - fw, fh, fw
                elif turn == cv2.ROTATE_90_COUNTERCLOCKWISE:
                    x, y, fw, fh = w - y - fh, x, fh, fw
                elif turn == cv2.ROTATE_180:
                    x, y = w - x - fw, h - y - fh
                found.append(([x / k, y / k, fw / k, fh / k], score))
    if not found:
        return []
    keep = cv2.dnn.NMSBoxes([b for b, _ in found], [s for _, s in found], 0.6, 0.3)
    return [[round(v, 1) for v in found[int(n)][0]] for n in np.array(keep).reshape(-1)]


def _free(folder, stem, ext):
    n, name = 2, f"{stem}.{ext}"
    while (folder / name).exists():
        name = f"{stem} ({n}).{ext}"
        n += 1
    return name


# ---------- several pictures in one ----------

def flat(im):
    """On white paper, without transparency."""
    if im.mode in ("RGBA", "LA", "P", "PA"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB")


def join(files, opts):
    if len(files) < 2:
        raise Refuse(say("Choose at least two pictures"))
    ims = [flat(upright(f)) for f in files]
    how = opts.get("how", "row")
    gap = round(number(opts, "gap", 0, 200, 0))
    if how == "grid":
        cols = math.ceil(math.sqrt(len(ims)))
        rows = math.ceil(len(ims) / cols)
        cw, ch = min(max(i.width for i in ims), 2400), min(max(i.height for i in ims), 2400)
        sheet = Image.new("RGB", (cols * cw + (cols + 1) * gap, rows * ch + (rows + 1) * gap), (255, 255, 255))
        for n, i in enumerate(ims):
            i = ImageOps.contain(i, (cw, ch), Image.LANCZOS)
            x = gap + (n % cols) * (cw + gap) + (cw - i.width) // 2
            y = gap + (n // cols) * (ch + gap) + (ch - i.height) // 2
            sheet.paste(i, (x, y))
    elif how == "column":
        w = min(i.width for i in ims)
        ims = [i.resize((w, round(i.height * w / i.width)), Image.LANCZOS) for i in ims]
        sheet = Image.new("RGB", (w, sum(i.height for i in ims) + gap * (len(ims) - 1)), (255, 255, 255))
        y = 0
        for i in ims:
            sheet.paste(i, (0, y))
            y += i.height + gap
    else:
        h = min(i.height for i in ims)
        ims = [i.resize((round(i.width * h / i.height), h), Image.LANCZOS) for i in ims]
        sheet = Image.new("RGB", (sum(i.width for i in ims) + gap * (len(ims) - 1), h), (255, 255, 255))
        x = 0
        for i in ims:
            sheet.paste(i, (x, 0))
            x += i.width + gap
    if max(sheet.size) > 30000:
        raise Refuse(say("The joined picture is too large to save; make the pictures smaller first"))
    photo = all(keep_ext(f) == "jpg" for f in files)
    return save(sheet, out_path(files[0], "joined", "jpg" if photo else "png"))


def gif(files, opts):
    if len(files) < 2:
        raise Refuse(say("Choose at least two pictures"))
    seconds = number(opts, "seconds", 0.05, 10, 0.7)
    first = flat(upright(files[0]))
    first.thumbnail((1200, 1200), Image.LANCZOS)
    frames = [first]
    for f in files[1:]:
        frame = Image.new("RGB", first.size, (255, 255, 255))
        i = ImageOps.contain(flat(upright(f)), first.size, Image.LANCZOS)
        frame.paste(i, ((first.width - i.width) // 2, (first.height - i.height) // 2))
        frames.append(frame)
    out = out_path(files[0], "moving", "gif")
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=round(seconds * 1000), loop=0, optimize=True)
    return out


def tiff(files, opts):
    pages = []
    for f in files:
        import image_open
        pages += [flat(ImageOps.exif_transpose(p)) for p in image_open.frames(f)]
    if not pages:
        raise Refuse(say("No pictures"))
    out = out_path(files[0], "pages", "tiff")
    pages[0].save(out, save_all=True, append_images=pages[1:], compression="tiff_deflate")
    return out


TOOLS = {"crop": crop, "adjust": adjust, "enlarge": enlarge, "blur": blur, "watermark": watermark, "nodata": nodata, "text": text,
         "codes": codes}
TOGETHER = {"join": join, "gif": gif, "tiff": tiff}
NO_FILE = {"qr": qr, "barcode": barcode}
