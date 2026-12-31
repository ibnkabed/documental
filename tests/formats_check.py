"""Every picture kind Documental accepts becomes a PDF.

Makes a small picture in each format Pillow can write (and an SVG, a 3-page TIFF, a transparent
PNG), in a temporary folder deleted afterward, and checks that `pdf_tools.picture_doc` turns each
into pages with ink on them: an SVG as vector drawing with its text, a TIFF as one page per page.
Camera RAW is checked only when a sample is given: `--raw <file.dng|.cr2|...>`.

Usage: python -X utf8 tests/run.py formats_check [--raw <file>]
"""
import shutil
import sys
import tempfile
from pathlib import Path


from PIL import Image, ImageDraw

import image_open
import pdf_tools


def page(colour):
    im = Image.new("RGB", (600, 800), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((50, 50, 550, 750), outline=colour, width=8)
    d.text((100, 100), "Documental", fill="black")
    return im


def ink(p):
    pix = p.get_pixmap(dpi=30)
    return sum(1 for i in range(0, len(pix.samples), pix.n) if pix.samples[i] < 200)


def main(argv):
    raw = argv[argv.index("--raw") + 1] if "--raw" in argv else None
    tmp = Path(tempfile.mkdtemp(prefix="pf-fmt-"))
    fails = []
    try:
        a = page("red")
        a.save(tmp / "t.gif", save_all=True, append_images=[page("blue")], duration=200, loop=0)
        a.save(tmp / "t.tiff", save_all=True, append_images=[page("blue"), page("green")])
        for ext in ("jpg", "png", "webp", "bmp", "avif", "tga", "pcx", "jp2", "ppm"):
            a.save(tmp / f"t.{ext}")
        a.resize((256, 256)).save(tmp / "t.ico")
        import pillow_heif
        pillow_heif.register_heif_opener()
        a.save(tmp / "t.heic")
        rgba = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
        ImageDraw.Draw(rgba).ellipse((50, 50, 350, 250), fill=(0, 0, 200, 255))
        rgba.save(tmp / "alpha.png")
        (tmp / "t.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200">'
                                   '<rect x="10" y="10" width="280" height="180" fill="none" stroke="green" stroke-width="6"/>'
                                   '<text x="40" y="110" font-size="30">SVG vector</text></svg>', encoding="utf-8")
        files = sorted(tmp.iterdir())
        if raw:
            files.append(Path(raw))
        for f in files:
            if image_open.ext(f) not in image_open.EXTS:
                fails.append(f"{f.name}: not in image_open.EXTS")
                continue
            try:
                doc = pdf_tools.picture_doc([str(f)], "a4")
            except Exception as e:  # noqa: BLE001
                fails.append(f"{f.name}: {e}")
                continue
            want = 3 if f.suffix == ".tiff" else 1
            ok = doc.page_count == want and all(ink(p) > 20 for p in doc)
            if f.suffix == ".svg":
                ok = ok and not doc[0].get_images() and "SVG vector" in doc[0].get_text()
            print(f"{'OK  ' if ok else 'FAIL'} {f.name}: {doc.page_count} page(s)")
            if not ok:
                fails.append(f.name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("all formats: OK" if not fails else "FAILED: " + ", ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
