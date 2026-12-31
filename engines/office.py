"""Word, Excel, PowerPoint and plain-text files -> "<name> - converted.pdf" with Documental's own reader
(app\\crates\\host\\src\\office.rs; no LibreOffice, no Microsoft Office).

The new formats are read whole. The kinds of before 2007 and OpenDocument are read for their text,
tables and headings, and the user is told that their fine layout is not carried over.
"""
import html
import io
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pdf_tools
from pdf_tools import Refuse, stage, warn
from words import comma, say

WORD = {".docx", ".docm", ".dotx", ".dotm"}
SHEET = {".xlsx", ".xlsm", ".xltx", ".xltm"}
SLIDES = {".pptx", ".pptm", ".ppsx", ".ppsm", ".potx", ".potm"}
TEXT = {".txt", ".md", ".log"}
OLD = {".doc", ".dot", ".rtf", ".xls", ".xlt", ".csv", ".tsv", ".odt", ".ott", ".ods", ".ots", ".odp", ".otp", ".ppt", ".pps"}
BOOK = {".epub", ".fb2", ".mobi", ".xps", ".oxps", ".cbz"}
WEB = {".html", ".htm", ".xhtml"}
MAIL = {".eml", ".msg"}
DRAWING = {".vsdx", ".vsdm", ".vstx", ".vstm", ".odg", ".otg"}
KINDS = WORD | SHEET | SLIDES | TEXT | OLD | BOOK | WEB | MAIL | DRAWING
NOT_READ = {".vsd", ".vst"}   # Visio before 2013 keeps its drawings in a closed binary form: refused in words, never drawn wrong
PLAIN = "This file's text and tables were opened without its exact layout: its format is old or is not a current Office format"
RICH = "This file's text was opened with bold, italics, alignment and tables, without its pictures or fine styles"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def pdf_of(path, archival=False):
    """(the PDF's bytes, what could not be carried over)."""
    import documental
    path = Path(path)
    ext = path.suffix.lower()
    if ext in NOT_READ:
        raise Refuse(say("{0} is from old Visio (before 2013), whose closed format cannot be drawn correctly here; save it from Visio as vsdx, then open it", path.name))
    data = path.read_bytes()
    if ext in DRAWING:
        return _drawing(path, data)
    kind = "docx" if ext in WORD else "xlsx" if ext in SHEET else "pptx" if ext in SLIDES else None
    if kind and data[:8] == OLE:
        raise Refuse(say("{0} is locked with a password; open it in its own program, save it without the password and try again", path.name))
    if kind:
        try:
            made, said = documental.office(data, kind, archival)
        except RuntimeError as e:
            raise Refuse(say("Could not read {0}: {1}", path.name, e)) from e
        return bytes(made), _undrawn(said) + list(said)
    if ext in (".xls", ".xlt"):
        return bytes(documental.office(_xls(path), "xlsx", archival)[0]), [PLAIN]
    if ext in (".csv", ".tsv"):
        return bytes(documental.office(_csv(data, ext), "xlsx", archival)[0]), []
    if ext in (".ods", ".ots"):
        return bytes(documental.office(_ods(path), "xlsx", archival)[0]), [PLAIN]
    if ext in (".odt", ".ott", ".odp", ".otp"):
        return _story(_odf(path)), [PLAIN]
    if ext == ".rtf":
        return _story(_rtf(data)), [RICH]
    if ext in BOOK | WEB | MAIL:
        import office_more
        return office_more.pdf_of(path, data)
    if ext in (".doc", ".dot"):
        return _story(_paragraphs(_doc(path))), [PLAIN]
    if ext in (".ppt", ".pps"):
        return _story(_ppt(path)), [PLAIN]
    return _story(_paragraphs(_decoded(data))), []


def _undrawn(said):
    """What the reader could not draw, in the user's words. (A face put in place of another is not told: it is seen.)"""
    out = []
    if any("chart (" in s and "data table" in s for s in said):
        out.append("!" + say("A chart of a kind not drawn here (such as a 3-D surface); its numbers are shown as a table"))
    if any("] unsupported element" in s or "] skipped" in s for s in said):
        out.append("!" + say("Something in this file was not drawn (such as a picture or shape in a rare format); check the original"))
    return out


def _drawing(path, data):
    """A Visio or Draw file's pages, drawn by our own readers."""
    import drawing_odf
    import drawing_visio
    if data[:8] == OLE:
        raise Refuse(say("{0} is locked with a password; open it in its own program, save it without the password and try again", path.name))
    try:
        made, lost = (drawing_odf if path.suffix.lower() in drawing_odf.KINDS else drawing_visio).read(path)
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise Refuse(say("Could not read {0}: the file is damaged or is not a drawing", path.name)) from e
    if made is None:
        raise Refuse(say("There are no pages in {0}", path.name))
    return made, [("!" + say("Not drawn from this file: ")) + comma().join(sorted(lost))] if lost else []


def _decoded(data):
    for name in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1256"):
        try:
            return data.decode(name)
        except UnicodeDecodeError:
            pass
    return data.decode("cp1256", "replace")


def _paragraphs(text):
    text = re.sub(r"[\x00-\x08\x0b\x0e-\x1f]", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(f"<p>{html.escape(p, quote=False) or '&#160;'}</p>" for p in re.sub(r"\n{3,}", "\n\n", text).split("\n"))


def _story(body, files=None):
    """Simple HTML set on A4 pages, each paragraph in its own direction; `files` holds the pictures it names."""
    import pymupdf

    import pdf_ai
    # MuPDF turns the alignment round inside dir="rtl": "left" there is the right edge
    def way(m):
        text = re.sub("<[^>]+>", "", m.group(3))
        rtl = len(pdf_ai.RTL_LETTER.findall(text)) > len(re.findall("[A-Za-z]", text))
        return f'<{m.group(1)}{m.group(2)} dir="{"rtl" if rtl else "ltr"}">{m.group(3)}</{m.group(1)}>'
    body = re.sub(r"<(p|h1|h2|h3|li|td)([^>]*)>(.*?)</\1>", way, body, flags=re.S)
    if len(pdf_ai.RTL_LETTER.findall(body)) > len(re.findall(r"[A-Za-z](?![^<]*>)", body)):
        body = pdf_ai.mirror_tables(body)
    css = (pdf_tools._font_css() + " body {font-size: 11pt; line-height: 1.45;} p, h1, h2, h3, li, td {text-align: left; margin: 0 0 4pt 0;}"
           " h1 {font-size: 17pt; font-weight: bold;} h2 {font-size: 14pt; font-weight: bold;} h3 {font-size: 12pt; font-weight: bold;}"
           " table {border-collapse: collapse; width: 100%; margin: 6pt 0;} td {border: 1px solid #999; padding: 3pt;}")
    archive = pdf_tools._fonts()
    if files is not None:
        archive.add(files)
    css += " img {max-width: 100%;} pre, code {font-family: monospace; font-size: 9.5pt;} blockquote {margin: 4pt 14pt; color: #444;} a {color: #1a4fa0;}"
    story = pymupdf.Story(html=f"<body>{body}</body>", user_css=css, archive=archive)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    box = pymupdf.paper_rect("a4")
    more = 1
    while more:
        dev = writer.begin_page(box)
        more, _ = story.place(box + (56, 56, -56, -56))
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc = pymupdf.open("pdf", buf.getvalue())
    return doc.tobytes(garbage=3, deflate=True)


# ---------- RTF ----------

SKIPPED = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer", "headerl", "headerr", "footerl", "footerr",
           "footnote", "themedata", "colorschememapping", "latentstyles", "datastore", "generator", "xmlnstbl", "listtable",
           "listoverridetable", "rsidtbl", "mmathPr", "fldinst", "bkmkstart", "bkmkend", "shpinst", "nonshppict", "pgdsctbl"}
RTF_TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|\r|\n|([^\\{}\r\n]+)")


def _rtf(data):
    """An RTF file's paragraphs with their bold, italic, underline, size, alignment and tables, as simple HTML."""
    text = data.decode("latin-1")
    page = int(m[1]) if (m := re.search(r"\\ansicpg(\d+)", text)) else 1252
    try:
        "".encode(f"cp{page}")
    except LookupError:
        page = 1252
    out, par, row, cell = [], [], [], []
    state = {"b": False, "i": False, "u": False, "fs": 24, "skip": False, "uc": 1}
    align, stack, pending, in_table, bytes_ = "", [], 0, False, bytearray()

    def flush_bytes():
        if bytes_:
            put(bytes_.decode(f"cp{page}", "replace"))
            bytes_.clear()

    def put(piece):
        if state["skip"] or not piece:
            return
        piece = html.escape(piece, quote=False)
        if state["b"]:
            piece = f"<b>{piece}</b>"
        if state["i"]:
            piece = f"<i>{piece}</i>"
        if state["u"]:
            piece = f"<u>{piece}</u>"
        size = state["fs"] / 2
        par.append(piece if abs(size - 12) < 0.6 else f'<span style="font-size:{size:g}pt">{piece}</span>')

    def end_par():
        nonlocal par
        flush_bytes()
        said = "".join(par)
        par = []
        if in_table:
            cell.append(said)
            return
        style = f' style="text-align:{align}"' if align else ""
        big = re.fullmatch(r'<span style="font-size:(\d+(?:\.\d+)?)pt">(?:<b>)?[^<]*(?:</b>)?</span>', said)
        if big and float(big[1]) >= 16:
            out.append(f"<h2{style}>{re.sub('<[^>]+>', '', said)}</h2>")
        else:
            out.append(f"<p{style}>{said or '&#160;'}</p>")

    for m in RTF_TOKEN.finditer(text):
        word, arg, hexed, symbol, brace, plain = m.groups()
        if hexed:
            if pending:
                pending -= 1
            elif not state["skip"]:
                bytes_.append(int(hexed, 16))
            continue
        flush_bytes()
        if brace == "{":
            stack.append(dict(state))
        elif brace == "}":
            if stack:
                state.update(stack.pop())
        elif symbol:
            if symbol == "*":
                state["skip"] = True
            elif symbol in "{}\\":
                put(symbol)
            elif symbol == "~":
                put("\u00a0")
            elif symbol in "\r\n":
                end_par()
        elif word:
            n = int(arg) if arg else None
            if word in SKIPPED:
                state["skip"] = True
            elif word in ("par", "sect", "page"):
                end_par()
            elif word == "line":
                put("\n")
            elif word == "tab":
                put(" ")
            elif word in ("b", "i"):
                state[word] = n != 0
            elif word in ("ul", "ulnone"):
                state["u"] = word == "ul" and n != 0
            elif word == "plain":
                state.update(b=False, i=False, u=False, fs=24)
            elif word == "fs" and n:
                state["fs"] = n
            elif word == "uc" and n is not None:
                state["uc"] = n
            elif word == "u" and n is not None:
                put(chr(n + 65536 if n < 0 else n))
                pending = state["uc"]
            elif word in ("ql", "qr", "qc", "qj"):
                align = {"ql": "", "qr": "right", "qc": "center", "qj": ""}[word]
            elif word == "pard":
                align, in_table = "", False
            elif word == "intbl":
                in_table = True
            elif word == "cell":
                in_table = True
                end_par()
                row.append("<br/>".join(c for c in cell if c))
                cell.clear()
            elif word == "row":
                if row:
                    cells = "".join(f"<td>{c or '&#160;'}</td>" for c in row)
                    if out and out[-1].endswith("</table>"):
                        out[-1] = out[-1][:-8] + f"<tr>{cells}</tr></table>"
                    else:
                        out.append(f"<table><tr>{cells}</tr></table>")
                row.clear()
                in_table = False
            elif word in ("emdash", "endash", "bullet", "lquote", "rquote", "ldblquote", "rdblquote"):
                put({"emdash": "—", "endash": "–", "bullet": "•", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”"}[word])
        elif plain:
            if pending:
                plain, pending = plain[pending:], max(0, pending - len(plain))
            put(plain)
    if par or bytes_:
        end_par()
    return "".join(out).replace("\n", "<br/>") or "<p>&#160;</p>"


# ---------- the kinds of before 2007 ----------

def _xls(path):
    import openpyxl
    import xlrd
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter
    try:
        old = xlrd.open_workbook(str(path), formatting_info=True)
    except xlrd.XLRDError as e:
        raise Refuse(say("Could not read {0}: {1}", path.name, e)) from e
    new = openpyxl.Workbook()
    new.remove(new.active)
    thin = Side(style="thin")
    for sheet in old.sheets():
        if sheet.visibility:
            continue
        ws = new.create_sheet(sheet.name[:31])
        ws.sheet_view.rightToLeft = bool(getattr(sheet, "cols_right_to_left", 0))
        for r in range(sheet.nrows):
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                xf = old.xf_list[cell.xf_index]
                value = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value = xlrd.xldate.xldate_as_datetime(value, old.datemode)
                    except (ValueError, OverflowError):
                        pass
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = bool(value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    value = xlrd.error_text_from_code.get(value, "#ERR")
                line = xf.border
                border = Border(*(thin if w else Side() for w in (line.left_line_style, line.right_line_style, line.top_line_style, line.bottom_line_style)))
                if value in ("", None) and border == Border():
                    continue
                to = ws.cell(r + 1, c + 1, value if value != "" else None)
                f = old.font_list[xf.font_index]
                to.font = Font(name=f.name, size=f.height / 20, bold=bool(f.bold), italic=bool(f.italic))
                fmt = old.format_map.get(xf.format_key)
                if fmt and value not in ("", None):
                    to.number_format = fmt.format_str
                to.border = border
                across = {1: "left", 2: "center", 3: "right", 5: "justify"}.get(xf.alignment.hor_align)
                to.alignment = Alignment(horizontal=across, vertical={0: "top", 1: "center"}.get(xf.alignment.vert_align), wrap_text=bool(xf.alignment.text_wrapped))
        for r0, r1, c0, c1 in sheet.merged_cells:
            if r1 - r0 > 1 or c1 - c0 > 1:
                ws.merge_cells(start_row=r0 + 1, end_row=r1, start_column=c0 + 1, end_column=c1)
        for c, info in sheet.colinfo_map.items():
            ws.column_dimensions[get_column_letter(c + 1)].width = info.width / 256
    out = io.BytesIO()
    new.save(out)
    return out.getvalue()


def _csv(data, ext):
    import csv

    import openpyxl
    from openpyxl.utils import get_column_letter
    text = _decoded(data)
    try:
        way = csv.Sniffer().sniff(text[:5000], ",;\t|")
    except csv.Error:
        way = csv.excel_tab if ext == ".tsv" else csv.excel
    wb = openpyxl.Workbook()
    ws, wide = wb.active, {}
    for row in csv.reader(io.StringIO(text), way):
        ws.append([_number(v) for v in row])
        for i, v in enumerate(row):
            wide[i] = max(wide.get(i, 0), min(60, len(v)))
    for i, w in wide.items():
        ws.column_dimensions[get_column_letter(i + 1)].width = w + 2
    ws.sheet_view.rightToLeft = len(re.findall("[؀-ۿ]", text)) > len(re.findall("[A-Za-z]", text))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _number(v):
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?", v.strip()):
        return float(v) if "." in v else int(v)
    return v


def _doc(path):
    """The text of a Word 97-2003 file, from its piece table ([MS-DOC] 2.4.1)."""
    import struct

    import olefile
    if not olefile.isOleFile(str(path)):
        return _decoded(path.read_bytes())
    with olefile.OleFileIO(str(path)) as ole:
        main = ole.openstream("WordDocument").read()
        flags = struct.unpack_from("<H", main, 10)[0]
        if flags & 0x0100:
            raise Refuse(say("{0} is locked with a password", path.name))
        table = ole.openstream("1Table" if flags & 0x0200 else "0Table").read()
    at, size = struct.unpack_from("<II", main, 0x01A2)
    count = struct.unpack_from("<I", main, 0x004C)[0]   # letters of the body, before footnotes and headers
    clx, i = table[at:at + size], 0
    while i < len(clx) and clx[i] == 1:
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 2:
        raise Refuse(say("Could not read {0}", path.name))
    long = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5:i + 5 + long]
    n = (long - 4) // 12
    places = struct.unpack_from(f"<{n + 1}I", plc, 0)
    out = []
    for k in range(n):
        where = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        letters = places[k + 1] - places[k]
        if where & 0x40000000:
            start = (where & 0x3FFFFFFF) // 2
            out.append(main[start:start + letters].decode("cp1252", "replace"))
        else:
            out.append(main[where:where + 2 * letters].decode("utf-16-le", "replace"))
    text = "".join(out)[:count]
    text = re.sub(r"\x13[^\x14\x15]*\x14|\x13[^\x14\x15]*\x15|\x15", "", text)   # field codes, their results kept
    return text.replace("\x07\x07", "\r").replace("\x07", "\t").replace("\x0b", "\r").replace("\x0c", "\r")


def _ppt(path):
    """The text of a PowerPoint 97-2003 file, slide by slide ([MS-PPT]: text atoms in the records)."""
    import struct

    import olefile
    with olefile.OleFileIO(str(path)) as ole:
        data = ole.openstream("PowerPoint Document").read()
    slides, stack = [], [(0, len(data))]
    out = []

    def walk(at, end):
        while at + 8 <= end:
            head, kind, size = struct.unpack_from("<HHI", data, at)
            body = at + 8
            if kind in (1006, 1016):   # a slide; its notes and the master are left out
                slides.append([])
            if head & 15 == 15 and kind != 1016:
                walk(body, min(end, body + size))
            elif kind == 4000:
                out.append(data[body:body + size].decode("utf-16-le", "replace"))
            elif kind == 4008:
                out.append(data[body:body + size].decode("cp1252", "replace"))
            at = body + size
    walk(*stack[0])
    return "".join(_paragraphs(t.replace("\x0b", "\n")) for t in out if t.strip() and not t.startswith("Click to edit"))


# ---------- OpenDocument ----------

NS = {"t": "urn:oasis:names:tc:opendocument:xmlns:text:1.0", "tb": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
      "o": "urn:oasis:names:tc:opendocument:xmlns:office:1.0", "d": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"}


def _content(path):
    try:
        with zipfile.ZipFile(path) as z:
            return ET.fromstring(z.read("content.xml")).find(".//o:body", NS)
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise Refuse(say("Could not read {0}", path.name)) from e


def _said(node):
    out = [html.escape(node.text or "", quote=False)]
    for c in node:
        tag = c.tag.split("}")[1]
        if tag == "s":
            out.append(" " * int(c.get(f"{{{NS['t']}}}c", "1")))
        elif tag == "tab":
            out.append(" ")
        elif tag == "line-break":
            out.append("<br/>")
        elif tag not in ("note", "annotation"):
            out.append(_said(c))
        out.append(html.escape(c.tail or "", quote=False))
    return "".join(out)


def _odf(path):
    def walk(node):
        out = []
        for c in node:
            tag = c.tag.split("}")[1]
            if tag == "h":
                level = min(3, int(c.get(f"{{{NS['t']}}}outline-level", "1") or 1))
                out.append(f"<h{level}>{_said(c)}</h{level}>")
            elif tag == "p":
                out.append(f"<p>{_said(c) or '&#160;'}</p>")
            elif tag == "list":
                out.append("<ul>" + "".join(f"<li>{re.sub('</?p[^>]*>', '', walk(i))}</li>" for i in c) + "</ul>")
            elif tag == "table":
                rows = "".join("<tr>" + "".join(f"<td>{re.sub('</?p[^>]*>', '', walk(cell))}</td>" for cell in row.findall("tb:table-cell", NS)) + "</tr>"
                               for row in c.iter(f"{{{NS['tb']}}}table-row"))
                out.append(f"<table>{rows}</table>")
            elif tag not in ("sequence-decls", "tracked-changes", "forms", "notes"):
                out.append(walk(c))
        return "".join(out)
    return walk(_content(path))


def _ods(path):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    o, tb = f"{{{NS['o']}}}", f"{{{NS['tb']}}}"
    for table in _content(path).iter(tb + "table"):
        ws, r = wb.create_sheet((table.get(tb + "name") or "Sheet")[:31]), 1
        for row in table.iter(tb + "table-row"):
            again, c, any_ = int(row.get(tb + "number-rows-repeated", "1")), 1, False
            for cell in row:
                n = int(cell.get(tb + "number-columns-repeated", "1"))
                text = "\n".join("".join(p.itertext()) for p in cell.findall("t:p", NS))
                if text:
                    any_ = True
                    value = cell.get(o + "value") if cell.get(o + "value-type") == "float" else None
                    for k in range(min(n, 50)):
                        ws.cell(r, c + k, float(value) if value and re.fullmatch(r"-?\d+(\.\d+)?", text) else text)
                c += n
            r += again if not any_ or again < 1000 else 1
            if r > 100_000:
                break
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def main():
    opt, files = pdf_tools.parse(sys.argv[1:])
    if len(files) != 1 or not Path(files[0]).is_file():
        sys.exit(say("Choose one document"))
    src = Path(files[0])
    if src.suffix.lower() not in KINDS:
        sys.exit(say("Documental does not open this type: {0}", src.suffix))
    stage(say("Converting the document to PDF"))
    try:
        data, notes = pdf_of(src, "pdfa" in opt)
    except Refuse as e:
        sys.exit(str(e))
    dst = pdf_tools.out_path(src, "converted")
    dst.write_bytes(data)
    for said in dict.fromkeys(notes):
        if said in (PLAIN, RICH) or said.startswith("!"):
            warn(said.lstrip("!"))
    print(f"-> {dst}", flush=True)
