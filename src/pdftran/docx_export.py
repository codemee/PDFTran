"""Export the translation as a Word file (.docx) in the house style of the manuscript template (旗標寫作範本).

The page renders the AsciiDoc to HTML (Asciidoctor.js) and sends it here as *chapters* (well-formed XHTML), exactly as for the PDF
and the ePUB. This module walks that HTML and writes Word paragraphs with the template's **named styles** (`STYLE`); the layout
people set the book with InDesign from those styles and from the text marks the template asks for:

    #項 … ###      a list (the items start with a typed `‧` / `1.`, never with a Word list)
    #程 (原文p58) … ###   program code, one line per paragraph
    #圖 (p058-1) caption    under a picture (its file number, as when the figure is saved); the texts inside the picture follow after a `---` line
    #框(…) … ###   a box;  `!!!(警告)text`  a short note with a symbol

The template is a user's .docx / .dotx (uploaded in the export window, kept in the data folder). Without one, or if it lacks a
style, the style is created here with a plain look, so the export always works. Pictures are PNG (a figure's SVG and a formula
are drawn to PNG by PyMuPDF). Page numbers come from `pdftran-pN` anchors the page puts in front of the first block of each page.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import pymupdf
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Mm, Pt, RGBColor

from .export import MATH_NAME, Chapter, _strip_ns, flatten_svg_viewports
from .extract import caption_number

# ---------------------------------------------------------------- the style table (name in the template)
STYLE = {
    "body": "內文",
    "part": "0篇名", "chapter": "0章名", "section": "1節名", "sub": "2中標", "small": "3小標",
    "item": "4□", "item2": "4□-1",
    "box": "5目的", "box_title": "5目的標",
    "code": "6程式", "note": "6筆圖",
    "picture": "7圖片", "caption": "7圖說",
    "cell": "8表格", "head": "8表格標",
    # character styles
    "bold": "1內文加粗 字元", "italic": "1內文斜體 字元", "cap_bold": "2圖說加粗 字元", "code_bold": "6程式加粗 字元",
    "sup": "7上標", "sub_": "7下標", "comment": "程式上色 字元",
    # table style
    "grid": "表格格線",
}
ALIASES = {"內文": "Normal", "表格格線": "Table Grid"}  # the template's names in the file are the built-in English ones
HEADING_OF = {"h1": "part", "h2": "chapter", "h3": "section", "h4": "sub", "h5": "small", "h6": "small"}
OUTLINE_LEVEL = {"part": 0, "chapter": 0, "section": 1, "sub": 2, "small": 3}
CHAR_STYLES = ("bold", "italic", "cap_bold", "code_bold", "sup", "sub_", "comment")
# what a style looks like when the template has none (name key -> (kind, font settings))
FALLBACK = {
    "part": dict(size=14, bold=True), "chapter": dict(size=14, bold=True), "section": dict(size=13, bold=True),
    "sub": dict(bold=True), "small": dict(bold=True),
    "item": dict(), "item2": dict(left_cm=0.5), "box": dict(), "box_title": dict(bold=True),
    "code": dict(font="Consolas", size=11), "note": dict(), "picture": dict(), "caption": dict(),
    "cell": dict(), "head": dict(bold=True),
    "bold": dict(bold=True), "italic": dict(italic=True), "cap_bold": dict(bold=True),
    "code_bold": dict(bold=True, font="Consolas"), "sup": dict(size=8, sup=True), "sub_": dict(size=8, subs=True),
    "comment": dict(font="Consolas", color="7F7F7F"),
}
PAGE_ANCHOR = re.compile(r"pdftran-p(\d+)")
IMG_SRC = re.compile(r"images/([\w\-]+\.(?:png|jpg|svg))")
SVG_ZOOM, MATH_ZOOM = 3.0, 4.0  # a figure's / a formula's SVG is drawn this many times its size (pt -> px)
BULLETS = ("‧", "○", "●")
ADMONITIONS = ("note", "tip", "important", "warning", "caution")
WARNING_HINT = {"warning": "(警告)", "caution": "(警告)"}
_CJK = "\u2e80-\u9fff\u3000-\u303f\uff00-\uffef"
_CJK_RE = re.compile(f"[{_CJK}]")
_NL_BETWEEN_CJK = re.compile(f"(?<=[{_CJK}])\\s*\\n\\s*(?=[{_CJK}])")
_SPACES = re.compile(r"\s+")
OLE_MAGIC = b"\xd0\xcf\x11\xe0"  # a Word 97-2003 file (.doc / .dot)
TEMPLATE_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml"
DOCUMENT_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


# ---------------------------------------------------------------- the template
def normalize_template(data: bytes) -> bytes:
    """A .docx made out of what the user uploaded: a .dotx is a .docx with another content type (python-docx refuses it).
    Raises ValueError with a message the user can read."""
    if data.startswith(OLE_MAGIC):
        raise ValueError("這是舊版 Word 檔（.dot / .doc）；請先用 Word 開啟，另存成 .docx 或 .dotx 再選取")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if "word/document.xml" not in names or "[Content_Types].xml" not in names:
                raise ValueError("這不是 Word 檔（.docx / .dotx）")
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w:
                for item in z.infolist():
                    blob = z.read(item.filename)
                    if item.filename == "[Content_Types].xml":
                        blob = blob.replace(TEMPLATE_CT.encode(), DOCUMENT_CT.encode())
                    w.writestr(item, blob)
    except zipfile.BadZipFile as e:
        raise ValueError("這不是 Word 檔（.docx / .dotx）") from e
    return out.getvalue()


def check_template(data: bytes) -> tuple[bytes, list[str]]:
    """(the template as a .docx, the names of the styles it lacks); ValueError if it cannot be used."""
    docx = normalize_template(data)
    try:
        doc = Document(io.BytesIO(docx))
    except Exception as e:  # noqa: BLE001 - whatever python-docx says, the user needs a sentence
        raise ValueError("無法讀取這個 Word 檔，檔案可能已損毀") from e
    have = {s.name for s in doc.styles}
    return docx, [n for n in STYLE.values() if n not in have and ALIASES.get(n) not in have]


def _new_document(template: bytes | None) -> Document:
    """The template (emptied: its instructions are not part of the book) or a plain A4 document; the page layout, the page
    number in the footer and the styles stay."""
    if template:
        doc = Document(io.BytesIO(normalize_template(template)))
    else:
        doc = Document()
        sec = doc.sections[0]
        sec.page_width, sec.page_height = Mm(210), Mm(297)  # A4, 2 cm margins like the template
        sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Cm(2)
        normal = doc.styles["Normal"]
        normal.font.size = Pt(12)
        normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "新細明體")
    body = doc.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)
    return doc


def _ensure_styles(doc: Document) -> dict[str, str]:
    """{key of STYLE: name to use}, creating (plainly) the styles the template does not have."""
    have = {s.name: s for s in doc.styles}
    names: dict[str, str] = {}
    for key, name in STYLE.items():
        if name in have:
            names[key] = name
        elif ALIASES.get(name) in have:
            names[key] = ALIASES[name]
        else:
            kind = WD_STYLE_TYPE.CHARACTER if key in CHAR_STYLES else WD_STYLE_TYPE.TABLE if key == "grid" else WD_STYLE_TYPE.PARAGRAPH
            style = doc.styles.add_style(name, kind)
            names[key] = name
            if key == "grid":
                base = have.get("Table Grid")
                if base is not None:
                    style.base_style = base
                continue
            font = style.font
            spec = FALLBACK.get(key, {})
            if "font" in spec:
                font.name = spec["font"]
            if "size" in spec:
                font.size = Pt(spec["size"])
            font.bold = True if spec.get("bold") else None
            font.italic = True if spec.get("italic") else None
            if spec.get("sup"):
                font.superscript = True
            if spec.get("subs"):
                font.subscript = True
            if "color" in spec:
                font.color.rgb = RGBColor.from_string(spec["color"])
            if kind == WD_STYLE_TYPE.PARAGRAPH:
                if "Normal" in have:
                    style.base_style = have["Normal"]
                if "left_cm" in spec:
                    style.paragraph_format.left_indent = Cm(spec["left_cm"])
                if key in OUTLINE_LEVEL:  # the headings show in Word's navigation pane
                    lvl = OxmlElement("w:outlineLvl")
                    lvl.set(qn("w:val"), str(OUTLINE_LEVEL[key]))
                    style.element.get_or_add_pPr().append(lvl)
    return names


# ---------------------------------------------------------------- inline pieces
@dataclass
class _Run:
    text: str
    bold: bool = False
    italic: bool = False
    sup: bool = False
    sub: bool = False
    comment: bool = False


@dataclass
class _Pic:
    data: bytes
    width: float  # pt
    raise_pt: float = 0.0


_BREAK = object()


@dataclass(frozen=True)
class _Ctx:
    """How the paragraphs of a block are written: the paragraph style and which style bold text / italic text takes."""
    pstyle: str
    bold: str
    italic: bool = True
    code: bool = False


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _cls(el: ET.Element) -> set[str]:
    return set((el.get("class") or "").split())


def _squash(text: str) -> str:
    """Whitespace of running text: a line break between two Chinese characters is no space (HTML would make one)."""
    text = text.replace("\u200b", "")
    return _SPACES.sub(" ", _NL_BETWEEN_CJK.sub("", text))


def _plain(el: ET.Element) -> str:
    return _squash("".join(el.itertext())).strip()


def _child(el: ET.Element, tag: str, cls: str | None = None) -> ET.Element | None:
    return next((c for c in el if _tag(c) == tag and (cls is None or cls in _cls(c))), None)


def _title_of(el: ET.Element) -> ET.Element | None:
    return _child(el, "div", "title")


def _trim(runs: list) -> list:
    """No space at the start and the end of a paragraph."""
    runs = [r for r in runs if not (isinstance(r, _Run) and not r.text)]
    while runs and isinstance(runs[0], _Run) and not runs[0].text.strip():
        runs.pop(0)
    while runs and isinstance(runs[-1], _Run) and not runs[-1].text.strip():
        runs.pop()
    if runs and isinstance(runs[0], _Run):
        runs[0] = replace(runs[0], text=runs[0].text.lstrip())
    if runs and isinstance(runs[-1], _Run):
        runs[-1] = replace(runs[-1], text=runs[-1].text.rstrip())
    return runs


class _Builder:
    def __init__(self, doc: Document, names: dict[str, str], images_dir: Path | None, math: dict[str, str] | None,
                 progress: Callable[[str, float, int], None]):
        self.doc, self.names, self.images_dir, self.math, self.tick = doc, names, images_dir, math or {}, progress
        section = doc.sections[-1]
        self.text_width = (section.page_width - section.left_margin - section.right_margin) / 12700  # pt
        self.target = doc  # where paragraphs go: the document, or a table cell
        self.reuse = None  # the empty first paragraph of the cell being filled
        self.page = 0  # the source page of the block being written (from the anchors)
        self.formulas: dict[int, str] = {}  # id(element of a formula) -> its file number (p032-eq1), see `number_formulas`
        self.done, self.total = 0, 1
        self._pictures: dict[str, tuple[bytes, float] | None] = {}

    # ---- styles and paragraphs
    def s(self, key: str) -> str:
        return self.names[key]

    def ctx(self, kind: str) -> _Ctx:
        return {
            "body": _Ctx(self.s("body"), self.s("bold")),
            "item": _Ctx(self.s("item"), self.s("bold")),
            "item2": _Ctx(self.s("item2"), self.s("bold")),
            "box": _Ctx(self.s("box"), self.s("bold")),
            "note": _Ctx(self.s("note"), self.s("bold")),
            "caption": _Ctx(self.s("caption"), self.s("cap_bold"), italic=False),
            "cell": _Ctx(self.s("cell"), self.s("bold")),
            "head": _Ctx(self.s("head"), self.s("bold")),
            "code": _Ctx(self.s("code"), self.s("code_bold"), italic=False, code=True),
        }[kind]

    def new_paragraph(self, style: str):
        if self.reuse is not None:
            p, self.reuse = self.reuse, None
        else:
            p = self.target.add_paragraph()
        p.style = style
        return p

    def line(self, text: str, style_key: str):
        """A paragraph of one plain text (a text mark such as `#項`)."""
        p = self.new_paragraph(self.s(style_key))
        if text:
            p.add_run(text)
        return p

    # ---- pictures
    def picture(self, src: str, width_attr: str | None = None) -> tuple[bytes, float] | None:
        """(PNG or JPEG bytes, width in pt) of an `images/<name>` or `math/<name>.svg` source, or None."""
        key = f"{src}|{width_attr}"
        if key not in self._pictures:
            try:
                self._pictures[key] = self._load_picture(src, width_attr)
            except Exception:  # noqa: BLE001 - one broken picture must not stop the export
                self._pictures[key] = None
        return self._pictures[key]

    def _load_picture(self, src: str, width_attr: str | None) -> tuple[bytes, float] | None:
        if src.startswith("math/") and src.endswith(".svg"):
            name = src[5:-4]
            svg = self.math.get(name)
            if not (MATH_NAME.fullmatch(name) and isinstance(svg, str)):
                return None
            with pymupdf.open(stream=flatten_svg_viewports(svg).encode("utf-8"), filetype="svg") as d:
                png = d[0].get_pixmap(matrix=pymupdf.Matrix(MATH_ZOOM, MATH_ZOOM), alpha=True).tobytes("png")
                width = float(width_attr) if width_attr else d[0].rect.width
            return png, min(width, self.text_width)
        m = IMG_SRC.fullmatch(src)
        if not m or self.images_dir is None or not (Path(self.images_dir) / m.group(1)).is_file():
            return None
        path = Path(self.images_dir) / m.group(1)
        if path.suffix == ".svg":
            with pymupdf.open(str(path)) as d:
                png = d[0].get_pixmap(matrix=pymupdf.Matrix(SVG_ZOOM, SVG_ZOOM), alpha=False).tobytes("png")
                width = d[0].rect.width
            return png, min(max(width, 40), self.text_width)
        pix = pymupdf.Pixmap(str(path))
        return path.read_bytes(), min(max(pix.width * 0.5, 40), self.text_width)  # their size follows the pixels, as in the PDF

    def add_picture(self, p, pic: _Pic) -> None:
        run = p.add_run()
        run.add_picture(io.BytesIO(pic.data), width=Pt(pic.width))
        if pic.raise_pt:
            pos = OxmlElement("w:position")
            pos.set(qn("w:val"), str(round(pic.raise_pt * 2)))  # half points; negative = lowered, like CSS vertical-align
            run._r.get_or_add_rPr().append(pos)

    # ---- text with its marks
    def inline(self, el: ET.Element, st: dict | None = None, pre: bool = False) -> list:
        out: list = []
        self._inline_children(el, st or {}, out, pre)
        return out

    def _text(self, text: str, st: dict, out: list, pre: bool) -> None:
        text = text.replace("\u200b", "") if pre else _squash(text)
        if text:
            out.append(_Run(text, **st))

    def _inline_children(self, el: ET.Element, st: dict, out: list, pre: bool) -> None:
        if el.text:
            self._text(el.text, st, out, pre)
        for ch in el:
            self._inline_element(ch, st, out, pre)
            if ch.tail:
                self._text(ch.tail, st, out, pre)

    def _inline_element(self, el: ET.Element, st: dict, out: list, pre: bool) -> None:
        tag, cls = _tag(el), _cls(el)
        if tag == "br":
            out.append(_BREAK)
            return
        if tag == "img":
            got = self.picture(el.get("src") or "", el.get("width"))
            if got:
                m = re.search(r"vertical-align:\s*(-?[\d.]+)pt", el.get("style") or "")
                out.append(_Pic(got[0], got[1], float(m.group(1)) if m else 0.0))
            return
        if tag == "sup" and "footnote" in cls:  # `footnote:[…]`: the mark of the template, the text follows at the end
            out.append(_Run(f"(●註{_plain(el).strip('[]')})"))
            return
        st = dict(st)
        if tag in ("strong", "b") or "hljs-strong" in cls:
            st["bold"] = True
        elif tag in ("em", "i", "cite"):
            st["italic"] = True
        elif tag == "sup":
            st["sup"] = True
        elif tag == "sub":
            st["sub"] = True
        elif "hljs-comment" in cls:
            st["comment"] = True
        self._inline_children(el, st, out, pre)

    def fill(self, p, runs: list, ctx: _Ctx) -> None:
        for r in runs if ctx.code else _trim(runs):  # (the indentation of program code is kept as it is)
            if isinstance(r, _Pic):
                self.add_picture(p, r)
            elif r is _BREAK:
                p.add_run().add_break()
            else:
                run = p.add_run(r.text)
                style = self.char_style(r, ctx)
                if style:
                    run.style = style

    def char_style(self, r: _Run, ctx: _Ctx) -> str | None:
        if r.sup:
            return self.s("sup")
        if r.sub:
            return self.s("sub_")
        if r.bold:
            return ctx.bold
        if r.comment and ctx.code:
            return self.s("comment")
        if r.italic and ctx.italic and not _CJK_RE.search(r.text):  # no italics for Chinese text (the template asks so)
            return self.s("italic")
        return None

    def paragraph(self, el: ET.Element, ctx: _Ctx, prefix: str = "", style: str | None = None):
        runs = _trim(self.inline(el))  # (trimmed first: the text after a prefix must not start with a space of its own)
        if prefix:
            runs.insert(0, _Run(prefix))
        p = self.new_paragraph(style or ctx.pstyle)
        self.fill(p, runs, ctx)
        return p

    # ---- blocks
    def number_formulas(self, tops: list[list[ET.Element]]) -> None:
        """Give every formula the number it has when it is saved from the page: `p<page>-eq<n>`, n counting from 1 on each page,
        inline and display formulas together, in the order of the text (the same as the page does). Needs the page anchors."""
        page = n = 0
        for top in tops:
            for el in top:
                for e in el.iter():
                    m = PAGE_ANCHOR.fullmatch(e.get("id") or "")
                    if m and int(m.group(1)) != page:
                        page, n = int(m.group(1)), 0
                    if page and _tag(e) in ("img", "code") and "math" in _cls(e):
                        n += 1
                        self.formulas[id(e)] = f"p{page:03d}-eq{n}"

    def note_page(self, el: ET.Element) -> None:
        for e in (el, *(c for c in el if _tag(c) in HEADING_OF)):
            m = PAGE_ANCHOR.fullmatch(e.get("id") or "")
            if m:
                self.page = int(m.group(1))

    def mark(self, word: str, hint: str = "", title: str = "", ref: str = "") -> str:
        """`#程 (原文p58) 標題`; `ref` (a figure's file number) takes the place of the page: `#圖 (p058-1) 圖說`."""
        page = f"({ref})" if ref else f"(原文p{self.page})" if self.page else ""
        return " ".join(x for x in (word + hint, page, title) if x)

    def blocks(self, children: list[ET.Element], ctx: _Ctx) -> None:
        i = 0
        while i < len(children):
            i += 1 + self.block(children[i], children[i + 1:], ctx)

    def block(self, el: ET.Element, following: list[ET.Element], ctx: _Ctx) -> int:
        """Write one block; returns how many of the blocks after it were used up with it (a figure takes its caption)."""
        tag, cls = _tag(el), _cls(el)
        self.note_page(el)
        if tag in HEADING_OF:
            self.heading(el, tag)
        elif tag == "p":
            self.simple_paragraph(el, ctx)
        elif tag in ("ul", "ol") or cls & {"ulist", "olist"}:
            self.list_block(el, ctx, 0, True)
        elif tag == "dl" or "dlist" in cls:
            self.description_list(el, ctx)
        elif tag == "pre" or cls & {"listingblock", "literalblock"}:
            self.code_block(el)
        elif "imageblock" in cls:
            return self.figure(el, following)
        elif tag == "table":
            self.table(el)
        elif "admonitionblock" in cls:
            self.admonition(el)
        elif cls & {"sidebarblock", "exampleblock"}:
            kids = _content(el)
            title = _title_of(el) or next((k for k in kids if _tag(k) == "div" and "title" in _cls(k)), None)  # (in a sidebar it is inside)
            self.box("", title, [k for k in kids if k is not title])
        elif tag == "blockquote" or cls & {"quoteblock", "verseblock"}:
            self.quote(el, ctx)
        elif "paragraph" in cls:
            title = _title_of(el)
            if title is not None:
                self.line(_plain(title), "body")
            for c in el:
                if c is not title:
                    self.block(c, [], ctx)
        elif "title" in cls:
            self.line(_plain(el), "body")
        elif el.get("id") == "footnotes":
            self.footnotes(el)
        elif tag == "hr":
            pass
        elif tag in ("div", "section", "article", "body", "root", "dd", "li"):
            self.blocks(list(el), ctx)  # sectN, sectionbody, content, openblock …: just their blocks
        else:
            text = _plain(el)
            if text:
                self.line(text, "body")
        return 0

    def heading(self, el: ET.Element, tag: str) -> None:
        key = HEADING_OF[tag]
        p = self.new_paragraph(self.s(key))
        text = _plain(el)
        if text:
            p.add_run(text)

    def simple_paragraph(self, el: ET.Element, ctx: _Ctx) -> None:
        if "mathdisp" in _cls(el) or self._only_pictures(el):  # a display formula: a picture on a line of its own
            p = self.new_paragraph(self.s("picture"))
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER  # a display formula stands in the middle, as in the book and the preview
            self.fill(p, self.inline(el), ctx)
            numbers = [self.formulas[id(e)] for e in el.iter() if id(e) in self.formulas]
            for number in numbers:  # like a figure: the mark with the file number of the formula (p032-eq1) on the line below
                self.line(self.mark("#圖", ref=number), "caption")
            if numbers:
                self.line("", "body")
        else:
            self.paragraph(el, ctx)

    def _only_pictures(self, el: ET.Element) -> bool:
        runs = _trim(self.inline(el))
        return bool(runs) and all(isinstance(r, _Pic) for r in runs)

    # ---- lists
    def list_block(self, el: ET.Element, ctx: _Ctx, depth: int, top: bool) -> None:
        lst = el if _tag(el) in ("ul", "ol") else next((c for c in el if _tag(c) in ("ul", "ol")), None)
        if lst is None:
            return
        title = _title_of(el) if lst is not el else None
        if title is not None:
            self.line(_plain(title), "body")
        if top:
            self.line("#項", "body")
        ordered = _tag(lst) == "ol"
        try:
            start = int(lst.get("start") or 1)
        except ValueError:
            start = 1
        item_ctx = self.ctx("item" if depth == 0 else "item2")
        for n, li in enumerate((c for c in lst if _tag(c) == "li")):
            if ordered:  # numbers, then a. b. c., then A. B. C. (the kinds the template names)
                label = f"{start + n}." if depth == 0 else f"{chr(ord('a' if depth == 1 else 'A') + n % 26)}."
            else:
                label = BULLETS[min(depth, len(BULLETS) - 1)]
            kids = list(li)
            first = kids[0] if kids and _tag(kids[0]) == "p" else None
            runs = [_Run(label + " ")]
            if first is not None:
                runs += self.inline(first)
                kids = kids[1:]
            elif li.text and li.text.strip():
                runs.append(_Run(_squash(li.text).strip()))
            p = self.new_paragraph(item_ctx.pstyle)
            self.fill(p, runs, item_ctx)
            for ch in kids:
                if _tag(ch) in ("ul", "ol") or _cls(ch) & {"ulist", "olist"}:
                    self.list_block(ch, ctx, depth + 1, False)
                else:
                    self.block(ch, [], item_ctx)
        if top:
            self.line("###", "body")

    def description_list(self, el: ET.Element, ctx: _Ctx) -> None:
        dl = el if _tag(el) == "dl" else next((c for c in el if _tag(c) == "dl"), el)
        for c in dl:
            if _tag(c) == "dt":
                p = self.new_paragraph(ctx.pstyle)
                self.fill(p, [_Run(r.text, True) if isinstance(r, _Run) else r for r in self.inline(c)], ctx)
            elif _tag(c) == "dd":
                self.blocks(list(c) if len(c) else [], ctx)

    # ---- program code
    def code_block(self, el: ET.Element) -> None:
        title = _title_of(el)
        pre = el if _tag(el) == "pre" else next((e for e in el.iter() if _tag(e) == "pre"), None)
        if pre is None:
            return
        lines: list[list[_Run]] = [[]]

        def add(text: str, st: dict) -> None:
            for k, part in enumerate(text.replace("\t", "    ").replace("\u200b", "").replace("\r", "").split("\n")):
                if k:
                    lines.append([])
                if part:
                    lines[-1].append(_Run(part, **st))

        def walk(e: ET.Element, st: dict) -> None:
            if e.text:
                add(e.text, st)
            for ch in e:
                c, st2 = _cls(ch), dict(st)
                if "hljs-comment" in c:
                    st2["comment"] = True
                if "hljs-strong" in c or _tag(ch) in ("b", "strong"):
                    st2["bold"] = True
                walk(ch, st2)
                if ch.tail:
                    add(ch.tail, st)

        walk(pre, {})
        while lines and not lines[-1]:
            lines.pop()
        ctx = self.ctx("code")
        self.line(self.mark("#程", "", _plain(title) if title is not None else ""), "body")
        for runs in lines:
            p = self.new_paragraph(ctx.pstyle)
            if runs:
                self.fill(p, runs, ctx)
        self.line("###", "body")

    # ---- figures
    def figure(self, el: ET.Element, following: list[ET.Element]) -> int:
        img = next((e for e in el.iter() if _tag(e) == "img"), None)
        pic = self.picture(img.get("src") or "", img.get("width")) if img is not None else None
        p = self.new_paragraph(self.s("picture"))
        if pic:
            self.add_picture(p, _Pic(pic[0], pic[1]))
        else:
            p.add_run(f"[{(img.get('alt') if img is not None else '') or '圖片'}]")
        caption_ctx = self.ctx("caption")
        used = 0
        title = _title_of(el)
        src = (img.get("src") or "") if img is not None else ""
        ref = Path(src).stem if src.startswith("images/") else ""  # the number the picture has when it is saved (p058-1)
        if title is not None:
            self.paragraph(title, caption_ctx, self.mark("#圖", ref=ref) + " ")
        elif following and "paragraph" in _cls(following[0]) and caption_number(_plain(following[0])):
            self.note_page(following[0])
            self.paragraph(following[0], caption_ctx, self.mark("#圖", ref=ref) + " ")
            used = 1
        else:
            self.line(self.mark("#圖", ref=ref), "caption")
        legend = following[used] if len(following) > used else None
        if legend is not None and _tag(legend) == "table" and _plain(next((c for c in legend if _tag(c) == "caption"), ET.Element("x"))).startswith("圖中文字"):
            texts = [_plain(row[1]) for row in legend.iter("tr") if len(row) > 1 and _tag(row[1]) == "td" and _plain(row[1])]
            self.line("---", "caption")
            if texts:
                self.line("   ".join(texts), "caption")  # their translations, in reading order (the template asks for this)
            used += 1
        self.line("", "body")  # a caption ends with an empty line
        return used

    # ---- tables
    def table(self, el: ET.Element) -> None:
        caption = _child(el, "caption")
        if caption is not None and _plain(caption):
            self.line(_plain(caption), "body")
        rows: list[list[tuple[ET.Element, bool]]] = []  # [(cell, is header)]
        for part in el:
            if _tag(part) in ("thead", "tbody", "tfoot"):
                for tr in part:
                    if _tag(tr) == "tr":
                        rows.append([(c, _tag(part) == "thead" or _tag(c) == "th") for c in tr if _tag(c) in ("td", "th")])
            elif _tag(part) == "tr":
                rows.append([(c, _tag(c) == "th") for c in part if _tag(c) in ("td", "th")])
        if not rows:
            return
        # where each cell goes (a cell can span columns and rows)
        taken: set[tuple[int, int]] = set()
        placed: list[tuple[int, int, int, int, ET.Element, bool]] = []
        ncols = 0
        for r, row in enumerate(rows):
            c = 0
            for cell, head in row:
                while (r, c) in taken:
                    c += 1
                cs, rs = _span(cell, "colspan"), _span(cell, "rowspan")
                for dr in range(rs):
                    for dc in range(cs):
                        taken.add((r + dr, c + dc))
                placed.append((r, c, rs, cs, cell, head))
                c += cs
                ncols = max(ncols, c)
        nrows = max(r + rs for r, _, rs, _, _, _ in placed)
        table = self.target.add_table(nrows, ncols)
        table.style = self.s("grid")
        table.autofit = False
        weights = [4] * ncols
        for r, c, rs, cs, cell, head in placed:
            tc = table.cell(r, c)
            saved_target, saved_reuse = self.target, self.reuse
            self.target, self.reuse = tc, tc.paragraphs[0]
            ctx = self.ctx("head" if head else "cell")
            self.cell_content(cell, ctx)
            if self.reuse is not None:
                self.reuse.style = ctx.pstyle
            self.target, self.reuse = saved_target, saved_reuse
            if cs == 1:
                weights[c] = max(weights[c], min(len(_plain(cell)), 40))
        total = sum(weights)  # column widths follow the text (at most the page width, so InDesign gets no oversized table)
        for c, w in enumerate(weights):
            width = int(self.text_width * w / total * 12700)
            for cell in table.columns[c].cells:
                cell.width = width
        for r, c, rs, cs, _, _ in placed:
            if rs > 1 or cs > 1:
                table.cell(r, c).merge(table.cell(r + rs - 1, c + cs - 1))
        for r, row in enumerate(rows):  # the header rows are repeated on every page the table runs over
            if row and all(h for _, h in row):
                trpr = table.rows[r]._tr.get_or_add_trPr()
                trpr.append(OxmlElement("w:tblHeader"))

    def cell_content(self, cell: ET.Element, ctx: _Ctx) -> None:
        kids = list(cell)
        if not kids:
            text = _squash(cell.text or "").strip()
            if text:
                p = self.new_paragraph(ctx.pstyle)
                p.add_run(text)
            return
        if cell.text and cell.text.strip():
            p = self.new_paragraph(ctx.pstyle)
            p.add_run(_squash(cell.text).strip())
        for ch in kids:
            if _tag(ch) == "p":
                self.paragraph(ch, ctx)
            elif _tag(ch) in ("div", "ul", "ol", "pre", "table", "dl") or _tag(ch) in HEADING_OF:
                self.block(ch, [], ctx)
            else:  # inline markup right in the cell
                p = self.new_paragraph(ctx.pstyle)
                self.fill(p, self.inline(cell), ctx)
                return

    # ---- boxes
    def admonition(self, el: ET.Element) -> None:
        kind = next((c for c in _cls(el) if c in ADMONITIONS), "note")
        content = next((e for e in el.iter() if _tag(e) == "td" and "content" in _cls(e)), None)
        kids = list(content) if content is not None else []
        title = next((k for k in kids if "title" in _cls(k) and _tag(k) == "div"), None)
        body = [k for k in kids if k is not title]
        hint = WARNING_HINT.get(kind, "")
        if title is None and len(body) == 1 and ("paragraph" in _cls(body[0]) or _tag(body[0]) == "p"):
            p = next((e for e in body[0].iter() if _tag(e) == "p"), body[0])  # a single paragraph: a short note with a symbol
            self.note_page(body[0])
            self.paragraph(p, self.ctx("note"), f"!!!{hint}")
        else:
            self.box(hint, title, body)

    def box(self, hint: str, title: ET.Element | None, body: list[ET.Element]) -> None:
        self.line(f"#框{hint}", "body")
        if title is not None and _plain(title):
            self.line(_plain(title), "box_title")
        self.blocks(body, self.ctx("box"))
        self.line("###", "body")

    def quote(self, el: ET.Element, ctx: _Ctx) -> None:
        bq = el if _tag(el) == "blockquote" else next((c for c in el.iter() if _tag(c) == "blockquote"), el)
        kids = list(bq)
        if kids:
            self.blocks(kids, ctx)
        elif _plain(bq):
            self.line(_plain(bq), "body")
        who = next((c for c in el.iter() if "attribution" in _cls(c)), None)
        if who is not None and _plain(who):
            self.line("—— " + _plain(who).lstrip("—– ").strip(), "body")

    def footnotes(self, el: ET.Element) -> None:
        for note in el.iter():
            if _tag(note) == "div" and "footnote" in _cls(note):
                a = next((c for c in note if _tag(c) == "a"), None)
                number = _plain(a) if a is not None else ""
                text = _plain(note)
                if number and text.startswith(number):
                    text = text[len(number):].lstrip(". ")
                self.line(f"(●註{number}) {text}", "body")


def _content(el: ET.Element) -> list[ET.Element]:
    """The blocks inside a sidebar / example (`<div class="content">`) or, without that wrapper, the element's own children."""
    box = _child(el, "div", "content")
    return list(box) if box is not None else list(el)


def _span(cell: ET.Element, attr: str) -> int:
    try:
        return max(1, int(cell.get(attr) or 1))
    except ValueError:
        return 1


def build_docx(title: str, chapters: list[Chapter], images_dir: Path | None = None, math: dict[str, str] | None = None,
               template: bytes | None = None, progress: Callable[[str, float, int], None] | None = None) -> bytes:
    """The Word file. `template`: a .docx / .dotx (see `check_template`) or None for plain styles. `math`: {name: SVG text} of the
    formulas (the chapters refer to them as `<img src="math/<name>.svg">`). `progress(phase, fraction, pages)` may raise to stop."""
    tick = progress or (lambda phase, fraction, pages=0: None)
    doc = _new_document(template)
    names = _ensure_styles(doc)
    builder = _Builder(doc, names, images_dir, math, tick)
    tops = []
    for c in chapters:
        root = ET.fromstring(f"<root>{_strip_ns(c.xhtml)}</root>")
        if len(root) == 1 and _tag(root[0]) == "div" and not root[0].get("class"):
            root = root[0]  # the page wraps each chapter in a plain <div>
        tops.append(list(root))
    builder.number_formulas(tops)
    builder.total = max(sum(len(t) for t in tops), 1)
    base = builder.ctx("body")
    for top in tops:
        i = 0
        while i < len(top):
            i += 1 + builder.block(top[i], top[i + 1:], base)
            builder.done += 1
            tick("docx", min(builder.done / builder.total, 0.99), 0)
    tick("finish", 0.0, 0)
    doc.core_properties.title = title.strip() or "PDFTran"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
