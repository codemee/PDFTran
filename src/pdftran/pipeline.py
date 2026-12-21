"""Page-by-page translation pipeline with resumable state."""

from __future__ import annotations

import json
import multiprocessing
import re
import shutil
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import pymupdf

from . import adoc, glossary
from .carry import body_size, find_tail, first_text
from .extract import (
    Cancelled,
    IMAGE_MARK, LABEL_MAX_CHARS, Paragraph, _raw_page, caption_number, extract_pages, figure_labels,
    check_has_text, normalize_caption_number, render_page_image, save_region,
)
from .translate import Translator, TranslationRequest

STATE_FILE = "state.json"


def plan_pages(extracted: list[list[Paragraph]]) -> list[dict]:
    """Decide per page: own paragraphs, unfinished tail, and carry-in from the previous page."""
    pages: list[dict] = []
    carry_text: str | None = None
    carry_origin: int | None = None
    last = len(extracted) - 1
    body = body_size(extracted)
    for i, paras in enumerate(extracted):
        n = i + 1
        own = list(paras)
        tail: str | None = None
        if own and i < last:
            k = find_tail(own, first_text(extracted[i + 1], body), body)
            if k is not None:  # not necessarily the last block: a figure or footnote may follow the unfinished paragraph
                tail = own.pop(k).text
        pages.append(
            {
                "n": n,
                "own": [p.to_dict() for p in own],
                "images": [p.image for p in own if p.image],  # pictures on this page (files in images/)
                "carry_in": carry_text,
                "carry_origin": carry_origin,
                "status": "pending",
                "translation": "",
                "carry_translation": None,
                "error": None,
            }
        )
        if tail:
            if not own and carry_text:  # whole page is a continuation: pass the chain on untranslated
                carry_text = f"{carry_text} {tail}"
                pages[-1]["carry_in"] = None
                pages[-1]["carry_origin"] = None
            else:
                carry_text, carry_origin = tail, n
        else:
            carry_text, carry_origin = None, None
    return pages


_IMG_MARK = re.compile(r"[ \t]*\[IMG:([\w.\-]+)\][ \t]*")
_CAPTION = re.compile(r"[\s*_]*(?:圖|Figure|Fig\.?)\s*\d", re.IGNORECASE)  # "圖 1.7：…", "Figure 1.7 …"
_CAPTION_NUMBER = re.compile(r"[\s*_]*(?:圖|Figure|Fig\.?)\s*(\d+(?:\s*[.\-–—−]\s*\d+)*)", re.IGNORECASE)
PLAN_VERSION = 2  # 1: only the last block of a page can be an unfinished paragraph; 2: figures, captions and footnotes below it are skipped
IMAGES_VERSION = 15  # 15: figure texts refreshed, pages lacking their translation marked stale; 14: figure captions with a symbol after the number are captions (not carried to the next page); 13: pieces of a merged figure left by older versions are removed; 12: a note of up to 120 characters in a figure is not running text; 11: small pictures and lines forming one figure are merged; 1: raster pictures only; 2: + vector figures found through their captions (PNG); 3: vector figures as SVG, + text inside figures; 4: + narrow tall vector figures; 5: figure blocks moved in front of bold captions ("*圖 3.2*"); 6: figures made of hairlines (arrows, dimension lines); 7: running heads no longer drawn into figures, small pseudocode boxes belong to the figure; 8: + page-sized diagrams without a "Figure N" caption (family trees, timelines); 9: small pictures and symbols kept (only dots, rules and inline symbols are left out), a repeated picture only counts as decoration when it comes back in the same place, vector drawings recognised by how they are drawn (curves, slanted lines) with or without a caption


def insert_image_blocks(text: str, names: list[str], anchors: dict[str, str] | None = None) -> str:
    """Add the image blocks `text` does not contain yet.

    Each goes before the caption with its number (`anchors`: file name → "1-2", matching "圖 1-2" / "Figure 1-2"),
    else before the first figure caption, else at the end."""
    missing = [n for n in names if f"images/{n}[" not in text]
    if not missing:
        return text
    blocks = re.split(r"\n{2,}", text.strip()) if text.strip() else []

    def number(block: str) -> str | None:
        m = _CAPTION_NUMBER.match(block)
        return normalize_caption_number(m.group(1)) if m else None

    for name in missing:
        want = (anchors or {}).get(name) or None
        at = next((i for i, b in enumerate(blocks) if want and number(b) == want), None)
        if at is None:
            at = next((i for i, b in enumerate(blocks) if _CAPTION.match(b)), len(blocks))
        blocks.insert(at, f"image::images/{name}[圖片]")
    return "\n\n".join(blocks)


def _heading_like(o: dict) -> bool:
    """A source paragraph that is a heading: marked as one, or short and bold, or a short numbered line ("5.2 Workshops")."""
    text = o["text"].strip()
    return bool(o.get("heading")) or (len(text) <= 80 and (bool(o.get("bold")) or bool(re.match(r"\d+(\.\d+)*\s+\S", text))))


def place_hints(own: list[dict], y0: float, y1: float) -> tuple[float, bool, bool]:
    """Where a figure spanning y0..y1 sits among the text of its page, for `insert_image_at`: (the share of the page's text
    that lies above it, whether the text right below it is a heading, whether the text right above it is one).

    The share counts characters, not paragraphs: the source breaks a paragraph into several blocks and the translation
    makes a list one block, but the amount of text above the figure is about the same on both sides."""
    texts = [o for o in own if not o.get("image")]
    above = [o for o in texts if o.get("y1", 0) <= y0 + 5]
    below = [o for o in texts if o.get("y0", 0) >= y1 - 5]  # (a block lying beside the figure is neither)
    a, b = sum(len(o["text"]) for o in above), sum(len(o["text"]) for o in below)
    nxt = min(below, key=lambda o: o.get("y0", 0)) if below else None
    prev = max(above, key=lambda o: o.get("y1", 0)) if above else None
    return (a / (a + b) if a + b else 1.0), bool(nxt and _heading_like(nxt)), bool(prev and _heading_like(prev))


def insert_image_at(text: str, name: str, ratio: float, number: str = "", before_heading: bool = False, after_heading: bool = False) -> str:
    """Put the image block of a figure at its place in a translation (a figure marked by hand, or one found later).

    Before the caption carrying the figure's number when there is one. Else the block boundary where the share of the
    translation's text above it is closest to `ratio` (the share of the source's text above the figure); when the source
    text right below the figure is a heading, only boundaries before a heading count (right after one when the text above
    is a heading), because a heading tells where in the translation the figure belongs better than a proportion does."""
    if f"images/{name}[" in text:
        return text
    blocks = split_blocks(text) if text.strip() else []
    at = None
    if number:
        at = next((i for i, b in enumerate(blocks) if (m := _CAPTION_NUMBER.match(b)) and normalize_caption_number(m.group(1)) == number), None)
    if at is None:
        total = max(sum(len(b) for b in blocks), 1)
        cum = [0]
        for b in blocks:
            cum.append(cum[-1] + len(b))
        cands = [i for i in range(len(blocks) + 1) if not (0 < i < len(blocks) and blocks[i].startswith(LEGEND_TITLE))]  # not between a figure and its text table
        is_head = lambda b: b.lstrip().startswith("=")  # noqa: E731
        if before_heading:
            cands = [i for i in cands if i < len(blocks) and is_head(blocks[i])] or cands
        elif after_heading:
            cands = [i for i in cands if i > 0 and is_head(blocks[i - 1])] or cands
        at = min(cands, key=lambda i: abs(cum[i] / total - ratio))
    blocks.insert(at, f"image::images/{name}[圖片]")
    return "\n\n".join(blocks)


def remove_image_blocks(text: str, name: str) -> str:
    """Take a figure's image block out of a translation, together with its text table (directly after it or after its caption)."""
    blocks = split_blocks(text) if text.strip() else []
    i = next((k for k, b in enumerate(blocks) if b.startswith(f"image::images/{name}[")), None)
    if i is None:
        return text
    del blocks[i]
    after = blocks[i:i + 2]
    if after and after[0].startswith(LEGEND_TITLE):
        del blocks[i]
    elif len(after) == 2 and _CAPTION_NUMBER.match(after[0]) and after[1].startswith(LEGEND_TITLE):
        del blocks[i + 1]
    return "\n\n".join(blocks)


def move_image_block(text: str, name: str, delta: int) -> tuple[str, bool]:
    """Move a figure's image block `delta` blocks (-1 = up, +1 = down) in a translation; returns (text, whether it moved).

    The figure's text table, when it follows the image directly, goes along; a table that follows a caption stays with its
    caption. Another figure's block or a whole list counts as one block."""
    groups: list[list[str]] = []
    for b in split_blocks(text) if text.strip() else []:
        if b.startswith(LEGEND_TITLE) and groups:
            groups[-1].append(b)  # a text table belongs to the block before it
        else:
            groups.append([b])
    i = next((k for k, g in enumerate(groups) if g[0].startswith(f"image::images/{name}[")), None)
    if i is None:
        raise ValueError("找不到這張圖")
    j = i + (1 if delta > 0 else -1)
    if not 0 <= j < len(groups):
        return text, False
    groups[i], groups[j] = groups[j], groups[i]
    return "\n\n".join(b for g in groups for b in g), True


MANUAL_MIN_SIDE = 10.0  # pt: a hand-drawn box smaller than this is a slip of the mouse


def _span_overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    """How much of the shorter of two vertical spans lies in the other (0..1)."""
    return max(0.0, min(a1, b1) - max(a0, b0)) / max(min(a1 - a0, b1 - b0), 1e-6)


def _rect_overlap(a: list[float], b: list[float]) -> float:
    """Share of the smaller of two rectangles (x0, y0, x1, y1) covered by the other (0..1)."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    area = lambda r: max((r[2] - r[0]) * (r[3] - r[1]), 1e-6)  # noqa: E731
    return max(0.0, w) * max(0.0, h) / min(area(a), area(b))


_LABEL_BLOCK = re.compile(r"\[圖中文字\].*?\[/圖中文字\]", re.S)
LEGEND_TITLE = ".圖中文字"


def legend_block(items: list[dict]) -> str:
    """The translated text of a figure as an AsciiDoc table (original | translation); "" when nothing is left.

    `caption=""` keeps Asciidoctor from numbering it ("Table 1. …")."""
    def cell(t: str) -> str:
        return " ".join(str(t).split()).replace("|", "\\|")

    rows = [(cell(i["source"]), cell(i["target"])) for i in items if i.get("source") and i.get("target") and i["source"] != i["target"]]
    if not rows:
        return ""
    body = "\n".join(f"|{a} |{b}" for a, b in rows)
    return f'{LEGEND_TITLE}\n[caption="",cols="1,1",options="header"]\n|===\n|原文 |譯文\n{body}\n|==='


def add_legends(text: str, legends: dict[str, list[dict]], anchors: dict[str, str] | None = None) -> str:
    """Put each figure's text table under the figure: after its caption when the caption follows it, else right after it."""
    if not legends:
        return text
    blocks = re.split(r"\n{2,}", text.strip())
    for name, items in legends.items():
        table = legend_block(items)
        at = next((i for i, b in enumerate(blocks) if b.startswith(f"image::images/{name}[")), None)
        if not table or at is None or (at + 1 < len(blocks) and blocks[at + 1].startswith(LEGEND_TITLE)):
            continue
        nxt = blocks[at + 1] if at + 1 < len(blocks) else ""
        cap = _CAPTION_NUMBER.match(nxt)
        wanted = (anchors or {}).get(name) or ""
        under_caption = bool(cap) and (not wanted or normalize_caption_number(cap.group(1)) == wanted)
        blocks.insert(at + 2 if under_caption else at + 1, table)
    return "\n\n".join(blocks)


def relocate_images(text: str, anchors: dict[str, str]) -> str:
    """Move each image block to the line right before the caption with its number (a block put elsewhere by an
    earlier version that did not recognise bold captions)."""
    blocks = re.split(r"\n{2,}", text.strip()) if text.strip() else []
    for name, want in anchors.items():
        want = normalize_caption_number(want) if want else ""
        i = next((k for k, b in enumerate(blocks) if b.startswith(f"image::images/{name}[")), None)
        if i is None or not want:
            continue
        cap = next((k for k, b in enumerate(blocks) if k != i and (m := _CAPTION_NUMBER.match(b)) and normalize_caption_number(m.group(1)) == want), None)
        if cap is None or cap - 1 == i:
            continue
        img = blocks.pop(i)
        blocks.insert(cap - 1 if i < cap else cap, img)
    return "\n\n".join(blocks)


def place_images(text: str, names: list[str], anchors: dict[str, str] | None = None,
                 legends: dict[str, list[dict]] | None = None) -> str:
    """Turn the `[IMG:name]` markers the model kept into AsciiDoc image blocks.

    A marker the model dropped is not lost: the picture goes before its figure caption, else at the end of the
    page. Unknown or repeated markers are removed."""
    text = _LABEL_BLOCK.sub("", text)  # the figure's text goes to `figure_texts`; a copy in the prose is dropped
    done: set[str] = {n for n in names if f"images/{n}[" in text}  # the model wrote the macro itself

    def one(m: re.Match) -> str:
        name = m.group(1)
        if name not in names or name in done:
            return ""
        done.add(name)
        return f"\n\nimage::images/{name}[圖片]\n\n"

    text = _IMG_MARK.sub(one, text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip() if names else text
    if not names:
        return text
    return add_legends(insert_image_blocks(text, names, anchors), legends or {}, anchors)


def _paragraph_source(p: dict) -> str:
    text = ("[H] " if p.get("heading") else "") + p["text"]
    if p.get("image") and p.get("labels"):  # the text inside a figure goes along, so it can be translated
        text += "\n[圖中文字]\n" + "\n".join(p["labels"]) + "\n[/圖中文字]"
    return text


def page_source_text(page: dict) -> str:
    return "\n\n".join(_paragraph_source(p) for p in page["own"])


def split_blocks(text: str) -> list[str]:
    """The blocks of an AsciiDoc text (separated by blank lines; a fenced block such as code stays in one piece)."""
    blocks: list[list[str]] = [[]]
    fence = None
    for line in text.strip().split("\n"):
        s = line.strip()
        if fence:
            if s == fence:
                fence = None
        elif len(s) >= 4 and s == s[0] * len(s) and s[0] * 4 in adoc._FENCES:
            fence = s
        elif not s:
            if blocks[-1]:
                blocks.append([])
            continue
        blocks[-1].append(line)
    return ["\n".join(b) for b in blocks if b]


def _last_block(text: str) -> str:
    blocks = split_blocks(text or "")
    return blocks[-1].strip() if blocks else ""


# blocks that are not running text: a boundary edit never touches them
_NOT_PROSE = ("image::", LEGEND_TITLE, "[", "=", "----", "....", "++++", "|===", "//")


def edit_edge_paragraph(text: str, last: bool, replacement: str) -> tuple[str, bool]:
    """Replace ("" = remove) the last (or first) paragraph of a page translation. Returns (text, whether it changed)."""
    blocks = split_blocks(text)
    i = -1 if last else 0
    if not blocks or blocks[i].lstrip().startswith(_NOT_PROSE):
        return text, False
    new = adoc.tidy(replacement.strip())
    if new:
        blocks[i] = new
    else:
        del blocks[i]
    return "\n\n".join(blocks), True


def _read_in_child(conn, pdf_path: str, images_dir: str) -> None:
    """Runs in the child process of `Project._read_isolated`: read the PDF and send back the paragraphs."""
    try:
        skipped: dict = {}
        last = [-1]

        def progress(fraction: float) -> None:
            if int(fraction * 100) != last[0]:  # once per percent
                last[0] = int(fraction * 100)
                conn.send(("progress", fraction))

        conn.send(("done", extract_pages(pdf_path, images_dir, skipped, progress), skipped))
    except BaseException as e:  # noqa: BLE001
        conn.send(("error", f"{type(e).__name__}: {e}"))
    finally:
        conn.close()


class Project:
    """One PDF + its translation state, stored in `<root>/<id>/`."""

    def __init__(self, root: Path, project_id: str):
        self.id = project_id
        self.dir = Path(root) / project_id
        self.pdf_path = self.dir / "source.pdf"
        self.lock = threading.RLock()
        self.version = 0
        self.running = False
        self.stop_flag = False
        self.state: dict = {}
        self.preparing: dict | None = None  # {pct, pages} while the PDF is being read after it was opened
        self.prepare_error: str | None = None
        self.cancel = threading.Event()

    # ---- persistence -------------------------------------------------
    @classmethod
    def begin(cls, root: Path, project_id: str, pdf_bytes: bytes, source_name: str) -> "Project":
        """Make a project whose PDF can be shown at once; its text and pictures are read afterwards (`prepare`).

        Until then its pages are empty placeholders, `preparing` tells how far the reading is, and nothing is written to
        `state.json`, so a project that was never finished does not show up in the list after a restart."""
        proj = cls(root, project_id)
        proj.dir.mkdir(parents=True, exist_ok=True)
        try:
            proj.pdf_path.write_bytes(pdf_bytes)
            with pymupdf.open(proj.pdf_path) as doc:
                if doc.needs_pass:
                    raise ValueError("PDF 有密碼保護，無法讀取")
                count = len(doc)
                if not count:
                    raise ValueError("PDF 沒有任何頁面")
                check_has_text(doc)
        except BaseException:
            shutil.rmtree(proj.dir, ignore_errors=True)
            raise
        proj.state = {
            "version": 1, "images_version": IMAGES_VERSION, "plan_version": PLAN_VERSION, "source_name": source_name,
            "pages": plan_pages([[] for _ in range(count)]), "glossary": [], "skipped_images": {},
        }
        proj.preparing = {"pct": 0, "pages": count}
        return proj

    def cancel_prepare(self) -> None:
        self.cancel.set()

    def discard(self) -> None:
        """Remove what a project that is not finished left on disk."""
        shutil.rmtree(self.dir, ignore_errors=True)

    def _read_isolated(self, report: Callable[[float], None], cancel: threading.Event | None = None) -> tuple[list[list[Paragraph]], dict]:
        """`extract_pages` in a child process. PyMuPDF holds Python's global lock while it works, so in a thread a big book
        (a minute or more) would starve the web server: the window would not even load its PDF. The child reports how far
        it is over a pipe; cancelling ends it at once."""
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_read_in_child, args=(child, str(self.pdf_path), str(self.dir / "images")), daemon=True)
        proc.start()
        child.close()
        stop = cancel if cancel is not None else self.cancel
        try:
            while True:
                if stop.is_set():
                    raise Cancelled()
                if not parent.poll(0.1):
                    if not proc.is_alive() and not parent.poll(0):
                        raise RuntimeError("讀取 PDF 的程序意外結束")
                    continue
                try:
                    msg = parent.recv()
                except EOFError as e:
                    raise RuntimeError("讀取 PDF 的程序意外結束") from e
                if msg[0] == "progress":
                    report(msg[1])
                elif msg[0] == "done":
                    return msg[1], msg[2]
                else:
                    raise RuntimeError(msg[1])
        finally:
            if proc.is_alive():
                proc.terminate()
            proc.join(5)
            parent.close()

    def prepare(self, checkpoint: Callable[[float], None] | None = None, isolated: bool = False) -> None:
        """Read the PDF's text and pictures (slow on a big book) and plan its pages. Raises `Cancelled` when `cancel_prepare`
        was called (or when `checkpoint`, called between pages with how far it is, raises it); the caller removes the folder."""
        last = [0.0]

        def step(fraction: float) -> None:
            if self.cancel.is_set():
                raise Cancelled()
            if checkpoint:
                checkpoint(fraction)
            if fraction - last[0] >= 0.01:  # (every percent: the page list is rebuilt for each report)
                last[0] = fraction
                with self.lock:
                    self.preparing = {**(self.preparing or {}), "pct": int(fraction * 100)}
                    self.version += 1

        if isolated:
            extracted, skipped = self._read_isolated(step)
        else:
            skipped = {}
            extracted = extract_pages(self.pdf_path, self.dir / "images", skipped, step)
        pages = plan_pages(extracted)
        with self.lock:
            self.state["pages"] = pages
            self.state["skipped_images"] = skipped
            self.preparing = None
            self.save()

    @classmethod
    def create(cls, root: Path, project_id: str, pdf_bytes: bytes, source_name: str,
               checkpoint: Callable[[float], None] | None = None) -> "Project":
        """`begin` and `prepare` in one go (the command line, tests). A cancelled or unreadable PDF leaves no folder."""
        proj = cls.begin(root, project_id, pdf_bytes, source_name)
        try:
            proj.prepare(checkpoint)
        except BaseException:
            proj.discard()
            raise
        return proj

    @classmethod
    def load(cls, root: Path, project_id: str) -> "Project":
        proj = cls(root, project_id)
        proj.state = json.loads((proj.dir / STATE_FILE).read_text(encoding="utf-8"))
        fixed = False
        for p in proj.state["pages"]:  # a crash mid-run must not leave pages stuck
            if p["status"] == "running":
                p["status"] = "pending"
            for key in ("translation", "carry_translation"):  # a chapter title the model wrote as "= …"
                if p.get(key) and adoc.tidy(p[key]) != p[key]:  # (also a formula whose `]` was not escaped)
                    p[key], fixed = adoc.tidy(p[key]), True
        if fixed:
            proj.save()
        return proj

    def save(self) -> None:
        with self.lock:
            if self.preparing:  # not finished: nothing may be kept yet
                return
            (self.dir / STATE_FILE).write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
            (self.dir / "glossary.json").write_text(
                json.dumps(self.state["glossary"], ensure_ascii=False, indent=1), encoding="utf-8"
            )
            (self.dir / f"{self.id}.adoc").write_text(adoc.assemble(self.state), encoding="utf-8")
            self.version += 1

    # ---- queries -----------------------------------------------------
    @property
    def pages(self) -> list[dict]:
        return self.state["pages"]

    @property
    def legacy(self) -> bool:
        """True while pictures still have to be (re-)extracted: the project predates pictures (a page has no `images`
        list) or was extracted by an older version of the detection (`images_version` < IMAGES_VERSION)."""
        return self.state.get("images_version", 1) < IMAGES_VERSION or any("images" not in p for p in self.pages)

    def replan(self) -> bool:
        """Re-plan the pages of an older project from its PDF (paragraphs, pictures, what carries over to the next page).

        Only done when every page is about to be translated again: the translations that exist were made for the old
        plan and are replaced (the glossary is kept)."""
        with self.lock:
            try:
                skipped: dict = {}
                fresh = plan_pages(extract_pages(self.pdf_path, self.dir / "images", skipped))
            except Exception as e:  # noqa: BLE001 - keep working with the old plan
                print(f"cannot re-plan {self.id}: {type(e).__name__}: {e}", file=sys.stderr)
                return False
            if len(fresh) != len(self.pages):
                return False
            for i, (page, new) in enumerate(zip(self.pages, fresh), 1):
                marked = [o for o in page["own"] if o.get("manual")]  # figures marked by hand survive a new plan
                for key in ("own", "images", "carry_in", "carry_origin"):
                    page[key] = new[key]
                page["carry_translation"] = None
                page["carry_edited"] = False
                if marked:
                    self._reapply_manual(page, i, marked)
            self.state["plan_version"] = PLAN_VERSION
            self.state["images_version"] = IMAGES_VERSION
            self.state["skipped_images"] = skipped
            self.save()
            return True

    def upgrade_images(self, progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
                       isolated: bool = False) -> int:
        """Bring an older project up to date with the picture extraction. Returns how many pictures were added or
        converted. `progress(fraction)` tells how far the PDF scan is; setting `cancel` stops it (raises `Cancelled`, the
        project stays as it was). `isolated`: the scan runs in a child process (see `_read_isolated`).

        The PDF is scanned again. A picture a page does not have yet is saved, its marker goes into the page's source
        (so a re-translation places it) and, if the page is translated already, an image block goes into the
        translation before its figure caption. A vector figure stored as a PNG by an earlier version becomes an SVG
        (the translation's reference is switched). Pictures a page already has otherwise stay as they are; only their
        figure texts (labels) are filled in. Translating the labels needs the model: it happens when the page is
        translated again."""
        with self.lock:
            if self.running or not self.legacy:
                return 0

        def step(fraction: float) -> None:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if progress:
                progress(fraction)

        try:  # (the scan is slow: it runs without the lock, so the project can still be read meanwhile)
            skipped: dict = {}
            if isolated:
                fresh, skipped = self._read_isolated(step, cancel)
            else:
                fresh = extract_pages(self.pdf_path, self.dir / "images", skipped, step)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - the project still works without pictures
            print(f"cannot extract the pictures of {self.id}: {type(e).__name__}: {e}", file=sys.stderr)
            return 0
        with self.lock:
            if self.running or not self.legacy:
                return 0
            changed = 0
            stem = lambda n: n.rsplit(".", 1)[0]  # noqa: E731
            for page, paras in zip(self.pages, fresh):
                own = page["own"]
                marked = [o for o in own if o.get("manual")]  # figures marked by hand stay; what the extraction finds there is the same figure
                pics = [p for p in paras if p.image and not any(_span_overlap(p.y0, p.y1, m["y0"], m["y1"]) > 0.5 for m in marked)]
                have = {stem(n): n for n in page.get("images", [])}
                new: list = []
                for pic in pics:
                    old = have.get(stem(pic.image))
                    if old == pic.image:  # the same picture: just the figure texts are new
                        for o in own:
                            if o.get("image") == old:
                                o["y0"], o["y1"] = pic.y0, pic.y1  # (the picture may have grown: pieces merged into it)
                                o["labels"] = pic.labels
                                o["caption"] = o.get("caption") or pic.caption
                    elif old:  # the same figure in another format (PNG -> SVG): switch over
                        page["translation"] = page["translation"].replace(f"images/{old}[", f"images/{pic.image}[")
                        own[:] = [pic.to_dict() if o.get("image") == old else o for o in own]
                        (self.dir / "images" / old).unlink(missing_ok=True)
                        changed += 1
                    else:
                        new.append(pic)
                for pic in new:
                    own[:] = [  # drop the short labels lying inside the figure (old extraction made paragraphs of them)
                        o for o in own
                        if not (pic.y0 - 3 <= o.get("y0", -1) and o.get("y1", 1e9) <= pic.y1 + 3
                                and len(o["text"]) <= LABEL_MAX_CHARS and not o.get("heading"))
                    ]
                    at = next((k for k, o in enumerate(own) if o.get("y0", 0) > pic.y0 + 2), len(own))
                    own.insert(at, pic.to_dict())
                    if page["translation"]:  # before its caption, else where its place among the page paragraphs says
                        ratio, before, after = place_hints(own, pic.y0, pic.y1)
                        page["translation"] = insert_image_at(
                            page["translation"], pic.image, ratio, normalize_caption_number(pic.caption), before, after
                        )
                fresh_stems = {stem(p.image) for p in pics}
                for o in [o for o in own if o.get("image") and not o.get("manual") and stem(o["image"]) not in fresh_stems]:
                    # a picture the new detection no longer has, lying inside one it has: it was a piece of that figure
                    if any(_span_overlap(o["y0"], o["y1"], p.y0, p.y1) >= 0.9 and p.y0 - 1 <= o["y0"] and o["y1"] <= p.y1 + 1 for p in pics):
                        own.remove(o)
                        page["translation"] = remove_image_blocks(page["translation"], o["image"])
                        (self.dir / "images" / o["image"]).unlink(missing_ok=True)
                        changed += 1
                if page["translation"]:
                    page["translation"] = relocate_images(page["translation"], {p.image: p.caption for p in pics if p.caption})
                page["images"] = [p.image for p in pics] + [m["image"] for m in marked]
                changed += len(new)
                if page["status"] == "done" and LEGEND_TITLE not in page["translation"] and any(
                    o.get("image") and o.get("labels") for o in own
                ):  # translated before the texts in figures were: they are translated when the page is translated again
                    _mark_stale(page, {"k": "figure_labels"})
            changed += self._return_captions(fresh)
            self.state["images_version"] = IMAGES_VERSION
            self.state["skipped_images"] = skipped
            self.save()
            return changed

    def _return_captions(self, fresh: list[list]) -> int:
        """Older versions did not know every figure caption ("Figure 1.5 ♦ DSL access": the ♦ came through as a control
        character), took it for an unfinished paragraph and carried it to the next page: it was translated twice. Give such
        a caption back to the page it stands on (the translation there gets it if it lacks it) and drop it from the next page."""
        fixed = 0
        for k in range(1, len(self.pages)):
            prev, nxt = self.pages[k - 1], self.pages[k]
            text = nxt.get("carry_in")
            num = caption_number(text) if text else None
            if not num or nxt.get("carry_origin") != k:
                continue
            cap = next((p for p in fresh[k - 1] if not p.image and caption_number(p.text) == num), None)
            if cap is None:
                continue
            if not any(o.get("text") == cap.text for o in prev["own"]):
                at = next((j for j, o in enumerate(prev["own"]) if o.get("y0", 0) > cap.y0 + 2), len(prev["own"]))
                prev["own"].insert(at, cap.to_dict())
            if nxt.get("carry_translation") and not re.search(rf"^[\s*_]*圖\s*{re.escape(num)}(?!\d)", prev["translation"], re.M):
                prev["translation"] = prev["translation"].rstrip() + "\n\n" + nxt["carry_translation"]
            nxt["carry_in"] = nxt["carry_origin"] = nxt["carry_translation"] = None
            fixed += 1
        return fixed

    # ---- figures marked by hand --------------------------------------
    def _hide_inside(self, own: list[dict], raw: list[dict], region: pymupdf.Rect) -> list[dict]:
        """Take the text blocks lying inside `region` out of `own` (they are part of the figure; a caption stays text). Returns the removed paragraphs, so deleting the figure can bring them back."""
        t = 3.0
        inside = {
            (b["text"], round(b["y0"], 0)) for b in raw
            if b["x0"] >= region.x0 - t and b["x1"] <= region.x1 + t and b["y0"] >= region.y0 - t and b["y1"] <= region.y1 + t
            and not caption_number(b["text"])
        }
        hidden = [o for o in own if not o.get("image") and (o["text"], round(o.get("y0", 0), 0)) in inside]
        own[:] = [o for o in own if not any(o is h for h in hidden)]
        return hidden

    def _insert_figure(self, page: dict, entry: dict) -> None:
        """Put a figure paragraph into `own` (by its top edge, like a picture found by the extraction) and into `images`."""
        own = page["own"]
        own.insert(next((k for k, o in enumerate(own) if o.get("y0", 0) > entry["y0"] + 2), len(own)), entry)
        if entry["image"] not in page.setdefault("images", []):
            page["images"].append(entry["image"])

    def _drop_figure(self, page: dict, entry: dict, restore: bool = True) -> None:
        """Remove a figure paragraph (a hand-marked one gives back the text it had hidden), its image block and its file."""
        page["own"][:] = [o for o in page["own"] if o is not entry]
        if restore:
            for h in entry.get("hidden", []):
                page["own"].insert(next((k for k, o in enumerate(page["own"]) if o.get("y0", 0) > h.get("y0", 0)), len(page["own"])), h)
        page["images"] = [n for n in page.get("images", []) if n != entry["image"]]
        if page.get("translation"):
            page["translation"] = remove_image_blocks(page["translation"], entry["image"])
        (self.dir / "images" / entry["image"]).unlink(missing_ok=True)

    def _reapply_manual(self, page: dict, n: int, entries: list[dict]) -> None:
        """Put hand-marked figures back into a page whose `own` was just made again (a new plan or a new picture extraction)."""
        with pymupdf.open(self.pdf_path) as doc:
            raw = _raw_page(doc[n - 1])
        for e in entries:
            region = pymupdf.Rect(e["rect"])
            for o in list(page["own"]):  # the extraction may have found the same figure itself
                if o.get("image") and not o.get("manual") and _span_overlap(o["y0"], o["y1"], region.y0, region.y1) > 0.5:
                    self._drop_figure(page, o)
            e["hidden"] = self._hide_inside(page["own"], raw, region)
            self._insert_figure(page, e)

    def add_manual_figure(self, n: int, frac: list[float]) -> dict:
        """Save the part of page `n` the user framed (`frac`: x0, y0, x1, y1 as shares of the page, 0..1, top left origin) as a
        picture and make it part of the page: its source gets the picture (the text inside goes into it), a translated page
        gets the image block at the matching place. A picture the box covers is replaced. Returns the new figure paragraph."""
        with self.lock:
            if self.running:
                raise ValueError("翻譯進行中，請稍後再標圖")
            if not (isinstance(frac, list) and len(frac) == 4 and all(isinstance(v, (int, float)) and v == v for v in frac)):
                raise ValueError("框選範圍格式不正確")
            page = self.pages[n - 1]
            with pymupdf.open(self.pdf_path) as doc:
                pg = doc[n - 1]
                w, h = pg.rect.width, pg.rect.height
                fx0, fx1 = sorted(min(1.0, max(0.0, float(v))) for v in (frac[0], frac[2]))
                fy0, fy1 = sorted(min(1.0, max(0.0, float(v))) for v in (frac[1], frac[3]))
                region = pymupdf.Rect(fx0 * w, fy0 * h, fx1 * w, fy1 * h)
                if min(region.width, region.height) < MANUAL_MIN_SIDE:
                    raise ValueError("框選的範圍太小")
                raw = _raw_page(pg)
                images_dir = self.dir / "images"
                k = 1
                while any(images_dir.glob(f"p{n:03d}-m{k}.*")) or f"p{n:03d}-m{k}." in " ".join(page.get("images", [])):
                    k += 1
                stem = f"p{n:03d}-m{k}"
                name = save_region(doc, pg, region, images_dir, stem)
            if name is None:
                raise ValueError("無法擷取這個範圍")
            rect = [region.x0, region.y0, region.x1, region.y1]
            for o in list(page["own"]):  # a figure the box covers is replaced by this one
                if not o.get("image"):
                    continue
                if (_rect_overlap(o["rect"], rect) if o.get("rect") else _span_overlap(o["y0"], o["y1"], region.y0, region.y1)) > (0.3 if o.get("rect") else 0.5):
                    self._drop_figure(page, o)
            sizes = [(round(o.get("size", 0), 1), min(len(o["text"]), 400)) for o in page["own"] if not o.get("image") and o.get("size")]
            body = statistics.median([s for s, c in sizes for _ in range(c)]) if sizes else 0.0
            hidden = self._hide_inside(page["own"], raw, region)
            above = [o for o in page["own"] if not o.get("image") and o.get("y0", 0) <= region.y0 + 2]
            below = [o for o in page["own"] if not o.get("image") and o.get("y0", 0) > region.y0 + 2]
            close = [o for o in below + above[::-1] if abs(o.get("y0", 0) - region.y1) < 60 or abs(region.y0 - o.get("y1", 0)) < 60]
            number = next((c for o in close if (c := caption_number(o["text"]))), "")  # the caption right below / above, if any
            entry = Paragraph(
                text=IMAGE_MARK.format(name), y0=region.y0, y1=region.y1, image=name, caption=number,
                labels=figure_labels(raw, region),
            ).to_dict()
            entry.update({"manual": True, "rect": rect, "frac": [fx0, fy0, fx1, fy1], "hidden": hidden})
            self._insert_figure(page, entry)
            if page.get("translation"):
                ratio, before, after = place_hints(page["own"], region.y0, region.y1)
                page["translation"] = insert_image_at(page["translation"], name, ratio, normalize_caption_number(number), before, after)
            self.save()
            return entry

    def move_figure(self, n: int, name: str, delta: int) -> bool:
        """Move a figure up or down by one block in page `n`'s translation. The page counts as edited (a retranslation puts
        the figure back where the model places it). Returns whether it moved (False at the first / last place)."""
        with self.lock:
            if self.running:
                raise ValueError("翻譯進行中，請稍後再移動圖")
            page = self.pages[n - 1]
            text, moved = move_image_block(page["translation"], name, delta)
            if moved:
                page["translation"] = text
                page["edited"] = True
                self.save()
            return moved

    def remove_manual_figure(self, n: int, name: str) -> None:
        """Delete a hand-marked figure of page `n`: its picture and image block go, the text it hid comes back."""
        with self.lock:
            if self.running:
                raise ValueError("翻譯進行中，請稍後再刪除圖")
            page = self.pages[n - 1]
            entry = next((o for o in page["own"] if o.get("manual") and o.get("image") == name), None)
            if entry is None:
                raise ValueError("找不到這張圖")
            self._drop_figure(page, entry)
            self.save()

    def todo(self, which: str | list[int] = "pending") -> list[int]:
        """Pages to translate: 'pending' (not done), 'stale', 'all', or explicit list."""
        if isinstance(which, list):
            return sorted(set(which))
        if which == "all":
            return [p["n"] for p in self.pages]
        if which == "stale":
            return [p["n"] for p in self.pages if p["status"] == "stale"]
        return [p["n"] for p in self.pages if p["status"] in ("pending", "error", "stale")]

    def summary(self) -> dict:
        return {
            "id": self.id,
            "source_name": self.state["source_name"],
            "running": self.running,
            "preparing": dict(self.preparing) if self.preparing else None,
            "prepare_error": self.prepare_error,
            "version": self.version,
            "images": sum(len(p.get("images", [])) for p in self.pages),
            "skipped": dict(self.state.get("skipped_images") or {}),
            "pages": [
                {
                    "n": p["n"],
                    "status": p["status"],
                    "error": p["error"],
                    "edited": bool(p.get("edited") or p.get("carry_edited")),
                    "why": p.get("stale_why") or [] if p["status"] == "stale" else [],
                    "manual": [{"name": o["image"], "frac": o["frac"]} for o in p["own"] if o.get("manual")],
                }
                for p in self.pages
            ],
        }

    # ---- translation -------------------------------------------------
    def translate_page(self, n: int, translator: Translator, page_images: bool = False) -> bool:
        """Translate page n. Returns True when the next page is still consistent with the new translation: its first
        paragraph was settled by the model, or the last paragraph of this page (what it saw as context) did not change."""
        pages = self.pages
        page = pages[n - 1]
        prev = pages[n - 2] if n >= 2 else None
        nxt = pages[n] if n < len(pages) else None
        retranslating = bool(page.get("translation"))
        # a paragraph may run over the page break: when a page is translated again the next page goes along, so the
        # model can settle it (a next page that starts with a carry-over has its break handled by the carry already)
        show_next = retranslating and nxt is not None and nxt["carry_in"] is None and bool(nxt["own"])
        next_done = show_next and nxt["status"] in ("done", "stale") and bool(nxt["translation"])
        with self.lock:
            page["status"] = "running"
            page["error"] = None
            self.version += 1  # tell the page which one is being translated now (it drives the progress animation)
            gl = list(self.state["glossary"])
        src = page_source_text(page)
        req = TranslationRequest(
            page=n,
            page_source=src,
            carry_source=page["carry_in"],
            previous_source=page_source_text(prev) if prev else None,
            previous_translation=prev["translation"] if prev else None,
            glossary=glossary.relevant_terms(gl, src, page["carry_in"]),
            page_image=self._page_image(n) if page_images else None,
            next_source=page_source_text(nxt) if show_next else None,
            next_translation=nxt["translation"] if next_done else None,
        )
        old_tail = _last_block(page["translation"])
        res = translator(req)
        adjusted = False
        with self.lock:
            if res.previous_last_paragraph is not None and prev and not page["carry_in"] and prev["translation"]:
                prev["translation"], _ = edit_edge_paragraph(prev["translation"], True, res.previous_last_paragraph)
            if res.next_first_paragraph is not None and next_done:
                nxt["translation"], adjusted = edit_edge_paragraph(nxt["translation"], False, res.next_first_paragraph)
            anchors = {o["image"]: o.get("caption", "") for o in page["own"] if o.get("image")}
            legends = {ft["image"]: ft["items"] for ft in getattr(res, "figure_texts", [])}
            page["translation"] = adoc.tidy(place_images(res.page_translation, page.get("images", []), anchors, legends))
            page["carry_translation"] = adoc.tidy(res.carry_translation) if page["carry_in"] and res.carry_translation else None
            page["edited"] = page["carry_edited"] = False  # machine output replaces manual edits
            page["status"] = "done"
            page["stale_why"] = []
            page["translated_at"] = round(time.time())
            added = glossary.merge_terms(self.state["glossary"], res.new_terms, n)
            if added:  # pages translated without these terms may have used other names for them
                for q, hit in glossary.inconsistent_terms(self.pages, added).items():
                    if q != n and self.pages[q - 1]["status"] == "done":
                        _mark_stale(self.pages[q - 1], {"k": "new_term", "page": n, "terms": hit[:6]})
            self.save()
        # the next page was translated with this page's last paragraph as context: only a change there matters
        return adjusted or _last_block(page["translation"]) == old_tail

    def _page_image(self, n: int) -> bytes | None:
        """The page as a JPEG for the model; if it cannot be rendered the page is still translated from its text."""
        try:
            return render_page_image(self.pdf_path, n)
        except Exception as e:  # noqa: BLE001
            print(f"cannot render page {n} as an image ({type(e).__name__}: {e}); translating from the text only", file=sys.stderr)
            return None

    def run(self, translator: Translator, which: str | list[int] = "pending", page_images: bool = False) -> None:
        """Translate pages sequentially (later pages depend on earlier translations).

        page_images: also send each page's picture to the model (the "attach page images" option)."""
        with self.lock:
            if self.running:
                return
            self.running = True
            self.stop_flag = False
            self.version += 1
        try:
            if which == "all" and self.state.get("plan_version", 1) < PLAN_VERSION:
                self.replan()  # every page is translated again anyway, so an outdated plan can be replaced now
            for n in self.todo(which):
                if self.stop_flag:
                    break
                try:
                    consistent = self.translate_page(n, translator, page_images)
                    if isinstance(which, list) and n < len(self.pages) and n + 1 not in which and not consistent:
                        nxt = self.pages[n]  # the end of its context (previous translation) changed
                        if nxt["status"] == "done":
                            _mark_stale(nxt, {"k": "context", "page": n})
                            self.save()
                except Exception as e:  # noqa: BLE001 - surface to UI, stop the run
                    with self.lock:
                        self.pages[n - 1]["status"] = "error"
                        self.pages[n - 1]["error"] = f"{type(e).__name__}: {e}"
                        self.save()
                    break
        finally:
            with self.lock:
                self.running = False
                self.version += 1

    # ---- manual editing ----------------------------------------------
    def page_text(self, n: int) -> str:
        with self.lock:
            return adoc.page_block(self.state, n)

    def edit_page(self, n: int, text: str) -> None:
        """Replace page n's AsciiDoc (including its `// @span` carried paragraphs) with the user's text."""
        with self.lock:
            translation, carried = adoc.parse_block(n, text)
            translation, carried = adoc.tidy(translation), {k: adoc.tidy(v) for k, v in carried.items()}
            page = self.pages[n - 1]
            page["translation"] = translation
            page["edited"] = True
            if page["status"] in ("pending", "error"):
                page["status"] = "done"  # a hand-written page counts as translated
            for q in self.pages:
                if q.get("carry_origin") == n:
                    new = carried.get(q["n"]) or None  # a deleted marker drops that carried paragraph
                    if new != q.get("carry_translation"):
                        q["carry_translation"] = new
                        q["carry_edited"] = True
            self.save()

    # ---- glossary editing -------------------------------------------
    def update_glossary(self, new_terms: list[dict]) -> list[int]:
        """Apply a user-edited glossary; mark affected done pages stale. Returns their numbers."""
        with self.lock:
            old = list(self.state["glossary"])
            final, changed = glossary.apply_user_edit(old, new_terms)
            self.state["glossary"] = final
            names = {glossary._key(t["source"]): t["source"] for t in [*old, *final]}
            was = {glossary._key(t["source"]): t["target"] for t in old}  # the names the pages were translated with
            affected = glossary.affected_terms(self.pages, changed)
            for n, keys in affected.items():
                if self.pages[n - 1]["status"] == "done":
                    _mark_stale(self.pages[n - 1], {"k": "edit_term", "terms": [names.get(k, k) for k in keys][:6], "old": [was[k] for k in keys if was.get(k)][:6]})
            self.save()
            return [n for n in affected if self.pages[n - 1]["status"] == "stale"]


def _mark_stale(page: dict, why: dict) -> None:
    """Flag a translated page as needing a new translation and remember why (shown on its badge)."""
    page["status"] = "stale"
    reasons = page.setdefault("stale_why", [])
    if why not in reasons:
        reasons.append(why)
        del reasons[:-6]


def list_projects(root: Path) -> list[str]:
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if (p / STATE_FILE).exists())


def slugify(name: str) -> str:
    stem = Path(name).stem
    slug = re.sub(r"[^\w\-.]+", "_", stem, flags=re.UNICODE).strip("._")
    return slug or "document"



