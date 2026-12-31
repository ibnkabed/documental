"""«أدوات الصور» and «توقيعي» on files this test makes itself, in a short temporary folder deleted afterward.
No network. --models also runs the two local models (BiRefNet_lite and LaMa, about a minute).

Usage: python -X utf8 tests/run.py "pictures_check [--models] [--keep]"
"""
import gc
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import pymupdf
import suite
from PIL import Image, ImageDraw

fails = []
os.environ["DOCUMENTAL_NO_CLIPBOARD"] = "1"   # what the user copied stays theirs


def check(name, cond, why=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(why)))
    if not cond:
        fails.append(name)


class Ran:
    stderr = ""


def run(script, *args):
    r = Ran()
    try:
        return Path(suite.engine(script, args)["output"]), r
    except SystemExit as e:
        r.stderr = str(e.code)
        return None, r


def more(tmp, src, photo):
    """The tools of image_more.py."""
    gray = np.asarray(photo.convert("L")).astype(int)
    out, r = run("image_tools", "crop", "--box=0.25,0.25,0.75,0.75", src)
    check("crop keeps the chosen box", out and Image.open(out).size == (800, 600), r.stderr)
    out, r = run("image_tools", "crop", "--ratio=1:1", src)
    check("crop to a square", out and Image.open(out).size == (1200, 1200), r.stderr)
    framed = tmp / "framed.png"
    f = Image.new("RGB", (400, 300), (255, 255, 255))
    ImageDraw.Draw(f).rectangle((100, 80, 299, 199), fill=(30, 90, 160))
    f.save(framed)
    out, r = run("image_tools", "crop", "--trim", framed)
    check("crop trims the empty border", out and Image.open(out).size == (200, 120), r.stderr)
    out, r = run("image_tools", "adjust", "--brightness=30", src)
    check("adjust brightens", out and np.asarray(Image.open(out).convert("L")).mean() > gray.mean() + 5, r.stderr)
    out, r = run("image_tools", "adjust", "--color=-100", src)
    ok = False
    if out:
        a = np.asarray(Image.open(out).convert("RGB")).astype(int)
        ok = np.abs(a[:, :, 0] - a[:, :, 2]).max() <= 3
    check("adjust takes the colour out", ok, r.stderr)
    out, r = run("image_tools", "enlarge", "--times=2", src)
    check("enlarge doubles", out and Image.open(out).size == (3200, 2400), r.stderr)
    mask = tmp / "hide.png"
    m = Image.new("L", photo.size, 0)
    ImageDraw.Draw(m).rectangle((450, 450, 1050, 750), fill=255)
    m.save(mask)
    for how in ("blur", "pixel", "black"):
        out, r = run("image_tools", "blur", f"--mask={mask}", f"--how={how}", src)
        ok = False
        if out:
            g = np.asarray(Image.open(out).convert("L")).astype(int)
            # the dark stroke is gone from under the mask, and nothing outside it moved
            ok = (how == "black" or g[540:660, 700:800].min() > 60) and np.abs(g[:400] - gray[:400]).max() < 12 and (how != "black" or g[600, 750] < 10)
        check(f"hidden by {how}, the rest kept", ok, r.stderr)
    for place in ("center", "tile", "bottom-right"):
        out, r = run("image_tools", "watermark", "--text=نسخة للعرض", f"--place={place}", "--opacity=0.6", "--color=red", src)
        ok = False
        if out:
            a = np.asarray(Image.open(out).convert("RGB")).astype(int)
            red = (a[:, :, 0] - a[:, :, 2] > 60)
            ok = 2000 < red.sum() < 0.5 * red.size and Image.open(out).size == photo.size
        check(f"watermark written ({place})", ok, r.stderr)
    tagged = tmp / "tagged.jpg"
    exif = Image.Exif()
    exif[0x010F] = "Documental test camera"
    exif.get_ifd(0x8825)[1] = "N"
    photo.save(tagged, exif=exif)
    out, r = run("image_tools", "nodata", tagged)
    check("hidden data removed", out and not Image.open(out).getexif() and Image.open(tagged).getexif(), r.stderr)
    out, r = run("image_tools", "convert", "--to=ico", framed)
    sizes = Image.open(out).info.get("sizes", set()) if out else set()
    check("an icon with Windows' sizes", {(16, 16), (48, 48), (72, 72), (144, 144), (256, 256)} <= set(sizes), sizes)
    for to in ("gif", "avif"):
        out, r = run("image_tools", "convert", f"--to={to}", framed)
        check(f"convert to {to}", out and Image.open(out).size == (400, 300), r.stderr)
    out, r = run("image_tools", "join", "--how=row", src, framed)
    check("joined in a row", out and Image.open(out).size == (round(1600 * 300 / 1200) + 400, 300), r.stderr)
    out, r = run("image_tools", "join", "--how=column", src, framed)
    check("joined in a column", out and Image.open(out).size == (400, 300 + 300), r.stderr)
    out, r = run("image_tools", "join", "--how=grid", src, framed, src)
    check("joined in a grid", out and Image.open(out).size == (3200, 2400), r.stderr)
    out, r = run("image_tools", "gif", "--seconds=0.2", src, framed)
    check("a moving GIF of two frames", out and getattr(Image.open(out), "n_frames", 1) == 2, r.stderr)
    out, r = run("image_tools", "tiff", src, framed)
    check("a TIFF of two pages", out and getattr(Image.open(out), "n_frames", 1) == 2, r.stderr)
    # a code is made in Documents, read back, and removed: the test leaves nothing there
    said = "https://example.com/وثيقة?id=42"
    out, r = run("image_tools", "qr", f"--text={said}")
    check("a QR code is made", bool(out), r.stderr)
    if out:
        code = tmp / "code.png"
        shutil.move(out, code)
        out, r = run("image_tools", "codes", code)
        check("and read back as written", out and out.read_text(encoding="utf-8-sig").strip() == said, r.stderr)
    # bar codes: each kind made with its check digit, read back; a wrong digit refused
    for kind, typed, says in (("code128", "Box 12/a", "Box 12/a"), ("code39", "AB-12", "AB-12"), ("ean13", "628100000000", "6281000000007"),
                              ("ean8", "1234567", "12345670"), ("upca", "03600029145", "0036000291452"), ("itf", "1540014128876", "15400141288763")):
        out, r = run("image_tools", "barcode", f"--kind={kind}", f"--text={typed}")
        check(f"a {kind} bar code is made", bool(out), r.stderr)
        if out:
            code = tmp / f"{kind}.png"
            shutil.move(out, code)
            out, r = run("image_tools", "codes", code)
            check("and read back", out and out.read_text(encoding="utf-8-sig").strip() == says, r.stderr)
    for kind, typed in (("ean13", "6281000000001"), ("ean8", "12345671"), ("upca", "036000291453"), ("itf", "15400141288761"), ("itf", "123"), ("code39", "ab"), ("code128", "عربي")):
        out, r = run("image_tools", "barcode", f"--kind={kind}", f"--text={typed}")
        check(f"a wrong {kind} is refused", not out, typed)
    # faces, upright, small, dark and turned: every one of the seven, on a public-domain NASA picture
    import image_more
    crew = Image.open(Path(__file__).parent / "samples" / "crew-sts107-nasa.jpg").convert("RGB")
    for how, seen in (("as it is", crew), ("small", crew.resize((300, 300))), ("dark", crew.point(lambda v: v // 4)), ("on its side", crew.rotate(90, expand=True))):
        check(f"faces found, {how}", len(image_more.faces_in(seen)) == 7, len(image_more.faces_in(seen)))
    check("no face in a blank picture", image_more.faces_in(Image.new("RGB", (400, 300), (200, 200, 200))) == [])
    # text in a picture: printed here with the page writer's own font, read by Windows' reader
    page = pymupdf.open()
    p = page.new_page(width=600, height=200)
    p.insert_text((40, 80), "Documental reads 2026", fontsize=32)
    p.insert_text((40, 140), "second line here", fontsize=32)
    shot = tmp / "words.png"
    p.get_pixmap(dpi=150).save(shot)
    page.close()
    out, r = run("image_tools", "text", shot)
    lines = out.read_text(encoding="utf-8-sig").split("\n") if out else []
    check("the picture's words, line by line", len(lines) >= 2 and "Documental" in lines[0] and "2026" in lines[0] and "second" in lines[1], lines or r.stderr)


def main():
    tmp =Path(tempfile.mkdtemp(prefix="pfpic", dir="C:\\Temp" if Path("C:\\Temp").is_dir() else None))
    try:
        # a sheet of paper on a dark table, with a dark stroke on it
        photo = Image.new("RGB", (1600, 1200), (40, 45, 50))
        d = ImageDraw.Draw(photo)
        d.polygon([(300, 150), (1300, 200), (1250, 1100), (350, 1050)], fill=(235, 235, 230))
        d.line([(500, 500), (1000, 700)], fill=(10, 10, 10), width=14)
        src = tmp / "photo.jpg"
        photo.save(src, quality=92)

        out, r = run("image_tools", "resize", "--percent=50", src)
        check("resize halves", out and Image.open(out).size == (800, 600), r.stderr)
        out, r = run("image_tools", "convert", "--to=png", src)
        check("convert to PNG", out and out.suffix == ".png" and Image.open(out).format == "PNG", r.stderr)
        out, r = run("image_tools", "compress", "--level=strong", src)
        check("compress writes a smaller JPEG", out and out.stat().st_size < src.stat().st_size, r.stderr)
        out, r = run("image_tools", "rotate", "--angle=90", src)
        check("rotate turns", out and Image.open(out).size == (1200, 1600), r.stderr)
        out, r = run("image_tools", "paper", src)
        ok = False
        if out:
            p = np.asarray(Image.open(out).convert("L"))
            ok = p.mean() > 180 and abs(p.shape[1] / p.shape[0] - 950 / 900) < 0.25
        check("paper keeps the sheet only", ok, r.stderr)
        check("original untouched", Image.open(src).size == (1600, 1200))
        more(tmp, src, photo)

        # the signature: placed on a turned page, upright where it was asked; a mark on every page
        doc = pymupdf.open()
        p1 = doc.new_page()
        p1.set_rotation(90)
        doc.new_page()
        pdf = tmp / "doc.pdf"
        doc.save(pdf)
        sig = tmp / "توقيعي تجربة.png"
        s = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
        ImageDraw.Draw(s).rectangle((20, 20, 380, 60), fill=(0, 0, 0, 255))   # a bar at the top of the signature
        s.save(sig)
        out, r = run("sign", "place", f"--sig={sig}", "--page=1", "--at=0.6,0.7,0.95,0.95", pdf)
        ok = False
        if out:
            pix = pymupdf.open(out)[0].get_pixmap(dpi=40)
            a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].mean(2)
            ys, xs = np.nonzero(a < 100)
            # bottom right of the page as seen, and the bar above the middle of the signature (upright)
            ok = len(xs) > 0 and xs.mean() > 0.6 * pix.width and ys.mean() > 0.7 * pix.height and xs.max() - xs.min() > ys.max() - ys.min()
        check("signature placed upright on a turned page", ok, r.stderr)
        out, r = run("sign", "mark", f"--sig={sig}", "--width=0.5", "--opacity=0.3", pdf)
        ok = False
        if out:
            d2 = pymupdf.open(out)
            ok = all(len(pg.get_images()) == 1 for pg in d2)
        check("mark on every page", ok, r.stderr)

        if "--models" in sys.argv:
            out, r = run("image_tools", "nobg", src)
            ok = False
            if out:
                a = np.asarray(Image.open(out))[:, :, 3]
                ok = a[50, 50] < 40 and a[600, 750] > 200   # the table goes, the dark stroke (the subject) stays
            check("background removed, the stroke kept (BiRefNet_lite)", ok, r.stderr)
            mask = tmp / "mask.png"
            m = Image.new("L", photo.size, 0)
            ImageDraw.Draw(m).line([(500, 500), (1000, 700)], fill=255, width=60)
            m.save(mask)
            out, r = run("image_tools", "erase", f"--mask={mask}", src)
            ok = False
            if out:
                g = np.asarray(Image.open(out).convert("L")).astype(int)
                ok = g[600, 750] > 180 and abs(g[100, 100] - np.asarray(photo.convert("L"))[100, 100]) < 10
            check("stroke erased, the rest kept (LaMa)", ok, r.stderr)
    finally:
        if "--keep" in sys.argv:
            print("kept:", tmp)
        else:
            d2 = doc = None
            gc.collect()   # a document still open keeps its file, and the folder stayed behind
            shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + ("ALL OK" if not fails else f"{len(fails)} FAILED"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
