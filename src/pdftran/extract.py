"""Extract paragraphs from a text-based PDF with PyMuPDF."""

from __future__ import annotations

import re
import statistics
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
MIN_IMAGE_SIDE = 40.0  # pt: smaller pictures are bullets, icons, rules
MIN_IMAGE_AREA = 4000.0  # pt²
BACKGROUND_SHARE = 0.8  # a picture covering this much of the page is a background / scan, not a figure
MAX_IMAGE_EDGE = 1800  # px, long edge of the saved picture
INLINE_PNG_LIMIT = 600_000  # bytes: a bigger PNG is saved as a JPEG instead


LABEL_MAX_CHARS = 60  # a short text block lying inside a picture is one of its labels (axis ticks, legend…)
LABEL_TOLERANCE = 3.0  # pt
FIGURE_TEXT_SIZE = 0.75  # text set smaller than this share of the body size and lying in a figure is part of it, however long


def _is_figure_text(b: dict, body: float) -> bool:
    """A block that may belong to a figure: short, or set small (labels, a pseudocode box inside the drawing)."""
    return len(b["text"]) <= LABEL_MAX_CHARS or (body > 0 and 0 < b["size"] <= body * FIGURE_TEXT_SIZE)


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
        word_start = first.isspace() and (after == "" or after.isupper() or ord(after) > 0x2E7F)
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


def _save_svg(doc: pymupdf.Document, page: pymupdf.Page, clip: pymupdf.Rect, images_dir: Path, stem: str) -> str | None:
    """The part `clip` of the page as an SVG with the text turned into paths (no fonts needed, nothing selectable).

    A one-page PDF showing just that part is made first (the drawings stay vector), then written out as SVG."""
    try:
        part = pymupdf.open()
        sheet = part.new_page(width=clip.width, height=clip.height)
        sheet.show_pdf_page(sheet.rect, doc, page.number, clip=clip)
        svg = sheet.get_svg_image(text_as_path=True)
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


def _extract_images(doc: pymupdf.Document, images_dir: Path, raw: list[list[dict]], body: float) -> list[list[Picture]]:
    """Save the pictures of every page; per page a list of (y0, y1, x0, x1, file name, caption number), top to bottom.

    Raster pictures (`p002-1.png`) and vector figures (`p003-v1.png`). A vector figure is only recognised through its
    caption (see `_vector_figures`): drawings in real documents are mostly table rules and shaded text boxes, whose
    text is extracted as text already, so grabbing every drawing would duplicate it.
    """
    n_pages = len(doc)
    infos: list[list[dict]] = []
    seen_on: dict[int, set[int]] = {}
    for i, page in enumerate(doc):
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
            seen_on.setdefault(im["xref"], set()).add(i)
    repeated = {x for x, pages in seen_on.items() if n_pages >= 3 and len(pages) >= max(3, n_pages // 2)}  # logos, ornaments

    result: list[list[Picture]] = []
    for i, page in enumerate(doc):
        page_rect, found, out = page.rect, infos[i], []
        caps = [(b, n) for b in raw[i] if (n := caption_number(b["text"]))]
        taken: list[pymupdf.Rect] = []
        for im in found:
            r = pymupdf.Rect(im["bbox"]) & page_rect
            if r.is_empty or im["xref"] in repeated:
                continue
            if min(r.width, r.height) < MIN_IMAGE_SIDE or r.width * r.height < MIN_IMAGE_AREA:
                continue
            if r.width * r.height >= BACKGROUND_SHARE * page_rect.width * page_rect.height:
                continue
            if _in_band({"y0": r.y0, "y1": r.y1}, page_rect.height):
                continue
            try:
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
        for k, (region, num, cap, above) in enumerate(figures, 1):
            clip = (region + (-3, -3, 3, 3)) & page_rect
            if above:
                clip.y1 = min(clip.y1, cap["y0"] - 0.5)  # the caption stays text
            else:
                clip.y0 = max(clip.y0, cap["y1"] + 0.5)
            stem = f"p{i + 1:03d}-v{k}"
            name = _save_svg(doc, page, clip, images_dir, stem)
            if name is None:  # a figure the SVG route cannot do (too big, odd content): a PNG is still a picture
                try:
                    zoom = max(1.5, min(3.0, MAX_IMAGE_EDGE / max(clip.width, clip.height)))
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
                    name = _save_pixmap(pix, images_dir, stem)
                except Exception:  # noqa: BLE001
                    continue
            out.append((region.y0, region.y1, region.x0, region.x1, name, num, figure_labels(raw[i], region, cap)))
        out.sort()
        result.append(out)
    return result


def extract_pages(pdf_path: str | Path, images_dir: str | Path | None = None) -> list[list[Paragraph]]:
    """Return one list of Paragraphs per page (header/footer removed).

    With `images_dir`, the raster pictures are saved there and appear in the paragraph list (at their vertical
    position) as paragraphs whose `image` is the file name."""
    with pymupdf.open(pdf_path) as doc:
        heights = [p.rect.height for p in doc]
        raw = [_raw_page(p) for p in doc]

        # body font size = char-weighted median
        weighted: list[float] = []
        for blocks in raw:
            for b in blocks:
                weighted.extend([round(b["size"], 1)] * min(b["chars"], 400))
        body = statistics.median(weighted) if weighted else 0.0

        pictures = _extract_images(doc, Path(images_dir), raw, body) if images_dir else [[] for _ in raw]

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

