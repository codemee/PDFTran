"""Desktop app: the FastAPI server in a background thread + a pywebview window.

`pdftran` with no arguments (or `pdftran-app`, or the packaged PDFTran.exe) opens this window.
Needs the optional `desktop` extra when run from source:  uv sync --extra desktop
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

from . import winctl
from .paths import FROZEN, data_dir, migrate_legacy_data
from .server import STATIC, create_app

TITLE = "PDFTran"
APP_ID = "PDFTran.App"  # Windows AppUserModelID: groups the taskbar button and shows our icon, not python.exe's
# Held for the whole run so a second launch can detect the first one (single instance).
INSTANCE_PORT = int(os.environ.get("PDFTRAN_INSTANCE_PORT", "49213"))


def icon_path() -> Path | None:
    # macOS: the icon carries its own squircle (scripts/make_macos_icon.py). In the packaged .app the Dock already uses
    # the bundle's .icns, the same in every state; setting an icon at run time (pywebview's `icon`) replaces it with a
    # differently sized one while the app runs, so the bundle is left alone. From source there is no bundle: use the PNG.
    if sys.platform == "darwin":
        return None if getattr(sys, "frozen", False) else STATIC / "logo" / "pdftran-macos.png"
    return STATIC / "logo" / "pdftran.ico"


def _acquire_single_instance() -> socket.socket | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


# Ports the browser engine behind the window (Edge WebView2 / Chromium) refuses to open (ERR_UNSAFE_PORT): well-known
# services such as NFS (2049), X11 (6000) or IRC (6665-6669). The system may hand out one of them as a "free" port.
UNSAFE_PORTS = frozenset({
    1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79, 87, 95, 101, 102, 103, 104, 109, 110, 111, 113,
    115, 117, 119, 123, 135, 137, 139, 143, 161, 179, 389, 427, 465, 512, 513, 514, 515, 526, 530, 531, 532, 540, 548, 554, 556,
    563, 587, 601, 636, 989, 990, 993, 995, 1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566, 6665, 6666, 6667,
    6668, 6669, 6679, 6697, 10080,
})


def _free_port() -> int:
    """A free local port that the window is allowed to open."""
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in UNSAFE_PORTS:
            return port


def _set_app_user_model_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (OSError, AttributeError):
            pass


def _enable_per_monitor_dpi() -> bool:
    """Declare per-monitor DPI awareness before any window exists.

    pywebview itself only declares system-DPI awareness; with several monitors at different scales Windows
    then rescales the window a second time and window managers (PowerToys...) get size and position wrong.
    """
    if sys.platform != "win32":
        return False
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
            return True
        return ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0  # Windows 8.1
    except (OSError, AttributeError):
        return False


def failure_text(exc: BaseException, folder: str, log: str) -> str:
    return (
        "PDFTran 無法開啟桌面視窗。\n\n"
        f"錯誤：{type(exc).__name__}: {exc}\n\n"
        "最常見的原因：ZIP 是從網路下載的，Windows 把裡面的檔案標記成「來自網際網路」而封鎖了。處理方式：\n"
        "1. 對 ZIP 檔按右鍵 →「內容」→ 勾選「解除封鎖」→ 確定，再重新解壓縮；或\n"
        f'2. 在 PowerShell 執行：Get-ChildItem "{folder}" -Recurse | Unblock-File\n\n'
        "也可以改用瀏覽器模式：PDFTran.exe serve，再用瀏覽器開啟 http://127.0.0.1:8765/\n\n"
        f"詳細記錄：{log}\n\n"
        "PDFTran could not open its desktop window. Most often the downloaded ZIP is blocked by Windows: "
        "right-click the ZIP -> Properties -> Unblock, then extract it again (or run Unblock-File on the folder). "
        "You can also run `PDFTran.exe serve` and use a browser."
    )


def _report_failure(exc: BaseException, data: Path) -> int:
    """A windowed build has no console; explain in a dialog instead of dumping a traceback."""
    import traceback

    traceback.print_exception(exc, file=sys.stderr)  # the full trace goes to the log file
    text = failure_text(exc, str(Path(sys.executable).parent), str(data / "pdftran.log"))
    try:
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10)  # MB_ICONERROR
    except (OSError, AttributeError):
        print(text, file=sys.stderr)
    return 1


MIN_WINDOW_SIZE = (625, 600)
MAC_MENU_ZH = {  # pywebview builds the macOS app menu itself from these strings (CFBundleLocalizations does not translate it)
    "global.ok": "好", "global.cancel": "取消", "global.quit": "結束", "global.saveFile": "儲存檔案",
    "global.quitConfirmation": "確定要結束嗎？",
    "cocoa.menu.about": "關於", "cocoa.menu.services": "服務", "cocoa.menu.view": "顯示方式", "cocoa.menu.edit": "編輯",
    "cocoa.menu.hide": "隱藏", "cocoa.menu.hideOthers": "隱藏其他", "cocoa.menu.showAll": "全部顯示",
    "cocoa.menu.quit": "結束", "cocoa.menu.fullscreen": "進入全螢幕",
    "cocoa.menu.cut": "剪下", "cocoa.menu.copy": "拷貝", "cocoa.menu.paste": "貼上", "cocoa.menu.selectAll": "全選",
}


def _menu_localization(data: Path) -> dict[str, str]:
    """Menu strings for the saved UI language; "auto" follows the system language. Read once at launch, so a language
    change made in the app shows in the menu after the next start."""
    lang = "auto"
    try:
        lang = json.loads((data / "settings.json").read_text(encoding="utf-8")).get("lang", "auto")
    except (OSError, ValueError, AttributeError):
        pass
    if lang == "auto":
        try:
            from AppKit import NSLocale  # macOS only (PyObjC)
            lang = "zh-TW" if str((NSLocale.preferredLanguages() or ["en"])[0]).startswith("zh") else "en"
        except ImportError:
            lang = "en"
    return MAC_MENU_ZH if lang == "zh-TW" else {}


MAC_TOOLBAR_HEIGHT = 52  # macOS transparent title bar: the height of the unified title bar; keep equal to .mac-unified #topbar


class _DesktopApi:
    """The bridge the page calls (window.pywebview.api).

    pywebview scans the public attributes of this object, so internal state always starts with an underscore.
    `custom_chrome`: the window has no system title bar or frame; the page draws the window buttons and handles
    dragging and edge resizing (Windows only; macOS / Linux keep the system title bar).
    """

    def __init__(self, custom_chrome: bool = False, mac_unified: bool = False):
        self._window = None
        # mac_unified: macOS keeps the system traffic lights, but the title bar is transparent and the page extends to
        # the top edge, so the toolbar is the title bar (approach: TubeTran).
        self._mac_unified = mac_unified
        self._custom = custom_chrome
        self._maximized = False
        self._max_rect = None  # the maximize button inside the client area (physical px), reported by the page
        self._max_state = 0  # pointer on the maximize button: 0 none, 1 hover, 2 pressed
        self._max_pushing = False
        self._resize = None
        self._moving = False
        self._unsaved = ""  # the page's "there are unsaved edits" message ("" = none); the closing event uses it
        self._close_confirmed = False  # the page's own close button already asked: don't ask a second time
        self._asking = False

    # ---- window handle / state ----
    def _hwnd(self):
        if sys.platform != "win32":
            return None
        try:
            return int(self._window.native.Handle.ToInt64())
        except Exception:  # noqa: BLE001 - fall back to finding the window by title
            return winctl.find_window(TITLE)

    def _apply_resizable_frame(self):
        """Keep WS_THICKFRAME (without drawing a frame). Window managers (FancyZones...) use it to decide whether a
        window can be resized. On Windows 11 the native frame is kept so Snap Layouts can appear."""
        if not self._custom or self._window is None:
            return
        try:
            hwnd = self._hwnd()
            if hwnd:
                winctl.install_resizable_frame(hwnd, keep_native_frame=winctl.snap_layouts_supported())
        except Exception as e:  # noqa: BLE001 - only costs "resizable by window managers"; never crash
            print(f"cannot set the resizable-window style: {e}", file=sys.stderr)

    def _on_shown(self):
        self._apply_resizable_frame()
        if self._mac_unified:
            self._apply_mac_unified_titlebar()

    def _apply_mac_unified_titlebar(self):
        try:
            from AppKit import NSWindowStyleMaskFullSizeContentView, NSWindowTitleHidden
            from PyObjCTools import AppHelper
        except ImportError as e:
            self._mac_unified = False
            print(f"cannot set up the macOS transparent title bar: {e}", file=sys.stderr)
            return

        def apply():  # NSWindow may only be changed on the main thread; `shown` fires on a background thread
            try:
                from AppKit import NSColor, NSNotificationCenter

                win = self._window.native  # pywebview's native object is the NSWindow itself
                win.setStyleMask_(win.styleMask() | NSWindowStyleMaskFullSizeContentView)
                win.setTitlebarAppearsTransparent_(True)
                win.setTitleVisibility_(NSWindowTitleHidden)
                # pywebview paints the title bar view with windowBackgroundColor (the grey strip): make it clear
                win.contentView().superview().subviews().lastObject().setBackgroundColor_(NSColor.clearColor())
                self._install_mac_toolbar(win)
                nc = NSNotificationCenter.defaultCenter()
                for name in ("NSWindowDidEnterFullScreenNotification", "NSWindowDidExitFullScreenNotification"):
                    nc.addObserverForName_object_queue_usingBlock_(name, win, None, lambda _n: self._sync_mac_fullscreen(win))
            except Exception as e:  # noqa: BLE001 - on failure keep the normal system title bar look
                print(f"cannot set up the macOS transparent title bar: {e}", file=sys.stderr)

        AppHelper.callAfter(apply)

    def _install_mac_toolbar(self, win):
        """An empty NSToolbar (unified style): AppKit itself centres the traffic lights in a bar MAC_TOOLBAR_HEIGHT
        tall. Never move the standardWindowButtons by hand. The real tools are still drawn by the page."""
        from AppKit import NSToolbar

        toolbar = NSToolbar.alloc().initWithIdentifier_("pdftran-titlebar")
        toolbar.setShowsBaselineSeparator_(False)
        win.setToolbar_(toolbar)
        win.setToolbarStyle_(3)  # NSWindowToolbarStyleUnified (taller bar)

    def _sync_mac_fullscreen(self, win):
        """Native full screen: hide the empty NSToolbar (macOS would auto-hide it over the page toolbar) and tell the
        page to drop the room it keeps for the traffic lights."""
        fs = bool(win.styleMask() & (1 << 14))
        toolbar = win.toolbar()
        if toolbar is not None and toolbar.isVisible() == fs:
            toolbar.setVisible_(not fs)
        js = f"document.documentElement.classList.toggle('mac-fs', {'true' if fs else 'false'})"
        threading.Thread(target=lambda: self._window.evaluate_js(js), daemon=True).start()  # not on the UI thread

    def _sync_maximized(self):
        if self._custom:
            hwnd = self._hwnd()
            if hwnd:
                self._maximized = winctl.is_zoomed(hwnd)

    def window_state(self):
        self._sync_maximized()
        state = {"custom": self._custom, "maximized": self._maximized}
        if self._mac_unified:
            state["mac_unified"] = True
        return state

    # ---- the custom window buttons ----
    def window_zoom(self):
        """macOS: double-clicking the toolbar (now the title bar) zooms / restores the window like a system title bar."""
        if not self._mac_unified or self._window is None:
            return
        try:
            from PyObjCTools import AppHelper

            AppHelper.callAfter(lambda: self._window.native.zoom_(None))  # NSWindow: main thread only
        except Exception as e:  # noqa: BLE001
            print(f"cannot zoom the window: {e}", file=sys.stderr)

    def window_minimize(self):
        if self._custom and self._window is not None:
            self._window.minimize()

    def window_toggle_maximize(self):
        """Always the system maximize (button, Win+Up, snapping, Snap Layouts, FancyZones): it keeps the native frame
        right, and restoring returns to the previous size and position."""
        hwnd = self._hwnd() if self._custom else None
        if hwnd:
            if winctl.is_zoomed(hwnd):
                winctl.restore(hwnd)
                self._maximized = False
            else:
                winctl.maximize(hwnd)
                self._maximized = True
        return self.window_state()

    def window_close(self):
        if self._window is not None:
            self._close_confirmed = True  # the page already confirmed (it asks first when there are unsaved edits)
            self._window.destroy()

    # ---- exporting: the page builds the file through the server, then asks here where to save it ----
    def save_file(self, filename, b64data):
        """Show the system "save as" dialog and write the bytes there. Returns the path, or None if cancelled."""
        import base64

        import webview

        name = Path(str(filename)).name or "export"
        ext = Path(name).suffix.lower()
        kinds = {".pdf": "PDF (*.pdf)", ".epub": "ePUB (*.epub)", ".docx": "Word (*.docx)", ".adoc": "AsciiDoc (*.adoc)", ".zip": "Zip 壓縮檔 (*.zip)",
                 ".png": "PNG (*.png)", ".jpg": "JPEG (*.jpg)", ".svg": "SVG (*.svg)"}
        save_type = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
        chosen = self._window.create_file_dialog(
            save_type, directory=str(Path.home() / "Documents"), save_filename=name, file_types=(kinds.get(ext, "所有檔案 (*.*)"),)
        )
        if not chosen:
            return None
        path = Path(chosen if isinstance(chosen, (str, Path)) else chosen[0])
        if ext and path.suffix.lower() != ext:
            path = path.with_name(path.name + ext)
        path.write_bytes(base64.b64decode(b64data))
        return str(path)

    # ---- unsaved edits: closing by Alt+F4 / the taskbar never reaches the page, so the page reports in advance ----
    def set_unsaved(self, message):
        self._unsaved = str(message or "").strip()[:300]
        return True

    def _on_closing(self):
        """pywebview's `closing` event (runs on the UI thread; returning False cancels the close).

        With unsaved edits: cancel this close and ask the page instead; if the user confirms, the page calls
        window_close. evaluate_js can't be called here (it would deadlock on the UI thread), so ask from a thread."""
        if self._close_confirmed or not self._unsaved or sys.platform != "win32" or self._window is None:
            return None
        if not self._asking:
            self._asking = True
            threading.Thread(target=self._ask_close, name="ask-close", daemon=True).start()
        return False

    def _ask_close(self):
        try:
            hwnd = self._hwnd()
            if hwnd and winctl.is_iconic(hwnd):
                self._window.restore()  # closed from the taskbar while minimized: show the window so the user can answer
            shown = self._window.evaluate_js("(window.askLeaveThenClose ? (window.askLeaveThenClose(), true) : false)")
            if shown is not True:
                raise RuntimeError("the page did not respond")
        except Exception:  # noqa: BLE001
            try:
                ok = bool(self._window.create_confirmation_dialog(TITLE, self._unsaved))
            except Exception:  # noqa: BLE001
                ok = True  # never make the program impossible to close
            if ok:
                self.window_close()
        finally:
            self._asking = False

    # ---- moving: the drag itself is pywebview's (.pywebview-drag-region); we only tell the system ----
    def window_move_begin(self):
        """FancyZones shows its zones (Shift-drag) and snaps the window in only if it hears the move-start / move-end events."""
        hwnd = self._hwnd() if self._custom and not self._maximized else None
        if hwnd and not self._moving:
            self._moving = True
            winctl.notify_move_size(hwnd, True)

    def window_move_end(self):
        if self._moving:
            self._moving = False
            hwnd = self._hwnd()
            if hwnd:
                winctl.notify_move_size(hwnd, False)

    # ---- edge resizing: the page calls begin on pointerdown, reports movement (physical px), then end ----
    def resize_begin(self, edge, dpr=1.0):
        self._sync_maximized()
        hwnd = self._hwnd() if self._custom and not self._maximized else None
        if hwnd and edge in winctl.EDGES:
            self._resize = {"hwnd": hwnd, "rect": winctl.get_rect(hwnd), "dpr": max(0.5, min(float(dpr), 8.0)), "seq": 0}

    def resize_to(self, edge, dx, dy, seq):
        rs = self._resize
        if not rs or edge not in winctl.EDGES or int(seq) <= rs["seq"]:  # bridge calls may arrive out of order: drop old ones
            return
        rs["seq"] = int(seq)
        min_w, min_h = (int(v * rs["dpr"]) for v in MIN_WINDOW_SIZE)
        winctl.set_rect(rs["hwnd"], *winctl.resized_rect(rs["rect"], edge, dx, dy, min_w, min_h))

    def resize_end(self):
        self._resize = None

    # ---- Windows 11 Snap Layouts on the maximize button (see docs/en/windows-titlebar.md) ----
    def set_max_button(self, left, top, width, height, dpr):
        """The page reports where its maximize button is (CSS px; width or height 0 = not on screen). Windows 11 needs a
        transparent child window over that spot (WebView2 keeps the mouse away from the top-level window)."""
        if not self._custom or not winctl.snap_layouts_supported() or self._window is None:
            return False
        try:
            left, top, width, height, dpr = (float(v) for v in (left, top, width, height, dpr))
        except (TypeError, ValueError):
            return False
        if not all(map(math.isfinite, (left, top, width, height, dpr))) or not 0.5 <= dpr <= 8 or not 0 <= width <= 400 or not 0 <= height <= 200:
            return False
        if width < 1 or height < 1:
            self._max_rect = None
        else:
            self._max_rect = (round(left * dpr), round(top * dpr), max(1, round(width * dpr)), max(1, round(height * dpr)))
        return self._place_max_overlay()

    def _place_max_overlay(self):
        """The overlay must be created and used on the UI thread, so hop over to it."""
        if self._window is None or sys.platform != "win32" or not winctl.snap_layouts_supported():
            return False
        hwnd = self._hwnd()
        if not hwnd:
            return False
        rect = self._max_rect

        def run():
            try:
                winctl.place_max_button_overlay(hwnd, rect, self._push_max_state)
            except Exception as e:  # noqa: BLE001 - only the flyout is lost; the button itself still works
                print(f"cannot place the maximize-button overlay: {e}", file=sys.stderr)

        try:
            from System import Func, Type

            self._window.native.Invoke(Func[Type](run))
        except Exception as e:  # noqa: BLE001
            print(f"cannot switch to the UI thread: {e}", file=sys.stderr)
            return False
        return True

    def _push_max_state(self, state):
        """The overlay (UI thread) reports hover / pressed. Tell the page from a worker thread (evaluate_js on the UI
        thread deadlocks) and only ever push the latest state, so fast transitions cannot arrive out of order."""
        self._max_state = state
        if self._max_pushing:
            return
        self._max_pushing = True

        def worker():
            sent = None
            try:
                while sent != self._max_state:
                    sent = self._max_state
                    self._window.evaluate_js(f"window.__maxButtonState && window.__maxButtonState({int(sent)})")
            except Exception:  # noqa: BLE001 - the page is gone
                pass
            finally:
                self._max_pushing = False

        threading.Thread(target=worker, name="max-button-state", daemon=True).start()


def run_desktop(data: Path | None = None, native_titlebar: bool = False) -> int:
    try:
        import webview
    except ImportError:
        print("桌面模式需要 pywebview：uv sync --extra desktop（或改用瀏覽器模式：pdftran serve）", file=sys.stderr)
        return 1
    import uvicorn

    data = data or data_dir()
    migrate_legacy_data(data)
    data.mkdir(parents=True, exist_ok=True)

    lock = _acquire_single_instance()
    if lock is None:
        print("PDFTran 已經在執行中。", file=sys.stderr)
        return 1

    _enable_per_monitor_dpi()
    _set_app_user_model_id()

    token = secrets.token_urlsafe(32)  # per launch; other local programs can't use the API without it
    port = _free_port()
    app = create_app(data, token=token)
    # timeout_graceful_shutdown: a safety net; the event streams normally end by themselves (app.state.stopping)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=2)
    )
    thread = threading.Thread(target=server.run, name="backend", daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and thread.is_alive() and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        print(f"伺服器啟動失敗，詳細原因請看記錄檔：{data / 'pdftran.log'}", file=sys.stderr)
        lock.close()
        return 1

    try:
        # No system title bar on Windows: the toolbar doubles as the title bar (docs/en/windows-titlebar.md).
        # macOS: system traffic lights + transparent title bar, the toolbar sits in it. Linux keeps the system title bar
        # (frameless is untested), and so does --native-titlebar.
        custom = sys.platform == "win32" and not native_titlebar
        api = _DesktopApi(custom_chrome=custom, mac_unified=sys.platform == "darwin" and not native_titlebar)
        # text_select=True: by default pywebview makes the whole page unselectable (only fields stay selectable), which
        # would leave the translation unselectable outside the editor (copy, "add to glossary", the context menu).
        # easy_drag=False: the default "drag from anywhere" would swallow text selection and sliders; only
        # .pywebview-drag-region (empty toolbar space) drags, and DIRECT_TARGET_ONLY keeps buttons inside it clickable.
        webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
        api._window = webview.create_window(
            TITLE, f"http://127.0.0.1:{port}/?token={token}", width=1360, height=860, min_size=MIN_WINDOW_SIZE,
            js_api=api, frameless=custom, easy_drag=False, text_select=True, localization=_menu_localization(data),
        )
        api._window.events.shown += api._on_shown
        api._window.events.closing += api._on_closing
        # private_mode=False + storage_path: the web view's cache lives in the data folder, not the install dir.
        # icon: title bar / taskbar icon (without it Windows shows python.exe's icon when run from source).
        webview.start(private_mode=False, storage_path=str(data / "webview"), icon=str(icon_path()) if icon_path() else None)
    except Exception as e:  # noqa: BLE001
        if not FROZEN:
            raise  # from source, show the full traceback
        return _report_failure(e, data)
    finally:
        # The page keeps an event stream (SSE) open and uvicorn waits for open connections before it stops, so the
        # program used to linger for the whole join timeout after the window was closed: end the streams first.
        app.state.stopping = True
        server.should_exit = True
        thread.join(timeout=5)
        lock.close()
    return 0


def main() -> int:
    return run_desktop(native_titlebar='--native-titlebar' in sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
