# macOS：工具列兼任標題列

**繁體中文** | [English](../en/macos-titlebar.md) | [回到 README](../../README.md)

macOS 版桌面程式保留系統的紅黃綠按鈕，但把標題列變成透明，讓網頁一路延伸到視窗最上緣，**頂端工具列就是標題列**。跟 Windows 不同（見 [Windows 版說明](windows-titlebar.md)），這裡不需要自己畫視窗按鈕，也不用處理邊緣縮放，全部交給系統；只要處理「標題列被網頁蓋住之後，原本由系統提供的行為」。

做法參考姊妹專案 TubeTran。程式碼：[`desktop.py`](../../src/pdftran/desktop.py)（`_apply_mac_unified_titlebar` 等）、[`static/desktop.js`](../../src/pdftran/static/desktop.js)、[`static/style.css`](../../src/pdftran/static/style.css)（`.mac-unified`）。

| 平台 | 標題列 |
|---|---|
| macOS（預設） | 透明標題列，工具列兼任（本文件） |
| macOS（`--native-titlebar`） | 系統原生 |

## 做法

視窗**不是無框視窗**（`frameless=False`），仍是正常的 NSWindow，只在視窗顯示後（`shown` 事件）改它的外觀。pywebview 的 `window.native` 本身就是 NSWindow。

1. 樣式加上 `NSWindowStyleMaskFullSizeContentView`：網頁內容延伸到標題列底下。
2. `setTitlebarAppearsTransparent_(True)`、`setTitleVisibility_(NSWindowTitleHidden)`：標題列透明、不顯示標題文字。
3. pywebview 在非無框模式會把標題列檢視塗成 `windowBackgroundColor`（那條灰色），要把它改回 `clearColor`，才看得到下面的網頁。
4. 裝一個**空的 NSToolbar**，`setToolbarStyle_(3)`（unified，較高的標題列）：由 AppKit 自己把紅黃綠按鈕排在列高中央。**不要手動改 `standardWindowButton` 的位置**，工具列高度也由系統決定（unified 實測 52 pt）。真正的工具仍是網頁畫的。

NSWindow 只能在主執行緒修改，而 `shown` 事件在背景執行緒觸發，所以整段包在 `AppHelper.callAfter`。任何一步失敗都只會印一行訊息，維持原本的系統標題列外觀。

## 網頁端

後端的 `window_state()` 多回報 `mac_unified: true`，`desktop.js` 看到後：

- 在 `<html>` 加上 `mac-unified`。
- 讓工具列、空白處（`.sep`）加上 `pywebview-drag-region`，空白處可以拖曳視窗。`easy_drag=False` 且 `DRAG_REGION_DIRECT_TARGET_ONLY=True`，所以只有**直接點到**空白處才會拖，按鈕與下拉選單不受影響，也不會吃掉選取文字。
- 雙擊空白處呼叫 `window_zoom`（`NSWindow.zoom_`，主執行緒）：標題列被網頁蓋住後，系統的「雙擊標題列縮放」收不到事件，要自己補上。

CSS（`.mac-unified`）：

- `#topbar` 高 52 px（要等於系統 unified 標題列的高度，`MAC_TOOLBAR_HEIGHT`），不換行。
- 左邊留 96 px 給紅黃綠按鈕，與專案清單之間有足夠間距。
- 隱藏左上角的 PDFTran 圖示與名稱（紅黃綠按鈕旁不放）。

## 原生全螢幕

進入全螢幕時，macOS 會把空 NSToolbar 自動收起，反而遮住網頁的工具列；而且全螢幕沒有紅黃綠按鈕，左邊的留白也不需要。所以監聽 `NSWindowDidEnterFullScreenNotification` / `DidExit…`（`_sync_mac_fullscreen`）：

- 全螢幕時 `toolbar.setVisible_(False)`，離開時還原。
- 用 `evaluate_js` 在 `<html>` 切換 `mac-fs`，CSS 在全螢幕時把左邊留白收回 16 px。`evaluate_js` 會等網頁回應，不能卡在主執行緒，所以放在另一條執行緒呼叫。

## 紅黃綠按鈕的大小

按鈕由系統繪製，但**執行檔若以舊 SDK 建置，macOS 26 就會畫出舊式小按鈕**，改 `toolbarStyle` 沒有用。決定因素是實際啟動的執行檔的 SDK，不是 Python 或 Qt 版本：

- uv 的 Python（python-build-standalone）以舊 SDK 建置（`.venv/bin/python` 實測 14.2），所以 `uv run` 從原始碼執行**一定是小按鈕，這是預期的**。
- PyInstaller 會把執行檔的 SDK 改成 Python 的。`packaging/PDFTran.spec` 因此在 `EXE` 之後、`COLLECT` 之前，若 bootloader 的 SDK ≥ 26 就還原它並重新簽章；打包後的 `PDFTran` 實測 SDK 26.2，按鈕是大按鈕。用到 PyInstaller 內部的 `PyInstaller.utils.osx`，升級時要重新檢查；專案已排除 tkinter，才可安全套用。

打包後確認：

```sh
xcrun vtool -show-build packaging/dist/PDFTran.app/Contents/MacOS/PDFTran   # sdk 應 ≥ 26
codesign --verify --deep --strict packaging/dist/PDFTran.app
```

## 「關於」的版本與選單語言

- **版本**：`packaging/PDFTran.spec` 的 `info_plist` 從 `pyproject.toml` 讀取 `CFBundleShortVersionString` / `CFBundleVersion`；不寫的話 PyInstaller 會填預設的 `0.0.0`，「關於」就顯示 `0.0.0`。
- **選單語言**：選單列的「About / Hide / Quit / Edit / View…」是 **pywebview 自己建的**，文字來自 `create_window(localization=...)`，**不會**因為 `CFBundleLocalizations` 而被系統翻譯（0.5.2 就是這樣誤判，選單仍是 About）。`desktop.py` 的 `_menu_localization` 依儲存的介面語言（`settings.json` 的 `lang`；自動時看系統語言）決定要不要套用 `MAC_MENU_ZH`。啟動時讀一次，所以在 App 內改語言要重新啟動後選單才會跟著變。`CFBundleLocalizations` 仍宣告 `en`、`zh-Hant`，給系統提供的字串使用。

## 最小視窗寬度

最小寬度 625 px（`MIN_WINDOW_SIZE`）。放不下的專案按鈕會收進「»」面板，見 README。

## 限制

- 只有 macOS 用 PyObjC（pywebview 在 macOS 本來就依賴它）；沒有 PyObjC 時會退回系統標題列。
- 關閉視窗時有未儲存的編輯，仍走一般的關閉流程（macOS 版沒有像 Windows 那樣攔截 `closing`）。
- 未驗證 macOS 以外的系統；Linux 仍用系統標題列。
