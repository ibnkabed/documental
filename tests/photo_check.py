"""Checks that cleaning a photo took no print: every dark mark of the straightened photo
that lies next to writing must still be in the clean page.

Usage: python -X utf8 tests/run.py photo_check photo.jpg [...]
Prints, per photo, how many marks beside writing were lost and where (200-dpi page px).
Marks within the strip along the sheet's edge are not counted: the strip is cleared on
purpose (the table under a curled edge shows there).
"""
import sys
from pathlib import Path

import cv2
import numpy as np

import photo_to_table as m


def lost_marks(path):
    img, _ = m.load_upright(path)
    flat, _H = m.flatten_sheet(img)
    page, _a, _M = m.deskew(flat)
    page, _maps = m.dewarp(page)
    out, _erase = m.clean(page)
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
    raw = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 41, 25)
    ends, sides = m.SHEET_MARGIN + 20, m.SHEET_MARGIN + 10
    raw[:ends, :] = raw[-ends:, :] = 0
    raw[:, :sides] = raw[:, -sides:] = 0
    kept = (cv2.cvtColor(out, cv2.COLOR_BGR2GRAY) < 200).astype(np.uint8)
    beside = cv2.dilate(kept, np.ones((21, 121), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(raw)
    return [tuple(int(v) for v in st[i][:4]) for i in range(1, n)
            if st[i][4] >= 6 and kept[lab == i].sum() == 0 and beside[lab == i].any()]


if __name__ == "__main__":
    for p in sys.argv[1:]:
        lost = lost_marks(p)
        print(f"{Path(p).name}: {len(lost)} mark(s) beside writing lost {lost[:8]}")
