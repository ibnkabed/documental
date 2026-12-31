"""More of «أدوات PDF», each writing a new file beside its original; no model, no network.

    pdf_more <tool> [--key=value ...] <file.pdf> [<file.pdf> ...]

  blank                                     pages with nothing on them taken out   -> "<name> - no blanks.pdf"
  pagesize --size=a4|a5|a3|letter|legal|same --margin=<mm>   every page on one paper size, white margin added
                                                                                    -> "<name> - <size>.pdf"
  nup      --per=2|4|6|9 --order=ltr|rtl    several pages on each sheet             -> "<name> - <n> per sheet.pdf"
  booklet  --order=ltr|rtl                  sheets to print on both sides, fold and staple
                                                                                    -> "<name> - booklet.pdf"
  gray                                      colours turned to grey                  -> "<name> - gray.pdf"
  pictures                                  the pictures inside the file, as they are -> folder "<name> - pictures"
  codes    --dpi=200                        QR codes and barcodes on its pages      -> "<name> - codes.txt"
  search   --text=...  several files        where the words are, file by file       -> "<first> - search.pdf"
"""
import html
import re
import sys
import unicodedata
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdf_tools  # noqa: E402
from pdf_tools import Refuse, open_pdf, out_dir, out_path, save, stage, warn  # noqa: E402
from words import say  # noqa: E402

MM = 72 / 25.4
SIZES = {"a4": "a4", "a5": "a5", "a3": "a3", "letter": "letter", "legal": "legal"}


def is_blank(page):
    """Nothing to read and next to no ink: a scanner's empty back of a sheet has specks, so a little is let pass."""
    if page.get_text().strip():
        return False
    pix = page.get_pixmap(dpi=40, colorspace=pymupdf.csGRAY, alpha=False)
    dark = sum(1 for v in pix.samples if v < 200)
    return dark < 0.0008 * len(pix.samples)


def blank(src, opt):
    doc = open_pdf(src)
    keep, gone = [], []
    for i, page in enumerate(doc):
        if i % 25 == 0:
            stage(say("Checking page {0} of {1}", i + 1, doc.page_count))
        (gone if is_blank(page) else keep).append(i)
    if not gone:
        raise Refuse(say("There is no empty page in {0}", Path(src).name))
    if not keep:
        raise Refuse(say("Every page of {0} is empty", Path(src).name))
    doc.select(keep)
    warn(say("{0} empty page(s) removed: ", len(gone)) + ",".join(str(i + 1) for i in gone[:30]) + ("…" if len(gone) > 30 else ""))
    return save(doc, out_path(src, "no blanks"))


def paper(name, like=None):
    r = pymupdf.paper_rect(SIZES[name])
    return pymupdf.Rect(0, 0, r.height, r.width) if like is not None and like.width > like.height else r


def pagesize(src, opt):
    size = opt.get("size", "a4").lower()
    if size != "same" and size not in SIZES:
        raise Refuse(say("Unknown size"))
    try:
        margin = max(0.0, float(opt.get("margin", "0") or 0)) * MM
    except ValueError:
        raise Refuse(say("Write the margin as a number of millimetres")) from None
    doc = open_pdf(src)
    if size == "same" and not margin:
        raise Refuse(say("Choose a size or write a margin"))
    out = pymupdf.open()
    for i, page in enumerate(doc):
        sheet = page.rect if size == "same" else paper(size, page.rect)
        if 2 * margin >= min(sheet.width, sheet.height) - 20:
            raise Refuse(say("The margin is larger than the page"))
        new = out.new_page(width=sheet.width, height=sheet.height)
        # the page whole inside the margins, its shape kept and centred; links and comments are part of the page drawn
        new.show_pdf_page(pymupdf.Rect(margin, margin, sheet.width - margin, sheet.height - margin), doc, i, keep_proportion=True)
    out.set_toc(doc.get_toc())
    out.set_metadata(doc.metadata or {})
    return save(out, out_path(src, size.upper() if size != "same" else "margins"))


LAYOUT = {2: (2, 1), 4: (2, 2), 6: (3, 2), 9: (3, 3)}


def nup(src, opt):
    try:
        per = int(opt.get("per", "2"))
    except ValueError:
        per = 0
    if per not in LAYOUT:
        raise Refuse(say("2, 4, 6 or 9 pages on a sheet"))
    doc = open_pdf(src)
    cols, rows = LAYOUT[per]
    tall = doc[0].rect.height >= doc[0].rect.width
    a4 = pymupdf.paper_rect("a4")
    # upright pages sit side by side on a sheet laid on its side when they are two or six
    sheet = pymupdf.Rect(0, 0, a4.height, a4.width) if (per in (2, 6)) == tall else a4
    if per == 6 and not tall:
        cols, rows = 2, 3
    if per == 2 and not tall:
        cols, rows = 1, 2
    rtl = opt.get("order", "ltr") == "rtl"
    out = pymupdf.open()
    gap, edge = 8, 18
    cw = (sheet.width - 2 * edge - (cols - 1) * gap) / cols
    ch = (sheet.height - 2 * edge - (rows - 1) * gap) / rows
    for first in range(0, doc.page_count, per):
        page = out.new_page(width=sheet.width, height=sheet.height)
        for k in range(min(per, doc.page_count - first)):
            r, c = divmod(k, cols)
            c = cols - 1 - c if rtl else c
            x, y = edge + c * (cw + gap), edge + r * (ch + gap)
            page.show_pdf_page(pymupdf.Rect(x, y, x + cw, y + ch), doc, first + k, keep_proportion=True)
    return save(out, out_path(src, f"{per} per sheet"))


def booklet(src, opt):
    """Two pages on each side of a sheet, in the order that reads right once the sheets are printed on both
    sides (flipped on the short edge), folded in the middle and put one inside the other."""
    doc = open_pdf(src)
    n = doc.page_count
    total = (n + 3) // 4 * 4
    rtl = opt.get("order", "ltr") == "rtl"
    a4 = pymupdf.paper_rect("a4")
    sheet = pymupdf.Rect(0, 0, a4.height, a4.width)
    out = pymupdf.open()
    half = sheet.width / 2
    for s in range(total // 4):
        # front: last | first; back: second | one before last (each pair swaps sides for a right-to-left book)
        for left, right in ((total - 1 - 2 * s, 2 * s), (2 * s + 1, total - 2 - 2 * s)):
            if rtl:
                left, right = right, left
            page = out.new_page(width=sheet.width, height=sheet.height)
            for k, at in ((left, 0), (right, half)):
                if k < n:
                    page.show_pdf_page(pymupdf.Rect(at + 10, 12, at + half - 10, sheet.height - 12), doc, k, keep_proportion=True)
    if total != n:
        warn(say("{0} empty page(s) were added at the end of the booklet so that it folds evenly", total - n))
    warn(say("Print it on both sides, flipping on the short edge, then fold the sheets in the middle"))
    return save(out, out_path(src, "booklet"))


def gray(src, opt):
    doc = open_pdf(src)
    stage(say("Turning the colours to grey"))
    try:
        doc.recolor(components=1)
    except Exception as e:  # noqa: BLE001
        raise Refuse(say("Could not turn the colours of {0} to grey", Path(src).name)) from e
    return save(doc, out_path(src, "gray"))


def pictures(src, opt):
    doc = open_pdf(src)
    seen, made = set(), 0
    folder = None
    for i, page in enumerate(doc):
        for n, img in enumerate(page.get_images(full=True)):
            xref = img[0]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                got = doc.extract_image(xref)
            except Exception:  # noqa: BLE001 - a picture the file holds badly is passed over
                continue
            if not got or min(got.get("width", 0), got.get("height", 0)) < 24:
                continue
            folder = folder or out_dir(src, "pictures")
            name = folder / f"page-{i + 1:03}-{n + 1}.{got.get('ext') or 'png'}"
            if img[1]:   # a picture with a soft mask: the two put together, transparent where the mask says
                try:
                    pix = pymupdf.Pixmap(pymupdf.Pixmap(doc, xref), pymupdf.Pixmap(doc, img[1]))
                    name = name.with_suffix(".png")
                    pix.save(str(name))
                    made += 1
                    continue
                except Exception:  # noqa: BLE001
                    pass
            name.write_bytes(got["image"])
            made += 1
    if not made:
        raise Refuse(say("There are no pictures inside {0}", Path(src).name))
    print(say("{0} picture(s)", made), flush=True)
    return folder


def codes(src, opt):
    import image_more
    from PIL import Image
    doc = open_pdf(src)
    dpi = max(100, min(400, int(opt.get("dpi", "200") or 200)))
    found = []
    for i, page in enumerate(doc):
        stage(say("Page {0} of {1}", i + 1, doc.page_count))
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
        im = Image.frombuffer("RGB", (pix.width, pix.height), pix.samples, "raw", "RGB", pix.stride, 1)
        found += [say("Page {0}: {1}", i + 1, said) for said in image_more.codes_in(im)]
    if not found:
        raise Refuse(say("No readable QR code or barcode was found in {0}", Path(src).name))
    return image_more.written(Path(src), "codes", found, say("{0}: codes found: {1}", Path(src).name, len(found)))


# ---------- search ----------

MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")
SAME = str.maketrans("أإآٱىةؤئ", "اااايهوي")


def folded(text):
    """Text as a search compares it: no marks or stretch, the forms of alif, ya and ta marbuta one letter, no case."""
    text = MARKS.sub("", unicodedata.normalize("NFKC", text)).translate(SAME).lower()
    return re.sub(r"\s+", " ", text)


def search(files, opt):
    import pdf_ai
    want = folded(opt.get("text", "").strip())
    if len(want) < 2:
        raise Refuse(say("Type what to search for: at least two letters"))
    words = want.split()
    sections, hits, files_hit = [], 0, 0
    for n, f in enumerate(files):
        stage(say("Searching {0} ({1} of {2})", Path(f).name, n + 1, len(files)))
        try:
            doc = open_pdf(f)
            pages = pdf_ai.read(doc, list(range(doc.page_count)))
        except Refuse as e:
            sections.append((Path(f).name, f"<p>{html.escape(str(e))}</p>"))
            continue
        rows = []
        for p in pages:
            for kind, value in p.items:
                said = " | ".join(" ".join(r) for r in value) if kind == "table" else value
                low = folded(said)
                # the words as written, or all of them in the one paragraph
                if want in low or (len(words) > 1 and all(w in low for w in words)):
                    at = low.find(want) if want in low else low.find(words[0])
                    start = max(0, at - 160)
                    cut = said[start:start + 420]
                    rows.append(f"<tr><td>{p.number}</td><td>{'…' if start else ''}{html.escape(cut)}{'…' if start + 420 < len(said) else ''}</td></tr>")
        if rows:
            hits += len(rows)
            files_hit += 1
            sections.append((f"{Path(f).name} — {len(rows)}", say("<table><tr><th>Page</th><th>Text</th></tr>") + "".join(rows[:200]) + "</table>"))
    if not hits:
        raise Refuse(say("“{0}” was not found in {1} file(s)", opt.get('text', '').strip(), len(files)))
    dst = out_path(files[0], "search")
    head = say("<p>{0} place(s) in {1} of {2} file(s).</p>", hits, files_hit, len(files))
    pdf_ai.write_pdf(dst, say("Search: {0}", opt.get('text', '').strip()), [(None, head)] + sections, "ar")
    return dst


TOOLS = {"blank": blank, "pagesize": pagesize, "nup": nup, "booklet": booklet, "gray": gray, "pictures": pictures, "codes": codes}
MANY = {"search": search}


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in {*TOOLS, *MANY}:
        sys.exit(__doc__)
    tool = sys.argv[1]
    opt, files = pdf_tools.parse(sys.argv[2:])
    missing = [f for f in files if not Path(f).is_file()]
    if missing or not files:
        sys.exit(say("File not found: ") + (missing[0] if missing else say("No file chosen")))
    try:
        made = [MANY[tool](files, opt)] if tool in MANY else [TOOLS[tool](f, opt) for f in files]
    except Refuse as e:
        sys.exit(str(e))
    for m in made:
        print(f"-> {m}", flush=True)


if __name__ == "__main__":
    main()
