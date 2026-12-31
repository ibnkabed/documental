"""pdf_shrink.py: a file grown by whole fonts goes back to size, and nothing else changes
(a 367 KB paper came out of the app at 6 MB). No model, no network.

Usage: python -X utf8 tests/run.py test_shrink
"""
import sys
from pathlib import Path

import pymupdf

import pdf_shrink

FONTS = Path("C:/Windows/Fonts")


def paper(faces=("arial.ttf", "calibri.ttf"), mark=False, unused=False):
    """A page of text in whole Windows fonts, as Gradal's papers and the editor's edits embed them."""
    doc = pymupdf.open()
    page = doc.new_page()
    for i, face in enumerate(faces):
        page.insert_font(fontname=f"PCFull{i}", fontfile=str(FONTS / face))
        page.insert_text((72, 100 + 40 * i), "The students buried the time capsule 2015", fontname=f"PCFull{i}", fontsize=14)
    if unused:
        page.insert_font(fontname="PCFull9", fontfile=str(FONTS / "times.ttf"))
    if mark:
        for f in page.get_fonts():
            doc.xref_set_key(pdf_shrink.parts(doc, f[0])[2], "PCFullFont", "true")
    return doc


def fonts(data):
    doc = pymupdf.open(stream=data, filetype="pdf")
    return doc, {f[4]: f for f in doc[0].get_fonts()}


def test_whole_fonts_are_cut():
    data = paper().tobytes(garbage=3, deflate=True)
    small = pdf_shrink.shrink(data)
    assert small and len(small) < len(data) / 8, (len(data), len(small or b""))
    a, b = pymupdf.open(stream=data, filetype="pdf"), pymupdf.open(stream=small, filetype="pdf")
    assert a[0].get_text() == b[0].get_text()
    assert a[0].get_pixmap(dpi=150).samples == b[0].get_pixmap(dpi=150).samples


def test_a_cut_font_tells_which_letters_it_has():
    """the editor types a letter the font lost from the machine's own face only when the font
    says it lost it, and only when its program has a character map to match by."""
    import io
    from fontTools.ttLib import TTFont
    doc, by = fonts(pdf_shrink.shrink(paper().tobytes(garbage=3, deflate=True)))
    xref, name = by["PCFull0"][0], by["PCFull0"][3]
    assert pdf_shrink.TAG.match(name) and name.endswith("+ArialMT"), name
    letters = {chr(int(u, 16)) for u in pdf_shrink.unicode_map(doc.xref_stream(pdf_shrink.ref(doc, xref, "ToUnicode"))).values()}
    assert "s" in letters and "Q" not in letters and "z" not in letters, sorted(letters)
    cmap = TTFont(io.BytesIO(doc.extract_font(xref)[3])).getBestCmap()
    assert ord("s") in cmap and ord("Q") not in cmap


def test_an_unused_face_goes_and_a_used_one_stays():
    doc, by = fonts(pdf_shrink.shrink(paper(mark=True, unused=True).tobytes(garbage=3, deflate=True)))
    assert set(by) == {"PCFull0", "PCFull1"}, set(by)


def test_a_face_this_machine_lacks_stays_whole():
    real = pdf_shrink.windows_faces
    pdf_shrink.windows_faces = lambda: set()
    try:
        assert pdf_shrink.shrink(paper().tobytes(garbage=3, deflate=True)) is None
    finally:
        pdf_shrink.windows_faces = real


def test_signed_encrypted_and_forms_keep_their_fonts():
    data = paper().tobytes(garbage=3, deflate=True)
    assert pdf_shrink.shrink(data + b"\n%/ByteRange") is None
    locked = paper().tobytes(garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    assert pdf_shrink.shrink(locked) is None
    doc = paper()
    w = pymupdf.Widget()
    w.field_name, w.field_type, w.rect = "name", pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.Rect(72, 300, 300, 330)
    doc[0].add_widget(w)
    out = pdf_shrink.shrink(doc.tobytes(garbage=3, deflate=True))
    if out:
        again, by = fonts(out)
        assert len(again.extract_font(by["PCFull0"][0])[3]) > 500_000


def test_a_result_that_differs_is_refused():
    real = pdf_shrink.cut_fonts

    def spoil(doc):
        cut = real(doc)
        doc[0].draw_rect(pymupdf.Rect(72, 90, 80, 100), fill=(0, 0, 0))
        return cut
    pdf_shrink.cut_fonts = spoil
    try:
        assert pdf_shrink.shrink(paper().tobytes(garbage=3, deflate=True)) is None
    finally:
        pdf_shrink.cut_fonts = real


if __name__ == "__main__":
    pymupdf.TOOLS.mupdf_display_errors(False)
    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:
                bad += 1
                print("FAIL", name, type(e).__name__, e)
    print("OK" if not bad else f"{bad} failed")
    sys.exit(1 if bad else 0)
