"""«أدوات الصور»: everyday work on pictures, many at once, each writing a new file
beside its original, which is never touched.

    python -X utf8 image_tools.py <tool> [--key=value ...] <pictures...> [--no-open]

Tools (no network; the last two run free open models on this machine's processor):
  resize    --percent=50 | --width=1600          smaller or larger, the shape kept
  convert   --to=jpg|png|webp|bmp|tiff           HEIC from a phone too
  compress  --level=medium|strong|light          JPEG (PNG with transparency stays PNG, fewer colours)
  rotate    --angle=90|180|270|auto              auto: as the phone held it (EXIF)
  paper     (crop to the sheet of paper in the photo, straightened, at its own size)
  nobg      (background removed: BiRefNet_lite, MIT, models\\birefnet-lite.onnx) -> PNG
  erase     --mask=<png>                         what is white in the mask is filled from around it
                                                 (LaMa, Apache-2.0, models\\lama.onnx); the erase window writes the mask
  and those of image_more.py: crop, adjust, enlarge, blur, watermark, nodata, text, codes, join, gif, tiff, qr, barcode
Prints "STAGE: ..." while working, "WARN: ..." for a note, and "-> <file>" for each result.
"""
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # image_open (-I drops the script folder)
import image_open  # noqa: E402
import models  # noqa: E402
from words import say  # noqa: E402
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 72, 96, 128, 144, 256)
FORMATS = ("jpg", "png", "webp", "bmp", "tiff", "gif", "ico", "avif")
LEVELS = {"light": (90, None), "medium": (80, 2400), "strong": (65, 1600)}


class Refuse(Exception):
    pass


def out_path(src, suffix, ext):
    stem = src.with_name(f"{src.stem} - {suffix}")
    out = stem.with_suffix("." + ext)
    n = 2
    while out.exists() or out.resolve() == src.resolve():
        out = src.with_name(f"{src.stem} - {suffix} ({n}).{ext}")
        n += 1
    return out


def load(path):
    try:
        im = image_open.open_image(path)
    except Exception as e:
        raise Refuse(say("Could not open the picture {0}: {1}", path.name, e))
    return im


def keep_ext(src):
    ext = src.suffix.lower().lstrip(".")
    return {"jpeg": "jpg", "jfif": "jpg", "heic": "jpg", "heif": "jpg", "hif": "jpg", "tif": "tiff",
            "svg": "png", "psd": "png", "dds": "png", "pcx": "png", "tga": "png", "ico": "png",
            "jp2": "png", "j2k": "png", "ppm": "png", "pgm": "png", "pbm": "png"}.get(ext, "jpg" if "." + ext in image_open.RAW else ext) or "png"


def save(im, out, quality=92):
    ext = out.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            rgba = im.convert("RGBA")
            bg.paste(rgba, mask=rgba.getchannel("A"))
            im = bg
        im.convert("RGB").save(out, quality=quality, optimize=True, progressive=True)
    elif ext == ".png":
        im.save(out, optimize=True)
    elif ext == ".webp":
        im.save(out, quality=quality)
    elif ext == ".bmp":
        im.convert("RGBA" if im.mode in ("RGBA", "LA") else "RGB").save(out)
    elif ext == ".ico":
        # a square with every size Windows asks for, the picture whole inside it
        side = max(im.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(im.convert("RGBA"), ((side - im.width) // 2, (side - im.height) // 2))
        if side < 256:
            square = square.resize((256, 256), Image.LANCZOS)
        square.save(out, sizes=[(s, s) for s in ICON_SIZES])
    elif ext == ".gif":
        im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(out)
    elif ext == ".avif":
        im.save(out, quality=min(quality, 80))
    else:
        im.save(out)
    return out


def resize(src, opts):
    im = ImageOps.exif_transpose(load(src))
    if opts.get("width"):
        w = int(opts["width"])
        h = round(im.height * w / im.width)
    else:
        p = float(opts.get("percent", 50)) / 100
        w, h = round(im.width * p), round(im.height * p)
    if w < 8 or h < 8 or w > 20000 or h > 20000:
        raise Refuse(say("The size asked for is not reasonable"))
    return save(im.resize((w, h), Image.LANCZOS), out_path(src, f"{w}x{h}", keep_ext(src)))


def convert(src, opts):
    to = opts.get("to", "jpg").lower()
    if to not in FORMATS:
        raise Refuse(say("Unknown format"))
    im = ImageOps.exif_transpose(load(src))
    return save(im, out_path(src, "converted", to))


def compress(src, opts):
    quality, side = LEVELS.get(opts.get("level", "medium"), LEVELS["medium"])
    im = ImageOps.exif_transpose(load(src))
    if side and max(im.size) > side:
        k = side / max(im.size)
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    if alpha:
        out = out_path(src, "compressed", "png")
        im.convert("RGBA").quantize(256, method=Image.Quantize.FASTOCTREE).save(out, optimize=True)
    else:
        out = save(im, out_path(src, "compressed", "jpg"), quality)
    before, after = src.stat().st_size, out.stat().st_size
    if after >= before:
        print("WARN: " + say("{0}: did not get smaller ({1} KB became {2}); the original is already compressed", src.name, before // 1024, after // 1024), flush=True)
    else:
        print("WARN: " + say("{0}: {1} KB became {2} KB", src.name, before // 1024, after // 1024), flush=True)
    return out


def rotate(src, opts):
    im = load(src)
    angle = opts.get("angle", "90")
    if angle == "auto":
        turned = ImageOps.exif_transpose(im)
    else:
        turned = ImageOps.exif_transpose(im).rotate(-int(angle), expand=True)
    return save(turned, out_path(src, "rotated", keep_ext(src)))


def paper(src, opts):
    import cv2
    im = ImageOps.exif_transpose(load(src)).convert("RGB")
    img = np.array(im)[:, :, ::-1].copy()
    h, w = img.shape[:2]
    k = max(1, max(h, w) // 1000)
    small = cv2.resize(img, (w // k, h // k))
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (7, 7), 0)
    _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        raise Refuse(say("The edges of the paper were not found in {0}", src.name))
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.15 * small.shape[0] * small.shape[1]:
        raise Refuse(say("The edges of the paper were not found in {0}: photograph it on a darker background", src.name))
    quad = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True).reshape(-1, 2)
    pts = (quad if len(quad) == 4 else cv2.boxPoints(cv2.minAreaRect(c))).astype(np.float32) * k
    s, df = pts.sum(1), np.diff(pts, axis=1).ravel()
    tl, tr, br, bl = pts[np.argmin(s)], pts[np.argmin(df)], pts[np.argmax(s)], pts[np.argmax(df)]
    width = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    height = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    H = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl]), np.float32([[0, 0], [width, 0], [width, height], [0, height]]))
    flat = cv2.warpPerspective(img, H, (width, height), flags=cv2.INTER_CUBIC)
    return save(Image.fromarray(flat[:, :, ::-1]), out_path(src, "paper", "jpg" if keep_ext(src) != "png" else "png"))


def session(key):
    path = models.path_of(key)
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    opts.intra_op_num_threads = min(8, os.cpu_count() or 4)   # measured: 8 threads ran LaMa in 9 s, all 22 in 16 s
    return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])


MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def matte(im):
    """The subject's soft matte (0..255) at the picture's size, from BiRefNet_lite (1024 px)."""
    s = session("background")
    small = np.asarray(im.convert("RGB").resize((1024, 1024), Image.BILINEAR), np.float32) / 255
    x = ((small - MEAN) / STD).transpose(2, 0, 1)[None]
    logits = s.run(None, {s.get_inputs()[0].name: x.astype(np.float32)})[0][0, 0]
    m = 1 / (1 + np.exp(-logits))
    return Image.fromarray((m * 255).clip(0, 255).astype(np.uint8)).resize(im.size, Image.BILINEAR)


def nobg(src, opts):
    im = ImageOps.exif_transpose(load(src)).convert("RGBA")
    print("STAGE: " + say("Separating the background"), flush=True)
    a = matte(im)
    # a signature or a stamp on paper: ink stays, paper goes; the matte alone keeps the paper's grain
    rgba = np.array(im)
    rgba[:, :, 3] = np.minimum(rgba[:, :, 3], np.array(a))
    return save(Image.fromarray(rgba), out_path(src, "no background", "png"))


def fill(im, hole):
    """The picture with the white of `hole` filled from around it by LaMa (512 px), blended back only there.

    LaMa sees a square around the hole (the hole and as much again of its surroundings), not the whole
    picture, so a small hole in a large photo is filled at nearly its own resolution. A line that crosses
    the hole is continued through it: to remove a thing, paint over all of it."""
    from PIL import ImageFilter
    s = session("erase")
    rgb = im.convert("RGB")
    hole = hole.convert("L").resize(im.size, Image.NEAREST)
    ys, xs = np.nonzero(np.asarray(hole) >= 128)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    side = max(x1 - x0, y1 - y0) * 2 + 32
    side = min(max(side, 256), max(im.size))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    left = min(max(0, cx - side // 2), max(0, im.width - side))
    top = min(max(0, cy - side // 2), max(0, im.height - side))
    box = (left, top, min(im.width, left + side), min(im.height, top + side))
    part, part_hole = rgb.crop(box), hole.crop(box)
    small = np.asarray(part.resize((512, 512), Image.LANCZOS), np.float32) / 255
    mask = (np.asarray(part_hole.resize((512, 512), Image.NEAREST)) >= 128).astype(np.float32)
    names = [i.name for i in s.get_inputs()]
    out = s.run(None, {names[0]: small.transpose(2, 0, 1)[None], names[1]: mask[None, None]})[0][0]
    scale = 255.0 if out.max() <= 1.5 else 1.0
    filled_part = Image.fromarray((out.transpose(1, 2, 0) * scale).clip(0, 255).astype(np.uint8)).resize(part.size, Image.LANCZOS)
    filled = rgb.copy()
    filled.paste(filled_part, box[:2])
    # only the hole changes, with a soft edge two pixels wide
    soft = hole.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(2))
    result = rgb.copy()
    result.paste(filled, mask=soft)
    if im.mode == "RGBA":
        result = result.convert("RGBA")
        result.putalpha(im.getchannel("A"))
    return result


def erase(src, opts):
    mask = Path(opts.get("mask", ""))
    if not mask.is_file():
        raise Refuse(say("Nothing was marked to erase"))
    im = ImageOps.exif_transpose(load(src))
    hole = Image.open(mask).convert("L").resize(im.size, Image.NEAREST)
    if not np.asarray(hole).any():
        raise Refuse(say("Nothing was marked to erase"))
    print("STAGE: " + say("Erasing and filling"), flush=True)
    return save(fill(im, hole), out_path(src, "erased", keep_ext(src)))


TOOLS = {"resize": resize, "convert": convert, "compress": compress, "rotate": rotate, "paper": paper, "nobg": nobg, "erase": erase}


def main():
    import image_more as more
    args = sys.argv[1:]
    tools = {**TOOLS, **more.TOOLS}
    if not args or args[0] not in {*tools, *more.TOGETHER, *more.NO_FILE}:
        print(__doc__)
        sys.exit(2)
    tool = args[0]
    opts = {a[2:].split("=", 1)[0]: a.split("=", 1)[1] for a in args[1:] if a.startswith("--") and "=" in a}
    opts.update({a[2:]: "1" for a in args[1:] if a.startswith("--") and "=" not in a and a != "--no-open"})
    files = [Path(a) for a in args[1:] if not a.startswith("--")]
    if tool in more.TOGETHER or tool in more.NO_FILE:
        try:
            out = {**more.TOGETHER, **more.NO_FILE}[tool]([f.resolve() for f in files], opts)
        except (Refuse, more.Refuse) as e:
            sys.exit(str(e))
        print(f"-> {out}", flush=True)
        return
    if not files:
        print("FAIL: " + say("No pictures"), file=sys.stderr)
        sys.exit(1)
    failed = 0
    for f in files:
        try:
            print(f"STAGE: {f.name}", flush=True)
            out = tools[tool](f.resolve(), opts)
            print(f"-> {out}", flush=True)
        except Refuse as e:
            failed += 1
            print(f"WARN: {e}", flush=True)
            print(str(e), file=sys.stderr)
    sys.exit(1 if failed == len(files) else 0)


if __name__ == "__main__":
    main()
