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
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

import pymupdf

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
"""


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
PDF_CSS = """\
body { font-family: sans-serif; line-height: 1.55; }
h1, h2, h3, h4, h5 { font-family: sans-serif; font-weight: bold; margin-top: 14pt; margin-bottom: 5pt; }
h1 { font-size: 22pt; }
h2 { font-size: 16pt; border-bottom: 0.6pt solid #bbbbbb; padding-bottom: 2pt; }
h3 { font-size: 13pt; }
h4, h5 { font-size: 11.5pt; }
h1.doc-title { text-align: center; margin-top: 200pt; margin-bottom: 40pt; page-break-after: always; }
p { margin-top: 0; margin-bottom: 6pt; }
li p { margin: 0; }
ul, ol { margin-top: 2pt; margin-bottom: 6pt; }
pre { font-family: monospace; font-size: 9pt; background-color: #f1f1f1; padding: 5pt; margin: 6pt 0; white-space: pre-wrap; }
code { font-family: monospace; }
code.math { color: #7a3e9d; }
table { border-collapse: collapse; margin: 6pt 0; }
td, th { border: 0.5pt solid #999999; padding: 3pt; vertical-align: top; }
th { background-color: #eeeeee; }
blockquote { margin: 6pt 0 6pt 8pt; padding-left: 8pt; border-left: 2pt solid #bbbbbb; color: #444444; }
a { color: #1a56b0; }
"""


def build_pdf(title: str, chapters: list[Chapter], images_dir: Path | None = None) -> bytes:
    title = title.strip() or "PDFTran"
    body = f'<h1 class="doc-title">{escape(title)}</h1>' + "".join(_strip_ns(c.xhtml) for c in chapters)
    pictures = _used_images(chapters, images_dir)
    archive = pymupdf.Archive() if pictures else None  # lets Story find `images/<name>`
    for n in pictures:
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
    story = pymupdf.Story(html=f"<html><body>{body}</body></html>", user_css=PDF_CSS, em=10.5, archive=archive)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (56, 60, -56, -64)
    headings: list[tuple[int, str, int]] = []  # (heading level, text, 1-based page)

    def record(pos):
        if pos.heading and (pos.open_close & 1) and pos.text and pos.text.strip():
            headings.append((pos.heading, " ".join(pos.text.split()), pos.pg))

    page_no, more = 0, 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        page_no += 1
        story.element_positions(record, {"pg": page_no})
        story.draw(dev)
        writer.end_page()
    writer.close()

    doc = pymupdf.open("pdf", buf.getvalue())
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
