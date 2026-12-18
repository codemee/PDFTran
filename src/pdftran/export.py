"""Export the translation as a PDF or an ePUB.

The page renders the AsciiDoc to HTML (Asciidoctor.js, the same as the viewer) and sends it here as *chapters*
(`{"title": str, "xhtml": str}`, well-formed XHTML from XMLSerializer). Python only lays it out:
 * ePUB: a plain EPUB 3 zip (nav + ncx for older readers), one XHTML file per chapter;
 * PDF: PyMuPDF's Story (HTML → pages); its built-in CJK fallback font covers Traditional Chinese,
   and the headings become the PDF outline (bookmarks).
"""

from __future__ import annotations

import datetime as _dt
import io
import multiprocessing
import re
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

import pymupdf

from .extract import Cancelled

XHTML_NS = "http://www.w3.org/1999/xhtml"
MAX_OUTLINE_LEVEL = 4


@dataclass
class Chapter:
    title: str
    xhtml: str


def parse_chapters(raw) -> list[Chapter]:
    """Validate the request body's chapter list; raises ValueError with a message the user can read."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("沒有可匯出的內容（尚未翻譯任何頁面）")
    chapters = []
    for i, c in enumerate(raw, 1):
        if not isinstance(c, dict) or not isinstance(c.get("xhtml"), str):
            raise ValueError(f"第 {i} 章格式不正確")
        xhtml = c["xhtml"]
        try:
            ET.fromstring(f"<root>{_strip_ns(xhtml)}</root>")
        except ET.ParseError as e:
            raise ValueError(f"第 {i} 章不是合法的 XHTML：{e}") from e
        chapters.append(Chapter(str(c.get("title") or f"章節 {i}").strip(), xhtml))
    return chapters


def _strip_ns(xhtml: str) -> str:
    return xhtml.replace(f' xmlns="{XHTML_NS}"', "")


# Syntax colouring of `[source,lang]` blocks: the app marks the tokens with highlight.js classes, these give them colours
# (flat selectors: the layout engines of the PDF and of e-readers do not all understand descendant selectors).
HLJS_CSS = """\
.hljs-keyword, .hljs-selector-tag, .hljs-literal, .hljs-built_in, .hljs-doctag { color: #a626a4; }
.hljs-string, .hljs-regexp, .hljs-addition, .hljs-template-variable { color: #3b7a2a; }
.hljs-number, .hljs-symbol, .hljs-bullet, .hljs-attr, .hljs-attribute { color: #b45f06; }
.hljs-comment, .hljs-quote, .hljs-deletion { color: #7a8394; font-style: italic; }
.hljs-title, .hljs-section { color: #2457c5; }
.hljs-type, .hljs-name, .hljs-selector-class, .hljs-selector-id, .hljs-tag { color: #0f7a8a; }
.hljs-meta, .hljs-variable, .hljs-params, .hljs-subst { color: #c2410c; }
.hljs-emphasis { font-style: italic; }
.hljs-strong { font-weight: bold; }
"""

# ---------------------------------------------------------------- ePUB
EPUB_CSS = """\
body { font-family: serif; line-height: 1.7; margin: 0 4%; }
h1, h2, h3, h4, h5 { font-family: sans-serif; line-height: 1.3; margin: 1.6em 0 .6em; }
h1.doc-title { text-align: center; margin-top: 30%; }
p { margin: .7em 0; text-align: justify; }
pre { background: #f4f4f4; padding: .6em .8em; white-space: pre-wrap; word-wrap: break-word; font-size: .88em; }
code { font-family: monospace; font-size: .92em; }
table { border-collapse: collapse; margin: 1em 0; }
td, th { border: 1px solid #999; padding: .3em .6em; vertical-align: top; }
th { background: #eee; }
blockquote { margin: 1em 0; padding: 0 1em; border-left: 3px solid #bbb; color: #444; }
li > p { margin: .2em 0; }
.admonitionblock { border-left: 4px solid #6a9fd8; background: #f1f6fc; padding: .4em .8em; margin: 1em 0; }
.admonitionblock table, .admonitionblock td { border: 0; padding: 0 .4em; }
img { max-width: 100%; }
""" + HLJS_CSS


def _xhtml_doc(title: str, body: str, css: bool = True) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<html xmlns="{XHTML_NS}" xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-Hant" xml:lang="zh-Hant">\n'
        f"<head><meta charset=\"utf-8\"/><title>{escape(title)}</title>"
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        f"<body>{body}</body>\n</html>\n"
    )


_IMG_SRC = re.compile(r'''\bsrc="images/([\w\-]+\.(?:png|jpg|svg))"''')
_IMG_TYPES = {"png": "image/png", "jpg": "image/jpeg", "svg": "image/svg+xml"}
PDF_SVG_ZOOM = 3.0  # a figure's SVG is drawn into the PDF layout as a picture this many times its size (pt -> px)


def _used_images(chapters: list[Chapter], images_dir: Path | None) -> list[str]:
    """Names of the pictures the chapters refer to (`src="images/<name>"`) that really exist in `images_dir`."""
    if images_dir is None:
        return []
    names = sorted({m for c in chapters for m in _IMG_SRC.findall(c.xhtml)})
    return [n for n in names if (Path(images_dir) / n).is_file()]


def build_epub(title: str, chapters: list[Chapter], author: str = "", images_dir: Path | None = None) -> bytes:
    title = title.strip() or "PDFTran"
    pictures = _used_images(chapters, images_dir)
    uid = f"urn:uuid:{uuid.uuid4()}"
    modified = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files: list[tuple[str, str, str]] = []  # (id, href, chapter title)
    docs: dict[str, str] = {}
    cover = f'<h1 class="doc-title">{escape(title)}</h1>'
    docs["title.xhtml"] = _xhtml_doc(title, cover)
    files.append(("title", "title.xhtml", title))
    for i, c in enumerate(chapters, 1):
        href = f"ch{i:03d}.xhtml"
        docs[href] = _xhtml_doc(c.title, c.xhtml)
        files.append((f"ch{i:03d}", href, c.title))

    def item(i: str, h: str) -> str:
        math = ' properties="mathml"' if "<math" in docs[h] else ""  # EPUB 3 wants this flag on pages with MathML
        return f'<item id="{i}" href="{h}" media-type="application/xhtml+xml"{math}/>'

    manifest = "".join(item(i, h) for i, h, _ in files)
    image_items = "".join(
        f'<item id="img{k}" href="images/{n}" media-type="{_IMG_TYPES[n.rsplit(".", 1)[1]]}"/>' for k, n in enumerate(pictures, 1)
    )
    spine = "".join(f'<itemref idref="{i}"/>' for i, _, _ in files)
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="zh-Hant">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="bookid">{uid}</dc:identifier><dc:title>{escape(title)}</dc:title>'
        "<dc:language>zh-Hant</dc:language>"
        + (f"<dc:creator>{escape(author)}</dc:creator>" if author else "")
        + f'<meta property="dcterms:modified">{modified}</meta></metadata>\n'
        f'<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        f'<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        f'<item id="css" href="style.css" media-type="text/css"/>{manifest}{image_items}</manifest>\n'
        f'<spine toc="ncx">{spine}</spine>\n</package>\n'
    )
    nav_items = "".join(f'<li><a href="{h}">{escape(t)}</a></li>' for _, h, t in files)
    nav = _xhtml_doc(title, f'<nav epub:type="toc" id="toc"><h1>目錄</h1><ol>{nav_items}</ol></nav>')
    points = "".join(
        f'<navPoint id="n{n}" playOrder="{n}"><navLabel><text>{escape(t)}</text></navLabel><content src="{h}"/></navPoint>'
        for n, (_, h, t) in enumerate(files, 1)
    )
    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        f'<head><meta name="dtb:uid" content="{uid}"/></head><docTitle><text>{escape(title)}</text></docTitle>'
        f"<navMap>{points}</navMap></ncx>\n"
    )
    container = (
        '<?xml version="1.0"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>\n'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)  # must be first, stored
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", EPUB_CSS, compress_type=zipfile.ZIP_DEFLATED)
        for href, doc in docs.items():
            z.writestr(f"OEBPS/{href}", doc, compress_type=zipfile.ZIP_DEFLATED)
        for n in pictures:
            z.write(Path(images_dir) / n, f"OEBPS/images/{n}", compress_type=zipfile.ZIP_STORED)  # already compressed
    return buf.getvalue()


# ---------------------------------------------------------------- PDF
PDF_FONT_PT = 12.0  # the default text size of the PDF (about that of the viewer's translation column); sizes in em follow it
PDF_FONT_RANGE = (8.0, 20.0)  # what the export window offers; anything else is clamped
# Sizes are in em, so they follow the text size of the PDF (`build_pdf(font_pt=...)`): headings 2 / 1.5 / 1.17 / 1.08 times it, code 0.92
PDF_CSS = """\
body { font-family: sans-serif; line-height: 1.55; }
h1, h2, h3, h4, h5 { font-family: sans-serif; font-weight: bold; margin-top: 14pt; margin-bottom: 5pt; }
h1 { font-size: 2em; }
h2 { font-size: 1.5em; border-bottom: 0.6pt solid #bbbbbb; padding-bottom: 2pt; }
h3 { font-size: 1.1667em; }
h4, h5 { font-size: 1.0833em; }
h1.doc-title { text-align: center; margin-top: 200pt; margin-bottom: 40pt; page-break-after: always; }
p { margin-top: 0; margin-bottom: 6pt; }
li p { margin: 0; }
ul, ol { margin-top: 2pt; margin-bottom: 6pt; }
/* The vertical padding of a box with a background is not given as `padding`: Story paints that padding again as a 10 pt grey band
   at the top of every following page. A border of the same colour looks the same and does not leave bands. */
pre { font-family: monospace; font-size: 0.9167em; background-color: #f1f1f1; padding: 0 5pt; border-top: 5pt solid #f1f1f1; border-bottom: 5pt solid #f1f1f1; margin: 6pt 0; white-space: pre-wrap; }
code { font-family: monospace; }
code.math { color: #7a3e9d; }
p.mathdisp { text-align: center; margin: 6pt 0; }
table { border-collapse: collapse; margin: 6pt 0; }
td, th { border: 0.5pt solid #999999; padding: 3pt; vertical-align: top; }
th { font-weight: bold; }
blockquote { margin: 6pt 0 6pt 8pt; padding-left: 8pt; border-left: 2pt solid #bbbbbb; color: #444444; }
a { color: #1a56b0; }
""" + HLJS_CSS


def clamp_font_pt(value) -> float:
    """A text size from outside (the export window): a number within `PDF_FONT_RANGE`, else the default."""
    try:
        size = float(value)
    except (TypeError, ValueError):
        return PDF_FONT_PT
    if size != size:  # NaN
        return PDF_FONT_PT
    return min(max(size, PDF_FONT_RANGE[0]), PDF_FONT_RANGE[1])


def _pdf_in_child(conn, title: str, chapters: list[Chapter], images_dir: str | None, math: dict | None, font_pt: float) -> None:
    """Runs in the child process of `build_pdf_isolated`: lay out the PDF, report how far it is, send the file back."""
    try:
        data = build_pdf(title, chapters, Path(images_dir) if images_dir else None, math,
                         progress=lambda phase, fraction, pages=0: conn.send(("progress", phase, fraction, pages)), font_pt=font_pt)
        conn.send(("done", data))
    except BaseException as e:  # noqa: BLE001
        conn.send(("error", str(e) or type(e).__name__))
    finally:
        conn.close()


def build_pdf_isolated(title: str, chapters: list[Chapter], images_dir: Path | None, math: dict[str, str] | None,
                       progress: Callable[[str, float, int], None], cancel: threading.Event, font_pt: float = PDF_FONT_PT) -> bytes:
    """`build_pdf` in a child process. PyMuPDF holds Python's global lock while it works, so in a thread the web server (and with
    it the progress the window asks for, and the cancel button) would only answer once the layout is over. Setting `cancel`
    ends the child at once and raises `Cancelled`."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_pdf_in_child, args=(child, title, chapters, str(images_dir) if images_dir else None, math, font_pt), daemon=True)
    proc.start()
    child.close()
    try:
        while True:
            if cancel.is_set():
                raise Cancelled()
            if not parent.poll(0.1):
                if not proc.is_alive() and not parent.poll(0):
                    raise RuntimeError("排版程式意外結束")
                continue
            try:
                msg = parent.recv()
            except EOFError as e:
                raise RuntimeError("排版程式意外結束") from e
            if msg[0] == "progress":
                progress(msg[1], msg[2], msg[3])
            elif msg[0] == "done":
                return msg[1]
            else:
                raise RuntimeError(msg[1])
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join(5)
        parent.close()


TH_ID, TH_PAD, TH_FILL ="pdftran-th", 3.0, (0.933, 0.933, 0.933)  # id prefix of the header cells, their padding (pt, as in PDF_CSS), shading
HD_ID, TB_ID, TL_ID, TH_LINE = "pdftran-hd", "pdftran-tb", "pdftran-tl", (0.6, 0.6, 0.6)  # id prefixes of header-row cells and of tables with one; the cell border colour (#999999)
BLOCK_ID = "pdftran-b"  # id prefix of the blocks (paragraphs, headings, ...): where Story is in the text tells how far the layout is
MATH_NAME = re.compile(r"m\d{1,6}")
PDF_MATH_ZOOM = 4.0  # formulas are drawn into the PDF as pictures at this many times their size, so they stay sharp
SVG_NS = "http://www.w3.org/2000/svg"


def flatten_svg_viewports(svg: str) -> str:
    """The SVG of a formula with its inner `<svg x y width height viewBox>` elements turned into `<g transform>`.

    MathJax builds a tall bracket from several pieces, each in such an inner `<svg>`. PyMuPDF's SVG reader does not place
    them right (it ignores the viewBox offset and the scale), so the pieces of the bracket slide against each other: a gap
    and a doubled line show up. (It does not cut at a viewBox or a clipPath either; the pieces fit without.)
    Returns the text unchanged when there is nothing to do (or when it cannot be read)."""
    if svg.count("<svg") < 2:
        return svg
    try:
        from lxml import etree
        root = etree.fromstring(svg.encode("utf-8"))
        for el in [e for e in root.iter(f"{{{SVG_NS}}}svg") if e is not root and e.get("viewBox")]:
            vx, vy, vw, vh = (float(v) for v in el.get("viewBox").replace(",", " ").split())
            x, y = float(el.get("x", 0)), float(el.get("y", 0))
            w, h = float(el.get("width", vw)), float(el.get("height", vh))
            el.tag = f"{{{SVG_NS}}}g"
            for k in ("x", "y", "width", "height", "viewBox", "preserveAspectRatio"):
                el.attrib.pop(k, None)
            el.set("transform", f"translate({x} {y}) scale({w / vw} {h / vh}) translate({-vx} {-vy})")
        return etree.tostring(root, encoding="unicode")
    except Exception:  # noqa: BLE001 - the formula is drawn as it was
        return svg


def build_pdf(title: str, chapters: list[Chapter], images_dir: Path | None = None, math: dict[str, str] | None = None,
              progress: Callable[[str, float, int], None] | None = None, font_pt: float = PDF_FONT_PT) -> bytes:
    """`math`: {name: SVG text} of the formulas; the chapters refer to them as `<img src="math/<name>.svg">`.
    `font_pt`: the text size (clamped to `PDF_FONT_RANGE`); the headings and the code follow it. The page sizes the formulas to it.

    `progress(phase, fraction, pages)` is called as the work goes on (phase: "pictures", "math", "layout", "finish"; fraction 0..1
    within the phase; pages: laid out so far). It may raise (`Cancelled`) to stop the export."""
    tick = progress or (lambda phase, fraction, pages=0: None)
    font_pt = clamp_font_pt(font_pt)
    title = title.strip() or "PDFTran"
    body = f'<h1 class="doc-title">{escape(title)}</h1>' + "".join(_strip_ns(c.xhtml) for c in chapters)
    # Story squeezes a table with a <colgroup> of percentage widths into a column a few characters wide (the text of every cell
    # then wraps letter by letter and overlaps); without the colgroup the columns follow their content
    body = re.sub(r"<colgroup\b.*?</colgroup>", "", body, flags=re.S)
    # The shading of the header cells is painted here, not by the CSS `background-color`: Story paints the vertical padding of a
    # box with a background again on every following page (grey bands), and the cells need their padding and their borders.
    # Marking each `th` with an id makes Story report its area (`element_positions`).
    # The header row of a table that runs over several pages is repeated on the following pages (Story does not do that): the cells
    # of every `<thead>` get ids (`HD_ID<table>-<cell>`) and the table one (`TB_ID<table>`), so that the layout below can tell where
    # the table goes on and where its header cells are; their contents are kept for drawing the header again.
    head_cells: dict[int, dict[int, str]] = {}  # table number -> {cell number: inner HTML of the header cell}
    tables = iter(range(1, 1_000_000))

    def tag_table(m):
        table, n = m.group(0), next(tables)
        cells: dict[int, str] = {}

        def tag_head(h):
            def tag_cell(c):
                cells[len(cells) + 1] = c.group(2)
                return f'<th id="{HD_ID}{n}-{len(cells)}"{c.group(1)}>{c.group(2)}</th>'
            return re.sub(r"<th\b([^>]*)>(.*?)</th>", tag_cell, h.group(0), flags=re.S)

        table = re.sub(r"<thead\b.*?</thead>", tag_head, table, count=1, flags=re.S)
        if not cells or "colspan" in table[: table.find("</thead>")]:  # (a header cell over several columns is left alone)
            return m.group(0)
        last = table.rfind("<tr")  # the last row tells where the table ends (Story reports a table only on the page it begins)
        if last < table.find("</thead>"):
            return m.group(0)
        head_cells[n] = cells
        table = table[:last] + f'<tr id="{TL_ID}{n}"' + table[last + 3:]
        return re.sub(r"<table\b", f'<table id="{TB_ID}{n}"', table, count=1)

    body = re.sub(r"<table\b(?![^>]*\bid=).*?</table>", tag_table, body, flags=re.S)
    counter = iter(range(1, 1_000_000))
    body = re.sub(r"<th\b(?![^>]*\bid=)", lambda m: f'<th id="{TH_ID}{next(counter)}"', body)
    blocks = iter(range(1, 10_000_000))
    body = re.sub(r"<(p|h[1-6]|pre|table|blockquote)\b(?![^>]*\bid=)", lambda m: f'<{m.group(1)} id="{BLOCK_ID}{next(blocks)}"', body)
    total_blocks = max(next(blocks) - 1, 1)
    pictures = _used_images(chapters, images_dir)
    archive = pymupdf.Archive() if pictures else None  # lets Story find `images/<name>`
    for k, n in enumerate(pictures):
        tick("pictures", k / len(pictures), 0)
        path = Path(images_dir) / n
        if n.endswith(".svg"):  # drawn at PDF_SVG_ZOOM times its size as a PNG: crisp, and the layout needs no SVG support
            with pymupdf.open(str(path)) as svg:
                rect = svg[0].rect
                png = svg[0].get_pixmap(matrix=pymupdf.Matrix(PDF_SVG_ZOOM, PDF_SVG_ZOOM), alpha=False).tobytes("png")
            width, shown = rect.width, n[:-4] + ".png"
            archive.add(png, f"images/{shown}")
        else:
            pix = pymupdf.Pixmap(str(path))
            width, shown = pix.width * 0.5, n  # their size follows the pixels
            archive.add(path.read_bytes(), f"images/{n}")
        width = max(40, min(width, 420))  # an explicit width (pt) keeps pictures inside the page
        body = re.sub(rf'<img\b([^>]*?)src="images/{re.escape(n)}"', rf'<img\1src="images/{shown}" width="{width:.0f}"', body)
    for k, (name, svg) in enumerate((math or {}).items()):
        tick("math", k / len(math), 0)
        if not (isinstance(name, str) and isinstance(svg, str) and MATH_NAME.fullmatch(name)) or f'src="math/{name}.svg"' not in body:
            continue
        try:  # the same way as the SVG figures: a PNG (with transparency) of the formula
            with pymupdf.open(stream=flatten_svg_viewports(svg).encode("utf-8"), filetype="svg") as doc:
                png = doc[0].get_pixmap(matrix=pymupdf.Matrix(PDF_MATH_ZOOM, PDF_MATH_ZOOM), alpha=True).tobytes("png")
        except Exception:  # noqa: BLE001 - one broken formula must not stop the export; its picture is simply left out
            body = re.sub(rf'<img\b[^>]*src="math/{name}\.svg"[^>]*/>', "", body)
            continue
        archive = archive if archive is not None else pymupdf.Archive()
        archive.add(png, f"math/{name}.png")
        body = body.replace(f'src="math/{name}.svg"', f'src="math/{name}.png"')
    story = pymupdf.Story(html=f"<html><body>{body}</body></html>", user_css=PDF_CSS, em=font_pt, archive=archive)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (56, 60, -56, -64)
    headings: list[tuple[int, str, int]] = []  # (heading level, text, 1-based page)

    shaded: list[tuple[int, pymupdf.Rect]] = []  # (page, area) of the table header cells, painted below

    reached = [0]  # the last block Story has placed

    running: list[int] = []  # the tables (with a header row) that have begun but not ended: they go on on the next page
    heads: dict[int, dict[int, pymupdf.Rect]] = {}  # table number -> {cell number: its area (with padding) where the table begins}
    repeats: list[tuple[int, int]] = []  # (page, table number): the header row is drawn again at the top of this page

    def record(pos):
        if pos.id and pos.id.startswith(BLOCK_ID) and (pos.open_close & 1):
            reached[0] = max(reached[0], int(pos.id[len(BLOCK_ID):]))
        if pos.id and pos.id.startswith(TB_ID):
            n = int(pos.id[len(TB_ID):])
            if pos.open_close & 1 and n not in running:
                running.append(n)
        if pos.id and pos.id.startswith(TL_ID) and (pos.open_close & 1) and int(pos.id[len(TL_ID):]) in running:
            running.remove(int(pos.id[len(TL_ID):]))
        if pos.heading and (pos.open_close & 1) and pos.text and pos.text.strip():
            headings.append((pos.heading, " ".join(pos.text.split()), pos.pg))
        elif pos.id and pos.id.startswith((TH_ID, HD_ID)) and (pos.open_close & 1):
            area = pymupdf.Rect(pos.rect) + (-TH_PAD, -TH_PAD, TH_PAD, TH_PAD)  # the box without the cell padding
            shaded.append((pos.pg, area))
            if pos.id.startswith(HD_ID):
                n, k = (int(v) for v in pos.id[len(HD_ID):].split("-"))
                heads.setdefault(n, {}).setdefault(k, area)

    page_no, more = 0, 1
    while more:
        # a table that goes on from the last page: its header row goes first on this page, so the page's text starts below it
        again = [n for n in running if n in heads]
        strip = max((max(r.y1 for r in heads[n].values()) - min(r.y0 for r in heads[n].values()) for n in again), default=0)
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where + (0, strip, 0, 0))
        page_no += 1
        repeats.extend((page_no, n) for n in again)
        story.element_positions(record, {"pg": page_no})
        story.draw(dev)
        writer.end_page()
        tick("layout", min(reached[0] / total_blocks, 0.99) if more else 1.0, page_no)
    writer.close()
    tick("finish", 0.0, page_no)

    doc = pymupdf.open("pdf", buf.getvalue())
    for pg, rect in shaded:
        doc[pg - 1].draw_rect(rect, color=None, fill=TH_FILL, overlay=False)  # below the text and the cell borders
    for pg, n in repeats:  # the header row again, where the table goes on
        page = doc[pg - 1]
        for k, cell in heads[n].items():
            box = pymupdf.Rect(cell.x0, where.y0, cell.x1, where.y0 + cell.height)
            page.draw_rect(box, color=TH_LINE, fill=TH_FILL, width=0.5, overlay=False)
            inner = box + (TH_PAD, TH_PAD, -TH_PAD, -TH_PAD)
            # (a little room on the right: the text must not wrap differently from the first page)
            page.insert_htmlbox(inner + (0, 0, TH_PAD, 40), f"<div class='hd'>{head_cells[n][k]}</div>", css=PDF_CSS + f" .hd {{ font-size: {font_pt}pt; font-weight: bold; }} .hd p {{ margin: 0; }}")
    for i, page in enumerate(doc, 1):
        if i == 1:
            continue  # the title page carries no number
        label = str(i)
        w = pymupdf.get_text_length(label, fontname="helv", fontsize=9)
        page.insert_text(((mediabox.width - w) / 2, mediabox.height - 36), label, fontname="helv", fontsize=9, color=(0.45, 0.45, 0.45))
    toc, prev = [], 0
    shallow = [h for h in headings if h[0] <= MAX_OUTLINE_LEVEL]
    if shallow:
        base = min(h[0] for h in shallow)
        for level, text, pg in shallow:
            lv = max(1, min(level - base + 1, prev + 1))
            toc.append([lv, text, pg])
            prev = lv
        doc.set_toc(toc)
    doc.set_metadata({"title": title, "producer": "PDFTran"})
    try:
        doc.subset_fonts()  # the CJK fallback font is ~1.7 MB whole; keep only the glyphs used
    except Exception:  # noqa: BLE001 - a bigger file is better than no file
        pass
    return doc.tobytes(garbage=3, deflate=True)
