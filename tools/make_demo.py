"""The README's moving demo and pictures, from the pictures the window check keeps (tests/window_check.py).

    python tools/make_demo.py <folder with 03-edit.png ...>      needs Pillow
"""
import sys
from pathlib import Path

from PIL import Image

TO = Path(__file__).resolve().parent.parent / ".github" / "readme"
SCENES = ("02-pdf", "03-edit", "04-word", "05-picture", "06-pdf-tools", "07-picture-tools", "08-signature", "10-home-arabic", "11-pdf-arabic", "12-dark")
WIDTH, HOLD, FADE = 760, 2000, 4     # points across, milliseconds a scene stays, steps between two


def main():
    folder = Path(sys.argv[1])
    pictures = [Image.open(folder / f"{name}.png").convert("RGB") for name in SCENES]
    small = [p.resize((WIDTH, round(p.height * WIDTH / p.width)), Image.LANCZOS) for p in pictures]
    frames, times = [], []
    for i, scene in enumerate(small):
        frames.append(scene)
        times.append(HOLD)
        after = small[(i + 1) % len(small)]
        for k in range(1, FADE):
            frames.append(Image.blend(scene, after, k / FADE))
            times.append(70)
    sheet = Image.new("RGB", (WIDTH, small[0].height * len(small)))
    for i, scene in enumerate(small):
        sheet.paste(scene, (0, i * small[0].height))
    colours = sheet.quantize(128, method=Image.Quantize.MEDIANCUT)
    flat = [f.quantize(palette=colours, dither=Image.Dither.NONE) for f in frames]
    flat[0].save(TO / "demo.gif", save_all=True, append_images=flat[1:], duration=times, loop=0, optimize=True)
    pictures[SCENES.index("03-edit")].save(TO / "window.png", optimize=True)
    pictures[SCENES.index("10-home-arabic")].save(TO / "window-ar.png", optimize=True)
    for f in ("demo.gif", "window.png", "window-ar.png"):
        print(f, round((TO / f).stat().st_size / 1e6, 2), "MB")


if __name__ == "__main__":
    main()
