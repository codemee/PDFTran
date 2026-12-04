# The frameless window and Windows 11 Snap Layouts

[繁體中文](../zh-TW/windows-titlebar.md) | **English** | [Back to the README](../../README.en.md)

The Windows desktop app has no system title bar: the **top toolbar doubles as the title bar**, and the minimize / maximize (restore) / close buttons are drawn by the web page. This page records the layout, dragging and resizing, and the hard problem: how the Windows 11 **Snap Layouts** flyout still appears on the custom maximize button.

The approach follows [FEditor's write-up](https://github.com/codemee/FEditor/blob/main/docs/windows-titlebar.en.md) (Rust / egui, no WebView), plus one layer that only WebView2 needs (see "Why a child window"); the code follows the sibling pywebview project TubeTran.

![The toolbar doubles as the title bar](../images/titlebar.png)

| Platform | Title bar | Edge resizing |
|---|---|---|
| Windows (default) | Custom (this page) | 8 transparent page handles + the system's native frame |
| Windows (`--native-titlebar`) | System | System |
| macOS | Transparent, the toolbar doubles as it (see the [macOS notes](macos-titlebar.md)) | System |
| Linux | System | System |

A frameless window on Linux has not been verified, so it is not enabled (macOS is not frameless: it uses a transparent title bar). Code: [`desktop.py`](../../src/pdftran/desktop.py) (the bridge), [`winctl.py`](../../src/pdftran/winctl.py) (Win32), [`static/desktop.js`](../../src/pdftran/static/desktop.js) (the page).

## Layout

- The app icon and name on the left; minimize, maximize (restore) and close on the far right.
- The three buttons are as tall as the toolbar (54 pt) and flush with the window's top and right edges. The hover fill covers the whole cell with no rounding (the close button turns red with a white glyph), like a Windows title bar; so the toolbar's top and right padding is 0.
- **Empty toolbar space and the logo drag the window; a double-click toggles maximize / restore.** A maximized window cannot be dragged.
- The window title (taskbar, Alt+Tab) is still "PDFTran"; it is just not drawn inside the window.

## Dragging, resizing and maximizing

| Action | How |
|---|---|
| Drag | pywebview's `.pywebview-drag-region` (only the element that is **directly** clicked counts, so buttons and the dropdown are unaffected). `easy_drag=False`: otherwise the whole page would drag and swallow text selection |
| Telling window managers | When a drag really starts (moved over 4 px) and when it ends, broadcast `EVENT_SYSTEM_MOVESIZESTART/END` with `NotifyWinEvent`. FancyZones needs them to show its zones on a Shift-drag and to snap on release. A plain click is not a drag |
| Edge resizing | One transparent handle on each edge and corner (4–5 pt edges, 12 pt corners). `resize_begin` on pointer-down, one movement report per frame (physical px), `resize_to` computes the new rect with `resized_rect`; calls can arrive out of order so a sequence number drops stale ones. The minimum size scales with DPI |
| Resizable for window managers | The window gets `WS_THICKFRAME` (managers use it to decide if a window can be resized; without it they only move it), and a `WM_NCCALCSIZE` hook so no frame is drawn |
| Maximize | Always the system maximize (`ShowWindow(SW_MAXIMIZE)`), state read with `IsZoomed`, so the button, Win+Up, dragging to the top edge and Snap Layouts can never disagree |
| While maximized | Resize handles and the drag region are disabled; if the size is changed from outside (managers, snapping) the page re-checks with the backend |

### Closing with unsaved edits

The custom close button can simply ask in the page; but Alt+F4 and closing from the taskbar **never reach the page**. So the page reports "are there unsaved edits" to the backend every 0.8 s (`set_unsaved`), and the backend intercepts pywebview's `closing` event: with unsaved edits it **cancels that close** and has the page ask "close anyway?"; if the user agrees the page calls `window_close`. Three details:

- The event runs on the UI thread, where `evaluate_js` would deadlock, so the question is asked from another thread.
- The page's confirm box is a synchronous `confirm()`, so the page shows it from a `setTimeout`, letting `evaluate_js` return at once.
- If the page can't ask (broken script) it falls back to the system dialog, and if even that fails the close goes through: **the program must never become impossible to close**. When the window is minimized (closed from the taskbar) it is restored first so the user can see the question.

## The Windows window procedure

Without the system title bar two things break: most of the window edge can't be grabbed, and the maximize button has no Snap Layouts flyout. `winctl.install_resizable_frame` hooks the window procedure with `SetWindowLongPtrW(GWLP_WNDPROC)` once the window is shown (the `shown` event).

### `WM_NCCALCSIZE`: keep the native frame, take back only the title bar

One of the keys to the flyout (Windows 11 only; Windows 10 has no flyout and the client area is the whole window).

1. Let the system compute its native frame first (`CallWindowProcW`) and note its client area.
2. Keep the system's **left, right and bottom**; take only the top edge back to the top of the window: the title bar's place belongs to the page.
3. When maximized, Windows lets the window overhang the screen by the frame thickness, so the client area is clamped to the **work area**: the intersection is taken instead of guessing the thickness (DPI dependent). Fullscreen (exactly the monitor) is left alone.
4. Right after hooking, `SetWindowPos(SWP_FRAMECHANGED | …)` forces the system to recompute the frame.

These calculations are pure functions (`client_rect_with_native_frame`, `client_rect_for_zoomed`, `resized_rect`) and are unit-tested.

## The problem: the Snap Layouts flyout doesn't appear

### Symptom

The custom maximize button can be clicked, maximizes and highlights, but resting the pointer on it never shows the Windows 11 flyout.

### Root cause: two conditions, both required

Windows 11 shows the flyout only when:

| Condition | How |
|---|---|
| 1. The window keeps its **native frame** (only the title bar is given up) | Intercept `WM_NCCALCSIZE` (above) |
| 2. `WM_NCHITTEST` at the pointer position reports `HTMAXBUTTON` | Put a transparent child window over the button and let it report it |

Condition 1 comes from Windows Terminal's `NonClientIslandWindow::_OnNcCalcSize`; without it the flyout does not appear even if `HTMAXBUTTON` is reported.

### Why condition 2 needs a child window (the WebView2 layer)

FEditor has no WebView, so intercepting the top-level `WM_NCHITTEST` is enough. Here it is not:

```
Top-level window (WinForms, this process)
└─ WinForms control (this process)
   └─ Chrome_WidgetWin_0 (this process)
      └─ Chrome_WidgetWin_1 → Chrome_RenderWidgetHostHWND (msedgewebview2.exe, another process)
```

With the pointer over the page, the system asks the innermost window, which lives in another process, **never the top-level window**, so the top-level `WM_NCHITTEST` is not called. Returning `HTTRANSPARENT` does not help either: it only works between windows of the same thread.

The fix: put a transparent child window of **the same process and thread** (class `PDFTranMaxButton`) over the maximize button, at the top of the z-order. With the pointer there the system asks it, and it reports `HTMAXBUTTON`.

```
Page desktop.js                     Backend desktop.py              winctl.py
─────────────────                   ─────────────────               ─────────────────
measure the button (CSS px)
× devicePixelRatio ─ set_max_button ─▶ validate, convert to physical px
                                      switch to the UI thread ────▶ create / move the overlay (topmost)
                                                                    pointer enters → WM_NCMOUSEMOVE
                                                                    (passed to the system: triggers the flyout)
grey fill (.pointer-hover) ◀─ evaluate_js ◀─ worker thread ◀─ state callback ◀── hover / press / leave
                                                                    click (WM_NCLBUTTONUP)
                                                                    → send WM_SYSCOMMAND maximize / restore
```

- The overlay is `WS_EX_LAYERED` with alpha = 1 (about 0.4%): practically invisible but still blocks the mouse and is hit-testable.
- It must be created on **the UI thread that owns the parent window** (via `window.native.Invoke`), or nobody processes its messages.
- The page re-reports the button's position when it changes (resize, another monitor, font loading); in fullscreen the backend hides the overlay.

### Mouse messages on the overlay

Over the overlay, mouse messages become non-client messages and **the page never sees them**, so the overlay handles them:

| Message | Handling |
|---|---|
| `WM_NCHITTEST` | Return `HTMAXBUTTON` |
| `WM_NCMOUSEMOVE` | Enter "hover", poll every 60 ms that the cursor is still on the button; the message is **passed to the system as usual**, which is what triggers the flyout |
| `WM_NCMOUSELEAVE` | Arrives as soon as the flyout opens although the cursor is still on the button, so hover ends only when the cursor really left |
| `WM_NCLBUTTONDOWN` | Enter "pressed", return 0 (the system would draw caption buttons that don't exist) |
| `WM_NCLBUTTONUP` | A release while "pressed" counts as a click: send `WM_SYSCOMMAND` (`SC_RESTORE` when maximized, otherwise `SC_MAXIMIZE`) |

The backend tells the page the hover / pressed look through `window.__maxButtonState(0|1|2)`.

## Trade-offs and known limitations

- The page cannot see the pointer over the maximize button, so that button has **no tooltip**. A native window's maximize button has none either, so nothing special is done.
- On Windows 11 the client area keeps the native left, right and bottom border (a thin line of about 1 px).
- The top edge is resized by the page's handles (the client area covers the top edge; the system's resize border exists only on the left, right and bottom). The top handle is only 4 pt tall so it doesn't cover the close button.
- **Known minor issue:** after the first maximize → restore the window is about 14 px narrower than at launch (the native left and right frame, 7 px each). It doesn't hurt usability and is not fixed yet.
- Only Windows 11 was verified. Windows 10 has no flyout and the client area is the whole window; the rest behaves the same but was not tried on a real machine.

## Verifying

| Item | How |
|---|---|
| Unit tests | `uv run pytest tests/test_winctl.py`: resize maths, client-area maths, the bridge (with a fake window), the close question, and that the shared `ctypes.windll.user32` signatures are left alone |
| The real window | `scripts/chrome_check.py`: inspects the page over WebView2's debug port and the window through Win32; **no screen capture** |
| Seeing the flyout | Rest the pointer on the maximize button for about a second and look (`PrintWindow` cannot capture the flyout DWM draws on top) |

To run it: set `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9224`, start `uv run --extra desktop pdftran`, then in another terminal run `uv run --with playwright python scripts/chrome_check.py`.

Results of `chrome_check.py` (Windows 11):

| Check | Result |
|---|---|
| Window style | No title bar (no `WS_CAPTION`), has `WS_THICKFRAME` |
| Client area | Its top equals the window's top (no title-bar space) |
| Button position | Close is flush with the top-right corner, as tall as the toolbar (minus its 1 px bottom border) |
| Window under the maximize button | Class `PDFTranMaxButton`; `WM_NCHITTEST` answers `9` (`HTMAXBUTTON`) |
| Maximize / restore | `IsZoomed` toggles correctly; resize handles and the drag region are disabled while maximized |
| Edge resize | East +120 px widens by 120 px; west +120 px narrows by 120 px |

## References

- [FEditor: `docs/windows-titlebar.en.md`](https://github.com/codemee/FEditor/blob/main/docs/windows-titlebar.en.md)
- [TubeTran: `docs/en/windows-snap-layouts.md`](https://github.com/codemee/tubetran/blob/main/docs/en/windows-snap-layouts.md)
- [Windows Terminal: `NonClientIslandWindow.cpp`](https://github.com/microsoft/terminal/blob/main/src/cascadia/WindowsTerminal/NonClientIslandWindow.cpp) (`_OnNcCalcSize`)
- [Microsoft Learn: Support snap layouts for desktop apps on Windows 11](https://learn.microsoft.com/en-us/windows/apps/desktop/modernize/ui/apply-snap-layout-menu)
