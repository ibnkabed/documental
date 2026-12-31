"""Word and PowerPoint files, one for each thing the document reader finds hard, in Arabic and English:
columns, grouped and nested shapes, text boxes, diagrams, chart kinds, drawings in headers and footers,
tracked changes, right-to-left tables.

Usage: python -X utf8 tests/make_office_cases.py <folder>
"""
import io
import sys
import zipfile
from pathlib import Path

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
      'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" xmlns:wpg="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" '
      'xmlns:dsp="http://schemas.microsoft.com/office/drawing/2008/diagram" mc:Ignorable=""')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
CM = 360000
ARABIC = "وصل القارب إلى الميناء عند الفجر بعد رحلة طويلة، ونزل البحارة يحملون الصناديق إلى المخزن القريب من السوق. "
ENGLISH = "The boat reached the harbour at dawn after a long trip, and the crew carried the boxes to the store near the market. "


def run(text, rtl=False, props=""):
    return f'<w:r><w:rPr>{props}{"<w:rtl/>" if rtl else ""}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def para(inner="", rtl=False, props=""):
    return f'<w:p><w:pPr>{"<w:bidi/>" if rtl else ""}{props}</w:pPr>{inner}</w:p>'


def section(extra="", rtl=False, kind="continuous"):
    return (f'<w:sectPr>{extra if extra.startswith("<w:header") or extra.startswith("<w:footer") else ""}<w:type w:val="{kind}"/><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/>'
            f'{"" if extra.startswith("<w:header") or extra.startswith("<w:footer") else extra}{"<w:bidi/>" if rtl else ""}</w:sectPr>')


def shape(ident, x, y, w, h, geom="rect", fill="DDEEFF", line="1F4E79", text="", rtl=False, tag="wps:wsp", rot=0):
    """A drawn shape; lengths in centimetres."""
    body = f'<wps:txbx><w:txbxContent>{para(run(text, rtl), rtl, chr(60) + "w:jc w:val=" + chr(34) + "center" + chr(34) + "/>")}</w:txbxContent></wps:txbx>' if text else ""
    return (f'<{tag}><wps:cNvPr id="{ident}" name="s{ident}"/><wps:cNvSpPr/><wps:spPr><a:xfrm{f" rot={chr(34)}{rot * 60000}{chr(34)}" if rot else ""}><a:off x="{int(x * CM)}" y="{int(y * CM)}"/>'
            f'<a:ext cx="{int(w * CM)}" cy="{int(h * CM)}"/></a:xfrm><a:prstGeom prst="{geom}"><a:avLst/></a:prstGeom>'
            f'<a:solidFill><a:srgbClr val="{fill}"/></a:solidFill><a:ln w="19050"><a:solidFill><a:srgbClr val="{line}"/></a:solidFill></a:ln></wps:spPr>{body}<wps:bodyPr anchor="ctr"/></{tag}>')


def group(ident, x, y, w, h, inner, child=None, tag="wpg:grpSp"):
    """`child`: the group's inner frame (x, y, w, h) when its own scale differs."""
    cx, cy, cw, ch = child or (x, y, w, h)
    return (f'<{tag}>{f"<wpg:cNvPr id={chr(34)}{ident}{chr(34)} name={chr(34)}g{ident}{chr(34)}/>" if tag == "wpg:grpSp" else ""}<wpg:cNvGrpSpPr/><wpg:grpSpPr><a:xfrm><a:off x="{int(x * CM)}" y="{int(y * CM)}"/><a:ext cx="{int(w * CM)}" cy="{int(h * CM)}"/>'
            f'<a:chOff x="{int(cx * CM)}" y="{int(cy * CM)}"/><a:chExt cx="{int(cw * CM)}" cy="{int(ch * CM)}"/></a:xfrm></wpg:grpSpPr>{inner}</{tag}>')


def drawing(w, h, uri, graphic, ident=1, inline=False, x=0, y=0, behind=0, relative="column", down="paragraph"):
    kind = {"wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape", "wpg": "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup",
            "chart": "http://schemas.openxmlformats.org/drawingml/2006/chart", "dgm": "http://schemas.openxmlformats.org/drawingml/2006/diagram",
            "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture"}[uri]
    tail = f'<wp:docPr id="{ident}" name="d{ident}"/><wp:cNvGraphicFramePr/><a:graphic><a:graphicData uri="{kind}">{graphic}</a:graphicData></a:graphic>'
    size = f'<wp:extent cx="{int(w * CM)}" cy="{int(h * CM)}"/>'
    if inline:
        return f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">{size}{tail}</wp:inline></w:drawing></w:r>'
    return (f'<w:r><w:drawing><wp:anchor distT="0" distB="0" distL="114300" distR="114300" simplePos="0" relativeHeight="{ident + 5}" behindDoc="{behind}" locked="0" layoutInCell="1" allowOverlap="1">'
            f'<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="{relative}"><wp:posOffset>{int(x * CM)}</wp:posOffset></wp:positionH>'
            f'<wp:positionV relativeFrom="{down}"><wp:posOffset>{int(y * CM)}</wp:posOffset></wp:positionV>{size}<wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:{"wrapNone" if behind else "wrapTopAndBottom"}/>{tail}</wp:anchor></w:drawing></w:r>')


def package(out, body, parts=None, rels=(), last=None):
    """`parts`: {name: (content type, bytes)}; `rels`: [(id, kind, target)]."""
    parts = parts or {}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        over = "".join(f'<Override PartName="/{n}" ContentType="{t}"/>' for n, (t, _) in parts.items() if t)
        z.writestr("[Content_Types].xml", f'{HEAD}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   f'<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>{over}</Types>')
        z.writestr("_rels/.rels", f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/></Relationships>')
        links = "".join(f'<Relationship Id="{i}" Type="{k if k.startswith("http") else REL + "/" + k}" Target="{t}"/>' for i, k, t in (("rIdS", "styles", "styles.xml"), *rels))
        z.writestr("word/_rels/document.xml.rels", f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{links}</Relationships>')
        z.writestr("word/styles.xml", f'{HEAD}<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:rPrDefault>'
                   '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style></w:styles>')
        z.writestr("word/document.xml", f'{HEAD}<w:document {NS}><w:body>{body}{last or section(kind="nextPage")}</w:body></w:document>')
        for name, (_, data) in parts.items():
            z.writestr(name, data)


def picture():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (240, 120), (250, 240, 220))
    d = ImageDraw.Draw(img)
    d.ellipse((20, 20, 100, 100), fill=(200, 60, 40))
    d.rectangle((130, 30, 220, 90), fill=(30, 110, 170))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def columns(out, rtl):
    text = ARABIC if rtl else ENGLISH
    name = ("العنوان الرئيس", "الخاتمة بعد الأعمدة") if rtl else ("Main title", "Closing after the columns")
    many = "".join(para(run(f"{i + 1}. " + text * 2, rtl), rtl) for i in range(6))
    broken = para(run("BREAK1 " + text, rtl), rtl) + '<w:p><w:r><w:br w:type="column"/></w:r></w:p>' + para(run("BREAK2 " + text, rtl), rtl)
    body = para(run(name[0], rtl, '<w:b/><w:bCs/><w:sz w:val="36"/><w:szCs w:val="36"/>'), rtl, section(rtl=rtl)) + many
    body += para(run("TWOEND", rtl), rtl, section('<w:cols w:num="2" w:space="567" w:sep="1"/>', rtl))
    body += "".join(para(run(text, rtl), rtl) for _ in range(6)) + para(run("THREEEND", rtl), rtl, section('<w:cols w:num="3" w:space="425"/>', rtl))
    body += broken + para("", rtl, section('<w:cols w:num="2" w:space="400" w:equalWidth="0"><w:col w:w="2800" w:space="400"/><w:col w:w="5826"/></w:cols>', rtl))
    package(out, body + para(run(name[1], rtl), rtl), last=section('<w:cols w:space="708"/>', rtl))


def shapes(out, rtl):
    t = ("الأول", "الثاني", "الثالث", "الداخلي", "العميق") if rtl else ("First", "Second", "Third", "Inner", "Deep")
    deep = group(30, 0.2, 0.2, 3, 2, shape(31, 0, 0, 6, 4, "ellipse", "FFE699", text=t[4], rtl=rtl), (0, 0, 6, 4))
    nested = group(20, 9, 0.5, 5, 4, shape(21, 0, 0, 5, 4, "roundRect", "E2EFDA") + shape(22, 0.4, 2.6, 4.2, 1, "rect", "FFFFFF", text=t[3], rtl=rtl) + deep, (0, 0, 5, 4))
    inner = shape(11, 0, 0, 4, 1.6, "rect", text=t[0], rtl=rtl) + shape(12, 0, 3, 4, 1.6, "ellipse", "FCE4D6", text=t[1], rtl=rtl)
    inner += shape(13, 1.9, 1.7, 0.4, 1.2, "downArrow", "1F4E79") + nested
    one = drawing(15, 5, "wpg", group(10, 0, 0, 15, 5, inner, tag="wpg:wgp"), 1)
    two = drawing(4, 3, "wps", shape(40, 0, 0, 4, 3, "star5", "FFD966", tag="wps:wsp"), 2, x=1, y=0.3)
    turned = drawing(5, 1.6, "wps", shape(41, 0, 0, 5, 1.6, "rect", "D9D2E9", text=t[2], rtl=rtl, rot=30), 3, x=8, y=1)
    text = ARABIC if rtl else ENGLISH
    package(out, para(run("START " + text, rtl), rtl) + para(one, rtl) + para(run("MIDDLE " + text, rtl), rtl) + para(two + turned, rtl) + para(run("FINISH " + text, rtl), rtl), last=section(rtl=rtl, kind="nextPage"))


def boxes(out, rtl):
    text = ARABIC if rtl else ENGLISH
    t = ("ملاحظة في صندوق", "صندوق على الهامش") if rtl else ("Note in a box", "Box at the side")
    first = shape(1, 0, 0, 6, 2.4, text=t[0], rtl=rtl)
    side = shape(2, 0, 0, 5, 3, fill="FFF2CC", text=t[1], rtl=rtl)
    choice = drawing(6, 2.4, "wps", first, 1, x=5)
    vml = ('<w:r><w:pict xmlns:v="urn:schemas-microsoft-com:vml"><v:rect style="position:absolute;margin-left:0;margin-top:0;width:170pt;height:68pt" fillcolor="#ddeeff"><v:textbox><w:txbxContent>'
           + para(run("OLDBOX", False)) + "</w:txbxContent></v:textbox></v:rect></w:pict></w:r>")
    alternate = f'<w:r><mc:AlternateContent><mc:Choice Requires="wps">{choice[5:-6]}</mc:Choice><mc:Fallback>{vml[5:-6]}</mc:Fallback></mc:AlternateContent></w:r>'
    around = drawing(5, 3, "wps", side, 2, x=0, y=0).replace("<wp:wrapTopAndBottom/>", '<wp:wrapSquare wrapText="bothSides"/>')
    inline = drawing(5, 2, "wps", shape(3, 0, 0, 5, 2, "roundRect", "E2EFDA", text="INLINEBOX"), 3, inline=True)
    package(out, para(run("START " + text, rtl), rtl) + para(alternate, rtl) + para(around + run(text * 5, rtl), rtl) + para(inline, rtl) + para(run("FINISH", rtl), rtl),
            last=section(rtl=rtl, kind="nextPage"))


def changes(out, rtl):
    who = 'w:id="{}" w:author="A" w:date="2031-01-01T00:00:00Z"'
    ins, gone = ("المضاف", "المحذوف") if rtl else ("inserted", "removed")
    line = para(run("KEPT ", rtl) + f'<w:ins {who.format(1)}>{run(ins + " ", rtl)}</w:ins><w:del {who.format(2)}><w:r><w:delText xml:space="preserve">{gone} </w:delText></w:r></w:del>' + run("AFTER", rtl), rtl)
    moved = para(f'<w:moveFrom {who.format(3)}>{run("MOVEDAWAY")}</w:moveFrom>' + run("STAYS", rtl), rtl) + para(f'<w:moveTo {who.format(4)}>{run("MOVEDHERE")}</w:moveTo>', rtl)
    lost = f'<w:p><w:pPr><w:rPr><w:del {who.format(5)}/></w:rPr></w:pPr><w:del {who.format(6)}><w:r><w:delText>WHOLELINE</w:delText></w:r></w:del></w:p>'
    row = f'<w:tr><w:trPr><w:del {who.format(7)}/></w:trPr><w:tc><w:p><w:del {who.format(8)}><w:r><w:delText>DELETEDROW</w:delText></w:r></w:del></w:p></w:tc></w:tr>'
    border = "".join(f'<w:{s} w:val="single" w:sz="4" w:color="000000"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    table = f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="dxa"/><w:tblBorders>{border}</w:tblBorders></w:tblPr><w:tblGrid><w:gridCol w:w="5000"/></w:tblGrid><w:tr><w:tc>{para(run("LIVEROW"))}</w:tc></w:tr>{row}</w:tbl>'
    package(out, line + moved + lost + table + para(run("FINISH", rtl), rtl), last=section(rtl=rtl, kind="nextPage"))


def table(out, rtl):
    border = "".join(f'<w:{s} w:val="single" w:sz="6" w:color="1F4E79"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    words = (("البند", "العدد", "السعر"), ("حبال", "48", "12.5"), ("مصابيح", "7", "30")) if rtl else (("Item", "Count", "Price"), ("Ropes", "48", "12.5"), ("Lamps", "7", "30"))
    cell = '<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{more}</w:tcPr>{body}</w:tc>'
    wide = (4000, 2500, 1500)
    rows = "<w:tr>" + cell.format(w=8000, more='<w:gridSpan w:val="3"/><w:shd w:val="clear" w:color="auto" w:fill="DDEBF7"/>', body=para(run("WHOLE", rtl), rtl)) + "</w:tr>"
    for n, r in enumerate(words):
        rows += "<w:tr>" + "".join(cell.format(w=w, more='<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>' if not n else "", body=para(run(t, rtl), rtl)) for w, t in zip(wide, r, strict=True)) + "</w:tr>"
    rows += "<w:tr>" + cell.format(w=4000, more='<w:vMerge w:val="restart"/><w:vAlign w:val="center"/>', body=para(run("TALL", rtl), rtl)) + cell.format(w=2500, more="", body=para(run("a1"))) + cell.format(w=1500, more="", body=para(run("b1"))) + "</w:tr>"
    rows += "<w:tr>" + cell.format(w=4000, more="<w:vMerge/>", body=para()) + cell.format(w=2500, more="", body=para(run("a2"))) + cell.format(w=1500, more="", body=para(run("b2"))) + "</w:tr>"
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in wide)
    tbl = f'<w:tbl><w:tblPr>{"<w:bidiVisual/>" if rtl else ""}<w:tblW w:w="8000" w:type="dxa"/><w:tblBorders>{border}</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{rows}</w:tbl>'
    package(out, para(run("START", rtl), rtl) + tbl + para(run("FINISH", rtl), rtl), last=section(rtl=rtl, kind="nextPage"))


def headers(out, rtl):
    text = ("شركة الميناء", "رسم التذييل") if rtl else ("Harbour company", "Footer drawing")
    pic = ('<pic:pic><pic:nvPicPr><pic:cNvPr id="1" name="p"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rIdP"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
           f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{3 * CM}" cy="{int(1.5 * CM)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>')
    band = shape(1, 0, 0, 8, 1, fill="1F4E79", text="", rtl=rtl)
    top = para(drawing(3, 1.5, "pic", pic, 1, x=0, y=0, behind=1) + drawing(6, 1, "wps", shape(3, 0, 0, 6, 1, fill="E2EFDA", text=text[0], rtl=rtl), 2, x=9, y=0, behind=1), rtl)
    both = group(5, 0, 0, 12, 1.4, shape(6, 0, 0, 5, 1.4, "roundRect", "FCE4D6", text=text[1], rtl=rtl) + shape(7, 6, 0.4, 5, 0.6, "rightArrow", "C00000"), tag="wpg:wgp")
    foot = para(drawing(12, 1.4, "wpg", both, 3, x=1, y=0, behind=1), rtl) + para(run("PAGE ") + '<w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple>', rtl)
    link = f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdP" Type="{REL}/image" Target="media/p.png"/></Relationships>'
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    parts = {"word/header1.xml": (kind + "header+xml", f"{HEAD}<w:hdr {NS}>{top}</w:hdr>"), "word/footer1.xml": (kind + "footer+xml", f"{HEAD}<w:ftr {NS}>{foot}</w:ftr>"),
             "word/_rels/header1.xml.rels": (None, link), "word/media/p.png": (None, picture())}
    del band
    body = "".join(para(run((ARABIC if rtl else ENGLISH) * 3, rtl), rtl) for _ in range(14))
    package(out, body, parts, (("rIdH", "header", "header1.xml"), ("rIdF", "footer", "footer1.xml")),
            last=section('<w:headerReference w:type="default" r:id="rIdH"/><w:footerReference w:type="default" r:id="rIdF"/>', rtl, "nextPage"))


def smartart(out, rtl):
    t = ("جمع", "فرز", "نقل") if rtl else ("Collect", "Sort", "Ship")

    def step(i, x, text, geom="roundRect", fill="4472C4"):
        words = f'<dsp:txBody><a:bodyPr anchor="ctr"/><a:lstStyle/><a:p><a:pPr algn="ctr"{" rtl=" + chr(34) + "1" + chr(34) if rtl else ""}/><a:r><a:rPr sz="1600"><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill></a:rPr><a:t>{text}</a:t></a:r></a:p></dsp:txBody>' if text else ""
        return (f'<dsp:sp modelId="{{0000000{i}-0000-0000-0000-000000000000}}"><dsp:nvSpPr><dsp:cNvPr id="0" name=""/><dsp:cNvSpPr/></dsp:nvSpPr><dsp:spPr><a:xfrm><a:off x="{int(x * CM)}" y="{CM}"/><a:ext cx="{int((3.6 if text else 0.9) * CM)}" cy="{2 * CM}"/></a:xfrm>'
                f'<a:prstGeom prst="{geom}"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="{fill}"/></a:solidFill></dsp:spPr>{words}</dsp:sp>')
    art = f'{HEAD}<dsp:drawing {NS}><dsp:spTree><dsp:nvGrpSpPr><dsp:cNvPr id="0" name=""/><dsp:cNvGrpSpPr/></dsp:nvGrpSpPr><dsp:grpSpPr/>' + step(1, 0, t[0]) + step(2, 3.9, "", "rightArrow", "A5A5A5") + step(3, 5.1, t[1]) + step(4, 9, "", "rightArrow", "A5A5A5") + step(5, 10.2, t[2]) + "</dsp:spTree></dsp:drawing>"
    points = '<dgm:pt modelId="1" type="doc"/>' + "".join(f'<dgm:pt modelId="{n + 2}"><dgm:prSet/><dgm:spPr/><dgm:t><a:bodyPr/><a:p><a:r><a:t>{x}</a:t></a:r></a:p></dgm:t></dgm:pt>' for n, x in enumerate(t))
    links = "".join(f'<dgm:cxn modelId="{n + 10}" srcId="1" destId="{n + 2}" srcOrd="{n}" destOrd="0"/>' for n in range(3))
    data = (f'{HEAD}<dgm:dataModel {NS}><dgm:ptLst>{points}</dgm:ptLst><dgm:cxnLst>{links}</dgm:cxnLst><dgm:bg/><dgm:whole/><a:extLst><a:ext uri="http://schemas.microsoft.com/office/drawing/2008/diagram">'
            '<dsp:dataModelExt relId="rIdW" minVer="http://schemas.openxmlformats.org/drawingml/2006/diagram"/></a:ext></a:extLst></dgm:dataModel>')
    kind = "application/vnd.openxmlformats-officedocument.drawingml."
    parts = {"word/diagrams/data1.xml": (kind + "diagramData+xml", data), "word/diagrams/drawing1.xml": ("application/vnd.ms-office.drawingml.diagramDrawing+xml", art),
             "word/diagrams/layout1.xml": (kind + "diagramLayout+xml", f'{HEAD}<dgm:layoutDef {NS} uniqueId="x"><dgm:layoutNode/></dgm:layoutDef>'),
             "word/diagrams/quickStyle1.xml": (kind + "diagramStyle+xml", f'{HEAD}<dgm:styleDef {NS} uniqueId="x"/>'), "word/diagrams/colors1.xml": (kind + "diagramColors+xml", f'{HEAD}<dgm:colorsDef {NS} uniqueId="x"/>')}
    rels = (("rIdD", "diagramData", "diagrams/data1.xml"), ("rIdL", "diagramLayout", "diagrams/layout1.xml"), ("rIdQ", "diagramQuickStyle", "diagrams/quickStyle1.xml"),
            ("rIdC", "diagramColors", "diagrams/colors1.xml"), ("rIdW", "http://schemas.microsoft.com/office/2007/relationships/diagramDrawing", "diagrams/drawing1.xml"))
    frame = drawing(14, 4, "dgm", '<dgm:relIds r:dm="rIdD" r:lo="rIdL" r:qs="rIdQ" r:cs="rIdC"/>', 1, inline=True)
    # the same diagram in the header: Word writes the same parts again beside the header
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    parts["word/header1.xml"] = (kind + "header+xml", f"{HEAD}<w:hdr {NS}>{para(frame, rtl)}</w:hdr>")
    parts["word/_rels/header1.xml.rels"] = (None, f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
        f'<Relationship Id="{i}" Type="{k if k.startswith("http") else REL + "/" + k}" Target="{t_}"/>' for i, k, t_ in rels) + "</Relationships>")
    package(out, para(run("START", rtl), rtl) + para(frame, rtl) + para(run("FINISH", rtl), rtl), parts, (*rels, ("rIdH", "header", "header1.xml")),
            last=section('<w:headerReference w:type="default" r:id="rIdH"/>', rtl, "nextPage").replace('w:top="1440"', 'w:top="3600"'))


KINDS = ("COLUMN_CLUSTERED", "COLUMN_STACKED", "COLUMN_STACKED_100", "BAR_CLUSTERED", "BAR_STACKED", "LINE_MARKERS", "PIE", "PIE_EXPLODED", "DOUGHNUT", "AREA", "AREA_STACKED",
         "RADAR_MARKERS", "RADAR_FILLED", "XY_SCATTER", "XY_SCATTER_LINES", "BUBBLE", "THREE_D_COLUMN", "THREE_D_PIE", "STOCK", "SURFACE", "COMBO", "OF_PIE")


def chart_xml(kind, rtl):
    """A chart's own part, as python-pptx writes it, or by hand for the kinds it has not."""
    from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData
    from pptx.chart.xmlwriter import ChartXmlWriter
    from pptx.enum.chart import XL_CHART_TYPE
    names, series = (("يناير", "فبراير", "مارس", "أبريل"), ("المبيعات", "المصروفات")) if rtl else (("Jan", "Feb", "Mar", "Apr"), ("Sales", "Costs"))
    if kind.startswith("XY"):
        data = XyChartData()
        for n, s in enumerate(series):
            one = data.add_series(s)
            for x, y in ((1, 3), (2, 5), (4, 4), (6, 8)):
                one.add_data_point(x + n * 0.5, y - n)
    elif kind == "BUBBLE":
        data = BubbleChartData()
        one = data.add_series(series[0])
        for p in ((1, 3, 4), (3, 6, 9), (5, 4, 2)):
            one.add_data_point(*p)
    else:
        data = CategoryChartData()
        data.categories = names
        for n, s in enumerate(series[:1] if "PIE" in kind or kind == "DOUGHNUT" else series if kind != "STOCK" else ("High", "Low", "Close")):
            data.add_series(s, [(12, 19, 7, 15), (8, 11, 9, 6), (10, 14, 8, 12)][n])
    base = {"STOCK": "LINE_MARKERS", "SURFACE": "AREA", "COMBO": "COLUMN_CLUSTERED", "OF_PIE": "PIE", "THREE_D_COLUMN": "COLUMN_CLUSTERED", "THREE_D_PIE": "PIE"}.get(kind, kind)
    xml = str(ChartXmlWriter(getattr(XL_CHART_TYPE, base), data).xml)
    import re
    if kind == "STOCK":
        xml = re.sub(r"<c:lineChart>\s*<c:grouping[^>]*/>\s*(<c:varyColors[^>]*/>)?", "<c:stockChart>", xml).replace("</c:lineChart>", "</c:stockChart>")
        xml = re.sub(r"<c:marker val=\"1\"/>\s*(?=<c:axId)", "<c:hiLowLines/>", xml)
    elif kind == "SURFACE":
        xml = re.sub(r"<c:areaChart>.*?(?=<c:ser>)", "<c:surfaceChart><c:wireframe val=\"0\"/>", xml, flags=re.S).replace("</c:areaChart>", "</c:surfaceChart>")
        xml = re.sub(r"<c:dLbls>.*?</c:dLbls>", "", xml, flags=re.S)
    elif kind == "OF_PIE":
        xml = xml.replace("<c:pieChart>", '<c:ofPieChart><c:ofPieType val="pie"/>').replace("</c:pieChart>", '<c:splitType val="pos"/><c:splitPos val="2"/></c:ofPieChart>')
        xml = re.sub(r"<c:firstSliceAng[^>]*/>", "", xml)
    elif kind.startswith("THREE_D"):
        name = "barChart" if "COLUMN" in kind else "pieChart"
        three = "bar3DChart" if "COLUMN" in kind else "pie3DChart"
        xml = xml.replace(f"<c:{name}>", f"<c:{three}>").replace(f"</c:{name}>", f"</c:{three}>").replace("<c:plotArea>", '<c:view3D><c:rotX val="15"/><c:rotY val="20"/></c:view3D><c:plotArea>', 1)
        xml = re.sub(r"<c:overlap[^>]*/>|<c:firstSliceAng[^>]*/>", "", xml)
    elif kind == "COMBO":
        ser = list(re.finditer(r"<c:ser>.*?</c:ser>", xml, re.S))[1]
        axes = "".join(re.findall(r"<c:axId[^>]*/>", xml)[:2])
        moved = re.sub(r"<c:invertIfNegative[^>]*/>", '<c:marker><c:symbol val="circle"/></c:marker>', ser[0])
        xml = xml.replace(ser[0], "").replace("</c:barChart>", f'</c:barChart><c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{moved}<c:marker val="1"/>{axes}</c:lineChart>', 1)
    title = f'<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r><a:t>{kind.replace("_", "")}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/>'
    xml = re.sub(r"<c:autoTitleDeleted[^>]*/>", "", xml)
    return re.sub(r"<c:chart>\s*", "<c:chart>" + title, xml, count=1).replace("<c:plotVisOnly", '<c:legend><c:legendPos val="b"/><c:overlay val="0"/></c:legend><c:plotVisOnly' if "<c:legend>" not in xml else "<c:plotVisOnly")


def charts(out, rtl):
    parts, rels, body = {}, [], ""
    for n, kind in enumerate(KINDS):
        parts[f"word/charts/chart{n}.xml"] = ("application/vnd.openxmlformats-officedocument.drawingml.chart+xml", chart_xml(kind, rtl))
        rels.append((f"rIdK{n}", "chart", f"charts/chart{n}.xml"))
        body += para(drawing(14, 7, "chart", f'<c:chart r:id="rIdK{n}"/>', n + 1, inline=True), rtl)
    package(out, body, parts, rels, last=section(rtl=rtl, kind="nextPage"))


def slides(out, rtl):
    """Groups inside groups, turned and mirrored, and lines that join shapes."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.util import Cm
    pres = Presentation()
    s = pres.slides.add_slide(pres.slide_layouts[6])
    t = ("المكتب", "المخزن", "الفرع") if rtl else ("Office", "Store", "Branch")
    outer = s.shapes.add_group_shape()
    one = outer.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Cm(2), Cm(2), Cm(5), Cm(2))
    one.text_frame.text = t[0]
    inner = outer.shapes.add_group_shape()
    two = inner.shapes.add_shape(MSO_SHAPE.OVAL, Cm(10), Cm(2), Cm(5), Cm(3))
    two.text_frame.text = t[1]
    deep = inner.shapes.add_group_shape()
    three = deep.shapes.add_shape(MSO_SHAPE.PENTAGON, Cm(10), Cm(7), Cm(6), Cm(2))
    three.text_frame.text = t[2]
    three.fill.solid()
    three.fill.fore_color.rgb = RGBColor(192, 80, 30)
    inner.rotation = 15
    line = s.shapes.add_connector(MSO_CONNECTOR.ELBOW, Cm(4), Cm(5), Cm(9), Cm(12))
    line.line.width = Cm(0.1)
    outer.width, outer.height = int(outer.width * 1.2), int(outer.height * 1.2)
    pres.save(out)


CASES = {"columns": columns, "shapes": shapes, "boxes": boxes, "changes": changes, "table": table, "headers": headers, "smartart": smartart, "charts": charts}


def make(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for rtl in (False, True):
        for name, build in CASES.items():
            f = folder / f"{name}-{'ar' if rtl else 'en'}.docx"
            build(f, rtl)
            out.append(f)
        slides(folder / f"slides-{'ar' if rtl else 'en'}.pptx", rtl)
        out.append(folder / f"slides-{'ar' if rtl else 'en'}.pptx")
    return out


if __name__ == "__main__":
    for made in make(sys.argv[1]):
        print("made", made.name)
