"""Window control for the frameless desktop window (Windows).

The window has no system title bar: the toolbar doubles as the title bar and the page draws the
minimize / maximize / close buttons. That needs three things pywebview does not do for us:

* edge resizing (the page puts transparent handles on the edges; this module turns their movement into a rect)
* a window that window managers (FancyZones...) still treat as resizable: WS_THICKFRAME without drawing a frame
* the Windows 11 Snap Layouts flyout on the maximize button (see docs/en/windows-titlebar.md)

Coordinates are physical pixels. The rect calculations are pure functions so they can be unit-tested anywhere.
Approach follows FEditor's write-up and the sibling project TubeTran.
"""

import ctypes
import sys
from ctypes import wintypes

Rect = tuple[int, int, int, int]  # x, y, w, h
LTRB = tuple[int, int, int, int]  # left, top, right, bottom
EDGES = ("n", "s", "e", "w", "ne", "nw", "se", "sw")
MAX_DELTA = 50_000  # upper bound for the movement the page reports (physical px): rejects absurd values


def resized_rect(rect: Rect, edge: str, dx: int, dy: int, min_w: int, min_h: int) -> Rect:
    """The new rect after dragging `edge` (or corner) of `rect` by (dx, dy).

    Never smaller than the minimum; dragging the left / top edge keeps the right / bottom edge fixed."""
    if edge not in EDGES:
        raise ValueError(f"invalid edge: {edge!r}")
    dx = max(-MAX_DELTA, min(MAX_DELTA, int(dx)))
    dy = max(-MAX_DELTA, min(MAX_DELTA, int(dy)))
    x, y, w, h = rect
    if "e" in edge:
        w = max(min_w, w + dx)
    if "s" in edge:
        h = max(min_h, h + dy)
    if "w" in edge:
        nw = max(min_w, w - dx)
        x, w = x + (w - nw), nw
    if "n" in edge:
        nh = max(min_h, h - dy)
        y, h = y + (h - nh), nh
    return x, y, w, h


def client_rect_for_zoomed(proposed: LTRB, monitor: LTRB, work: LTRB, zoomed: bool) -> LTRB:
    """WM_NCCALCSIZE: which part of the window is the client area (= what the page draws).

    We give the frameless window the WS_THICKFRAME style (so it is resizable) but never draw a frame, so the
    client area is the whole window. The exception is a system-maximized window (Win+Up, snapping, FancyZones...):
    Windows then lets it overhang the screen by the frame thickness (DPI dependent), so the client area is clamped
    to the work area. Taking the intersection avoids guessing the thickness. Fullscreen (exactly the monitor,
    taskbar included) is left alone."""
    if not zoomed or proposed == monitor:
        return proposed
    left, top, right, bottom = proposed
    return max(left, work[0]), max(top, work[1]), min(right, work[2]), min(bottom, work[3])


def client_rect_with_native_frame(proposed: LTRB, default_client: LTRB, monitor: LTRB, work: LTRB, zoomed: bool) -> LTRB:
    """Native-frame variant (needed for Windows 11 Snap Layouts): left / right / bottom come from the system's own
    client area (`default_client`); only the top edge is taken back to the top of the window, so the title bar's
    place belongs to the page. Maximized and fullscreen follow `client_rect_for_zoomed`."""
    if zoomed or proposed == monitor:
        return client_rect_for_zoomed(proposed, monitor, work, zoomed)
    return default_client[0], proposed[1], default_client[2], default_client[3]


def snap_layouts_supported() -> bool:
    """Only Windows 11 (build 22000+) has the Snap Layouts flyout."""
    return sys.platform == "win32" and sys.getwindowsversion().build >= 22000


# ── Win32 (Windows only) ──
_SWP_NOZORDER, _SWP_NOACTIVATE = 0x0004, 0x0010
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_FRAMECHANGED = 0x0001, 0x0002, 0x0020
_MONITOR_DEFAULTTONEAREST = 2


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_user32_dll = None


def _user32():
    """This module's own user32.

    Never use ctypes.windll.user32: it is one object shared by the whole process, and setting argtypes on it changes
    pywebview's own calls (e.g. it passes None for cx/cy of SetWindowPos when moving), which breaks dragging the window
    after a resize or maximize. ctypes.WinDLL(...) creates an independent instance with its own function cache."""
    global _user32_dll
    if sys.platform != "win32":
        raise OSError("Windows only")
    if _user32_dll is not None:
        return _user32_dll
    u = ctypes.WinDLL("user32")
    # explicit types: an HWND is 64-bit on 64-bit Windows; the default int would truncate it
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = wintypes.HANDLE
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
    u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.FindWindowW.restype = wintypes.HWND
    u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    u.SetWindowLongW.restype = ctypes.c_long
    u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.CallWindowProcW.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.CallWindowProcW.restype = ctypes.c_ssize_t
    u.IsZoomed.argtypes = [wintypes.HWND]
    u.IsIconic.argtypes = [wintypes.HWND]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    u.NotifyWinEvent.argtypes = [wintypes.DWORD, wintypes.HWND, ctypes.c_long, ctypes.c_long]
    u.NotifyWinEvent.restype = None
    _user32_dll = u
    return u


def find_window(title: str) -> int | None:
    return _user32().FindWindowW(None, title) or None


def cursor_pos() -> tuple[int, int]:
    p = _POINT()
    if not _user32().GetCursorPos(ctypes.byref(p)):
        raise OSError("GetCursorPos failed")
    return p.x, p.y


def is_iconic(hwnd: int) -> bool:
    return bool(_user32().IsIconic(hwnd))


def get_rect(hwnd: int) -> Rect:
    r = _RECT()
    _user32().GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def set_rect(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    _user32().SetWindowPos(hwnd, None, x, y, w, h, _SWP_NOZORDER | _SWP_NOACTIVATE)


def is_zoomed(hwnd: int) -> bool:
    """Is the window maximized by the system (button, Win+Up, drag to the top edge, Snap Layouts, FancyZones...)."""
    return bool(_user32().IsZoomed(hwnd))


def restore(hwnd: int) -> None:
    _user32().ShowWindow(hwnd, 9)  # SW_RESTORE


def maximize(hwnd: int) -> None:
    _user32().ShowWindow(hwnd, 3)  # SW_MAXIMIZE


def notify_move_size(hwnd: int, start: bool) -> None:
    """Broadcast "the user starts / stops moving this window" (EVENT_SYSTEM_MOVESIZESTART / END).

    Window managers such as FancyZones learn about a drag from these two events (and snap the window in at the end).
    Our window is moved step by step by pywebview's drag region, so the system never emits them: we do."""
    _user32().NotifyWinEvent(0x000A if start else 0x000B, hwnd, -4, 0)  # OBJID_WINDOW = -4, CHILDID_SELF = 0


# ── Make the window resizable: WS_THICKFRAME, but without drawing a frame ──
# Window managers decide "can this window be resized" by WS_THICKFRAME (a.k.a. WS_SIZEBOX); without it they only move
# the window and keep its size. So a frameless window needs the style, plus a WM_NCCALCSIZE hook so no frame is drawn.
_WS_THICKFRAME, _WS_MINIMIZEBOX = 0x00040000, 0x00020000
_GWL_STYLE, _GWLP_WNDPROC = -16, -4
_WM_NCCALCSIZE = 0x0083


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", _RECT * 3), ("lppos", ctypes.c_void_p)]


# WINFUNCTYPE only exists in Windows' ctypes; use CFUNCTYPE elsewhere so the module still imports
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_WNDPROC = _FUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_hooks: dict[int, tuple] = {}  # hwnd -> (callback, original window proc, keep_native_frame); the callback must stay alive


def _monitor_rects(hwnd: int) -> tuple[LTRB, LTRB]:
    u = _user32()
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST), ctypes.byref(info))
    m, w = info.rcMonitor, info.rcWork
    return (m.left, m.top, m.right, m.bottom), (w.left, w.top, w.right, w.bottom)


def has_resizable_frame(hwnd: int) -> bool:
    return bool(_user32().GetWindowLongW(hwnd, _GWL_STYLE) & _WS_THICKFRAME)


def install_resizable_frame(hwnd: int, keep_native_frame: bool = False) -> bool:
    """Add WS_THICKFRAME + the minimize-box style and hook WM_NCCALCSIZE. Safe to call repeatedly.

    keep_native_frame=False: the client area is the whole window; no frame is drawn.
    keep_native_frame=True:  keep the system's left / right / bottom frame and take back only the title bar. Windows 11
                             shows Snap Layouts only for a window that keeps its native frame
                             (docs/en/windows-titlebar.md).
    Returns whether the window now has WS_THICKFRAME."""
    u = _user32()
    fresh = hwnd not in _hooks
    if fresh:
        old = u.GetWindowLongPtrW(hwnd, _GWLP_WNDPROC)

        def proc(h, msg, wparam, lparam):
            try:
                if msg == _WM_NCCALCSIZE and wparam:
                    params = ctypes.cast(lparam, ctypes.POINTER(_NCCALCSIZE_PARAMS)).contents
                    r = params.rgrc[0]
                    proposed = (r.left, r.top, r.right, r.bottom)
                    monitor, work = _monitor_rects(h)
                    zoomed = bool(u.IsZoomed(h))
                    if _hooks[h][2]:
                        default = proposed
                        if not zoomed and proposed != monitor:
                            u.CallWindowProcW(old, h, msg, wparam, lparam)  # let the system compute its native frame first
                            default = (r.left, r.top, r.right, r.bottom)
                        new = client_rect_with_native_frame(proposed, default, monitor, work, zoomed)
                    else:
                        new = client_rect_for_zoomed(proposed, monitor, work, zoomed)
                    r.left, r.top, r.right, r.bottom = new
                    return 0
            except Exception:  # noqa: BLE001 - a window proc must never raise; hand the message back on any error
                pass
            return u.CallWindowProcW(old, h, msg, wparam, lparam)

        callback = _WNDPROC(proc)
        _hooks[hwnd] = (callback, old, keep_native_frame)
        u.SetWindowLongPtrW(hwnd, _GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p).value)
    else:
        _hooks[hwnd] = (*_hooks[hwnd][:2], keep_native_frame)
    style = u.GetWindowLongW(hwnd, _GWL_STYLE)
    if fresh or style & (_WS_THICKFRAME | _WS_MINIMIZEBOX) != (_WS_THICKFRAME | _WS_MINIMIZEBOX):
        u.SetWindowLongW(hwnd, _GWL_STYLE, style | _WS_THICKFRAME | _WS_MINIMIZEBOX)
        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED)
    return has_resizable_frame(hwnd)


# ── Snap Layouts on the maximize button: a transparent child window laid over the button ──
# Windows 11 shows the flyout only where WM_NCHITTEST answers HTMAXBUTTON. But WebView2's content is a child window of
# ANOTHER process (Chrome_WidgetWin_1): over it the system asks that window and never our top-level window, so the
# top-level WM_NCHITTEST is not called. Fix: put a same-process transparent child window over the maximize button; it
# answers HTMAXBUTTON and handles hover, press and click itself.
_WM_NCHITTEST, _WM_NCMOUSEMOVE, _WM_NCMOUSELEAVE = 0x0084, 0x00A0, 0x02A2
_WM_NCLBUTTONDOWN, _WM_NCLBUTTONUP, _WM_MOUSEMOVE = 0x00A1, 0x00A2, 0x0200
_WM_TIMER, _WM_ERASEBKGND, _WM_SYSCOMMAND = 0x0113, 0x0014, 0x0112
_HTMAXBUTTON, _SC_MAXIMIZE, _SC_RESTORE = 9, 0xF030, 0xF120
_WS_CHILD, _WS_CLIPSIBLINGS = 0x40000000, 0x04000000
_WS_EX_LAYERED, _WS_EX_NOACTIVATE = 0x00080000, 0x08000000
_SWP_SHOWWINDOW, _SWP_HIDEWINDOW = 0x0040, 0x0080
_TME_LEAVE, _TME_NONCLIENT = 0x2, 0x10
_HWND_TOP = 0
_HOVER_TIMER, _HOVER_POLL_MS = 1, 60
BTN_IDLE, BTN_HOVER, BTN_PRESSED = 0, 1, 2
OVERLAY_CLASS = "PDFTranMaxButton"


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", _WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class _TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD)]


_overlay_ready = False
_overlays: dict[int, "_MaxButtonOverlay"] = {}          # parent hwnd -> overlay
_overlays_by_hwnd: dict[int, "_MaxButtonOverlay"] = {}  # overlay's own hwnd -> overlay
_overlay_class: tuple | None = None                     # (window proc callback, hInstance): register the class once, keep the callback alive


def _overlay_proc(h, msg, wparam, lparam):
    ov = _overlays_by_hwnd.get(h)
    if ov is None:  # while the window is being created (WM_NCCREATE...) it is not registered yet
        return _user32().DefWindowProcW(h, msg, wparam, lparam)
    return ov.wndproc(h, msg, wparam, lparam)


def _overlay_api():
    """Function signatures for the overlay (on our own WinDLL instance, same reason as _user32)."""
    global _overlay_ready
    u = _user32()
    if not _overlay_ready:
        u.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u.RegisterClassExW.restype = wintypes.ATOM
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
        u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        u.SetTimer.restype = ctypes.c_size_t
        u.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        u.TrackMouseEvent.argtypes = [ctypes.POINTER(_TRACKMOUSEEVENT)]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        _overlay_ready = True
    return u


def _register_overlay_class():
    global _overlay_class
    if _overlay_class is None:
        u = _overlay_api()
        k32 = ctypes.WinDLL("kernel32")
        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HMODULE
        hinst = k32.GetModuleHandleW(None)
        callback = _WNDPROC(_overlay_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize, wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = ctypes.sizeof(wc), callback, hinst, OVERLAY_CLASS
        if not u.RegisterClassExW(ctypes.byref(wc)):
            raise OSError("cannot register the maximize-button overlay window class")
        _overlay_class = (callback, hinst)
    return _overlay_class[1]


class _MaxButtonOverlay:
    """A transparent child window over the custom maximize button. It must be created on the thread that created the
    parent window (the UI thread), or its messages are never processed. `on_state(state)` is called on that thread
    (BTN_IDLE / BTN_HOVER / BTN_PRESSED); it must be quick and must not wait for the page."""

    def __init__(self, parent: int, on_state):
        self.parent, self._on_state, self.state = parent, on_state, BTN_IDLE
        u = _overlay_api()
        hinst = _register_overlay_class()
        self.hwnd = u.CreateWindowExW(_WS_EX_LAYERED | _WS_EX_NOACTIVATE, OVERLAY_CLASS, None, _WS_CHILD | _WS_CLIPSIBLINGS,
                                      0, 0, 1, 1, parent, None, hinst, None)
        if not self.hwnd:
            raise OSError("cannot create the maximize-button overlay")
        _overlays_by_hwnd[self.hwnd] = self
        u.SetLayeredWindowAttributes(self.hwnd, 0, 1, 0x2)  # LWA_ALPHA: nearly invisible, yet it still blocks the mouse and is hit-testable

    def _set_state(self, state: int) -> None:
        previous, self.state = self.state, state
        if state == previous:
            return
        u = _user32()
        if state == BTN_IDLE:
            u.KillTimer(self.hwnd, _HOVER_TIMER)
        elif previous == BTN_IDLE:
            u.SetTimer(self.hwnd, _HOVER_TIMER, _HOVER_POLL_MS, None)  # the leave message is not reliable: also poll the cursor
        try:
            self._on_state(state)
        except Exception:  # noqa: BLE001
            pass

    def _cursor_inside(self) -> bool:
        x, y = cursor_pos()
        r = get_rect(self.hwnd)
        return r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]

    def wndproc(self, h, msg, wparam, lparam):
        u = _user32()
        try:
            if msg == _WM_NCHITTEST:
                return _HTMAXBUTTON
            if msg == _WM_ERASEBKGND:
                return 1
            if msg == _WM_NCMOUSEMOVE:
                if self.state == BTN_IDLE:
                    self._set_state(BTN_HOVER)
                    u.TrackMouseEvent(ctypes.byref(_TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), _TME_LEAVE | _TME_NONCLIENT, h, 0)))
                return u.DefWindowProcW(h, msg, wparam, lparam)  # hand it back to the system: that is what triggers Snap Layouts
            if msg == _WM_MOUSEMOVE:
                self._set_state(BTN_IDLE)
            elif msg == _WM_NCMOUSELEAVE:
                # Sent as soon as the flyout opens although the cursor is still on the button, which must stay
                # highlighted (a native window does too); the timer decides whether the cursor really left.
                if not self._cursor_inside():
                    self._set_state(BTN_IDLE)
            elif msg == _WM_TIMER and wparam == _HOVER_TIMER:
                if not self._cursor_inside():
                    self._set_state(BTN_IDLE)
                return 0
            elif msg == _WM_NCLBUTTONDOWN:
                self._set_state(BTN_PRESSED)
                return 0  # not to the system: it would draw caption buttons that do not exist
            elif msg == _WM_NCLBUTTONUP:
                pressed = self.state == BTN_PRESSED
                self._set_state(BTN_HOVER)
                if pressed:
                    u.PostMessageW(self.parent, _WM_SYSCOMMAND, _SC_RESTORE if u.IsZoomed(self.parent) else _SC_MAXIMIZE, 0)
                return 0
        except Exception:  # noqa: BLE001 - a window proc must never raise
            pass
        return u.DefWindowProcW(h, msg, wparam, lparam)

    def place(self, rect: Rect | None) -> None:
        """rect = the maximize button inside the parent's client area (physical px); None hides the overlay
        (fullscreen, or the button is not on screen)."""
        u = _user32()
        if rect is None:
            u.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_HIDEWINDOW)
            self._set_state(BTN_IDLE)
            return
        x, y, w, h = rect
        u.SetWindowPos(self.hwnd, _HWND_TOP, x, y, w, h, _SWP_NOACTIVATE | _SWP_SHOWWINDOW)  # always on top, over WebView2


def place_max_button_overlay(parent: int, rect: Rect | None, on_state) -> None:
    """Create (the first time) and place the overlay. Must be called on the UI thread."""
    ov = _overlays.get(parent)
    if ov is None:
        if rect is None:
            return
        ov = _overlays[parent] = _MaxButtonOverlay(parent, on_state)
    ov.place(rect)
