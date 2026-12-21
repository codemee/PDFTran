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


def test_pdf_without_text_is_refused(tmp_path):
    """A PDF made of pictures only (a scan with no OCR) has nothing to translate: it is refused and leaves no folder."""
    import pymupdf
    import pytest
    from pdftran.pipeline import Project

    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
        pix.clear_with(200)
        page.insert_image(page.rect, pixmap=pix)
    data = doc.tobytes()
    with pytest.raises(ValueError, match="沒有可抽取的文字"):
        Project.begin(tmp_path, "scan", data, "scan")
    assert not (tmp_path / "scan").exists()


def test_scan_with_recognised_text_is_refused(tmp_path):
    """A scan with a text layer is made of many tiny bitmaps per page: refused like a PDF with no text at all."""
    import pymupdf
    import pytest
    from pdftran.pipeline import Project

    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 2, 2), False)
    pix.clear_with(0)
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(60, 100, 540, 300), "The UNIX system was first described in a paper. " * 5, fontsize=10)
        for k in range(8):
            page.insert_image(pymupdf.Rect(70 + 20 * k, 650, 71 + 20 * k, 651), pixmap=pix)
    with pytest.raises(ValueError, match="掃描檔"):
        Project.begin(tmp_path, "scan2", doc.tobytes(), "scan2")
    assert not (tmp_path / "scan2").exists()