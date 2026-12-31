"""Open any picture Documental accepts, in one place.

Pillow reads most formats itself (AVIF too, since Pillow 11.3). HEIC/HEIF needs
pillow-heif, camera RAW needs rawpy, and SVG is drawn by PyMuPDF. A multi-page
TIFF gives all its pages; an animated GIF/WebP gives its first frame only.
"""
import io
from pathlib import Path

from PIL import Image, ImageOps

HEIF = {".heic", ".heif", ".hif"}
RAW = {".dng", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".orf", ".rw2", ".raf", ".pef", ".srw"}
VECTOR = {".svg"}
PLAIN = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".avif",
         ".ico", ".jp2", ".j2k", ".tga", ".pcx", ".psd", ".ppm", ".pgm", ".pbm", ".dds"}
EXTS = PLAIN | HEIF | RAW | VECTOR
MULTI = {".tif", ".tiff"}  # every page goes in; a GIF's other frames are animation


def ext(path):
    return Path(path).suffix.lower()


def _svg(path, dpi=200):
    import pymupdf
    doc = pymupdf.open(str(path))
    pix = doc[0].get_pixmap(dpi=dpi, alpha=True)
    return Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)


def _raw(path):
    import rawpy
    with rawpy.imread(str(path)) as r:
        return _camera_picture(r) or Image.fromarray(r.postprocess(use_camera_wb=True, output_bps=8))


def _camera_picture(r):
    """The camera's own finished picture inside the RAW file, upright, when it is full size; None
    otherwise. A phone's RAW (Apple ProRAW) developed without the phone's own tone map comes out
    dull and dark beside what the user saw when he took it (measured)."""
    import rawpy
    try:
        thumb = r.extract_thumb()
        if thumb.format != rawpy.ThumbFormat.JPEG:
            return None
        im = Image.open(io.BytesIO(thumb.data))
        im.load()
    except (rawpy.LibRawError, OSError):
        return None
    if min(im.size) < 0.9 * min(r.sizes.width, r.sizes.height) or max(im.size) < 0.9 * max(r.sizes.width, r.sizes.height):
        return None   # a small preview: the RAW data itself is developed
    if im.getexif().get(0x0112):   # it says itself how it is turned
        return ImageOps.exif_transpose(im).convert("RGB")
    turn = {3: 180, 5: 90, 6: 270}.get(r.sizes.flip)
    sensor_wide = r.sizes.raw_width >= r.sizes.raw_height
    if turn and (turn == 180 or (im.width >= im.height) == sensor_wide):
        im = im.rotate(turn, expand=True)
    return im.convert("RGB")


def frames(path):
    """Every page of the picture as an upright PIL image (one, except a multi-page TIFF)."""
    e = ext(path)
    if e in VECTOR:
        return [_svg(path)]
    if e in RAW:
        return [_raw(path)]
    if e in HEIF:
        import pillow_heif
        pillow_heif.register_heif_opener()
    im = Image.open(path)
    if e not in MULTI or getattr(im, "n_frames", 1) == 1:
        im.load()
        return [ImageOps.exif_transpose(im)]
    pages = []
    for i in range(im.n_frames):
        im.seek(i)
        pages.append(ImageOps.exif_transpose(im.copy()))
    return pages


def open_image(path):
    """The picture (its first page) as an upright PIL image."""
    return frames(path)[0]
