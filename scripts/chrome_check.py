"""Check the frameless desktop window of a RUNNING PDFTran started with
WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9224 (Windows only). No screen capture is used:
the page is inspected over the WebView2 debug port and the window through Win32 calls.

Usage: uv run --with playwright python scripts/chrome_check.py [debug_port]
"""
import ctypes
import sys
import time
from ctypes import wintypes

from playwright.sync_api import sync_playwright

port = sys.argv[1] if len(sys.argv) > 1 else "9224"
u = ctypes.WinDLL("user32")
u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
u.FindWindowW.restype = wintypes.HWND
u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
u.GetWindowLongW.restype = ctypes.c_long
u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
u.WindowFromPoint.argtypes = [wintypes.POINT]
u.WindowFromPoint.restype = wintypes.HWND
u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u.SendMessageW.restype = ctypes.c_ssize_t
u.IsZoomed.argtypes = [wintypes.HWND]

hwnd = u.FindWindowW(None, "PDFTran")
assert hwnd, "PDFTran window not found"
WS_CAPTION, WS_THICKFRAME = 0x00C00000, 0x00040000
style = u.GetWindowLongW(hwnd, -16)
print("window style: has caption (title bar) =", bool(style & WS_CAPTION), "| thick frame (resizable) =", bool(style & WS_THICKFRAME))


def win_rect():
    r = wintypes.RECT(); u.GetWindowRect(hwnd, ctypes.byref(r)); return r


def cls_at(x, y):
    h = u.WindowFromPoint(wintypes.POINT(x, y)); buf = ctypes.create_unicode_buffer(256); u.GetClassNameW(h, buf, 256); return h, buf.value


with sync_playwright() as p:
    b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    pg = b.contexts[0].pages[0]
    pg.wait_for_selector("#topbar")
    time.sleep(1.5)
    info = pg.evaluate("""() => {
      const r = (s) => { const e = document.querySelector(s).getBoundingClientRect(); return [Math.round(e.left), Math.round(e.top), Math.round(e.width), Math.round(e.height)]; };
      return { chrome: document.documentElement.classList.contains('custom-chrome'),
               ctrls: getComputedStyle(document.getElementById('win-ctrls')).display,
               winW: window.innerWidth, dpr: devicePixelRatio, topbar: r('#topbar'), min: r('#win-min'), max: r('#win-max'), close: r('#win-close'),
               dragClasses: [...document.querySelectorAll('.pywebview-drag-region')].map(e => e.id || e.className.split(' ')[0]),
               handles: document.querySelectorAll('#resize-handles i').length, handlesHidden: document.getElementById('resize-handles').hidden };
    }""")
    print("page:", info)
    assert info["chrome"] and info["ctrls"] != "none", "custom chrome not active"
    assert info["close"][1] == 0 and info["close"][0] + info["close"][2] == info["winW"], "close button is not flush with the top-right corner"
    assert 0 <= info["topbar"][3] - info["close"][3] <= 1, "window buttons must be as tall as the toolbar (minus its 1px bottom border)"

    # Win32: client area covers the top of the window (title bar space was taken back)
    wr = win_rect(); cr = wintypes.RECT(); u.GetClientRect(hwnd, ctypes.byref(cr))
    org = wintypes.POINT(0, 0); u.ClientToScreen(hwnd, ctypes.byref(org))
    print(f"window top={wr.top}, client top={org.y} (difference {org.y - wr.top}px: 0 = no title bar)")

    # Snap Layouts overlay: what window is under the maximize button, and what does it answer to a hit test?
    k = info["dpr"]; mx, my, mw, mh = info["max"]
    px, py = org.x + round((mx + mw / 2) * k), org.y + round((my + mh / 2) * k)
    h, cls = cls_at(px, py)
    ans = u.SendMessageW(h, 0x0084, 0, ((py & 0xFFFF) << 16) | (px & 0xFFFF))  # WM_NCHITTEST
    print(f"under the maximize button: class={cls!r} | WM_NCHITTEST answer={ans} (9 = HTMAXBUTTON)")

    # Buttons really work (clicks are dispatched into the page)
    before = win_rect(); w0 = before.right - before.left
    pg.click("#win-max"); time.sleep(1.0)
    zoomed = bool(u.IsZoomed(hwnd)); maxed_cls = pg.evaluate("document.documentElement.classList.contains('maxed')")
    print("after clicking maximize: IsZoomed =", zoomed, "| html.maxed =", maxed_cls, "| handles hidden =", pg.evaluate("document.getElementById('resize-handles').hidden"),
          "| drag regions =", pg.evaluate("document.querySelectorAll('.pywebview-drag-region').length"))
    pg.click("#win-max"); time.sleep(1.0)
    print("after clicking restore:  IsZoomed =", bool(u.IsZoomed(hwnd)), "| html.maxed =", pg.evaluate("document.documentElement.classList.contains('maxed')"),
          "| width back to", win_rect().right - win_rect().left, "(was", w0, ")")

    # Edge resize through the same bridge the handles use
    pg.evaluate("pywebview.api.resize_begin('e', 1)"); pg.evaluate("pywebview.api.resize_to('e', 120, 0, 1)"); pg.evaluate("pywebview.api.resize_end()"); time.sleep(0.6)
    w1 = win_rect().right - win_rect().left
    print("resize east +120px:", w0, "->", w1)
    pg.evaluate("pywebview.api.resize_begin('w', 1)"); pg.evaluate("pywebview.api.resize_to('w', 120, 0, 1)"); pg.evaluate("pywebview.api.resize_end()"); time.sleep(0.6)
    print("resize west +120px (shrink):", w1, "->", win_rect().right - win_rect().left)
    pg.screenshot(path=r"docs/images/titlebar.png", clip={"x": 0, "y": 0, "width": info["winW"], "height": 120})
    b.close()
print("OK")
