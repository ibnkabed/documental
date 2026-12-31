"""The conversions Documental lacked, each writing a new file beside its original.

    convert_more <tool> [--key=value ...] <file> [<file> ...]

From a PDF (its text read as the summary and the translation read it, a scanned page by Windows' reader):
  totext  --to=txt|md|html            -> "<name>.txt" / ".md" / ".html"
  epub                                -> "<name>.epub", a book that reflows on a phone or a reader
  long    --dpi=110                   -> "<name> - long.png", every page under the one before
  tiff    --dpi=200                   -> "<name>.tiff", one page of the TIFF for each page
  svg                                 -> folder "<name> - svg", a drawing for each page
From a document (Word, Excel, PowerPoint, the old kinds, books, web pages, messages):
  topdf                               -> "<name> - converted.pdf"
  modern                              -> "<name>.docx" or "<name>.xlsx" from a kind of before 2007, OpenDocument or text
  plain                               -> "<name>.txt" (a sheet: "<name>.csv")
From a picture:
  table                               -> "<name>.xlsx": the picture's table, cell by cell
"""
import csv
import html
import io
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdf_tools  # noqa: E402
from pdf_tools import Refuse, out_path, stage, warn  # noqa: E402
from words import arabic, say  # noqa: E402

RTL_LETTER = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")


def is_rtl(text):
    return len(RTL_LETTER.findall(text)) > len(re.findall("[A-Za-z]", text))


# ---------- from a PDF ----------

def read(src, opt):
    import pdf_ai
    doc = pdf_tools.open_pdf(src)
    pages = pdf_ai.read(doc, pdf_tools.pages_of(opt.get("pages", ""), doc.page_count))
    return pages, is_rtl(" ".join(p.text for p in pages)[:20000])


def _md(pages):
    out = []
    for p in pages:
        for kind, value in p.items:
            if kind == "table":
                wide = max(len(r) for r in value)
                rows = [[c.replace("|", "\\|").replace("\n", " ") for c in r] + [""] * (wide - len(r)) for r in value]
                out += ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * wide] + ["| " + " | ".join(r) + " |" for r in rows[1:]]
            else:
                out.append({"h2": "## ", "h3": "### ", "li": "- "}.get(kind, "") + value)
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _txt(pages):
    out = []
    for p in pages:
        for kind, value in p.items:
            out.append("\n".join("\t".join(r) for r in value) if kind == "table" else ("• " if kind == "li" else "") + value)
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _html_items(items):
    out, points = [], []

    def close():
        if points:
            out.append("<ul>" + "".join(f"<li>{p}</li>" for p in points) + "</ul>")
            points.clear()
    for kind, value in items:
        if kind == "li":
            points.append(html.escape(value, quote=False))
            continue
        close()
        if kind == "table":
            out.append("<table>" + "".join("<tr>" + "".join(f"<td>{html.escape(c, quote=False)}</td>" for c in r) + "</tr>" for r in value) + "</table>")
        else:
            tag = kind if kind in ("h2", "h3") else "p"
            out.append(f"<{tag}>{html.escape(value, quote=False)}</{tag}>")
    close()
    return "\n".join(out)


PAGE_CSS = ("body {font-family: 'Segoe UI', Tahoma, Arial, sans-serif; line-height: 1.7; max-width: 46em; margin: 2em auto; padding: 0 1em;}"
            " table {border-collapse: collapse; margin: 1em 0;} td {border: 1px solid #999; padding: .3em .6em;}")


def totext(src, opt):
    to = opt.get("to", "txt").lower()
    if to not in ("txt", "md", "html"):
        raise Refuse(say("Unknown format"))
    pages, rtl = read(src, opt)
    dst = out_path(src, "", "." + to)
    if to == "html":
        body = "\n".join(_html_items(p.items) for p in pages)
        said = (f'<!DOCTYPE html>\n<html lang="{"ar" if rtl else "en"}" dir="{"rtl" if rtl else "ltr"}"><head><meta charset="utf-8">'
                f"<title>{html.escape(Path(src).stem)}</title><style>{PAGE_CSS}</style></head>\n<body>\n{body}\n</body></html>\n")
        dst.write_text(said, encoding="utf-8")
    else:
        dst.write_text(_md(pages) if to == "md" else _txt(pages), encoding="utf-8-sig" if to == "txt" else "utf-8")
    return dst


def epub(src, opt):
    """An EPUB 3 book: a chapter at each large heading (or every 20 pages), a contents page, right to left for Arabic."""
    import uuid
    pages, rtl = read(src, opt)
    title = Path(src).stem
    chapters, cur, name = [], [], None
    for p in pages:
        for kind, value in p.items:
            if kind == "h2" and cur and sum(len(str(v)) for _k, v in cur) > 600:
                chapters.append((name, cur))
                cur, name = [], None
            if kind == "h2" and name is None:
                name = value
            cur.append((kind, value))
        if len(cur) > 400:
            chapters.append((name, cur))
            cur, name = [], None
    if cur:
        chapters.append((name, cur))
    lang, way = ("ar", "rtl") if rtl else ("en", "ltr")
    named = [(n or (arabic("Part {0}", i + 1) if rtl else f"Part {i + 1}"), items) for i, (n, items) in enumerate(chapters)]
    head = (f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
            f'xmlns:epub="http://www.idpf.org/2007/ops" lang="{lang}" xml:lang="{lang}" dir="{way}"><head><meta charset="utf-8"/>'
            "<title>{t}</title><link rel=\"stylesheet\" href=\"book.css\"/></head><body>")
    dst = out_path(src, "", ".epub")
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="book/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("book/book.css", "body {line-height: 1.7; margin: 1em;} h2 {margin-top: 1.5em;} table {border-collapse: collapse;}"
                   " td {border: 1px solid #888; padding: .2em .5em;}")
        for i, (n, items) in enumerate(named):
            z.writestr(f"book/c{i + 1}.xhtml", head.replace("{t}", html.escape(n)) + _html_items(items).replace("<br>", "<br/>") + "</body></html>")
        nav = "".join(f'<li><a href="c{i + 1}.xhtml">{html.escape(n)}</a></li>' for i, (n, _items) in enumerate(named))
        z.writestr("book/nav.xhtml", head.replace("{t}", html.escape(title)) + f'<nav epub:type="toc"><h1>{html.escape(title)}</h1><ol>{nav}</ol></nav></body></html>')
        items = "".join(f'<item id="c{i + 1}" href="c{i + 1}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(named)))
        spine = "".join(f'<itemref idref="c{i + 1}"/>' for i in range(len(named)))
        z.writestr("book/content.opf",
                   '<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                   f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">urn:uuid:{uuid.uuid4()}</dc:identifier>'
                   f"<dc:title>{html.escape(title)}</dc:title><dc:language>{lang}</dc:language>"
                   '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
                   '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                   f'<item id="css" href="book.css" media-type="text/css"/>{items}</manifest>'
                   f'<spine page-progression-direction="{way}">{spine}</spine></package>')
    return dst


def _shots(src, dpi):
    import pymupdf
    from PIL import Image
    doc = pdf_tools.open_pdf(src)
    for i, page in enumerate(doc):
        stage(say("Page {0} of {1}", i + 1, doc.page_count))
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
        yield Image.frombuffer("RGB", (pix.width, pix.height), pix.samples, "raw", "RGB", pix.stride, 1).copy()


def long(src, opt):
    from PIL import Image
    dpi = max(40, min(300, int(opt.get("dpi", "110") or 110)))
    doc = pdf_tools.open_pdf(src)
    tall = sum(p.rect.height for p in doc) * dpi / 72
    if tall > 60000:   # a picture taller than this opens nowhere
        dpi = max(30, int(dpi * 60000 / tall))
        warn(say("The file is long, so the resolution went down to {0} to keep it one picture that opens", dpi))
    shots = list(_shots(src, dpi))
    sheet = Image.new("RGB", (max(s.width for s in shots), sum(s.height for s in shots)), (255, 255, 255))
    y = 0
    for s in shots:
        sheet.paste(s, ((sheet.width - s.width) // 2, y))
        y += s.height
    dst = out_path(src, "long", ".png")
    sheet.save(dst, optimize=True)
    return dst


def tiff(src, opt):
    dpi = max(72, min(400, int(opt.get("dpi", "200") or 200)))
    shots = list(_shots(src, dpi))
    dst = out_path(src, "", ".tiff")
    shots[0].save(dst, save_all=True, append_images=shots[1:], compression="tiff_deflate", dpi=(dpi, dpi))
    return dst


def svg(src, opt):
    doc = pdf_tools.open_pdf(src)
    folder = pdf_tools.out_dir(src, "svg")
    for i, page in enumerate(doc):
        stage(say("Page {0} of {1}", i + 1, doc.page_count))
        (folder / f"page-{i + 1:03}.svg").write_text(page.get_svg_image(text_as_path=True), encoding="utf-8")
    return folder


# ---------- from a document ----------

def topdf(src, opt):
    import office
    src = Path(src)
    if src.suffix.lower() not in office.KINDS:
        raise Refuse(say("Documental does not open this type: {0}", src.suffix))
    stage(say("Converting the document to PDF"))
    data, notes = office.pdf_of(src)
    dst = out_path(src, "converted")
    dst.write_bytes(data)
    for said in dict.fromkeys(notes):
        if said in (office.PLAIN, office.RICH) or said.startswith("!"):
            warn(said.lstrip("!"))
    return dst


def _markdown(text):
    """The few marks of a Markdown note as simple HTML."""
    out, points = [], []

    def close():
        if points:
            out.append("<ul>" + "".join(f"<li>{p}</li>" for p in points) + "</ul>")
            points.clear()

    def inline(s):
        s = html.escape(s, quote=False)
        s = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<b>{m[1] or m[2]}</b>", s)
        return re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    for line in text.replace("\r\n", "\n").split("\n"):
        if m := re.match(r"(#{1,6})\s+(.*)", line):
            close()
            level = min(3, len(m[1]))
            out.append(f"<h{level}>{inline(m[2].strip('# '))}</h{level}>")
        elif m := re.match(r"\s*(?:[-*+]|\d+[.)])\s+(.*)", line):
            points.append(inline(m[1]))
        elif line.strip():
            close()
            out.append(f"<p>{inline(line)}</p>")
        else:
            close()
    close()
    return "".join(out)


def body_of(src):
    """A document's text as simple HTML: paragraphs, headings, lists, tables, bold and slanted words."""
    import office
    import office_more
    ext = src.suffix.lower()
    data = src.read_bytes()
    if ext == ".rtf":
        return office._rtf(data)
    if ext in (".doc", ".dot"):
        return office._paragraphs(office._doc(src))
    if ext in (".ppt", ".pps"):
        return office._ppt(src)
    if ext in (".odt", ".ott", ".odp", ".otp"):
        return office._odf(src)
    if ext == ".md":
        return _markdown(office._decoded(data))
    if ext in office.TEXT:
        return office._paragraphs(office._decoded(data))
    if ext in office.WEB:
        return office_more._clean(office._decoded(office_more._declared(data)), keep_pictures=False)[0]
    if ext == ".eml":
        return office_more._eml(data)[0]
    if ext == ".msg":
        return office_more._msg(src)[0]
    if ext in office.WORD:
        return _docx_body(src)
    if ext in office.SLIDES:
        return _pptx_body(src)
    raise Refuse(say("This type is not converted: {0}", src.suffix))


def _docx_body(src):
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(str(src))
    out = []
    for child in d.element.body.iterchildren():
        if child.tag.endswith("}p"):
            p = Paragraph(child, d)
            said = html.escape(p.text, quote=False)
            style = (p.style.name or "").lower() if p.style is not None else ""
            tag = "h1" if style in ("title", "heading 1") else "h2" if style == "heading 2" else "h3" if style.startswith("heading") else "li" if "list" in style else "p"
            out.append(f"<{tag}>{said or '&#160;'}</{tag}>")
        elif child.tag.endswith("}tbl"):
            t = Table(child, d)
            out.append("<table>" + "".join("<tr>" + "".join(f"<td>{html.escape(c.text, quote=False)}</td>" for c in r.cells) + "</tr>" for r in t.rows) + "</table>")
    return "".join(out)


def _pptx_body(src):
    from pptx import Presentation
    out = []
    for n, slide in enumerate(Presentation(str(src)).slides, 1):
        lines = [p.text for shape in slide.shapes if shape.has_text_frame for p in shape.text_frame.paragraphs if p.text.strip()]
        if lines:
            out.append(f"<h2>{html.escape(lines[0], quote=False)}</h2>" + "".join(f"<p>{html.escape(t, quote=False)}</p>" for t in lines[1:]))
    return "".join(out)


class _Reader(HTMLParser):
    """Simple HTML as a list of blocks: (kind, [(text, {"b","i","u","size"})], align) and ("table", rows)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.runs, self.kind, self.align = [], None, "p", ""
        self.marks, self.sizes = {"b": 0, "i": 0, "u": 0}, []
        self.table, self.row, self.cell = None, None, None

    def start(self, kind, attrs):
        self.end()
        self.kind, self.runs = kind, []
        m = re.search(r"text-align:\s*(\w+)", dict(attrs).get("style") or "")
        self.align = m[1] if m else ""

    def end(self):
        if self.runs is None:
            return
        if any(t.strip() for t, _m in self.runs):
            self.blocks.append((self.kind, self.runs, self.align))
        self.runs = None

    def handle_starttag(self, tag, attrs):
        if tag in ("p", "h1", "h2", "h3", "h4", "li", "div", "blockquote", "pre") and self.cell is None:
            self.start("h3" if tag == "h4" else tag if tag in ("h1", "h2", "h3", "li") else "p", attrs)
        elif tag in ("b", "strong"):
            self.marks["b"] += 1
        elif tag in ("i", "em"):
            self.marks["i"] += 1
        elif tag == "u":
            self.marks["u"] += 1
        elif tag == "span":
            m = re.search(r"font-size:\s*([\d.]+)pt", dict(attrs).get("style") or "")
            self.sizes.append(float(m[1]) if m else None)
        elif tag == "br":
            self.handle_data("\n")
        elif tag == "table":
            self.end()
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("p", "h1", "h2", "h3", "h4", "li", "div", "blockquote", "pre") and self.cell is None:
            self.end()
        elif tag in ("b", "strong"):
            self.marks["b"] = max(0, self.marks["b"] - 1)
        elif tag in ("i", "em"):
            self.marks["i"] = max(0, self.marks["i"] - 1)
        elif tag == "u":
            self.marks["u"] = max(0, self.marks["u"] - 1)
        elif tag == "span" and self.sizes:
            self.sizes.pop()
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None and self.table is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            if self.table:
                self.blocks.append(("table", self.table, ""))
            self.table = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
            return
        if self.table is not None:
            return
        if self.runs is None:
            if not data.strip():
                return
            self.kind, self.runs, self.align = "p", [], ""
        size = next((s for s in reversed(self.sizes) if s), None)
        self.runs.append((data, {"b": self.marks["b"] > 0, "i": self.marks["i"] > 0, "u": self.marks["u"] > 0, "size": size}))


def blocks_of(body):
    r = _Reader()
    r.feed(body)
    r.close()
    r.end()
    return r.blocks


def _docx(body, dst):
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    d = docx.Document()

    def direction(p, text):
        if is_rtl(text):
            p._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
            for r in p.runs:
                r._r.get_or_add_rPr().append(OxmlElement("w:rtl"))
    for kind, value, align in blocks_of(body):
        if kind == "table":
            wide = max(len(r) for r in value)
            t = d.add_table(rows=len(value), cols=wide)
            t.style = "Table Grid"
            whole = " ".join(c for r in value for c in r)
            if is_rtl(whole):
                t._tbl.tblPr.append(OxmlElement("w:bidiVisual"))
            for i, row in enumerate(value):
                for k, said in enumerate(row):
                    cell = t.cell(i, k)
                    cell.text = said
                    direction(cell.paragraphs[0], said)
            continue
        said = "".join(t for t, _m in value)
        if kind in ("h1", "h2", "h3"):
            p = d.add_heading(level=int(kind[1]))
        elif kind == "li":
            p = d.add_paragraph(style="List Bullet")
        else:
            p = d.add_paragraph()
        for text, marks in value:
            pieces = text.split("\n")
            for n, piece in enumerate(pieces):
                run = p.add_run(piece)
                run.bold = marks["b"] or None
                run.italic = marks["i"] or None
                run.underline = marks["u"] or None
                if marks["size"]:
                    run.font.size = Pt(marks["size"])
                run._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:cs"), "Arial")
                if n + 1 < len(pieces):
                    run.add_break()
        if align in ("center", "right"):
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if align == "center" else WD_ALIGN_PARAGRAPH.RIGHT
        direction(p, said)
    d.save(str(dst))


def modern(src, opt):
    """A kind of before 2007, OpenDocument, text or a page -> the Office kind of today, its text, tables and looks kept."""
    import office
    src = Path(src)
    ext = src.suffix.lower()
    if ext in office.WORD | office.SHEET | office.SLIDES:
        raise Refuse(say("{0} is already in the current Office format", src.name))
    stage(say("Converting to the current Office format"))
    if ext in (".xls", ".xlt", ".csv", ".tsv", ".ods", ".ots"):
        data = office._xls(src) if ext in (".xls", ".xlt") else office._ods(src) if ext in (".ods", ".ots") else office._csv(src.read_bytes(), ext)
        dst = out_path(src, "", ".xlsx")
        dst.write_bytes(data)
        return dst
    body = body_of(src)
    dst = out_path(src, "", ".docx")
    _docx(body, dst)
    if ext in (".doc", ".dot", ".ppt", ".pps", ".odt", ".ott", ".odp", ".otp"):
        warn(say("Text, headings and tables were carried over; pictures and fine styles are not carried from this format"))
    return dst


def plain(src, opt):
    import office
    src = Path(src)
    ext = src.suffix.lower()
    if ext in office.SHEET or ext in (".xls", ".xlt", ".ods", ".ots"):
        import openpyxl
        data = src.read_bytes() if ext in office.SHEET else office._xls(src) if ext in (".xls", ".xlt") else office._ods(src)
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        made = []
        for ws in wb.worksheets:
            rows = [["" if v is None else v for v in r] for r in ws.iter_rows(values_only=True)]
            while rows and not any(str(v).strip() for v in rows[-1]):
                rows.pop()
            if not rows:
                continue
            dst = out_path(src, "" if len(wb.worksheets) == 1 else ws.title, ".csv")
            with open(dst, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerows(rows)
            made.append(dst)
        if not made:
            raise Refuse(say("{0} is empty", src.name))
        for m in made[:-1]:
            print(f"-> {m}", flush=True)
        return made[-1]
    lines = []
    for kind, value, _align in blocks_of(body_of(src)):
        lines.append("\n".join("\t".join(r) for r in value) if kind == "table" else ("• " if kind == "li" else "") + "".join(t for t, _m in value))
        lines.append("")
    if not "".join(lines).strip():
        raise Refuse(say("No text in {0}", src.name))
    dst = out_path(src, "", ".txt")
    dst.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8-sig")
    return dst


# ---------- a picture's table ----------

def table(src, opt):
    """The words of a photographed or scanned table put in the cells its ruled lines make; without lines, in the
    columns its gaps make. Windows' reader reads the words; none is written by a model."""
    import tempfile

    import cv2
    import image_open
    import numpy as np
    import scan_to_text as st
    from openpyxl import Workbook
    from openpyxl.styles import Border, Side
    from PIL import ImageOps
    src = Path(src)
    try:
        im = ImageOps.exif_transpose(image_open.open_image(src)).convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise Refuse(say("Could not open the picture {0}", src.name)) from e
    k = 2 if max(im.size) < 1400 else 1
    if k > 1:
        im = im.resize((im.width * k, im.height * k))
    img = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    stage(say("Reading the words"))
    with tempfile.TemporaryDirectory(prefix="doctable-") as tmp:
        words = st.reading(img, Path(tmp) / "p.png")
    if not words:
        raise Refuse(say("No text was read in {0}", src.name))
    stage(say("Finding the cells"))
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    h, w = gray.shape
    across = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, w // 12), 1)))
    down = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, h // 14))))

    def places(strength, least):
        """Where the lines are: the middles of the runs where a line is long enough."""
        on = strength >= least
        out, start = [], None
        for i, v in enumerate(list(on) + [False]):
            if v and start is None:
                start = i
            elif not v and start is not None:
                out.append((start + i - 1) / 2)
                start = None
        return out
    ys = places((across > 0).sum(1), 0.25 * w)
    xs = places((down > 0).sum(0), 0.2 * h)
    rtl = is_rtl(" ".join(wd["text"] for wd in words))
    ruled = len(ys) >= 3 and len(xs) >= 3
    if ruled:
        grid = [[[] for _ in range(len(xs) - 1)] for _ in range(len(ys) - 1)]
        outside = 0
        for wd in words:
            cx, cy = wd["x"] + wd["w"] / 2, wd["y"] + wd["h"] / 2
            r = next((i for i in range(len(ys) - 1) if ys[i] <= cy < ys[i + 1]), None)
            c = next((i for i in range(len(xs) - 1) if xs[i] <= cx < xs[i + 1]), None)
            if r is None or c is None:
                outside += 1
            else:
                grid[r][c].append(wd)
        rows = []
        for line in grid:
            cells = []
            for group in line:
                # a cell of several lines: each line in its reading order, top to bottom
                parts = sorted(st.boxes(group), key=lambda g: min(v["y"] for v in g)) if group else []
                by_line = {}
                for g in parts:
                    by_line.setdefault(round(min(v["y"] for v in g) / max(8.0, 0.6 * max(v["h"] for v in g))), []).extend(g)
                cells.append(" ".join(st.reading_order(g)[0] for _key, g in sorted(by_line.items())).strip())
            rows.append(cells[::-1] if rtl else cells)
        if outside:
            warn(say("{0} word(s) outside the table's borders were not written to the file", outside))
    else:
        lines = {}
        for group in st.boxes(words):
            lines.setdefault(round(min(v["y"] for v in group) / max(8.0, 0.6 * max(v["h"] for v in group))), []).append(group)
        rows = []
        for _key, groups in sorted(lines.items()):
            groups.sort(key=lambda g: min(v["x"] for v in g), reverse=rtl)
            rows.append([st.reading_order(g)[0].strip() for g in groups])
        warn(say("No table lines were found; each line became a row, divided at its wide gaps"))
    rows = [r for r in rows if any(r)]
    if not rows:
        raise Refuse(say("No text was read in {0}", src.name))
    wb = Workbook()
    ws = wb.active
    ws.sheet_view.rightToLeft = rtl
    thin = Side(style="thin")
    for r in rows:
        ws.append([pdf_tools._cell(c) for c in r])
    for row in ws.iter_rows():
        for c in row:
            if ruled:
                c.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(60, max(8, max(len(str(c.value or "")) for c in col) + 2))
    dst = out_path(src, "", ".xlsx")
    wb.save(str(dst))
    warn(say("Check the numbers against the picture: they were read by the computer"))
    return dst


TOOLS = {"totext": totext, "epub": epub, "long": long, "tiff": tiff, "svg": svg, "topdf": topdf, "modern": modern, "plain": plain,
         "table": table}


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in TOOLS:
        sys.exit(__doc__)
    opt, files = pdf_tools.parse(sys.argv[2:])
    missing = [f for f in files if not Path(f).is_file()]
    if missing or not files:
        sys.exit(say("File not found: ") + (missing[0] if missing else say("No file chosen")))
    try:
        made = [TOOLS[sys.argv[1]](f, opt) for f in files]
    except Refuse as e:
        sys.exit(str(e))
    for m in made:
        print(f"-> {m}", flush=True)


if __name__ == "__main__":
    main()
