"""The system's fonts for the checks, by the names Windows gives them, on Windows and on a Mac."""
import pymupdf

import places


def file(name):
    """The file of a face; Calibri, which a Mac lacks, is Verdana there."""
    found = places.font(name)
    return str(found if found.is_file() else places.font("verdana.ttf"))


def archive(*names):
    """What a page's CSS finds its url(...) in."""
    out = pymupdf.Archive()
    for name in names or ("arial.ttf", "arialbd.ttf"):
        out.add(open(file(name), "rb").read(), name)
    return out
