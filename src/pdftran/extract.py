"""Extract paragraphs from a text-based PDF with PyMuPDF."""

from __future__ import annotations

import base64
import re
import statistics
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, asdict, field
from pathlib import Path

import pymupdf

HEADER_FOOTER_BAND = 0.08  # fraction of page height treated as header/footer zone
HEADING_RATIO = 1.15  # font size vs. body size to be considered a heading


@dataclass
class Paragraph:
    text: str
    size: float = 0.0
    bold: bool = False
    heading: bool = False
    y0: float = 0.0
    y1: float = 0.0
    image: str = ""  # file name in the project's images/ folder: this "paragraph" is a picture; `text` is its marker
    caption: str = ""  # number of the figure caption belonging to this picture ("1-2" for "Figure 1-2"), if one was found
    labels: list[str] = field(default_factory=list)  # the translatable text inside the picture (a figure's labels), in reading order
    caption: str = ""  # number of the figure caption belonging to this picture ("1-2" for "Figure 1-2"), if one was found
    image: str = ""  # file name in the project's images/ folder: this "paragraph" is a picture; `text` is its marker

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Paragraph":
        return cls(**d)


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("-") and len(out) > 1 and out[-2].isalpha() and line[:1].islower():
            out = out[:-1] + line  # de-hyphenate a soft line-break
        elif _is_cjk(out[-1]) and _is_cjk(line[0]):
            out += line
        else:
            out += " " + line
    return out


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff"


def _norm_for_repeat(text: str) -> str:
    return re.sub(r"\d+", "#", text.strip().lower())


def _raw_page(page: pymupdf.Page) -> list[dict]:
    """Return text blocks of a page: text, avg size, bold, bbox."""
    blocks = []
    for b in page.get_text("dict", sort=True)["blocks"]:
        if b.get("type") != 0:
            continue
        lines, sizes, bold_chars, chars = [], [], 0, 0
        for line in b["lines"]:
            parts = []
            for span in line["spans"]:
                t = span["text"]
                parts.append(t)
                n = len(t.strip())
                if n:
                    sizes.extend([span["size"]] * n)
                    chars += n
                    if span["flags"] & 16 or "bold" in span["font"].lower():
                        bold_chars += n
            lines.append("".join(parts))
        text = _join_lines(lines)
        if not text:
            continue
        blocks.append(
            {
                "text": text,
                "size": statistics.fmean(sizes) if sizes else 0.0,
                "bold": chars > 0 and bold_chars / chars > 0.6,
                "x0": b["bbox"][0],
                "x1": b["bbox"][2],
                "x0": b["bbox"][0],
                "x1": b["bbox"][2],
                "y0": b["bbox"][1],
                "y1": b["bbox"][3],
                "chars": chars,
            }
        )
    return blocks


IMAGE_MARK = "[IMG:{}]"  # how a picture appears in the page source sent to the model (see pipeline.place_images)
MIN_IMAGE_SIDE = 10.0  # pt: smaller pictures are dots, bullets, rules (symbols and small icons are kept)
MIN_IMAGE_AREA = 150.0  # pt²
INLINE_IMAGE_HEIGHT = 1.6  # a small picture no taller than this many body lines, inside a block of text, is part of that line
REPEAT_GRID = 10.0  # pt: a picture counts as "in the same place" on another page when it is within this grid cell
BACKGROUND_SHARE = 0.8  # a picture covering this much of the page is a background / scan, not a figure
MAX_IMAGE_EDGE = 1800  # px, long edge of the saved picture
INLINE_PNG_LIMIT = 600_000  # bytes: a bigger PNG is saved as a JPEG instead


LABEL_MAX_CHARS = 60  # a short text block lying inside a picture is one of its labels (axis ticks, legend…)
LABEL_TOLERANCE = 3.0  # pt
NOTE_MAX_CHARS = 120  # a note in a figure: up to this long, if set smaller than NOTE_TEXT_SIZE of the body size
NOTE_TEXT_SIZE = 0.85
FIGURE_TEXT_SIZE = 0.75  # text set smaller than this share of the body size and lying in a figure is part of it, however long


def _is_figure_text(b: dict, body: float) -> bool:
    """A block that may belong to a figure: short, or set small (labels, a pseudocode box inside the drawing)."""
    if len(b["text"]) <= LABEL_MAX_CHARS:
        return True
    if body <= 0 or b["size"] <= 0:
        return False
    # small print, or a short note (a few lines) set a bit smaller than the body: "Existing phone line: 0-4KHz phone; …"
    return b["size"] <= body * FIGURE_TEXT_SIZE or (len(b["text"]) <= NOTE_MAX_CHARS and b["size"] <= body * NOTE_TEXT_SIZE)


Picture = tuple[float, float, float, float, str, str, list]  # (y0, y1, x0, x1, file name, caption number, labels)


def _is_label_of(b: dict, pic: Picture, body: float = 0.0) -> bool:
    y0, y1, x0, x1 = pic[:4]
    t = LABEL_TOLERANCE
    inside = b["x0"] >= x0 - t and b["x1"] <= x1 + t and b["y0"] >= y0 - t and b["y1"] <= y1 + t
    return inside and _is_figure_text(b, body)


# ---- figure captions and vector figures
_CAPTION = re.compile(r"\s*(?:Figure|Fig\.?|圖)\s*(\d+(?:\s*[.\-–—−]\s*\d+)*)(.*)", re.IGNORECASE | re.DOTALL)
CAPTION_MAX_CHARS = 500
CAPTION_GAP = 40.0  # pt: a raster picture this close above / below a caption belongs to it
VECTOR_MAX_GAP = 60.0  # pt between a vector figure's drawings and its caption (labels such as "Input layer" sit in between)
GROW_GAP = 18.0  # pt: drawings this close to the figure belong to it
LABEL_GAP = 14.0  # pt: short text this close above / below the figure is one of its labels
LABEL_SIDE_GAP = 32.0  # pt: … and beside it (level with the figure), where input / output names stand further out
MIN_VECTOR_SIZE = (20.0, 40.0)  # pt: (shorter side, longer side) - a tall narrow flow chart is a figure too


def normalize_caption_number(num: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"[–—−]", "-", num))


def caption_number(text: str) -> str | None:
    """"1-2" for a figure caption ("Figure 1-2  The perceptron", "圖 1-2 …"), else None.

    Body text that merely starts with a reference ("Figure 1-7 shows these data points…") is not a caption: after the
    number a caption has a separator (en / em space, colon, period, dash) or a capitalised / CJK word."""
    m = _CAPTION.match(text)
    if not m or len(text) > CAPTION_MAX_CHARS:
        return None
    rest = m.group(2)
    if rest:
        first, after = rest[0], rest.lstrip()[:1]
        separated = first in "    :：.．—–-"
        # (a separator glyph - a ♦ or ■ after the number - may come through as a control character or a symbol)
        word_start = first.isspace() and (after == "" or after.isupper() or ord(after) > 0x2E7F or unicodedata.category(after)[0] in "CS")
        if not (separated or word_start):
            return None
    return normalize_caption_number(m.group(1))


CAPTION_X_TOLERANCE = 60.0  # pt: a short caption need not sit under the figure, only in the same part of the page


def _x_near(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    return max(a.x0 - b.x1, b.x0 - a.x1, 0.0) <= CAPTION_X_TOLERANCE


def _distance(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    return max(a.x0 - b.x1, b.x0 - a.x1, a.y0 - b.y1, b.y0 - a.y1, 0.0)


def _rect(b: dict) -> pymupdf.Rect:
    return pymupdf.Rect(b["x0"], b["y0"], b["x1"], b["y1"])


def _caption_of(r: pymupdf.Rect, caps: list[tuple[dict, str]]) -> str:
    """Number of the caption right below / above the rectangle `r` ("" if none)."""
    best: tuple[float, str] | None = None
    for b, num in caps:
        cr = _rect(b)
        if not _x_near(r, cr):
            continue
        for d in (cr.y0 - r.y1, r.y0 - cr.y1):
            if -6 <= d <= CAPTION_GAP and (best is None or d < best[0]):
                best = (d, num)
    return best[1] if best else ""


def _has_prose(r: pymupdf.Rect, blocks: list[dict], skip: dict | None = None, body: float = 0.0) -> bool:
    """True if a long text block lies (mostly) inside `r`: then `r` is a text box / page area, not a figure."""
    for b in blocks:
        if b is skip or _is_figure_text(b, body):
            continue
        br = _rect(b)
        inter = br & r
        if not inter.is_empty and inter.width * inter.height > 0.25 * max(br.width * br.height, 1.0):
            return True
    return False


def _grow_region(seed, clusters, blocks, cap, above, body, page_h) -> pymupdf.Rect:
    """Grow `seed` over nearby drawings and short labels, never past the caption."""
    fits = (lambda r: r.y1 <= cap["y0"] - 0.5) if above else (lambda r: r.y0 >= cap["y1"] + 0.5)
    region = pymupdf.Rect(seed)
    for _ in range(40):
        grew = False
        for c in clusters:
            if _distance(region, c) <= GROW_GAP and not _has_prose(c, blocks, cap, body):
                new = region | c
                if new != region and fits(new):
                    region, grew = new, True
        for b in blocks:
            if b is cap or not _is_figure_text(b, body) or (body and b["size"] >= body * HEADING_RATIO) or _in_band(b, page_h):
                continue  # (a running head right above the drawing is not one of its labels)
            br = _rect(b)
            beside = br.y1 > region.y0 and br.y0 < region.y1  # level with the figure: input labels sit further out
            if _distance(region, br) <= (LABEL_SIDE_GAP if beside else LABEL_GAP):
                new = region | br
                if new != region and fits(new):
                    region, grew = new, True
        if not grew:
            break
    return region


def _vector_figures(page, blocks, caps, taken, body) -> list[tuple[pymupdf.Rect, str, dict, bool]]:
    """Figures drawn as vector graphics: the drawings right above (or below) a figure caption, with their labels.

    Tables and shaded text boxes are drawings too, but they either have no "Figure" caption or contain running text;
    only drawings tied to a caption and free of prose count as a figure."""
    prect = page.rect
    try:
        # final_filter=False keeps hairlines (an arrow or a dimension line is 0pt high): they belong to a figure. The
        # rectangles are widened a little because a zero-height rectangle counts as empty and drops out of unions.
        clusters = [pymupdf.Rect(c.x0 - .5, c.y0 - .5, c.x1 + .5, c.y1 + .5) for c in page.cluster_drawings(final_filter=False)]
    except Exception:  # noqa: BLE001
        return []
    clusters = [c for c in clusters if c.width * c.height < BACKGROUND_SHARE * prect.width * prect.height]
    found: list[tuple[pymupdf.Rect, str, dict, bool]] = []
    for cap, num in caps:
        cr = _rect(cap)
        if any(0 <= cr.y0 - t.y1 <= CAPTION_GAP and _x_near(t, cr) for t in taken):
            continue  # a raster picture right above the caption is the figure already
        for above in (True, False):
            gap = (lambda c: cr.y0 - c.y1) if above else (lambda c: c.y0 - cr.y1)
            seeds = [c for c in clusters if max(c.width, c.height) >= 30 and -6 <= gap(c) <= VECTOR_MAX_GAP and _x_near(c, cr)]
            if not seeds:
                continue
            seed = min(seeds, key=lambda c: (gap(c), -c.width * c.height))
            region = _grow_region(seed, clusters, blocks, cap, above, body, prect.height)
            ok = min(region.width, region.height) >= MIN_VECTOR_SIZE[0] and max(region.width, region.height) >= MIN_VECTOR_SIZE[1]
            ok = ok and not _has_prose(region, blocks, cap, body) and not _in_band({"y0": region.y0, "y1": region.y1}, prect.height)
            ok = ok and not any((region & t).get_area() > 0.3 * min(region.get_area(), t.get_area()) for t in taken)
            ok = ok and not any((region & f[0]).get_area() > 0.5 * min(region.get_area(), f[0].get_area()) for f in found)
            if ok:
                found.append((region, num, cap, above))
                break
    return found


DIAGRAM_MIN_SHARE = 0.25  # an uncaptioned diagram fills at least this share of the page
DIAGRAM_MIN_LABELS = 8  # … holds at least this many short texts (node names, dates) …
DIAGRAM_MIN_SLANTS = 10  # … and at least this many slanted lines / curves: tables and boxes are all horizontal and vertical


def _uncaptioned_diagram(page, blocks, taken, body) -> pymupdf.Rect | None:
    """A page-sized diagram without a "Figure N" caption (a family tree, a timeline): one big drawing that holds many
    short labels and no running text, and that is not a table (a table's rules are all horizontal / vertical)."""
    prect = page.rect
    try:
        clusters = [pymupdf.Rect(c.x0 - .5, c.y0 - .5, c.x1 + .5, c.y1 + .5) for c in page.cluster_drawings(final_filter=False)]
    except Exception:  # noqa: BLE001
        return None
    page_area = prect.width * prect.height
    big = [c for c in clusters if DIAGRAM_MIN_SHARE * page_area <= c.width * c.height < BACKGROUND_SHARE * page_area]
    if len(big) != 1:
        return None
    region = pymupdf.Rect(big[0])
    for _ in range(10):  # the rest of the drawing: a diagram is often several clusters (a starburst or a callout next to the main
        grew = False     # body); every cluster that touches or lies close to it belongs to it
        for c in clusters:
            if c.width * c.height < BACKGROUND_SHARE * page_area and _distance(region, c) <= GROW_GAP and not _has_prose(c, blocks, None, body):
                new = region | c
                if new != region:
                    region, grew = new, True
        if not grew:
            break
    near = region + (-6, -6, 6, 6)
    labels = [b for b in blocks if _is_figure_text(b, body) and not (_rect(b) & near).is_empty]
    if len(labels) < DIAGRAM_MIN_LABELS or _has_prose(region, blocks, None, body):
        return None
    if sum(len(b["text"]) > LABEL_MAX_CHARS for b in labels) >= 2:
        return None  # several long passages, even if set small: a page of a document (a reproduced patent), not a diagram
    for b in labels:  # a label sticking out past the drawing's edge belongs to the figure
        region |= _rect(b)
    if _in_band({"y0": region.y0, "y1": region.y1}, prect.height) or any(not (region & t).is_empty for t in taken):
        return None
    slants = 0
    for d in page.get_drawings():
        if (pymupdf.Rect(d["rect"]) + (-1, -1, 1, 1)).intersects(region):  # (a hairline's rectangle is empty)
            for it in d["items"]:
                if it[0] == "c" or (it[0] == "l" and abs(it[1].x - it[2].x) > 1 and abs(it[1].y - it[2].y) > 1):
                    slants += 1
    return region if slants >= DIAGRAM_MIN_SLANTS else None


def figure_labels(blocks: list[dict], r: pymupdf.Rect, skip: dict | None = None) -> list[str]:
    """The text inside a figure that is worth translating (words, not numbers or lone symbols), in reading order."""
    t = LABEL_TOLERANCE
    inside = [
        b for b in blocks
        if b is not skip and len(b["text"]) <= LABEL_MAX_CHARS
        and b["x0"] >= r.x0 - t and b["x1"] <= r.x1 + t and b["y0"] >= r.y0 - t and b["y1"] <= r.y1 + t
    ]
    inside.sort(key=lambda b: (round(b["y0"] / 6), b["x0"]))
    out: list[str] = []
    for b in inside:
        text = " ".join(b["text"].split())
        if re.search(r"[A-Za-z]{3,}", text) and text not in out:
            out.append(text)
    return out


MAX_SVG_BYTES = 3_000_000  # a figure whose vector drawing is bigger than this is saved as a PNG instead
_INVERT = bytes(255 - i for i in range(256))
_JPEG_URI = re.compile(r'data:image/jpeg;base64,([A-Za-z0-9+/=\s]+)"')


def rgb_jpegs(svg: str) -> str:
    """Turn the CMYK JPEG pictures inside an SVG into RGB ones.

    Browsers show an Adobe CMYK JPEG (its values are stored inverted; a PDF corrects that with /Decode, the SVG
    loses it) as a black rectangle, or not at all."""
    def fix(m: re.Match) -> str:
        try:
            raw = base64.b64decode(m.group(1))
            pix = pymupdf.Pixmap(raw)
            if pix.colorspace is None or pix.colorspace.n != 4:
                return m.group(0)
            if b"Adobe" in raw[:40]:  # the APP14 marker, right after the start of the file
                # invert_irect() leaves the K channel alone, so invert every byte
                pix = pymupdf.Pixmap(pix.colorspace, pix.width, pix.height, bytes(pix.samples).translate(_INVERT), False)
            rgb = pymupdf.Pixmap(pymupdf.csRGB, pix)
            return "data:image/jpeg;base64," + base64.b64encode(rgb.tobytes("jpeg", jpg_quality=90)).decode() + '"'
        except Exception:  # noqa: BLE001 - leave the picture as it was
            return m.group(0)
    return _JPEG_URI.sub(fix, svg) if "image/jpeg" in svg else svg


def _save_svg(doc: pymupdf.Document, page: pymupdf.Page, clip: pymupdf.Rect, images_dir: Path, stem: str) -> str | None:
    """The part `clip` of the page as an SVG with the text turned into paths (no fonts needed, nothing selectable).

    A one-page PDF showing just that part is made first (the drawings stay vector), then written out as SVG."""
    try:
        part = pymupdf.open()
        sheet = part.new_page(width=clip.width, height=clip.height)
        sheet.show_pdf_page(sheet.rect, doc, page.number, clip=clip)
        svg = rgb_jpegs(sheet.get_svg_image(text_as_path=True))
        part.close()
    except Exception:  # noqa: BLE001 - the caller falls back to a PNG
        return None
    if not svg or len(svg) > MAX_SVG_BYTES or "<script" in svg.lower():
        return None
    images_dir.mkdir(parents=True, exist_ok=True)
    name = f"{stem}.svg"
    (images_dir / name).write_text(svg, encoding="utf-8")
    return name


def _save_pixmap(pix: pymupdf.Pixmap, images_dir: Path, stem: str) -> str:
    """Save as PNG (JPEG when the PNG gets big); returns the file name."""
    data, ext = pix.tobytes("png"), "png"
    if len(data) > INLINE_PNG_LIMIT:
        data, ext = pix.tobytes("jpeg", jpg_quality=85), "jpg"
    name = f"{stem}.{ext}"
    images_dir.mkdir(parents=True, exist_ok=True)
    (images_dir / name).write_bytes(data)
    return name


def save_region(doc: pymupdf.Document, page: pymupdf.Page, clip: pymupdf.Rect, images_dir: Path, stem: str) -> str | None:
    """Save the part `clip` of a page as a picture: an SVG when it can be one, else a PNG (a figure the SVG route cannot do:
    too big, odd content). Returns the file name, None if even that fails."""
    name = _save_svg(doc, page, clip, images_dir, stem)
    if name is not None:
        return name
    try:
        zoom = max(1.5, min(3.0, MAX_IMAGE_EDGE / max(clip.width, clip.height)))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
        return _save_pixmap(pix, images_dir, stem)
    except Exception:  # noqa: BLE001
        return None


DRAWING_MIN_SIDE = 10.0  # pt: a vector drawing is at least this wide and tall …
DRAWING_MIN_AREA = 150.0  # pt²
DRAWING_MAX_SHARE = 0.6  # … and fills at most this share of the page (more is a background or a frame)
STROKE_GAP = 18.0  # pt: curved / slanted strokes this close belong to the same drawing
PLAIN_LINE_WIDTH = 2.0  # pt: a straight line this thin next to a drawing is part of it (wires, arrows, leader lines)
MIN_STROKES = 6  # curves and slanted lines a drawing is made of (a rule, an arc or a radical sign has fewer)


def _stroke_count(items: list) -> int:
    """How many of a drawing's segments are curves or slanted lines: boxes, rules and table lines have none."""
    n = 0
    for it in items:
        if it[0] in ("c", "qu"):
            n += 1
        elif it[0] == "l" and abs(it[1].x - it[2].x) > 1 and abs(it[1].y - it[2].y) > 1:
            n += 1
    return n


def _outlined(d: dict) -> bool:
    """A box drawn as an outline: a visible stroke and no (or a white) fill. Fills (shaded bars, backgrounds) are not."""
    pale = lambda c: c is None or all(v >= 0.95 for v in c)  # noqa: E731
    return not pale(d.get("color")) and pale(d.get("fill"))


def _vector_drawings(page, blocks, avoid: list[pymupdf.Rect], body: float) -> list[pymupdf.Rect]:
    """Vector pictures, whatever their size and with or without a caption: icons and symbols, sketches, diagrams.

    What makes a drawing a picture is how it is drawn: curves and slanted lines (a table, a shaded box or a rule is made of
    rectangles and horizontal / vertical lines only). Nearby strokes form one drawing; the short texts lying on it are its
    labels (they go into the picture). Not a picture: a group with fewer than `MIN_STROKES` strokes, one with running text on it
    (a rounded text box), one in the header / footer band, one that overlaps a picture found already (`avoid`)."""
    prect = page.rect
    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001
        return []
    page_area = prect.width * prect.height
    seeds: list[list] = []  # [rect, strokes]: drawings made of curves / slanted lines
    plain: list[pymupdf.Rect] = []  # thin lines and outlined boxes: they join a picture they touch
    for d in drawings:
        r = pymupdf.Rect(d["rect"])
        if r.width * r.height >= DRAWING_MAX_SHARE * page_area:
            continue
        r = pymupdf.Rect(r.x0 - .5, r.y0 - .5, r.x1 + .5, r.y1 + .5)
        n = _stroke_count(d["items"])
        if n:
            seeds.append([r, n])
        elif min(r.width, r.height) <= PLAIN_LINE_WIDTH + 1 or (_outlined(d) and not _has_prose(r, blocks, None, body)):
            plain.append(r)  # a thin line (wire, arrow shaft, rule) or an outlined box with at most a short label (a flow chart node)

    def join(groups: list[list]) -> list[list]:
        merged: list[list] = []
        for rect, n in groups:
            new = [pymupdf.Rect(rect), n]
            for g in [g for g in merged if _distance(g[0], new[0]) <= STROKE_GAP]:
                new[0] |= g[0]
                new[1] += g[1]
                merged.remove(g)
            merged.append(new)
        return merged

    groups = join(seeds)
    for _ in range(10):  # plain lines next to a drawing belong to it; that can bring two drawings together
        taken_now = [r for r in plain if any(_distance(g[0], r) <= STROKE_GAP for g in groups)]
        if not taken_now:
            break
        plain = [r for r in plain if r not in taken_now]
        groups = join(groups + [[r, 0] for r in taken_now])
    regions = [[pymupdf.Rect(g[0]), g[1]] for g in groups]
    for _ in range(6):
        for reg in regions:  # the short texts on the drawing are part of it (and may reach past its edge)
            near = reg[0] + (-LABEL_TOLERANCE, -LABEL_TOLERANCE, LABEL_TOLERANCE, LABEL_TOLERANCE)
            for b in blocks:
                if len(b["text"]) <= LABEL_MAX_CHARS and not (body and b["size"] >= body * HEADING_RATIO) and not (_rect(b) & near).is_empty:
                    reg[0] |= _rect(b)
        fused: list[list] = []
        for rect, n in regions:  # with their labels, pieces of one figure touch or overlap: they are one figure
            for f in [f for f in fused if _distance(f[0], rect) <= LABEL_TOLERANCE]:
                rect = rect | f[0]
                n += f[1]
                fused.remove(f)
            fused.append([rect, n])
        settled = len(fused) == len(regions)
        regions = fused
        if settled:
            break
    out: list[pymupdf.Rect] = []
    for region, n in regions:
        if n < MIN_STROKES:
            continue
        area = region.width * region.height
        if min(region.width, region.height) < DRAWING_MIN_SIDE or not DRAWING_MIN_AREA <= area <= DRAWING_MAX_SHARE * page_area:
            continue
        if _in_band({"y0": region.y0, "y1": region.y1}, prect.height) or _has_prose(region, blocks, None, body):
            continue
        if sum(len(b["text"]) > LABEL_MAX_CHARS and (_rect(b) & region) == _rect(b) for b in blocks) >= 2:
            continue  # several long passages lie wholly in it, even in small print: a page of a document (a reproduced patent), not a drawing
        if any((region & a).get_area() > 0.3 * min(region.get_area(), a.get_area()) for a in avoid + out):
            continue
        out.append(region)
    return sorted(out, key=lambda r: (r.y0, r.x0))

def _inline_in_text(r: pymupdf.Rect, blocks: list[dict], body: float) -> bool:
    """A small picture lying inside a block of text, no taller than a line or two (an inline symbol): it is part of that sentence."""
    if r.height > max(body * INLINE_IMAGE_HEIGHT, 14.0):
        return False
    c = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
    return any(b["x0"] <= c[0] <= b["x1"] and b["y0"] <= c[1] <= b["y1"] and len(b["text"]) > 3 for b in blocks)


def _place_key(im: dict) -> tuple:
    """What makes two pictures "the same one in the same place": the image's identity and its position on a coarse grid."""
    x0, y0, *_ = im["bbox"]
    return (im["xref"], round(x0 / REPEAT_GRID), round(y0 / REPEAT_GRID))


def _merge_rasters(page, kept: list[tuple[pymupdf.Rect, dict]], blocks: list[dict], body: float) -> list[tuple[pymupdf.Rect, dict, int]]:
    """Pictures that are parts of one figure (a network diagram made of many small icons and the lines between them) become one.

    Raster pictures and vector drawings lying within `GROW_GAP` of each other are chained together; a chain holding two or
    more raster pictures is one figure (unless running text lies in it: then it is a page area, not a figure). Returns
    (rectangle, image info, number of pictures in it); a picture that stands alone is returned as it is (count 1)."""
    if len(kept) < 2:
        return [(r, im, 1) for r, im in kept]
    try:  # the single strokes, not `cluster_drawings`: its clusters can swallow the text around the figure
        prect = page.rect
        drawings = [pymupdf.Rect(d["rect"]) + (-.5, -.5, .5, .5) for d in page.get_drawings()]
        # the caption's own ornaments (a ♦, a rule under it) are not the figure's
        captions = [_rect(b) + (0, -4, 0, 8) for b in blocks if caption_number(b["text"])]
        drawings = [c for c in drawings if c.width * c.height < DRAWING_MAX_SHARE * prect.width * prect.height
                    and not _has_prose(c, blocks, None, body) and not any(not (c & k).is_empty for k in captions)]
    except Exception:  # noqa: BLE001
        drawings = []
    nodes: list[list] = [[pymupdf.Rect(r), [(r, im)]] for r, im in kept]  # [rectangle, pictures in it]
    for _ in range(30):
        changed = False
        a = 0
        while a < len(nodes):  # groups that came within reach of each other are one
            b = a + 1
            while b < len(nodes):
                if _distance(nodes[a][0], nodes[b][0]) <= GROW_GAP:
                    nodes[a][0] |= nodes[b][0]
                    nodes[a][1] += nodes[b][1]
                    del nodes[b]
                    changed = True
                else:
                    b += 1
            a += 1
        rest = []
        for d in drawings:  # a stroke near a group belongs to it
            near = next((n for n in nodes if _distance(n[0], d) <= GROW_GAP), None)
            if near is None:
                rest.append(d)
            else:
                near[0] |= d
                changed = True
        drawings = rest
        if not changed:
            break
    out: list[tuple[pymupdf.Rect, dict, int]] = []
    for rect, members in nodes:
        if len(members) == 1:
            out.append((members[0][0], members[0][1], 1))
        elif len(members) > 1:
            if _has_prose(rect, blocks, None, body):
                out.extend((r, im, 1) for r, im in members)
            else:
                out.append((rect & page.rect, members[0][1], len(members)))
    out.sort(key=lambda t: (t[0].y0, t[0].x0))
    return out


def _extract_images(doc: pymupdf.Document, images_dir: Path, raw: list[list[dict]], body: float, stats: dict | None = None,
                    checkpoint: Callable[[float], None] | None = None) -> list[list[Picture]]:
    """Save the pictures of every page; per page a list of (y0, y1, x0, x1, file name, caption number), top to bottom.

    Raster pictures (`p002-1.png`) and vector figures (`p003-v1.png`). A vector figure is found through its caption
    (see `_vector_figures`), as a page-sized diagram, or as any drawing made of curves and slanted lines (see `_vector_drawings`): drawings in
    real documents are mostly table rules and shaded text boxes, whose text is extracted as text already, so grabbing every
    drawing would duplicate it.

    `stats` counts what was left out on purpose: "small" (dots and rules), "inline" (symbols inside a line of text),
    "repeated" (the same picture in the same place on at least half of the pages: a logo, an ornament).
    """
    n_pages = len(doc)
    infos: list[list[dict]] = []
    seen_on: dict[tuple, set[int]] = {}
    for i, page in enumerate(doc):
        if checkpoint:
            checkpoint(1 / 3 + i / (3 * n_pages))
        try:
            # not xrefs=True: PyMuPDF then decodes every image of every page into a pixmap just to hash it (minutes on
            # a PDF full of big scans). The image's size / stream length identify a repeated logo well enough.
            found = page.get_image_info()
        except Exception:  # noqa: BLE001 - a broken page must not stop the others
            found = []
        for im in found:
            im["xref"] = (im.get("width"), im.get("height"), im.get("size"), im.get("bpc"))
        infos.append(found)
        for im in found:
            seen_on.setdefault(_place_key(im), set()).add(i)
    # a logo or ornament comes back in the same place on page after page; the same picture elsewhere is a figure used again
    repeated = {k for k, pages in seen_on.items() if n_pages >= 3 and len(pages) >= max(3, n_pages // 2)}
    stats = stats if stats is not None else {}

    result: list[list[Picture]] = []
    for i, page in enumerate(doc):
        if checkpoint:
            checkpoint(2 / 3 + i / (3 * n_pages))
        page_rect, found, out = page.rect, infos[i], []
        caps = [(b, n) for b in raw[i] if (n := caption_number(b["text"]))]
        taken: list[pymupdf.Rect] = []
        kept: list[tuple[pymupdf.Rect, dict]] = []
        for im in found:
            r = pymupdf.Rect(im["bbox"]) & page_rect
            if r.is_empty:
                continue
            if _place_key(im) in repeated:
                stats["repeated"] = stats.get("repeated", 0) + 1
                continue
            if min(r.width, r.height) < MIN_IMAGE_SIDE or r.width * r.height < MIN_IMAGE_AREA:
                stats["small"] = stats.get("small", 0) + 1
                continue
            if _inline_in_text(r, raw[i], body):
                stats["inline"] = stats.get("inline", 0) + 1
                continue
            if r.width * r.height >= BACKGROUND_SHARE * page_rect.width * page_rect.height:
                continue
            if _in_band({"y0": r.y0, "y1": r.y1}, page_rect.height):
                continue
            kept.append((r, im))
        for r, im, parts in _merge_rasters(page, kept, raw[i], body):
            try:
                if parts > 1:  # several small pictures and their connecting lines: one figure, drawn as it is on the page
                    clip = (r + (-3, -3, 3, 3)) & page_rect
                    mid = (r.y0 + r.y1) / 2
                    for cap, _num in caps:  # the caption stays text
                        cr = _rect(cap)
                        if not _x_near(r, cr):
                            continue
                        if cr.y0 >= mid and cr.y0 - r.y1 <= CAPTION_GAP:
                            clip.y1 = min(clip.y1, cr.y0 - 0.5)
                        elif cr.y1 <= mid and r.y0 - cr.y1 <= CAPTION_GAP:
                            clip.y0 = max(clip.y0, cr.y1 + 0.5)
                    r = pymupdf.Rect(r.x0, max(r.y0, clip.y0), r.x1, min(r.y1, clip.y1))  # the picture's span ends at the caption
                    name = save_region(doc, page, clip, images_dir, f"p{i + 1:03d}-{len(taken) + 1}")
                    if name is None:
                        continue
                else:
                    native = max(im.get("width") or 0, im.get("height") or 0)
                    zoom = min(4.0, max(1.0, native / max(r.width, r.height) if native else 2.0))
                    zoom = min(zoom, MAX_IMAGE_EDGE / max(r.width, r.height))
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=r, alpha=False)
                    name = _save_pixmap(pix, images_dir, f"p{i + 1:03d}-{len(taken) + 1}")
            except Exception:  # noqa: BLE001 - skip this picture, keep the rest
                continue
            taken.append(r)
            out.append((r.y0, r.y1, r.x0, r.x1, name, _caption_of(r, caps), figure_labels(raw[i], r)))
        try:
            figures = _vector_figures(page, raw[i], caps, taken, body)
        except Exception:  # noqa: BLE001 - vector detection is best effort
            figures = []
        if not figures and not taken:
            try:
                diagram = _uncaptioned_diagram(page, raw[i], taken, body)
            except Exception:  # noqa: BLE001
                diagram = None
            if diagram is not None:
                figures = [(diagram, "", None, True)]
        try:  # symbols and icons drawn as vectors, whatever else the page has (not where a figure already is)
            icons = _vector_drawings(page, raw[i], taken + [f[0] for f in figures], body)
        except Exception:  # noqa: BLE001
            icons = []
        figures = figures + [(r, "", None, True) for r in icons]
        for k, (region, num, cap, above) in enumerate(figures, 1):
            clip = (region + (-3, -3, 3, 3)) & page_rect
            if cap is None:
                pass  # no caption to keep out of the picture
            elif above:
                clip.y1 = min(clip.y1, cap["y0"] - 0.5)  # the caption stays text
            else:
                clip.y0 = max(clip.y0, cap["y1"] + 0.5)
            stem = f"p{i + 1:03d}-v{k}"
            name = save_region(doc, page, clip, images_dir, stem)
            if name is None:
                continue
            out.append((region.y0, region.y1, region.x0, region.x1, name, num, figure_labels(raw[i], region, cap)))
        out.sort()
        result.append(out)
    return result


TEXT_CHECK_PAGES = 20  # pages looked at (spread over the document) to tell whether a PDF has text at all
TEXT_CHECK_MIN_CHARS = 20  # a page with fewer letters than this counts as having no text
SCAN_TINY_PIXELS = 2500  # px²: a picture smaller than this is a speck of a scan (a dot, a bit of a letter)
SCAN_MIN_TINY_PER_PAGE = 5  # a document with at least this many per page (the median of the pages looked at) is a scan with its text recognised
TEXT_CHECK_MIN_SHARE = 0.1  # fewer pages with text than this share of the pages looked at: not a PDF with text


def check_has_text(doc: "pymupdf.Document") -> None:
    """Raise ValueError when the PDF is made of pictures only (a scan without OCR): there is no text to translate.

    Only a sample of the pages is looked at, so a big book is checked at once."""
    n = len(doc)
    step = max(1, n // TEXT_CHECK_PAGES)
    sample = list(range(0, n, step))[:TEXT_CHECK_PAGES]
    with_text = sum(1 for i in sample if len("".join(doc[i].get_text("text").split())) >= TEXT_CHECK_MIN_CHARS)
    if with_text == 0 or with_text / len(sample) < TEXT_CHECK_MIN_SHARE:
        raise ValueError("這份 PDF 沒有可抽取的文字（可能是掃描或純圖片的 PDF），目前無法翻譯")
    # a scan whose text was recognised (OCR): the text is there, but every page is broken into dozens of tiny bitmaps (dots,
    # dirt, bits of letters the recognition left out) that come out as figures in a mess, so it is refused as well
    tiny = sorted(sum(1 for im in doc[i].get_image_info() if (im.get("width") or 0) * (im.get("height") or 0) < SCAN_TINY_PIXELS)
                  for i in sample)
    if tiny[len(tiny) // 2] >= SCAN_MIN_TINY_PER_PAGE:
        raise ValueError("這份 PDF 是掃描檔（文字是辨識後疊在掃描圖上），目前無法正確翻譯")


class Cancelled(Exception):
    """The caller's `checkpoint` asked to stop (the user cancelled opening the PDF)."""


def extract_pages(pdf_path: str | Path, images_dir: str | Path | None = None, stats: dict | None = None,
                  checkpoint: Callable[[float], None] | None = None) -> list[list[Paragraph]]:
    """Return one list of Paragraphs per page (header/footer removed).

    With `images_dir`, the pictures are saved there and appear in the paragraph list (at their vertical
    position) as paragraphs whose `image` is the file name. `stats` (a dict) receives how many pictures were left out on
    purpose: "small", "inline", "repeated" (see `_extract_images`). `checkpoint(fraction)` is called between pages with how far the reading is
    (0..1) and may raise (`Cancelled`) to stop."""
    with pymupdf.open(pdf_path) as doc:
        heights = [p.rect.height for p in doc]
        raw = []
        for i, p in enumerate(doc):
            if checkpoint:
                checkpoint(i / (3 * max(len(doc), 1)))
            raw.append(_raw_page(p))

        # body font size = char-weighted median
        weighted: list[float] = []
        for blocks in raw:
            for b in blocks:
                weighted.extend([round(b["size"], 1)] * min(b["chars"], 400))
        body = statistics.median(weighted) if weighted else 0.0

        pictures = _extract_images(doc, Path(images_dir), raw, body, stats, checkpoint) if images_dir else [[] for _ in raw]

    # repeated header/footer detection
    n_pages = len(raw)
    counts: dict[str, int] = {}
    for h, blocks in zip(heights, raw):
        seen = set()
        for b in blocks:
            if _in_band(b, h):
                seen.add(_norm_for_repeat(b["text"]))
        for k in seen:
            counts[k] = counts.get(k, 0) + 1
    threshold = max(2, n_pages // 2)

    result: list[list[Paragraph]] = []
    for h, blocks, pics in zip(heights, raw, pictures):
        paras = []
        for b in blocks:
            if any(_is_label_of(b, pic, body) for pic in pics):
                continue  # a label inside a figure: the figure is shown as it is, its labels are not separate text
            if _in_band(b, h):
                key = _norm_for_repeat(b["text"])
                if re.fullmatch(r"[#\s\-–—|]*", key) or (n_pages >= 3 and counts.get(key, 0) >= threshold):
                    continue
            heading = body > 0 and b["size"] >= body * HEADING_RATIO and len(b["text"]) < 200
            paras.append(
                Paragraph(
                    text=b["text"],
                    size=round(b["size"], 1),
                    bold=b["bold"],
                    heading=heading,
                    y0=b["y0"],
                    y1=b["y1"],
                )
            )
        for y0, y1, _x0, _x1, name, num, labels in pics:  # a picture goes before the first paragraph that starts below its top edge
            at = next((k for k, p in enumerate(paras) if p.y0 > y0 + 2), len(paras))
            paras.insert(at, Paragraph(text=IMAGE_MARK.format(name), y0=y0, y1=y1, image=name, caption=num, labels=labels))
        result.append(paras)
    return result


PAGE_IMAGE_EDGE = 1400  # px, long edge: about the size Claude's vision works best with (larger images are scaled down anyway)


def render_page_image(pdf_path: str | Path, page_number: int, max_edge: int = PAGE_IMAGE_EDGE, quality: int = 85) -> bytes:
    """A JPEG of page `page_number` (1-based), its long edge `max_edge` px (never magnified more than 3x)."""
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_number - 1]
        zoom = min(3.0, max_edge / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("jpeg", jpg_quality=quality)


def _in_band(b: dict, page_height: float) -> bool:
    return b["y1"] <= page_height * HEADER_FOOTER_BAND * 1.5 or b["y0"] >= page_height * (1 - HEADER_FOOTER_BAND * 1.5)

