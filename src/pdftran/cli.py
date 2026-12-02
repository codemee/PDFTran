"""Command line entry.

    pdftran                       desktop window (the packaged PDFTran.exe does this when double-clicked)
    pdftran serve [--port N]      browser mode: only start the backend
    pdftran translate file.pdf    translate a whole PDF on the command line
    pdftran --version
"""

from __future__ import annotations

import argparse
import ctypes
import json
import multiprocessing
import os
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .paths import FROZEN, data_dir, migrate_legacy_data
from .pipeline import Project, slugify

NAME = "PDFTran"


def _setup_streams(data: Path, cli_use: bool) -> None:
    """A windowed (no console) build has sys.stdout/stderr = None, which breaks print() and logging.

    - With arguments (command-line use): attach to the parent terminal.
    - Still no output pipe (e.g. double-clicked): write to pdftran.log in the data folder.
    """
    if sys.platform == "win32" and cli_use and (sys.stdout is None or sys.stderr is None):
        try:
            if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
                if sys.stdout is None:
                    sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
                if sys.stderr is None:
                    sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        except OSError:
            pass
    if sys.stdout is None or sys.stderr is None:
        data.mkdir(parents=True, exist_ok=True)
        log = open(data / "pdftran.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def selftest(data: Path) -> int:
    """Report whether each dependency loads: confirms a packaged build isn't missing anything."""
    import importlib

    out: dict = {}
    for name in ("fastapi", "uvicorn", "pymupdf", "anthropic", "keyring", "webview"):
        try:
            mod = importlib.import_module(name)
            out[name] = getattr(mod, "__version__", "ok")
        except Exception as e:  # noqa: BLE001
            out[name] = f"FAIL: {type(e).__name__}: {e}"
    try:  # a missing credential-store backend means keys silently can't be saved
        import keyring

        backend = type(keyring.get_keyring()).__name__
        out["keyring_backend"] = f"FAIL: {backend}" if "Fail" in backend else backend
    except Exception as e:  # noqa: BLE001
        out["keyring_backend"] = f"FAIL: {type(e).__name__}: {e}"
    if sys.platform == "win32":
        # `import webview` doesn't prove .NET loads: pywebview only loads pythonnet when a window opens.
        # Loading it here is what a desktop launch does first; on a copy marked "downloaded from the
        # Internet" this verifies the .exe.config next to PDFTran.exe (see packaging/PDFTran.exe.config).
        try:
            import clr  # pythonnet: loads Python.Runtime.dll

            clr.AddReference("System.Windows.Forms")
            out["pythonnet_clr"] = "ok"
        except Exception as e:  # noqa: BLE001
            out["pythonnet_clr"] = f"FAIL: {type(e).__name__}: {e}"
    from .server import STATIC

    for f in ("index.html", "app.js", "gedit.js", "i18n.js", "vendor/pdf.min.mjs", "vendor/asciidoctor.min.js", "logo/pdftran.ico"):
        if not (STATIC / f).exists():
            out[f"static/{f}"] = "FAIL: missing"
    out["version"] = (
        f"FAIL: the packaged build can't read its version ({__version__})" if FROZEN and __version__ == "dev" else __version__
    )
    out.update(frozen=FROZEN, data_dir=str(data))
    text = json.dumps(out, ensure_ascii=False, indent=2)
    print(text)
    target = os.environ.get("PDFTRAN_SELFTEST_OUT")  # a windowed exe has no console (e.g. in CI): also write a file
    if target:
        Path(target).write_text(text, encoding="utf-8")
    return 1 if any(str(v).startswith("FAIL") for v in out.values()) else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="pdftran",
        description="PDF → 繁體中文 AsciiDoc 翻譯工具。不加子命令時開啟桌面視窗。",
    )
    ap.add_argument("--data-dir", default=None, help="資料夾（預設為使用者資料夾，或環境變數 PDFTRAN_DATA_DIR）")
    ap.add_argument("-V", "--version", action="version", version=f"{NAME} {__version__}")
    ap.add_argument("--native-titlebar", action="store_true", help="桌面模式使用系統標題列（預設在 Windows 上是無標題列視窗，工具列兼任標題列）")
    ap.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)  # checks a packaged build
    sub = ap.add_subparsers(dest="cmd")

    t = sub.add_parser("translate", help="命令列翻譯整份 PDF")
    t.add_argument("pdf")
    t.add_argument("--model", default=None)

    s = sub.add_parser("serve", help="瀏覽器模式：只啟動後端")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    data = Path(args.data_dir) if args.data_dir else data_dir()
    _setup_streams(data, cli_use=bool(argv))

    if args.selftest:
        return selftest(data)
    if args.cmd is None:
        from .desktop import run_desktop

        return run_desktop(data, native_titlebar=args.native_titlebar)

    migrate_legacy_data(data)
    root = data / "projects"

    if args.cmd == "translate":
        from .translate import ClaudeTranslator

        pdf = Path(args.pdf)
        pid = slugify(pdf.name)
        if (root / pid / "state.json").exists():
            proj = Project.load(root, pid)  # resume
        else:
            proj = Project.create(root, pid, pdf.read_bytes(), pdf.stem)
        total = len(proj.pages)
        translator = ClaudeTranslator(model=args.model)

        def progress(tr):
            def wrapped(req):
                print(f"[{req.page}/{total}] 翻譯中…", flush=True)
                return tr(req)

            return wrapped

        proj.run(progress(translator))
        bad = [p for p in proj.pages if p["status"] == "error"]
        for p in bad:
            print(f"第 {p['n']} 頁失敗：{p['error']}", file=sys.stderr)
        print(f"輸出：{root / pid / (pid + '.adoc')}")
        return 1 if bad else 0

    import uvicorn

    from .server import create_app

    url = f"http://{args.host}:{args.port}/"
    if not args.no_browser:
        import threading

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"PDFTran 介面：{url}\n資料夾：{data}", flush=True)
    uvicorn.run(create_app(data), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

