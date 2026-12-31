"""Make the papers the window is checked and photographed with: invented, and safe to show anyone.

Usage: python -X utf8 tests/run.py "demo_files <folder>"
"""
import sys
from pathlib import Path

import docx
import pymupdf
from docx.shared import Pt, RGBColor
from PIL import Image, ImageDraw

CSS = """body{font-family:sans-serif;color:#22303c} h1{color:#1c6b4a;font-size:24px;margin:0} h2{color:#1c6b4a;font-size:14px}
p,td,th{font-size:11px;line-height:1.45} table{border-collapse:collapse;width:100%} td,th{border:1px solid #b9c7c0;padding:5px 8px} th{background-color:#e3efe9;text-align:left}"""
REPORT = [
    """<h1>Harbour Garden</h1><p>Spring report for the volunteers</p>
<h2>What we did</h2><p>Forty-two people planted the new terrace beside the old lighthouse. The path is open again, and the pond holds
water for the first time in three years. Thank you to everyone who carried stones in the rain.</p>
<h2>What it cost</h2><table><tr><th>Item</th><th>Planned</th><th>Spent</th></tr><tr><td>Soil and gravel</td><td>1,200</td><td>1,135</td></tr>
<tr><td>Young trees</td><td>860</td><td>905</td></tr><tr><td>Tools</td><td>340</td><td>298</td></tr><tr><td><b>Total</b></td><td><b>2,400</b></td><td><b>2,338</b></td></tr></table>
<h2>Next season</h2><p>We will build a small greenhouse, label the herbs and open the garden to schools every Tuesday morning.
If you can spare an hour a week, write your name on the board by the gate.</p>""",
    """<h1>Planting plan</h1><p>North bed: lavender, rosemary and thyme.</p><p>South bed: tomatoes and beans, watered twice a week.</p>
<p>The apple trees need four metres between them, so only six fit along the wall.</p>""",
]
ARABIC = """<div dir="rtl"><h1>حديقة الميناء</h1><p>تقرير الربيع للمتطوعين</p><h2>ما أنجزناه</h2><p>زرع اثنان وأربعون شخصًا المدرّج الجديد بجانب المنارة القديمة،
وفُتح الممر من جديد، وامتلأت البركة بالماء لأول مرة منذ ثلاث سنوات.</p><h2>الموسم القادم</h2><p>سنبني بيتًا زجاجيًا صغيرًا، ونكتب أسماء الأعشاب،
ونفتح الحديقة للمدارس صباح كل ثلاثاء.</p></div>"""


def pdf(pages, out):
    story = pymupdf.open()
    for page in pages:
        p = story.new_page(width=595, height=842)
        p.insert_htmlbox(pymupdf.Rect(56, 60, 539, 780), page, css=CSS)
    story.save(out, garbage=3, deflate=True)


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    pdf(REPORT, out / "Harbour Garden report.pdf")
    pdf([ARABIC], out / "تقرير الحديقة.pdf")
    d = docx.Document()
    d.styles["Normal"].font.name = "Arial"
    d.styles["Normal"].font.size = Pt(11)
    head = d.add_heading("Letter to the volunteers", 1)
    head.runs[0].font.color.rgb = RGBColor(0x1C, 0x6B, 0x4A)
    d.add_paragraph("Dear friends,")
    d.add_paragraph("The garden opens on the first Saturday of April at nine in the morning. Bring gloves and something warm to drink.")
    t = d.add_table(rows=1, cols=2, style="Table Grid")
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Task", "Who"
    for a, b in (("Watering", "Lina and Omar"), ("The gate", "Maya"), ("Tea", "Everyone")):
        cells = t.add_row().cells
        cells[0].text, cells[1].text = a, b
    d.save(out / "Letter.docx")
    im = Image.new("RGB", (1200, 800), "#bfe3f5")
    draw = ImageDraw.Draw(im)
    draw.ellipse((880, 90, 1040, 250), fill="#ffd45e")
    draw.polygon([(0, 560), (330, 260), (640, 560)], fill="#5b9a7a")
    draw.polygon([(360, 560), (760, 180), (1200, 560)], fill="#3f7f61")
    draw.rectangle((0, 555, 1200, 800), fill="#2c6fa8")
    im.save(out / "Harbour.png")
    print("\n".join(sorted(f.name for f in out.iterdir())))


if __name__ == "__main__":
    main()
