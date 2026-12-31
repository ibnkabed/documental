"""An edited Word, Excel or PowerPoint document saved in its own format.

The user edits the PDF a document is seen through. What he changed is found by comparing its lines with the
lines of that PDF as it was made; each changed word is then followed to the paragraph or cell it was drawn from,
and only that text is replaced in a copy of the document's own package: every other byte of every part stays.

A word that stands in several places of the document is told apart by trying: the change is made in one of them,
the document drawn again, and the place that moves is the right one. The finished document is drawn once more
and must show the changes where the user made them. What cannot be followed this way (an object moved, a new
picture, pages put in another order) is never guessed: the whole page is then exported as it stands, the user
told so and why.
"""
import datetime
import io
import json
import re
import tempfile
import time
import unicodedata
import zipfile
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape

import office
from pdf_tools import Refuse, out_path, stage
from words import comma, say

TRIES, SECONDS = 40, 60.0      # the most a word that stands in many places is tried for
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
STRICT = {"http://purl.oclc.org/ooxml/wordprocessingml/main": W, "http://purl.oclc.org/ooxml/drawingml/main": A,
          "http://purl.oclc.org/ooxml/spreadsheetml/main": S}
KIND = {".doc": ".docx", ".dot": ".docx", ".odt": ".docx", ".ott": ".docx", ".xls": ".xlsx", ".xlt": ".xlsx", ".ods": ".xlsx",
        ".ots": ".xlsx", ".ppt": ".pptx", ".pps": ".pptx", ".odp": ".pptx", ".otp": ".pptx"}


class NotFollowed(Exception):
    """A change that has no sure place in the document; its text is said to the user."""


def format_of(source):
    """The kind an edited document is saved as, or None when it has none of its own."""
    ext = Path(source).suffix.lower()
    return ext if ext in office.WORD | office.SHEET | office.SLIDES else KIND.get(ext)


# ---------- words ----------

def shown(text):
    """Text as typed: a PDF may give Arabic letters in the shapes they are drawn in."""
    text = re.sub(r"[ﭐ-﷿ﹰ-ﻼﬀ-ﬆ]+", lambda m: unicodedata.normalize("NFKC", m[0]), text or "")
    return re.sub(r"[​‎‏‪-‮⁦-⁩﻿]", "", text)


def key(word):
    word = unicodedata.normalize("NFKC", shown(word)).casefold()
    return "".join(c for c in word if unicodedata.category(c) != "Mn" and c != "ـ")


def bare(text):
    """The letters and figures of a text alone: a page may be read with its spaces lost or added and its marks on
    the other side of a word."""
    return "".join(c for c in key(text) if c.isalnum())


def digits(text):
    return shown(text).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬−", "0123456789.,-"))


def number(text):
    """(value, places after the point) of a number as a cell shows it, or None."""
    m = re.fullmatch(r"[^\d()\-.]*(\(?)\s*[^\d()\-.]*(-?)[^\d()\-.]*(\d[\d,]*(?:\.\d*)?|\.\d+)\s*(%?)[^\d()]*(\)?)[^\d()]*", digits(text).strip())
    if not m:
        return None
    figure = m[3].replace(",", "")
    places = len(figure.partition(".")[2]) + (2 if m[4] else 0)
    value = float(figure) / (100 if m[4] else 1)
    return (-value if m[2] or (m[1] and m[5]) else value), places


# ---------- the document's own text ----------

class Piece:
    """A stretch of a paragraph's text; `at` is where it stands in the part, None for what is not typed text."""
    def __init__(self, text, at=None, tag=None):
        self.text, self.at, self.tag = text, at, tag


class Para:
    def __init__(self, part, header=False):
        self.part, self.header = part, header
        self.pieces, self.twins, self.why = [], [], None

    @property
    def text(self):
        return "".join(p.text for p in self.pieces)

    def words(self):
        if not hasattr(self, "_words"):
            self._words = [(m[0], m.start(), m.end()) for m in re.finditer(r"\S+", self.text)]
        return self._words

    def replace(self, a, b, new):
        """[(piece, its new text)] that turn the text between a and b into `new`."""
        old = self.text[a:b]
        while old and new and old[0] == new[0]:
            old, new, a = old[1:], new[1:], a + 1
        while old and new and old[-1] == new[-1]:
            old, new, b = old[:-1], new[:-1], b - 1
        out, at, put = [], 0, False
        for i, p in enumerate(self.pieces):
            start, end = at, at + len(p.text)
            at = end
            lo, hi = max(a, start), min(b, end)
            here = not put and (lo < hi or (a == b and (start < a <= end or (a == start and (a == 0 or not self.pieces[i - 1].at) and p.at))))
            if lo < hi or here:
                if p.at is None:
                    raise NotFollowed(p.tag or say("text the program works out itself (a page number or a contents list)"))
                lo, hi = (lo, hi) if lo < hi else (a, a)
                out.append((p, lo - start, hi - start, new if here else ""))
                put = put or here
        if new and not put:
            raise NotFollowed(say("text in an empty paragraph"))
        return out


class Part:
    """One XML part: its paragraphs with the byte place of every text in it."""
    def __init__(self, name, data):
        self.name = name
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            data = re.sub(r'encoding="[^"]*"', 'encoding="UTF-8"', data.decode("utf-16"), count=1).encode()
        self.data = data
        self.cuts = []       # (from, to, bytes in its place)

    def cut(self, a, b, new):
        self.cuts.append((a, b, new))

    def written(self):
        out, last = [], 0
        for a, b, new in sorted(self.cuts, key=lambda c: c[:2]):
            if a < last:
                raise NotFollowed(say("two overlapping changes"))
            out += [self.data[last:a], new]
            last = b
        return b"".join(out) + self.data[last:]

    def walk(self, start, end):
        """Calls start(name, attributes, place of «<», place after «>») and end(name, place of «</», place after «>»)."""
        p = expat.ParserCreate(namespace_separator=" ")
        p.buffer_text = True

        def split(name):
            space, _, bare = name.rpartition(" ")
            return STRICT.get(space, space), bare

        def after(at):
            quote = 0
            for i in range(at, len(self.data)):
                c = self.data[i]
                if quote:
                    quote = 0 if c == quote else quote
                elif c in b"\"'":
                    quote = c
                elif c == 62:
                    return i + 1
            raise NotFollowed(say("an incomplete XML file"))

        said = []
        p.StartElementHandler = lambda n, attrs: (said.clear(), start(split(n), attrs, p.CurrentByteIndex, after(p.CurrentByteIndex)))
        p.EndElementHandler = lambda n: (end(split(n), "".join(said), p.CurrentByteIndex, after(p.CurrentByteIndex)), said.clear())
        p.CharacterDataHandler = said.append
        p.Parse(self.data, True)


def paragraphs(part, header=False):
    """The paragraphs of a Word or PowerPoint part, those of shapes and tables too."""
    out, open_, tags, texts, fields = [], [], [], [], []
    count = {"gone": 0, "back": 0, "simple": 0}

    def fixed():
        """Inside what a field computes: its result is not text of the document."""
        return count["simple"] or any(f["result"] and not re.match(r"\s*(HYPERLINK|FORMTEXT)\b", f["code"]) for f in fields)

    def start(name, attrs, at, after):
        tags.append(name)
        space, bare = name
        if space == MC and bare == "Fallback":
            count["back"] += 1
        if space not in (W, A):
            return
        if bare == "p":
            open_.append(Para(part, header))
            open_[-1].back = count["back"]
        elif bare in ("del", "moveFrom") and space == W:
            count["gone"] += 1
        elif bare in ("fldSimple", "fld"):
            count["simple"] += 1
        elif bare == "fldChar":
            kind = next((v for k, v in attrs.items() if k.endswith("fldCharType")), "")
            if kind == "begin":
                fields.append({"code": "", "result": False})
            elif fields and kind == "separate":
                fields[-1]["result"] = True
            elif fields and kind == "end":
                fields.pop()
        elif bare == "t":
            texts.append((at, after))
        elif open_ and not count["gone"] and (bare in ("br", "cr") or (bare == "tab" and tags[-2:-1] == [(W, "r")])):
            open_[-1].pieces.append(Piece("\t" if bare == "tab" else "\n", tag=say("a break between lines")))

    def end(name, said, at, after):
        tags.pop()
        space, bare = name
        if space == MC and bare == "Fallback":
            count["back"] -= 1
        if space not in (W, A):
            return
        if bare == "p" and open_:
            out.append(open_.pop())
        elif bare in ("del", "moveFrom") and space == W:
            count["gone"] -= 1
        elif bare in ("fldSimple", "fld"):
            count["simple"] -= 1
        elif bare == "instrText" and fields:
            fields[-1]["code"] += said
        elif bare == "t" and texts:
            begin, inside = texts.pop()
            if open_ and not count["gone"] and said:
                open_[-1].pieces.append(Piece(said, None if fixed() else (begin, inside, at)))

    part.walk(start, end)
    # An older program's copy of a shape says the same words: it is changed with the shape itself.
    real = [p for p in out if not p.back]
    for spare in (p for p in out if p.back):
        for p in real:
            if p.text == spare.text and p.text.strip():
                p.twins.append(spare)
    return real


def change_text(part, para, a, b, new):
    """The text between a and b of a paragraph becomes `new`, in the run it stands in."""
    done = {}
    for p, lo, hi, said in para.replace(a, b, new):
        done.setdefault(id(p), [p, []])[1].append((lo, hi, said))
    para.edits = getattr(para, "edits", {})
    for ref, (p, cuts) in done.items():
        para.edits.setdefault(ref, [p, []])[1].extend(cuts)


def put_text(part, para):
    for p, cuts in getattr(para, "edits", {}).values():
        text = p.text
        for lo, hi, said in sorted(cuts, reverse=True):
            text = text[:lo] + said + text[hi:]
        begin, inside, at = p.at
        head = part.data[begin:inside]
        if text != text.strip() and b"xml:space" not in head and re.match(rb"<(\w+:)?t[\s>]", head) and not part.name.startswith("ppt/"):
            head = head[:-1] + b' xml:space="preserve">'
        part.cut(begin, at, head + escape(text).encode())


# ---------- the three kinds of package ----------

class Package:
    def __init__(self, data, ext):
        self.data, self.ext = data, ext
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        self.names = self.zip.namelist()
        self.parts, self.paras = {}, []
        self.read()

    def part(self, name):
        if name not in self.parts:
            self.parts[name] = Part(name, self.zip.read(name))
        return self.parts[name]

    def numbered(self, pattern):
        got = [(int(m[1] or 0), n) for n in self.names if (m := re.fullmatch(pattern, n))]
        return [n for _, n in sorted(got)]

    def places(self, want):
        """Where these letters stand one after another, from the start of a word to the end of one: a list of
        (paragraph, word number) for each place. They may run over paragraphs that follow each other."""
        if not hasattr(self, "_flow"):
            self._flow = [(b, p, k) for p in self.paras for k, w in enumerate(p.words()) if (b := bare(w[0]))]
            self._text, self._at = "", {}
            for i, (b, *_) in enumerate(self._flow):
                self._at[len(self._text)] = i
                self._text += b
            self._at[len(self._text)] = len(self._flow)
        out, i = [], self._text.find(want) if want else -1
        while i >= 0:
            if i in self._at and i + len(want) in self._at:
                out.append([(p, k) for _, p, k in self._flow[self._at[i]:self._at[i + len(want)]]])
            i = self._text.find(want, i + 1)
        return out

    def mixed(self, words):
        """The same for a line of two directions, whose words may be read in another order."""
        want, out = Counter(b for w in words if (b := bare(w))), []
        n = sum(want.values())
        self.places("")
        flow = [f[0] for f in getattr(self, "_flow", ())]
        for i in range(len(flow) - n + 1) if n > 1 else ():
            if flow[i] in want and Counter(flow[i:i + n]) == want:
                out.append([(p, k) for _, p, k in self._flow[i:i + n]])
        return out

    def change(self, para, a, b, new):
        change_text(para.part, para, a, b, new)
        for twin in para.twins:
            change_text(twin.part, twin, a, b, new)

    def finish(self):
        for para in self.paras:
            for p in (para, *para.twins):
                put_text(p.part, p)

    def fresh(self):
        """The same package before any change, to try one alone."""
        return type(self)(self.data, self.ext)

    def saved(self):
        """The package with its changes: a part that did not change keeps its bytes, its place and its date."""
        self.finish()
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.comment = self.zip.comment
            for info in self.zip.infolist():
                part = self.parts.get(info.filename)
                z.writestr(info, part.written() if part and part.cuts else self.zip.read(info), compress_type=info.compress_type)
        return out.getvalue()


class Text(Package):
    """Word and PowerPoint."""
    def read(self):
        if self.ext in office.WORD:
            body = [("word/document.xml", False)] + [(n, False) for n in self.numbered(r"word/(?:footnotes|endnotes)(\d*)\.xml")]
            body += [(n, True) for n in self.numbered(r"word/header(\d*)\.xml") + self.numbered(r"word/footer(\d*)\.xml")]
        else:
            body = [(n, False) for n in self.slides()]
        for name, header in body:
            if name in self.names:
                self.paras += paragraphs(self.part(name), header)

    def slides(self):
        """The slides in the order they are shown."""
        rels = dict(re.findall(r'Id="([^"]+)"[^>]*?Target="([^"]+)"', self.zip.read("ppt/_rels/presentation.xml.rels").decode()))
        rels |= {b: a for a, b in re.findall(r'Target="([^"]+)"[^>]*?Id="([^"]+)"', self.zip.read("ppt/_rels/presentation.xml.rels").decode())}
        ids = re.findall(r'<p:sldId\s[^>]*?r:id="([^"]+)"', self.zip.read("ppt/presentation.xml").decode())
        names = [("ppt/" + rels[i]) if not rels[i].startswith("/") else rels[i][1:] for i in ids if i in rels]
        return names or self.numbered(r"ppt/slides/slide(\d+)\.xml")


class Cell(Para):
    """A cell seen as a paragraph: its text when it holds text, else the value it shows."""
    def __init__(self, part, ref):
        super().__init__(part)
        self.ref, self.value, self.date, self.formula, self.shared = ref, None, False, False, None
        self.at = self.v = None
        self.new = None

    def text_matches(self, said):
        """Whether a cell holding a number or a date is what the page shows."""
        if self.value is None:
            return False
        if self.date:
            return self.day_of(said) is not None
        got = number(said)
        return got is not None and abs(got[0] - self.value) <= 0.5 * 10 ** -got[1] + 1e-9

    def day_of(self, said, new=None):
        """The cell's day as shown, read back from `new` written the same way; the parts are told by their values."""
        day = serial_day(self.value)
        if not day:
            return None
        old = [int(n) for n in re.findall(r"\d+", digits(said))]
        if len(old) != 3 or sorted(old) not in (sorted((day.year, day.month, day.day)), sorted((day.year % 100, day.month, day.day))):
            return None
        if new is None:
            return day
        now = [int(n) for n in re.findall(r"\d+", digits(new))]
        if len(now) != 3:
            return None
        left, got = [("year", day.year), ("month", day.month), ("day", day.day)], {}
        for a, b in zip(old, now):
            same = [f for f, v in left if v == a or (f == "year" and v % 100 == a)]
            if len(same) > 1 and a != b:
                return None                      # 05/05: which of the two was changed cannot be told
            got[same[0]] = b
            left = [f for f in left if f[0] != same[0]]
        if got["year"] < 100:
            got["year"] += day.year // 100 * 100
        try:
            return datetime.date(**got)
        except ValueError:
            return None


def serial_day(value):
    try:
        return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(value))
    except (OverflowError, ValueError):
        return None


class Sheet(Package):
    """Excel."""
    def read(self):
        from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
        rels = self.zip.read("xl/_rels/workbook.xml.rels").decode()
        where = {}
        for one in re.findall(r"<(?:\w+:)?Relationship\s[^>]*>", rels):
            a = dict(re.findall(r'(\w+)="([^"]*)"', one))
            where[a["Id"]] = a["Target"].lstrip("/") if a["Target"].startswith("/") else "xl/" + a["Target"]
        self.dated = b'date1904="1"' in (book := self.zip.read("xl/workbook.xml")) or b'date1904="true"' in book
        self.days, self.shared, self.formulas = [], [], False
        if "xl/styles.xml" in self.names:
            codes, inside = dict(BUILTIN_FORMATS), []

            def style(name, attrs, _at, _after):
                inside.append(name[1])
                if name[1] == "numFmt":
                    codes[int(attrs["numFmtId"])] = attrs.get("formatCode", "")
                elif name[1] == "xf" and "cellXfs" in inside:
                    self.days.append(bool(is_date_format(codes.get(int(attrs.get("numFmtId", 0)), "General"))))
            self.part("xl/styles.xml").walk(style, lambda *_: inside.pop())
        if "xl/sharedStrings.xml" in self.names:
            self.strings(self.part("xl/sharedStrings.xml"))
        for tag in re.findall(rb"<(?:\w+:)?sheet\s[^>]*>", book):
            if b'state="hidden"' in tag or b'state="veryHidden"' in tag:
                continue
            m = re.search(rb'\w+:id="([^"]+)"', tag)
            name = where.get(m[1].decode()) if m else None
            if name in self.names and "worksheet" in name:
                self.cells(self.part(name))

    def strings(self, part):
        """Every shared text: its pieces and its own XML."""
        state = {"si": None, "skip": 0, "t": None}

        def start(name, _attrs, at, after):
            if name[1] == "si":
                state["si"] = (after, [])
            elif name[1] == "rPh":
                state["skip"] += 1
            elif name[1] == "t":
                state["t"] = (at, after)

        def end(name, said, at, _after):
            if name[1] == "rPh":
                state["skip"] -= 1
            elif name[1] == "t" and state["si"] and not state["skip"] and said:
                state["si"][1].append((said, *state["t"], at))
            elif name[1] == "si":
                begin, pieces = state["si"]
                self.shared.append((part.data[begin:at], [(said, a - begin, b - begin, c - begin) for said, a, b, c in pieces]))
        part.walk(start, end)

    def cells(self, part):
        now = {}

        def start(name, attrs, at, after):
            if name[1] == "c":
                now.clear()
                now.update(attrs=attrs, at=at, after=after, v=None, f=False, inline=None, t=[])
            elif name[1] == "f" and now:
                now["f"] = self.formulas = True
            elif name[1] == "is" and now:
                now["inline"] = after
            elif name[1] in ("v", "t") and now:
                now["open"] = (at, after)

        def end(name, said, at, after):
            if not now:
                return
            if name[1] == "v":
                now["v"] = (said, now["open"][1], at)
            elif name[1] == "t" and said:
                now["t"].append((said, *now["open"], at))
            elif name[1] == "is":
                now["inline"] = (now["inline"], at)
            elif name[1] == "c":
                self.cell(part, dict(now), after)
                now.clear()
        part.walk(start, end)

    def cell(self, part, c, end):
        kind, cell = c["attrs"].get("t", "n"), Cell(part, c["attrs"].get("r"))
        cell.at, cell.head, cell.formula = (c["at"], end), part.data[c["at"]:c["after"]], c["f"]
        fixed = say("a formula cell: its formula stayed as it was and its result did not change") if c["f"] else None
        if kind == "s" and c["v"]:
            n = int(c["v"][0])
            if n < len(self.shared):
                cell.shared = self.shared[n]
                cell.pieces = [Piece(p[0], p[1:]) for p in cell.shared[1]]
        elif kind == "inlineStr" and c["inline"]:
            a, b = c["inline"]
            cell.shared = (part.data[a:b], [(t, x - a, y - a, z - a) for t, x, y, z in c["t"]])
            cell.pieces = [Piece(p[0], p[1:]) for p in cell.shared[1]]
        elif c["v"]:
            cell.v = c["v"][1:]
            try:
                cell.value = float(c["v"][0]) if kind == "n" else None
            except ValueError:
                pass
            style = int(c["attrs"].get("s", 0))
            cell.date = style < len(self.days) and self.days[style] and not self.dated
            if cell.value is None:
                cell.pieces = [Piece(c["v"][0], None, fixed or say("a true/false or error cell"))]
        cell.why = fixed
        if cell.pieces or cell.value is not None:
            self.paras.append(cell)

    def change(self, para, a, b, new):
        if para.why:
            raise NotFollowed(para.why)
        super().change(para, a, b, new)

    def renew(self, cell, said, new):
        """A cell that holds a number or a date takes what was typed over it."""
        if cell.why:
            raise NotFollowed(cell.why)
        if cell.date:
            day = cell.day_of(said, new)
            if not day:
                raise NotFollowed(say("a date that was not understood: {0}", new))
            cell.new = f"{(day - datetime.date(1899, 12, 30)).days + cell.value % 1:g}" if cell.value % 1 else str((day - datetime.date(1899, 12, 30)).days)
        else:
            got = number(new)
            cell.new = repr(got[0]).removesuffix(".0") if got else ("", new)
        self.moved = True

    def finish(self):
        for c in self.paras:
            if isinstance(c.new, str):
                c.part.cut(*c.v, c.new.encode())
            elif c.new:
                c.part.cut(*c.at, self.as_text(c, b"<t>" + escape(c.new[1]).encode() + b"</t>"))
            elif getattr(c, "edits", None):
                inside, _ = c.shared
                own = Part("si", inside)
                put_text(own, c)
                c.part.cut(*c.at, self.as_text(c, own.written()))
        if getattr(self, "moved", False) and self.formulas:
            # What is computed from the number is worked out again when Excel opens the file.
            book = self.part("xl/workbook.xml")
            if m := re.search(rb"<(?:\w+:)?calcPr\b[^>]*?(/?)>", book.data):
                if b"fullCalcOnLoad" not in m[0]:
                    book.cut(m.end() - 1 - len(m[1]), m.end() - 1 - len(m[1]), b' fullCalcOnLoad="1"')

    def as_text(self, c, inside):
        """The cell with its own text in it: a shared text also stands in other cells and stays as it is."""
        m = re.match(rb"<((?:\w+:)?)c\b", c.head)
        head = re.sub(rb'\st="[^"]*"', b"", c.head).rstrip(b"/>").rstrip() + b' t="inlineStr">'
        p = m[1]
        return head + b"<" + p + b"is>" + inside + b"</" + p + b"is></" + p + b"c>"


# ---------- what the user changed ----------

class Line:
    def __init__(self, page, d):
        self.page, self.rect, self.raw, self.font = page, d["rect"], shown(d["text"]), d.get("font")
        self.text = self.raw.strip()
        self.words = self.text.split()
        self.bare = bare(self.text)

    def over(self, o, more=0.0):
        a, b = self.rect, o.rect
        return min(a[2], b[2]) - max(a[0], b[0]) > -more, min(a[3], b[3]) - max(a[1], b[1])

    @property
    def tall(self):
        return max(self.rect[3] - self.rect[1], 1.0)


def pages_of(data):
    """The lines of every page, read by the app's own editor."""
    import documental
    import pymupdf
    doc = pymupdf.open("pdf", data)
    many = doc.page_count
    doc.close()
    with tempfile.TemporaryDirectory(prefix="docback-", ignore_cleanup_errors=True) as tmp:
        f = Path(tmp) / "a.pdf"
        f.write_bytes(data)
        steps = [{"tool": "doc_open", "args": {"path": str(f)}}] + [{"tool": "text_lines", "args": {"doc": 1, "page": n + 1}} for n in range(many)]
        report = json.loads(documental.craft(json.dumps(steps), tmp))["steps"]
    if len(report) != many + 1 or any(r["status"] != "ok" for r in report):
        raise Refuse(say("The text of the pages could not be read"))
    return [touching([ln for d in r["result"][0]["lines"] if (ln := Line(n, d)).words]) for n, r in enumerate(report[1:])]


def touching(lines):
    """A line of two directions is listed in pieces («1» and «. وصل»): pieces that touch are one line again.
    Two words that touch are two words: an edited line may be listed with its spaces inside its pieces. But a letter
    typed in another font, because the page's own has none, is a piece of its word: no space stands at either side."""
    def one_word(a, b):
        return (a.font != b.font and not a.raw[-1:].isspace() and not b.raw[:1].isspace()
                and b.rect[0] - a.rect[2] < 0.04 * min(a.tall, b.tall)
                and all(c.isalnum() and not re.match(r"[\u0590-\u08ff]", c) for c in (a.text[-1], b.text[0])))
    out = []
    for n in lines:
        last = out[-1] if out else None
        side, high = last.over(n, 0.6) if last else (False, 0)
        if side and high > 0.6 * min(last.tall, n.tall) and not last.over(n, -0.6)[0]:
            left, right = sorted((last, n), key=lambda x: x.rect[0])
            rtl = re.search(r"[\u0590-\u08ff]", last.text + n.text)
            a, b = (right, left) if rtl else (left, right)
            box = [min(last.rect[0], n.rect[0]), min(last.rect[1], n.rect[1]), max(last.rect[2], n.rect[2]), max(last.rect[3], n.rect[3])]
            glued = not rtl and one_word(a, b)
            out[-1] = Line(n.page, {"rect": box, "font": b.font, "text": a.raw + b.raw if glued else a.text + ("" if b.text[0] in ".,:;!?)]}»%،؛؟" or a.text[-1] in "([{«" else " ") + b.text})
        else:
            out.append(n)
    return out


def near(a, b, by=1.5):
    return all(abs(x - y) <= by for x, y in zip(a, b))


class Change:
    """Lines that changed together: those of one paragraph, or one line."""
    def __init__(self, page, before, after):
        self.page = page
        self.before, self.after = (sorted(x, key=lambda n: (round(n.rect[1]), n.rect[0])) for x in (before, after))
        self.edits = []       # (paragraph, from, to, new) or (cell, None, shown, new)

    def said(self):
        text = " ".join(n.text for n in self.after or self.before)
        return say("“{0}” on page {1}", text[:60], self.page + 1)

    def region(self):
        r = [n.rect for n in self.before + self.after]
        return min(x[0] for x in r) - 6, min(x[1] for x in r) - 3, max(x[2] for x in r) + 6, max(x[3] for x in r) + 3

    def changed(self):
        a, b = (Counter(k for n in x for w in n.words if (k := bare(w))) for x in (self.before, self.after))
        return set((a - b) + (b - a))

    def seen(self, pages, whole=False):
        """How often each changed word stands where the change is."""
        x0, y0, x1, y1 = self.region()
        here = [n for p in pages for n in p] if whole else [n for p in pages[self.page:self.page + 1] for n in p
                                                            if n.rect[0] < x1 and n.rect[2] > x0 and n.rect[1] < y1 and n.rect[3] > y0]
        said = "".join(n.bare for n in here)
        return {w: said.count(w) for w in self.changed()}


def changes_of(was, now):
    """(the changes of the text page by page, what was changed that is not text of a paragraph)."""
    out, other = [], []
    if len(was) != len(now):
        return [], [say("the number of pages changed")]
    said = [[n.text for n in p] for p in was]
    for i, page in enumerate(now):
        mine = [n.text for n in page]
        if mine and mine != said[i] and any(mine == s for j, s in enumerate(said) if j != i):
            return [], [say("the order of the pages changed")]
    for i, (a, b) in enumerate(zip(was, now)):
        left, new = list(a), []
        for n in b:
            same = next((o for o in left if o.text == n.text and near(o.rect, n.rect)), None)
            left.remove(same) if same else new.append(n)
        both = [(n, 0) for n in left] + [(n, 1) for n in new]
        group = list(range(len(both)))

        def root(k):
            while group[k] != k:
                k = group[k]
            return k
        for x in range(len(both)):
            for y in range(x):
                p, q = both[x][0], both[y][0]
                side, high = p.over(q)
                small = min(p.tall, q.tall)
                if side and (high > 0.4 * small if both[x][1] != both[y][1] else -0.8 * small < high):
                    group[root(x)] = root(y)
        for x, (n, _) in enumerate(both):           # a line that only moved goes with where it was
            same = [k for k, (o, _) in enumerate(both) if o.text == n.text]
            if len(same) == 2 and both[same[0]][1] != both[same[1]][1]:
                group[root(same[0])] = root(same[1])
        for g in dict.fromkeys(root(k) for k in range(len(both))):
            mine = [both[k] for k in range(len(both)) if root(k) == g]
            one = Change(i, [n for n, new_ in mine if not new_], [n for n, new_ in mine if new_])
            if not one.before:
                other.append(say("text added outside its paragraphs: {0}", one.said()))
            elif "".join(w for n in one.before for w in n.words) == "".join(w for n in one.after for w in n.words):
                other.append(say("text moved from its place: {0}", one.said()))
            else:
                out.append(one)
    return out, other


def other_changes(was, now, changes):
    """What was changed on the pages beside words: pictures, shapes, the looks of the letters. (what stops the
    document's own way, what is only told)."""
    import pymupdf
    a, b = pymupdf.open("pdf", was), pymupdf.open("pdf", now)
    out, told = [], []
    try:
        for i in range(min(a.page_count, b.page_count)):
            regions = [c.region() for c in changes if c.page == i]

            def apart(r):
                return not any(r[0] < x[2] and r[2] > x[0] and r[1] < x[3] + 3 and r[3] > x[1] for x in regions)

            def pictures(p):
                return Counter((m["digest"], *(round(v / 2) for v in m["bbox"])) for m in p.get_image_info(hashes=True))

            def shapes(p):
                return Counter((d["type"], *(round(v / 2) for v in d["rect"]), str(d.get("fill")), str(d.get("color"))) for d in p.get_drawings()
                               if d["rect"].height > 2 or apart(d["rect"]))

            def looks(p):
                return {tuple(round(v) for v in s["bbox"]): (round(s["size"], 1), s["color"], bool(s["flags"] & 2), bool(s["flags"] & 16))
                        for k in p.get_text("dict")["blocks"] for ln in k.get("lines", ()) for s in ln["spans"] if s["text"].strip() and apart(s["bbox"])}
            p, q = a[i], b[i]
            if p.rotation != q.rotation or not near(p.rect, q.rect):
                out.append(say("the size or direction of page {0} changed", i + 1))
            if pictures(p) != pictures(q):
                out.append(say("a picture added, moved or removed on page {0}", i + 1))
            if shapes(p) != shapes(q):
                out.append(say("a shape added, moved or removed on page {0}", i + 1))
            x, y = looks(p), looks(q)
            if any(k in y and y[k] != v for k, v in x.items()):
                out.append(say("text formatting (colour or size) changed on page {0}", i + 1))
            if len(list(q.annots())) != len(list(p.annots())):
                told.append(say("comments and marks on page {0}", i + 1))
    finally:
        a.close()
        b.close()
    return out, told


# ---------- from a change to its place ----------

def spots(package, line, deep=2):
    """Every place of the document a drawn text may come from: a list of (paragraph, word number) for each, the
    number None for a cell that holds a value, and in place of a list's own number (None, how many words it has)."""
    want = bare(line)
    out = package.places(want)
    if not out:
        out = [[(p, None)] for p in package.paras if isinstance(p, Cell) and p.text_matches(line)]
    words = line.split()
    for n in (1, 2, 3) if not out else ():       # a list's number or bullet is not in the text
        if len(words) > n and len(bare(" ".join(words[:n]))) <= 4 and (out := package.places(bare(" ".join(words[n:])))):
            return [[(None, n)] + at for at in out]
    if not out:
        out = package.mixed(words)
    for cut in range(1, len(words)) if deep and not out else ():       # neighbours read as one line
        a, b = spots(package, " ".join(words[:cut]), 0), spots(package, " ".join(words[cut:]), deep - 1)
        if len(a) == 1 and len(b) == 1:
            return [a[0] + b[0]]
    return out


def edits_of(change, places):
    """The change as edits of the document's paragraphs, each line drawn from its place in `places`."""
    lines = list(zip(change.before, places))
    after = " ".join(n.text for n in change.after)
    many = len({id(s[0]) for _, at in lines for s in at if s[0]}) > 1
    # The editor may have made one line of neighbouring cells, in the order they are read.
    ways = [lines] + ([sorted(lines, key=lambda x: x[0].rect[0]), sorted(lines, key=lambda x: -x[0].rect[2])] if many else [])

    def fits(way):
        m = SequenceMatcher(None, [bare(x) for n, _ in way for x in n.words], [bare(w) for w in after.split()], autojunk=False)
        return m.ratio(), -len(m.get_opcodes())
    best = max(ways, key=fits)
    try:
        return edits_in(change, " ".join(n.text for n, _ in best), [s for _, at in best for s in at], after)
    except NotFollowed:
        if not many or len(change.before) != len(change.after):
            raise
        return [e for (b, at), a in zip(lines, change.after) for e in edits_in(change, b.text, at, a.text)]


def paired(old, new):
    """[(from, to, from, to)]: the words of `old` and of `new` that stand for each other and differ. Words whose
    letters are the same with other spaces between them are the same."""
    a, b = [bare(w) for w in old], [bare(w) for w in new]
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for step in (1, -1):                       # the same letters at either end are peeled off
            again = True
            while again:
                again = False
                for m in range(1, i2 - i1 + 1):
                    x = "".join(a[i1:i1 + m] if step > 0 else a[i2 - m:i2])
                    n = next((n for n in range(1, j2 - j1 + 1) if "".join(b[j1:j1 + n] if step > 0 else b[j2 - n:j2]) == x), 0)
                    if n and x:
                        i1, i2, j1, j2 = (i1 + m, i2, j1 + n, j2) if step > 0 else (i1, i2 - m, j1, j2 - n)
                        again = True
                        break
        if any(a[i1:i2]) or any(b[j1:j2]):
            out.append((i1, i2, j1, j2))
    return out


def marks(text):
    return Counter(c for c in shown(text) if not c.isalnum() and not c.isspace() and unicodedata.category(c) != "Mn")


def core(text):
    """Where the letters of a text begin and end, its marks left out."""
    at = [i for i, c in enumerate(text) if c.isalnum() or unicodedata.category(c) == "Mn"]
    return (at[0], at[-1] + 1) if at else (0, len(text))


POINTS = set("•▪◦‣■●○□▫❖➢✓")        # what stands before the points of a list


def edits_in(change, drawn_text, at, after):
    """`at`: the place of every word of the document that `drawn_text` shows; `after`: what the user made of it."""
    new, skip = after.split(), sum(s[1] for s in at if s[0] is None)
    head, drawn_words = at, drawn_text.split()
    # The mark of a list is the document's own, not a word of its text; a rewritten paragraph may show it elsewhere.
    points = [w for w in drawn_words[:skip] if w in POINTS]
    if skip and len(points) == skip and new[:skip] != points and all(w in new for w in points):
        for w in points:
            new.remove(w)
        new = points + new
    elif not skip:
        said = {w for s in head if s[1] is not None for w, _, _ in s[0].words()}
        new = [w for w in new if w not in POINTS or w in said]
    if skip:                                       # the list's own number, before the text
        if [bare(w) for w in new[:skip]] != [bare(w) for w in drawn_words[:skip]]:
            raise NotFollowed(say("a list number or its mark: {0}", change.said()))
        head, new, drawn_words = [s for s in at if s[0]], new[skip:], drawn_words[skip:]
    value = next((s[0] for s in head if s[1] is None), None)
    if value and len(head) == 1:
        if not new:
            raise NotFollowed(say("a cell made empty: {0}", change.said()))
        return [(value, None, " ".join(drawn_words), " ".join(new))]
    if value:                                      # a value read in one line with its neighbours
        old = [drawn_words[0] if s[1] is None and s is head[0] else drawn_words[-1] if s[1] is None else s[0].words()[s[1]][0] for s in head]
    else:
        old = [s[0].words()[s[1]][0] for s in head]
    pairs = paired(old, new)
    if not pairs:
        # The marks alone changed: sure only where the page reads as the document does.
        if len(old) != len(new) or [key(w) for w in old] != [key(w) for w in drawn_words]:
            raise NotFollowed(say("punctuation or spaces: {0}", change.said()))
        pairs = [(i, i + 1, i, i + 1) for i in range(len(old)) if key(old[i]) != key(new[i]) or shown(new[i]) != shown(drawn_words[i])]
    out = []
    for i1, i2, j1, j2 in pairs:
        said = " ".join(new[j1:j2])
        if i1 == i2:
            sides = [head[i] for i in (i1 - 1, i1) if 0 <= i < len(head) and head[i][1] is not None]
            if not sides or len({id(s[0]) for s in sides}) > 1:
                raise NotFollowed(say("text added between two cells or paragraphs: {0}", change.said()))
            para, k = sides[0]
            _, a, b = para.words()[k]
            out.append((para, b, b, " " + said) if i1 and head[i1 - 1][1] is not None else (para, a, a, said + " "))
            continue
        here = head[i1:i2]
        if len({id(s[0]) for s in here}) > 1:
            raise NotFollowed(say("a change across more than one paragraph: {0}", change.said()))
        para, ks = here[0][0], sorted(s[1] for s in here if s[1] is not None)
        if not ks:
            out.append((para, None, old[i1], said))
            continue
        a, b = para.words()[ks[0]][1], para.words()[ks[-1]][2]
        if not said:
            text = para.text
            a, b = (a, b + 1) if text[b:b + 1] == " " else (a - 1, b) if a and text[a - 1] == " " else (a, b)
        elif marks(para.text[a:b]) == marks(said) and bare(said):       # marks keep their side in the document
            (x, y), (m, n) = core(para.text[a:b]), core(said)
            a, b, said = a + x, a + y, said[m:n]
        out.append((para, a, b, said))
    return out


def apply(package, edits):
    for para, a, b, new in edits:
        if a is None:
            package.renew(para, b, new)
        else:
            package.change(para, a, b, new)


def twin_in(package, fresh, edits):
    """The same edits on another reading of the same package."""
    number_ = {id(p): n for n, p in enumerate(package.paras)}
    return [(fresh.paras[number_[id(p)]], a, b, new) for p, a, b, new in edits]


def drawn(data, ext):
    import documental
    kind = "docx" if ext in office.WORD else "xlsx" if ext in office.SHEET else "pptx"
    return pages_of(bytes(documental.office(data, kind, False)[0]))


def first_change(was, now, page):
    """Which letter is the first to differ, counted over the pages from the one before `page`."""
    a, b = ("".join(n.bare for p in pages[max(page - 1, 0):page + 2] for n in p) for pages in (was, now))
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def place_of(package, change, ways, was, tries, start):
    """(the edits of the one way that shows the change where the user made it, how many were tried). The ways are
    in the document's order, so each try halves what is left; then the others, the nearest first."""
    alone = [edited_alone(p, change) if n == change.page else p for n, p in enumerate(was)]
    want, seen = first_change(was, alone, change.page), change.seen(alone)
    lo, hi, left, tried, alike = 0, len(ways), list(range(len(ways))), 0, []
    guess = min(int(change.guess * len(ways)), len(ways) - 1)
    while left and tries + tried < TRIES and time.monotonic() - start < SECONDS:
        n = guess if tried == 0 else (lo + hi) // 2 if lo < hi else min(left, key=lambda k: abs(k - guess))
        if n not in left:
            n = min(left, key=lambda k: abs(k - n))
        left.remove(n)
        tried += 1
        stage(say("Finding the change's place in the document ({0})", tries + tried))
        try:
            edits = ways[n]()
            if any(p.why for p, *_ in edits):
                return edits, tried
            one = package.fresh()
            apply(one, twin_in(package, one, edits))
            pages = drawn(one.saved(), package.ext)
        except NotFollowed:
            continue
        got = first_change(was, pages, change.page)
        if got == want:
            return edits, tried
        if change.seen(pages) == seen:
            alike.append(edits)
        lo, hi = (max(lo, n + 1), hi) if got < want else (lo, min(hi, n))
    return (alike[0] if len(alike) == 1 else []), tried


def edited_alone(before, change):
    """The page as it was with this one change on it, so other changes do not stand in its way."""
    out = [n for n in before if not any(n is o for o in change.before)]
    at = next((i for i, n in enumerate(before) if n is change.before[0]), len(out))
    return out[:at] + change.after + out[at:]


def followed(package, was, changes):
    """Each change with its edits; a word found in several places is tried in each of them until it shows where
    the user changed it. Returns what was left as it was (a formula)."""
    start, tries, left, rank = time.monotonic(), 0, [], Counter()
    seen = {}
    for page in was:
        for n in page:
            seen[id(n)] = rank[n.bare]
            rank[n.bare] += 1
    for c in changes:
        old, new = (" ".join(n.text for n in x) for x in (c.before, c.after))
        c.guess = seen[id(c.before[0])] / rank[c.before[0].bare]
        # The lines are looked for as one text (which may run over a few paragraphs the editor took for one),
        # then each line by itself.
        whole = spots(package, old, 0)
        if whole and not any(s[0] and s[1] is None for s in whole[0]):
            ways = [lambda at=at: edits_in(c, old, at, new) for at in whole]
        else:
            places = []
            for n in c.before:
                if not (found := spots(package, n.text)):
                    raise NotFollowed(say("text that is not in the document's paragraphs (a chart, template or field): {0}", c.said()))
                places.append(found)
            ways = [lambda n=n: edits_of(c, [p[min(n, len(p) - 1)] for p in places]) for n in range(max(len(p) for p in places))]
        if len(ways) == 1:
            c.edits = ways[0]()
        else:
            c.edits, tried = place_of(package, c, ways, was, tries, start)
            tries += tried
            if not c.edits:
                raise NotFollowed(say("repeated text where the changed one could not be told: {0}", c.said()))
        if c.edits:
            stop = next((p.why for p, *_ in c.edits if p.why), None)
            if stop:
                left.append(f"{stop} ({c.said()})")
                c.edits = None
    return left


# ---------- the door ----------

def export(edited, dst):
    """The present way: the pages as they stand made into a document."""
    import documental
    with tempfile.TemporaryDirectory(prefix="docback-", ignore_cleanup_errors=True) as tmp:
        f, out = Path(tmp) / "a.pdf", Path(tmp) / ("b" + dst.suffix)
        f.write_bytes(edited)
        steps = [{"tool": "doc_open", "args": {"path": str(f)}}, {"tool": "doc_export_office", "args": {"doc": 1, "path": str(out)}}]
        report = json.loads(documental.craft(json.dumps(steps), tmp))
        if not out.is_file():
            raise Refuse(say("Could not save in this format: {0}", report['steps'][-1].get('error', '')))
        return out.read_bytes()


def own_way(source, ext, was, edited):
    """(the document with the changes in it, what is told to the user)."""
    data = {".xls": office._xls, ".xlt": office._xls, ".ods": office._ods, ".ots": office._ods}.get(source.suffix.lower(), Path.read_bytes)(source)
    if data[:8] == office.OLE:
        raise NotFollowed(say("The document is locked with a password"))
    stage(say("Comparing your edits with the document"))
    before, after = pages_of(was), pages_of(edited)
    changes, stops = changes_of(before, after)
    more, told = other_changes(was, edited, changes)
    if stops or more:
        raise NotFollowed(comma().join(stops + more))
    package = (Sheet if ext in office.SHEET else Text)(data, ext)
    left = followed(package, before, changes)
    kept = [c for c in changes if c.edits]
    apply(package, [e for c in kept for e in c.edits])
    made = package.saved()
    if kept:
        stage(say("Checking the saved document"))
        again = drawn(made, ext)
        for c in kept:
            if any(p.header for p, *_ in c.edits):
                told.append("!" + say("You changed the page header or footer, so it changed on every page that shows it"))
            elif c.seen(again) != c.seen(after) and c.seen(again, True) != c.seen(after, True):
                raise NotFollowed(say("The change did not show in its place after saving: {0}", c.said()))
    if getattr(package, "moved", False) and package.formulas:
        told.append("!" + say("What formulas work out from the numbers you changed is updated when the file is opened in Excel"))
    return made, left + told


def save(copy, source, was, dst):
    """The edited PDF `copy` of the document `source`, seen as `was` (a PDF's bytes) before editing, written to `dst`
    in the document's own format. Returns {"way": "own" or "export", "notes": [...]}."""
    source, dst = Path(source), Path(dst)
    edited, ext, notes = Path(copy).read_bytes(), format_of(source), []
    if not ext:
        raise Refuse(say("There is no document format to save {0} in", source.name))
    if dst.resolve() == source.resolve():
        raise Refuse(say("The original document is never written over"))
    old = ext != source.suffix.lower()
    try:
        if old and ext not in office.SHEET:
            raise NotFollowed(say("The format {0} is old and is not written", source.suffix))
        if was is None:
            raise NotFollowed(say("The original document changed after it was opened for editing"))
        made, said = own_way(source, ext, was, edited)
        way = "own"
        left = [s for s in said if not s.startswith("!")]
        if left:
            notes.append(say("Not carried to the document: ") + comma().join(dict.fromkeys(left)))
        notes += dict.fromkeys(s[1:] for s in said if s.startswith("!"))
    except (NotFollowed, expat.ExpatError, KeyError, zipfile.BadZipFile) as e:
        why = str(e) if isinstance(e, NotFollowed) else say("its file is built in an unusual way")
        way, made = "export", export(edited, dst)
        notes.append(say("Saved by converting the pages as they stand, not by writing inside the original, because some of it has no certain place there: {0}. The document's styles, formulas and fields were not carried over; check its layout", why))
    if old:
        notes.append(say("The original is in the old {0} format, so it was saved in its current form {1}", source.suffix, ext))
    part = dst.with_name(dst.name + ".part")
    try:
        part.write_bytes(made)
        part.replace(dst)
    finally:
        part.unlink(missing_ok=True)
    return {"way": way, "notes": notes}


def free(source):
    return out_path(source, "edited", format_of(source))
