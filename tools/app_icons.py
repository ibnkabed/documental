"""Builds Documental's clock icons: the paper clip of the app's own icon alone, whole in
the colour of the state.

The drawing is documental-mark.svg in app/assets/app-icon/ibnkabed (white is solid, black is clear). After changing it,
render it to documental-mark-2048.png at 2048 px,
then build every size, planes 1 and 32 bits in every frame:

    python -X utf8 tools/app_icons.py [folder for the clock icons]

The app's own icon (documental.ico, documental-256.png: a gold clip on a page, on a green tile) is not drawn here:
documental-2048.png is its master, and documental.svg its flat drawing.
"""
import io
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ASSETS = Path(__file__).resolve().parent.parent / "app" / "assets"
APP = ASSETS / "app-icon" / "ibnkabed"
STATES = {"white": (255, 255, 255), "green": (52, 199, 89), "blue": (77, 163, 255), "orange": (0xF2, 0xA2, 0x3A), "red": (255, 59, 48)}
# 72 and 144 are what the taskbar and the desktop ask for on the user's screen (300%)
SIZES = (16, 20, 24, 32, 40, 48, 64, 72, 96, 128, 144, 256)
CLOCK_HEIGHT = 0.875  # the clip's share of the clock icon


def ico(frames):
    head, body = [], b""
    at = 6 + 16 * len(frames)
    for im in frames:
        n = im.width
        if n == 256:
            b = io.BytesIO()
            im.save(b, "PNG")
            data = b.getvalue()
        else:
            px = np.asarray(im)[::-1, :, [2, 1, 0, 3]].tobytes()
            row = (n + 31) // 32 * 4
            data = struct.pack("<IiiHHIIiiII", 40, n, 2 * n, 1, 32, 0, len(px) + row * n, 0, 0, 0, 0) + px + bytes(row * n)
        head.append(struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), at + len(body)))
        body += data
    return struct.pack("<HHH", 0, 1, len(frames)) + b"".join(head) + body


def mark_at(page, n, share):
    """The mark as an alpha map in an n-pixel square, `share` of it tall, its edges on whole pixels so they stay sharp."""
    def snap(v):
        return max(2, n - 2 * round((n - v) / 2))

    h = snap(n * share)
    w = snap(h * page.width / page.height)
    out = Image.new("L", (n, n))
    out.paste(page.resize((w, h), Image.BOX), ((n - w) // 2, (n - h) // 2))
    return out


def main():
    clock = Path(sys.argv[1]) if len(sys.argv) > 1 else ASSETS / "tray"
    clock.mkdir(exist_ok=True)
    mark = Image.open(APP / "documental-mark-2048.png").convert("L")
    page = mark.crop(mark.point(lambda v: 255 * (v > 40)).getbbox())
    for name, colour in STATES.items():
        frames = []
        for n in SIZES:
            im = Image.new("RGBA", (n, n), colour)
            im.putalpha(mark_at(page, n, CLOCK_HEIGHT))
            frames.append(im)
        (clock / f"{name}.ico").write_bytes(ico(frames))


if __name__ == "__main__":
    main()
