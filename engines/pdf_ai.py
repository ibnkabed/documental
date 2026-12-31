"""Translate or summarize any PDF with the local models inside Documental (no cloud
model, no network). Translation is Hy-MT3 7B, the summary Gemma 4 E4B (llm.py). Pages with text give
their text; scanned pages and pages whose letters have no names are read by Windows' reader.

Summary: the user says how many pages it should be (--pages=N) and, if he wants, which pages of the
file (--range=1-40). A file that fits one reading is summarized at once; a longer one is cut into parts,
each condensed into notes with their page numbers, and the summary written from the notes.
Translation (--to=ar|en|fr|...): paragraph by paragraph, tables kept as tables, with the paragraph
before as context and the names chosen before kept; a paragraph that lost a number is done again.

Output beside the file: "<name> - summary.pdf" or "<name> - translated (<lang>).pdf", written with
PyMuPDF's Story (Arabic shaped by HarfBuzz, right to left).

Usage: pdf_ai summarize|translate [--pages=N] [--range=..] [--to=ar] [--lang=ar] <file.pdf>
"""
import html as htmllib
import io
import json
import re
import sys
import tempfile
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import llm  # noqa: E402
import pdf_shrink  # noqa: E402
import pdf_tools  # noqa: E402
from pdf_tools import Refuse, stage, warn  # noqa: E402
from words import arabic, comma, say  # noqa: E402

ONE_READING = 9_000       # tokens of the file that one summary call reads whole
PART = 6_000              # tokens of one part when the file is larger
WORDS_A_PAGE = 420        # of a summary page in Arial 11
MAX_SUMMARY_PAGES = 25
CHUNK = 900               # letters translated in one request, about

LANGS = {"ar": "Arabic", "en": "English", "fr": "French", "es": "Spanish", "de": "German",
         "tr": "Turkish", "ur": "Urdu", "fa": "Persian", "id": "Indonesian", "it": "Italian",
         "ru": "Russian", "zh": "Simplified Chinese", "hi": "Hindi"}
RTL = {"ar", "ur", "fa"}


# ---------- reading the file ----------

class Page:
    """A page's own order: [("h2"|"h3"|"p"|"li", text) or ("table", [[cell, ...], ...])]."""

    def __init__(self, number, items):
        self.number, self.items = number, items

    @property
    def text(self):
        out = []
        for kind, value in self.items:
            out.append("\n".join(" | ".join(r) for r in value) if kind == "table" else value)
        return "\n".join(out)


def readable(text):
    """Text that is words, not the private-use or replacement codes of a font without a map."""
    letters = [c for c in text if not c.isspace()]
    if len(letters) < 40:
        return False
    bad = sum(1 for c in letters if c == "�" or "" <= c <= "" or unicodedata.category(c) == "Cc")
    return bad < len(letters) * 0.1


RTL_LETTER = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")


class Row:
    """One printed line: its text in reading order, its box (from the top left), size and weight."""
    __slots__ = ("text", "x0", "y0", "x1", "y1", "size", "bold", "most")

    def __init__(self, text, box, size, bold):
        self.text, (self.x0, self.y0, self.x1, self.y1), self.size, self.bold = text, box, size, bold


def _printed(page):
    """A left-to-right page's lines as PyMuPDF reads them."""
    out = []
    for block in page.get_text("dict", sort=True)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"])
            if text.strip() and abs(line["dir"][1]) < 0.01:
                big = max(line["spans"], key=lambda s: len(s["text"].strip()))
                out.append(Row(unicodedata.normalize("NFKC", text).strip(), line["bbox"], big["size"],
                               bool(big["flags"] & 16) or "Bold" in big["font"]))
    # pieces of one printed line come apart at wide gaps: put together again, a table's cells apart
    out.sort(key=lambda r: (round(r.y1 / 3), r.x0))
    joined = []
    for r in out:
        last = joined[-1] if joined else None
        if last and abs(last.y1 - r.y1) < 0.4 * r.size and 0 <= r.x0 - last.x1 < 1.2 * r.size:
            last.text, last.x1 = last.text + " " + r.text, r.x1
        else:
            joined.append(r)
    return joined


def _rtl_rows(doc, which):
    """{page index: [Row]} of right-to-left pages, read by the editor's own reader: PyMuPDF gives such a
    line as it is drawn, its words turned round (measured on 10 pages of an Arabic novel:
    three words in their order 0.5% -> 97%)."""
    rtl = [i for i in which if len(RTL_LETTER.findall(doc[i].get_text())) >= 20]
    found = {}
    if not rtl:
        return found
    import documental
    with tempfile.TemporaryDirectory(prefix="docai") as tmp:   # the pages alone, without a password
        part = pymupdf.open()
        for i in rtl:
            part.insert_pdf(doc, from_page=i, to_page=i, annots=False)
        part.save(str(Path(tmp) / "in.pdf"))
        steps = [{"tool": "doc_open", "args": {"path": str(Path(tmp) / "in.pdf")}}]
        steps += [{"tool": "text_lines", "args": {"doc": 1, "page": n + 1}} for n in range(len(rtl))]
        report = json.loads(documental.craft(json.dumps(steps), tmp))["steps"]
        for n, i in enumerate(rtl):
            step = report[n + 1]
            if step["status"] != "ok":
                continue
            # each piece with its own spaces: they say where a word ends when the pieces are put together
            rows = [Row(unicodedata.normalize("NFKC", r["text"]), r["rect"], r["size"], "bold" in r.get("font", "").lower())
                    for r in step["result"][0]["lines"] if r["text"].strip()]
            found[i] = whole_lines(rows)
    return found


def whole_lines(rows):
    """The pieces of one printed right-to-left line put together, from the right: the editor's reader gives
    a line in a piece for each change of direction or typeface (a number, a Latin word, a bold word), and a
    piece alone was taken for a paragraph of its own, or, at a page's edge, for a page number and left out
    (a number lost from a real paper). Pieces a wide gap apart stay apart: a table's cells."""
    lines = []
    for r in sorted(rows, key=lambda r: ((r.y0 + r.y1) / 2, -r.x1)):
        mid = (r.y0 + r.y1) / 2
        for line in reversed(lines[-6:]):
            if abs((line[0].y0 + line[0].y1) / 2 - mid) < 0.4 * max(r.size, line[0].size):
                line.append(r)
                break
        else:
            lines.append([r])
    out = []
    for line in lines:
        line.sort(key=lambda r: -r.x1)
        cur = None
        for r in line:
            gap = cur.x0 - r.x1 if cur else 0
            if cur is None or gap >= 1.2 * r.size or gap < -0.5 * r.size:
                cur = Row(r.text, (r.x0, r.y0, r.x1, r.y1), r.size, r.bold)
                cur.most = len(r.text.strip())
                out.append(cur)
                continue
            seam = "" if cur.text[-1:].isspace() or r.text[:1].isspace() or gap < 0.2 * r.size else " "
            cur.text += seam + r.text
            cur.x0, cur.y0, cur.y1 = min(cur.x0, r.x0), min(cur.y0, r.y0), max(cur.y1, r.y1)
            if len(r.text.strip()) > cur.most:   # the line is as bold and as large as most of it
                cur.most, cur.size, cur.bold = len(r.text.strip()), r.size, r.bold
    for r in out:
        r.text = re.sub(r"\s+", " ", r.text).strip()
    out.sort(key=lambda r: (r.y0, -r.x1))
    return [r for r in out if r.text]


def _scanned(page):
    """A page with no usable text, read by Windows' reader."""
    import cv2
    import numpy as np
    import scan_to_text as st
    pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB)
    img = cv2.cvtColor(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3]
                       .reshape(pix.height, pix.width, 3), cv2.COLOR_RGB2BGR)
    with tempfile.TemporaryDirectory(prefix="docai") as tmp:
        words = st.reading(img, Path(tmp) / "p.png")
    k, out = 72 / 200, []
    for group in st.boxes(words):
        text, _rtl = st.reading_order(group)
        x0, y0 = min(w["x"] for w in group), min(w["y"] for w in group)
        x1, y1 = max(w["x"] + w["w"] for w in group), max(w["y"] + w["h"] for w in group)
        if text.strip():
            out.append(Row(text.strip(), (x0 * k, y0 * k, x1 * k, y1 * k), (y1 - y0) * k * 0.8, False))
    out.sort(key=lambda r: (r.y0, r.x0))
    return out


END = re.compile(r"[.!?؟:;؛…»\"”)]$")
BULLET = re.compile(r"^\s*(?:[•●▪◦‣·\-–*]|\(?[0-9٠-٩]{1,2}[.)\-]|\(?[a-zA-Zأ-ي][.)])\s+")


def paragraphs(rows, rtl):
    """Printed lines put together into the paragraphs, headings and list items they are."""
    if not rows:
        return []
    sizes = sorted(r.size for r in rows for _ in range(max(1, len(r.text) // 10)))
    body = sizes[len(sizes) // 2]
    left, right = min(r.x0 for r in rows), max(r.x1 for r in rows)
    out, last, cur = [], None, None
    for r in rows:
        head = r.size > 1.18 * body or (r.bold and len(r.text) < 80 and not END.search(r.text.rstrip(":")))
        kind = ("h2" if r.size > 1.4 * body else "h3") if head else "li" if BULLET.match(r.text) else "p"
        new = True
        if last is not None and cur is not None and kind not in ("li",):
            gap = r.y0 - last.y1
            short = (last.x0 - left if rtl else right - last.x1) > 0.18 * (right - left)
            start = (right - r.x1 if rtl else r.x0 - left) > 1.2 * r.size and abs((right - last.x1 if rtl else last.x0 - left)) < 0.6 * r.size
            same = (kind == cur[0] or (cur[0] == "li" and kind == "p")) and abs(r.size - last.size) < 0.12 * body
            new = not same or gap > 0.85 * r.size or r.y0 < last.y0 or start or (short and bool(END.search(last.text)))
        if new:
            cur = [kind, r.text]
            out.append(cur)
        else:
            cur[1] = cur[1][:-1] + r.text if re.search(r"[a-z]-$", cur[1]) else cur[1] + " " + r.text
        last = r
    return [(k, re.sub(r"\s+", " ", t).strip()) for k, t in out]


def _tables(page, rows, rtl):
    """[(box, [[cell text]])] of the page's ruled tables, their cells in reading order."""
    out = []
    try:
        found = page.find_tables(strategy="lines_strict").tables
    except Exception:   # noqa: BLE001 - a page whose drawings confuse it has no table
        return out
    turn = page.rotation_matrix
    for t in found:
        if t.row_count < 2 or t.col_count < 2:
            continue
        grid = []
        for row in t.rows:
            cells = []
            for c in row.cells:
                if c is None:
                    continue
                box = pymupdf.Rect(c) * turn
                inside = [r for r in rows if box.x0 - 2 <= (r.x0 + r.x1) / 2 <= box.x1 + 2 and box.y0 - 1 <= (r.y0 + r.y1) / 2 <= box.y1 + 1]
                cells.append(" ".join(r.text for r in inside))
            grid.append(cells[::-1] if rtl else cells)
        filled = sum(bool(c) for r in grid for c in r)
        if filled >= 0.4 * sum(len(r) for r in grid) and filled >= 3:
            out.append((pymupdf.Rect(t.bbox) * turn, grid))
    return out


def read(doc, which):
    pages, seen = [], {}
    rtl_rows = _rtl_rows(doc, which)
    every = {}
    for n, i in enumerate(which):
        if n % 20 == 0:
            stage(say("Reading page {0} of {1}", i + 1, doc.page_count))
        page = doc[i]
        rows = rtl_rows.get(i) or _printed(page)
        if not readable(" ".join(r.text for r in rows)) and (page.get_images() or page.get_drawings() or rows):
            read_ = _scanned(page)
            rows = read_ if len(read_) >= len(rows) or not rows else rows
        every[i] = rows
        for r in {_edge(r, page) for r in rows} - {None}:
            seen[r] = seen.get(r, 0) + 1
    for i in which:
        page, rows = doc[i], every[i]
        # running heads and page numbers at the edge of most pages are no part of the text
        rows = [r for r in rows if not ((e := _edge(r, page)) and (e == "#" or seen[e] >= max(3, 0.4 * len(which))))]
        if not rows:
            continue
        rtl = sum(len(RTL_LETTER.findall(r.text)) for r in rows) > sum(len(re.findall("[A-Za-z]", r.text)) for r in rows)
        items, rest = [], rows
        for box, grid in _tables(page, rows, rtl):
            inside = [r for r in rest if box.y0 - 2 <= (r.y0 + r.y1) / 2 <= box.y1 + 2 and box.x0 - 3 <= (r.x0 + r.x1) / 2 <= box.x1 + 3]
            above = [r for r in rest if r not in inside and (r.y0 + r.y1) / 2 < box.y0]
            items += paragraphs(above, rtl) + [("table", grid)]
            rest = [r for r in rest if r not in inside and r not in above]
        items += paragraphs(rest, rtl)
        pages.append(Page(i + 1, items))
    if not pages:
        raise Refuse(say("The chosen pages are empty"))
    return pages


def _edge(r, page):
    """What a line at the top or bottom edge says, numbers put out of it; None for the page's body."""
    h = page.rect.height
    if r.y1 > 0.075 * h and r.y0 < 0.925 * h:
        return None
    said = re.sub(r"[\W_\d]+", " ", r.text).strip()
    return said or "#"


# ---------- summary ----------

FORMAT = ("Write it in simple lines only: a heading starts with '## ', a point starts with '- ', every other line is a "
          "paragraph. No bold marks, no table, no code fence, no remark before or after it.")


def _html_of(text):
    """The model's plain lines -> the page's HTML."""
    out, points = [], []

    def close():
        if points:
            out.append("<ul>" + "".join(f"<li>{p}</li>" for p in points) + "</ul>")
            points.clear()
    for line in text.splitlines():
        line = line.strip()
        if not line or re.fullmatch(r"[-*_=]{3,}", line):
            continue
        said = htmllib.escape(re.sub(r"\*\*(.+?)\*\*", r"\1", line), quote=False)
        if m := re.match(r"#{1,4}\s*(.+)", said):
            close()
            out.append(f"<h2>{m.group(1)}</h2>")
        elif m := re.match(r"(?:[-*•]|\d+[.)])\s+(.+)", said):
            points.append(m.group(1))
        else:
            close()
            out.append(f"<p>{said}</p>")
    close()
    return "".join(out)


def _parts(pages, limit, count):
    """The file as texts of at most `limit` tokens, cut between paragraphs: [(first page, last page, text)]."""
    out, cur, size, first = [], [], 0, None
    for p in pages:
        for k, (kind, value) in enumerate(p.items):
            text = "\n".join(" | ".join(r) for r in value) if kind == "table" else value
            for piece in re.findall(r"(?s).{1,3500}(?:\s|$)", text) or [text]:
                n = count(piece)
                if cur and size + n > limit:
                    out.append((first, p.number, "\n".join(cur)))
                    cur, size, first = [], 0, None
                if k == 0 or not cur:
                    cur.append(f"[page {p.number}]")
                first = first or p.number
                cur.append(piece)
                size += n + 6
    if cur:
        out.append((first, pages[-1].number, "\n".join(cur)))
    return out


def _numbers_left_out(source, text):
    """Numbers a summary states that its source never does."""
    have = set(_numbers(source))
    return [n for n in dict.fromkeys(_numbers(re.sub(r"\((?:p|ص)\.?\s*[\d\s,،\-–]+\)", " ", text))) if n not in have]


def summarize(src, opt):
    doc = pdf_tools.open_pdf(src)
    which = pdf_tools.pages_of(opt.get("range", ""), doc.page_count)
    want = max(1, min(MAX_SUMMARY_PAGES, int(opt.get("pages", "1") or 1)))
    lang = opt.get("lang", "ar")
    language = LANGS.get(lang, "the language of the document") if lang != "same" else "the language of the document"
    pages = read(doc, which)
    whole = "\n".join(p.text for p in pages)
    if len(re.findall(r"\w", whole)) < 40:
        raise Refuse(say("There is not enough text in the chosen pages to summarize"))
    words = want * WORDS_A_PAGE
    words = min(words, max(60, len(whole.split()) // 2))   # a summary is shorter than its file
    rule = (f"Write a summary of about {words} words in {language}. Start with one short paragraph saying what the document "
            "is and its purpose; then the main points in order under short headings; keep every number, date, name, amount, "
            "result and decision that matters exactly as written; end each point with its page number in brackets, like "
            f"{'(ص 12)' if lang in RTL else '(p. 12)'}, taken from the [page N] marks. Write only what the document says. " + FORMAT)
    stage(say("Loading the local model"))
    with llm.Model("write") as model:
        parts = _parts(pages, PART, model.count)
        total = sum(model.count(t) for _a, _b, t in parts)
        if total <= ONE_READING:
            stage(say("Summarizing the file"))
            body = model.write(f"This is a document.\n\n{chr(10).join(t for _a, _b, t in parts)}\n\n---\n{rule}", _room(words))
        else:
            notes = []
            for k, (first, last, text) in enumerate(parts):
                stage(say("Summarizing part {0} of {1}", k + 1, len(parts)))
                n = int(max(120, min(700, words * 2.5 * model.count(text) / total)))
                notes.append(model.write(
                    f"This is part {k + 1} of {len(parts)} of a long document.\n\n{text}\n\n---\nCondense this part into notes "
                    f"of about {n} words in {language}, in order, keeping every number, date, name, amount, result and decision "
                    "that matters exactly as written. One point a line, each ending with its page like (p. 12), from the "
                    "[page N] marks. Write the notes alone.", _room(n)))
            notes = _condensed(model, notes, language)
            stage(say("Writing the summary"))
            body = model.write("These are notes taken, part by part, from a long document.\n\n" + "\n".join(notes) + f"\n\n---\n{rule}", _room(words))
    if lang in RTL:
        body = re.sub(r"\((?:pp?|page)\.?\s*(?=\d)", "(ص ", body)
    strange = _numbers_left_out(whole, body)
    if strange:
        warn(say("Numbers in the summary that were not found in the original; check them: {0}", comma().join(strange[:8])))
    title = {"ar": arabic("Summary")}.get(lang, "Summary")
    dst = pdf_tools.out_path(src, "summary")
    write_pdf(dst, f"{title}: {Path(src).stem}", [(None, _html_of(body))], lang if lang in LANGS else _language_of(body))
    return dst


def _language_of(text):
    return "ar" if len(RTL_LETTER.findall(text)) > len(re.findall("[A-Za-z]", text)) else "en"


def _condensed(model, notes, language):
    """Notes too long for the last reading are condensed again, a group at a time."""
    for turn in range(6):
        if sum(model.count(n) for n in notes) <= ONE_READING:
            break
        groups, cur, size = [], [], 0
        for n in notes:
            k = model.count(n)
            if cur and size + k > PART:
                groups.append(cur)
                cur, size = [], 0
            cur.append(n)
            size += k
        groups.append(cur)
        notes = []
        for g, group in enumerate(groups):
            stage(say("Condensing the notes {0} ({1} of {2})", turn + 1, g + 1, len(groups)))
            text = "\n".join(group)
            notes.append(model.write(f"{text}\n\n---\nCondense these notes, taken from consecutive parts of one document, into about "
                                     f"{max(150, len(text.split()) // 2)} words in {language}, keeping every important number, date, "
                                     "name and decision and every page reference. One point a line. Write the notes alone.", _room(len(text.split()) // 2)))
    return notes


def _room(words):
    return int(min(6000, words * 3 + 300))


# ---------- translation ----------

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")


def _numbers(text):
    text = re.sub(r"(?<=\d)[,٬](?=\d{3})", "", text.translate(DIGITS))
    return re.findall(r"\d+\.\d+|\d{2,}", text)


def lost_numbers(source, translation):
    """Numbers of two digits or more, or with a decimal, in the source and not in the translation."""
    have = set(_numbers(translation))
    return [n for n in dict.fromkeys(_numbers(source)) if n not in have]


def fit_to_stay(text):
    """What has nothing to translate: numbers, codes, addresses."""
    return not re.search(r"[^\W\d_]{2,}", re.sub(r"\S+@\S+|https?://\S+|www\.\S+", " ", text))


def _pieces(text):
    """A long paragraph cut between its sentences."""
    if len(text) <= 1.4 * CHUNK:
        return [text]
    out, cur = [], ""
    for sentence in re.findall(r".+?(?:[.!?؟؛;](?=\s|$)|$)\s*", text):
        if cur and len(cur) + len(sentence) > CHUNK:
            out.append(cur.strip())
            cur = ""
        cur += sentence
    return [*out, cur.strip()] if cur.strip() else out


class Translator:
    def __init__(self, model, lang):
        self.model, self.lang, self.language = model, lang, LANGS[lang]
        self.done = {}

    def request(self, text, context):
        if context:
            return (f"{context}\n\nReferring to the information above, translate the following text into {self.language}. Note that "
                    "you do not need to translate the information above, and should **only output the translated result without any "
                    f"additional explanation**:\n\n{text}")
        return (f"Translate the following text into {self.language}. Note that you should **only output the translated result without "
                f"any additional explanation**:\n\n{text}")

    def good(self, text, got, cut=False):
        if not got or cut or lost_numbers(text, got):
            return False
        target = self.lang in RTL
        letters = len(re.findall(r"[^\W\d_]", got)) or 1
        share = len(RTL_LETTER.findall(got)) / letters
        if len(text) > 25 and ((target and share < 0.35) or (self.lang not in RTL and share > 0.35)):
            return False   # it answered in the language it was given
        return 0.25 * len(text) <= len(got) + 12 and len(got) <= 4 * len(text) + 40

    def all(self, texts, tell=lambda _share: None):
        """Translate [(text, around)], several at once; `one` then gives each. A paragraph (around None) is read with
        the end of the one before it, a heading or a cell with what is around it, and asked again, up to three times, while its answer loses something."""
        jobs, before = {}, ""
        for text, around in texts:
            text = text.strip()
            for piece in [] if fit_to_stay(text) else _pieces(text):
                if piece not in self.done:
                    jobs.setdefault(piece, before if around is None else around)
                if around is None:
                    before = piece[-350:]
        best = {}
        left = sorted(jobs, key=len, reverse=True)   # the longest first, so none is left to end alone
        whole = sum(map(len, left)) or 1
        for turn in range(3):
            if not left:
                break
            order, said = list(left), whole - sum(map(len, left))
            got = self.model.write_many([self.request(p, "" if turn == 2 else jobs[p]) for p in order],
                                        [int(min(3500, self.model.count(p) * 3 + 80)) for p in order],
                                        temperature=0.7 if turn else 0.0, seed=1 + turn,
                                        done=lambda n, said=said, order=order: tell((said + sum(map(len, order[:n]))) / whole))
            left = []
            for piece, (answer, cut) in zip(order, got):
                rank = (self.good(piece, answer, cut), -len(lost_numbers(piece, answer)))
                if piece not in best or rank > best[piece][0]:
                    best[piece] = (rank, answer)
                if not rank[0]:
                    left.append(piece)
        self.done.update((p, re.sub(r"\s*\n\s*", " ", a).strip()) for p, (_r, a) in best.items())

    def one(self, text):
        text = text.strip()
        return text if fit_to_stay(text) else " ".join(self.done[p] for p in _pieces(text))


def translate(src, opt):
    doc = pdf_tools.open_pdf(src)
    which = pdf_tools.pages_of(opt.get("range", ""), doc.page_count)
    lang = opt.get("to", "ar")
    if lang not in LANGS:
        raise Refuse(say("Unknown language: ") + lang)
    pages = read(doc, which)
    _carried(pages)
    stage(say("Loading the local model"))
    sections = []
    with llm.Model("translate") as model:
        with_ = Translator(model, lang)
        texts = []
        for page in pages:
            for kind, value in page.items:
                if kind == "table":
                    # a word alone in its cell ("Period") is told by the cells around it
                    around = " | ".join(c for r in value for c in r if c)[:400]
                    texts += [(c, around if len(c) < 40 else "") for r in value for c in r if c]
                else:
                    mark = BULLET.match(value) if kind == "li" else None
                    texts.append((value[mark.end():] if mark else value, "" if kind in ("h2", "h3") else None))
        stage(say("Translating"))
        with_.all(texts, lambda share: stage(say("Translating ({0})", format(share, ".0%"))))
        for page in pages:
            out, points = [], []
            for kind, value in page.items:
                if kind != "li" and points:
                    out.append("<ul>" + "".join(points) + "</ul>")
                    points = []
                if kind == "table":
                    rows = [[htmllib.escape(with_.one(c), quote=False) if c else "" for c in r] for r in value]
                    out.append("<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>")
                    continue
                mark = BULLET.match(value) if kind == "li" else None
                said = htmllib.escape(with_.one(value[mark.end():] if mark else value), quote=False)
                if kind == "li":
                    number = mark.group(0).strip() if mark and re.search(r"\w", mark.group(0)) else ""
                    points.append(f"<li>{number} {said}</li>")
                else:
                    out.append(f"<{kind}>{said}</{kind}>")
            if points:
                out.append("<ul>" + "".join(points) + "</ul>")
            html = "".join(out)
            sections.append((page.number, html))
            if lost := lost_numbers(page.text, re.sub(r"<[^>]+>", " ", html)):
                warn(say("Page {0}: numbers in the original that did not appear in the translation: {1}", page.number, comma().join(lost[:6])))
    title = {"ar": arabic("Translation")}.get(lang, "Translation")
    dst = pdf_tools.out_path(src, f"translated ({lang})")
    label = {"ar": arabic("Page")}.get(lang, "Page")
    write_pdf(dst, f"{title}: {Path(src).stem}", [(f"{label} {n}", h) for n, h in sections], lang)
    return dst


def _carried(pages):
    """A paragraph a page's end cut in two is put together on the page it began."""
    for a, b in zip(pages, pages[1:]):
        if a.items and b.items and a.items[-1][0] == "p" and b.items[0][0] == "p" and b.number == a.number + 1 \
                and not END.search(a.items[-1][1]) and len(a.items[-1][1]) > 40:
            a.items[-1] = ("p", a.items[-1][1] + " " + b.items.pop(0)[1])


# ---------- writing the PDF ----------

ALLOWED = {"h1", "h2", "h3", "h4", "p", "ul", "ol", "li", "b", "strong", "i", "em", "br", "table", "thead",
           "tbody", "tr", "th", "td", "blockquote", "hr"}


class _Clean(HTMLParser):
    """Keeps only the tags a document needs and drops every attribute but colspan/rowspan."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0   # inside <script> or <style>: their text is dropped too

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ALLOWED:
            keep = "".join(f' {k}="{htmllib.escape(v or "")}"' for k, v in attrs if k in ("colspan", "rowspan"))
            self.out.append(f"<{tag}{keep}>")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        if tag in ALLOWED and tag != "br":
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(htmllib.escape(data, quote=False))


def clean_html(text):
    text = re.sub(r"^```(?:html)?\s*|\s*```$", "", text.strip())
    if "<" not in text:   # plain text: paragraphs by blank lines, points by lines
        return "".join(f"<p>{htmllib.escape(par).replace(chr(10), '<br/>')}</p>" for par in re.split(r"\n\s*\n", text))
    c = _Clean()
    c.feed(text)
    c.close()
    return "".join(c.out)


def mirror_tables(html):
    """MuPDF lays table cells left to right even inside dir="rtl", so an Arabic table's cells
    are put in reverse order in each row (measured)."""
    def row(m):
        whole = re.findall(r"(<t[dh][^>]*>.*?</t[dh]>)", m.group(1), re.S)
        return "<tr>" + "".join(reversed(whole)) + "</tr>" if whole else m.group(0)
    return re.sub(r"<tr>(.*?)</tr>", row, html, flags=re.S)


def write_pdf(dst, title, sections, lang):
    rtl = lang in RTL
    css = (pdf_tools._font_css() +
           " body {font-size: 11pt; line-height: 1.5;}"
           # MuPDF flips the alignment inside dir="rtl": "left" there lands on the right (measured)
           " h1, h2, h3, h4, p, li, td, th, blockquote {text-align: left;}"
           " h1 {font-size: 17pt; font-weight: bold; margin-bottom: 8pt;}"
           " h2 {font-size: 14pt; font-weight: bold; margin-top: 10pt;}"
           " h3 {font-size: 12pt; font-weight: bold;}"
           " .page {font-size: 9pt; color: #777; margin-top: 14pt; border-bottom: 1px solid #ccc;}"
           " table {border-collapse: collapse; margin: 6pt 0; width: 100%;} td, th {border: 1px solid #999; padding: 3pt;}"
           " th {background-color: #eee; font-weight: bold;}")
    body = [f"<h1>{htmllib.escape(title)}</h1>"]
    for label, part in sections:
        if label:
            body.append(f'<p class="page">{htmllib.escape(label)}</p>')
        body.append(mirror_tables(clean_html(part)) if rtl else clean_html(part))
    doc_html = f'<body dir="{"rtl" if rtl else "ltr"}">' + "".join(body) + "</body>"
    story = pymupdf.Story(html=doc_html, user_css=css, archive=pdf_tools._fonts())
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    box = pymupdf.paper_rect("a4")
    where = box + (56, 56, -56, -64)
    more = 1
    while more:
        dev = writer.begin_page(box)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    out = pymupdf.open("pdf", buf.getvalue())
    n = out.page_count
    for i, page in enumerate(out):
        page.insert_htmlbox(pymupdf.Rect(0, box.height - 44, box.width, box.height - 26),
                            f'<p style="text-align:center; font-size:9pt; color:#777; margin:0">{i + 1} / {n}</p>',
                            css=pdf_tools._font_css(), archive=pdf_tools._fonts())
    out.set_metadata({"title": title, "producer": "Documental", "creator": "Documental"})
    data = out.tobytes(garbage=3, deflate=True)
    Path(dst).write_bytes(pdf_shrink.shrink(data) or data)   # the letters used, not the whole fonts


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("summarize", "translate"):
        sys.exit(__doc__)
    opt, files = pdf_tools.parse(sys.argv[2:])
    if not files or not Path(files[0]).is_file():
        sys.exit(say("The file was not found"))
    made = []
    try:
        for f in files:
            if Path(f).suffix.lower() != ".pdf":
                raise Refuse(say("{0} is not a PDF", Path(f).name))
            made.append((summarize if sys.argv[1] == "summarize" else translate)(f, opt))
    except (Refuse, llm.Unavailable) as e:
        sys.exit(str(e))
    for m in made:
        print(f"-> {m}", flush=True)


if __name__ == "__main__":
    main()
