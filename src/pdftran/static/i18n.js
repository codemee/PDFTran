// UI language: auto (default, follows the system / browser language), zh-TW, en.
// Same mechanism as the sibling project TubeTran: a `t(key, params)` lookup, `data-i18n` attributes for static markup,
// and `serverMsg()` which maps the backend's (Chinese) error messages into English. The language of the *translation*
// is not affected: PDFTran always translates into Traditional Chinese.
const I18N = {
  "zh-TW": {
    title: "PDFTran",
    ctrl_title: "{label}：{state}（點擊切換）",
    theme_label: "主題", theme_auto_t: "跟隨系統（預設）", theme_light_t: "淺色", theme_dark_t: "深色",
    lang_label: "語言", lang_auto_t: "跟隨系統（預設）", lang_zh_t: "繁體中文", lang_en_t: "English",
    win_min: "最小化", win_max: "最大化", win_restore: "還原", win_close: "關閉",
    more_tip: "更多（語言、主題、API 金鑰）", over_tip: "更多工具",
    project: "專案", select_proj: "— 選擇專案 —",
    open_pdf: "開啟 PDF（建立新專案）",
    import_tip: "匯入專案（PDFTran 匯出的 .zip）",
    proj_export: "匯出專案（備份成 .zip）", proj_export_aria: "匯出專案",
    proj_delete: "移除專案",
    settings_tip: "API 金鑰",
    key_demo: "API 金鑰（示範模式，不呼叫 API）", key_ok: "API 金鑰：已設定", key_missing: "API 金鑰：尚未設定",
    run_start: "開始翻譯", run_resume: "繼續翻譯", run_all: "全部重譯", run_starting: "正在啟動翻譯…",
    btn_stop: "停止",
    stale_tip: "重新翻譯受影響頁", stale_tip_n: "重新翻譯受影響頁（{n}）",
    images_aria: "附上整頁畫面",
    images_on: "附上整頁畫面：開啟中（每頁約多 2,000 token，點一下關閉）",
    images_off: "附上整頁畫面：關閉（開啟後模型會看到每頁畫面，表格與排版較準，但較貴、較慢）",
    images_on_msg: "已開啟「附上整頁畫面」：下次翻譯起，每頁會連同畫面一起送給模型",
    images_off_msg: "已關閉「附上整頁畫面」",
    gloss: "術語表",
    pg_prev: "上一頁（PageUp）", pg_prev_aria: "上一頁", pg_next: "下一頁（PageDown）", pg_next_aria: "下一頁",
    pg_pre: "第", pg_post: "/ {total} 頁", pg_goto: "輸入頁碼，按 Enter 跳到該頁",
    fs_down: "縮小譯文字體", fs_up: "放大譯文字體",
    fs_val: "譯文字體大小（點一下恢復預設）", fs_val_aria: "譯文字體大小",
    zoom_img_tip: "圖的大小（相對於依字體算出的大小；點一下恢復 100%）", zoom_img_aria: "圖的縮放倍數",
    zoom_tbl_tip: "表格字體大小（點一下恢復 100%）", zoom_tbl_aria: "表格的縮放倍數",
    export_tip: "匯出（PDF／ePUB／AsciiDoc／圖片／公式）", export_tip_wait: "匯出（全部翻譯完成後才能使用）", export_aria: "匯出譯文",
    starting_title: "正在啟動翻譯…", starting_sub: "正在準備模型連線，接著就會開始翻譯第一頁",
    starting_busy: "正在啟動翻譯（連線到模型）…",
    empty_open: "請先開啟 PDF",
    idle_ready: "就緒　請先開啟 PDF",
    idle_proj: "{name}　·　已翻譯 {done} / {total} 頁",
    sb_close: "關閉訊息",
    uploading: "上傳並解析 PDF 中…", opened: "已開啟「{name}」，共 {n} 頁",
    importing: "匯入專案中…", imported: "已匯入專案「{name}」，共 {n} 頁", import_fail: "匯入失敗：{err}",
    packing: "打包專案中…", proj_exported: "已匯出專案：{path}", proj_export_fail: "匯出專案失敗：{err}",
    confirm_remove: "確定要移除專案「{name}」嗎？\n\n會刪除它的原 PDF 複本、譯文、術語表與翻譯進度，無法復原。\n（要保留的話，請先按「匯出專案」備份。）",
    removed: "已移除專案「{name}」", remove_fail: "移除失敗：{err}",
    upgraded: "這個專案建立得比較早，已為它補上 {n} 張圖片；位置不對可在編輯器中用 ↑ ↓ 調整",
    hd_src: "原文 PDF", hd_tr: "繁體中文譯文",
    page_label: "第 {n} 頁",
    badge_edited: "已編輯", badge_edited_tip: "這頁有手動修改",
    edit: "編輯", edit_tip: "編輯這一頁的 AsciiDoc", redo: "重譯此頁", redo_tip: "只重新翻譯這一頁",
    fmt_bold: "粗體（Ctrl+B）", fmt_italic: "斜體（Ctrl+I）", fmt_code: "行內程式碼", fmt_link: "連結",
    mode_tip: "切換圖形／原始碼", mode_src: "原始碼", mode_gfx: "圖形",
    save: "儲存", save_tip: "儲存（Ctrl+S）", cancel: "取消",
    editor_hint: "AsciiDoc 原始碼。<code>// @span N-M</code> 之後的段落是從本頁延續到下一頁的段落，請保留該標記。Ctrl+S 儲存。",
    placeholder: "尚未翻譯",
    confirm_redo_edited: "這頁（或它的承接段）有手動修改，重新翻譯會覆蓋這些修改。確定要重譯嗎？",
    saved_page: "已儲存第 {n} 頁的修改",
    discard_edit: "放棄尚未儲存的修改？",
    running_page: "正在翻譯第 {n} 頁…", running_page_n: "正在翻譯第 {n} 頁…（已完成 {done} / {total}）", running: "翻譯進行中…",
    page_failed: "第 {n} 頁失敗：{err}",
    st_pending: "待翻譯", st_running: "翻譯中", st_done: "完成", st_stale: "需重譯", st_error: "錯誤",
    stopped: "翻譯已停止（已完成 {done} / {total} 頁）", finished: "翻譯完成，共 {n} 頁，可以匯出了",
    export_dlg_title: "匯出譯文", export_sub: "共 {n} 頁",
    ex_pdf_d: "直接列印、分享；含書籤與頁碼", ex_epub_d: "電子書閱讀器，可調整字體", ex_adoc_d: "原始 .adoc，含頁碼標記",
    close: "關閉",
    export_untranslated: "尚有 {n} 頁未翻譯，匯出內容只含已翻譯的頁面。",
    export_unsaved: "有尚未儲存的編輯，匯出不包含這些修改。",
    export_working: "產生中…（頁數多時需要一點時間）",
    export_adoc_zip: "AsciiDoc（含 images 資料夾的 zip）",
    exported: "已匯出成 {label}：{path}", export_fail: "匯出失敗：{err}", foreword: "前言",
    gloss_title: "術語表", gloss_sub: "修改譯名後，含該詞的頁面會標為「需重譯」",
    gl_src: "原文", gl_tgt: "譯名", gl_note: "備註", gl_lock: "鎖定", gl_lock_tip: "鎖定後模型不會改動",
    gl_add: "＋ 新增", gl_del: "刪除",
    gloss_saved: "術語表已儲存",
    gloss_saved_stale: "術語表已儲存；{n} 頁含修改的詞，已標為「需重譯」，可按橘色按鈕重新翻譯",
    img_out: "縮小", img_fit: "符合視窗", img_in: "放大", img_close: "關閉（Esc）", img_save: "下載這張圖", fig_save: "下載這張圖",
    ex_img: "圖片", ex_img_d: "譯文中所有圖檔，打包成 zip", img_label: "圖片", img_zip_label: "圖片 zip", no_images: "譯文中沒有圖片",
    math_save: "下載這條公式（SVG）", math_label: "公式 SVG", math_zip_label: "公式 zip", ex_math: "公式", ex_math_d: "譯文中所有公式，各存成 SVG，打包成 zip",
    math_working: "正在轉換公式…（{i} / {n}）", no_formulas: "譯文中沒有公式", math_load_fail: "無法載入公式轉換元件",
    set_title: "設定", set_key: "Anthropic API 金鑰", set_model: "模型",
    models_refresh: "重新取得可用模型",
    set_note: "金鑰會儲存在作業系統的憑證庫（Windows 憑證管理員／macOS 鑰匙圈），下次開啟自動使用；不會寫入專案檔案或設定檔。",
    set_clear: "清除金鑰", set_saved: "設定已儲存",
    hint_demo: "目前為示範模式（PDFTRAN_FAKE），不會呼叫 API。",
    hint_saved: "已儲存金鑰（留空表示不變更）。",
    hint_mem: "⚠ 找不到可用的憑證庫，金鑰只保存在這次執行的記憶體中，關閉後需重新輸入。",
    hint_env: "目前使用環境變數 ANTHROPIC_API_KEY（在此輸入可覆蓋）。",
    hint_none: "尚未設定金鑰。",
    set_current: "{id}（目前設定）",
    model_wait_key: "輸入金鑰後會自動取得可用的模型清單，再從中選擇。",
    model_loading: "正在取得可用模型…",
    model_count: "這把金鑰可使用 {n} 個模型。",
    model_fail: "{err}。目前仍使用已設定的模型。",
    ge_empty: "（空白，直接輸入）", ge_blank: "（空白）",
    ge_span: "↓ 以下段落延續到第 {n} 頁（保留此標記）",
    ge_up: "上移", ge_down: "下移", ge_type: "區塊類型", ge_del: "刪除此區塊",
    ge_para: "段落", ge_h2: "標題 2", ge_h3: "標題 3", ge_h4: "標題 4", ge_ul: "清單", ge_ol: "編號清單",
    ge_code: "程式碼", ge_rawlabel: "原始碼",
    ge_edit_raw: "點一下編輯原始碼", ge_done: "完成",
    ge_add: "新增：", ge_add_h: "標題", ge_add_l: "清單",
    ge_link: "連結網址：",
    unsaved_close: "有尚未儲存的修改，確定要關閉視窗嗎？",
  },
  en: {
    title: "PDFTran",
    ctrl_title: "{label}: {state} (click to switch)",
    theme_label: "Theme", theme_auto_t: "Follow system (default)", theme_light_t: "Light", theme_dark_t: "Dark",
    lang_label: "Language", lang_auto_t: "Follow system (default)", lang_zh_t: "繁體中文", lang_en_t: "English",
    win_min: "Minimize", win_max: "Maximize", win_restore: "Restore", win_close: "Close",
    more_tip: "More (language, theme, API key)", over_tip: "More tools",
    project: "Project", select_proj: "— Select a project —",
    open_pdf: "Open a PDF (creates a new project)",
    import_tip: "Import a project (a .zip exported by PDFTran)",
    proj_export: "Export the project (back it up as .zip)", proj_export_aria: "Export project",
    proj_delete: "Remove project",
    settings_tip: "API key",
    key_demo: "API key (demo mode: the API is not called)", key_ok: "API key: set", key_missing: "API key: not set",
    run_start: "Start translating", run_resume: "Continue translating", run_all: "Retranslate all", run_starting: "Starting translation…",
    btn_stop: "Stop",
    stale_tip: "Retranslate the affected pages", stale_tip_n: "Retranslate the affected pages ({n})",
    images_aria: "Attach the whole page picture",
    images_on: "Attach page pictures: on (about 2,000 more tokens per page; click to turn off)",
    images_off: "Attach page pictures: off (when on, the model sees each page, so tables and layout come out better, but it costs more and is slower)",
    images_on_msg: "“Attach page pictures” is on: from the next translation, each page is sent to the model together with its picture",
    images_off_msg: "“Attach page pictures” is off",
    gloss: "Glossary",
    pg_prev: "Previous page (PageUp)", pg_prev_aria: "Previous page", pg_next: "Next page (PageDown)", pg_next_aria: "Next page",
    pg_pre: "Page", pg_post: "/ {total}", pg_goto: "Type a page number and press Enter to jump to it",
    fs_down: "Smaller translation text", fs_up: "Larger translation text",
    fs_val: "Translation text size (click to reset)", fs_val_aria: "Translation text size",
    zoom_img_tip: "Figure size (relative to the size derived from the font size; click to reset to 100%)", zoom_img_aria: "Figure zoom",
    zoom_tbl_tip: "Table text size (click to reset to 100%)", zoom_tbl_aria: "Table zoom",
    export_tip: "Export (PDF / ePUB / AsciiDoc / images / formulas)", export_tip_wait: "Export (available once every page is translated)", export_aria: "Export translation",
    starting_title: "Starting translation…", starting_sub: "Connecting to the model; the first page starts next",
    starting_busy: "Starting translation (connecting to the model)…",
    empty_open: "Open a PDF first",
    idle_ready: "Ready  ·  open a PDF first",
    idle_proj: "{name}  ·  {done} / {total} pages translated",
    sb_close: "Dismiss message",
    uploading: "Uploading and reading the PDF…", opened: "Opened “{name}” ({n} pages)",
    importing: "Importing the project…", imported: "Imported project “{name}” ({n} pages)", import_fail: "Import failed: {err}",
    packing: "Packing the project…", proj_exported: "Project exported: {path}", proj_export_fail: "Couldn't export the project: {err}",
    confirm_remove: "Remove the project “{name}”?\n\nIts copy of the PDF, translation, glossary and progress will be deleted and cannot be restored.\n(To keep them, use “Export project” to back up first.)",
    removed: "Removed project “{name}”", remove_fail: "Couldn't remove it: {err}",
    upgraded: "This project was created with an earlier version; {n} pictures were added to it. If one is in the wrong place, move it with ↑ ↓ in the editor",
    hd_src: "Source PDF", hd_tr: "Traditional Chinese translation",
    page_label: "Page {n}",
    badge_edited: "Edited", badge_edited_tip: "This page has manual edits",
    edit: "Edit", edit_tip: "Edit this page's AsciiDoc", redo: "Retranslate", redo_tip: "Retranslate only this page",
    fmt_bold: "Bold (Ctrl+B)", fmt_italic: "Italic (Ctrl+I)", fmt_code: "Inline code", fmt_link: "Link",
    mode_tip: "Switch between graphical and source", mode_src: "Source", mode_gfx: "Graphical",
    save: "Save", save_tip: "Save (Ctrl+S)", cancel: "Cancel",
    editor_hint: "AsciiDoc source. Paragraphs after <code>// @span N-M</code> continue from this page onto the next; keep that marker. Ctrl+S saves.",
    placeholder: "Not translated yet",
    confirm_redo_edited: "This page (or the paragraph continued from it) has manual edits, and retranslating overwrites them. Retranslate anyway?",
    saved_page: "Saved the changes to page {n}",
    discard_edit: "Discard the unsaved changes?",
    running_page: "Translating page {n}…", running_page_n: "Translating page {n}…  ({done} / {total} done)", running: "Translating…",
    page_failed: "Page {n} failed: {err}",
    st_pending: "Pending", st_running: "Translating", st_done: "Done", st_stale: "Needs retranslation", st_error: "Error",
    stopped: "Translation stopped ({done} / {total} pages done)", finished: "Translation finished ({n} pages); ready to export",
    export_dlg_title: "Export translation", export_sub: "{n} pages",
    ex_pdf_d: "Print or share directly; with bookmarks and page numbers", ex_epub_d: "For e-readers; the text size can be adjusted", ex_adoc_d: "The raw .adoc, with page markers",
    close: "Close",
    export_untranslated: "{n} pages are not translated yet; the export only has the translated pages.",
    export_unsaved: "There are unsaved edits; the export does not include them.",
    export_working: "Generating… (it takes a while for many pages)",
    export_adoc_zip: "AsciiDoc (zip with the images folder)",
    exported: "Exported as {label}: {path}", export_fail: "Export failed: {err}", foreword: "Foreword",
    gloss_title: "Glossary", gloss_sub: "After a translation is changed, pages that contain the term are marked “needs retranslation”",
    gl_src: "Source", gl_tgt: "Translation", gl_note: "Note", gl_lock: "Locked", gl_lock_tip: "The model will not change a locked term",
    gl_add: "+ Add", gl_del: "Delete",
    gloss_saved: "Glossary saved",
    gloss_saved_stale: "Glossary saved; {n} pages contain a changed term and are marked “needs retranslation” — use the orange button to retranslate them",
    img_out: "Zoom out", img_fit: "Fit to window", img_in: "Zoom in", img_close: "Close (Esc)", img_save: "Download this figure", fig_save: "Download this figure",
    ex_img: "Images", ex_img_d: "Every figure of the translation, in one zip", img_label: "Image", img_zip_label: "Images zip", no_images: "The translation has no images",
    math_save: "Download this formula (SVG)", math_label: "Formula SVG", math_zip_label: "Formulas zip", ex_math: "Formulas", ex_math_d: "Every formula of the translation, each as an SVG, in one zip",
    math_working: "Converting formulas… ({i} / {n})", no_formulas: "The translation has no formulas", math_load_fail: "Couldn't load the formula converter",
    set_title: "Settings", set_key: "Anthropic API key", set_model: "Model",
    models_refresh: "Reload the available models",
    set_note: "The key is stored in the operating system's credential store (Windows Credential Manager / macOS Keychain) and used automatically next time; it is never written to a project file or the settings file.",
    set_clear: "Clear key", set_saved: "Settings saved",
    hint_demo: "Demo mode (PDFTRAN_FAKE): the API is not called.",
    hint_saved: "A key is saved (leave empty to keep it).",
    hint_mem: "⚠ No usable credential store was found, so the key is only kept in memory for this run and must be entered again next time.",
    hint_env: "Using the ANTHROPIC_API_KEY environment variable (enter one here to override it).",
    hint_none: "No key set yet.",
    set_current: "{id} (current)",
    model_wait_key: "Enter a key to load the list of available models, then pick one.",
    model_loading: "Loading the available models…",
    model_count: "This key can use {n} models.",
    model_fail: "{err}. The configured model is still used.",
    ge_empty: "(empty — just type)", ge_blank: "(empty)",
    ge_span: "↓ The paragraphs below continue onto page {n} (keep this marker)",
    ge_up: "Move up", ge_down: "Move down", ge_type: "Block type", ge_del: "Delete this block",
    ge_para: "Paragraph", ge_h2: "Heading 2", ge_h3: "Heading 3", ge_h4: "Heading 4", ge_ul: "Bulleted list", ge_ol: "Numbered list",
    ge_code: "Code", ge_rawlabel: "Source",
    ge_edit_raw: "Click to edit the source", ge_done: "Done",
    ge_add: "Add: ", ge_add_h: "Heading", ge_add_l: "List",
    ge_link: "Link URL:",
    unsaved_close: "There are unsaved changes. Close the window anyway?",
  },
};

// The backend's messages are Chinese; in the English UI the known ones are mapped, the rest (mostly technical
// messages from libraries) stay as they are.
const SERVER_MSG_EN = [
  [/尚未設定 API 金鑰/, "No API key is set yet — open Settings (top bar) and enter one"],
  [/金鑰無效或沒有權限/, "The key is invalid or has no permission"],
  [/無法取得模型清單：(.*)/, (m) => `Couldn't load the model list: ${m[1]}`],
  [/找不到專案/, "Project not found"],
  [/不是有效的 PDF 檔/, "Not a valid PDF file"],
  [/無法解析 PDF：(.*)/, (m) => `Couldn't read the PDF: ${m[1]}`],
  [/翻譯進行中，請先停止再移除/, "A translation is running; stop it before removing the project"],
  [/無法刪除專案資料夾：(.*)/, (m) => `Couldn't delete the project folder: ${m[1]}`],
  [/找不到圖片/, "Picture not found"],
  [/譯文中沒有圖片/, "The translation has no images"],
  [/沒有公式可匯出/, "There are no formulas to export"],
  [/公式檔格式不正確/, "Malformed formula files"],
  [/不支援的匯出格式/, "Unsupported export format"],
  [/翻譯進行中，請稍後再儲存修改/, "A translation is running; save your edits after it finishes"],
  [/翻譯進行中，請稍後再修改術語表/, "A translation is running; edit the glossary after it finishes"],
  [/翻譯進行中/, "A translation is running"],
  [/沒有這一頁/, "No such page"],
  [/不是有效的專案檔（需要 PDFTran 匯出的 .zip）/, "Not a valid project file (a .zip exported by PDFTran is needed)"],
  [/不是 PDFTran 的專案檔/, "Not a PDFTran project file (state.json or source.pdf is missing)"],
  [/專案檔太大/, "The project file is too large"],
  [/不是有效的 PDFTran 專案檔/, "Not a valid PDFTran project file (state.json can't be read)"],
  [/專案檔缺少部分圖片/, "The project file is missing some pictures (the images/ folder is incomplete)"],
  [/專案檔裡的 SVG 圖片含有不安全的內容/, "An SVG picture in the project file contains unsafe content (script or external links); import refused"],
  [/專案檔裡的 source.pdf 不是有效的 PDF/, "source.pdf in the project file is not a valid PDF"],
  [/專案檔裡的 PDF 無法開啟：(.*)/, (m) => `The PDF in the project file can't be opened: ${m[1]}`],
  [/專案檔的內容不一致（PDF 有 (\d+) 頁，但狀態記錄 (\d+) 頁）/, (m) => `The project file is inconsistent (the PDF has ${m[1]} pages, the state records ${m[2]})`],
  [/沒有可匯出的內容/, "Nothing to export (no page is translated yet)"],
  [/第 (\d+) 章格式不正確/, (m) => `Chapter ${m[1]} is malformed`],
  [/第 (\d+) 章不是合法的 XHTML：(.*)/, (m) => `Chapter ${m[1]} is not valid XHTML: ${m[2]}`],
  [/模型連續 (\d+) 次未呼叫 submit_translation（(.*)）/, (m) => `The model did not call submit_translation ${m[1]} times in a row (${m[2]})`],
  [/submit_translation 參數格式不正確：(.*)/, (m) => `The submit_translation arguments are malformed: ${m[1]}`],
];

function getLangPref() {
  try { const l = localStorage.getItem("lang"); return l === "zh-TW" || l === "en" ? l : "auto"; }
  catch (_) { return "auto"; }
}
function effLang() {
  const p = getLangPref();
  if (p !== "auto") return p;
  return /^zh/i.test(navigator.language || "") ? "zh-TW" : "en";
}
function setLangPref(l) {
  try { l === "auto" ? localStorage.removeItem("lang") : localStorage.setItem("lang", l); } catch (_) {}
}

function t(key, params) {
  const s = I18N[effLang()][key] ?? I18N["zh-TW"][key] ?? key;
  return params ? s.replace(/\{(\w+)\}/g, (_, k) => params[k] ?? "") : s;
}

function serverMsg(msg) {
  if (effLang() === "zh-TW" || typeof msg !== "string") return msg;
  for (const [re, out] of SERVER_MSG_EN) {
    const m = re.exec(msg);
    if (m) return typeof out === "function" ? out(m) : out;
  }
  return msg;
}

// Static text: data-i18n (textContent), data-i18n-html (innerHTML), data-i18n-attr="attr:key;attr:key".
function applyStaticI18n() {
  const en = effLang() === "en";
  const root = document.documentElement;
  root.lang = en ? "en" : "zh-Hant";
  root.dataset.lang = en ? "en" : "zh";
  document.title = t("title");
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-html]").forEach((el) => { el.innerHTML = t(el.dataset.i18nHtml); });
  document.querySelectorAll("[data-i18n-attr]").forEach((el) => {
    el.dataset.i18nAttr.split(";").forEach((pair) => {
      const [attr, key] = pair.split(":");
      el.setAttribute(attr.trim(), t(key.trim()));
    });
  });
}
