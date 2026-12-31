"""Books, web pages and mail messages -> PDF; office.py is their door.

An EPUB, a saved web page and a message are set by the page writer with this machine's own fonts, so
Arabic is joined and ordered whatever the file brought with it. FB2, MOBI, XPS and comic archives are
drawn by the page engine as they are. No network: a picture the file only links to is left out.
"""
import email
import email.policy
import html
import posixpath
import re
import struct
import zipfile
from xml.etree import ElementTree as ET

from pdf_tools import Refuse
from words import comma, say

LEFT_OUT = "!This file's pictures from the internet were not fetched: Documental does not go online for them"
DROPPED = re.compile(r"(?is)<(script|style|head|noscript|iframe|svg|form|nav|template|object|embed|video|audio)\b.*?</\1\s*>")


def pdf_of(path, data):
    import office
    ext = path.suffix.lower()
    if ext == ".epub":
        try:
            return _epub(path)
        except (zipfile.BadZipFile, KeyError, ET.ParseError):
            pass   # an odd book: the page engine reads it as it can
    if ext in office.BOOK:
        return _drawn(path), []
    if ext in office.WEB:
        body, notes = _clean(office._decoded(_declared(data)))
        return office._story(body, str(path.parent)), notes
    if ext == ".eml":
        body, notes = _eml(data)
    else:
        body, notes = _msg(path)
    return office._story(body), notes


def _drawn(path):
    import pymupdf
    try:
        doc = pymupdf.open(str(path))
        if doc.needs_pass:
            raise Refuse(say("{0} is locked with a password", path.name))
        if doc.is_reflowable:
            doc.layout(pymupdf.paper_rect("a4"), fontsize=11)
        return pymupdf.open("pdf", doc.convert_to_pdf()).tobytes(garbage=3, deflate=True)
    except Refuse:
        raise
    except Exception as e:  # noqa: BLE001 - whatever the engine says of a file it cannot read
        raise Refuse(say("Could not read {0}", path.name)) from e


def _declared(data):
    """A page's bytes in UTF-8, read as the page itself says it is written."""
    m = re.search(rb"(?i)charset\s*=\s*[\"']?([\w-]+)", data[:4000])
    if m:
        try:
            return data.decode(m[1].decode("ascii"), "replace").encode("utf-8")
        except LookupError:
            pass
    return data


def _clean(page, keep_pictures=True):
    """(what a page says, notes): its scripts, styles and forms taken out, its body alone."""
    page = re.sub(r"(?s)<!--.*?-->", "", page)
    page = DROPPED.sub("", page)
    if m := re.search(r"(?is)<body[^>]*>(.*)</body\s*>", page):
        page = m[1]
    page = re.sub(r"(?i)</?(html|body|meta|link|input|button|select|textarea)\b[^>]*>", "", page)
    page = re.sub(r"(?i)\s(on\w+|style|class|id|width|height|align|bgcolor)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", page)
    notes = []

    def picture(m):
        src = re.search(r"(?i)\bsrc\s*=\s*[\"']?([^\"'\s>]+)", m[0])
        if not keep_pictures or not src or re.match(r"(?i)(https?:)?//|data:|cid:", src[1]):
            if src and re.match(r"(?i)(https?:)?//", src[1]):
                notes.append(LEFT_OUT)
            return ""
        return f'<img src="{html.escape(src[1])}"/>'
    page = re.sub(r"(?is)<img\b[^>]*>", picture, page)
    return page, notes


# ---------- EPUB ----------

def _epub(path):
    import office
    import pymupdf
    with zipfile.ZipFile(path) as z:
        box = ET.fromstring(z.read("META-INF/container.xml"))
        opf_name = next(e.get("full-path") for e in box.iter() if e.tag.endswith("rootfile"))
        opf = ET.fromstring(z.read(opf_name))
        base = posixpath.dirname(opf_name)
        items = {e.get("id"): e.get("href") for e in opf.iter() if e.tag.endswith("}item")}
        order = [items[e.get("idref")] for e in opf.iter() if e.tag.endswith("}itemref") and e.get("idref") in items]
        if not order:
            raise KeyError("spine")
        names = set(z.namelist())
        parts, notes = [], []
        for href in order:
            name = posixpath.normpath(posixpath.join(base, href.split("#")[0]))
            if name not in names:
                continue
            body, said = _clean(office._decoded(z.read(name)))
            notes += said

            def whole(m, folder=posixpath.dirname(name)):
                inside = posixpath.normpath(posixpath.join(folder, html.unescape(m[1])))
                return f'<img src="{html.escape(inside)}"/>' if inside in names else ""
            parts.append(re.sub(r'<img src="([^"]+)"/>', whole, body))
        # the book's own files are the story's archive: its pictures are found by their path inside it
        with zipfile.ZipFile(path) as held:
            archive = pymupdf.Archive(held)
            return office._story('<div style="page-break-after: always"></div>'.join(parts), archive), notes


# ---------- mail ----------

def _head(rows):
    said = "".join(f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(v)}</td></tr>" for k, v in rows if v)
    return f"<table>{said}</table>"


def _eml(data):
    msg = email.message_from_bytes(data, policy=email.policy.default)
    rows = [(say("From"), str(msg.get("From", ""))), (say("To"), str(msg.get("To", ""))), (say("Cc"), str(msg.get("Cc", ""))),
            (say("Date"), str(msg.get("Date", ""))), (say("Subject"), str(msg.get("Subject", "")))]
    part = msg.get_body(preferencelist=("html", "plain"))
    notes = []
    if part is None:
        body = "<p>&#160;</p>"
    elif part.get_content_type() == "text/html":
        body, notes = _clean(part.get_content(), keep_pictures=False)
    else:
        import office
        body = office._paragraphs(part.get_content())
    files = [a.get_filename() for a in msg.iter_attachments() if a.get_filename()]
    if files:
        rows.append((say("Attachments"), comma().join(files)))
        notes.append("!" + say("The message's attachments are listed by name only; they were not taken out"))
    return _head(rows) + body, notes


def _msg(path):
    """An Outlook message ([MS-OXMSG]): its named streams hold the subject, the people and the body."""
    import olefile

    import office
    if not olefile.isOleFile(str(path)):
        raise Refuse(say("Could not read {0}", path.name))
    with olefile.OleFileIO(str(path)) as ole:
        def said(tag):
            for kind, code in (("001F", "utf-16-le"), ("001E", "cp1256")):
                name = f"__substg1.0_{tag}{kind}"
                if ole.exists(name):
                    return ole.openstream(name).read().decode(code, "replace").strip("\x00")
            return ""
        when = ""
        if ole.exists("__properties_version1.0"):
            props = ole.openstream("__properties_version1.0").read()
            for at in range(32, len(props) - 15, 16):
                kind, tag = struct.unpack_from("<HH", props, at)
                if tag in (0x0039, 0x0E06) and kind == 0x0040:
                    import datetime
                    ticks = struct.unpack_from("<Q", props, at + 8)[0]
                    when = (datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=ticks // 10)).strftime("%Y-%m-%d %H:%M UTC")
                    break
        sender = said("0C1A")
        address = said("5D01") or said("0C1F")
        rows = [(say("From"), f"{sender} <{address}>" if address and address != sender else sender), (say("To"), said("0E04")), (say("Cc"), said("0E03")),
                (say("Date"), when), (say("Subject"), said("0037"))]
        files = []
        for entry in ole.listdir(streams=False, storages=True):
            if len(entry) == 1 and entry[0].startswith("__attach_version1.0_"):
                for tag in ("3707", "3704"):
                    for kind, code in (("001F", "utf-16-le"), ("001E", "cp1256")):
                        name = f"{entry[0]}/__substg1.0_{tag}{kind}"
                        if ole.exists(name):
                            files.append(ole.openstream(name).read().decode(code, "replace").strip("\x00"))
                            break
                    else:
                        continue
                    break
        notes = []
        if files:
            rows.append((say("Attachments"), comma().join(files)))
            notes.append("!" + say("The message's attachments are listed by name only; they were not taken out"))
        text = said("1000")
        if text:
            body = office._paragraphs(text)
        elif ole.exists("__substg1.0_10130102"):
            body, more = _clean(office._decoded(_declared(ole.openstream("__substg1.0_10130102").read())), keep_pictures=False)
            notes += more
        else:
            body = "<p>&#160;</p>"
            notes.append("!" + say("This message's text is kept in a format Documental does not read (compressed RTF); its details are shown without its text"))
    return _head(rows) + body, notes
