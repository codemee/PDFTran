import base64

import pymupdf

from pdftran.extract import rgb_jpegs


def _svg_with(jpg: bytes) -> str:
    return f'<image href="data:image/jpeg;base64,{base64.b64encode(jpg).decode()}"/>'


def _decode(svg: str) -> pymupdf.Pixmap:
    return pymupdf.Pixmap(base64.b64decode(svg.split("base64,")[1].split('"')[0]))


def test_rgb_jpegs_cmyk_becomes_rgb_and_keeps_its_colours():
    """A CMYK JPEG (as Adobe tools write them, values inverted) must not come out black in an SVG."""
    for ink, expect_light in (((0, 0, 0, 0), True), ((0, 0, 0, 255), False)):
        pix = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 16, 16), False)
        pix.set_rect(pix.irect, ink)
        jpg = pix.tobytes("jpeg")
        assert pymupdf.Pixmap(jpg).colorspace.n == 4
        rgb = _decode(rgb_jpegs(_svg_with(jpg)))
        assert rgb.colorspace.n == 3
        assert (rgb.samples[0] > 200) is expect_light


def test_rgb_jpegs_leaves_other_pictures_alone():
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
    svg = _svg_with(pix.tobytes("jpeg"))
    assert rgb_jpegs(svg) == svg
    assert rgb_jpegs("<svg/>") == "<svg/>"
