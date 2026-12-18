# PDFTran 設計說明

**繁體中文** | [English](../en/design.md) | [回到 README](../../README.md)

## 資料流

```
PDF ──extract──▶ 每頁段落 ──plan_pages──▶ 每頁 { own, carry_in, carry_origin }
                                              │
              前一頁原文/譯文 + 相關術語 ──────┤
                                              ▼
                              Claude（強制 tool call：submit_translation）
                                              ▼
                      state.json ──assemble──▶ <name>.adoc
                                              ▼
              FastAPI（REST + SSE）──▶ 瀏覽器：PDF.js ｜ Asciidoctor.js
```

## 模組

| 模組 | 職責 |
|---|---|
| `extract.py` | PyMuPDF 取出區塊；字級 ≥ 內文中位數 × 1.15 視為標題；移除重複的頁眉頁尾與單獨頁碼；合併連字號斷行 |
| `carry.py` | 判斷頁尾段落是否未結束 |
| `pipeline.py` | `plan_pages` 預先決定每頁內容與承接關係；`Project` 管理狀態、循序翻譯、續跑 |
| `translate.py` | prompt、tool schema、`ClaudeTranslator`；`DemoTranslator` 供免 API 試用 |
| `glossary.py` | 術語合併、鎖定、篩選相關術語、計算受影響頁 |
| `adoc.py` | 組裝 `.adoc`、解析頁碼標記 |
| `export.py` | 匯出：把前端送來的章節 XHTML 排成 PDF（PyMuPDF `Story`，內建 CJK 後備字型，標題→書籤，再用 `subset_fonts` 縮小字型）或 EPUB 3（zip：nav＋ncx，每章一檔） |
| `docx_export.py` | Word 匯出：把同一份章節 XHTML 依旗標寫作範本的樣式名稱與文字標記寫成 `.docx`（python-docx；範本由使用者上傳，缺的樣式以簡易外觀補上）。詳見 [Word 匯出說明](word-export.md) |
| `archive.py` | 專案封存：`pack` 把專案資料夾（`source.pdf`、`state.json`、`glossary.json`、`.adoc`）打成 zip；`unpack` 驗證後建立**新**專案（`state.json` 欄位與型別、PDF 頁數須等於記錄頁數、`running` 頁回到 `pending`、名稱重複加 `-2`、失敗不留殘檔）；`delete` 只刪 `projects/` 底下確實是專案的資料夾 |
| `server.py` / `cli.py` | Web API 與命令列 |
| `static/` | 前端（無 build 步驟；PDF.js 6.x、Asciidoctor.js 2.2.8 放在 `vendor/`；PDF.js 的解碼器 `vendor/pdfjs-wasm/`〔取自 pdfjs-dist 6.5.438 的 `wasm/`，含授權檔〕由 `getDocument({wasmUrl})` 指定，缺了它 JPEG 2000（`JPXDecode`）、JBIG2 的圖在原文側畫不出來，升級 PDF.js 時要一起換） |

## 送給模型的內容

每一頁的請求（`translate.py` 的 `build_user_message` / `user_content`）：

| 內容 | 說明 |
|---|---|
| `<page_source>` | 本頁抽出的文字（已去頁眉頁尾；標題前標 `[H]`） |
| `<carry_source>` | 上一頁帶來的未完段落 |
| `<previous_source>` / `<previous_translation>` | 前一頁原文與譯文 |
| `<next_source>` / `<next_translation>` | **只在重新翻譯「已有譯文的頁面」時附上**，且下一頁開頭不是承接段落才附：下一頁原文與（若已翻譯）譯文。模型可回傳 `previous_last_paragraph` / `next_first_paragraph`（`null`＝不動、`""`＝刪除、文字＝取代），讓跨頁的段落在兩側一併處理，不會重複出現。只會動一般段落，圖片、程式碼區塊、標題不會被改；已這樣處理過的下一頁不會被標成需重翻 |
| `<glossary>` | 本頁相關的術語 |
| **頁面圖片**（選用，預設關閉） | `render_page_image`：長邊 1400 px 的 JPEG（約 2,000 輸入 token），放在訊息的第一個內容區塊；系統提示詞此時多一條規則（`IMAGE_RULE`）：圖片只用來判斷版面，內容以 `<page_source>` 為準，不翻譯只在圖片裡的字 |

- 介面是「原文 PDF」列翻譯工具旁的切換鈕 `#btn-images`（`aria-pressed` 表示開關，點一下立即 `PUT /api/settings` 儲存，失敗就還原）。
- 設定存於 `settings.json` 的 `page_images`（只有真正的 `true` 才算開啟）。每次 `POST .../translate` 讀一次，傳給 `Project.run(page_images=…)`。
- 只附**本頁**的圖，不附前一頁（前一頁的文字已在上下文裡）。
- 圖片轉不出來時（例如檔案損毀）只印警告，仍以文字翻譯，不讓整頁失敗。
- 沒有文字層的掃描檔**尚未支援**：即使開了圖片，沒有文字的頁面仍沒有東西可翻。

## 跨頁段落

`plan_pages` 在翻譯前就決定好，結果可重現：

| 情況 | 處理 |
|---|---|
| 頁尾段落未結束（無句末標點、以 `-` `,` `—` 結尾，或下頁首段以小寫開頭）且非標題 | 從該頁移除，成為下一頁的 `carry_in`，`carry_origin` = 該頁 |
| 未結束的段落後面還有圖、圖說或腳註 | `carry.find_tail` 往上跳過頁尾的「浮動區塊」（`is_float`：圖片、圖說、字級 ≤ 內文 90% 的腳註），取**最後一段正文**判斷；成立就從該頁 `own` 中取出（不一定是最後一個），圖與圖說留在該頁。下一頁用 `first_text`（略過開頭的圖、圖說、小字級的頁眉）作為「下頁首段」。內文字級由 `body_size` 以字數加權取中位數 |
| 最後一頁 | 不拆尾段 |
| 整頁都是同一段的延續 | 該頁 `carry_in` 清空，承接文字繼續往後傳，保持原始起始頁 |

承接段的譯文放在起始頁區塊的**最後**（`// @span`），所以段落前面若有圖，閱讀順序會變成「圖、圖說、完整段落」。

舊專案：`state.json` 的 `plan_version` 小於 `PLAN_VERSION`（2）表示用舊規劃（只看最後一段）建立。按「全部重譯」時 `Project.replan` 先依 PDF 重新規劃（`own`、`images`、`carry_in`、`carry_origin`；清除 `carry_translation`，術語表保留），因為每一頁都會重譯，舊譯文本來就要被取代；只補翻缺的頁面時不動規劃。

開啟 PDF 的進度與取消：`PUT /api/projects` 只做 `Project.begin`（寫入 PDF、用 PyMuPDF 數頁數、建立空白頁面骨架、`preparing = {pct, pages}`）就回傳摘要，前端立刻開啟專案，pdf.js 直接讀 `source.pdf`，所以原文馬上可看。讀文字與圖片的 `Project.prepare` 在背景執行緒啟動，並用 `isolated=True` 把實際的讀取放到**子行程**（`multiprocessing` spawn，進度與結果走 pipe，取消直接 `terminate`；封裝版靠 `cli.main` 開頭的 `freeze_support()`），因為 PyMuPDF 讀取時一直握著 GIL，同一個行程裡 1220 頁的書會讓網頁伺服器卡住（載入 PDF 要數秒、請求延遲近 1 秒），改成子行程後請求回到數十毫秒。讀取中 `/adoc` 回傳 `adoc.assemble(state)`（此時還沒有檔案）。子行程裡：`extract_pages` 與 `_extract_images` 每頁呼叫 `checkpoint(fraction)`（文字、圖片資訊、圖片三段各佔 1/3），`prepare` 的 `step` 檢查 `cancel` 事件並每 1% 更新 `preparing.pct`、`version += 1`，SSE 就把進度推給前端的進度卡片（`#preparing`）。讀取中 `save()` 不寫檔，`state.json` 在完成時才寫，所以沒讀完的專案不會出現在清單；啟動時 `create_app` 會刪掉只有 `source.pdf` 沒有 `state.json` 的資料夾。取消：`POST /api/projects/{id}/prepare/cancel` 設定事件，`extract.Cancelled` 讓背景緒刪除資料夾並從登錄表移除；讀取失敗則設 `prepare_error`，前端顯示後刪除專案。讀取中翻譯、編輯、標圖、術語表、匯出專案一律回 409。`Project.create` 保留為 `begin` + `prepare` 的同步版本（命令列、測試）。

標題層級：模型有時把章名寫成單一個 `=`（AsciiDoc 的文件標題，預覽不顯示）。`adoc.fix_title_levels` 把程式碼／直通區塊以外、獨立一行的 `= 標題` 改成 `== 標題`，翻譯存檔時、讀取 `page_block` 時、舊專案載入時（會順便重寫 `.adoc`）都會套用；提示詞也要求標題從 `==` 開始。

公式中的 `]`：AsciiDoc 的 `latexmath:[ … ]` 在第一個沒有反斜線的 `]` 就結束，所以 `latexmath:[\mathbf{R}^{[0,1]}]` 會在 `[0,1` 被截斷、公式不成對而顯示成紅字。提示詞要求寫成 `\]`，但模型偶爾漏寫。`adoc.fix_math_brackets`（與標題修正合稱 `adoc.tidy`）逐行掃描行內公式：配對內層 `[` 的 `]`、位於大括號內的 `]`、接在 `\right` 之後的 `]` 補上反斜線，其餘第一個 `]` 視為公式結尾；已跳脫的不動（可重複執行）、程式碼／直通區塊不處理、找不到結尾就原樣保留。套用時機與標題修正相同：整頁或單頁翻譯存檔（含承接段落、鄰頁邊界段落）、手動編輯存檔、舊專案載入（會順便重寫 `.adoc`）。

模型回傳 `carry_translation`（承接段＋本頁首段合併翻成一段）與 `page_translation`（其餘部分），程式不需猜測段落邊界。誤判成本低：完整段落被併到下頁翻譯並不會出錯。

## 頁碼標記規格

AsciiDoc 註解行，任何渲染器都不會顯示：

| 標記 | 意義 |
|---|---|
| `// @page N` | 第 N 頁譯文區塊的開頭（前端依此切段） |
| `// @span N-M` | 位於 N 頁區塊內的段落，實際從 N 頁延續到 M 頁（**不**開新區塊） |

承接段譯文歸屬起始頁，因此第 N 頁區塊要等第 N+1 頁翻完才完整。

## 桌面 App（`desktop.py`）

| 項目 | 做法 |
|---|---|
| 結構 | 背景執行緒跑 uvicorn（`127.0.0.1`、隨機空閒連接埠）＋ pywebview 視窗載入該網址；關閉視窗即停止伺服器 |
| 本機 API 保護 | 每次啟動產生隨機 token；視窗開啟 `/?token=…`，伺服器設定 `HttpOnly; SameSite=Strict` cookie 並導回 `/`；沒有 cookie 的請求一律 401（網頁模式不啟用） |
| 單一實例 | 綁定固定本機連接埠 `49213`（可用 `PDFTRAN_INSTANCE_PORT` 改）；綁定失敗代表已有實例 |
| WebView 儲存 | `storage_path` 指到 `<資料夾>/webview`，不寫入安裝目錄 |
| 視窗圖示 | `webview.start(icon=…)` 指定 `static/logo/pdftran.ico`（macOS 圖示是自帶圓角方形底板的 logo，由 `scripts/make_macos_icon.py` 產生；打包後的 `.app` 不傳 `icon`，Dock 一律使用 bundle 的 `.icns`，執行與否大小都固定）；另設 `SetCurrentProcessExplicitAppUserModelID`，工作列才顯示自己的圖示而非 python.exe 的 |
| DPI | 建立視窗前宣告每螢幕 DPI 感知（PerMonitorV2），多螢幕不同縮放時大小與位置才正確 |
| 無主控台 | 視窗版 exe 的 `sys.stdout` 為 None：有參數時附著到父終端機，否則寫入 `<資料夾>/pdftran.log`；視窗開不起來時以對話框說明（含解除封鎖的做法） |
| 相依 | pywebview 為選用相依（`--extra desktop`），命令列／網頁版不需要 |

## 手動編輯頁面

| 項目 | 說明 |
|---|---|
| 編輯單位 | 一頁一個區塊：`page_block(n)` ＝ 本頁譯文 ＋ 從本頁延續到後頁的承接段（以 `// @span n-m` 分隔） |
| 儲存 | `parse_block` 反向解析：`@span` 之前為 `translation`，各 `@span` 之後寫回對應後頁的 `carry_translation`；多餘的 `// @page` 行會被移除；起點不是本頁的 `@span` 視為一般文字 |
| 刪除標記 | 該承接段的 `carry_translation` 設為空（內容若留在文字中則併入本頁譯文） |
| 標記 | `page.edited`（本頁）與 `page.carry_edited`（承接段被改）；摘要的 `edited` 為兩者之一。機器重譯會清除旗標 |
| 狀態 | `pending`/`error` 的頁面被手寫後視為 `done`；不會把下一頁標為 `stale` |
| 限制 | 翻譯進行中回 409 |
| 前端 | 卡片狀態：檢視／圖形編輯（預設）／原始碼（textarea）；SSE 重載不覆蓋編輯中的卡片；有未儲存內容時離開頁面會提示 |

### 圖形編輯器（`static/gedit.js`）

沒有成熟且無損的 AsciiDoc WYSIWYG 方案；「轉 HTML 編輯再轉回」會悄悄弄壞表格、提示框、屬性等語法。因此採**區塊式**設計：

| 項目 | 說明 |
|---|---|
| 解析 | `parseBlocks`：標題、段落、清單可編輯；程式碼（`----`／`....`）、表格、提示框、屬性行、區塊巨集、描述清單、含強制換行的段落等一律視為 `raw`/`code`，**原樣保留**；`// @span` 為不可編輯的分隔 |
| 無損 | 每個區塊保存原始行；只有被修改（`dirty`）的區塊才重新產生，其餘原樣輸出。`scripts/gedit_check.py` 以真實專案驗證 `parse → serialize` 與原文逐行相同 |
| 行內語法 | AsciiDoc ↔ HTML 只支援粗體／斜體／行內程式碼／連結，其餘字元視為純文字，因此不會被改寫 |
| 約束／非約束標記 | 標記緊鄰文字字元（含中日韓）時改用 `**`、`__`、双反引號（非約束形式），否則 Asciidoctor 不會渲染 |
| 輸入 | contenteditable；貼上一律轉純文字；Enter 分段／新增清單項目；工具列使用 `execCommand`（Chromium／WebView2 支援） |
| 檢查 | `uv run --with playwright python scripts/gedit_check.py <伺服器網址>`（只讀取，不儲存）；不在 `pytest` 內，因為需要瀏覽器 |

## 資料夾（桌面 App 友善）

| 路徑（相對於使用者資料夾） | 內容 |
|---|---|
| `projects/<id>/` | 每個 PDF 一個專案：`source.pdf`、`state.json`、`glossary.json`、`<id>.adoc` |
| `settings.json` | 偏好設定（模型名稱、字級、縮放、語言、配色、`last_project`＝上次開啟的專案，下次啟動預設開啟它）。**API 金鑰不在此檔**，而是存於作業系統憑證庫（`credentials.py`，使用 `keyring`，服務名 `PDFTran`）；無可用憑證庫時只留在記憶體 |

資料夾由 `paths.py` 決定：Windows `%LOCALAPPDATA%\PDFTran`、macOS `~/Library/Application Support/PDFTran`、Linux `$XDG_DATA_HOME` 或 `~/.local/share/PDFTran`；可用 `PDFTRAN_DATA_DIR` 或 `--data-dir` 覆寫。程式本身不寫入安裝目錄或目前工作目錄，因此打包成唯讀的桌面 App 也能運作。

## 狀態

`<資料夾>/projects/<id>/state.json`

| 欄位 | 說明 |
|---|---|
| `pages[].status` | `pending` / `running` / `done` / `stale` / `error` |
| `pages[].own` | 本頁段落（已去除尾段） |
| `pages[].carry_in` / `carry_origin` | 上頁帶來的未完段落與其起始頁 |
| `pages[].translation` / `carry_translation` | 本頁譯文／承接段譯文 |
| `glossary[]` | `source`、`target`、`note`、`first_page`、`locked` |

重新載入時，殘留的 `running` 會還原為 `pending`。

## 狀態轉移

| 事件 | 結果 |
|---|---|
| 單頁重譯完成 | 只有本頁**最後一段**譯文有變動（下一頁翻譯時看到的前文結尾），且模型沒有已同步處理下一頁第一段時，下一頁才標為 `stale` |
| 翻譯時模型回報新術語 | 原文含該新術語、且**譯文沒有出現該譯名**的其他已翻譯頁標為 `stale`（`glossary.inconsistent_pages`；譯文已用同一譯名的頁面不動） |
| 術語表儲存 | 原文含「新增／譯名變更／刪除」術語的 `done` 頁標為 `stale` |

**需重譯的原因**：每次標為 `stale` 都記在該頁 `stale_why`（`pipeline._mark_stale`；重譯後清除，摘要的 `pages[].why`）：`new_term`（第 N 頁新增的術語）、`edit_term`（術語表修改，附當時的舊譯名 `old`）、`context`（前一頁重譯後結尾段落變動）。前端在「需重譯」標籤上以懸停面板顯示，並用螢光筆標出譯文中的詞（`markView`）與 PDF 上的位置（`GET /api/projects/{id}/pages/{n}/find?q=…`，PyMuPDF `search_for`，回傳頁面比例座標，只查接近視窗的頁）。每頁翻完另記 `translated_at`。

| 翻譯失敗 | 該頁 `error`，整批停止；再按開始會從該頁續跑 |

## 術語表規則

- 模型以 `new_terms` 回報；**同名（不分大小寫）不覆蓋**。
- 使用者新增或改譯名的詞 `locked = true`，之後不被模型更動。
- 每頁只帶入「本頁原文＋承接段」中出現的術語，控制 token。

## API

| 方法與路徑 | 說明 |
|---|---|
| `GET /api/projects` | 專案列表 |
| `PUT /api/projects?name=x.pdf` | 上傳 PDF（body 為檔案位元組）建立專案 |
| `GET /api/projects/{id}` | 摘要＋術語表 |
| `GET /api/projects/{id}/pdf` / `adoc` | 原 PDF／目前的 AsciiDoc |
| `POST /api/projects/{id}/translate` | `{"pages": "pending" \| "stale" \| "all" \| [n,…]}` |
| `POST /api/projects/{id}/stop` | 目前頁完成後停止 |
| `GET` / `PUT /api/projects/{id}/pages/{n}` | 取得／儲存第 n 頁的 AsciiDoc（`{"text": …}`） |
| `GET /api/projects/{id}/images/{name}` | 從 PDF 擷取的圖片（PNG／JPEG） |
| `GET /api/projects/{id}/adoc-bundle` | `.adoc` 加 `images/` 的 zip（AsciiDoc 匯出有圖時使用） |
| `GET /api/projects/{id}/archive` | 整個專案的 zip（備份用；在專案鎖內取快照） |
| `POST /api/projects/import` | body 為上面的 zip，建立新專案並回傳摘要；格式不對回 400（訊息可直接顯示給使用者） |
| `DELETE /api/projects/{id}` | 刪除專案資料夾；翻譯進行中回 409 |
| `POST /api/projects/{id}/export/{pdf\|epub}` | body `{"title", "chapters": [{"title", "xhtml"}]}`；回傳檔案位元組。章節由前端用 Asciidoctor.js 轉成 HTML、依一級章節切開，再經 `XMLSerializer` 變成合法 XHTML（伺服器會驗證，不合法回 400）。桌面 App 取得檔案後由 `save_file`（pywebview 另存對話框）寫入 |
| `POST /api/projects/{id}/export/{pdf\|epub}/start` | 同樣的 body；在背景開始匯出並回傳 `{"job"}`。body 可加 `font_pt`（PDF 內文字級，預設 12、限 8–20；標題與程式碼以 em 按比例跟著變，前端同時依它縮放公式圖；偏好存在 `settings.json` 的 `pdf_font_pt`，`null` 即預設值）。PDF 排版在子行程中進行（PyMuPDF 會握住 GIL，放在執行緒裡，進度與取消鈕要到排版結束才會有回應）。`GET /api/export-jobs/{job}` 回傳 `{state, phase, pct, pages}`（階段：pictures、math、layout、finish；排版進度 = Story 已排到的最後一個區塊 / 全部區塊），`GET .../file` 取檔（只能取一次），`POST .../cancel` 結束子行程 |
| `POST /api/projects/{id}/export/docx`（與 `…/start`） | 同上，格式為 Word；`math` 與 PDF 一樣是公式 SVG。章節裡有 `pdftran-pN` 錨點（頁面把 `// @page N` 換成的）。階段名稱 `docx` |
| `PUT /api/docx-template?name=x.docx`、`DELETE …` | 設定／移除 Word 範本（body 為 `.docx` 或 `.dotx` 的位元組）；存成資料夾的 `docx-template.docx`，名稱記在 `settings.json` 的 `docx_template`。回傳 `{name, missing}`（範本缺少的樣式）；舊版 `.dot`、非 Word 檔回 400 |
| `POST /api/projects/{id}/upgrade`、`GET`、`POST .../upgrade/cancel` | 舊版建立的專案（摘要中 `legacy`）在背景重新找出圖片並回報進度（`{state, pct, changed}`）；取消則維持原狀，下次開啟再問。升級與匯出都以半透明進度卡片顯示，附進度條與取消鈕 |
| `POST /api/models` | 這把金鑰可用的模型（Anthropic `models.list`）。body 的 `api_key` 若有就用它（儲存前先驗證新金鑰，**不會**因此儲存），否則用已存的；金鑰無效回 401、其他失敗回 502 |
| `PUT /api/projects/{id}/glossary` | 儲存術語表，回傳 `stale` 頁號 |
| `GET /api/projects/{id}/pages/{n}/find?q=…` | 詞在 PDF 該頁的位置（頁面比例座標），供螢光標示 |
| `GET /api/projects/{id}/events` | SSE，進度或內容變動時推送摘要 |

## 前端版面（一頁一列）

- 單一捲動容器 #rows，每頁一個 CSS grid 列（左 PDF、右譯文）；兩側同屬一列，所以**不需要捲動同步程式**，天然齊頭。
- 列高由 PDF 頁面決定；譯文卡片以 `position: absolute; inset: 0` 填滿該列（與 PDF 等高），內容過長時由卡片內的 `.tr-body` 自行捲動。
- 列使用 `scroll-snap-type: y proximity` 吸附到頁首；底部留白讓最後一頁也能頂到頁首。
- 目前頁＝頁首位於標題列下方的最後一列；◀ ▶、PageUp/PageDown、Home/End 以 scrollIntoView 翻頁。
- 視覺風格為扁平化：柔和灰階表面、單一強調色、無粗框線；工具列只有圖示。圖示是 `index.html` 頂端的內嵌 SVG `<symbol>` 圖示集（24×24 線條風格），按鈕以 `<use href="#i-…">` 引用，動態切換（例如播放→重新整理）用 `setBtn()`。
- 按鈕文字改為 tooltip：用 `data-tip` 屬性加 CSS `::after`（停留 0.35 秒後顯示），同時設定 `aria-label` 供輔助技術使用。
- 翻譯進行中的動畫：後端在**某頁開始翻譯時**就遞增 `version`（不寫檔），SSE 才能在模型回應之前把「這頁是 `running`」推給畫面（SSE 輪詢改為 0.2 秒）。畫面把 `.row.translating` 加在該列，CSS 讓 PDF 與譯文兩邊的 `.busy` 遮罩（半透明＋一條由上往下的掃描線，不含文字）淡入。「正在翻譯第 N 頁…」只由 `#now-translating` 一則訊息負責：`position: fixed` 置於視窗正中央，`applyStatus` 依目前 `running` 的頁面更新文字並顯示／隱藏，所以捲到哪都看得到；點它會 `goPage` 到該頁。刻意只留這一個移動的效果。按下翻譯到第一頁開始之間，顯示「正在啟動翻譯…」卡片（`#starting`，只有旋轉，沒有橫向位移）、播放鈕的旋轉與狀態列訊息。欄距是 `--col-gap`（22px），標題列用同一個變數，才會與欄位對齊。
- 「啟動中」狀態 `setStarting()`：從按下翻譯到 SSE 第一次回報 `running`（建立模型連線的空窗）。結束條件：看到 `running`、請求失敗、沒有要翻的頁、請求完成後 3 秒仍沒有 `running`（整個很快就結束了），或 30 秒保險逾時。
- 欄位標題列放各自欄位的控制項：「原文 PDF」列放翻譯工具與翻頁器，「繁體中文譯文」列放字體大小與匯出，設定在頂端最右；譯文卡片標題不再重複頁碼（同一列左邊的 PDF 已標示），進度改由底部狀態列顯示。這些元素平時收在隱藏的 `#holder`，每次重建列時由 `buildRows()` 搬進標題列。
- 譯文字體大小是 CSS 變數 `--tr-font`（套用在 `.tr-body` 與 `.gedit`），存於 `settings.json` 的 `font_size`（11–28，預設 14）：桌面版每次啟動的連接埠不同，瀏覽器的 localStorage 會跟著失效，所以不放在那裡。
- 全域規則 `[hidden] { display: none !important }`：否則 `.ib { display: inline-grid }` 這類樣式會蓋過 `hidden` 屬性。
- PDF 頁面依可視範圍延遲繪製（IntersectionObserver），視窗縮放時重算尺寸。

## 圖片（`extract.py`、`pipeline.place_images`）

流程：**擷取 → 記號 → 模型保留記號 → 換成 `image::`**。

| 階段 | 做法 |
|---|---|
| 擷取（`_extract_images`） | `page.get_image_info(xrefs=True)` 取得每張點陣圖的位置；以 `get_pixmap(clip=…)` 依原圖解析度（1–4 倍，長邊上限 1800 px）輸出成 PNG（超過 600 KB 改存 JPEG q85）；用「畫出來」而非取原始 xref，才能處理遮罩、CMYK、旋轉。存成專案的 `images/p<頁>-<序>.png` |
| 過濾 | 略過並計入 `stats`（`extract_pages(..., stats)`，存在 `state.skipped_images`、`summary().skipped`，開啟專案時狀態列告知）：寬或高 < 10 pt 或面積 < 150 pt²（`small`）、小於一行高（≤ 內文 1.6 倍）且中心落在某文字區塊內的行內符號（`inline`）、「同一圖（寬×高×大小×位元深度）在同一位置（10 pt 格）」出現在 ≥ 一半頁面（至少 3 頁）的標誌／裝飾（`repeated`；同一張圖出現在別的位置不算）。不計數直接略過：佔頁面 ≥ 80%（背景／掃描）、落在頁首頁尾帶。符號與小圖示因此會保留 |
epeated；同一張圖出現在別的位置不算）。不計數直接略過：佔頁面 ≥ 80%（背景／掃描）、落在頁首頁尾帶。符號與小圖示因此會保留 |
| 向量圖（`_vector_figures`） | 實測真實 PDF，`cluster_drawings()` 找到的多半是表格框線與有底色的文字框（內含 36～270 個字），全部當成圖會讓文字重複；所以**只有緊鄰圖說的繪圖**才算圖。圖說＝以 `Figure N`／`Fig. N`／`圖 N` 開頭、後面接分隔符（en／em 空白、冒號、句點、破折號）或大寫字／中文的區塊，「Figure 1-7 shows …」這種內文不算（`caption_number`）。步驟：① 若圖說正上方 40 pt 內已有點陣圖就略過；② 在圖說上方（找不到再找下方）60 pt 內、水平距離 60 pt 內，挑最近的繪圖區塊（≥ 30×20 pt）當種子；③ 反覆把 18 pt 內的其他繪圖區塊、以及 14 pt 內（與圖同高度的左右兩側放寬到 32 pt，輸入／輸出名稱常站得較遠）的**短文字**（≤ 60 字、非標題字級）併入，但不得越過圖說；④ 範圍內若有長文字區塊（`_has_prose`，有底色的文字框）、太小、在頁首頁尾帶、或與點陣圖重疊，就放棄。通過者輸出成 `p<頁>-v<序>.svg`（`_save_svg`：先用 `show_pdf_page(clip=…)` 把該範圍放進一頁新的 PDF，繪圖保持向量，再 `get_svg_image(text_as_path=True)`，**文字轉成路徑**；SVG 超過 3 MB 或含 `<script` 時退回 `get_pixmap(clip=…)` 的 PNG，上限 3 倍、長邊 1800 px），圖說本身保持文字 |
| 沒有圖號的整頁圖（`_uncaptioned_diagram`，`IMAGES_VERSION` 8） | 家族樹、時間軸這類沒有「Figure N」圖說的向量圖。同時符合才算：頁面上**只有一個**佔頁面 25%–80% 的繪圖區塊；其附近（6 pt）有 ≥ 8 個短文字；區塊內沒有內文段落，且超過 60 字的文字區塊不到 2 個（排除小字級的整頁文件，如專利影本）；區塊內 ≥ 10 條斜線或曲線（表格與框線只有水平、垂直線）；不在頁眉頁尾、不與點陣圖重疊。只在該頁沒有圖號圖說的向量圖、也沒有點陣圖時才檢查；範圍含伸出邊緣的標籤，圖內標籤文字同樣不另外翻譯 |
| 沒有圖說的向量繪圖（`_vector_drawings`，`IMAGES_VERSION` 9） | 向量圖看「怎麼畫的」而不是圖說：`get_drawings()` 中含**曲線（`c`、`qu`）或斜線**的路徑是種子（表格、底色框、分隔線只有矩形與水平垂直線，沒有）；距離 ≤ 18 pt 的種子併成一組，再把緊鄰的細線（≤ 3 pt）與「有可見外框、無填色、框內沒有整段文字」的方框（流程圖節點；灰底橫條、白底、有底色的框不算）併進來，反覆到不再變動；之後把加了標籤而**相接或重疊**的組合併成一張（一頁拼貼的圖不會被切成互相重疊的好幾塊）；範圍上的短文字（≤ 60 字、非標題）收為標籤（`figure_labels`，不另外翻譯）。條件：≥ 6 個曲線／斜線段、短邊 ≥ 10 pt、面積 150 pt²–頁面 60%、不在頁首頁尾帶、範圍內沒有整段文字（`_has_prose`）、完全落在範圍內的 > 60 字區塊不到 2 個（排除小字級的文件影本）、與已認定的圖重疊不超過 30%。有圖說的向量圖與整頁圖仍先處理（`_vector_figures`、`_uncaptioned_diagram`），這裡只補它們沒找到的；**只有水平垂直線的圖仍需圖說**。已翻譯的舊專案補圖時，圖放在「編號相同的圖說前」，沒有就依圖上下方的文字量與標題位置推算（`place_hints`、`insert_image_at`） |
| 多張小圖拼成的圖（`_merge_rasters`，`IMAGES_VERSION` 11） | 網路架構圖這類由幾十個小圖示加連接線組成的圖，原本每個點陣圖各存一張。現在把通過過濾的點陣圖與**逐筆繪圖線條**（`get_drawings()`，不用 `cluster_drawings`：它的群組可能把圖上下的標題與正文一起吞進去而被判成含正文）距離 ≤ `GROW_GAP`（18 pt）者串成一組，含兩張以上點陣圖的一組合併為一張，以 `save_region` 存成 SVG（太大則 PNG）。圖說區塊上下（−4／＋8 pt）的線條（圖說的 ♦、底線）不納入，裁切時圖說一律留在圖外；範圍內有整段正文的不合併。`_is_figure_text` 另認「≤ 120 字、字級 ≤ 內文 85%」的短註解為圖內文字，否則像「Existing phone line: …」這種註解會讓整個圖被判成文字框 |
| 圖說辨識（`caption_number`） | 數字後接符號或控制字元（Unicode 類別 C／S）也視為分隔符：「Figure 1.5 ♦ DSL …」的 ♦ 會被 PyMuPDF 抽成 `\x02`，過去因此認不出圖說，圖說被當成未完成段落帶到下一頁而重複翻譯 |
| 專案升級（`upgrade_images`，`IMAGES_VERSION` 11–15） | 新擷取不再有、卻落在某張新圖垂直範圍內的舊小圖，從頁面、譯文與磁碟移除（視為已被合併；手動標的圖不動）；同名圖片一併更新位置範圍與圖中文字（`labels`）；`_return_captions` 把舊版誤帶到下一頁的圖說還給原頁（譯文沒有時補上），並清掉下一頁的 `carry_in`／`carry_origin`／`carry_translation`；已翻譯、圖有文字卻沒有「圖中文字」表格的頁標為需重譯（原因 `figure_labels`），不自動重譯 |
| 移動圖（`Project.move_figure`） | 譯文圖片旁的 `.fig-up` / `.fig-down`（`decorateFigures` 與下載鈕一起加）`POST /api/projects/{id}/pages/{n}/figures/{name}/move` `{delta}`。`move_image_block` 把譯文切成區塊（`split_blocks`），圖片區塊與緊接其後的「圖中文字」表格視為一組（接在圖說後的表格屬於圖說那一組），與相鄰的一組對調；清單、圖說各算一個區塊；已在最前／最後則不動（`moved: false`）。有移動就把該頁標為 `edited`，並走一般存檔與版本號，前端靠 SSE 重載譯文。翻譯進行中回 409，找不到圖回 404 |
| 手動標圖（`Project.add_manual_figure`） | 前端「手動標圖」切換鈕（`#btn-figure`）開啟後，每頁 PDF 上的 `.mfig-layer` 接管滑鼠，拖曳出的框以**頁面比例**（0..1、左上為原點）`POST /api/projects/{id}/pages/{n}/figures` `{rect}`，所以縮放與欄寬不影響座標；`DELETE …/figures/{name}` 刪除。後端以 `extract.save_region` 存成 `pNNN-mK.svg`（失敗改 PNG；與自動偵測共用，檔名用 `m` 避免撞名），並在該頁 `own` 加一筆圖片段落（`manual: true`、`rect`＝頁面座標 pt、`frac`＝比例、`hidden`＝被併入圖的原文段落）。框內完全落在範圍內的文字區塊（圖說除外）從 `own` 拿掉，`labels` 用 `figure_labels` 取需翻譯的短文字。覆蓋到既有的圖（手動：重疊 > 30%；自動：垂直重疊 > 50%）時取代它。已有譯文的頁面用 `insert_image_at` 放 image 區塊：有編號相同的圖說就放在它前面，否則用 `place_hints` 與 `insert_image_at`：以**字數**（不是段落數，原文常把一段切成多個區塊、譯文的清單卻只有一個區塊）算「圖上方文字佔上下文字」的比例，取譯文區塊邊界中累計字數比例最接近的；圖下方緊接的原文是標題（`_heading_like`：標題旗標、短且粗體、或「5.2 …」編號行）就只考慮譯文標題之前的邊界，上方是標題就只考慮標題之後的邊界；刪除用 `remove_image_blocks`（連同圖中文字表格）並還原 `hidden`。翻譯進行中不能標、不能刪（409）。`replan` 與 `upgrade_images` 會保留手動圖（`_reapply_manual`；重新擷取到的同位置自動圖被捨棄）。`summary()` 的每頁多一個 `manual: [{name, frac}]`，前端 `paintFigures` 據此畫框 |
| 圖中文字（`figure_labels`） | 範圍內（容差 3 pt）、≤ 60 字、含 ≥ 3 個連續英文字母的短文字區塊（排除數字、單位、`x1` 這類符號），依閱讀順序去重後存在圖片段落的 `labels`（點陣圖若有文字層也一樣）。`page_source_text` 在圖片記號之後附上 `[圖中文字]` … `[/圖中文字]` 區塊；提示詞要求模型**不要**把它放進 `page_translation`，而是回傳 `figure_texts`（工具欄位：`[{image, items:[{source, target}]}]`，`parse_tool_input` 容錯處理字串／物件格式）。程式用 `legend_block` 排成 `.圖中文字` 的 AsciiDoc 表格（`caption=""` 避免被自動編號成「Table 1.」、`\|` 跳脫、略過沒翻的列），`add_legends` 放在**緊接圖片的圖說之後**（編號不符就放圖片正下方），已有就不重複；`place_images` 也會移除模型誤放進正文的區塊 |
| 位置 | 圖片成為一個 `Paragraph(image=檔名, text="[IMG:檔名]")`，插在第一個「頂端在它之下」的段落之前，因此隨文字流進 `page_source` |
| 圖內標籤 | 完全落在圖片範圍內、且 ≤ 60 字元的文字區塊（座標刻度、圖例）直接略過，不另外翻譯；較長的文字（圖說通常在圖外）照常保留 |
| 承接段 | `carry.is_incomplete`：圖片永遠視為完整，也不算上一頁段落的接續；提示詞同樣要求模型不可把開頭的圖片行併入 `carry_source` |
| 提示詞 | 要求 `[IMG:…]` 原樣、獨立成行放在對應位置，圖說照譯放後面 |
| 還原（`place_images`） | 把保留的記號換成 `image::images/<檔名>[圖片]`；模型漏掉的記號**補在頁尾**（圖不會遺失）；未知或重複的記號移除；模型自己寫了 `image::` 的不重複補 |
| 預覽 | `adocToHtml` 設 `imagesdir=/api/projects/{id}`，由 `GET /api/projects/{id}/images/{name}` 提供（檔名只允許 `[\w-]+\.(png|jpg)`） |
| 匯出 | 前端以 `imagesdir=""` 轉換，圖片保持相對路徑 `images/x.png`；ePUB 把用到的圖放進 `OEBPS/images/` 並登錄 manifest（SVG 為 `image/svg+xml`）；PDF 用記憶體中的 `pymupdf.Archive` 讓 `Story` 找得到檔案：SVG 先畫成 3 倍大小的 PNG 再放進版面（寬度取 SVG 的 pt 尺寸，≤ 420 pt），點陣圖依像素數指定寬度。AsciiDoc 有圖時改走 `GET …/adoc-bundle`（zip：`.adoc` + `images/`） |
| 封存與安全 | `archive.pack` 打包 `images/`；SVG 由 `GET …/images/{name}` 提供時加 `Content-Security-Policy: default-src 'none'; … sandbox` 與 `nosniff`（直接開啟也不能執行任何東西）；匯入時 `is_safe_svg` 拒絕含 `<script`、`on…=` 事件、`javascript:`、外部連結（`href`／`src` 只允許 `#` 與 `data:image/`）、`foreignObject` 的 SVG；`unpack` 只還原 `state.json` 各頁 `images` 列出的檔案，名稱須符合白名單、檔案缺少則拒絕匯入 |

舊專案（各頁沒有 `images` 欄位，或 `state.json` 的 `images_version` 小於 `IMAGES_VERSION`＝2：1 是只有點陣圖、2 起含向量圖，`Project.legacy`）由 `Project.upgrade_images` 在 `GET /api/projects/{id}` 第一次被開啟（以及開始翻譯前）時補上：重新掃描 PDF 存圖、把圖片段落依 `y0` 插進各頁 `own`（並移除落在圖內的短標籤段落）、已翻譯的頁面用 `insert_image_blocks` 把圖放在**編號相同的圖說**（`Paragraph.caption`，如 `1-2` 對「圖 1-2」）之前，找不到再放第一個圖說前，再找不到放頁尾。只處理頁面還沒有的圖（已有的不動），補完寫入 `images_version = 2`，所以只做一次（`images_version` 3：向量圖 SVG＋圖中文字；舊版存成 PNG 的向量圖依檔名主幹（`p003-v1`）對應，換成 SVG、改寫譯文中的引用並刪除舊檔）；舊頁面的圖中文字譯文需要模型，等該頁重新翻譯才會出現；回應的 `upgraded` 是補了幾張，前端據此在狀態列提示。舊版匯出的專案檔匯入後同樣保持「舊」的狀態，開啟時補圖。`place_images` 遺漏記號的補救也共用 `insert_image_blocks`。

## LaTeX 公式（`renderMath()`，`app.js`）

- Asciidoctor.js 只負責把公式包起來：`latexmath:[…]`、`stem:[…]`（轉換時設 `stem=latexmath`）變成 `\(…\)`，`[latexmath]` 區塊變成 `\[…\]`。
- `renderMath(html, mode)` 以字串處理轉換後的 HTML：跳過 `<pre>` 與 `<code>`，其餘的 `\(…\)`／`\[…\]` 先還原 HTML 跳脫字元，再交給 KaTeX（`vendor/katex/`，含 woff2 字型，離線可用；`throwOnError:false`，錯誤的公式以紅字顯示）。
- 因為是字串處理，檢視、圖形編輯器的區塊預覽（`toHtml`）與匯出共用同一段；`mode`：`html`（預覽）、`mathml`（ePUB，`output:"mathml"`；`export.py` 會在含 `<math` 的章節檔加 `properties="mathml"`）、`img`（PDF：PyMuPDF `Story` 不支援 MathML，所以每條公式用 MathJax 轉成 SVG，連同章節一起 POST 到伺服器，由 `export.build_pdf` 轉成 PNG〔4 倍、保留透明〕放進 `Story` 的 archive；行內公式用 `vertical-align` 對齊基線，太寬的縮到 470 pt；單條轉換失敗時只略過該圖）；PDF 的灰色色帶：MuPDF `Story` 有缺陷——有背景色的區塊只要有**上下內距**（`padding-top/bottom`），後面每一頁頂端都會多出一條 10 pt 高的灰條（內距的殘影；單用左右內距、或沒有內距都不會）。程式碼區塊（`pre`）因此用「同色上下邊框」取代上下內距；表格標題列需要內距與框線，所以不用 CSS 底色，改由 `build_pdf` 替每個 `th` 加 id、用 `element_positions` 取得位置，在開啟後的頁面用 `draw_rect(overlay=False)` 畫在文字下方，只畫一次）、`text`（MathJax 載入失敗時的退路：`<code class="math">` 的 TeX 原始碼）。
- **公式存成 SVG**：預覽時 `renderMath` 把每條公式包在 `<span class="mathwrap" data-tex="…">` 並附下載按鈕。KaTeX 無法輸出 SVG（只有 HTML＋字型），所以改用 MathJax 的 `tex-svg.js`（`vendor/mathjax/`，約 2 MB、Apache-2.0，第一次用到才載入，`fontCache: "none"` 讓每個 SVG 自成一體；`currentColor` 換成黑色、`ex` 尺寸換成 px、TeX 原始碼放在 `<desc>`）轉換。匯出視窗的「公式」會在頁面端把儲存的 `.adoc` 裡每條公式轉成 SVG（命名 `pNNN-eqK.svg`＝頁碼與出現順序），再 POST 到 `POST /api/projects/{id}/formulas-zip`，伺服器只驗證檔名並打包。預覽與 SVG 的字形細節可能略有不同。
- 圖形編輯器的段落是 `contenteditable`，行內公式維持原始碼文字（不渲染），避免 `htmlToInline` 無法還原 KaTeX 的 DOM；獨立公式屬於 raw 區塊，走 `toHtml` 所以會渲染。
- 系統提示詞要求模型把公式寫成上述語法；PDF 抽出的公式常是零散符號，沒把握時保留原文字。

## 鍵盤（`app.js`）

| 項目 | 說明 |
|---|---|
| 快捷鍵 | Windows／Linux：`Alt`＋字母，字級 `Ctrl`＋`+`／`−`；macOS：`⌘`＋字母（設定 `⌘,`）。用 `e.code` 判斷（不受輸入法影響），按鈕停用或隱藏時不反應；對話框開著時暫停。提示文字由 `addKeyHint` 附上 |
| 存取鍵 | 只在非 macOS：術語表／設定／匯出對話框的按鈕（`ACCESS`），英文標籤加底線，中文標籤附括號字母，用 `accessKey` |
| 譯文後處理 | `adoc.fix_cjk_emphasis`：緊鄰中文的 `_x_`、`*x*`、`` `x` `` 改成雙符號（AsciiDoc 的單符號強調在中文旁不成立） |

## 狀態列（`say()`，`app.js`）

視窗底部的 `#statusbar` 取代原本頂端的訊息文字；所有訊息都走 `say(text, kind)`：

| kind | 行為 |
|---|---|
| `err`（預設） | 不自動消失，直到被關閉或被下一則取代 |
| `ok` / `info` | 10 / 12 秒後自動回到閒置列 |
| `busy` | 處理中，由呼叫端 `say("")` 結束 |
| 閒置（`say("")`） | 顯示「專案名稱 · 已翻譯 N / M 頁」，`applyStatus` 會跟著更新 |

`applyStatus` 依翻譯狀態自己維護訊息（失敗頁 > 進度），以 `statusOwns` 記住那則訊息是它放的，結束時只清自己的，不會蓋掉匯出、儲存等其他訊息；翻譯結束（`onEvent` 偵測 running 由真轉假）時改發「翻譯完成」或「翻譯已停止」。

## 測試

```powershell
uv run pytest
```

涵蓋：抽取與頁眉頁尾移除、尾段判斷、承接鏈、前頁上下文傳入、續跑、術語鎖定與受影響頁、API 流程（以假翻譯器，不呼叫 Claude）。


## 介面語言與配色主題（`static/i18n.js`、`app.js`）

移植自姊妹專案 TubeTran（鍵名、圖示、配色都沿用）。只改變**介面**；翻譯目標永遠是繁體中文。

| 項目 | 做法 |
|---|---|
| 偏好 | `lang` = `auto`／`zh-TW`／`en`，`theme` = `auto`／`light`／`dark`；`auto` ＝ 跟隨系統。存在 `settings.json`（`PUT /api/settings`，不合法的值一律當 `auto`），因為桌面視窗每次啟動連接埠都不同；同時鏡射到 `localStorage`（`lang`、`theme`） |
| 首次繪製 | `GET /` 回傳的 `index.html` 會把 `<!--PREFS-->` 換成 `window.__PREFS = {lang, theme}`；`<head>` 裡的內嵌腳本在任何 CSS 繪製前先設好 `data-theme`、`<html lang>`、`data-lang`（不閃爍） |
| 配色 | `style.css` 的 CSS 變數。淺色＝原本的配色；深色＝TubeTran 的配色（深紫／紫／螢光綠／橘），寫在 `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }` 與 `:root[data-theme="dark"]`。`auto` 不設 `data-theme`，由系統決定。PDF 頁面與圖片維持白底 |
| 文字 | `i18n.js`：`I18N["zh-TW" \| "en"]`、`t(key, params)`（`{name}` 佔位）、`applyStaticI18n()` 處理 `data-i18n`（文字）、`data-i18n-html`、`data-i18n-attr="屬性:key;屬性:key"` |
| 後端訊息 | 線上傳的仍是中文。`api()` 把 `detail` 經過 `serverMsg()`（正規表示式對照表 `SERVER_MSG_EN`；沒有對照的維持原文），並把原文放在 `error.raw`，給不能依賴語言的判斷使用（例如「缺金鑰」→ 開啟設定） |
| 切換 | 兩個按鈕依 `auto → … → auto` 循環（CSS 依 `data-state` 顯示圖示）。`repaintLang()` 重畫所有「寫死了語言」的內容：靜態文字、專案清單、狀態列、按鈕提示、頁面卡片、開啟中的圖形編輯器（`GEditor.relang()`） |
| 測試 | `tests/test_settings.py`：偏好的儲存／過濾、`PREFS` 注入、兩份字典鍵名完全一致，且 HTML／JS 用到的鍵都存在 |

新增語言：在 `I18N` 加字典，並擴充 `getLangPref`、`LANG_ORDER`、`server.py` 的 `LANGS` 與按鈕圖示。
