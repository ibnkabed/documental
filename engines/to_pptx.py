"""PDF -> PowerPoint inside Documental (in place of LibreOffice Impress).

A page becomes a slide of its own size: every line of text a text box where it stood, in its typeface,
size and colour, and everything that is not text (pictures, lines, shades) one picture behind the boxes.
Turned text and text no font can name stay in that picture, so the slide looks as the page did.
"""
import io
import re
import tempfile
import unicodedata
from pathlib import Path

import pymupdf
from words import say

ARABIC = re.compile("[؀-ۿݐ-ݿࢠ-ࣿ]")
MARKS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufe00-\ufe0f]")
DPI = 150


def family(name):
    """The family a PDF font name stands for: "ABCDEF+TimesNewRomanPS-BoldMT" -> "Times New Roman"."""
    n = re.sub(r"^[A-Z]{6}\+", "", name)
    n = re.sub(r"^PF([A-Za-z0-9]+?)[0-9a-f]{8}$", r"\1", n)
    n = re.split(r"[-,]", n)[0]
    n = re.sub(r"(PSMT|PS|MT)$", "", n)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n).strip() or "Arial"


def lines_of(page, rtl_rows):
    """[(text, rect, size, font, colour, bold, italic, right to left)], horizontal lines only."""
    out = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans or abs(line["dir"][1]) > 0.01 or line["dir"][0] < 0:
                continue
            text = MARKS.sub("", unicodedata.normalize("NFKC", "".join(s["text"] for s in line["spans"]))).strip()
            if not text or "\ufffd" in text:
                continue
            big = max(spans, key=lambda s: len(s["text"].strip()))
            rect = pymupdf.Rect(spans[0]["bbox"])
            for s in spans[1:]:
                rect |= pymupdf.Rect(s["bbox"])
            rtl = bool(ARABIC.search(text))
            if rtl:
                text = said(rect, rtl_rows) or text
            out.append((text, rect, big["size"], big["font"], big["color"], bool(big["flags"] & 16) or "Bold" in big["font"],
                        bool(big["flags"] & 2), rtl))
    return out


def said(rect, rows):
    """The reading order's own words for a right-to-left row, where they are known."""
    best = None
    for box, text in rows:
        r = pymupdf.Rect(box)
        both = rect & r
        if not both.is_empty and both.get_area() > 0.8 * rect.get_area() and r.get_area() < 1.4 * rect.get_area():
            best = text
    return best


def _rows(doc):
    """{page number: [(box, text)]} of right-to-left rows in reading order, from the editor's own reader."""
    import json

    import documental
    out = {}
    if not any(ARABIC.search(unicodedata.normalize("NFKC", p.get_text())) for p in doc):
        return out
    with tempfile.TemporaryDirectory(prefix="docpptx-") as work:
        f = Path(work) / "in.pdf"
        doc.save(str(f), encryption=pymupdf.PDF_ENCRYPT_NONE)
        steps = [{"tool": "doc_open", "args": {"path": str(f)}}]
        steps += [{"tool": "text_lines", "args": {"doc": 1, "page": i + 1}} for i in range(doc.page_count)]
        report = json.loads(documental.craft(json.dumps(steps), work))
        for i, step in enumerate(report["steps"][1:]):
            if step["status"] == "ok":
                out[i] = [(r["rect"], r["text"]) for r in step["result"][0]["lines"] if ARABIC.search(r["text"])]
    return out


def write(doc, dst, stage=lambda t: None):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Emu, Pt
    try:
        rows = _rows(doc)
    except Exception:   # noqa: BLE001 - the page's own order is used
        rows = {}
    pages = [p.rect for p in doc]
    w, h = max(r.width for r in pages), max(r.height for r in pages)
    k = min(1.0, 4032 / max(w, h))   # PowerPoint's largest slide is 56 inches
    pres = Presentation()
    pres.slide_width, pres.slide_height = Emu(int(w * k * 12700)), Emu(int(h * k * 12700))
    blank = pres.slide_layouts[6]
    for n, page in enumerate(doc):
        stage(say("Slide {0} of {1}", n + 1, doc.page_count))
        slide = pres.slides.add_slide(blank)
        r = page.rect
        ox, oy = (w - r.width) / 2, (h - r.height) / 2
        lines = lines_of(page, rows.get(n, []))
        one = pymupdf.open()
        one.insert_pdf(doc, from_page=n, to_page=n)
        back = one[0]
        for _t, rect, *_ in lines:   # words only: what is drawn or pictured under them stays
            back.add_redact_annot(rect * page.derotation_matrix + (0.5, 1, -0.5, -1), cross_out=False)
        if lines:
            back.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        pix = back.get_pixmap(dpi=DPI, alpha=False)
        if not pix.is_unicolor or pix.pixel(0, 0) != (255, 255, 255):
            place = [Emu(int(v * k * 12700)) for v in (ox, oy, r.width, r.height)]
            data = pix.tobytes("jpeg", jpg_quality=90) if any(back.get_images()) else pix.tobytes("png")
            slide.shapes.add_picture(io.BytesIO(data), *place)
        for text, rect, size, font, colour, bold, italic, rtl in lines:
            spare = max(4.0, 0.06 * rect.width)   # another machine's letters may be a little wider
            x0, x1 = (rect.x0 - spare, rect.x1) if rtl else (rect.x0, rect.x1 + spare)
            box = slide.shapes.add_textbox(*(Emu(int(v * k * 12700)) for v in (ox + x0, oy + rect.y0, x1 - x0, rect.height)))
            frame = box.text_frame
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
            frame.word_wrap, frame.auto_size, frame.vertical_anchor = False, MSO_AUTO_SIZE.NONE, MSO_ANCHOR.MIDDLE
            para = frame.paragraphs[0]
            if rtl:
                para._p.get_or_add_pPr().set("rtl", "1")
                para.alignment = PP_ALIGN.RIGHT
            run = para.add_run()
            run.text = "".join(c for c in text if c >= " " or c == "\t")
            f = run.font
            f.size, f.bold, f.italic = Pt(max(1, round(size * k * 2) / 2)), bold, italic
            f.color.rgb = RGBColor((colour >> 16) & 255, (colour >> 8) & 255, colour & 255)
            name = family(font)
            f.name = name
            props = run._r.get_or_add_rPr()
            if rtl:
                props.set("lang", "ar-SA")
                cs = props.makeelement(qn("a:cs"), {"typeface": name})
                props.append(cs)
    pres.save(str(dst))
    return dst
