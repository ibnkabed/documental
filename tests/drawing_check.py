"""Visio and Draw files made here are drawn with every shape, colour and word in its place.

Each file is built from its own XML, turned into a PDF by engines/office.py, and measured on the page: a colour
at a point, a word near a point. Usage: python -X utf8 tests/run.py "drawing_check [--keep <folder>]"
"""
import io
import shutil
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path

import office
import pymupdf
from PIL import Image

fails = []


def check(what, ok, seen=""):
    print(f"{'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f": {seen}"))
    if not ok:
        fails.append(what)


class Page:
    def __init__(self, doc, n):
        self.page = doc[n]
        self.k = 2
        self.pix = self.page.get_pixmap(matrix=pymupdf.Matrix(self.k, self.k))
        self.words = [(unicodedata.normalize("NFKC", w[4]), (w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in self.page.get_text("words")]

    def colour(self, what, x, y, rgb, near=12):
        got = self.pix.pixel(round(x * self.k), round(y * self.k))
        check(f"{what} at {x:.0f},{y:.0f}", all(abs(a - b) <= near for a, b in zip(got, rgb)), f"{got}, not {rgb}")

    def word(self, said, x, y, near=9):
        spots = [(round(a), round(b)) for w, a, b in self.words if w == said]
        check(f"«{said}» near {x:.0f},{y:.0f}", any(abs(a - x) <= near and abs(b - y) <= near for a, b in spots), spots or [w[0] for w in self.words])


def picture():
    im = Image.new("RGB", (40, 40), (200, 30, 160))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


# ---------- Visio ----------

VIS = 'xmlns="http://schemas.microsoft.com/office/visio/2012/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
RELS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
V = "http://schemas.microsoft.com/visio/2010/relationships/"


def link(n, kind, to):
    return f'<Relationship Id="rId{n}" Type="{kind if kind.startswith("http") else V + kind}" Target="{to}"/>'


def cells(**given):
    return "".join(f'<Cell N="{k}" V="{v}"/>' for k, v in given.items())


def rect():
    spots = ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))
    return '<Section N="Geometry" IX="0">' + "".join(
        f'<Row T="{"RelLineTo" if n else "RelMoveTo"}" IX="{n + 1}">{cells(X=x, Y=y)}</Row>' for n, (x, y) in enumerate(spots)) + "</Section>"


def shape(id_, x, y, w, h, inside="", kind="Shape", more="", **given):
    return (f'<Shape ID="{id_}" Type="{kind}" LineStyle="1" FillStyle="1" TextStyle="1" {more}>'
            + cells(PinX=x, PinY=y, Width=w, Height=h, LocPinX=w / 2, LocPinY=h / 2, **given) + inside + "</Shape>")


def text(said, extra=""):
    return f"{extra}<Text>{said}\n</Text>"


def visio(path):
    """Page 1 (10 by 8 inches): every kind of thing. Page 2: a scale of 1:2 over the same background page."""
    master = shape(5, 1, .5, 2, 1, text("Master") + rect(), FillForegnd="#00a0ff")
    first = [
        shape(1, 1.5, 7, 2, 1, rect() + text("Hello"), FillForegnd="#ff0000"),
        shape(2, 4.5, 7, 2, 1, rect() + text("مرحبا"), FillForegnd="#00ff00"),
        shape(3, 7.5, 7, 2, 1, '<Section N="Geometry" IX="0"><Row T="Ellipse" IX="1">' + cells(X=1, Y=.5, A=2, B=.5, C=1, D=1) + "</Row></Section>", FillForegnd="#0000ff"),
        # turned a quarter: 2 by 1 stands 1 by 2; its text turns with it
        shape(4, 1.5, 4.5, 2, 1, rect(), FillForegnd="#ffff00", Angle=1.5707963),
        # a group turned over left to right: its child on the left is seen on the right
        shape(10, 4.5, 4.5, 3, 1, "<Shapes>" + shape(11, .5, .5, 1, 1, rect() + text("Side"), FillForegnd="#ff00ff") + "</Shapes>", kind="Group", FlipX=1),
        '<Shape ID="20" Type="Shape" Master="7">' + cells(PinX=7.5, PinY=4.5) + "</Shape>",
        '<Shape ID="21" Type="Shape" Master="7">' + cells(PinX=7.5, PinY=3, FillForegnd="#804000") + text("Own") + "</Shape>",
        shape(30, 3, 2, 4, 0, '<Section N="Geometry" IX="0">' + cells(NoFill=1) + f'<Row T="MoveTo" IX="1">{cells(X=0, Y=0)}</Row><Row T="LineTo" IX="2">{cells(X=4, Y=0)}</Row></Section>'
              + text("link"), LineWeight=.05, LineColor="#008080", TextBkgnd=2, EndArrow=4, TxtPinX=2, TxtPinY=0, TxtWidth=1, TxtHeight=.3, TxtLocPinX=.5, TxtLocPinY=.15),
        shape(40, 9, 1, 1, 1, '<ForeignData ForeignType="Bitmap"><Rel r:id="rId2"/></ForeignData>', kind="Foreign", ImgWidth=1, ImgHeight=1),
        shape(41, 1, 1, 1, 1, rect(), FillForegnd="#000000", LayerMember=0),       # in a layer that is not shown
        shape(42, 6.5, 1, 2, 1, rect() + '<Section N="FillGradient">' + "".join(
            f'<Row IX="{n}">{cells(GradientStopColor=c, GradientStopPosition=n)}</Row>' for n, c in enumerate(("#ff0000", "#0000ff"))) + "</Section>", FillGradientEnabled=1),
        # half a circle bowed upward, closed by a straight line
        shape(43, 4, 1, 1, 1, f'<Section N="Geometry" IX="0"><Row T="MoveTo" IX="1">{cells(X=0, Y=0)}</Row><Row T="EllipticalArcTo" IX="2">{cells(X=1, Y=0, A=.5, B=.5, C=0, D=1)}</Row>'
              f'<Row T="LineTo" IX="3">{cells(X=0, Y=0)}</Row></Section>', FillForegnd="#008000"),
    ]
    behind = shape(1, 5, .1, 10, .2, rect(), FillForegnd="#c0c0c0")
    layer = f'<Section N="Layer"><Row IX="0">{cells(Name="off", Visible=0)}</Row></Section>'
    page = lambda n, more, extra="", **g: f'<Page ID="{n}" {more}><PageSheet>{cells(PageWidth=10, PageHeight=8, **g)}{extra}</PageSheet><Rel r:id="rId{n}"/></Page>'   # noqa: E731
    style = cells(LineWeight=.01, LineColor="#000000", LinePattern=1, FillForegnd="#ffffff", FillPattern=1, VerticalAlign=1)
    style += f'<Section N="Character"><Row IX="0">{cells(Font="Arial", Color="#000000", Size=.1666667)}</Row></Section><Section N="Paragraph"><Row IX="0">{cells(HorzAlign=1)}</Row></Section>'
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "_rels/.rels": RELS.format(link(1, "document", "visio/document.xml")),
        "visio/document.xml": f'<VisioDocument {VIS}><StyleSheets><StyleSheet ID="1">{style}</StyleSheet></StyleSheets></VisioDocument>',
        "visio/_rels/document.xml.rels": RELS.format(link(1, "pages", "pages/pages.xml") + link(2, "masters", "masters/masters.xml")),
        "visio/masters/masters.xml": f'<Masters {VIS}><Master ID="7"><Rel r:id="rId1"/></Master></Masters>',
        "visio/masters/_rels/masters.xml.rels": RELS.format(link(1, "master", "master1.xml")),
        "visio/masters/master1.xml": f"<MasterContents {VIS}><Shapes>{master}</Shapes></MasterContents>",
        "visio/pages/pages.xml": f'<Pages {VIS}>' + page(1, 'BackPage="3"', layer) + page(2, 'BackPage="3"', PageScale=1, DrawingScale=2) + page(3, 'Background="1"') + "</Pages>",
        "visio/pages/_rels/pages.xml.rels": RELS.format("".join(link(n, "page", f"page{n}.xml") for n in (1, 2, 3))),
        "visio/pages/page1.xml": f'<PageContents {VIS}><Shapes>{"".join(first)}</Shapes></PageContents>',
        "visio/pages/_rels/page1.xml.rels": RELS.format(link(2, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "../media/image1.png")),
        "visio/pages/page2.xml": f'<PageContents {VIS}><Shapes>{shape(1, 5, 4, 2, 2, rect(), FillForegnd="#ff0000")}</Shapes></PageContents>',
        "visio/pages/page3.xml": f'<PageContents {VIS}><Shapes>{behind}</Shapes></PageContents>',
        "visio/media/image1.png": picture(),
    }
    pack(path, parts)


def pack(path, parts):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def see_visio(doc):
    check("Visio: two pages, the background is not one", doc.page_count == 2, doc.page_count)
    p, inch = Page(doc, 0), 72
    check("Visio: the page's size", (round(p.page.rect.width), round(p.page.rect.height)) == (720, 576), p.page.rect)
    spot = lambda x, y: (x * inch, (8 - y) * inch)   # noqa: E731
    p.colour("a red box", *spot(.7, 7.3), (255, 0, 0))
    p.word("Hello", *spot(1.5, 7))
    p.colour("a green box", *spot(3.7, 7.3), (0, 255, 0))
    p.word("مرحبا", *spot(4.5, 7))
    p.colour("a blue ellipse", *spot(7.5, 7.4), (0, 0, 255))
    p.colour("nothing in its corner", *spot(6.55, 7.45), (255, 255, 255))
    p.colour("a turned box, above", *spot(1.5, 5.4), (255, 255, 0))
    p.colour("a turned box, nothing beside", *spot(.7, 4.5), (255, 255, 255))
    p.colour("a mirrored group's child", *spot(5.2, 4.9), (255, 0, 255))
    p.colour("not where it was", *spot(3.5, 4.5), (255, 255, 255))
    p.word("Side", *spot(5.5, 4.5))
    p.colour("a master's colour", *spot(6.7, 4.8), (0, 160, 255))
    p.word("Master", *spot(7.5, 4.5))
    p.colour("its own colour over the master's", *spot(6.7, 3.3), (128, 64, 0))
    p.word("Own", *spot(7.5, 3))
    p.colour("a connector", *spot(1.5, 2), (0, 128, 128))
    p.word("link", *spot(3, 2))
    p.colour("the line stops behind its words", *spot(2.7, 2), (255, 255, 255))
    p.colour("a picture", *spot(9, 1), (200, 30, 160))
    p.colour("a hidden layer", *spot(1, 1), (255, 255, 255))
    p.colour("a gradient's start", *spot(5.55, 1.3), (250, 0, 5), 14)
    p.colour("a gradient's end", *spot(7.45, 1.3), (5, 0, 250), 14)
    p.colour("under a bow", *spot(4, .8), (0, 128, 0))
    p.colour("above a bow", *spot(3.6, 1.0), (255, 255, 255))
    p.colour("the page behind", *spot(5, .1), (192, 192, 192))
    q = Page(doc, 1)
    check("Visio: a page drawn at half", (round(q.page.rect.width), round(q.page.rect.height)) == (360, 288), q.page.rect)
    q.colour("its box", 180 - 30, 144 - 30, (255, 0, 0))
    q.colour("no wider", 180 - 42, 144, (255, 255, 255))


# ---------- Draw ----------

ODF = " ".join(f'xmlns:{k}="urn:oasis:names:tc:opendocument:xmlns:{v}:1.0"' for k, v in (
    ("office", "office"), ("style", "style"), ("text", "text"), ("table", "table"), ("draw", "drawing"), ("fo", "xsl-fo-compatible"), ("svg", "svg-compatible"))) \
    + ' xmlns:xlink="http://www.w3.org/1999/xlink"'


def look(name, fill="", more=""):
    fill = f'draw:fill="solid" draw:fill-color="{fill}"' if fill else 'draw:fill="none"'
    return f'<style:style style:name="{name}" style:family="graphic" style:parent-style-name="base"><style:graphic-properties {fill} {more}/></style:style>'


def odg(path):
    at = lambda x, y, w, h: f'svg:x="{x}cm" svg:y="{y}cm" svg:width="{w}cm" svg:height="{h}cm"'   # noqa: E731
    say = lambda s: f'<text:p text:style-name="mid">{s}</text:p>'   # noqa: E731
    custom = ('<draw:enhanced-geometry svg:viewBox="0 0 21600 21600" draw:modifiers="5400" draw:text-areas="0 0 21600 21600" '
              'draw:enhanced-path="M ?f0 0 L 21600 0 ?f1 21600 0 21600 Z N"><draw:equation draw:name="f0" draw:formula="$0 "/>'
              '<draw:equation draw:name="f1" draw:formula="right-?f0"/></draw:enhanced-geometry>')
    shapes = [
        f'<draw:rect draw:style-name="red" {at(1, 1, 5, 2)}>{say("Hello")}</draw:rect>',
        f'<draw:ellipse draw:style-name="blue" {at(7, 1, 5, 2)}/>',
        f'<draw:custom-shape draw:style-name="green" {at(13, 1, 5, 2)}>{say("مرحبا")}{custom}</draw:custom-shape>',
        # a quarter turn against the clock about its own corner, then moved
        '<draw:rect draw:style-name="yellow" svg:width="4cm" svg:height="1cm" draw:transform="rotate (1.5707963) translate (2cm 9cm)"/>',
        f'<draw:g><draw:rect draw:style-name="pink" {at(5, 5, 2, 2)}/><draw:g><draw:circle draw:style-name="blue" {at(8, 5, 2, 2)}/></draw:g></draw:g>',
        f'<draw:polygon draw:style-name="green" {at(11, 5, 2, 2)} svg:viewBox="0 0 200 200" draw:points="0,200 200,200 100,0"/>',
        f'<draw:path draw:style-name="red" {at(14, 5, 2, 2)} svg:viewBox="0 0 100 100" svg:d="M0 0h100v100h-100zM30 30h40v40h-40z"/>',
        '<draw:connector draw:style-name="line" draw:type="line" svg:x1="1cm" svg:y1="11cm" svg:x2="9cm" svg:y2="11cm"/>',
        '<draw:connector draw:style-name="line" svg:x1="10cm" svg:y1="10cm" svg:x2="14cm" svg:y2="12cm" svg:viewBox="0 0 4001 2001" svg:d="M10000 10000h3000v2000h1000"/>',
        f'<draw:frame draw:style-name="none" {at(1, 13, 6, 2)}><draw:text-box><text:list text:style-name="dots"><text:list-item><text:p>Point</text:p></text:list-item></text:list></draw:text-box></draw:frame>',
        f'<draw:frame draw:style-name="none" {at(8, 13, 2, 2)}><draw:image xlink:href="Pictures/p.png"/></draw:frame>',
        f'<draw:rect draw:style-name="fade" {at(11, 13, 4, 2)}/>',
        f'<draw:frame draw:style-name="none" {at(1, 16, 8, 2)}><table:table><table:table-column table:number-columns-repeated="2"/><table:table-row>'
        '<table:table-cell table:style-name="cell"><text:p>One</text:p></table:table-cell><table:table-cell><text:p>Two</text:p></table:table-cell></table:table-row></table:table></draw:frame>',
    ]
    styles = (look("red", "#ff0000") + look("blue", "#0000ff") + look("green", "#00ff00") + look("yellow", "#ffff00") + look("pink", "#ff00ff")
              + look("none", more='draw:stroke="none"') + look("line", more='draw:stroke="solid" svg:stroke-width="0.1cm" svg:stroke-color="#008080"')
              + '<style:style style:name="fade" style:family="graphic" style:parent-style-name="base"><style:graphic-properties draw:fill="gradient" draw:fill-gradient-name="g"/></style:style>'
              '<style:style style:name="mid" style:family="paragraph"><style:paragraph-properties fo:text-align="center"/></style:style>'
              '<style:style style:name="cell" style:family="table-cell"><style:graphic-properties draw:fill="solid" draw:fill-color="#ffcc00"/></style:style>'
              '<text:list-style style:name="dots"><text:list-level-style-bullet text:level="1" text:bullet-char="•"><style:list-level-properties text:min-label-width="0.6cm"/></text:list-level-style-bullet></text:list-style>')
    body = f'<office:body><office:drawing><draw:page draw:name="p1" draw:master-page-name="Default">{"".join(shapes)}</draw:page><draw:page draw:name="p2" draw:master-page-name="Default"/></office:drawing></office:body>'
    sheet = ('<office:styles><draw:gradient draw:name="g" draw:style="linear" draw:start-color="#ff0000" draw:end-color="#0000ff" draw:angle="0"/>'
             '<style:style style:name="base" style:family="graphic"><style:graphic-properties draw:stroke="none" draw:textarea-vertical-align="middle"/>'
             '<style:text-properties fo:font-size="12pt" fo:font-family="Arial" style:font-size-complex="12pt" style:font-family-complex="Arial"/></style:style></office:styles>'
             '<office:automatic-styles><style:page-layout style:name="PM"><style:page-layout-properties fo:page-width="20cm" fo:page-height="20cm"/></style:page-layout>'
             + look("foot", "#c0c0c0") + '</office:automatic-styles><office:master-styles><style:master-page style:name="Default" style:page-layout-name="PM">'
             f'<draw:rect draw:style-name="foot" {at(0, 19, 20, 1)}><text:p><text:page-number/></text:p></draw:rect></style:master-page></office:master-styles>')
    kind = "drawing-template" if path.suffix == ".otg" else "drawing"
    pack(path, {"mimetype": "application/vnd.oasis.opendocument." + ("graphics-template" if kind != "drawing" else "graphics"),
                "content.xml": f"<office:document-content {ODF}><office:automatic-styles>{styles}</office:automatic-styles>{body}</office:document-content>",
                "styles.xml": f"<office:document-styles {ODF}>{sheet}</office:document-styles>", "Pictures/p.png": picture()})


def see_odg(doc):
    cm = 72 / 2.54
    check("Draw: two pages", doc.page_count == 2, doc.page_count)
    p = Page(doc, 0)
    spot = lambda x, y: (x * cm, y * cm)   # noqa: E731
    p.colour("a red box", *spot(1.4, 1.4), (255, 0, 0))
    p.word("Hello", *spot(3.5, 2))
    p.colour("a blue ellipse", *spot(9.5, 1.3), (0, 0, 255))
    p.colour("nothing in its corner", *spot(7.1, 1.1), (255, 255, 255))
    p.colour("a shape by formulas", *spot(17.5, 1.2), (0, 255, 0))
    p.colour("its slanted side", *spot(13.2, 1.2), (255, 255, 255))
    p.word("مرحبا", *spot(15.5, 2))
    p.colour("a turned box, above", *spot(2.5, 5.4), (255, 255, 0))
    p.colour("a turned box, nothing beside", *spot(4, 8.5), (255, 255, 255))
    p.colour("a group's box", *spot(6, 6), (255, 0, 255))
    p.colour("a group in a group", *spot(9, 6), (0, 0, 255))
    p.colour("a polygon", *spot(12, 6.6), (0, 255, 0))
    p.colour("beside its peak", *spot(11.2, 5.3), (255, 255, 255))
    p.colour("a path", *spot(14.2, 5.2), (255, 0, 0))
    p.colour("its hole", *spot(15, 6), (255, 255, 255))
    p.colour("a connector", *spot(5, 11), (0, 128, 128))
    p.colour("a connector with a corner", *spot(13, 11), (0, 128, 128))
    p.colour("the way it does not go", *spot(12, 11), (255, 255, 255))
    p.word("Point", *spot(2.4, 14), 16)
    p.word("•", *spot(1.4, 14), 16)
    p.colour("a picture", *spot(9, 14), (200, 30, 160))
    p.colour("a gradient's start", *spot(13, 13.1), (250, 0, 5), 20)
    p.colour("a gradient's end", *spot(13, 14.9), (5, 0, 250), 20)
    p.colour("a table's cell", *spot(4.5, 16.4), (255, 204, 0))
    p.word("One", *spot(1.6, 16.4), 14)
    p.word("Two", *spot(5.6, 16.4), 14)
    p.colour("the master page", *spot(10, 19.5), (192, 192, 192))
    Page(doc, 1).word("2", *spot(.4, 19.5), 14)


def main(argv):
    keep = Path(argv[argv.index("--keep") + 1]) if "--keep" in argv else None
    tmp = keep or Path(tempfile.mkdtemp(prefix="docdraw-"))
    try:
        for name, make, see in (("draw.vsdx", visio, see_visio), ("draw.odg", odg, see_odg), ("draw.otg", odg, see_odg)):
            file = tmp / name
            make(file)
            data, notes = office.pdf_of(file)
            check(f"{name}: nothing left out", not notes, notes)
            doc = pymupdf.open("pdf", data)
            check(f"{name}: no picture of the page in place of its lines", len(doc[0].get_images()) == 1, doc[0].get_images())
            see(doc)
            if keep:
                file.with_suffix(file.suffix + ".pdf").write_bytes(data)
            doc.close()
        for name, data in (("old.vsd", office.OLE + bytes(600)), ("broken.vsdx", b"not a drawing"), ("broken.odg", b"PK")):
            (tmp / name).write_bytes(data)
            try:
                office.pdf_of(tmp / name)
                check(f"{name} is refused", False)
            except office.Refuse as e:
                check(f"{name} is refused in words", len(str(e)) > 20, e)
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL OK' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 1 if fails else 0


raise SystemExit(main(sys.argv[1:]))
