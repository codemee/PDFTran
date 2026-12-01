"""Pack a project into one .zip (backup / move to another computer) and unpack such a .zip as a new project.

The archive holds the project folder's files: `source.pdf`, `state.json`, `glossary.json` and `<id>.adoc`.
Only `source.pdf` and `state.json` are needed to import; the other two are regenerated from the state.
Nothing from outside the project (API key, settings) is ever packed.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from pathlib import Path

import pymupdf

from .pipeline import STATE_FILE, Project, list_projects, slugify

STATUSES = {"pending", "running", "done", "stale", "error"}
IMAGE_NAME = re.compile(r"[\w\-]+\.(?:png|jpg|svg)")  # the only file names allowed in a project's images/ folder
_UNSAFE_SVG = re.compile(r"<\s*(?:script|foreignObject|iframe|object|embed)|\bon\w+\s*=|javascript:|(?:href|src)\s*=\s*['\"]\s*(?!#|data:image/)", re.I)


def is_safe_svg(data: bytes) -> bool:
    """Our own SVGs are plain paths; one from an imported file must not carry scripts, handlers or external references."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return text.lstrip().startswith(("<svg", "<?xml")) and not _UNSAFE_SVG.search(text)
MAX_MEMBER_BYTES = 1024 * 1024 * 1024  # refuse absurd (zip-bomb) members


def pack(project: Project) -> bytes:
    """The project as a .zip (a consistent snapshot: taken under the project's lock)."""
    buf = io.BytesIO()
    with project.lock, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("source.pdf", STATE_FILE, "glossary.json", f"{project.id}.adoc"):
            path = project.dir / name
            if path.exists():
                z.write(path, name)
        images = project.dir / "images"
        for img in sorted(images.glob("*")) if images.is_dir() else []:
            if IMAGE_NAME.fullmatch(img.name):
                z.write(img, f"images/{img.name}")
    return buf.getvalue()


def _validate_state(state) -> None:
    """Raises ValueError unless `state` looks like a PDFTran project state; fills in optional fields."""
    bad = ValueError("不是有效的 PDFTran 專案檔（state.json 內容不正確）")
    if not isinstance(state, dict) or not isinstance(state.get("source_name"), str):
        raise bad
    pages, glossary = state.get("pages"), state.get("glossary", [])
    if not isinstance(pages, list) or not pages or not isinstance(glossary, list):
        raise bad
    for i, p in enumerate(pages, 1):
        if not isinstance(p, dict) or p.get("n") != i or p.get("status") not in STATUSES:
            raise bad
        if not isinstance(p.get("own"), list) or not isinstance(p.get("translation", ""), str):
            raise bad
        p.setdefault("translation", "")
        imgs = p.get("images", [])  # absent in projects made before pictures were extracted: stays absent (= legacy)
        if not isinstance(imgs, list) or not all(isinstance(n, str) and IMAGE_NAME.fullmatch(n) for n in imgs):
            raise bad
        for key in ("carry_in", "carry_origin", "carry_translation", "error"):
            p.setdefault(key, None)
        for key in ("edited", "carry_edited"):
            p.setdefault(key, False)
    for t in glossary:
        if not isinstance(t, dict) or not isinstance(t.get("source"), str) or not isinstance(t.get("target"), str):
            raise bad
        t.setdefault("note", "")
        t.setdefault("first_page", 0)
        t.setdefault("locked", False)
    state["glossary"] = glossary
    state.setdefault("version", 1)


def unpack(root: Path, data: bytes) -> Project:
    """Create a new project from an archive made by `pack`. Raises ValueError with a message for the user."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError("不是有效的專案檔（需要 PDFTran 匯出的 .zip）") from e
    with z:
        names = set(z.namelist())
        if "state.json" not in names or "source.pdf" not in names:
            raise ValueError("不是 PDFTran 的專案檔（缺少 state.json 或 source.pdf）")
        if any(z.getinfo(n).file_size > MAX_MEMBER_BYTES for n in ("state.json", "source.pdf")):
            raise ValueError("專案檔太大")
        try:
            state = json.loads(z.read("state.json").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("不是有效的 PDFTran 專案檔（state.json 無法讀取）") from e
        _validate_state(state)
        pdf = z.read("source.pdf")
        wanted = {n for p in state["pages"] for n in p.get("images", [])}
        pictures = {n: z.read(f"images/{n}") for n in sorted(wanted) if f"images/{n}" in names}  # only what the state names
    if wanted - set(pictures):
        raise ValueError("專案檔缺少部分圖片（images/ 資料夾不完整）")
    if any(n.endswith(".svg") and not is_safe_svg(d) for n, d in pictures.items()):
        raise ValueError("專案檔裡的 SVG 圖片含有不安全的內容（腳本或外部連結），已拒絕匯入")
    if not pdf.startswith(b"%PDF"):
        raise ValueError("專案檔裡的 source.pdf 不是有效的 PDF")
    try:
        with pymupdf.open("pdf", pdf) as doc:
            count = doc.page_count
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"專案檔裡的 PDF 無法開啟：{e}") from e
    if count != len(state["pages"]):
        raise ValueError(f"專案檔的內容不一致（PDF 有 {count} 頁，但狀態記錄 {len(state['pages'])} 頁）")

    pid = slugify(state["source_name"] + ".pdf")
    base, i = pid, 2
    existing = set(list_projects(root))
    while pid in existing:
        pid, i = f"{base}-{i}", i + 1
    proj = Project(root, pid)
    proj.dir.mkdir(parents=True, exist_ok=False)
    try:
        proj.pdf_path.write_bytes(pdf)
        if pictures:
            (proj.dir / "images").mkdir()
            for name, data_ in pictures.items():
                (proj.dir / "images" / name).write_bytes(data_)
        proj.state = state
        for p in proj.pages:  # an archive taken mid-run must not leave pages stuck
            if p["status"] == "running":
                p["status"] = "pending"
        proj.save()  # writes state.json, glossary.json and <id>.adoc
    except Exception:
        shutil.rmtree(proj.dir, ignore_errors=True)
        raise
    return proj


def delete(root: Path, project_id: str) -> None:
    """Remove the project folder (source copy, translation, glossary). Refuses anything that isn't a project."""
    target = (Path(root) / project_id).resolve()
    if target.parent != Path(root).resolve() or not (target / STATE_FILE).exists():
        raise ValueError("找不到專案")
    shutil.rmtree(target)
