"""Puts the text drawn inside Form XObjects into the page itself, where the editor can edit it.

Many programs draw a page, a table cell or a header as a "form": a small page of its own the page
refers to. Documental's editor edits the page's own text only, so such text showed and could not be
touched. Only forms that hold text are opened,
and only where the page then draws the same: each page is drawn before and after, and left as it was
when they differ. No model, no network.
"""
import re

import numpy as np

USES = {b"Tf": "Font", b"Do": "XObject", b"gs": "ExtGState", b"cs": "ColorSpace", b"CS": "ColorSpace", b"sh": "Shading"}
DEVICE = {b"/DeviceGray", b"/DeviceRGB", b"/DeviceCMYK", b"/Pattern"}
SHOWS = {b"Tj", b"TJ", b"'", b'"'}
CATEGORIES = ("Font", "XObject", "ExtGState", "ColorSpace", "Shading", "Pattern", "Properties")
MOST_BYTES = 30_000_000   # a header repeated over a thousand pages is not copied for ever
DEPTH = 6


def _tokens(data):
    import pdf_normalize_text
    return list(pdf_normalize_text.tokenize(data))


def _entries(text):
    """{"/Name": "value"} of a dictionary's text, its values left as written."""
    out, toks = {}, _tokens(text.encode("latin1", "replace"))
    i = 1 if toks and toks[0][1] == b"<<" else 0
    while i < len(toks) and toks[i][0] == "name":
        name, i = toks[i][1].decode("latin1"), i + 1
        start, depth = i, 0
        while i < len(toks):
            t = toks[i][1]
            if t == b">>" and depth == 0:
                break
            if toks[i][0] == "name" and depth == 0 and i > start:
                break
            depth += (t in (b"<<", b"[")) - (t in (b">>", b"]"))
            i += 1
        out[name] = b" ".join(t for _, t in toks[start:i]).decode("latin1")
    return out


def _value(doc, text):
    """A value's own text, following one reference."""
    m = re.fullmatch(r"(\d+) 0 R", text.strip())
    return doc.xref_object(int(m.group(1)), compressed=True) if m else text


def _resources(doc, xref):
    """{category: {name: value}} of a form or page (a page may have its parent's); None without any."""
    for _ in range(20):
        kind, val = doc.xref_get_key(xref, "Resources")
        if kind != "null":
            top = _entries(_value(doc, val))
            return {c: _entries(_value(doc, top["/" + c])) for c in CATEGORIES if "/" + c in top}
        kind, val = doc.xref_get_key(xref, "Parent")
        if kind != "xref":
            return None
        xref = int(val.split()[0])
    return None


def _ref(value):
    m = re.fullmatch(r"(\d+) 0 R", (value or "").strip())
    return int(m.group(1)) if m else 0


def _is_form(doc, xref):
    return bool(xref) and doc.xref_get_key(xref, "Subtype")[1] == "/Form"


def _holds_text(doc, xref, inherited, known, depth=0):
    """The form shows text, itself or in a form it draws."""
    if xref in known:
        return known[xref]
    known[xref] = False
    toks = _tokens(doc.xref_stream(xref) or b"")
    found = any(k == "op" and t in SHOWS for k, t in toks)
    if not found and depth < DEPTH:
        res = _resources(doc, xref) or inherited
        found = any(_is_form(doc, x) and _holds_text(doc, x, res, known, depth + 1)
                    for x in (_ref(v) for v in res.get("XObject", {}).values()))
    known[xref] = found
    return found


def _plain_state(doc, value):
    """A graphics state that draws a group as its parts would be: whole, normal, no mask."""
    d = _entries(_value(doc, value))
    solid = all(float(d.get(k, "1").split()[0]) >= 1 for k in ("/ca", "/CA") if re.match(r"[\d.]+$", d.get(k, "1")))
    return solid and d.get("/SMask", "/None") == "/None" and d.get("/BM", "/Normal") in ("/Normal", "/Compatible")


def _body(doc, xref, res, own, clip):
    """The form's own drawing as page content, its names led to `res`; None when it must stay a form."""
    if doc.xref_get_key(xref, "OC")[0] != "null" or doc.xref_get_key(xref, "Ref")[0] != "null":
        return None
    mine = _resources(doc, xref)
    if mine and mine.get("Pattern"):
        return None   # a pattern is measured from the form's own corner
    toks = _tokens(doc.xref_stream(xref) or b"")
    if mine and mine.get("ColorSpace") and any(t == b"BI" for _, t in toks):
        return None
    names = {}

    def named(category, name):
        if mine is None:
            return name
        key = (category, name)
        if key not in names:
            value = mine.get(category, {}).get(name.decode("latin1"))
            if value is None:
                names[key] = name
            else:
                there = res.setdefault(category, {})
                same = next((n for n, v in there.items() if v == value), None)
                if same is None:
                    own[0] += 1
                    same = f"/Do{own[0]}"
                    while same in there:
                        own[0] += 1
                        same = f"/Do{own[0]}"
                    there[same] = value
                names[key] = same.encode("latin1")
        return names[key]

    out, operands, level = [], [], 0
    for kind, tok in toks:
        if kind == "raw":
            out.append(tok)
            continue
        if kind != "op" or tok in (b"true", b"false", b"null"):
            operands.append((kind, tok))
            continue
        level += (tok == b"q") - (tok == b"Q")
        if level < 0:
            return None
        if tok in USES and operands:
            at = 0 if tok == b"Tf" else len(operands) - 1
            if operands[at][0] == "name" and operands[at][1] not in (DEVICE if tok in (b"cs", b"CS") else ()):
                operands[at] = ("name", named(USES[tok], operands[at][1]))
        elif tok in (b"BDC", b"DP") and operands:
            if len(operands) == 2 and operands[1][0] == "name":
                operands[1] = ("name", named("Properties", operands[1][1]))
            elif any(t == b"/MCID" for _, t in operands):
                operands, tok = operands[:1], (b"BMC" if tok == b"BDC" else b"MP")   # numbered in the form's own structure
        out.append(b" ".join([t for _, t in operands] + [tok]))
        operands = []
    kind, m = doc.xref_get_key(xref, "Matrix")
    head = [b"q"]
    if kind == "array":
        head.append(m.strip("[] ").encode() + b" cm")
    box = [float(v) for v in doc.xref_get_key(xref, "BBox")[1].strip("[] ").split()]
    if clip and len(box) == 4:
        x0, x1, y0, y1 = min(box[0], box[2]), max(box[0], box[2]), min(box[1], box[3]), max(box[1], box[3])
        head.append(f"{x0:g} {y0:g} {x1 - x0:g} {y1 - y0:g} re W n".encode())
    return b"\n".join(head + out + [b"Q"] * (level + 1))


def _opened(doc, data, res, known, clip):
    """(the page's content with its text forms opened, how many)."""
    own, count = [0], 0
    for _ in range(DEPTH):
        toks, out, operands, again = _tokens(data), [], [], False
        plain, stack = True, []
        for kind, tok in toks:
            if kind == "raw":
                out.append(tok)
                continue
            if kind != "op" or tok in (b"true", b"false", b"null"):
                operands.append(tok)
                continue
            if tok == b"q":
                stack.append(plain)
            elif tok == b"Q" and stack:
                plain = stack.pop()
            elif tok == b"gs" and operands:
                value = res.get("ExtGState", {}).get(operands[-1].decode("latin1"))
                plain = plain and (value is None or _plain_state(doc, value))
            elif tok == b"Do" and operands:
                x = _ref(res.get("XObject", {}).get(operands[-1].decode("latin1")))
                group = x and doc.xref_get_key(x, "Group")[0] != "null"
                if _is_form(doc, x) and (plain or not group) and _holds_text(doc, x, res, known):
                    body = _body(doc, x, res, own, clip)
                    if body is not None and len(data) + len(body) < MOST_BYTES:
                        out.append(body)
                        operands, again, count = [], True, count + 1
                        continue
            out.append(b" ".join(operands + [tok]))
            operands = []
        data = b"\n".join(out + operands)
        if not again:
            break
    return data, count


def _drawn(page):
    pix = page.get_pixmap(dpi=72, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride).astype(np.int16)


def _same(a, b):
    return a.shape == b.shape and (np.abs(a - b) > 40).mean() < 0.00002


def open_text_forms(doc):
    """Open them in every page of `doc`; how many were. Pages have one content stream each."""
    known, total = {}, 0
    for number in range(doc.page_count):
        page = doc[number]
        contents, xref = page.get_contents(), page.xref
        res = _resources(doc, xref)
        if not contents or not res:
            continue
        forms = [x for x in (_ref(v) for v in res.get("XObject", {}).values()) if _is_form(doc, x)]
        if not any(_holds_text(doc, x, res, known) for x in forms):
            continue
        before, data = _drawn(page), doc.xref_stream(contents[0])
        kept = doc.xref_get_key(xref, "Resources")
        # Without the form's edge first: a row the user makes longer is not cut at it.
        for clip in (False, True):
            try:
                merged = {c: dict(v) for c, v in res.items()}
                new, count = _opened(doc, data, merged, known, clip)
                if not count:
                    break
                doc.update_stream(contents[0], new)
                doc.xref_set_key(xref, "Resources", "<<" + "".join(
                    f"/{c}<<{''.join(f'{n} {v} ' for n, v in d.items())}>>" for c, d in merged.items() if d) + "/ProcSet[/PDF/Text/ImageB/ImageC/ImageI]>>")
                same = _same(before, _drawn(doc[number]))
            except Exception:   # a form written oddly: the page stays as it was
                same = False
            if same:
                total += count
                break
            doc.update_stream(contents[0], data)
            doc.xref_set_key(xref, "Resources", kept[1] if kept[0] != "null" else "null")
    return total
