"""FastAPI app: upload PDFs, run translation, serve the side-by-side viewer."""

from __future__ import annotations

import asyncio
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

import pymupdf
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, adoc, archive, credentials, docx_export, export
from .extract import Cancelled
from .pipeline import Project, list_projects, slugify
from .translate import DEFAULT_MODEL, ClaudeTranslator, DemoTranslator, Translator

mimetypes.add_type("text/javascript", ".mjs")  # Windows registry may map it to text/plain
STATIC = Path(__file__).parent / "static"
EXPORT_MEDIA = {"pdf": "application/pdf", "epub": "application/epub+zip",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
MAX_TEMPLATE_BYTES = 30 * 1024 * 1024  # a Word template uploaded in the export window
DEFAULT_FONT_SIZE, MIN_FONT_SIZE, MAX_FONT_SIZE = 14, 11, 28


LANGS = ("auto", "zh-TW", "en")  # UI language: auto = follow the system / browser language
THEMES = ("auto", "light", "dark")  # colour theme: auto = follow the system
IMAGE_ZOOM = (0.5, 2.5)
TABLE_ZOOM = (0.5, 1.5)


def _clamp_zoom(value, lo: float, hi: float) -> float | None:
    """A usable zoom factor (figures / tables), or None (= use the default of 1)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return None if v != v else round(max(lo, min(hi, v)), 2)


def _clamp_font(value) -> int | None:
    """A usable translation font size in px, or None (= use the default)."""
    try:
        n = round(float(value))
    except (TypeError, ValueError):
        return None
    return max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, n))


def list_models(api_key: str) -> list[dict]:
    """The models this API key can use (newest first, as the API returns them)."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    return [{"id": m.id, "name": getattr(m, "display_name", None) or m.id} for m in client.models.list(limit=100)]


def create_app(
    data_dir: Path,
    translator_factory: Callable[[], Translator] | None = None,
    token: str | None = None,
    models_lister: Callable[[str], list[dict]] | None = None,
) -> FastAPI:
    """`data_dir` is the per-user data folder: `projects/` and `settings.json` live inside it."""
    data_dir = Path(data_dir)
    root = data_dir / "projects"
    root.mkdir(parents=True, exist_ok=True)
    settings_file = data_dir / "settings.json"
    demo = bool(os.environ.get("PDFTRAN_FAKE"))
    # settings.json holds preferences only (model name, translation font size). The API key lives in the OS
    # credential store (never in a plain file); if none is available it stays in memory for this session.
    settings: dict = {"api_key": None if demo else credentials.load_key(), "model": None, "font_size": None, "page_images": False, "image_zoom": None, "table_zoom": None, "pdf_font_pt": None, "docx_template": None, "lang": "auto", "theme": "auto", "last_project": None}
    docx_template_file = data_dir / "docx-template.docx"  # the Word template of the export (its name is in settings["docx_template"])
    key_persisted = bool(settings["api_key"])
    try:
        saved = json.loads(settings_file.read_text(encoding="utf-8"))
        settings["lang"] = saved.get("lang") if saved.get("lang") in LANGS else "auto"
        settings["theme"] = saved.get("theme") if saved.get("theme") in THEMES else "auto"
        settings["model"] = saved.get("model") or None
        settings["font_size"] = _clamp_font(saved.get("font_size"))
        settings["page_images"] = saved.get("page_images") is True
        settings["image_zoom"] = _clamp_zoom(saved.get("image_zoom"), *IMAGE_ZOOM)
        settings["table_zoom"] = _clamp_zoom(saved.get("table_zoom"), *TABLE_ZOOM)
        settings["last_project"] = saved.get("last_project") if isinstance(saved.get("last_project"), str) else None
        if saved.get("pdf_font_pt") is not None:
            settings["pdf_font_pt"] = export.clamp_font_pt(saved["pdf_font_pt"])
        if isinstance(saved.get("docx_template"), str) and docx_template_file.is_file():
            settings["docx_template"] = saved["docx_template"]
    except (OSError, ValueError, AttributeError):
        pass

    def save_prefs() -> None:
        settings_file.write_text(
            json.dumps(
                {k: settings[k] for k in ("model", "font_size", "page_images", "image_zoom", "table_zoom", "pdf_font_pt", "docx_template", "lang", "theme", "last_project")},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def default_factory() -> Translator:
        if demo:
            return DemoTranslator()
        key = settings["api_key"] or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("尚未設定 API 金鑰，請按上方「設定」輸入")
        import anthropic

        return ClaudeTranslator(model=settings["model"], client=anthropic.Anthropic(api_key=key))

    factory = translator_factory or default_factory
    projects: dict[str, Project] = {}
    exports: dict[str, dict] = {}  # export job id -> state of a PDF / ePUB being made in the background
    upgrades: dict[str, dict] = {}  # project id -> the background upgrade of an older project (see upgrade_start)
    if root.exists():  # a PDF that was still being read when the app closed: its folder has a PDF but no state
        for d in root.iterdir():
            if d.is_dir() and (d / "source.pdf").exists() and not (d / "state.json").exists():
                shutil.rmtree(d, ignore_errors=True)
    app = FastAPI(title="PDFTran")
    app.state.stopping = False  # set by the desktop launcher on exit: ends the open event streams

    if token:
        # Desktop mode: other local programs must not be able to drive the API. The window opens
        # `/?token=<random per launch>`, which sets a SameSite=Strict cookie; everything else needs it.
        cookie_name = "pdftran_token"

        @app.middleware("http")
        async def require_token(request: Request, call_next):
            if request.query_params.get("token") == token:
                resp = RedirectResponse(request.url.path or "/")
                resp.set_cookie(cookie_name, token, httponly=True, samesite="strict")
                return resp
            if request.cookies.get(cookie_name) != token:
                return PlainTextResponse("Unauthorized", status_code=401)
            return await call_next(request)

    @app.get("/api/settings")
    def settings_get():
        source = "ui" if settings["api_key"] else ("env" if os.environ.get("ANTHROPIC_API_KEY") else None)
        return {
            "version": __version__,
            "demo": demo,
            "has_key": source is not None,
            "key_source": source,
            "key_persisted": key_persisted,  # False = only kept in memory (no credential store available)
            "model": settings["model"] or os.environ.get("PDFTRAN_MODEL") or DEFAULT_MODEL,
            "font_size": settings["font_size"] or DEFAULT_FONT_SIZE,  # translation text size in px
            "image_zoom": settings["image_zoom"] or 1.0,  # multiplier on top of the font-size scaling of figures
            "table_zoom": settings["table_zoom"] or 1.0,  # … and of tables
            "pdf_font_pt": settings["pdf_font_pt"] or export.PDF_FONT_PT,  # text size of exported PDFs
            "pdf_font_default": export.PDF_FONT_PT,
            "pdf_font_range": list(export.PDF_FONT_RANGE),
            "docx_template": settings["docx_template"],  # file name of the Word template of the export (None = plain styles)
            "page_images": settings["page_images"],  # also send each page's picture to the model (off by default)
            "lang": settings["lang"],  # UI language: auto / zh-TW / en
            "theme": settings["theme"],  # colour theme: auto / light / dark
            "last_project": settings["last_project"],  # the project that was open last: opened again at the next start
        }

    @app.put("/api/settings")
    def settings_put(body: dict):
        nonlocal key_persisted
        if "api_key" in body:  # empty string clears the stored key
            key = (body["api_key"] or "").strip() or None
            settings["api_key"] = key
            if key:
                key_persisted = credentials.save_key(key)
            else:
                credentials.delete_key()
                key_persisted = False
        if "model" in body:
            settings["model"] = (body["model"] or "").strip() or None
            save_prefs()
        if "font_size" in body:
            settings["font_size"] = _clamp_font(body["font_size"])
            save_prefs()
        for key, (lo, hi) in (("image_zoom", IMAGE_ZOOM), ("table_zoom", TABLE_ZOOM)):
            if key in body:
                settings[key] = _clamp_zoom(body[key], lo, hi)
                save_prefs()
        if "pdf_font_pt" in body:
            settings["pdf_font_pt"] = None if body["pdf_font_pt"] is None else export.clamp_font_pt(body["pdf_font_pt"])  # null = the default
            save_prefs()
        if "page_images" in body:
            settings["page_images"] = body["page_images"] is True  # anything but a real true means off
            save_prefs()
        if "last_project" in body:
            lp = body["last_project"]
            settings["last_project"] = lp if isinstance(lp, str) and lp else None
            save_prefs()
        for key, allowed in (("lang", LANGS), ("theme", THEMES)):
            if key in body:
                settings[key] = body[key] if body[key] in allowed else "auto"
                save_prefs()
        return settings_get()

    @app.put("/api/docx-template")
    async def docx_template_put(request: Request, name: str = "template.docx"):
        """Body: a Word template (.docx / .dotx). It is kept in the data folder and used by the Word export; the reply lists the
        styles of the manuscript template it lacks (those are made plainly)."""
        data = await request.body()
        if len(data) > MAX_TEMPLATE_BYTES:
            raise HTTPException(413, "範本檔太大")
        try:
            docx, missing = await asyncio.to_thread(docx_export.check_template, data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        docx_template_file.write_bytes(docx)
        settings["docx_template"] = Path(name).name[:120] or "template.docx"
        save_prefs()
        return {"name": settings["docx_template"], "missing": missing}

    @app.delete("/api/docx-template")
    def docx_template_delete():
        docx_template_file.unlink(missing_ok=True)
        settings["docx_template"] = None
        save_prefs()
        return {"name": None}

    @app.post("/api/models")
    def models_get(body: dict | None = None):
        """The models available to an API key: the key typed in the dialog (so it can be checked before saving),
        otherwise the stored one. The key is only used for this one request and is never stored here."""
        current = settings["model"] or os.environ.get("PDFTRAN_MODEL") or DEFAULT_MODEL
        if demo:
            return {"models": [{"id": DEFAULT_MODEL, "name": "Claude Sonnet 5.5（示範）"}], "current": current}
        key = ((body or {}).get("api_key") or "").strip() or settings["api_key"] or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise HTTPException(400, "尚未設定 API 金鑰")
        try:
            items = (models_lister or list_models)(key)
        except Exception as e:  # noqa: BLE001 - report it to the dialog instead of a 500
            status = getattr(e, "status_code", None)
            if status in (401, 403) or type(e).__name__ == "AuthenticationError":
                raise HTTPException(401, "金鑰無效或沒有權限") from e
            raise HTTPException(502, f"無法取得模型清單：{e}") from e
        return {"models": items, "current": current}

    def get(pid: str) -> Project:
        if pid not in projects:
            if pid not in list_projects(root):
                raise HTTPException(404, "找不到專案")
            projects[pid] = Project.load(root, pid)
        return projects[pid]

    @app.get("/api/projects")
    def projects_list():
        out = []
        for pid in list_projects(root):
            p = get(pid)
            done = sum(1 for x in p.pages if x["status"] == "done")
            out.append({"id": pid, "source_name": p.state["source_name"], "pages": len(p.pages), "done": done})
        return out

    def ready(p: Project) -> None:
        if p.preparing:
            raise HTTPException(409, "正在讀取 PDF 內容，請稍候")

    @app.put("/api/projects")
    async def project_upload(request: Request, name: str = "document.pdf"):
        """The PDF is stored and the project opens at once (the PDF can be read on screen); the text and pictures are read
        in the background (`preparing` in the summary tells how far, `POST .../prepare/cancel` stops it)."""
        data = await request.body()
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, "不是有效的 PDF 檔")
        pid = slugify(name)
        base, i = pid, 2
        while pid in list_projects(root) or pid in projects:
            pid, i = f"{base}-{i}", i + 1
        try:
            proj = await asyncio.to_thread(Project.begin, root, pid, data, Path(name).stem)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"無法解析 PDF：{e}") from e
        projects[pid] = proj

        def work() -> None:
            try:
                proj.prepare(isolated=True)  # in another process: reading a big book must not slow the window down
            except Cancelled:
                proj.discard()
                projects.pop(pid, None)
            except Exception as e:  # noqa: BLE001
                proj.discard()
                with proj.lock:
                    proj.prepare_error = f"無法解析 PDF：{e}"
                    proj.preparing = None
                    proj.version += 1

        threading.Thread(target=work, name=f"prepare-{pid}", daemon=True).start()
        return proj.summary()

    @app.post("/api/projects/{pid}/prepare/cancel")
    def prepare_cancel(pid: str):
        p = get(pid)
        p.cancel_prepare()
        return {"ok": True}

    @app.post("/api/projects/import")
    async def project_import(request: Request):
        """Body: a .zip made by "export project". Creates a new project (never overwrites an existing one)."""
        data = await request.body()
        try:
            proj = await asyncio.to_thread(archive.unpack, root, data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        projects[proj.id] = proj
        return proj.summary()

    @app.get("/api/projects/{pid}/archive")
    async def project_archive(pid: str):
        ready(get(pid))
        return Response(await asyncio.to_thread(archive.pack, get(pid)), media_type="application/zip")

    @app.delete("/api/projects/{pid}")
    def project_delete(pid: str):
        p = get(pid)
        if p.running:
            raise HTTPException(409, "翻譯進行中，請先停止再移除")
        if p.preparing or p.prepare_error:  # never finished: nothing of it is on disk (the reader removes it)
            p.cancel_prepare()
            projects.pop(pid, None)
            return {"deleted": pid}
        with p.lock:
            try:
                archive.delete(root, pid)
            except OSError as e:
                raise HTTPException(500, f"無法刪除專案資料夾：{e}") from e
            projects.pop(pid, None)
        return {"deleted": pid}

    @app.get("/api/projects/{pid}")
    async def project_info(pid: str):
        p = get(pid)
        # `legacy`: made by an older version; the page then asks for `.../upgrade` (with progress) before it shows the project
        return {**p.summary(), "glossary": p.state["glossary"], "legacy": p.legacy and not p.preparing and not p.running}

    def upgrade_view(job: dict) -> dict:
        return {"state": job["state"], "pct": job["pct"], "changed": job["changed"]}

    @app.post("/api/projects/{pid}/upgrade")
    def upgrade_start(pid: str):
        """Bring an older project up to date with the picture extraction, in the background: poll `GET .../upgrade` for how far
        it is, `POST .../upgrade/cancel` stops it (the project then stays as it was and is asked again next time)."""
        p = get(pid)
        job = upgrades.get(pid)
        if job and job["state"] == "running":
            return upgrade_view(job)
        if p.preparing or p.running or not p.legacy:
            return {"state": "done", "pct": 100, "changed": 0}
        job = upgrades[pid] = {"state": "running", "pct": 0, "changed": 0, "cancel": threading.Event()}

        def report(fraction: float) -> None:
            job["pct"] = min(99, int(fraction * 100))

        def work() -> None:
            try:
                job["changed"] = p.upgrade_images(report, job["cancel"], isolated=True)
                job["state"] = "done"
            except Cancelled:
                job["state"] = "cancelled"
            except Exception as e:  # noqa: BLE001 - the project works without the new pictures
                print(f"cannot upgrade {pid}: {type(e).__name__}: {e}", file=sys.stderr)
                job["state"] = "done"
            job["pct"] = 100

        threading.Thread(target=work, name=f"upgrade-{pid}", daemon=True).start()
        return upgrade_view(job)

    @app.get("/api/projects/{pid}/upgrade")
    def upgrade_status(pid: str):
        get(pid)
        job = upgrades.get(pid)
        return upgrade_view(job) if job else {"state": "idle", "pct": 0, "changed": 0}

    @app.post("/api/projects/{pid}/upgrade/cancel")
    def upgrade_cancel(pid: str):
        get(pid)
        if upgrades.get(pid):
            upgrades[pid]["cancel"].set()
        return {"ok": True}

    @app.get("/api/projects/{pid}/pdf")
    def project_pdf(pid: str):
        return FileResponse(get(pid).pdf_path, media_type="application/pdf")

    @app.get("/api/projects/{pid}/adoc")
    def project_adoc(pid: str):
        p = get(pid)
        # (while the PDF is still being read nothing is saved yet: the pages have no translation)
        text = adoc.assemble(p.state) if p.preparing else (p.dir / f"{pid}.adoc").read_text(encoding="utf-8")
        return PlainTextResponse(text, headers={"X-Version": str(p.version)})

    @app.get("/api/projects/{pid}/images/{name}")
    def project_image(pid: str, name: str):
        """A picture extracted from the PDF (shown in the viewer, exported with the translation)."""
        path = get(pid).dir / "images" / name
        if not archive.IMAGE_NAME.fullmatch(name) or not path.is_file():
            raise HTTPException(404, "找不到圖片")
        kind = {"png": "image/png", "jpg": "image/jpeg", "svg": "image/svg+xml"}[name.rsplit(".", 1)[1]]
        # an SVG opened on its own must not be able to run anything, whatever file it is (imported projects)
        headers = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox", "X-Content-Type-Options": "nosniff"}
        return FileResponse(path, media_type=kind, headers=headers)

    @app.get("/api/projects/{pid}/images-zip")
    def project_images_zip(pid: str):
        """Every picture the translation shows, as a flat zip (no .adoc)."""
        p = get(pid)
        with p.lock:
            adoc = (p.dir / f"{pid}.adoc").read_text(encoding="utf-8")
        used = sorted(set(re.findall(r"images/([\w.\-]+)\[", adoc)))
        files = [p.dir / "images" / n for n in used if archive.IMAGE_NAME.fullmatch(n) and (p.dir / "images" / n).is_file()]
        if not files:
            raise HTTPException(404, "譯文中沒有圖片")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.write(f, f.name)
        return Response(buf.getvalue(), media_type="application/zip")

    @app.post("/api/projects/{pid}/formulas-zip")
    def project_formulas_zip(pid: str, body: dict):
        """The page converts each formula to an SVG (MathJax) and sends them; the reply is a flat zip of those files."""
        get(pid)
        files = body.get("files")
        if not isinstance(files, list) or not files:
            raise HTTPException(400, "沒有公式可匯出")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                name, svg = (f.get("name"), f.get("svg")) if isinstance(f, dict) else (None, None)
                if not isinstance(name, str) or not isinstance(svg, str) or not re.fullmatch(r"p\d{3,}-eq\d{1,5}\.svg", name):
                    raise HTTPException(400, "公式檔格式不正確")
                z.writestr(name, svg)
        return Response(buf.getvalue(), media_type="application/zip")

    @app.get("/api/projects/{pid}/adoc-bundle")
    def project_adoc_bundle(pid: str):
        """The .adoc plus its images/ folder as a zip (an .adoc alone would lose its pictures)."""
        p = get(pid)
        ready(p)
        buf = io.BytesIO()
        with p.lock, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(p.dir / f"{pid}.adoc", f"{pid}.adoc")
            for img in sorted((p.dir / "images").glob("*")) if (p.dir / "images").is_dir() else []:
                if archive.IMAGE_NAME.fullmatch(img.name):
                    z.write(img, f"images/{img.name}")
        return Response(buf.getvalue(), media_type="application/zip")

    @app.post("/api/projects/{pid}/export/{fmt}")
    async def project_export(pid: str, fmt: str, body: dict):
        """The page sends the rendered chapters (see export.py); the reply is the finished PDF / ePUB file."""
        build = export_builder(pid, fmt, body)
        try:
            data = await asyncio.to_thread(build, None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return Response(data, media_type=EXPORT_MEDIA[fmt])

    def export_builder(pid: str, fmt: str, body: dict) -> Callable:
        """Check the request and return `build(progress) -> bytes` (the layout; it runs in a thread)."""
        p = get(pid)
        if fmt not in EXPORT_MEDIA:
            raise HTTPException(404, "不支援的匯出格式")
        title = str(body.get("title") or pid).strip()
        try:
            chapters = export.parse_chapters(body.get("chapters"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        extra = {"math": body["math"]} if fmt in ("pdf", "docx") and isinstance(body.get("math"), dict) else {}  # pictures of the formulas
        font_pt = export.clamp_font_pt(body.get("font_pt", export.PDF_FONT_PT))  # the text size of the PDF

        def build(progress, cancel=None):
            if fmt == "docx":
                template = docx_template_file.read_bytes() if settings["docx_template"] and docx_template_file.is_file() else None
                return docx_export.build_docx(title, chapters, p.dir / "images", extra.get("math"), template, progress)
            if fmt == "pdf" and cancel is not None:  # in the background: in a child process, see build_pdf_isolated
                return export.build_pdf_isolated(title, chapters, p.dir / "images", extra.get("math"), progress, cancel, font_pt)
            if fmt == "pdf":
                return export.build_pdf(title, chapters, images_dir=p.dir / "images", font_pt=font_pt, **extra)
            return export.build_epub(title, chapters, images_dir=p.dir / "images")

        return build

    @app.post("/api/projects/{pid}/export/{fmt}/start")
    def export_start(pid: str, fmt: str, body: dict):
        """Like the export above, but in the background: the reply is a job id; poll `GET /api/export-jobs/{id}` for how far the
        layout is, fetch the file from `.../file`, or stop it with `POST .../cancel`."""
        build = export_builder(pid, fmt, body)
        now = time.time()
        for k in [k for k, j in exports.items() if now - j["at"] > 900]:  # forgotten jobs (the page went away)
            exports.pop(k, None)
        job = {"state": "running", "phase": "", "pct": 0, "pages": 0, "error": "", "data": None, "at": now, "cancel": threading.Event()}
        job_id = secrets.token_urlsafe(9)
        exports[job_id] = job

        def progress(phase: str, fraction: float, pages: int = 0) -> None:
            if job["cancel"].is_set():
                raise Cancelled()
            job.update(phase=phase, pct=int(fraction * 100), pages=pages, at=time.time())

        def work() -> None:
            try:
                data = build(progress, job["cancel"])
                if job["cancel"].is_set():
                    raise Cancelled()
                job.update(state="done", data=data, pct=100, at=time.time())
            except Cancelled:
                job.update(state="cancelled", data=None)
            except Exception as e:  # noqa: BLE001 - shown in the export dialog
                job.update(state="error", error=str(e) or type(e).__name__, data=None)

        threading.Thread(target=work, name=f"export-{job_id}", daemon=True).start()
        return {"job": job_id}

    def export_job(job_id: str) -> dict:
        job = exports.get(job_id)
        if job is None:
            raise HTTPException(404, "沒有這個匯出工作")
        return job

    @app.get("/api/export-jobs/{job_id}")
    def export_status(job_id: str):
        job = export_job(job_id)
        return {k: job[k] for k in ("state", "phase", "pct", "pages", "error")}

    @app.get("/api/export-jobs/{job_id}/file")
    def export_file(job_id: str, fmt: str = "pdf"):
        job = export_job(job_id)
        if job["state"] != "done":
            raise HTTPException(409, "檔案還沒有完成")
        exports.pop(job_id, None)
        return Response(job["data"], media_type=EXPORT_MEDIA.get(fmt, "application/octet-stream"))

    @app.post("/api/export-jobs/{job_id}/cancel")
    def export_cancel(job_id: str):
        job = exports.get(job_id)
        if job:
            job["cancel"].set()
        return {"ok": True}

    @app.post("/api/projects/{pid}/translate")
    async def translate(pid: str, body: dict | None = None):
        p = get(pid)
        ready(p)
        if p.running:
            raise HTTPException(409, "翻譯進行中")
        which = (body or {}).get("pages", "pending")
        try:
            translator = factory()
        except Exception as e:  # noqa: BLE001 - e.g. missing API key
            raise HTTPException(400, str(e)) from e
        if p.legacy:  # the page updates an older project (with a progress card) before it translates
            raise HTTPException(409, "這個專案需要先更新（重新掃描 PDF 中的圖片）才能翻譯")
        threading.Thread(target=p.run, args=(translator, which, settings["page_images"]), daemon=True).start()
        return {"started": True, "pages": p.todo(which)}

    @app.get("/api/projects/{pid}/pages/{n}")
    def page_get(pid: str, n: int):
        p = get(pid)
        if not 1 <= n <= len(p.pages):
            raise HTTPException(404, "沒有這一頁")
        return {"n": n, "text": p.page_text(n)}

    @app.get("/api/projects/{pid}/pages/{n}/find")
    def page_find(pid: str, n: int, q: list[str] = Query(default=[])):
        """Where the given words are on page `n` of the PDF, as fractions of the page (x, y, w, h), for highlighting."""
        p = get(pid)
        if not 1 <= n <= len(p.pages):
            raise HTTPException(404, "沒有這一頁")
        boxes = []
        with pymupdf.open(p.pdf_path) as doc:
            page = doc[n - 1]
            rect, rot = page.rect, page.rotation_matrix
            for word in dict.fromkeys(w.strip() for w in q[:12] if len(w.strip()) >= 2):
                for r in page.search_for(word):
                    r = pymupdf.Rect(r) * rot
                    boxes.append({"x": (r.x0 - rect.x0) / rect.width, "y": (r.y0 - rect.y0) / rect.height,
                                  "w": r.width / rect.width, "h": r.height / rect.height})
        return boxes[:200]

    @app.put("/api/projects/{pid}/pages/{n}")
    def page_put(pid: str, n: int, body: dict):
        p = get(pid)
        ready(p)
        if not 1 <= n <= len(p.pages):
            raise HTTPException(404, "沒有這一頁")
        if p.running:
            raise HTTPException(409, "翻譯進行中，請稍後再儲存修改")
        p.edit_page(n, str(body.get("text", "")))
        return {"n": n, "text": p.page_text(n)}

    @app.post("/api/projects/{pid}/pages/{n}/figures")
    async def figure_add(pid: str, n: int, body: dict):
        """The user framed a figure on the page: `rect` = [x0, y0, x1, y1] as shares of the page (0..1, top left origin)."""
        p = get(pid)
        ready(p)
        if not 1 <= n <= len(p.pages):
            raise HTTPException(404, "沒有這一頁")
        try:
            entry = await asyncio.to_thread(p.add_manual_figure, n, body.get("rect"))
        except ValueError as e:
            raise HTTPException(409 if "翻譯進行中" in str(e) else 400, str(e)) from e
        return {"name": entry["image"], "translated": bool(p.pages[n - 1].get("translation"))}

    @app.delete("/api/projects/{pid}/pages/{n}/figures/{name}")
    def figure_delete(pid: str, n: int, name: str):
        p = get(pid)
        ready(p)
        if not 1 <= n <= len(p.pages):
            raise HTTPException(404, "沒有這一頁")
        try:
            p.remove_manual_figure(n, name)
        except ValueError as e:
            raise HTTPException(409 if "翻譯進行中" in str(e) else 404, str(e)) from e
        return {"ok": True}

    @app.post("/api/projects/{pid}/pages/{n}/figures/{name}/move")
    def figure_move(pid: str, n: int, name: str, body: dict):
        """Move a figure of the translation up (`delta` < 0) or down by one block."""
        p = get(pid)
        ready(p)
        if not 1 <= n <= len(p.pages):
            raise HTTPException(404, "沒有這一頁")
        try:
            moved = p.move_figure(n, name, -1 if int(body.get("delta", 0)) < 0 else 1)
        except ValueError as e:
            raise HTTPException(409 if "翻譯進行中" in str(e) else 404, str(e)) from e
        return {"moved": moved}

    @app.post("/api/projects/{pid}/stop")
    def stop(pid: str):
        get(pid).stop_flag = True
        return {"ok": True}

    @app.put("/api/projects/{pid}/glossary")
    def glossary_put(pid: str, terms: list[dict]):
        p = get(pid)
        ready(p)
        if p.running:
            raise HTTPException(409, "翻譯進行中，請稍後再修改術語表")
        stale = p.update_glossary(terms)
        return {"glossary": p.state["glossary"], "stale": stale}

    @app.get("/api/projects/{pid}/events")
    async def events(pid: str, request: Request):
        p = get(pid)

        async def gen():
            last = None
            while not app.state.stopping and not await request.is_disconnected():
                if p.version != last:
                    last = p.version
                    yield f"data: {json.dumps(p.summary(), ensure_ascii=False)}\n\n"
                await asyncio.sleep(0.2)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/")
    @app.get("/index.html")
    def index():
        """index.html with the saved language / theme injected, so the first paint is already right (the desktop
        window's port changes on every launch, so the browser's localStorage cannot be relied on)."""
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        prefs = json.dumps({"lang": settings["lang"], "theme": settings["theme"]})
        return Response(page.replace("<!--PREFS-->", f"<script>window.__PREFS={prefs}</script>"), media_type="text/html",
                        headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app

