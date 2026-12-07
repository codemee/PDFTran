# macOS: the toolbar doubles as the title bar

[繁體中文](../zh-TW/macos-titlebar.md) | **English** | [Back to the README](../../README.en.md)

The macOS desktop app keeps the system traffic lights but makes the title bar transparent, so the page extends to the very top of the window and **the top toolbar is the title bar**. Unlike Windows (see the [Windows notes](windows-titlebar.md)) there are no window buttons to draw and no edge resizing to handle; the system does all of that. What is left is restoring the behaviour the system title bar used to provide now that the page covers it.

The approach follows the sibling project TubeTran. Code: [`desktop.py`](../../src/pdftran/desktop.py) (`_apply_mac_unified_titlebar` and friends), [`static/desktop.js`](../../src/pdftran/static/desktop.js), [`static/style.css`](../../src/pdftran/static/style.css) (`.mac-unified`).

| Platform | Title bar |
|---|---|
| macOS (default) | Transparent, the toolbar doubles as it (this page) |
| macOS (`--native-titlebar`) | System |

## How

The window is **not frameless** (`frameless=False`); it is a normal NSWindow whose look is changed once it is shown (the `shown` event). pywebview's `window.native` is the NSWindow itself.

1. Add `NSWindowStyleMaskFullSizeContentView` to the style mask: the page extends under the title bar.
2. `setTitlebarAppearsTransparent_(True)` and `setTitleVisibility_(NSWindowTitleHidden)`: a transparent bar with no title text.
3. In non-frameless mode pywebview paints the title-bar view with `windowBackgroundColor` (the grey strip); set it back to `clearColor` so the page shows through.
4. Install an **empty NSToolbar** with `setToolbarStyle_(3)` (unified, the taller bar): AppKit itself centres the traffic lights in the bar. **Never move the `standardWindowButton`s by hand**; the bar height is decided by the system too (52 pt measured for unified). The real tools are still drawn by the page.

NSWindow may only be changed on the main thread, but `shown` fires on a background thread, so everything runs inside `AppHelper.callAfter`. If any step fails it prints one line and the normal system title bar stays.

## The page

The backend's `window_state()` also reports `mac_unified: true`; `desktop.js` then:

- adds `mac-unified` to `<html>`;
- adds `pywebview-drag-region` to the toolbar and its empty space (`.sep`), which drags the window. With `easy_drag=False` and `DRAG_REGION_DIRECT_TARGET_ONLY=True` only a click **directly** on the empty space drags, so buttons and dropdowns are unaffected and text selection is not swallowed;
- calls `window_zoom` (`NSWindow.zoom_`, on the main thread) on a double-click of the empty space: the page covers the title bar, so the system's "double-click the title bar to zoom" never sees the event and has to be supplied.

CSS (`.mac-unified`):

- `#topbar` is 52 px tall (it must equal the system unified title-bar height, `MAC_TOOLBAR_HEIGHT`) and does not wrap.
- 96 px of left padding for the traffic lights, which leaves a comfortable gap before the project list.
- The app icon and name at the top left are hidden (no logo next to the traffic lights).

## Native full screen

Entering full screen makes macOS auto-hide the empty NSToolbar, which ends up covering the page toolbar; and full screen has no traffic lights, so the left padding is not needed either. So `NSWindowDidEnterFullScreenNotification` / `DidExit…` are observed (`_sync_mac_fullscreen`):

- hide the toolbar (`setVisible_(False)`) in full screen, restore it on exit;
- toggle `mac-fs` on `<html>` with `evaluate_js`; CSS pulls the left padding back to 16 px. `evaluate_js` waits for the page, so it is called from another thread, never the UI thread.

## Traffic-light size

The system draws the buttons, but **if the executable was built against an old SDK, macOS 26 draws the old small buttons**; changing `toolbarStyle` does not help. What decides it is the SDK of the executable that actually launches, not the Python or Qt version:

- uv's Python (python-build-standalone) is built against an old SDK (`.venv/bin/python` measures 14.2), so `uv run` from source **always shows the small buttons; that is expected**.
- PyInstaller rewrites the executable's SDK to Python's. So `packaging/PDFTran.spec`, after `EXE` and before `COLLECT`, restores the bootloader's SDK and re-signs when it is >= 26; the packaged `PDFTran` measures SDK 26.2 and shows the large buttons. It uses PyInstaller's internal `PyInstaller.utils.osx`, so re-check it when upgrading PyInstaller; the project excludes tkinter, which is what makes this safe.

Check after packaging:

```sh
xcrun vtool -show-build packaging/dist/PDFTran.app/Contents/MacOS/PDFTran   # sdk should be >= 26
codesign --verify --deep --strict packaging/dist/PDFTran.app
```

## The version in "About" and the menu language

- **Version**: `info_plist` in `packaging/PDFTran.spec` reads `CFBundleShortVersionString` / `CFBundleVersion` from `pyproject.toml`; left out, PyInstaller writes its default `0.0.0` and "About" shows `0.0.0`.
- **Menu language**: the menu bar items (About / Hide / Quit / Edit / View...) are **built by pywebview itself** from `create_window(localization=...)`; `CFBundleLocalizations` does **not** make the system translate them (0.5.2 assumed it would, and the menu stayed English). `_menu_localization` in `desktop.py` applies `MAC_MENU_ZH` according to the saved UI language (`lang` in `settings.json`; the system language when it is "auto"). It is read once at launch, so a language change made in the app shows in the menu after the next start. `CFBundleLocalizations` still declares `en` and `zh-Hant` for system-supplied strings.

## Minimum window width

625 px (`MIN_WINDOW_SIZE`). Project buttons that do not fit move into the "»" panel, see the README.

## Limitations

- Needs PyObjC (pywebview already depends on it on macOS); without it the system title bar is kept.
- Closing the window with unsaved edits takes the normal close path (the macOS build does not intercept `closing` the way the Windows build does).
- Nothing other than macOS is verified; Linux still uses the system title bar.
