"""Camera RAW pictures: the camera's own full-size picture inside the file is taken, upright; a
small preview is not, and the RAW data is developed. No sample file needed; a real
one is tried with tests/formats_check.py --raw <file>.

Usage: python -X utf8 tests/run.py test_raw
"""
import io
import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import numpy as np
import rawpy
from PIL import Image

import image_open


def raw(size, flip=0, orientation=None):
    """A RAW file 400 x 300 whose picture is red at the sensor's top left, else white."""
    im = Image.new("RGB", size, "white")
    im.paste((255, 0, 0), (0, 0, size[0] // 4, size[1] // 4))
    buf, exif = io.BytesIO(), Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    im.save(buf, "JPEG", exif=exif, quality=95)
    fake = mock.MagicMock()
    fake.__enter__.return_value = fake
    fake.sizes = NS(width=400, height=300, raw_width=400, raw_height=300, flip=flip)
    fake.extract_thumb.return_value = NS(format=rawpy.ThumbFormat.JPEG, data=buf.getvalue())
    fake.postprocess.return_value = np.zeros((300, 400, 3), np.uint8)
    return fake


def opened(fake):
    with mock.patch.object(rawpy, "imread", return_value=fake):
        return image_open.open_image("x.dng")


def red(im, x, y):
    r, g, _b = im.getpixel((x, y))
    return r > 200 and g < 80


class Raw(unittest.TestCase):
    def test_full_size_camera_picture_is_taken_upright(self):
        self.assertTrue(red(opened(raw((400, 300))), 5, 5))
        for case in (raw((400, 300), 6, 6), raw((400, 300), 6)):   # turned right, told by itself or by the file
            im = opened(case)
            self.assertEqual(im.size, (300, 400))
            self.assertTrue(red(im, 294, 5))
        self.assertTrue(red(opened(raw((400, 300), 3)), 394, 294))

    def test_small_preview_or_none_develops_the_raw(self):
        self.assertEqual(opened(raw((160, 120))).getpixel((5, 5)), (0, 0, 0))
        fake = raw((400, 300))
        fake.extract_thumb.side_effect = rawpy.LibRawNoThumbnailError()
        self.assertEqual(opened(fake).getpixel((5, 5)), (0, 0, 0))


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1], testRunner=unittest.TextTestRunner(stream=sys.stdout))
