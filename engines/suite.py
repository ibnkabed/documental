"""The door between Documental and its Python engines: the window calls `call(name, args,
tell)` on a thread of its own, args and answer in JSON, `tell(line)` for each line an engine prints.

An engine prints as it always did: "STAGE: <step>", "WARN: <note>", "-> <file it wrote>", and ends with
sys.exit(message) when it cannot do its work. One engine works at a time; small questions pass by.
"""
import contextvars
import ctypes
import importlib
import json
import os
import runpy
import sys
import threading
import traceback
from pathlib import Path

import places
import words
from words import comma, say

HERE = Path(__file__).resolve().parent
HOME = HERE.parent
WORK = threading.Lock()          # one engine at a time
TELL = contextvars.ContextVar("tell", default=None)
TASKS = {}
MAKING = {"run", "convert", "view_document", "editable", "save_document", "dictate", "improve", "check_file", "picture_change"}   # what "stop" stops
maker = None                     # the thread making something now


class Stopped(BaseException):
    """The user stopped the work (not an Exception, so no engine swallows it)."""


class Voice:
    """Standard output of the engines: each whole line goes to whoever called."""
    encoding = "utf-8"
    errors = "replace"

    def __init__(self, error=False):
        self.error = error
        self.rest = threading.local()

    def write(self, text):
        have = getattr(self.rest, "text", "") + str(text)
        *lines, self.rest.text = have.split("\n")
        tell = TELL.get()
        for line in lines:
            if tell and not self.error:
                tell(line)
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False

    def reconfigure(self, **_):
        pass


def task(work):
    TASKS[work.__name__] = work
    return work


def _plain(value):
    """numpy's numbers and lists, and paths, as the window reads them."""
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"{type(value).__name__} cannot go to the window")


def told(text):
    """A note or an error as the user reads it: the sentences kept bare in the engines are translated here."""
    return say(text.lstrip("!"))


def of_the_file(e):
    """What to say when the fault is in the user's file and not in the program, or None."""
    kind = type(e).__name__
    if kind == "EmptyFileError":
        return say("The file is empty")
    if kind in ("FileDataError", "UnidentifiedImageError") or (isinstance(e, OSError) and "truncated" in str(e)):
        return say("The file is damaged or is not the type its name says")
    if isinstance(e, PermissionError):
        return say("The file, or the place to save it, is locked; close it in other programs and try again")
    return None


def call(name, args, tell, language="en"):
    words.language = language
    sys.stdout, sys.stderr = VOICE, WRONG
    said = []

    def heard(line):
        said.append(line)
        tell(line)
    global maker
    token = TELL.set(heard)
    try:
        if name in MAKING:
            maker = threading.get_ident()
        return json.dumps({"value": TASKS[name](**json.loads(args))}, ensure_ascii=False, default=_plain)
    except SystemExit as e:
        if e.code in (None, 0):
            return json.dumps({"value": None})
        return json.dumps({"error": told(str(e.code))}, ensure_ascii=False)
    except Stopped:
        return json.dumps({"error": "stopped"})
    except MemoryError:
        return json.dumps({"error": say("There is not enough free memory; close some programs and try again")}, ensure_ascii=False)
    except BaseException as e:   # noqa: BLE001 - the window shows it, whatever it is
        if said_of_file := of_the_file(e):
            return json.dumps({"error": said_of_file}, ensure_ascii=False)
        note(traceback.format_exc())
        return json.dumps({"error": say("An internal fault; its detail is in faults.txt ({0}: {1})", type(e).__name__, e)}, ensure_ascii=False)
    finally:
        if name in MAKING:
            maker = None
        TELL.reset(token)


VOICE, WRONG = Voice(), Voice(error=True)


data_dir = places.data_dir


def note(text):
    """The last faults, for whoever fixes them; never a file's contents."""
    try:
        f = data_dir() / "faults.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        old = f.read_text(encoding="utf-8")[-20000:] if f.is_file() else ""
        f.write_text(old + text + "\n", encoding="utf-8")
    except OSError:
        pass


def engine(module, argv, password=None):
    """Run an engine's main() as if from a command line; returns {"output", "notes"}."""
    lines, outer = [], TELL.get()

    def heard(line):
        lines.append(line)
        if outer:
            outer(line)
    with WORK:
        token, before = TELL.set(heard), sys.argv
        sys.argv = [module + ".py", *[str(a) for a in argv], "--no-open"]
        if password is not None:
            os.environ["DOCUMENTAL_PASSWORD"] = password
        try:
            importlib.import_module(module).main()
        except SystemExit as e:
            if e.code not in (None, 0):
                notes = [told(ln[6:].strip()) for ln in lines if ln.startswith("WARN: ")]
                raise SystemExit(str(e.code) if isinstance(e.code, str) else comma().join(notes) or say("The task did not finish")) from None
        finally:
            sys.argv = before
            os.environ.pop("DOCUMENTAL_PASSWORD", None)
            TELL.reset(token)
    made = [ln[3:].strip() for ln in lines if ln.startswith("-> ")]
    return {"output": made[-1] if made else "", "outputs": made, "said": lines,
            "notes": [told(ln[6:].strip()) for ln in lines if ln.startswith("WARN: ")]}


@task
def run(module, argv, password=None):
    return engine(module, argv, password)


@task
def stop():
    """Stop what is being made, at its next step in Python."""
    if maker:
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(maker), ctypes.py_object(Stopped))


@task
def script(path, argv=()):
    """Run a Python file with the engines at hand (the project's own checks)."""
    before, sys.argv = sys.argv, [path, *argv]
    sys.path.insert(0, str(Path(path).resolve().parent))
    try:
        runpy.run_path(path, run_name="__main__")
    finally:
        sys.argv = before
        sys.path.pop(0)


# ---------- what the window asks for ----------

OURS = (" - editable", " - text", " - rebuilt", " - clean", " - pictures", " - converted", " - edited")
COPIES = (" - editable", " - text")   # what a PDF's editing copy is called


def _kinds():
    import image_open
    import office
    return image_open.EXTS, office.KINDS


@task
def kinds():
    """The files Documental opens, by what they are; those it refuses in words are among the documents.
    `saves`: the ending each edited document is saved with."""
    import office
    import save_back
    pictures, documents = _kinds()
    return {"pictures": sorted(pictures), "documents": sorted(documents | office.NOT_READ),
            "saves": {e: to for e in sorted(documents) if (to := save_back.format_of("a" + e))}}


def ready_copy(src, names=COPIES):
    """The latest copy already made of a file, when it is not older than it."""
    import re
    ends = re.compile(re.escape(src.stem) + "(?:" + "|".join(map(re.escape, names)) + r")(?: \(\d+\))?\.pdf", re.I)
    found = []
    try:
        since = src.stat().st_mtime
        for f in src.parent.iterdir():
            if ends.fullmatch(f.name) and f.stat().st_mtime >= since:
                found.append((f.stat().st_mtime, f))
    except OSError:
        pass
    return max(found)[1] if found else None


@task
def models_list():
    """The models the user may download, and which are here."""
    import models
    return models.listed()


@task
def model_download(key):
    import models
    return models.download(key)


@task
def model_stop():
    import models
    models.stop()


@task
def model_remove(key):
    import models
    return models.remove(key)


VIEWS, VIEWS_SIZE = 40, 400 << 20    # documents kept as they were shown


def _trim(folder, most, size):
    """The latest used stay; the rest go (each is made again when its document is opened)."""
    import shutil
    held = 0
    kept = sorted((f for f in folder.iterdir() if f.is_dir()), key=lambda f: f.stat().st_mtime, reverse=True)
    for n, f in enumerate(kept):
        held += sum(p.stat().st_size for p in f.iterdir())
        if n and (n >= most or held > size):
            shutil.rmtree(f, ignore_errors=True)


@task
def view_document(file):
    """The PDF a Word, Excel or other document is seen through, kept under the app's data and used again
    while the document is the same; nothing is written beside the document."""
    import hashlib

    import office
    src = Path(file)
    if src.suffix.lower() not in office.KINDS | office.NOT_READ:
        raise SystemExit(say("Not a document Documental opens"))
    st, program = src.stat(), Path(sys.executable)
    own = [Path(office.__file__), *(Path(office.__file__).parent.glob("drawing_*.py") if src.suffix.lower() in office.DRAWING else ())]
    made_by = [f.stat().st_mtime_ns for f in (program, *own) if f.is_file()]
    key = hashlib.sha1(f"{os.path.normcase(src.resolve())}|{st.st_mtime_ns}|{st.st_size}|{made_by}|{words.language}".encode()).hexdigest()[:20]
    folder = data_dir() / "view" / "docs" / key
    out, said = folder / f"{src.stem}.pdf", folder / "said.json"
    if out.is_file() and said.is_file():
        os.utime(folder)
        return {"output": str(out), "notes": json.loads(said.read_text(encoding="utf-8")), "made": False}
    print("STAGE: " + say("Preparing the document to view"))
    try:
        with WORK:
            data, notes = office.pdf_of(src)
    except office.Refuse as e:
        raise SystemExit(str(e)) from e
    notes = [told(n) for n in dict.fromkeys(notes) if n in (office.PLAIN, office.RICH) or n.startswith("!")]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "source.txt").write_text(str(src), encoding="utf-8")
    out.write_bytes(data)
    said.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")   # last: it says the rest is whole
    _trim(folder.parent, VIEWS, VIEWS_SIZE)
    return {"output": str(out), "notes": notes, "made": True}


@task
def editable(file, view=None, state=None):
    """The copy a file is edited on, asked for by Edit alone. `view`: the PDF a document is seen through.
    `state`: the tab as it is now, when it has unsaved work; the copy is then made of it and an earlier
    copy is not used. The copy is made apart and put in its place whole; an earlier one the user may have
    worked on is never written over."""
    import copies
    import pdf_tools
    import re
    import shutil
    import tempfile
    src = Path(file)
    try:
        if not state and (copy := ready_copy(src, (" - converted",) if view else COPIES)):
            if view and not copies.held(copy) and copies.fingerprint(copy) == copies.fingerprint(view):
                copies.remember(copy, src, view, document=True)
            return {"output": str(copy), "notes": [], "made": False, "edited": not copies.as_made(copy)}
        if view:
            dst = pdf_tools.out_path(src, "converted")
            shutil.copyfile(state or view, dst)
            copies.remember(dst, src, state or view, document=True)
            return {"output": str(dst), "notes": [], "made": True}
        apart = data_dir() / "view"
        apart.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="copy-", dir=apart, ignore_cleanup_errors=True) as tmp:
            took = Path(tmp) / src.name
            shutil.copyfile(state or src, took)
            made = engine("pdf_normalize_text", [took])
            ready = Path(made["output"])
            end = ready.stem[len(src.stem):]
            dst = src.with_name(ready.name)
            if dst.exists() and not copies.as_made(dst):
                dst = pdf_tools.out_path(src, end.removeprefix(" - "))
            part = dst.with_name(dst.name + ".part")
            try:
                shutil.copyfile(ready, part)
                os.replace(part, dst)
            finally:
                part.unlink(missing_ok=True)
            read = [re.match(r"page \d+: (\d+) of (\d+) words read the same twice", ln) for ln in made["said"]]
            read = [m for m in read if m]
            copies.remember(dst, src, state or src, [sum(int(m[i]) for m in read) for i in (1, 2)] if read else None)
        return {"output": str(dst), "notes": made["notes"], "made": True}
    finally:
        if state:
            Path(state).unlink(missing_ok=True)


@task
def save_document(copy, source, dest=None, chosen=False):
    """An edited document's copy written in the document's own format beside it (save_back.py). `dest`: the file
    of an earlier save, written again unless someone else worked on it since, or one the user has just `chosen`."""
    import copies
    import office
    import save_back
    source, held = Path(source), copies.held(copy) or {}
    was = None
    if held.get("from") == copies.fingerprint(source):
        kept = copies.kept_original(held)
        was = kept.read_bytes() if kept else office.pdf_of(source)[0]
    dst = Path(dest) if dest else save_back.free(source)
    if not chosen and dst.exists() and not copies.as_made(dst):
        dst = save_back.free(source)
    done = save_back.save(copy, source, was, dst)
    copies.remember(dst, source, source)
    return {"output": str(dst), **done}


@task
def closeness(copy):
    """How close an editing copy is to what it was made of, as it was made: measured once, then kept. None
    when that can no longer be told: it was worked on before it was measured, or its original changed."""
    import copies
    import likeness
    held = copies.held(copy)
    if not held:
        return None
    if held.get("likeness"):
        return held["likeness"]
    if not copies.as_made(copy):
        return None
    original = copies.kept_original(held)
    if not original:
        return None
    # Read whole at once: the user may save over the copy while it is measured.
    import shutil
    import tempfile
    apart = data_dir() / "view"
    apart.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="like-", dir=apart, ignore_cleanup_errors=True) as tmp:
        a, b = Path(tmp) / "a.pdf", Path(tmp) / "b.pdf"
        shutil.copyfile(original, a)
        shutil.copyfile(copy, b)
        if copies.fingerprint(b) != held["made"] or copies.fingerprint(a) != held["of"]:
            return None
        found = likeness.measure(a, b, held.get("words"), WORK)
    found["document"] = bool(held.get("document"))
    copies.keep(copy, held["made"], found)
    return found


PAPER_WORDS = 12


def is_paper(path):
    """A photo of a paper holds words the reader can read; read once, small."""
    import re
    import tempfile

    import cv2
    import image_open
    import numpy as np
    import scan_to_text
    im = image_open.open_image(path).convert("RGB")
    im.thumbnail((1600, 1600))
    img = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    with tempfile.TemporaryDirectory(prefix="docpaper-") as tmp:
        words = scan_to_text.reading(img, Path(tmp) / "p.png")
    return sum(len(re.sub(r"\W", "", w["text"])) >= 3 for w in words) >= PAPER_WORDS


@task
def convert(file, mode="auto"):
    """A file turned into the PDF its kind calls for; mode "rebuild" rebuilds the paper."""
    src = Path(file)
    pictures, documents = _kinds()
    ext = src.suffix.lower()
    if mode == "rebuild" and (ext == ".pdf" or ext in pictures):
        return engine("rebuild", [src])
    if ext == ".pdf":
        return engine("pdf_normalize_text", [src])
    if ext in pictures:
        return engine("photo_to_table", [src]) if is_paper(src) else engine("pdf_tools", ["frompics", "--size=image", src])
    if ext in documents:
        return engine("office", [src])
    raise SystemExit(say("Not a PDF, a picture or a document Documental opens"))


@task
def faces(file):
    """Where the picture's faces are, for the user to hide them."""
    import image_more
    return image_more.faces_in(image_more.upright(Path(file)))


@task
def picture(file, out):
    """The picture as the eye should see it (turned as it was held), as a PNG the window can draw."""
    import image_open
    im = image_open.open_image(file)
    im = im if im.mode in ("RGB", "RGBA", "L") else im.convert("RGBA" if "A" in im.mode else "RGB")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out, compress_level=1)
    return {"path": str(out), "width": im.width, "height": im.height}


def _view(name):
    out = data_dir() / "view" / f"{name}-{threading.get_ident()}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


@task
def picture_page(file):
    """A one-page PDF holding the picture, to draw and write on in a tab; its page has the picture's own
    pixels at `dpi` (a long side of 11 inches, so a page's tools have their usual sizes on it)."""
    import io

    import image_open
    import pymupdf
    im = image_open.open_image(file)
    im = im if im.mode in ("RGB", "RGBA", "L") else im.convert("RGBA" if "A" in im.mode else "RGB")
    dpi = max(72.0, max(im.size) / 11.0)
    buf = io.BytesIO()
    if Path(file).suffix.lower() in (".jpg", ".jpeg") and im.mode != "RGBA" and not _turned(file):
        buf.write(Path(file).read_bytes())   # its own data, not packed twice
    else:
        im.save(buf, "PNG", compress_level=1)
    doc = pymupdf.open()
    page = doc.new_page(width=im.width * 72 / dpi, height=im.height * 72 / dpi)
    page.insert_image(page.rect, stream=buf.getvalue(), keep_proportion=False)
    out = _view("picture")
    doc.save(out, deflate=True)
    return {"path": str(out), "dpi": dpi, "width": im.width, "height": im.height}


def _turned(file):
    from PIL import Image
    with Image.open(file) as im:
        return im.getexif().get(0x0112, 1) != 1 or im.mode == "CMYK"


@task
def page_picture(file, page, out, password=None):
    """A page as a picture, for the signature's window."""
    import pymupdf
    doc = pymupdf.open(file)
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise SystemExit(say("The file is locked with a password"))
    p = doc[max(0, min(page, doc.page_count) - 1)]
    k = 1600 / max(p.rect.width, p.rect.height)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    p.get_pixmap(matrix=pymupdf.Matrix(k, k), alpha=False).save(out)
    return {"path": str(out), "pages": doc.page_count}


@task
def shrink(file):
    """A file about to be saved, at the size its pages need; whether it became smaller."""
    import pdf_shrink
    return bool(pdf_shrink.shrink_file(Path(file)))


@task
def text_page(text):
    """A document holding a text, one paragraph for each of its lines."""
    import page_writer
    out = _view("text")
    page_writer.document(text, out)
    return {"path": str(out)}


@task
def picture_words(file):
    import picture_text
    return picture_text.read(file)


@task
def picture_match(file, box, text):
    import picture_text
    with WORK:
        return picture_text.match(file, box, text)


@task
def picture_preview(file, box, text, new, out, face=None, colour=None, size=None):
    """The changed picture as it would be, for the window to show beside the original."""
    import picture_text
    with WORK:
        im, found = picture_text.made(file, box, text, new, face, colour, size)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out, compress_level=1)
    return {"path": str(out), **found}


@task
def picture_change(file, box, text, new, face=None, colour=None, size=None):
    import picture_text
    with WORK:
        return {"output": picture_text.change(file, box, text, new, face, colour, size), "notes": []}


@task
def signatures():
    import sign
    return sign.signatures()


@task
def add_signature(file):
    """A picture chosen by the user, copied among their signatures; ink on paper loses the paper."""
    import sign
    return sign.add(Path(file))


@task
def dictate(file, language="ar"):
    """The words of a recording; kept in last-dictation.txt whatever becomes of them."""
    import dictation
    with WORK:
        text = dictation.write(file, language)
    if text:
        f = data_dir() / "last-dictation.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return text


@task
def improve(text, level="fix"):
    import llm
    import writing
    try:
        with WORK:
            return writing.improve(text, level)
    except llm.Unavailable as e:
        raise SystemExit(str(e)) from e


@task
def apply_changes(text, changes):
    import writing
    return writing.applied(text, changes)


@task
def check_file(file, password=None):
    """The spelling and grammar marks of a whole file."""
    import unicodedata

    import pdf_ai
    import pymupdf
    import writing
    doc = pymupdf.open(file)
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise SystemExit(say("The file is locked with a password"))
    rows = pdf_ai._rtl_rows(doc, range(doc.page_count))
    pages = []
    for i, page in enumerate(doc):
        got = rows.get(i) or pdf_ai._printed(page)
        rtl = any(pdf_ai.RTL_LETTER.search(r.text) for r in got)
        text = "\n".join(t for _k, t in pdf_ai.paragraphs(got, rtl))
        pages.append((i + 1, unicodedata.normalize("NFC", text)))
    return writing.check_pages(pages)


WARM = ("pdf_normalize_text", "font_rescue", "editor_fonts", "typeface", "open_forms", "page_writer", "pdf_shrink",
        "pdf_tools", "office", "image_open")


@task
def warm():
    """Made ready at the app's start, behind its window, so the first file does not wait for it: Python,
    the libraries of the first opening, and the list of installed fonts a first PDF builds (a second and
    more of its time). The list is built a few fonts at a turn of the engines, so a file asked for meanwhile
    takes its turn at once and builds the list itself, as it did before; nothing here is ever built twice
    at the same time, and nothing is left half built."""
    import time

    import cv2  # noqa: F401
    import numpy  # noqa: F401
    import pymupdf  # noqa: F401
    for module in WARM:
        importlib.import_module(module)
    import pdf_normalize_text as copy
    import typeface
    files, found = copy.font_files(), []
    for at in range(0, len(files), 16):
        with WORK:
            if copy._system_fonts is not None:   # a file came first and built it
                return
            found += [f for f in map(copy.font_of, files[at:at + 16]) if f]
        time.sleep(0.003)                        # whoever waits for the turn takes it here
    with WORK:
        if copy._system_fonts is None:
            copy._system_fonts = found
        typeface.faces()
