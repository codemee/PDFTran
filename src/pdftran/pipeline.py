"""Page-by-page translation pipeline with resumable state."""

from __future__ import annotations

import json
import re
import sys
import threading
from pathlib import Path
from typing import Callable

from . import adoc, glossary
from .carry import body_size, find_tail, first_text
from .extract import LABEL_MAX_CHARS, Paragraph, extract_pages, normalize_caption_number, render_page_image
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
IMAGES_VERSION = 7  # 1: raster pictures only; 2: + vector figures found through their captions (PNG); 3: vector figures as SVG, + text inside figures; 4: + narrow tall vector figures; 5: figure blocks moved in front of bold captions ("*圖 3.2*"); 6: figures made of hairlines (arrows, dimension lines); 7: running heads no longer drawn into figures, small pseudocode boxes belong to the figure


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
    new = adoc.fix_title_levels(replacement.strip())
    if new:
        blocks[i] = new
    else:
        del blocks[i]
    return "\n\n".join(blocks), True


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

    # ---- persistence -------------------------------------------------
    @classmethod
    def create(cls, root: Path, project_id: str, pdf_bytes: bytes, source_name: str) -> "Project":
        proj = cls(root, project_id)
        proj.dir.mkdir(parents=True, exist_ok=True)
        proj.pdf_path.write_bytes(pdf_bytes)
        proj.state = {
            "version": 1,
            "images_version": IMAGES_VERSION,
            "plan_version": PLAN_VERSION,
            "source_name": source_name,
            "pages": plan_pages(extract_pages(proj.pdf_path, proj.dir / "images")),
            "glossary": [],
        }
        proj.save()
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
                if p.get(key) and adoc.fix_title_levels(p[key]) != p[key]:
                    p[key], fixed = adoc.fix_title_levels(p[key]), True
        if fixed:
            proj.save()
        return proj

    def save(self) -> None:
        with self.lock:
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
                fresh = plan_pages(extract_pages(self.pdf_path, self.dir / "images"))
            except Exception as e:  # noqa: BLE001 - keep working with the old plan
                print(f"cannot re-plan {self.id}: {type(e).__name__}: {e}", file=sys.stderr)
                return False
            if len(fresh) != len(self.pages):
                return False
            for page, new in zip(self.pages, fresh):
                for key in ("own", "images", "carry_in", "carry_origin"):
                    page[key] = new[key]
                page["carry_translation"] = None
                page["carry_edited"] = False
            self.state["plan_version"] = PLAN_VERSION
            self.state["images_version"] = IMAGES_VERSION
            self.save()
            return True

    def upgrade_images(self) -> int:
        """Bring an older project up to date with the picture extraction. Returns how many pictures were added or
        converted.

        The PDF is scanned again. A picture a page does not have yet is saved, its marker goes into the page's source
        (so a re-translation places it) and, if the page is translated already, an image block goes into the
        translation before its figure caption. A vector figure stored as a PNG by an earlier version becomes an SVG
        (the translation's reference is switched). Pictures a page already has otherwise stay as they are; only their
        figure texts (labels) are filled in. Translating the labels needs the model: it happens when the page is
        translated again."""
        with self.lock:
            if self.running or not self.legacy:
                return 0
            try:
                fresh = extract_pages(self.pdf_path, self.dir / "images")
            except Exception as e:  # noqa: BLE001 - the project still works without pictures
                print(f"cannot extract the pictures of {self.id}: {type(e).__name__}: {e}", file=sys.stderr)
                return 0
            changed = 0
            stem = lambda n: n.rsplit(".", 1)[0]  # noqa: E731
            for page, paras in zip(self.pages, fresh):
                pics = [p for p in paras if p.image]
                have = {stem(n): n for n in page.get("images", [])}
                own = page["own"]
                new: list = []
                for pic in pics:
                    old = have.get(stem(pic.image))
                    if old == pic.image:  # the same picture: just the figure texts are new
                        for o in own:
                            if o.get("image") == old:
                                o["labels"] = o.get("labels") or pic.labels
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
                if new and page["translation"]:
                    page["translation"] = insert_image_blocks(
                        page["translation"], [p.image for p in new], {p.image: p.caption for p in new}
                    )
                if page["translation"]:
                    page["translation"] = relocate_images(page["translation"], {p.image: p.caption for p in pics if p.caption})
                page["images"] = [p.image for p in pics]
                changed += len(new)
            self.state["images_version"] = IMAGES_VERSION
            self.save()
            return changed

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
            "version": self.version,
            "images": sum(len(p.get("images", [])) for p in self.pages),
            "pages": [
                {
                    "n": p["n"],
                    "status": p["status"],
                    "error": p["error"],
                    "edited": bool(p.get("edited") or p.get("carry_edited")),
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
            page["translation"] = adoc.fix_title_levels(place_images(res.page_translation, page.get("images", []), anchors, legends))
            page["carry_translation"] = adoc.fix_title_levels(res.carry_translation) if page["carry_in"] and res.carry_translation else None
            page["edited"] = page["carry_edited"] = False  # machine output replaces manual edits
            page["status"] = "done"
            added = glossary.merge_terms(self.state["glossary"], res.new_terms, n)
            if added:  # pages translated without these terms may have used other names for them
                for q in glossary.affected_pages(self.pages, {glossary._key(t["source"]) for t in added}):
                    if q != n and self.pages[q - 1]["status"] == "done":
                        self.pages[q - 1]["status"] = "stale"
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
                            nxt["status"] = "stale"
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
            final, changed = glossary.apply_user_edit(self.state["glossary"], new_terms)
            self.state["glossary"] = final
            affected = glossary.affected_pages(self.pages, changed)
            for n in affected:
                if self.pages[n - 1]["status"] == "done":
                    self.pages[n - 1]["status"] = "stale"
            self.save()
            return [n for n in affected if self.pages[n - 1]["status"] == "stale"]


def list_projects(root: Path) -> list[str]:
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if (p / STATE_FILE).exists())


def slugify(name: str) -> str:
    stem = Path(name).stem
    slug = re.sub(r"[^\w\-.]+", "_", stem, flags=re.UNICODE).strip("._")
    return slug or "document"



