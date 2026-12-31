"""Pages laid out exactly, written as a PDF by the layout engine Documental carries: pictures, rules and lines of text, each
at its place in points. Arabic is shaped by HarfBuzz inside the engine, and only the letters used go
into the file, with their map to text, so any viewer searches and copies them.

write([Page(width, height, pictures, rules, texts)], fonts) -> PDF bytes
"""
import base64
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Text:
    """A line of text standing on `base`; a right-to-left one ends at x1, another starts at x0."""
    text: str
    x0: float
    x1: float
    base: float
    size: float
    family: str
    bold: bool = False
    colour: str = "#000000"
    rtl: bool = False


@dataclass
class Page:
    width: float
    height: float
    pictures: list = field(default_factory=list)   # (x, y, width, height, bytes or base64)
    rules: list = field(default_factory=list)      # (x0, y0, x1, y1, thickness, colour, dotted)
    texts: list = field(default_factory=list)


def quoted(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ") + '"'


def kind(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"\x89PNG":
        return "png"
    return "svg"


FONTS = Path(__file__).resolve().parent.parent / "fonts"
ROOM = 4000   # wider than any page, so a line never wraps


def source(pages, folder):
    out = ['#set text(top-edge: "baseline", bottom-edge: "baseline", hyphenate: false)', "#set par(leading: 0pt, spacing: 0pt)"]
    count = 0
    for n, page in enumerate(pages):
        if n:
            out.append("#pagebreak()")
        out.append(f"#set page(width: {page.width:.3f}pt, height: {page.height:.3f}pt, margin: 0pt)")
        body = []
        for x, y, w, h, data in page.pictures:
            data = base64.b64decode(data) if isinstance(data, str) else data
            name = f"p{count}.{kind(data)}"
            count += 1
            (Path(folder) / name).write_bytes(data)
            body.append(f'#place(top + left, dx: {x:.3f}pt, dy: {y:.3f}pt, image("{name}", width: {w:.3f}pt, height: {h:.3f}pt, fit: "stretch"))')
        for x0, y0, x1, y1, thick, colour, dotted in page.rules:
            pen = f'paint: rgb("{colour}"), thickness: {thick:.3f}pt'
            if dotted:   # round dots, one thickness apart
                pen += f', cap: "round", dash: (array: (0pt, {2 * thick:.3f}pt), phase: 0pt)'
            body.append(f"#place(top + left, line(start: ({x0:.3f}pt, {y0:.3f}pt), end: ({x1:.3f}pt, {y1:.3f}pt), stroke: ({pen})))")
        for t in page.texts:
            side = "right" if t.rtl else "left"
            x = t.x1 - ROOM if t.rtl else t.x0
            style = (f"font: {quoted(t.family)}, size: {t.size:.2f}pt, fill: rgb(\"{t.colour}\"), weight: {700 if t.bold else 400}, "
                     f"dir: {'rtl' if t.rtl else 'ltr'}, lang: \"{'ar' if t.rtl else 'en'}\"")
            body.append(f"#place(top + left, dx: {x:.3f}pt, dy: {t.base:.3f}pt, box(width: {ROOM}pt, "
                        f"align({side}, text({style}, {quoted(t.text)}))))")
        out.append("\n".join(body) or "#h(0pt)")
    return "\n".join(out)


def write(pages, fonts=()):
    import documental
    with tempfile.TemporaryDirectory(prefix="docpages-") as folder:
        text = source(pages, folder)
        return bytes(documental.typeset(text, folder, [str(f) for f in fonts]))


def document(text, out, size=14):
    """A plain document on A4: one paragraph for each line of `text`, each set from its own side."""
    import re
    rtl = re.compile(r"[\u0590-\u08ff\ufb1d-\ufefc]")
    body = ["#set page(paper: \"a4\", margin: 2.2cm)", f"#set text(font: \"Amiri\", size: {size}pt)",
            "#set par(leading: 0.9em, spacing: 1.1em)"]
    for line in text.splitlines():
        if not line.strip():
            continue
        side = "rtl" if rtl.search(line) else "ltr"
        body.append(f"#par(text(dir: {side}, lang: \"{'ar' if side == 'rtl' else 'en'}\", {quoted(line.strip())}))")
    import documental
    fonts = [str(f) for f in (FONTS / "Amiri").glob("*.ttf")]   # its letters stay whole when the page is edited
    with tempfile.TemporaryDirectory(prefix="docpages-") as folder:
        Path(out).write_bytes(bytes(documental.typeset("\n".join(body), folder, fonts)))
