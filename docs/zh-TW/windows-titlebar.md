# 無標題列視窗與 Windows 11 貼齊版面

**繁體中文** | [English](../en/windows-titlebar.md) | [回到 README](../../README.md)

Windows 版桌面程式把系統標題列拿掉，改由**頂端工具列兼任標題列**；最小化、最大化（還原）、關閉三顆按鈕由網頁自己畫。這份文件記錄版面、拖曳與縮放的做法，以及最麻煩的問題：怎麼讓 Windows 11 的「貼齊版面」（Snap Layouts）選單在自繪的最大化鈕上出現。

做法參考 [FEditor 的說明](https://github.com/codemee/FEditor/blob/main/docs/windows-titlebar.md)（Rust／egui，沒有 WebView），再加上 WebView2 才有的一層（見下方「為什麼要子視窗」），實作則參考同樣用 pywebview 的姊妹專案 TubeTran。

![工具列兼任標題列](../images/titlebar.png)

| 平台 | 標題列 | 邊緣縮放 |
|---|---|---|
| Windows（預設） | 自繪（本文件） | 網頁的 8 個透明把手＋系統的原生邊框 |
| Windows（`--native-titlebar`） | 系統原生 | 系統處理 |
| macOS | 透明標題列，工具列兼任（見 [macOS 說明](macos-titlebar.md)） | 系統處理 |
| Linux | 系統原生 | 系統處理 |

Linux 的無框視窗沒有驗證過，所以不啟用（macOS 不是無框，而是透明標題列）。程式碼：[`desktop.py`](../../src/pdftran/desktop.py)（橋接）、[`winctl.py`](../../src/pdftran/winctl.py)（Win32）、[`static/desktop.js`](../../src/pdftran/static/desktop.js)（網頁端）。

## 版面

- 最左邊是應用程式圖示與名稱，最右邊是最小化、最大化（還原）、關閉三顆鈕。
- 三顆鈕與工具列同高（54 點）、緊貼視窗的上緣與右緣；滑過去的底色填滿整格、沒有圓角（關閉鈕是紅底白字），和 Windows 標題列一樣。為此工具列的上、右內縮都是 0。
- **工具列的空白處與圖示可以拖曳視窗，雙擊切換最大化與還原**；最大化時不能拖曳。
- 視窗標題（工作列、Alt+Tab 看到的）仍是「PDFTran」，只是不畫在視窗裡。

## 拖曳、縮放與最大化

| 動作 | 做法 |
|---|---|
| 拖曳 | pywebview 的 `.pywebview-drag-region`（只有被**直接點到**的元素才算，所以按鈕、下拉選單不受影響）；`easy_drag=False`，否則整個頁面都會變成拖曳區而吃掉選取文字 |
| 通知排版程式 | 拖曳開始（移動超過 4 像素）與結束時，用 `NotifyWinEvent` 廣播 `EVENT_SYSTEM_MOVESIZESTART/END`。FancyZones 靠這兩個事件才會在 Shift 拖曳時顯示區域、放開時吸附。單純點一下不算拖曳 |
| 邊緣縮放 | 視窗四邊四角各一個透明把手（邊 4–5 點、角 12 點）。按下時 `resize_begin`，移動時每個畫面回報一次位移（實體像素），`resize_to` 用 `resized_rect` 算出新範圍；呼叫可能亂序，用序號丟掉過期的。最小寬高依 DPI 放大 |
| 可被排版程式縮放 | 視窗加上 `WS_THICKFRAME`（排版程式靠它判斷能不能縮放，沒有的話只會移動、不改大小），再攔 `WM_NCCALCSIZE` 不讓邊框被畫出來 |
| 最大化 | 一律用系統的最大化（`ShowWindow(SW_MAXIMIZE)`），狀態用 `IsZoomed` 查，所以按鈕、Win+↑、拖到螢幕上緣、貼齊版面都不會彼此不一致 |
| 最大化後 | 縮放把手與拖曳區停用；視窗大小被外部改變時（排版程式、貼齊）重新向後端確認 |

### 關閉時有未儲存的編輯

自繪的關閉鈕可以直接在網頁問；但 Alt+F4、工作列關閉**不會經過網頁**。所以網頁每 0.8 秒把「有沒有未儲存的編輯」回報給後端（`set_unsaved`），後端攔截 pywebview 的 `closing` 事件：有未儲存內容就**取消這次關閉**，改叫網頁問「確定要關閉嗎？」，使用者同意再呼叫 `window_close`。三個細節：

- 事件在 UI 執行緒上，不能直接 `evaluate_js`（會死鎖），所以另開執行緒去問。
- 網頁的確認框是同步的 `confirm()`，所以網頁改成 `setTimeout` 非同步彈出，讓 `evaluate_js` 立刻回傳。
- 網頁問不了（腳本壞了）就退回系統的確認框；連那個都失敗就放行關閉，**不能讓程式關不掉**。視窗最小化時（從工作列關閉）先還原，使用者才看得到。

## Windows 的視窗程序

拿掉系統標題列後有兩個問題：視窗邊緣大部分抓不到，以及最大化鈕上沒有貼齊版面選單。`winctl.install_resizable_frame` 在視窗顯示後（`shown` 事件）用 `SetWindowLongPtrW(GWLP_WNDPROC)` 掛上自己的視窗程序。

### `WM_NCCALCSIZE`：保留原生邊框，只收回標題列

這是讓貼齊版面出現的關鍵之一（Windows 11 才啟用；Windows 10 沒有這個選單，客戶區就是整個視窗）。

1. 先讓系統照常算出原生邊框（`CallWindowProcW`），記下它算出的客戶區。
2. 保留系統算的**左、右、下**，只把客戶區上緣改回視窗最上緣：標題列的位置收回客戶區，交給網頁畫。
3. 最大化時，Windows 會讓視窗往螢幕外多出一圈邊框，客戶區要縮回**工作區**；這裡直接取與工作區的交集，不必猜邊框厚度（依 DPI 而異）。全螢幕（範圍剛好是整個螢幕）不處理。
4. 裝好視窗程序後立刻 `SetWindowPos(SWP_FRAMECHANGED | …)`，強迫系統重算一次邊框。

這些計算是純函式（`client_rect_with_native_frame`、`client_rect_for_zoomed`、`resized_rect`），有單元測試。

## 問題：貼齊版面選單不出現

### 現象

自繪的最大化鈕能點、能最大化、有底色，但滑鼠停上去，Windows 11 的貼齊版面選單始終不出現。

### 根因：兩個條件缺一不可

Windows 11 要同時滿足：

| 條件 | 做法 |
|---|---|
| 1. 視窗保有**原生邊框**（只讓出標題列） | 攔 `WM_NCCALCSIZE`（見上） |
| 2. 滑鼠所在位置的 `WM_NCHITTEST` 回報 `HTMAXBUTTON` | 在最大化鈕上蓋一個透明子視窗，由它回報 |

條件 1 來自 Windows Terminal 的 `NonClientIslandWindow::_OnNcCalcSize`；沒有它，就算回報了 `HTMAXBUTTON` 也不會出現選單。

### 為什麼條件 2 要用子視窗（WebView2 才有的一層）

FEditor 沒有 WebView，攔頂層視窗的 `WM_NCHITTEST` 就夠了。這裡不行：

```
頂層視窗（WinForms，本行程）
└─ WinForms 控制項（本行程）
   └─ Chrome_WidgetWin_0（本行程）
      └─ Chrome_WidgetWin_1 → Chrome_RenderWidgetHostHWND（msedgewebview2.exe，另一個行程）
```

滑鼠在網頁上時，系統問的是最內層的視窗，它在別的行程，**不會問頂層視窗**，所以頂層的 `WM_NCHITTEST` 根本沒被呼叫；回 `HTTRANSPARENT` 也沒用，那只對同一執行緒的視窗有效。

解法：在最大化鈕的位置蓋一個**同行程、同執行緒**的透明子視窗（類別 `PDFTranMaxButton`），放在最上層；滑鼠在那裡時系統問的是它，它回報 `HTMAXBUTTON`。

```
網頁 desktop.js                    後端 desktop.py                    winctl.py
量按鈕位置（CSS 像素）
× devicePixelRatio ─ set_max_button ─▶ 檢查、換成實體像素
                                      切到 UI 執行緒 ───────────▶ 建立／移動覆蓋層（最上層）
                                                                  滑鼠進入 → WM_NCMOUSEMOVE
                                                                  （照常交還系統：貼齊版面靠這個觸發）
底色（.pointer-hover）◀ evaluate_js ◀ 背景執行緒 ◀ 狀態回呼 ◀── 懸停／按下／離開
                                                                  點擊（WM_NCLBUTTONUP）
                                                                  → 送 WM_SYSCOMMAND 最大化／還原
```

- 覆蓋層是 `WS_EX_LAYERED`、alpha = 1（約 0.4%）：幾乎看不到，但仍擋得住滑鼠、也能被命中測試。
- 必須在**擁有父視窗的 UI 執行緒**建立（`window.native.Invoke`），否則沒有人處理它的訊息。
- 按鈕位置改變（縮放、換螢幕、字型載入）時網頁重新回報；全螢幕時後端收起覆蓋層。

### 覆蓋層上的滑鼠訊息

滑鼠在覆蓋層上時，訊息會變成非客戶區訊息，**網頁收不到**，所以由覆蓋層自己處理：

| 訊息 | 處理 |
|---|---|
| `WM_NCHITTEST` | 回傳 `HTMAXBUTTON` |
| `WM_NCMOUSEMOVE` | 進入「懸停」，每 60 毫秒確認游標還在不在；訊息**照常交還系統**，貼齊版面靠它觸發 |
| `WM_NCMOUSELEAVE` | 選單一出現就會送來，但游標其實還在鈕上，所以只有游標真的離開才結束懸停 |
| `WM_NCLBUTTONDOWN` | 進入「按下」，回傳 0（交給系統它會去畫不存在的標題列按鈕） |
| `WM_NCLBUTTONUP` | 按下後放開算一次點擊：送 `WM_SYSCOMMAND`（最大化時是 `SC_RESTORE`，否則 `SC_MAXIMIZE`） |

後端用 `window.__maxButtonState(0|1|2)` 通知網頁懸停／按下的外觀。

## 取捨與已知限制

- 網頁在最大化鈕上看不到滑鼠，所以這顆鈕**沒有 tooltip**；原生視窗的最大化鈕也沒有，所以不特別處理。
- 客戶區在 Windows 11 會保留原生的左、右、下邊框（約 1 像素的細線）。
- 上緣的縮放由網頁的把手負責（客戶區涵蓋了上緣，系統的縮放邊框只剩左、右、下）；把手的上緣只有 4 點，以免蓋住關閉鈕。
- **已知的小問題**：第一次最大化再還原後，視窗寬度會比啟動時少約 14 像素（左右原生邊框各 7）。不影響使用，尚未處理。
- 目前只驗證了 Windows 11。Windows 10 沒有貼齊版面選單，客戶區為整個視窗；其餘行為相同，但沒有實機驗證。

## 驗證

| 項目 | 方式 |
|---|---|
| 單元測試 | `uv run pytest tests/test_winctl.py`：縮放計算、客戶區計算、橋接（以假視窗）、關閉詢問、不改動共用的 `ctypes.windll.user32` 簽章 |
| 實際視窗 | `scripts/chrome_check.py`：用 WebView2 的除錯介面檢查頁面，並用 Win32 查視窗，**不使用螢幕擷取** |
| 看選單 | 把游標停在最大化鈕上約一秒，肉眼確認選單出現（`PrintWindow` 拍不到 DWM 疊上來的選單） |

啟動方式：`WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9224` 再執行 `uv run --extra desktop pdftran`，另開終端機跑 `uv run --with playwright python scripts/chrome_check.py`。

`chrome_check.py` 的實測結果（Windows 11）：

| 檢查 | 結果 |
|---|---|
| 視窗樣式 | 沒有標題列（無 `WS_CAPTION`），有 `WS_THICKFRAME` |
| 客戶區 | 頂端與視窗頂端相同（沒有標題列空間） |
| 按鈕位置 | 關閉鈕緊貼右上角，與工具列同高（扣掉 1 像素下框線） |
| 最大化鈕上的視窗 | 類別 `PDFTranMaxButton`，`WM_NCHITTEST` 回傳 `9`（`HTMAXBUTTON`） |
| 最大化／還原 | `IsZoomed` 正確切換；最大化時縮放把手與拖曳區停用 |
| 邊緣縮放 | 向東拉 +120 px 後寬度 +120 px；向西縮 +120 px 後寬度 −120 px |

## 參考

- [FEditor：`docs/windows-titlebar.md`](https://github.com/codemee/FEditor/blob/main/docs/windows-titlebar.md)
- [TubeTran：`docs/zh-TW/windows-snap-layouts.md`](https://github.com/codemee/tubetran/blob/main/docs/zh-TW/windows-snap-layouts.md)
- [Windows Terminal：`NonClientIslandWindow.cpp`](https://github.com/microsoft/terminal/blob/main/src/cascadia/WindowsTerminal/NonClientIslandWindow.cpp)（`_OnNcCalcSize`）
- [Microsoft Learn：Support snap layouts for desktop apps on Windows 11](https://learn.microsoft.com/en-us/windows/apps/desktop/modernize/ui/apply-snap-layout-menu)
