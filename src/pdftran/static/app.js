import * as pdfjsLib from "./vendor/pdf.min.mjs";
import { GEditor, normalize } from "./gedit.js";
pdfjsLib.GlobalWorkerOptions.workerSrc = "./vendor/pdf.worker.min.mjs";

const $ = (id) => document.getElementById(id);
const rows = $("rows");
const asciidoctor = window.Asciidoctor();

// ---- AsciiDoc -> HTML, with LaTeX maths. Asciidoctor.js only wraps formulas (\( … \) inline, \[ … \] as blocks, from
// latexmath:[…], stem:[…] and [latexmath] blocks); KaTeX (vendor/katex, offline) draws them. Code stays untouched.
const unescapeHtml = (s) => s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#8203;/g, "").replace(/&amp;/g, "&");
const escapeHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
/** mode: "html" = KaTeX drawing (preview), "mathml" = MathML (ePUB), "text" = the TeX source in <code> (PDF, which can't draw maths). */
function renderMath(html, mode = "html") {
  if (!/\\[(\[]/.test(html)) return html;
  const one = (src, display, whole) => {
    const tex = unescapeHtml(src).trim();
    if (mode === "text") return display ? `<p><code class="math">${escapeHtml(tex)}</code></p>` : `<code class="math">${escapeHtml(tex)}</code>`;
    if (!window.katex) return whole;
    try { return window.katex.renderToString(tex, { displayMode: display, throwOnError: false, output: mode === "mathml" ? "mathml" : "html" }); }
    catch { return whole; }
  };
  return html.split(/(<pre[\s\S]*?<\/pre>|<code[\s\S]*?<\/code>)/).map((part, i) => (i % 2 ? part : part
    .replace(/\\\[([\s\S]*?)\\\]/g, (m, s) => one(s, true, m))
    .replace(/\\\(([\s\S]*?)\\\)/g, (m, s) => one(s, false, m)))).join("");
}
// imagesdir: where `image::images/x.png[]` points to. The viewer serves a project's pictures from the API; exports
// pass "" so the references stay relative (`images/x.png`) and the server packs the files itself.
const adocToHtml = (src, mode, imagesdir = pid ? `/api/projects/${pid}` : "") =>
  renderMath(asciidoctor.convert(src, { safe: "secure", standalone: false, attributes: { stem: "latexmath", imagesdir } }), mode);

const STATUS = { pending: "待翻譯", running: "翻譯中", done: "完成", stale: "需重譯", error: "錯誤" };

let pid = null, info = null, pdf = null, es = null;
let pdfCells = [], rightSections = [], rowEls = [];
let lastVersion = -1, reloadTimer = null;

const api = async (url, opts) => {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let detail = r.statusText;
    try { detail = (await r.json()).detail || detail; } catch {}
    throw new Error(detail);
  }
  return r;
};
// Status bar (bottom). say(text, kind): kind "err" (default, stays until dismissed or replaced), "ok" / "info"
// (fade after a few seconds), "busy" (work in progress, stays until say("")). say("") returns to the idle line.
let sbTimer = null, sbKind = "";
function say(text, kind = "err") {
  clearTimeout(sbTimer);
  sbKind = text ? kind : "";
  const bar = $("statusbar");
  bar.dataset.kind = sbKind || "idle";
  $("sb-text").textContent = text || idleText();
  $("sb-text").title = text || "";
  $("sb-close").hidden = !text;
  if (text && (kind === "ok" || kind === "info")) sbTimer = setTimeout(() => say(""), kind === "ok" ? 10000 : 12000);
}
function idleText() {
  if (!info || !pid) return "就緒　請先開啟 PDF";
  const done = info.pages.filter((p) => ["done", "stale"].includes(p.status)).length;
  return `${(info.source_name || pid).replace(/\.pdf$/i, "")}　·　已翻譯 ${done} / ${info.pages.length} 頁`;
}
const refreshIdle = () => { if (!sbKind) say(""); };
$("sb-close").onclick = () => say("");
/** Update an icon button: swap its icon and tooltip (and aria-label). */
function setBtn(id, icon, tip) {
  const b = $(id);
  b.dataset.tip = tip;
  b.setAttribute("aria-label", tip);
  if (icon) b.querySelector("use").setAttribute("href", "#i-" + icon);
}

// ---------------------------------------------------------------- projects
async function refreshProjects(select) {
  const list = await (await api("/api/projects")).json();
  const sel = $("project");
  sel.innerHTML = '<option value="">— 選擇專案 —</option>' +
    list.map((p) => `<option value="${p.id}">${p.source_name}（${p.done}/${p.pages}）</option>`).join("");
  if (select) sel.value = select;
}

$("project").onchange = (e) => e.target.value && openProject(e.target.value);

$("upload").onchange = async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  say("上傳並解析 PDF 中…", "busy");
  try {
    const r = await api(`/api/projects?name=${encodeURIComponent(f.name)}`, { method: "PUT", body: f });
    const s = await r.json();
    await refreshProjects(s.id);
    await openProject(s.id);
    say(`已開啟「${f.name}」，共 ${s.pages.length} 頁`, "ok");
  } catch (err) { say(err.message); }
  e.target.value = "";
};

// ---- project import / export / removal (the top bar). "Export project" is a whole-project backup (.zip with the
// source PDF, translation, glossary and progress); it is not the translation export (PDF / ePUB / AsciiDoc) of the
// translation column.
const projTitle = () => (info.source_name || pid).replace(/\.pdf$/i, "");
const safeName = (s) => s.replace(/[\\/:*?"<>|]/g, "_");
$("import-file").onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  say("匯入專案中…", "busy");
  try {
    const s = await (await api("/api/projects/import", { method: "POST", body: f })).json();
    await refreshProjects(s.id);
    await openProject(s.id);
    say(`已匯入專案「${s.source_name}」，共 ${s.pages.length} 頁`, "ok");
  } catch (err) { say(`匯入失敗：${err.message}`); }
};
$("btn-proj-export").onclick = async () => {
  if (!pid) return;
  say("打包專案中…", "busy");
  try {
    const blob = await (await api(`/api/projects/${pid}/archive`)).blob();
    const saved = await saveBlob(blob, `${safeName(projTitle())}.pdftran.zip`);
    say(saved ? `已匯出專案：${saved}` : "", "ok");
  } catch (err) { say(`匯出專案失敗：${err.message}`); }
};
$("btn-proj-delete").onclick = async () => {
  if (!pid) return;
  const name = projTitle();
  if (!confirm(`確定要移除專案「${name}」嗎？\n\n會刪除它的原 PDF 複本、譯文、術語表與翻譯進度，無法復原。\n（要保留的話，請先按「匯出專案」備份。）`)) return;
  try {
    await api(`/api/projects/${pid}`, { method: "DELETE" });
    closeProject();
    await refreshProjects();
    say(`已移除專案「${name}」`, "ok");
  } catch (err) { say(`移除失敗：${err.message}`); }
};
/** Back to the empty state (no project open). */
function closeProject() {
  if (es) es.close();
  es = null; pid = null; info = null; pdf = null;
  $("holder").append($("tools"), $("pager"), $("fontctl"), $("zoomctl"), $("btn-export")); // rescue them before the header is wiped
  rows.innerHTML = '<div class="empty">請先開啟 PDF</div>';
  pdfCells = []; rightSections = []; rowEls = [];
  statusOwns = false;
  $("project").value = "";
  for (const id of ["btn-run", "btn-gloss", "btn-export", "btn-proj-export", "btn-proj-delete"]) $(id).disabled = true;
  say("");
}

async function openProject(id) {
  if (es) es.close();
  pid = id;
  info = await (await api(`/api/projects/${id}`)).json();
  $("btn-proj-export").disabled = false;
  $("btn-proj-delete").disabled = info.running;
  lastVersion = -1;
  pdf = await pdfjsLib.getDocument({ url: `/api/projects/${id}/pdf` }).promise;
  $("btn-gloss").disabled = false;
  await buildRows();
  await reloadAdoc();
  applyStatus(info);
  updatePager();
  es = new EventSource(`/api/projects/${id}/events`);
  es.onmessage = (ev) => onEvent(JSON.parse(ev.data));
  if (info.upgraded) say(`這個專案建立得比較早，已為它補上 ${info.upgraded} 張圖片；位置不對可在編輯器中用 ↑ ↓ 調整`, "info");
}

/** The semi-transparent "this page is being translated" overlay (hidden unless its row has .translating). */
// (the label "translating page N" is not here: one fixed message in the middle of the window says it, see #now-translating)
const busyHtml = () => '<div class="busy" aria-hidden="true"><div class="scan"></div></div>';

// ---------------------------------------------------------------- rows: one page = one row (PDF | translation)
let renderObserver = null;
async function buildRows() {
  $("holder").append($("tools"), $("pager"), $("fontctl"), $("zoomctl"), $("btn-export")); // rescue them before the old header is wiped
  rows.innerHTML = '<div class="rows-head"><div class="hcell"><span>原文 PDF</span></div><div class="hcell"><span>繁體中文譯文</span></div></div>';
  const hcells = rows.querySelectorAll('.hcell');
  hcells[0].append($("tools"), $("pager")); // translation tools and page navigation belong to the PDF column
  hcells[1].append($("fontctl"), $("zoomctl"), $("btn-export")); // font size and export belong to the translation column (progress lives in the status bar)
  pdfCells = []; rightSections = []; rowEls = [];
  if (renderObserver) renderObserver.disconnect();
  renderObserver = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) renderPdfPage(en.target);
  }, { root: rows, rootMargin: "600px 0px" });

  for (const p of info.pages) {
    const row = document.createElement("div");
    row.className = "row";
    row.dataset.page = p.n;

    const src = document.createElement("div");
    src.className = "cell src";
    const pdfDiv = document.createElement("div");
    pdfDiv.className = "pdf-page";
    pdfDiv.dataset.page = p.n;
    pdfDiv.innerHTML = `<span class="page-label">第 ${p.n} 頁</span>` + busyHtml();
    pdfDiv._page = await pdf.getPage(p.n);
    src.appendChild(pdfDiv);

    const sec = document.createElement("div");
    sec.className = "cell tr-page";
    sec.dataset.page = p.n;
    sec.innerHTML = `<div class="tr-inner"><div class="tr-head">
      <span class="badge"></span><span class="badge edited" hidden title="這頁有手動修改">已編輯</span>
      <span class="actions view-actions"><button class="edit" title="編輯這一頁的 AsciiDoc">編輯</button>
        <button class="redo" title="只重新翻譯這一頁">重譯此頁</button></span>
      <span class="actions edit-actions">
        <span class="fmt"><button data-fmt="bold" title="粗體（Ctrl+B）"><b>B</b></button><button data-fmt="italic" title="斜體（Ctrl+I）"><i>I</i></button><button data-fmt="code" title="行內程式碼">&lt;/&gt;</button><button data-fmt="link" title="連結">🔗</button></span>
        <button class="mode" title="切換圖形／原始碼">原始碼</button>
        <button class="save primary" title="儲存（Ctrl+S）">儲存</button><button class="cancel">取消</button></span></div>
      <div class="tr-body"><div class="view"><div class="placeholder">尚未翻譯</div></div>
        <div class="gedit"></div>
        <textarea class="editor" spellcheck="false"></textarea>
        <div class="editor-hint">AsciiDoc 原始碼。<code>// @span N-M</code> 之後的段落是從本頁延續到下一頁的段落，請保留該標記。Ctrl+S 儲存。</div></div></div>`;
    sec.querySelector(".tr-inner").insertAdjacentHTML("beforeend", busyHtml()); // translating-now overlay (shown by .row.translating)
    sec.querySelector(".redo").onclick = () => {
      const edited = info.pages[p.n - 1]?.edited;
      if (edited && !confirm("這頁（或它的承接段）有手動修改，重新翻譯會覆蓋這些修改。確定要重譯嗎？")) return;
      startTranslate([p.n]);
    };
    sec.querySelector(".edit").onclick = () => startEdit(p.n);
    sec.querySelector(".mode").onclick = () => toggleMode(sec);
    sec.querySelector(".save").onclick = () => saveEdit(p.n);
    sec.querySelector(".cancel").onclick = () => cancelEdit(sec);
    sec.querySelectorAll("[data-fmt]").forEach((btn) => {
      btn.addEventListener("mousedown", (e) => e.preventDefault()); // keep the text selection
      btn.onclick = () => sec._ge?.format(btn.dataset.fmt);
    });
    sec.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && isEditing(sec)) { e.preventDefault(); saveEdit(p.n); }
    });

    row.append(src, sec);
    rows.appendChild(row);
    rowEls.push(row); pdfCells.push(pdfDiv); rightSections.push(sec);
  }
  sizePdfCells();
}

/** (Re)compute PDF canvas sizes from the current column width and re-render lazily. */
function sizePdfCells() {
  if (!pdfCells.length) return;
  const width = pdfCells[0].parentElement.clientWidth;
  for (const div of pdfCells) {
    const base = div._page.getViewport({ scale: 1 });
    div._scale = width / base.width;
    const vp = div._page.getViewport({ scale: div._scale });
    div.style.width = vp.width + "px";
    div.style.height = vp.height + "px";
    div._rendered = false;
    div.querySelector("canvas")?.remove();
    renderObserver.unobserve(div);
    renderObserver.observe(div);
  }
}

async function renderPdfPage(div) {
  if (div._rendered) return;
  div._rendered = true;
  const dpr = window.devicePixelRatio || 1;
  const scale = div._scale;
  const vp = div._page.getViewport({ scale: scale * dpr });
  const canvas = document.createElement("canvas");
  canvas.width = vp.width; canvas.height = vp.height;
  div.prepend(canvas);
  await div._page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
}

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(sizePdfCells, 250);
});

async function reloadAdoc() {
  if (!pid) return;
  const text = await (await api(`/api/projects/${pid}/adoc`)).text();
  const parts = text.split(/^\/\/ @page (\d+)\s*$/m); // [header, n, body, n, body ...]
  const byPage = {};
  for (let i = 1; i < parts.length; i += 2) byPage[+parts[i]] = parts[i + 1].trim();
  for (const sec of rightSections) {
    if (isEditing(sec)) continue; // never overwrite what the user is typing
    const n = +sec.dataset.page, view = sec.querySelector(".view");
    const src = byPage[n];
    if (src) view.innerHTML = adocToHtml(src);
    else view.innerHTML = '<div class="placeholder">尚未翻譯</div>';
  }
}

// ---------------------------------------------------------------- editing a page (graphical blocks | AsciiDoc source)
const isEditing = (sec) => sec.classList.contains("editing");
const inSource = (sec) => sec.classList.contains("src-mode");
const toHtml = (text) => adocToHtml(text);
const currentText = (sec) => (inSource(sec) ? sec.querySelector(".editor").value : sec._ge.getText());
const isDirty = (sec) => isEditing(sec) && normalize(currentText(sec)) !== sec._orig;

async function startEdit(n) {
  const sec = rightSections[n - 1];
  if (isEditing(sec)) return;
  try {
    const { text } = await (await api(`/api/projects/${pid}/pages/${n}`)).json();
    sec._ge = new GEditor(sec.querySelector(".gedit"), text, toHtml);
    sec._orig = sec._ge.initial;
    sec.classList.add("editing");
    sec.classList.remove("src-mode");
    sec.querySelector(".mode").textContent = "原始碼";
    sec._ge.focusBlock(0);
  } catch (err) { say(err.message); }
}
function toggleMode(sec) {
  const ed = sec.querySelector(".editor");
  if (inSource(sec)) { // source -> graphical (re-parse what the user typed)
    sec._ge = new GEditor(sec.querySelector(".gedit"), ed.value, toHtml);
    sec.classList.remove("src-mode");
    sec.querySelector(".mode").textContent = "原始碼";
  } else { // graphical -> source
    ed.value = sec._ge.getText();
    sec.classList.add("src-mode");
    sec.querySelector(".mode").textContent = "圖形";
    ed.focus();
  }
}
function leaveEdit(sec) {
  sec.classList.remove("editing", "src-mode");
  sec.querySelector(".gedit").innerHTML = "";
  sec._ge = null;
}
async function saveEdit(n) {
  const sec = rightSections[n - 1];
  try {
    await api(`/api/projects/${pid}/pages/${n}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: currentText(sec) }) });
    leaveEdit(sec);
    await reloadAdoc();
    info = { ...info, ...(await (await api(`/api/projects/${pid}`)).json()) };
    applyStatus(info);
    say(`已儲存第 ${n} 頁的修改`, "ok");
  } catch (err) { say(err.message); }
}
function cancelEdit(sec) {
  if (isDirty(sec) && !confirm("放棄尚未儲存的修改？")) return;
  leaveEdit(sec);
  reloadAdoc();
}
// read by desktop.js (the frameless window asks before closing with unsaved edits)
window.pdftranHasUnsaved = () => rightSections.some(isDirty);
window.addEventListener("beforeunload", (e) => {
  if (rightSections.some(isDirty)) { e.preventDefault(); e.returnValue = ""; }
});

// ---------------------------------------------------------------- paging (rows scroll together, top-aligned)
const SNAP_MARGIN = 54; // header height (44px) + 10px gap
function currentPage() {
  const y = rows.scrollTop + SNAP_MARGIN + 4; // must match `.row { scroll-margin-top }` in style.css
  let cur = 1;
  for (const r of rowEls) if (r.offsetTop <= y) cur = +r.dataset.page;
  return cur;
}
function goPage(n) {
  n = Math.min(Math.max(1, n), rowEls.length);
  rowEls[n - 1]?.scrollIntoView({ block: "start", behavior: "smooth" });
}
function updatePager() {
  const total = rowEls.length;
  $("pager").hidden = !total;
  if (!total) return;
  const n = currentPage();
  $("pg-text").textContent = `第 ${n} / ${total} 頁`;
  rowEls.forEach((r, i) => r.classList.toggle("active", i + 1 === n));
}
rows.addEventListener("scroll", () => requestAnimationFrame(updatePager));
$("pg-prev").onclick = () => goPage(currentPage() - 1);
$("pg-next").onclick = () => goPage(currentPage() + 1);
document.addEventListener("keydown", (e) => {
  if (e.target.closest("input, textarea, select, dialog") || e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.key === "PageDown") { e.preventDefault(); goPage(currentPage() + 1); }
  else if (e.key === "PageUp") { e.preventDefault(); goPage(currentPage() - 1); }
  else if (e.key === "Home") { e.preventDefault(); goPage(1); }
  else if (e.key === "End") { e.preventDefault(); goPage(rowEls.length); }
});

// ---------------------------------------------------------------- status / events
let statusOwns = false; // the status bar currently shows a message applyStatus put there
function applyStatus(s) {
  const stale = s.pages.filter((p) => p.status === "stale");
  const done = s.pages.filter((p) => p.status === "done").length + stale.length; // stale pages still have a translation
  const total = s.pages.length;
  const cur = s.pages.find((p) => p.status === "running"); // the page being translated right now
  if (s.running) setStarting(false); // the run has really begun
  rowEls.forEach((r, i) => r.classList.toggle("translating", s.pages[i]?.status === "running")); // drives the page overlays
  // one message fixed in the middle of the window, so it is seen wherever the user has scrolled to
  $("now-translating").hidden = !cur;
  if (cur) $("now-text").textContent = `正在翻譯第 ${cur.n} 頁…`;
  for (const p of s.pages) {
    const sec = rightSections[p.n - 1];
    if (!sec) continue;
    const b = sec.querySelector(".badge");
    b.textContent = STATUS[p.status] || p.status;
    b.className = "badge " + p.status;
    b.title = p.error || "";
    sec.querySelector(".redo").disabled = s.running || isEditing(sec);
    sec.querySelector(".edit").disabled = s.running;
    sec.querySelector(".save").disabled = s.running;
    sec.querySelector(".badge.edited").hidden = !p.edited;
  }
  const err = s.pages.find((p) => p.status === "error");
  // the status bar follows the run: error > progress; once it is over the owner clears its own message
  if (err) { say(`第 ${err.n} 頁失敗：${err.error}`, "err"); statusOwns = true; }
  else if (s.running) { say(cur ? `正在翻譯第 ${cur.n} 頁…（已完成 ${done} / ${total}）` : "翻譯進行中…", "busy"); statusOwns = true; }
  else if (statusOwns && !starting) { statusOwns = false; say(""); }
  else refreshIdle();
  $("btn-run").hidden = s.running;
  $("btn-run").disabled = starting;
  $("btn-stop").hidden = !s.running;
  const remaining = s.pages.filter((p) => ["pending", "error"].includes(p.status)).length;
  // the top-bar buttons are icon-only: the label lives in the tooltip (data-tip)
  if (done === 0) setBtn("btn-run", "play", "開始翻譯");
  else if (remaining) setBtn("btn-run", "play", "繼續翻譯");
  else setBtn("btn-run", "refresh", "全部重譯");
  if (starting) setBtn("btn-run", null, "正在啟動翻譯…");
  $("btn-stale").hidden = !stale.length || s.running;
  setBtn("btn-stale", null, `重新翻譯受影響頁（${stale.length}）`);
  $("stale-count").textContent = stale.length;
  $("btn-gloss").disabled = s.running;
  $("btn-proj-delete").disabled = s.running; // a running translation must be stopped first
  // export only once everything is translated (pages made stale by a glossary edit still have their translation)
  const allDone = s.pages.length > 0 && s.pages.every((p) => ["done", "stale"].includes(p.status));
  $("btn-export").disabled = s.running || !allDone;
  setBtn("btn-export", null, allDone || s.running ? "匯出成 PDF／ePUB" : "匯出成 PDF／ePUB（全部翻譯完成後才能使用）");
}

let wasRunning = false;
function onEvent(s) {
  if (starting && !s.running && postDoneAt && Date.now() - postDoneAt > 3000) setStarting(false); // a very short run we never saw
  const justFinished = wasRunning && !s.running;
  if (justFinished) refreshProjects(pid);
  wasRunning = s.running;
  info = { ...info, ...s };
  applyStatus(s);
  if (justFinished && !s.pages.some((p) => p.status === "error")) {
    const left = s.pages.filter((p) => ["pending", "error"].includes(p.status)).length;
    const doneN = s.pages.length - left;
    say(left ? `翻譯已停止（已完成 ${doneN} / ${s.pages.length} 頁）` : `翻譯完成，共 ${s.pages.length} 頁，可以匯出了`, left ? "info" : "ok");
    statusOwns = false; // this one fades by itself
  }
  if (s.version !== lastVersion) {
    lastVersion = s.version;
    clearTimeout(reloadTimer);
    reloadTimer = setTimeout(async () => {
      await reloadAdoc();
      if (!s.running) info.glossary = (await (await api(`/api/projects/${pid}`)).json()).glossary;
    }, 300);
  }
}

// "starting": from pressing translate until the first page is reported as running (building the model client and
// connecting takes a moment). Without feedback that gap looks like nothing happened.
let starting = false, startingTimer = null, postDoneAt = 0;
function setStarting(on) {
  if (starting === on) return;
  starting = on;
  postDoneAt = 0;
  $("starting").hidden = !on;
  $("btn-run").classList.toggle("loading", on);
  clearTimeout(startingTimer);
  if (on) startingTimer = setTimeout(() => { setStarting(false); if (info) applyStatus(info); }, 30000); // never hang forever
  if (info) applyStatus(info);
}
async function startTranslate(pages) {
  say("正在啟動翻譯（連線到模型）…", "busy");
  statusOwns = true;
  setStarting(true);
  try {
    const r = await (await api(`/api/projects/${pid}/translate`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pages }) })).json();
    postDoneAt = Date.now(); // the server accepted the request; if nothing reports "running" soon the run was already over
    if (!r.pages || !r.pages.length) setStarting(false); // nothing to translate
  } catch (err) { setStarting(false); statusOwns = false; say(err.message); if (err.message.includes("金鑰")) openSettings(); }
}
const jumpToTranslating = () => { // click "translating page N…" (the middle message or the status bar) to go to that page
  const cur = info && info.pages.find((p) => p.status === "running");
  if (cur) goPage(cur.n);
};
$("now-translating").onclick = jumpToTranslating;
$("sb-text").onclick = () => { if (sbKind === "busy") jumpToTranslating(); };
$("btn-run").onclick = () => {
  const hasTodo = info.pages.some((p) => ["pending", "error"].includes(p.status));
  startTranslate(hasTodo ? "pending" : "all");
};
$("btn-stale").onclick = () => startTranslate("stale");
$("btn-stop").onclick = () => api(`/api/projects/${pid}/stop`, { method: "POST" });

// ---------------------------------------------------------------- export (PDF / ePUB)
// The page renders the whole AsciiDoc with Asciidoctor.js (as the viewer does) and splits the HTML into chapters
// (one per top-level section) of well-formed XHTML; the server lays them out (export.py). A desktop window then asks
// where to save (pywebview dialog); a browser just downloads.
function exportChapters(adoc, title, mathMode) {
  const html = adocToHtml(adoc, mathMode, "");
  const doc = new DOMParser().parseFromString(`<div id="x">${html}</div>`, "text/html");
  const ser = new XMLSerializer();
  const wrap = (nodes) => {
    const d = doc.createElement("div");
    nodes.forEach((n) => d.appendChild(n.cloneNode(true)));
    return ser.serializeToString(d);
  };
  const chapters = [];
  let loose = [];
  const flush = () => { if (loose.length) chapters.push({ title: chapters.length ? title : "前言", xhtml: wrap(loose) }); loose = []; };
  for (const el of doc.getElementById("x").children) {
    if (el.classList.contains("sect1")) {
      flush();
      const h = el.querySelector("h2");
      chapters.push({ title: (h && h.textContent.trim()) || title, xhtml: wrap([el]) });
    } else loose.push(el);
  }
  flush();
  return chapters;
}
async function saveBlob(blob, filename) {
  const desk = window.pywebview && window.pywebview.api;
  if (desk && desk.save_file) {
    const b64 = await new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result).split(",")[1]);
      r.onerror = reject;
      r.readAsDataURL(blob);
    });
    return desk.save_file(filename, b64); // path, or null when the user cancelled
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  return filename;
}
const exportDlg = $("export-dialog");
const translatedCount = () => (info ? info.pages.filter((p) => ["done", "stale"].includes(p.status)).length : 0);
$("btn-export").onclick = () => {
  const n = translatedCount(), total = info.pages.length;
  $("export-sub").textContent = `共 ${total} 頁`;
  const notes = [];
  if (n < total) notes.push(`尚有 ${total - n} 頁未翻譯，匯出內容只含已翻譯的頁面。`); // e.g. a stale reply from another window
  if (window.pdftranHasUnsaved && window.pdftranHasUnsaved()) notes.push("有尚未儲存的編輯，匯出不包含這些修改。");
  $("export-note").textContent = notes.join(" ");
  $("export-pdf").disabled = $("export-epub").disabled = $("export-adoc").disabled = false;
  exportDlg.showModal();
};
$("export-cancel").onclick = () => exportDlg.close();
async function doExport(fmt) {
  const buttons = [$("export-pdf"), $("export-epub"), $("export-adoc")];
  buttons.forEach((b) => (b.disabled = true));
  $("export-note").textContent = fmt === "adoc" ? "" : "產生中…（頁數多時需要一點時間）";
  try {
    const title = (info.source_name || pid).replace(/\.pdf$/i, "");
    const adoc = await (await api(`/api/projects/${pid}/adoc`)).text();
    let blob, ext = fmt, label = fmt === "adoc" ? "AsciiDoc" : fmt.toUpperCase();
    if (fmt === "adoc" && info.images > 0) { // the .adoc refers to images/…: ship both in a zip
      blob = await (await api(`/api/projects/${pid}/adoc-bundle`)).blob();
      ext = "zip"; label = "AsciiDoc（含 images 資料夾的 zip）";
    } else if (fmt === "adoc") blob = new Blob([adoc], { type: "text/plain;charset=utf-8" }); // the project's own .adoc, as is
    else {
      const chapters = exportChapters(adoc, title, fmt === "epub" ? "mathml" : "text"); // ePUB: MathML; PDF: the TeX source
      const r = await api(`/api/projects/${pid}/export/${fmt}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title, chapters }),
      });
      blob = await r.blob();
    }
    const saved = await saveBlob(blob, `${title.replace(/[\\/:*?"<>|]/g, "_")}.${ext}`);
    if (saved) { exportDlg.close(); say(`已匯出成 ${label}：${saved}`, "ok"); }
    else $("export-note").textContent = "";
  } catch (err) {
    $("export-note").textContent = `匯出失敗：${err.message}`;
  } finally { buttons.forEach((b) => (b.disabled = false)); }
}
$("export-pdf").onclick = () => doExport("pdf");
$("export-epub").onclick = () => doExport("epub");
$("export-adoc").onclick = () => doExport("adoc");

// ---------------------------------------------------------------- glossary dialog
const dlg = $("gloss-dialog");
function glossRow(t = {}) {
  const tr = document.createElement("tr");
  tr._first = t.first_page || 0;
  tr.innerHTML = `<td><input type="text" class="s"></td><td><input type="text" class="t"></td>
    <td><input type="text" class="n"></td><td><input type="checkbox" class="l"></td><td><button class="d" title="刪除">✕</button></td>`;
  tr.querySelector(".s").value = t.source || "";
  tr.querySelector(".t").value = t.target || "";
  tr.querySelector(".n").value = t.note || "";
  tr.querySelector(".l").checked = !!t.locked;
  tr.querySelector(".d").onclick = () => tr.remove();
  return tr;
}
$("btn-gloss").onclick = async () => {
  info.glossary = (await (await api(`/api/projects/${pid}`)).json()).glossary;
  const body = dlg.querySelector("tbody");
  body.innerHTML = "";
  info.glossary.forEach((t) => body.appendChild(glossRow(t)));
  dlg.showModal();
};
$("gloss-add").onclick = () => dlg.querySelector("tbody").appendChild(glossRow());
$("gloss-cancel").onclick = () => dlg.close();
$("gloss-save").onclick = async () => {
  const terms = [...dlg.querySelectorAll("tbody tr")].map((tr) => ({
    source: tr.querySelector(".s").value, target: tr.querySelector(".t").value,
    note: tr.querySelector(".n").value, locked: tr.querySelector(".l").checked, first_page: tr._first,
  }));
  try {
    const res = await (await api(`/api/projects/${pid}/glossary`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(terms) })).json();
    info.glossary = res.glossary;
    dlg.close();
    info = { ...info, ...(await (await api(`/api/projects/${pid}`)).json()) };
    applyStatus(info);
    say(res.stale.length ? `術語表已儲存；${res.stale.length} 頁含修改的詞，已標為「需重譯」，可按橘色按鈕重新翻譯` : "術語表已儲存", res.stale.length ? "info" : "ok");
  } catch (err) { say(err.message); }
};

// ---------------------------------------------------------------- settings (API key / model)
const sdlg = $("settings-dialog");
let settings = {};
const KEY_LS = "pdftran.apiKey";

// ---- translation font size (stored in settings.json: the desktop app's port changes on every launch, so localStorage would not survive)
const FS_MIN = 11, FS_MAX = 28, FS_DEFAULT = 14;
function showFontSize(n) {
  document.documentElement.style.setProperty("--tr-font", n + "px");
  document.documentElement.style.setProperty("--img-scale", String(1.3 * n / FS_DEFAULT)); // figures grow with the text
  $("fs-val").textContent = n;
  $("fs-down").disabled = n <= FS_MIN;
  $("fs-up").disabled = n >= FS_MAX;
}
let fontSize = FS_DEFAULT, fontSaveTimer = null;
function setFontSize(n) {
  fontSize = Math.min(FS_MAX, Math.max(FS_MIN, n));
  showFontSize(fontSize);
  clearTimeout(fontSaveTimer); // clicking several times in a row saves once
  fontSaveTimer = setTimeout(() => api("/api/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ font_size: fontSize }) }).catch(() => {}), 400);
}
$("fs-down").onclick = () => setFontSize(fontSize - 1);
$("fs-up").onclick = () => setFontSize(fontSize + 1);
$("fs-val").onclick = () => setFontSize(FS_DEFAULT);

// ---- figure / table zoom sliders (on top of the font size; stored in settings.json like the font size)
const zooms = { image_zoom: { range: "zoom-img", out: "zoom-img-val", css: "--img-zoom" }, table_zoom: { range: "zoom-tbl", out: "zoom-tbl-val", css: "--tbl-zoom" } };
let zoomSaveTimer = null;
function showZoom2(key, v) {
  const z = zooms[key];
  $(z.range).value = v;
  $(z.out).textContent = Math.round(v * 100) + "%";
  document.documentElement.style.setProperty(z.css, String(v));
}
for (const [key, z] of Object.entries(zooms)) {
  $(z.range).oninput = () => {
    const v = Number($(z.range).value);
    showZoom2(key, v);
    clearTimeout(zoomSaveTimer);
    zoomSaveTimer = setTimeout(() => api("/api/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ [key]: v }) }).catch(() => {}), 400);
  };
  $(z.out).onclick = () => { $(z.range).value = 1; $(z.range).dispatchEvent(new Event("input")); };
}

// ---- "attach the whole page picture" (off by default): a toggle next to the translation buttons, saved at once
function showImages(on) {
  const b = $("btn-images");
  b.setAttribute("aria-pressed", on ? "true" : "false");
  setBtn("btn-images", null, on
    ? "附上整頁畫面：開啟中（每頁約多 2,000 token，點一下關閉）"
    : "附上整頁畫面：關閉（開啟後模型會看到每頁畫面，表格與排版較準，但較貴、較慢）");
}
$("btn-images").onclick = async () => {
  const on = $("btn-images").getAttribute("aria-pressed") !== "true";
  showImages(on); // optimistic; put it back if saving fails
  try {
    await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ page_images: on }) });
    settings.page_images = on;
    say(on ? "已開啟「附上整頁畫面」：下次翻譯起，每頁會連同畫面一起送給模型" : "已關閉「附上整頁畫面」", "info");
  } catch (err) { showImages(!on); say(err.message); }
};

async function loadSettings() {
  settings = await (await api("/api/settings")).json();
  showImages(!!settings.page_images);
  fontSize = settings.font_size || FS_DEFAULT;
  showFontSize(fontSize);
  showZoom2("image_zoom", settings.image_zoom || 1);
  showZoom2("table_zoom", settings.table_zoom || 1);
  const ks = $("key-state");
  // a small status dot on the settings icon: green = ready, red = no API key
  if (settings.demo) { ks.className = "dot ok"; setBtn("btn-settings", null, "API 金鑰（示範模式，不呼叫 API）"); }
  else if (settings.has_key) { ks.className = "dot ok"; setBtn("btn-settings", null, "API 金鑰：已設定"); }
  else { ks.className = "dot missing"; setBtn("btn-settings", null, "API 金鑰：尚未設定"); }
}
async function saveSettings(body) {
  settings = await (await api("/api/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
  await loadSettings();
}
// ---- the model list: asked from the API with the key (the typed one, so a new key is checked before it is saved)
const CUSTOM = "__custom";
let modelsSeq = 0, modelsTimer = null;
const modelValue = () => (!$("model-select").hidden && $("model-select").value !== CUSTOM ? $("model-select").value : $("set-model").value.trim());
function showModelHint(text, isError = false) {
  const el = $("model-hint");
  el.textContent = text;
  el.classList.toggle("err", isError);
}
function renderModels(list, current) {
  const sel = $("model-select"), input = $("set-model");
  sel.innerHTML = list.map((m) => `<option value="${m.id}">${m.name === m.id ? m.id : `${m.name}（${m.id}）`}</option>`).join("") +
    `<option value="${CUSTOM}">其他（手動輸入）…</option>`;
  const known = list.some((m) => m.id === current);
  sel.value = known ? current : CUSTOM;
  sel.hidden = false;
  input.hidden = known;
  if (!known) input.value = current || "";
}
async function loadModels() {
  const seq = ++modelsSeq;
  const typed = $("set-key").value.trim();
  if (!typed && !settings.has_key && !settings.demo) {
    $("model-select").hidden = true; $("set-model").hidden = false;
    showModelHint("輸入金鑰後會自動取得可用的模型清單。");
    return;
  }
  showModelHint("正在取得可用模型…");
  const current = modelValue() || settings.model;
  try {
    const r = await api("/api/models", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: typed }) });
    const data = await r.json();
    if (seq !== modelsSeq) return; // a newer request superseded this one
    renderModels(data.models, current);
    showModelHint(`這把金鑰可使用 ${data.models.length} 個模型。`);
  } catch (err) {
    if (seq !== modelsSeq) return;
    $("model-select").hidden = true; $("set-model").hidden = false;
    $("set-model").value = current || "";
    showModelHint(`${err.message}。仍可手動輸入模型名稱。`, true);
  }
}
$("model-select").onchange = () => {
  const custom = $("model-select").value === CUSTOM;
  $("set-model").hidden = !custom;
  if (custom) $("set-model").focus();
};
$("models-refresh").onclick = loadModels;
$("set-key").addEventListener("input", () => { // a pasted / typed key: look up its models once typing pauses
  clearTimeout(modelsTimer);
  if ($("set-key").value.trim().length >= 20) modelsTimer = setTimeout(loadModels, 700);
});

function openSettings() {
  $("set-key").value = "";
  $("set-model").value = settings.model || "";
  $("model-select").hidden = true; $("set-model").hidden = false;
  $("key-hint").textContent = settings.demo ? "目前為示範模式（PDFTRAN_FAKE），不會呼叫 API。"
    : settings.key_source === "ui" && settings.key_persisted ? "已儲存金鑰（留空表示不變更）。"
    : settings.key_source === "ui" ? "⚠ 找不到可用的憑證庫，金鑰只保存在這次執行的記憶體中，關閉後需重新輸入。"
    : settings.key_source === "env" ? "目前使用環境變數 ANTHROPIC_API_KEY（在此輸入可覆蓋）。"
    : "尚未設定金鑰。";
  showModelHint("");
  sdlg.showModal();
  loadModels();
}
$("btn-settings").onclick = openSettings;
$("settings-form").onsubmit = (e) => { e.preventDefault(); $("set-save").click(); };
$("set-cancel").onclick = () => sdlg.close();
$("set-clear").onclick = async () => { await saveSettings({ api_key: "" }); sdlg.close(); };
$("set-save").onclick = async () => {
  const key = $("set-key").value.trim(), body = { model: modelValue() };
  if (key) body.api_key = key;
  try { await saveSettings(body); sdlg.close(); say("設定已儲存", "ok"); } catch (err) { say(err.message); }
};
// ---------------------------------------------------------------- boot
(async () => {
  // one-time migration: an earlier version kept the key in the browser's localStorage
  const legacy = localStorage.getItem(KEY_LS);
  if (legacy) {
    try { await saveSettings({ api_key: legacy }); localStorage.removeItem(KEY_LS); } catch {}
  }
  await loadSettings();
  await refreshProjects();
  const opts = [...$("project").options].filter((o) => o.value);
  if (opts.length) { $("project").value = opts[0].value; await openProject(opts[0].value); }
})();


// ---------------------------------------------------------------- figures: scale with the text, click to zoom
document.addEventListener("load", (e) => { // `load` does not bubble: capture it
  const im = e.target;
  if (im.tagName === "IMG" && im.closest(".tr-body .imageblock")) im.style.setProperty("--w", im.naturalWidth + "px");
}, true);

const idlg = $("img-dialog"), ibig = $("img-big"), istage = $("img-stage");
let izoom = 1, ifit = 1;
function showZoom(z, keep) {
  izoom = Math.min(8, Math.max(0.1, z));
  ibig.style.width = (ibig.naturalWidth * izoom) + "px";
  $("img-pct").textContent = Math.round(izoom * 100 / ifit) + "%";
}
function fitZoom() {
  const w = istage.clientWidth - 24, h = istage.clientHeight - 24;
  ifit = Math.min(w / ibig.naturalWidth, h / ibig.naturalHeight) || 1;
  showZoom(ifit);
}
document.addEventListener("click", (e) => {
  const im = e.target;
  if (im.tagName !== "IMG" || !im.closest(".tr-body .imageblock")) return;
  ibig.onload = () => { idlg.showModal(); fitZoom(); };
  ibig.removeAttribute("style");
  ibig.src = im.src;
  if (ibig.complete && ibig.naturalWidth) ibig.onload();
});
$("img-in").onclick = () => showZoom(izoom * 1.25);
$("img-out").onclick = () => showZoom(izoom / 1.25);
$("img-pct").onclick = fitZoom;
$("img-close").onclick = () => idlg.close();
istage.addEventListener("wheel", (e) => { if (e.ctrlKey || e.metaKey) { e.preventDefault(); showZoom(izoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15)); } }, { passive: false });
idlg.addEventListener("click", (e) => { if (e.target === idlg) idlg.close(); });
let drag = null;
istage.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY, l: istage.scrollLeft, t: istage.scrollTop }; istage.setPointerCapture(e.pointerId); });
istage.addEventListener("pointermove", (e) => { if (drag) { istage.scrollLeft = drag.l - (e.clientX - drag.x); istage.scrollTop = drag.t - (e.clientY - drag.y); } });
istage.addEventListener("pointerup", () => { drag = null; });






