import * as pdfjsLib from "./vendor/pdf.min.mjs";
import { GEditor, normalize } from "./gedit.js";
import { alertBox, confirmBox, keyLabel, showMenu } from "./ui.js";
pdfjsLib.GlobalWorkerOptions.workerSrc = "./vendor/pdf.worker.min.mjs";

const $ = (id) => document.getElementById(id);
const rows = $("rows");
const asciidoctor = window.Asciidoctor();

// ---- AsciiDoc -> HTML, with LaTeX maths. Asciidoctor.js only wraps formulas (\( … \) inline, \[ … \] as blocks, from
// latexmath:[…], stem:[…] and [latexmath] blocks); KaTeX (vendor/katex, offline) draws them. Code stays untouched.
const unescapeHtml = (s) => s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#8203;/g, "").replace(/&amp;/g, "&");
const escapeHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
/** mode: "html" = KaTeX drawing (preview), "mathml" = MathML (ePUB), "text" = the TeX source in <code> (PDF, which can't draw maths). */
function renderMath(html, mode = "html", mathImg = null) {
  if (!/\\[(\[]/.test(html)) return html;
  const one = (src, display, whole) => {
    const tex = unescapeHtml(src).trim();
    if (mode === "img" && mathImg) return mathImg(tex, display); // PDF: a picture of the formula (see exportMath)
    if (mode === "text") return display ? `<p><code class="math">${escapeHtml(tex)}</code></p>` : `<code class="math">${escapeHtml(tex)}</code>`;
    if (!window.katex) return whole;
    try {
      const out = window.katex.renderToString(tex, { displayMode: display, throwOnError: false, output: mode === "mathml" ? "mathml" : "html" });
      if (mode !== "html") return out;
      // the preview keeps the TeX source and a download button (SVG, see "formulas" below) with each formula
      return `<span class="mathwrap${display ? " display" : ""}" data-tex="${escapeHtml(tex).replace(/"/g, "&quot;")}">${out}` +
        `<button type="button" class="math-save" title="${t("math_save")}" aria-label="${t("math_save")}"><svg class="ic"><use href="#i-download"/></svg></button></span>`;
    } catch { return whole; }
  };
  return html.split(/(<pre[\s\S]*?<\/pre>|<code[\s\S]*?<\/code>)/).map((part, i) => (i % 2 ? part : part
    .replace(/\\\[([\s\S]*?)\\\]/g, (m, s) => one(s, true, m))
    .replace(/\\\(([\s\S]*?)\\\)/g, (m, s) => one(s, false, m)))).join("");
}
// imagesdir: where `image::images/x.png[]` points to. The viewer serves a project's pictures from the API; exports
// pass "" so the references stay relative (`images/x.png`) and the server packs the files itself.
// Syntax colouring (highlight.js, vendor/hljs, offline) for `[source,lang]` blocks, in the preview and in the exports; a block
// without a language, or with one highlight.js does not know, stays plain (no guessing).
function highlightCode(html) {
  if (!window.hljs) return html;
  return html.replace(/<code class="language-([\w+#-]+)" data-lang="[^"]*">([\s\S]*?)<\/code>/g, (m, lang, body) => {
    if (!window.hljs.getLanguage(lang)) return m;
    try {
      const out = window.hljs.highlight(unescapeHtml(body), { language: lang, ignoreIllegals: true }).value;
      return `<code class="language-${lang} hljs" data-lang="${lang}">${out}</code>`;
    } catch { return m; }
  });
}
const adocToHtml = (src, mode = "html", imagesdir = pid ? `/api/projects/${pid}` : "", mathImg = null) => {
  const html = asciidoctor.convert(src, { safe: "secure", standalone: false, attributes: { stem: "latexmath", imagesdir } });
  return renderMath(highlightCode(html), mode, mathImg); // exports are coloured too (the classes are styled by export.py)
};

// Footnotes: a page is converted on its own, so Asciidoctor numbers its footnotes from 1. The whole document numbers them
// in one run (as the exports do), so the preview adds the number of footnotes on the pages before.
const countFootnotes = (src) => (src.replace(/^(-{4,}|\.{4,})\n[\s\S]*?\n\1$/gm, "").match(/footnote:\[/g) || []).length; // not those in code blocks
const shiftFootnotes = (html, by) => (!by || !html.includes("footnote") ? html : html
  .replace(/(_footnote(?:ref|def)_)(\d+)/g, (m, a, n) => a + (+n + by))
  .replace(/(<a [^>]*class="footnote"[^>]*>)(\d+)(<\/a>)/g, (m, a, n, c) => a + (+n + by) + c)
  .replace(/(<div class="footnote"[^>]*>\s*<a [^>]*>)(\d+)(<\/a>)/g, (m, a, n, c) => a + (+n + by) + c));

const statusLabel = (s) => (["pending", "running", "done", "stale", "error"].includes(s) ? t("st_" + s) : s);

let pid = null, info = null, pdf = null, es = null;
let pdfCells = [], rightSections = [], rowEls = [];
let lastVersion = -1, reloadTimer = null;

const api = async (url, opts) => {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let detail = r.statusText;
    try { detail = (await r.json()).detail || detail; } catch {}
    const e = new Error(serverMsg(detail));
    e.raw = detail; // the backend's own (Chinese) text, for checks that must not depend on the UI language
    throw e;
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
  if (!info || !pid) return t("idle_ready");
  const done = info.pages.filter((p) => ["done", "stale"].includes(p.status)).length;
  return t("idle_proj", { name: (info.source_name || pid).replace(/\.pdf$/i, ""), done, total: info.pages.length });
}
const refreshIdle = () => { if (!sbKind) say(""); };
$("sb-close").onclick = () => say("");
/** Update an icon button: swap its icon and tooltip (and aria-label). */
function setBtn(id, icon, tip) {
  const b = $(id);
  b.dataset.tip = tip;
  b.setAttribute("aria-label", tip);
  if (icon) b.querySelector("use").setAttribute("href", "#i-" + icon);
  const l = b.querySelector(".mi-lbl");
  if (l) l.textContent = tip; // shown instead of the tooltip when the button lives in a panel
  if (typeof addKeyHint === "function") addKeyHint(id);
}
/** Menu labels of the buttons that sit in a panel = their tooltips. */
const syncMenuLabels = () => document.querySelectorAll(".ib .mi-lbl").forEach((l) => { l.textContent = l.parentElement.dataset.tip || ""; });

// ---------------------------------------------------------------- projects
async function refreshProjects(select) {
  const list = await (await api("/api/projects")).json();
  const sel = $("project");
  projectList = list;
  paintProjects(select);
}

let projectList = [];
function paintProjects(select) {
  const sel = $("project");
  const keep = select || sel.value;
  sel.innerHTML = `<option value="">${t("select_proj")}</option>` +
    projectList.map((p) => `<option value="${p.id}">${p.source_name}（${p.done}/${p.pages}）</option>`).join("");
  if (keep) sel.value = keep;
}

/** A message in the middle of the window for work the user waits for (the status bar alone is easy to miss); returns the function that removes it. */
function showWait(text, { cancel = null } = {}) {
  const el = document.createElement("div");
  el.className = "wait";
  el.setAttribute("role", "status");
  el.innerHTML = '<div class="wait-card"><div class="wait-row"><div class="wait-spin"></div><div class="wait-text"></div></div>'
    + '<div class="wait-bar" hidden><i></i></div><div class="wait-actions" hidden><button type="button" class="wait-cancel"></button></div></div>';
  document.body.appendChild(el);
  // the card covers the window: C or Esc presses Cancel (not while a field behind it has the keys)
  const onKey = (e) => {
    const btn = el.querySelector(".wait-cancel");
    if (e.isComposing || e.ctrlKey || e.altKey || e.metaKey || e.target.closest?.("input, textarea, [contenteditable]")) return;
    if ((e.key === "Escape" || e.code === "KeyC") && !el.querySelector(".wait-actions").hidden && !btn.disabled) { e.preventDefault(); btn.click(); }
  };
  document.addEventListener("keydown", onKey);
  const done = () => { el.remove(); document.removeEventListener("keydown", onKey); };
  /** Change the message while it is shown; `pct` (0..100) also fills the bar (without it the bar is hidden). */
  done.set = (s, pct = null) => {
    el.querySelector(".wait-text").textContent = s;
    const bar = el.querySelector(".wait-bar");
    bar.hidden = pct == null;
    if (pct != null) bar.firstChild.style.width = `${Math.max(0, Math.min(100, pct))}%`;
  };
  done.set(text);
  done.cancelled = false; // true once the user pressed the cancel button
  if (cancel) {
    const btn = el.querySelector(".wait-cancel");
    keyLabel(btn, t("cancel"), "C");
    el.querySelector(".wait-actions").hidden = false;
    btn.onclick = () => { done.cancelled = true; btn.disabled = true; cancel(); };
  }
  return done;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
class Cancel extends Error {} // thrown where work stops because the user pressed the cancel button of a wait card
/** Export work: the export dialog gives way to the wait card (a modal dialog would cover it) and comes back if the file is not saved. */
function exportWait(text, cancel = null) {
  exportDlg.close();
  const done = showWait(text, { cancel });
  done.back = (note = "") => { done(); $("export-note").textContent = note; exportDlg.showModal(); };
  return done;
}

$("project").onchange = (e) => e.target.value && openProject(e.target.value);

$("upload").onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) await uploadPdf(f);
};
async function uploadPdf(f) {
  say(t("uploading"), "busy");
  const done = showWait(t("uploading")); // only while the file goes to the program; reading it goes on in the background, see #preparing
  try {
    const r = await api(`/api/projects?name=${encodeURIComponent(f.name)}`, { method: "PUT", body: f });
    const s = await r.json();
    await refreshProjects(s.id);
    await openProject(s.id); // the PDF is on screen now; its text and pictures are still being read
    if (!s.preparing) say(t("opened", { name: f.name, n: s.pages.length }), "ok");
  } catch (err) {
    done();
    say(err.message);
    await alertBox(err.message); // a status-bar message is easy to miss: the PDF was refused, say so in a box
  } finally { done(); }
}

// ---- project import / export / removal (the top bar). "Export project" is a whole-project backup (.zip with the
// source PDF, translation, glossary and progress); it is not the translation export (PDF / ePUB / AsciiDoc) of the
// translation column.
const projTitle = () => (info.source_name || pid).replace(/\.pdf$/i, "");
const safeName = (s) => s.replace(/[\\/:*?"<>|]/g, "_");
$("import-file").onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) await importProject(f);
};
async function importProject(f) {
  say(t("importing"), "busy");
  const done = showWait(t("importing"));
  try {
    const s = await (await api("/api/projects/import", { method: "POST", body: f })).json();
    await refreshProjects(s.id);
    await openProject(s.id);
    say(t("imported", { name: s.source_name, n: s.pages.length }), "ok");
  } catch (err) {
    done();
    say(t("import_fail", { err: err.message }));
    await alertBox(t("import_fail", { err: err.message }));
  } finally { done(); }
}

// ---- drag a PDF (a new project) or a project backup (.zip) into the window
{
  const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  let depth = 0;
  window.addEventListener("dragenter", (e) => { if (hasFiles(e)) { depth++; document.body.dataset.drop = t("drop_hint"); document.body.classList.add("dropping"); } });
  window.addEventListener("dragleave", (e) => { if (hasFiles(e) && --depth <= 0) { depth = 0; document.body.classList.remove("dropping"); } });
  window.addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } }); // (without this the window would open the file itself)
  window.addEventListener("drop", async (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0; document.body.classList.remove("dropping");
    const f = [...e.dataTransfer.files].find((x) => /\.(pdf|zip)$/i.test(x.name));
    if (!f) return say(t("drop_unsupported"));
    if (window.pdftranHasUnsaved && window.pdftranHasUnsaved() && !(await askDiscard())) return;
    await (/\.zip$/i.test(f.name) ? importProject(f) : uploadPdf(f));
  });
}
$("btn-proj-export").onclick = async () => {
  if (!pid) return;
  say(t("packing"), "busy");
  try {
    const blob = await (await api(`/api/projects/${pid}/archive`)).blob();
    const saved = await saveBlob(blob, `${safeName(projTitle())}.pdftran.zip`);
    say(saved ? t("proj_exported", { path: saved }) : "", "ok");
  } catch (err) { say(t("proj_export_fail", { err: err.message })); }
};
$("btn-proj-delete").onclick = async () => {
  if (!pid) return;
  const name = projTitle();
  if (!(await confirmBox(t("confirm_remove", { name }), { ok: t("btn_delete"), okKey: "D", danger: true }))) return;
  try {
    await api(`/api/projects/${pid}`, { method: "DELETE" });
    closeProject();
    await refreshProjects();
    say(t("removed", { name }), "ok");
  } catch (err) { say(t("remove_fail", { err: err.message })); }
};
/** Back to the empty state (no project open). */
function closeProject() {
  if (es) es.close();
  es = null; pid = null; info = null; pdf = null;
  $("preparing").hidden = true; // (the reading card belongs to the project that was open)
  $("holder").append($("tools"), $("pager"), $("fontctl"), $("zoomctl"), $("btn-export")); // rescue them before the header is wiped
  rows.innerHTML = '<div class="empty" data-i18n="empty_open"></div>';
  applyStaticI18n();
  pdfCells = []; rightSections = []; rowEls = [];
  statusOwns = false;
  $("project").value = "";
  for (const id of ["btn-run", "btn-gloss", "btn-export", "btn-proj-export", "btn-proj-delete", "btn-figure"]) $(id).disabled = true;
  setFigureMode(false);
  say("");
}

const mark = (name) => performance.mark("open:" + name); // (timings of opening a project: performance.getEntriesByType("mark"))
/** Bring an older project up to date (the server scans the PDF again for pictures) behind a card with the real progress and a cancel
 *  button; cancelling leaves the project as it was (it is asked again the next time). Returns how many pictures were added. */
async function upgradeProject(id) {
  const post = (path) => api(`/api/projects/${id}/${path}`, { method: "POST" }).then((r) => r.json());
  const wait = showWait(t("project_updating", { pct: 0 }), { cancel: () => post("upgrade/cancel").catch(() => {}) });
  try {
    let job = await post("upgrade");
    while (job.state === "running") {
      wait.set(t("project_updating", { pct: job.pct }), job.pct);
      await sleep(250);
      job = await (await api(`/api/projects/${id}/upgrade`)).json();
    }
    return job.state === "done" ? job.changed : 0;
  } catch (err) {
    console.warn("the project could not be updated:", err);
    return 0;
  } finally { wait(); }
}

async function openProject(id) {
  mark("start");
  savePref({ last_project: id }); // remembered for the next start
  if (es) es.close();
  pid = id;
  // the PDF and the translation are asked for at once with the summary (one after the other they add up)
  const docTask = pdfjsLib.getDocument({ url: `/api/projects/${id}/pdf`, wasmUrl: "./vendor/pdfjs-wasm/" }).promise;
  let adocTask = api(`/api/projects/${id}/adoc`).then((r) => r.text());
  docTask.catch(() => {}); adocTask.catch(() => {});
  info = await (await api(`/api/projects/${id}`)).json();
  if (info.legacy) { // made by an older version: its pictures are found again first (the translation gets them), with a progress card
    const changed = await upgradeProject(id);
    info = await (await api(`/api/projects/${id}`)).json();
    info.upgraded = changed;
    adocTask = api(`/api/projects/${id}/adoc`).then((r) => r.text());
    adocTask.catch(() => {});
  }
  $("btn-proj-export").disabled = false;
  $("btn-proj-delete").disabled = info.running;
  lastVersion = -1;
  wasPreparing = !!info.preparing;
  mark("summary");
  $("btn-gloss").disabled = false;
  pdf = await docTask;
  mark("document");
  await buildRows();
  mark("rows");
  await attachPdf();
  mark("pdf");
  await reloadAdoc(await adocTask);
  mark("adoc");
  applyStatus(info);
  updatePager();
  es = new EventSource(`/api/projects/${id}/events`);
  es.onmessage = (ev) => onEvent(JSON.parse(ev.data));
  const sk = info.skipped || {}, skipped = (sk.small || 0) + (sk.inline || 0) + (sk.repeated || 0);
  if (info.upgraded) say(t("upgraded", { n: info.upgraded }), "info");
  else if (skipped) say(t("skipped_images", { n: skipped, small: sk.small || 0, inline: sk.inline || 0, repeated: sk.repeated || 0 }), "info"); // what was left out on purpose
}

/** The semi-transparent "this page is being translated" overlay (hidden unless its row has .translating). */
// (the label "translating page N" is not here: one fixed message in the middle of the window says it, see #now-translating)
const busyHtml = () => '<div class="busy" aria-hidden="true"><div class="scan"></div></div>';

// ---------------------------------------------------------------- rows: one page = one row (PDF | translation)
let renderObserver = null, viewObserver = null;
async function buildRows() {
  $("holder").append($("tools"), $("pager"), $("fontctl"), $("zoomctl"), $("btn-export")); // rescue them before the old header is wiped
  rows.innerHTML = '<div class="rows-head"><div class="hcell"><span data-i18n="hd_src"></span></div><div class="hcell"><span data-i18n="hd_tr"></span></div></div>';
  const hcells = rows.querySelectorAll('.hcell');
  hcells[0].append($("tools"), $("pager")); // translation tools and page navigation belong to the PDF column
  hcells[1].append($("fontctl"), $("zoomctl"), $("btn-export")); // font size and export belong to the translation column (progress lives in the status bar)
  pdfCells = []; rightSections = []; rowEls = [];
  if (renderObserver) renderObserver.disconnect();
  renderObserver = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) renderPdfPage(en.target);
  }, { root: rows, rootMargin: "600px 0px" });

  if (viewObserver) viewObserver.disconnect();
  viewObserver = new IntersectionObserver((entries) => { // the translation of a page is only converted to HTML once it is near the window
    for (const en of entries) { en.target._near = en.isIntersecting; if (en.isIntersecting) { renderView(en.target); flushSourceMarks(+en.target.dataset.page); } }
  }, { root: rows, rootMargin: "800px 0px" });

  for (const p of info.pages) {
    const row = document.createElement("div");
    row.className = "row";
    row.dataset.page = p.n;

    const src = document.createElement("div");
    src.className = "cell src";
    const pdfDiv = document.createElement("div");
    pdfDiv.className = "pdf-page";
    pdfDiv.dataset.page = p.n;
    pdfDiv.innerHTML = `<span class="page-label" data-n="${p.n}">${t("page_label", { n: p.n })}</span>` + busyHtml();
    pdfDiv._n = p.n;
    const layer = document.createElement("div"); // frames of the figures marked by hand; takes the mouse in figure mode
    layer.className = "mfig-layer";
    pdfDiv.appendChild(layer);
    pdfDiv._layer = layer;
    pdfDiv._why = document.createElement("div"); // marker-pen boxes over the words a "needs retranslation" reason names
    pdfDiv._why.className = "why-layer";
    pdfDiv.appendChild(pdfDiv._why);
    attachFigureDraw(layer, p.n);
    src.appendChild(pdfDiv);

    const sec = document.createElement("div");
    sec.className = "cell tr-page";
    sec.dataset.page = p.n;
    sec.innerHTML = `<div class="tr-inner"><div class="tr-head">
      <span class="bwrap"><span class="badge" tabindex="0"></span><div class="why-pop" role="tooltip"></div></span><span class="badge edited" hidden data-i18n="badge_edited" data-i18n-attr="title:badge_edited_tip"></span>
      <span class="actions view-actions"><button class="edit" data-i18n="edit" data-i18n-attr="title:edit_tip"></button>
        <button class="redo" data-i18n="redo" data-i18n-attr="title:redo_tip"></button></span>
      <span class="actions edit-actions">
        <span class="fmt"><button data-fmt="bold" data-i18n-attr="title:fmt_bold"><b>B</b></button><button data-fmt="italic" data-i18n-attr="title:fmt_italic"><i>I</i></button><button data-fmt="code" data-i18n-attr="title:fmt_code">&lt;/&gt;</button><button data-fmt="link" data-i18n-attr="title:fmt_link">🔗</button></span>
        <button class="mode" data-i18n="mode_src" data-i18n-attr="title:mode_tip"></button>
        <button class="save primary" data-i18n="save" data-i18n-attr="title:save_tip"></button><button class="cancel" data-i18n="cancel"></button></span></div>
      <div class="tr-body"><div class="view"></div>
        <div class="gedit"></div>
        <textarea class="editor" spellcheck="false"></textarea>
        <div class="editor-hint" data-i18n-html="editor_hint"></div></div></div>`;
    sec.querySelector(".tr-inner").insertAdjacentHTML("beforeend", busyHtml()); // translating-now overlay (shown by .row.translating)
    sec.querySelector(".redo").onclick = async () => {
      const edited = info.pages[p.n - 1]?.edited;
      if (edited && !(await confirmBox(t("confirm_redo_edited"), { ok: t("btn_redo_ok"), okKey: "R", danger: true }))) return;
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
    viewObserver.observe(sec);
    rowEls.push(row); pdfCells.push(pdfDiv); rightSections.push(sec);
  }
  applyStaticI18n(); // the page cards and the header were written as empty templates
}

/** Hand the loaded PDF to the rows. Asking pdf.js for all 1220 pages of a book takes seconds, and each page would have
 * to be measured: the first page's size is used for every row at first, and a page is fetched (and its row corrected if
 * it is a different size) when it comes near the window, see renderPdfPage. */
async function attachPdf() {
  const base = (await pdf.getPage(1)).getViewport({ scale: 1 });
  for (const div of pdfCells) { div._doc = pdf; div._base = { w: base.width, h: base.height }; }
  sizePdfCells();
  for (const div of pdfCells) renderObserver.observe(div);
}

/** (Re)compute PDF canvas sizes from the current column width and re-render lazily. */
function fitPdfCell(div, width) {
  div._scale = width / div._base.w;
  div.style.width = width + "px";
  div.style.height = div._base.h * div._scale + "px";
  div.closest(".row").style.setProperty("--row-h", div.style.height); // what an unlaid-out row stands for (see .row in the style sheet)
}
function sizePdfCells() {
  if (!pdfCells.length || !pdfCells[0]._base) return; // (no PDF yet)
  const width = pdfCells[0].parentElement.clientWidth;
  for (const div of pdfCells) {
    fitPdfCell(div, width);
    if (div._rendered) { // drawn at the old size: draw it again (a page that was never drawn is drawn when it comes near)
      div._rendered = false;
      div.querySelector("canvas")?.remove();
      renderObserver.unobserve(div);
      renderObserver.observe(div);
    }
  }
}

async function renderPdfPage(div) {
  if (div._rendered) return;
  div._rendered = true;
  const doc = div._doc;
  const page = div._page ??= await doc.getPage(div._n);
  const view = page.getViewport({ scale: 1 });
  if (Math.abs(view.width - div._base.w) > 0.5 || Math.abs(view.height - div._base.h) > 0.5) { // not the size of page 1
    div._base = { w: view.width, h: view.height };
    fitPdfCell(div, div.parentElement.clientWidth);
  }
  const dpr = window.devicePixelRatio || 1;
  const vp = page.getViewport({ scale: div._scale * dpr });
  const canvas = document.createElement("canvas");
  canvas.width = vp.width; canvas.height = vp.height;
  div.prepend(canvas);
  await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
}

// ---------------------------------------------------------------- figures marked by hand
// Figure mode: drag a frame on a source page; the server saves that part of the page as a picture and puts it into the
// page's source and translation. Frames are sent as shares of the page (0..1, top left), so zoom and column width do not matter.
let figureMode = false, drawing = null;
function setFigureMode(on) {
  figureMode = on && !!pid && !(info && info.running);
  if (!figureMode) cancelDrawing();
  document.body.classList.toggle("figure-mode", figureMode);
  $("btn-figure").setAttribute("aria-pressed", figureMode ? "true" : "false");
  setBtn("btn-figure", null, t(figureMode ? "fig_on" : "fig_off"));
}
$("btn-figure").onclick = () => { setFigureMode(!figureMode); if (figureMode) say(t("fig_on_msg"), "info"); };
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !figureMode) return;
  if (drawing) cancelDrawing(); else setFigureMode(false);
});
function cancelDrawing() {
  if (drawing) drawing.band.remove();
  drawing = null;
}
function attachFigureDraw(layer, n) {
  const point = (e) => {
    const r = layer.getBoundingClientRect(); // (read again: the page may have scrolled while dragging)
    const clamp = (v) => Math.min(1, Math.max(0, v));
    return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height), w: r.width, h: r.height };
  };
  const paint = (a, b) => {
    const x0 = Math.min(a.x, b.x), x1 = Math.max(a.x, b.x), y0 = Math.min(a.y, b.y), y1 = Math.max(a.y, b.y);
    Object.assign(drawing.band.style, { left: x0 * 100 + "%", top: y0 * 100 + "%", width: (x1 - x0) * 100 + "%", height: (y1 - y0) * 100 + "%" });
    return [x0, y0, x1, y1];
  };
  layer.addEventListener("pointerdown", (e) => {
    if (!figureMode || e.button !== 0 || e.target.closest(".mfig-box .x")) return;
    cancelDrawing();
    const band = document.createElement("div");
    band.className = "mfig-draw";
    layer.appendChild(band);
    drawing = { n, band, start: point(e) };
    layer.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  layer.addEventListener("pointermove", (e) => { if (drawing && drawing.band.parentElement === layer) paint(drawing.start, point(e)); });
  layer.addEventListener("pointerup", (e) => {
    if (!drawing || drawing.band.parentElement !== layer) return;
    const end = point(e), rect = paint(drawing.start, end);
    const tiny = (rect[2] - rect[0]) * end.w < 12 || (rect[3] - rect[1]) * end.h < 12; // a click, not a frame
    cancelDrawing();
    if (!tiny) submitFigure(n, rect);
  });
  layer.addEventListener("pointercancel", cancelDrawing);
}
async function refreshInfo() {
  // after something the user just did: show it now (the page list with its frames, then the translation) instead of waiting
  // for the delayed reload an event would schedule; the event that follows carries the same version and is not a reason to reload
  const s = await (await api(`/api/projects/${pid}`)).json();
  info = { ...info, ...s };
  applyStatus(s);
  lastVersion = s.version;
  await reloadAdoc();
}
async function submitFigure(n, rect) {
  try {
    const res = await (await api(`/api/projects/${pid}/pages/${n}/figures`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rect }) })).json();
    await refreshInfo();
    say(t(res.translated ? "fig_added_tr" : "fig_added", { n }), "ok");
  } catch (err) { say(err.message); }
}
async function deleteFigure(n, name) {
  if (!(await confirmBox(t("fig_confirm_delete"), { ok: t("btn_delete"), okKey: "D", danger: true }))) return;
  try {
    await api(`/api/projects/${pid}/pages/${n}/figures/${encodeURIComponent(name)}`, { method: "DELETE" });
    await refreshInfo();
    say(t("fig_deleted", { n }), "ok");
  } catch (err) { say(err.message); }
}
/** Draw the frames of the marked figures (again only where a page's list changed). */
function paintFigures(s) {
  for (const p of s.pages) {
    const layer = pdfCells[p.n - 1]?._layer;
    if (!layer) continue;
    const sig = JSON.stringify(p.manual || []);
    if (layer._sig === sig) continue;
    layer._sig = sig;
    layer.querySelectorAll(".mfig-box").forEach((el) => el.remove());
    for (const f of p.manual || []) {
      const [x0, y0, x1, y1] = f.frac;
      const box = document.createElement("div");
      box.className = "mfig-box";
      Object.assign(box.style, { left: x0 * 100 + "%", top: y0 * 100 + "%", width: (x1 - x0) * 100 + "%", height: (y1 - y0) * 100 + "%" });
      const x = document.createElement("button");
      x.type = "button"; x.className = "x"; x.textContent = "✕";
      x.title = t("fig_delete");
      x.setAttribute("aria-label", t("fig_delete"));
      x.onclick = (ev) => { ev.stopPropagation(); deleteFigure(p.n, f.name); };
      box.appendChild(x);
      layer.appendChild(box);
    }
  }
}

/** Top bar layout. The project list's right edge lines up with the right edge of the PDF pane (the rows grid: padding 12,
 * two columns, gap). The project tools follow it; if they do not fit before the "…" button they move into the » panel. */
const topbar = $("topbar");
function layoutTop() {
  const sel = $("project"), pt = $("projtools"), wrap = $("over-wrap");
  if (pt.parentElement !== topbar) sel.after(pt); // start from "everything inline"
  wrap.hidden = true;
  const gap = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--col-gap")) || 22;
  const r = rows.getBoundingClientRect();
  const paneRight = r.left + 12 + (rows.clientWidth - 24 - gap) / 2;
  const want = Math.max(120, Math.round(paneRight - sel.getBoundingClientRect().left));
  sel.style.width = want + "px";
  const limit = $("more-wrap").getBoundingClientRect().left - 8;
  if (sel.offsetWidth < want - 1 || pt.getBoundingClientRect().right > limit) { // not enough room: collapse
    wrap.hidden = false;
    $("over-panel").append(pt);
  } else closePanels();
}
function closePanels() {
  for (const k of ["over", "more"]) { $(k + "-panel").hidden = true; $(k + "-btn").setAttribute("aria-expanded", "false"); }
}
for (const k of ["over", "more"]) {
  $(k + "-btn").onclick = () => {
    const open = $(k + "-panel").hidden;
    closePanels();
    $(k + "-panel").hidden = !open;
    $(k + "-btn").setAttribute("aria-expanded", String(open));
  };
}
document.addEventListener("click", (e) => { if (!e.target.closest(".pop")) closePanels(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePanels(); });
// choosing something that opens a dialog / file picker closes the panel; the language and theme buttons keep it open
$("over-panel").addEventListener("click", () => setTimeout(closePanels, 0));
$("btn-settings").addEventListener("click", closePanels);
new ResizeObserver(layoutTop).observe(topbar);
new ResizeObserver(layoutTop).observe(rows);
layoutTop();

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(sizePdfCells, 250);
});

/** Show a page's translation, if it is near the window and its text changed since it was last shown. Converting all
 * 372 pages of a book to HTML (formulas, code colouring) takes seconds, so a page is converted when it comes near. */
function renderView(sec) {
  const key = sec._src + "\u0000" + (sec._fn || 0); // the footnote numbers depend on the pages before this one
  if (isEditing(sec) || !sec._near || sec._src === undefined || sec._shown === key) return; // never overwrite what the user is typing
  sec._shown = key;
  const view = sec.querySelector(".view");
  if (sec._src) view.innerHTML = shiftFootnotes(adocToHtml(sec._src), sec._fn || 0);
  else view.innerHTML = `<div class="placeholder" data-i18n="placeholder">${t("placeholder")}</div>`;
  markView(sec);
}

/** The same words on the PDF page: the backend finds where they are, only for pages near the window. */
function markSource(n, terms) {
  const cell = pdfCells[n - 1];
  if (!cell?._why) return;
  cell._why.replaceChildren();
  cell._whyTerms = terms;
  cell._whyDone = false;
  if (rightSections[n - 1]?._near) flushSourceMarks(n);
}
async function flushSourceMarks(n) {
  const cell = pdfCells[n - 1];
  if (!cell?._why || cell._whyDone || !cell._whyTerms?.length) return;
  cell._whyDone = true;
  const terms = cell._whyTerms, id = pid;
  try {
    const boxes = await (await api(`/api/projects/${id}/pages/${n}/find?` + terms.map((w) => "q=" + encodeURIComponent(w)).join("&"))).json();
    if (pid !== id || cell._whyTerms !== terms) return; // another project / another reason came in meanwhile
    for (const b of boxes) {
      const d = document.createElement("div");
      d.className = "why-box";
      d.style.cssText = `left:${b.x * 100}%;top:${b.y * 100}%;width:${b.w * 100}%;height:${b.h * 100}%`;
      cell._why.appendChild(d);
    }
  } catch { cell._whyDone = false; }
}
/** Highlight (marker pen) the words that a page's "needs retranslation" reason names: sec._marks, filled from the status. */
function markView(sec) {
  const view = sec.querySelector(".view");
  view.querySelectorAll("mark.why-mark").forEach((m) => m.replaceWith(document.createTextNode(m.textContent)));
  view.normalize();
  const words = [...new Set(sec._marks || [])].filter((w) => w.trim().length >= 2).sort((a, b) => b.length - a.length);
  if (!words.length) return;
  const rx = new RegExp(words.map((w) => {
    const e = w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return (/^[A-Za-z0-9]/.test(w) ? "(?<![A-Za-z0-9])" : "") + e + (/[A-Za-z0-9]$/.test(w) ? "(?![A-Za-z0-9])" : "");
  }).join("|"), "gi");
  const walker = document.createTreeWalker(view, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement.closest("pre, .mathwrap, svg, mark") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) nodes.push(n);
  for (const node of nodes) {
    const text = node.nodeValue;
    rx.lastIndex = 0;
    let last = 0, m, frag = null;
    while ((m = rx.exec(text))) {
      frag ??= document.createDocumentFragment();
      frag.append(text.slice(last, m.index));
      const mk = document.createElement("mark");
      mk.className = "why-mark";
      mk.textContent = m[0];
      frag.append(mk);
      last = m.index + m[0].length;
    }
    if (frag) { frag.append(text.slice(last)); node.replaceWith(frag); }
  }
}
async function reloadAdoc(fetched) {
  if (!pid) return;
  const text = fetched ?? await (await api(`/api/projects/${pid}/adoc`)).text();
  const parts = text.split(/^\/\/ @page (\d+)\s*$/m); // [header, n, body, n, body ...]
  const byPage = {};
  for (let i = 1; i < parts.length; i += 2) byPage[+parts[i]] = parts[i + 1].trim();
  let notes = 0; // footnotes on the pages before: a page's own footnotes go on from there, as in the whole document
  for (const sec of rightSections) {
    sec._src = byPage[+sec.dataset.page] ?? "";
    sec._fn = notes;
    notes += countFootnotes(sec._src);
    renderView(sec);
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
    setMode(sec, "mode_src");
    sec._ge.focusBlock(0);
  } catch (err) { say(err.message); }
}
const setMode = (sec, key) => { const b = sec.querySelector(".mode"); b.dataset.i18n = key; b.textContent = t(key); };
function toggleMode(sec) {
  const ed = sec.querySelector(".editor");
  if (inSource(sec)) { // source -> graphical (re-parse what the user typed)
    sec._ge = new GEditor(sec.querySelector(".gedit"), ed.value, toHtml);
    sec.classList.remove("src-mode");
    setMode(sec, "mode_src");
  } else { // graphical -> source
    ed.value = sec._ge.getText();
    sec.classList.add("src-mode");
    setMode(sec, "mode_gfx");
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
    say(t("saved_page", { n }), "ok");
  } catch (err) { say(err.message); }
}
async function cancelEdit(sec) {
  if (isDirty(sec) && !(await askDiscard())) return;
  leaveEdit(sec);
  reloadAdoc();
}
/** "Discard the unsaved changes?" as a dialog with access keys (D discards, E goes on editing). */
const askDiscard = () => confirmBox(t("discard_edit"), { ok: t("btn_discard"), okKey: "D", cancel: t("btn_keep"), cancelKey: "E", danger: true });
// read by desktop.js (the frameless window asks before closing with unsaved edits)
window.pdftranHasUnsaved = () => rightSections.some(isDirty);
window.pdftranAskClose = () => confirmBox(t("unsaved_close"), { ok: t("btn_close_win"), okKey: "W", danger: true });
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
  $("pg-pre").textContent = t("pg_pre");
  $("pg-post").textContent = t("pg_post", { total });
  const inp = $("pg-input");
  inp.style.width = (String(total).length + 2) + "ch";
  if (document.activeElement !== inp) inp.value = n; // never overwrite what is being typed
  rowEls.forEach((r, i) => r.classList.toggle("active", i + 1 === n));
}
rows.addEventListener("scroll", () => requestAnimationFrame(updatePager));
// type a page number into the pager and press Enter (out-of-range numbers are clamped; anything else is ignored)
$("pg-input").addEventListener("focus", (e) => e.target.select());
$("pg-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    const n = parseInt(e.target.value, 10);
    if (Number.isFinite(n)) goPage(n);
    e.target.blur();
  } else if (e.key === "Escape") e.target.blur();
});
$("pg-input").addEventListener("blur", updatePager); // put the real current page back
$("pg-prev").onclick = () => goPage(currentPage() - 1);
$("pg-next").onclick = () => goPage(currentPage() + 1);
document.addEventListener("keydown", (e) => {
  if (e.target.closest("input, textarea, select, dialog") || e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.key === "PageDown") { e.preventDefault(); goPage(currentPage() + 1); }
  else if (e.key === "PageUp") { e.preventDefault(); goPage(currentPage() - 1); }
  else if (e.key === "Home") { e.preventDefault(); goPage(1); }
  else if (e.key === "End") { e.preventDefault(); goPage(rowEls.length); }
});

// ---------------------------------------------------------------- keyboard shortcuts (codes, so the IME / layout does not matter)
// Windows / Linux: Alt + letter, Ctrl + / Ctrl − for the text size. macOS: Command + letter (Option + letter types symbols), Command + / −.
const MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
const ALT_KEYS = { KeyO: "upload", KeyR: "run", KeyT: "btn-stale", KeyG: "btn-gloss", KeyE: "btn-export", KeyI: "btn-images",
  KeyF: "btn-figure", KeyK: "btn-settings", KeyP: "project", KeyN: "pg-input", KeyD: "edit-page" };
if (MAC) ALT_KEYS.Comma = "btn-settings"; // the Mac way to open settings
/** The shortcut shown after a button's tooltip: element id -> letter ("+" / "−" with the text-size modifier). */
const KEY_HINTS = { upload: "O", "btn-run": "R", "btn-stop": "R", "btn-stale": "T", "btn-gloss": "G", "btn-export": "E",
  "btn-images": "I", "btn-figure": "F", "btn-settings": MAC ? "," : "K", project: "P", "pg-input": "N", "fs-up": "+", "fs-down": "−" };
const hintText = (id) => { const k = KEY_HINTS[id]; return (id.startsWith("fs-") ? (MAC ? "⌘" : "Ctrl+") : (MAC ? "⌘" : "Alt+")) + k; };
/** Append the shortcut to the tooltip (and the menu label) of a button; safe to call again. */
function addKeyHint(id) {
  const el = $(id);
  const host = id === "upload" ? el?.parentElement : el;
  if (!host || !KEY_HINTS[id]) return;
  const hint = hintText(id);
  const attr = id === "pg-input" ? "title" : id === "project" ? "aria-label" : "data-tip";
  const cur = host.getAttribute(attr) || "";
  if (cur && !cur.endsWith(` (${hint})`)) host.setAttribute(attr, `${cur} (${hint})`);
  const k = KEY_HINTS[id];
  host.setAttribute("aria-keyshortcuts", (id.startsWith("fs-") ? (MAC ? "Meta+" : "Control+") : (MAC ? "Meta+" : "Alt+")) + (k === "+" ? "Plus" : k === "−" ? "Minus" : k === "," ? "Comma" : k));
  const l = host.querySelector?.(".mi-lbl");
  if (l && host.dataset.tip) l.textContent = host.dataset.tip;
}
/** The zoom window's keys, shown in its buttons' tooltips (Ctrl + / Ctrl − / Ctrl 0; ⌘ on a Mac). */
const IMG_KEYS = { "img-in": "+", "img-out": "−", "img-pct": "0" };
function addKeyHints() {
  Object.keys(KEY_HINTS).forEach(addKeyHint);
  for (const [id, k] of Object.entries(IMG_KEYS)) {
    const b = $(id), hint = ` (${MAC ? "⌘" : "Ctrl+"}${k})`;
    if (b && !b.title.endsWith(hint)) b.title += hint;
  }
  addAccessKeys();
}
window.addKeyHints = addKeyHints; // i18n.js calls it (typeof check) after it has written the static texts
const press = (id) => { const b = $(id); if (b && !b.disabled && !b.hidden) b.click(); };

// Access keys (Windows / Linux only, macOS has no such convention): Alt + the underlined letter of a dialog button.
const ACCESS = { "gloss-add": "A", "gloss-cancel": "C", "gloss-save": "S", "set-clear": "R", "set-cancel": "C", "set-save": "S",
  "export-pdf": "P", "export-epub": "E", "export-docx": "W", "export-adoc": "A", "export-images": "I", "export-math": "M", "export-cancel": "C",
  "export-font-default": "D", "export-tpl-pick": "T", "export-tpl-clear": "R" };
// Fields: Alt + the letter jumps into the field; the letter is marked in the label text (id of the field -> [letter, the label's text element]).
const ACCESS_FIELDS = { // [letter, the label's text element, always write "(F)" after the text]
  "export-font": ["F", () => document.querySelector('label[for="export-font"]'), true], // ("PDF 文字大小": the F of PDF would be misleading)
  "set-key": ["K", () => $("set-key").closest("label")?.querySelector("span")],
  "model-select": ["M", () => $("model-select").closest(".field")?.querySelector(".lbl")],
};
function addAccessKeys() {
  if (MAC) return;
  for (const [id, key] of Object.entries(ACCESS)) {
    const b = $(id);
    if (!b) continue;
    const label = b.querySelector("strong") || b; // the export choices keep their description in a second element
    keyLabel(label, label.textContent, key);
  }
  for (const [id, [key, label, suffix]] of Object.entries(ACCESS_FIELDS)) {
    const el = label();
    if (el) keyLabel(el, el.textContent, key, suffix);
  }
}
// The keys themselves are handled here, in the dialog that is open. (The `accesskey` attribute is not used: the glossary, the settings
// and the export dialog share letters, and the browser takes the first element in the page, which is in a dialog that is closed.)
document.addEventListener("keydown", (e) => {
  if (MAC || e.isComposing || e.repeat || !e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const open = [...document.querySelectorAll("dialog[open]")].pop();
  if (!open) return;
  for (const [id, key] of Object.entries(ACCESS)) {
    const b = $(id);
    if (b && open.contains(b) && e.code === "Key" + key && !b.disabled && !b.hidden) { e.preventDefault(); b.click(); return; }
  }
  for (const [id, [key]] of Object.entries(ACCESS_FIELDS)) {
    const f = $(id);
    if (f && open.contains(f) && e.code === "Key" + key && !f.disabled) {
      e.preventDefault();
      f.focus();
      if (f.tagName === "SELECT") { try { f.showPicker(); } catch {} } // a list opens its choices
      return;
    }
  }
});
document.addEventListener("keydown", (e) => {
  if (e.isComposing || (e.repeat && !e.ctrlKey && !e.metaKey)) return;
  if (document.querySelector("dialog[open]")) return; // a dialog has its own keys (Esc closes it, access keys work)
  const letterMod = MAC ? e.metaKey && !e.ctrlKey && !e.altKey : e.altKey && !e.ctrlKey && !e.metaKey;
  const sizeMod = MAC ? e.metaKey && !e.ctrlKey && !e.altKey : e.ctrlKey && !e.altKey && !e.metaKey;
  if (sizeMod && !e.target.closest("textarea, .gedit, [contenteditable]")) { // text size
    if (e.key === "=" || e.key === "+") { e.preventDefault(); press("fs-up"); return; }
    if (e.key === "-" || e.key === "_") { e.preventDefault(); press("fs-down"); return; }
  }
  if (!letterMod) return;
  const what = ALT_KEYS[e.code];
  if (!what) return;
  e.preventDefault();
  const sec = () => rightSections[currentPage() - 1];
  if (what === "upload") $("upload").click();
  else if (what === "run") {
    if (e.shiftKey) { const b = sec()?.querySelector(".redo"); if (b && !b.disabled) b.click(); } // with Shift: this page again
    else if (!$("btn-stop").hidden) press("btn-stop"); else press("btn-run");
  } else if (what === "edit-page") { const b = sec()?.querySelector(".edit"); if (b && !b.disabled) b.click(); }
  else if (what === "project") { $("project").focus(); try { $("project").showPicker?.(); } catch {} }
  else if (what === "pg-input") { if (!$("pager").hidden) $("pg-input").focus(); }
  else press(what);
});

// ---------------------------------------------------------------- status / events
let statusOwns = false; // the status bar currently shows a message applyStatus put there
function applyStatus(s) {
  const prep = s.preparing; // the PDF is open but its text and pictures are still being read
  $("preparing").hidden = !prep;
  if (prep) {
    $("prep-text").textContent = t("preparing", { pct: prep.pct, n: prep.pages });
    $("prep-fill").style.width = prep.pct + "%";
  }
  const stale = s.pages.filter((p) => p.status === "stale");
  const done = s.pages.filter((p) => p.status === "done").length + stale.length; // stale pages still have a translation
  const total = s.pages.length;
  const cur = s.pages.find((p) => p.status === "running"); // the page being translated right now
  if (s.running) setStarting(false); // the run has really begun
  rowEls.forEach((r, i) => r.classList.toggle("translating", s.pages[i]?.status === "running")); // drives the page overlays
  // one message fixed in the middle of the window, so it is seen wherever the user has scrolled to
  $("now-translating").hidden = !cur;
  if (cur) $("now-text").textContent = t("running_page", { n: cur.n });
  for (const p of s.pages) {
    const sec = rightSections[p.n - 1];
    if (!sec) continue;
    const b = sec.querySelector(".badge");
    b.textContent = statusLabel(p.status);
    b.className = "badge " + p.status;
    b.title = p.error || "";
    const key = p.status === "stale" ? JSON.stringify((p.why || []).map((w) => [w.terms, w.old])) : "";
    if (sec._markKey !== key) {  // the reason changed: highlight the words it names
      sec._markKey = key;
      sec._marks = p.status === "stale" ? (p.why || []).flatMap((w) => [...(w.terms || []), ...(w.old || [])]) : [];
      if (sec._shown !== undefined && !isEditing(sec)) markView(sec);
      markSource(p.n, p.status === "stale" ? (p.why || []).flatMap((w) => w.terms || []) : []);
    }
    const why = b.nextElementSibling;
    why.replaceChildren();
    b.parentElement.classList.toggle("has-why", p.status === "stale");
    if (p.status === "stale") {
      const h = document.createElement("b"); h.textContent = t("why_title"); why.append(h);
      const ul = document.createElement("ul");
      for (const w of p.why?.length ? p.why : [{ k: "unknown" }]) {
        const li = document.createElement("li");
        li.textContent = t("why_" + w.k, { page: w.page, terms: (w.terms || []).join(t("why_sep")) });
        ul.append(li);
      }
      why.append(ul);
    }
    sec.querySelector(".redo").disabled = s.running || !!prep || isEditing(sec);
    sec.querySelector(".edit").disabled = s.running || !!prep;
    sec.querySelector(".save").disabled = s.running || !!prep;
    sec.querySelector(".badge.edited").hidden = !p.edited;
  }
  const err = s.pages.find((p) => p.status === "error");
  // the status bar follows the run: error > progress; once it is over the owner clears its own message
  if (err) { say(t("page_failed", { n: err.n, err: serverMsg(err.error) }), "err"); statusOwns = true; }
  else if (prep) { say(t("preparing", { pct: prep.pct, n: prep.pages }), "busy"); statusOwns = true; }
  else if (s.running) { say(cur ? t("running_page_n", { n: cur.n, done, total }) : t("running"), "busy"); statusOwns = true; }
  else if (statusOwns && !starting) { statusOwns = false; say(""); }
  else refreshIdle();
  $("btn-run").hidden = s.running;
  $("btn-run").disabled = starting || !!prep;
  $("btn-proj-export").disabled = !!prep;
  $("btn-stop").hidden = !s.running;
  const remaining = s.pages.filter((p) => ["pending", "error"].includes(p.status)).length;
  // the top-bar buttons are icon-only: the label lives in the tooltip (data-tip)
  if (done === 0) setBtn("btn-run", "play", t("run_start"));
  else if (remaining) setBtn("btn-run", "play", t("run_resume"));
  else setBtn("btn-run", "refresh", t("run_all"));
  if (starting) setBtn("btn-run", null, t("run_starting"));
  $("btn-stale").hidden = !stale.length || s.running;
  setBtn("btn-stale", null, t("stale_tip_n", { n: stale.length }));
  $("stale-count").textContent = stale.length;
  $("btn-gloss").disabled = s.running || !!prep;
  $("btn-figure").disabled = s.running || !!prep || !pid; // marking changes the page's source: not while it is being translated
  if (s.running && figureMode) setFigureMode(false);
  paintFigures(s);
  $("btn-proj-delete").disabled = s.running || !!prep; // a running translation must be stopped first (reading a PDF is cancelled with its own button)
  // export only once everything is translated (pages made stale by a glossary edit still have their translation)
  const allDone = s.pages.length > 0 && s.pages.every((p) => ["done", "stale"].includes(p.status));
  $("btn-export").disabled = s.running || !allDone;
  setBtn("btn-export", null, t(allDone || s.running ? "export_tip" : "export_tip_wait"));
}

let wasRunning = false, wasPreparing = false;
async function stopPreparing(message, kind) { // leave a project that will not be finished (cancelled / unreadable)
  const id = pid;
  wasPreparing = false;
  closeProject();
  await api(`/api/projects/${id}`, { method: "DELETE" }).catch(() => {});
  await refreshProjects();
  say(message, kind);
  if (kind === "err") await alertBox(message);
}
$("prep-cancel").onclick = async () => {
  $("prep-cancel").disabled = true;
  await api(`/api/projects/${pid}/prepare/cancel`, { method: "POST" }).catch(() => {});
  $("prep-cancel").disabled = false;
  await stopPreparing(t("upload_cancelled"), "info");
};
function onEvent(s) {
  if (s.prepare_error) { stopPreparing(serverMsg(s.prepare_error), "err"); return; }
  const justPrepared = wasPreparing && !s.preparing; // reading the PDF has just finished
  wasPreparing = !!s.preparing;
  if (justPrepared) {
    refreshProjects(pid);
    const sk = s.skipped || {}, skipped = (sk.small || 0) + (sk.inline || 0) + (sk.repeated || 0);
    say(skipped ? t("skipped_images", { n: skipped, small: sk.small || 0, inline: sk.inline || 0, repeated: sk.repeated || 0 }) : t("opened", { name: projTitle() + ".pdf", n: s.pages.length }), skipped ? "info" : "ok");
    statusOwns = false;
  }
  if (starting && !s.running && postDoneAt && Date.now() - postDoneAt > 3000) setStarting(false); // a very short run we never saw
  const justFinished = wasRunning && !s.running;
  if (justFinished) refreshProjects(pid);
  wasRunning = s.running;
  info = { ...info, ...s };
  applyStatus(s);
  if (justFinished && !s.pages.some((p) => p.status === "error")) {
    const left = s.pages.filter((p) => ["pending", "error"].includes(p.status)).length;
    const doneN = s.pages.length - left;
    say(left ? t("stopped", { done: doneN, total: s.pages.length }) : t("finished", { n: s.pages.length }), left ? "info" : "ok");
    statusOwns = false; // this one fades by itself
  }
  if (s.version !== lastVersion) {
    lastVersion = s.version;
    if (s.preparing) return; // (the progress reports are not changes of the translation)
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
  if (info.legacy) { // an older project is brought up to date first (its pictures), on a card with the progress; cancelling stops here
    await upgradeProject(pid);
    await openProject(pid); // (the translation and the pictures have changed)
    if (info.legacy) { say(t("update_needed"), "info"); return; }
  }
  say(t("starting_busy"), "busy");
  statusOwns = true;
  setStarting(true);
  try {
    const r = await (await api(`/api/projects/${pid}/translate`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pages }) })).json();
    postDoneAt = Date.now(); // the server accepted the request; if nothing reports "running" soon the run was already over
    if (!r.pages || !r.pages.length) setStarting(false); // nothing to translate
  } catch (err) { setStarting(false); statusOwns = false; say(err.message); if ((err.raw || err.message).includes("金鑰")) openSettings(); }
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
function exportChapters(adoc, title, mathMode, mathImg = null, pageMarks = false) {
  // pageMarks (Word): the `// @page N` comments vanish in the HTML, so each becomes an anchor `pdftran-pN` on the block that follows
  // it; the Word export reads the source page of a figure or of program code from it
  if (pageMarks) adoc = adoc.replace(/^\/\/ @page (\d+)[ \t]*$/gm, "[[pdftran-p$1]]");
  const html = adocToHtml(adoc, mathMode, "", mathImg);
  const doc = new DOMParser().parseFromString(`<div id="x">${html}</div>`, "text/html");
  const ser = new XMLSerializer();
  const wrap = (nodes) => {
    const d = doc.createElement("div");
    nodes.forEach((n) => d.appendChild(n.cloneNode(true)));
    return ser.serializeToString(d);
  };
  const chapters = [];
  let loose = [];
  const flush = () => { if (loose.length) chapters.push({ title: chapters.length ? title : t("foreword"), xhtml: wrap(loose) }); loose = []; };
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
let mathAvailable = false; // the translation has formulas (decided when the export window opens)
const translatedCount = () => (info ? info.pages.filter((p) => ["done", "stale"].includes(p.status)).length : 0);
$("btn-export").onclick = () => {
  const n = translatedCount(), total = info.pages.length;
  $("export-sub").textContent = t("export_sub", { n: total });
  const notes = [];
  if (n < total) notes.push(t("export_untranslated", { n: total - n })); // e.g. a stale reply from another window
  if (window.pdftranHasUnsaved && window.pdftranHasUnsaved()) notes.push(t("export_unsaved"));
  $("export-note").textContent = notes.join(" ");
  $("export-pdf").disabled = $("export-epub").disabled = $("export-docx").disabled = $("export-adoc").disabled = false;
  $("export-images").disabled = !(info.images > 0);
  showDocxTemplate();
  mathAvailable = false;
  $("export-math").disabled = true; // enabled once the translation is known to have formulas
  api(`/api/projects/${pid}/adoc`).then((r) => r.text()).then((x) => {
    mathAvailable = /latexmath|stem:\[|\[stem\]/.test(x);
    $("export-math").disabled = !mathAvailable;
  }).catch(() => {});
  showPdfFont(settings.pdf_font_pt || PDF_FONT_DEFAULT);
  exportDlg.showModal();
};
$("export-cancel").onclick = () => exportDlg.close();

// ---- text size of the exported PDF (stored in settings.json, like the viewer's font size; the server clamps it)
const PDF_FONT_DEFAULT = 12; // PDF_FONT_PT in export.py; the server also sends it as settings.pdf_font_default
const pdfFontDefault = () => settings.pdf_font_default || PDF_FONT_DEFAULT;
const pdfFontRange = () => settings.pdf_font_range || [8, 20];
function showPdfFont(pt) {
  $("export-font").value = pt;
  const d = pdfFontDefault();
  $("export-font-default").disabled = pt === d;
  $("export-font-default").title = t("export_font_default_tip", { pt: d });
}
/** The size typed in the export window (a number within the range, else the saved one). */
function pdfFontPt() {
  const [lo, hi] = pdfFontRange(), v = parseFloat($("export-font").value);
  return Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : settings.pdf_font_pt || pdfFontDefault();
}
let pdfFontTimer = null;
function savePdfFont(pt) { // pt = null: back to the default
  settings.pdf_font_pt = pt;
  clearTimeout(pdfFontTimer);
  pdfFontTimer = setTimeout(() => api("/api/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pdf_font_pt: pt }) }).catch(() => {}), 400);
}
$("export-font").onchange = () => { const pt = pdfFontPt(); showPdfFont(pt); savePdfFont(pt === pdfFontDefault() ? null : pt); };
$("export-font").oninput = () => { $("export-font-default").disabled = pdfFontPt() === pdfFontDefault(); };
$("export-font-default").onclick = () => { showPdfFont(pdfFontDefault()); savePdfFont(null); };
// ---- the Word template of the Word export (a .docx / .dotx; the server keeps it in the data folder)
const DOCX_FONT_PT = 12; // the text size of 內文 in the template: formulas are drawn to fit it
function showDocxTemplate() {
  $("export-tpl-name").textContent = settings.docx_template || t("export_tpl_none");
  $("export-tpl-clear").disabled = !settings.docx_template;
}
$("export-tpl-pick").onclick = () => $("export-tpl-file").click();
$("export-tpl-file").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = ""; // the same file can be chosen again
  if (!file) return;
  try {
    const r = await (await api(`/api/docx-template?name=${encodeURIComponent(file.name)}`, { method: "PUT", body: await file.arrayBuffer() })).json();
    settings.docx_template = r.name;
    showDocxTemplate();
    $("export-note").textContent = r.missing.length ? t("export_tpl_missing", { name: r.name, list: r.missing.join("、") }) : t("export_tpl_saved", { name: r.name });
  } catch (err) { $("export-note").textContent = t("export_tpl_fail", { err: err.message }); }
};
$("export-tpl-clear").onclick = async () => {
  try {
    await api("/api/docx-template", { method: "DELETE" });
    settings.docx_template = null;
    showDocxTemplate();
    $("export-note").textContent = "";
  } catch (err) { $("export-note").textContent = t("export_tpl_fail", { err: err.message }); }
};
async function doExport(fmt) {
  const buttons = [$("export-pdf"), $("export-epub"), $("export-docx"), $("export-adoc")];
  buttons.forEach((b) => (b.disabled = true));
  $("export-note").textContent = "";
  let jobId = null;
  const stopJob = () => { if (jobId) api(`/api/export-jobs/${jobId}/cancel`, { method: "POST" }).catch(() => {}); };
  const wait = fmt === "adoc" ? null : exportWait(t("export_working"), stopJob);
  let waiting = !!wait;
  try {
    const title = (info.source_name || pid).replace(/\.pdf$/i, "");
    const adoc = await (await api(`/api/projects/${pid}/adoc`)).text();
    const fontPt = pdfFontPt();
    let blob, ext = fmt, label = fmt === "adoc" ? "AsciiDoc" : fmt === "docx" ? t("docx_label") : fmt.toUpperCase();
    if (fmt === "adoc" && info.images > 0) { // the .adoc refers to images/…: ship both in a zip
      blob = await (await api(`/api/projects/${pid}/adoc-bundle`)).blob();
      ext = "zip"; label = t("export_adoc_zip");
    } else if (fmt === "adoc") blob = new Blob([adoc], { type: "text/plain;charset=utf-8" }); // the project's own .adoc, as is
    else {
      // ePUB: MathML; PDF: pictures of the formulas (MathJax SVG, turned into PNG by the server), the TeX source if MathJax is not available
      let math = null, chapters;
      if (fmt === "pdf" || fmt === "docx") {
        try {
          math = await exportMath(adoc, (i, n) => {
            if (wait.cancelled) throw new Cancel();
            wait.set(t("export_formulas", { i, n }), Math.round((i / n) * 100));
          }, fmt === "docx" ? DOCX_FONT_PT : fontPt);
        } catch (err) {
          if (err instanceof Cancel) throw err;
          console.warn("formulas stay as TeX source in the PDF:", err);
        }
      }
      if (wait.cancelled) throw new Cancel();
      chapters = exportChapters(adoc, title, fmt === "epub" ? "mathml" : math ? "img" : "text", math?.img, fmt === "docx");
      // the layout runs on the server as a job: ask how far it is, and it can be stopped
      jobId = (await (await api(`/api/projects/${pid}/export/${fmt}/start`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title, chapters, math: math?.svgs, font_pt: fontPt }),
      })).json()).job;
      if (wait.cancelled) { stopJob(); throw new Cancel(); }
      for (;;) {
        const st = await (await api(`/api/export-jobs/${jobId}`)).json();
        if (st.state === "cancelled") throw new Cancel();
        if (st.state === "error") throw new Error(st.error);
        if (st.state === "done") break;
        const text = { pictures: "export_pictures", math: "export_math_pics", layout: "export_layout", docx: "export_docx", finish: fmt === "docx" ? null : "export_finish" }[st.phase];
        wait.set(text ? t(text, { pct: st.pct, pages: st.pages }) : t("export_working"), ["pictures", "math", "layout", "docx"].includes(st.phase) ? st.pct : null);
        await sleep(250);
      }
      blob = await (await api(`/api/export-jobs/${jobId}/file?fmt=${fmt}`)).blob();
    }
    if (waiting) { wait(); waiting = false; } // the file is ready: the card gives way to the save dialog
    const saved = await saveBlob(blob, `${title.replace(/[\\/:*?"<>|]/g, "_")}.${ext}`);
    if (saved) { exportDlg.close(); say(t("exported", { label, path: saved }), "ok"); }
    else if (wait) exportDlg.showModal(); // not saved (cancelled): back to the export dialog
    else $("export-note").textContent = "";
  } catch (err) {
    const note = err instanceof Cancel ? "" : t("export_fail", { err: err.message }); // cancelled: back to the dialog without a message
    if (waiting) { wait.back(note); waiting = false; }
    else $("export-note").textContent = note;
  } finally { buttons.forEach((b) => (b.disabled = false)); }
}
$("export-pdf").onclick = () => doExport("pdf");
$("export-epub").onclick = () => doExport("epub");
$("export-docx").onclick = () => doExport("docx");
$("export-adoc").onclick = () => doExport("adoc");
$("export-images").onclick = async () => {
  const buttons = [$("export-pdf"), $("export-epub"), $("export-docx"), $("export-adoc"), $("export-images"), $("export-math")];
  buttons.forEach((b) => (b.disabled = true));
  $("export-note").textContent = "";
  const wait = exportWait(t("export_working"));
  let waiting = true;
  try {
    const blob = await (await api(`/api/projects/${pid}/images-zip`)).blob();
    const title = (info.source_name || pid).replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_");
    wait(); waiting = false;
    const saved = await saveBlob(blob, `${title}-images.zip`);
    if (saved) { exportDlg.close(); say(t("exported", { label: t("img_zip_label"), path: saved }), "ok"); }
    else exportDlg.showModal();
  } catch (err) {
    const note = err instanceof Cancel ? "" : t("export_fail", { err: err.message });
    if (waiting) wait.back(note); else $("export-note").textContent = note;
  } finally { buttons.forEach((b) => (b.disabled = false)); $("export-images").disabled = !(info.images > 0); $("export-math").disabled = !mathAvailable; }
};

// ---- a single figure: a button on each figure of the translation, and one in the zoom window
async function saveFigure(src) {
  try {
    const name = decodeURIComponent(new URL(src, location.href).pathname.split("/").pop());
    const saved = await saveBlob(await (await api(src)).blob(), name);
    if (saved) say(t("exported", { label: t("img_label"), path: saved }), "ok");
  } catch (err) { say(t("export_fail", { err: err.message })); }
}
function decorateFigures(root) {
  root.querySelectorAll(".tr-body .imageblock").forEach((c) => {
    if (c.querySelector(".fig-save") || !c.querySelector("img")) return;
    const b = document.createElement("button");
    b.type = "button"; b.className = "fig-save"; b.title = t("fig_save"); b.setAttribute("aria-label", t("fig_save"));
    b.innerHTML = '<svg class="ic"><use href="#i-download"/></svg>';
    c.appendChild(b);
    for (const [cls, icon, key] of [["fig-up", "up", "fig_up"], ["fig-down", "down", "fig_down"]]) { // move the figure one block up / down
      const m = document.createElement("button");
      m.type = "button"; m.className = "fig-move " + cls; m.title = t(key); m.setAttribute("aria-label", t(key));
      m.innerHTML = `<svg class="ic"><use href="#i-${icon}"/></svg>`;
      c.appendChild(m);
    }
  });
}
const figureName = (img) => decodeURIComponent(new URL(img.getAttribute("src"), location.href).pathname.split("/").pop());
const moveFigure = (btn) => moveFigureBy(btn.parentElement, btn.classList.contains("fig-up") ? -1 : 1);
async function moveFigureBy(block, delta) {
  const sec = block.closest(".tr-page");
  try {
    await api(`/api/projects/${pid}/pages/${sec.dataset.page}/figures/${encodeURIComponent(figureName(block.querySelector("img")))}/move`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delta }) });
    await refreshInfo(); // the page list and, through the version, the translation
  } catch (err) { say(err.message); }
}
document.addEventListener("click", (e) => {
  const m = e.target.closest && e.target.closest(".fig-move");
  if (!m) return;
  e.stopPropagation();
  moveFigure(m);
});
document.addEventListener("click", (e) => {
  const b = e.target.closest && e.target.closest(".fig-save");
  if (!b) return;
  e.stopPropagation();
  saveFigure(b.parentElement.querySelector("img").getAttribute("src"));
});
new MutationObserver(() => decorateFigures(document)).observe($("rows"), { childList: true, subtree: true });
$("img-save").onclick = () => saveFigure(ibig.getAttribute("src"));

// ---- formulas as SVG. KaTeX draws the preview (HTML + fonts, which cannot be saved as a picture); the SVG comes from
// MathJax (vendor/mathjax, offline, loaded the first time it is needed), which turns the glyphs into paths so the file
// needs no fonts and opens in any editor.
let mathjaxReady = null;
function loadMathJax() {
  if (!mathjaxReady) mathjaxReady = new Promise((resolve, reject) => {
    window.MathJax = { startup: { typeset: false }, svg: { fontCache: "none" } };
    const s = document.createElement("script");
    s.src = "vendor/mathjax/tex-svg.js";
    s.onload = () => window.MathJax.startup.promise.then(() => resolve(window.MathJax), reject);
    s.onerror = () => { mathjaxReady = null; reject(new Error(t("math_load_fail"))); };
    document.head.appendChild(s);
  });
  return mathjaxReady;
}
/** The TeX as MathJax gets it. The bundled MathJax has no boldsymbol extension (it would be fetched from a server), so
 *  `\boldsymbol w` / `\boldsymbol{…}` become `\mathbfit{…}` (bold italic, as in the preview): without that the formula is drawn as a red error. */
const mjTex = (tex) => tex.replace(/\\(?:boldsymbol|bm)\s*(\{|\\[A-Za-z]+|[^\s{\\])/g, (m, a) => (a === "{" ? "\\mathbfit{" : `\\mathbfit{${a}}`));
/** MathJax draws what it cannot read as a red error box; such a formula is not used as a picture. */
function mathSvg(MJ, tex, display) {
  const out = MJ.tex2svg(mjTex(tex), { display });
  if (out.querySelector('[data-mml-node="merror"]')) throw new Error("tex");
  return out.querySelector("svg");
}
async function texToSvg(tex, display) {
  const MJ = await loadMathJax();
  const svg = mathSvg(MJ, tex, display);
  svg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  for (const k of ["width", "height"]) { // "3.2ex" -> px (editors rarely understand ex)
    const m = /^([\d.]+)ex$/.exec(svg.getAttribute(k) || "");
    if (m) svg.setAttribute(k, (parseFloat(m[1]) * 8).toFixed(2));
  }
  for (const k of ["style", "role", "focusable", "aria-hidden"]) svg.removeAttribute(k);
  const desc = document.createElementNS("http://www.w3.org/2000/svg", "desc");
  desc.textContent = tex; // the TeX source travels with the picture
  svg.insertBefore(desc, svg.firstChild);
  const text = new XMLSerializer().serializeToString(svg).replace(/currentColor/g, "#000000");
  return `<?xml version="1.0" encoding="UTF-8"?>\n${text}\n`;
}
const PDF_TEXT_WIDTH = 470; // the PDF's lines are about 483 pt wide
/** Every formula of the translation as a picture for the PDF: {svgs: {name: svg text}, img: (tex, display) => html for the page}.
 *  `fontPt`: the text size of the PDF; MathJax's ex is half an em, so a formula is drawn at fontPt / 2 points per ex. */
async function exportMath(adoc, onProgress = null, fontPt = PDF_FONT_DEFAULT) {
  const PT_PER_EX = fontPt / 2;
  const raw = asciidoctor.convert(adoc, { safe: "secure", standalone: false, attributes: { stem: "latexmath", imagesdir: "" } });
  const found = formulasOf(raw);
  if (!found.length) return null;
  const MJ = await loadMathJax();
  const svgs = {}, info = new Map();
  for (const [i, f] of found.entries()) {
    const key = (f.display ? "D" : "I") + f.tex;
    if (info.has(key)) continue;
    if (onProgress && i % 10 === 0) { onProgress(i + 1, found.length); await new Promise((r) => setTimeout(r)); } // keep the card moving
    try {
      const svg = mathSvg(MJ, f.tex, f.display);
      svg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      const ex = (v) => parseFloat(v) || 0;
      const w = ex(svg.getAttribute("width")), va = ex((svg.getAttribute("style") || "").replace(/.*vertical-align:\s*(-?[\d.]+)ex.*/, "$1"));
      for (const k of ["style", "role", "focusable", "aria-hidden"]) svg.removeAttribute(k);
      const name = "m" + String(info.size + 1).padStart(4, "0");
      svgs[name] = new XMLSerializer().serializeToString(svg).replace(/currentColor/g, "#000000");
      let width = w * PT_PER_EX;
      const scale = width > PDF_TEXT_WIDTH ? PDF_TEXT_WIDTH / width : 1; // a too wide formula shrinks to the page
      info.set(key, { name, width: width * scale, va: va * PT_PER_EX * scale });
    } catch { /* this formula stays as TeX source */ }
  }
  const img = (tex, display) => {
    const m = info.get((display ? "D" : "I") + tex);
    if (!m) return display ? `<p><code class="math">${escapeHtml(tex)}</code></p>` : `<code class="math">${escapeHtml(tex)}</code>`;
    const tag = `<img class="math" src="math/${m.name}.svg" width="${m.width.toFixed(1)}" alt="" style="vertical-align: ${m.va.toFixed(2)}pt"/>`;
    return display ? `<p class="mathdisp">${tag}</p>` : tag;
  };
  return { svgs, img };
}
const formulaName = (page, i) => `p${String(page).padStart(3, "0")}-eq${i}.svg`;
/** [{tex, display}] of an HTML string, in document order (same scan as renderMath: not inside <pre> / <code>). */
function formulasOf(html) {
  const out = [];
  html.split(/(<pre[\s\S]*?<\/pre>|<code[\s\S]*?<\/code>)/).forEach((part, i) => {
    if (i % 2) return;
    for (const m of part.matchAll(/\\\[([\s\S]*?)\\\]|\\\(([\s\S]*?)\\\)/g)) out.push({ tex: unescapeHtml(m[1] ?? m[2]).trim(), display: m[1] !== undefined });
  });
  return out;
}
async function saveFormula(w) {
  const sec = w.closest("[data-page]");
  const name = sec ? formulaName(sec.dataset.page, [...sec.querySelectorAll(".view .mathwrap")].indexOf(w) + 1) : "equation.svg";
  try {
    const saved = await saveBlob(new Blob([await texToSvg(w.dataset.tex, w.classList.contains("display"))], { type: "image/svg+xml" }), name);
    if (saved) say(t("exported", { label: t("math_label"), path: saved }), "ok");
  } catch (err) { say(t("export_fail", { err: err.message })); }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest && e.target.closest(".math-save");
  if (!b) return;
  e.stopPropagation();
  saveFormula(b.closest(".mathwrap"));
});
async function pageFormulas() { // every formula of the saved translation, named by page and order
  const text = await (await api(`/api/projects/${pid}/adoc`)).text();
  const parts = text.split(/^\/\/ @page (\d+)\s*$/m);
  const list = [];
  for (let i = 1; i < parts.length; i += 2) {
    const html = asciidoctor.convert(parts[i + 1], { safe: "secure", standalone: false, attributes: { stem: "latexmath" } });
    formulasOf(html).forEach((f, k) => list.push({ ...f, name: formulaName(parts[i], k + 1) }));
  }
  return list;
}
$("export-math").onclick = async () => {
  const buttons = [$("export-pdf"), $("export-epub"), $("export-docx"), $("export-adoc"), $("export-images"), $("export-math")];
  buttons.forEach((b) => (b.disabled = true));
  const wait = exportWait(t("export_working"), () => {}); // (the loop below sees `wait.cancelled`)
  let waiting = true;
  try {
    const list = await pageFormulas();
    if (!list.length) { wait.back(t("no_formulas")); waiting = false; return; }
    const files = [];
    for (const [i, f] of list.entries()) {
      if (wait.cancelled) throw new Cancel();
      wait.set(t("math_working", { i: i + 1, n: list.length }), Math.round((i / list.length) * 100));
      files.push({ name: f.name, svg: await texToSvg(f.tex, f.display) });
      if (i % 20 === 19) await sleep(0); // let the card repaint
    }
    const r = await api(`/api/projects/${pid}/formulas-zip`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ files }) });
    const title = (info.source_name || pid).replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_");
    const blob = await r.blob();
    wait(); waiting = false;
    const saved = await saveBlob(blob, `${title}-formulas.zip`);
    if (saved) { exportDlg.close(); say(t("exported", { label: t("math_zip_label"), path: saved }), "ok"); }
    else exportDlg.showModal();
  } catch (err) {
    const note = err instanceof Cancel ? "" : t("export_fail", { err: err.message });
    if (waiting) wait.back(note); else $("export-note").textContent = note;
  } finally { buttons.forEach((b) => (b.disabled = false)); $("export-images").disabled = !(info.images > 0); $("export-math").disabled = !mathAvailable; }
};

// ---------------------------------------------------------------- glossary dialog
const dlg = $("gloss-dialog");
function glossRow(term = {}) {
  const tr = document.createElement("tr");
  tr._first = term.first_page || 0;
  tr.innerHTML = `<td><input type="text" class="s"></td><td><input type="text" class="t"></td>
    <td><input type="text" class="n"></td><td><input type="checkbox" class="l"></td><td><button class="d" title="${t("gl_del")}">✕</button></td>`;
  tr.querySelector(".s").value = term.source || "";
  tr.querySelector(".t").value = term.target || "";
  tr.querySelector(".n").value = term.note || "";
  tr.querySelector(".l").checked = !!term.locked;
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
dlg.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("gloss-save").click(); } }); // Ctrl+Enter saves the glossary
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
    say(res.stale.length ? t("gloss_saved_stale", { n: res.stale.length }) : t("gloss_saved"), res.stale.length ? "info" : "ok");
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
  setBtn("btn-images", null, t(on ? "images_on" : "images_off"));
}
$("btn-images").onclick = async () => {
  const on = $("btn-images").getAttribute("aria-pressed") !== "true";
  showImages(on); // optimistic; put it back if saving fails
  try {
    await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ page_images: on }) });
    settings.page_images = on;
    say(t(on ? "images_on_msg" : "images_off_msg"), "info");
  } catch (err) { showImages(!on); say(err.message); }
};

async function loadSettings() {
  settings = await (await api("/api/settings")).json();
  $("app-version").textContent = settings.version ? "PDFTran v" + settings.version : "";
  $("app-version").hidden = !settings.version;
  showImages(!!settings.page_images);
  fontSize = settings.font_size || FS_DEFAULT;
  showFontSize(fontSize);
  showZoom2("image_zoom", settings.image_zoom || 1);
  showZoom2("table_zoom", settings.table_zoom || 1);
  applyPrefs(settings.lang, settings.theme);
  paintKeyState();
}
function paintKeyState() {
  const ks = $("key-state");
  $("more-dot").className = "dot" + (settings.demo || settings.has_key ? "" : " missing"); // the panel is closed: warn on its button too
  // a small status dot on the settings icon: green = ready, red = no API key
  if (settings.demo) { ks.className = "dot ok"; setBtn("btn-settings", null, t("key_demo")); }
  else if (settings.has_key) { ks.className = "dot ok"; setBtn("btn-settings", null, t("key_ok")); }
  else { ks.className = "dot missing"; setBtn("btn-settings", null, t("key_missing")); }
}
async function saveSettings(body) {
  settings = await (await api("/api/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
  await loadSettings();
}
// ---- the model list: asked from the API with the key (the typed one, so a new key is checked before it is saved)
let modelsSeq = 0, modelsTimer = null;
const modelValue = () => $("model-select").value;
function showModelHint(text, isError = false) {
  const el = $("model-hint");
  el.textContent = text;
  el.classList.toggle("err", isError);
}
/** The dropdown only offers what the API returned (no free typing). Without a list it holds just the current model, disabled. */
function renderModels(list, current) {
  const sel = $("model-select");
  const ids = list.map((m) => m.id);
  sel.innerHTML = list.map((m) => `<option value="${m.id}">${m.name === m.id ? m.id : `${m.name}（${m.id}）`}</option>`).join("");
  sel.value = ids.includes(current) ? current : ids[0] || "";
  sel.disabled = !ids.length;
}
function noModelList(current) {
  const sel = $("model-select");
  sel.innerHTML = current ? `<option value="${current}">${t("set_current", { id: current })}</option>` : "";
  sel.value = current || "";
  sel.disabled = true;
}
async function loadModels() {
  const seq = ++modelsSeq;
  const typed = $("set-key").value.trim();
  const current = modelValue() || settings.model;
  if (!typed && !settings.has_key && !settings.demo) {
    noModelList(current);
    showModelHint(t("model_wait_key"));
    return;
  }
  showModelHint(t("model_loading"));
  try {
    const r = await api("/api/models", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: typed }) });
    const data = await r.json();
    if (seq !== modelsSeq) return; // a newer request superseded this one
    renderModels(data.models, current);
    showModelHint(t("model_count", { n: data.models.length }));
  } catch (err) {
    if (seq !== modelsSeq) return;
    noModelList(current);
    showModelHint(t("model_fail", { err: err.message }), true);
  }
}
$("models-refresh").onclick = loadModels;
$("set-key").addEventListener("input", () => { // a pasted / typed key: look up its models once typing pauses
  clearTimeout(modelsTimer);
  if ($("set-key").value.trim().length >= 20) modelsTimer = setTimeout(loadModels, 700);
});

function openSettings() {
  $("set-key").value = "";
  noModelList(settings.model);
  $("key-hint").textContent = t(settings.demo ? "hint_demo"
    : settings.key_source === "ui" && settings.key_persisted ? "hint_saved"
    : settings.key_source === "ui" ? "hint_mem"
    : settings.key_source === "env" ? "hint_env"
    : "hint_none");
  showModelHint("");
  sdlg.showModal();
  loadModels();
}
$("btn-settings").onclick = openSettings;
$("settings-form").onsubmit = (e) => { e.preventDefault(); $("set-save").click(); };
$("set-cancel").onclick = () => sdlg.close();
$("set-clear").onclick = async () => { await saveSettings({ api_key: "" }); sdlg.close(); };
$("set-save").onclick = async () => {
  const key = $("set-key").value.trim(), body = {};
  if (modelValue()) body.model = modelValue();
  if (key) body.api_key = key;
  try { await saveSettings(body); sdlg.close(); say(t("set_saved"), "ok"); } catch (err) { say(err.message); }
};
// ---------------------------------------------------------------- UI language and colour theme
// Same mechanism as TubeTran: three-state buttons (auto → … → auto). "auto" = follow the system (no data-theme
// attribute; CSS prefers-color-scheme decides). The choice is saved in settings.json (the desktop window's port
// changes on every launch, so localStorage alone would forget it) and mirrored in localStorage for the early script
// in index.html.
const rootEl = document.documentElement;
const THEME_ORDER = ["auto", "light", "dark"], LANG_ORDER = ["auto", "zh-TW", "en"];
const nextOf = (order, cur) => order[(order.indexOf(cur) + 1) % order.length];
const getTheme = () => { try { const v = localStorage.getItem("theme"); return v === "light" || v === "dark" ? v : "auto"; } catch { return "auto"; } };
function storeTheme(v) {
  if (v === "auto") rootEl.removeAttribute("data-theme"); else rootEl.dataset.theme = v;
  try { v === "auto" ? localStorage.removeItem("theme") : localStorage.setItem("theme", v); } catch {}
}
function paintCtrls() {
  const th = getTheme(), lg = getLangPref();
  const tb = $("theme-btn"), lb = $("lang-btn");
  tb.dataset.state = th;
  lb.dataset.state = lg;
  setBtn("theme-btn", null, t("ctrl_title", { label: t("theme_label"), state: { auto: t("theme_auto_t"), light: t("theme_light_t"), dark: t("theme_dark_t") }[th] }));
  setBtn("lang-btn", null, t("ctrl_title", { label: t("lang_label"), state: { auto: t("lang_auto_t"), "zh-TW": t("lang_zh_t"), en: t("lang_en_t") }[lg] }));
}
/** Everything that was written with a language must be written again. */
function repaintLang() {
  applyStaticI18n();
  syncMenuLabels();
  paintCtrls();
  paintProjects();
  paintKeyState();
  showImages(settings.page_images === true);
  setFigureMode(figureMode);
  for (const el of document.querySelectorAll(".page-label")) el.textContent = t("page_label", { n: el.dataset.n });
  if (info && pid) { applyStatus(info); updatePager(); }
  else { setBtn("btn-run", null, t("run_start")); setBtn("btn-stale", null, t("stale_tip")); setBtn("btn-export", null, t("export_tip_wait")); }
  for (const sec of rightSections) sec._ge?.relang();
  refreshIdle();
  if (sbKind === "") say("");
  window.repaintDesktop?.();
}
/** Apply what settings.json says (called on load); the buttons and early script keep localStorage in sync. */
function applyPrefs(lang, theme) {
  const langChanged = (lang === "auto" ? null : lang) !== (getLangPref() === "auto" ? null : getLangPref());
  setLangPref(lang);
  storeTheme(theme);
  if (langChanged) repaintLang(); else paintCtrls();
}
const savePref = (body) => api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {});
$("theme-btn").addEventListener("click", () => { const v = nextOf(THEME_ORDER, getTheme()); storeTheme(v); paintCtrls(); savePref({ theme: v }); });
$("lang-btn").addEventListener("click", () => { const v = nextOf(LANG_ORDER, getLangPref()); setLangPref(v); repaintLang(); savePref({ lang: v }); });

// ---------------------------------------------------------------- boot
(async () => {
  applyStaticI18n();
  syncMenuLabels();
  paintCtrls();
  setFigureMode(false);
  say("");
  // one-time migration: an earlier version kept the key in the browser's localStorage
  const legacy = localStorage.getItem(KEY_LS);
  if (legacy) {
    try { await saveSettings({ api_key: legacy }); localStorage.removeItem(KEY_LS); } catch {}
  }
  await loadSettings();
  await refreshProjects();
  const opts = [...$("project").options].filter((o) => o.value);
  const last = opts.find((o) => o.value === settings.last_project) || opts[0]; // the project that was open when the app was closed
  if (last) { $("project").value = last.value; await openProject(last.value); }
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
function openBig(im) {
  ibig.onload = () => { idlg.showModal(); fitZoom(); };
  ibig.removeAttribute("style");
  ibig.src = im.src;
  if (ibig.complete && ibig.naturalWidth) ibig.onload();
}
document.addEventListener("click", (e) => {
  const im = e.target;
  if (im.tagName !== "IMG" || !im.closest(".tr-body .imageblock")) return;
  openBig(im);
});
// the usual zoom keys work in the window (the page behind does not zoom): Ctrl + / Ctrl − / Ctrl 0 (⌘ on a Mac); 0 = fit the window
idlg.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  if (e.key === "+" || e.key === "=") showZoom(izoom * 1.25);
  else if (e.key === "-" || e.key === "_") showZoom(izoom / 1.25);
  else if (e.key === "0") fitZoom();
  else return;
  e.preventDefault();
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

// ---------------------------------------------------------------- context menu (right click)
// Where text is edited (fields, the editor) and in dialogs the system menu stays. Elsewhere: the thing under the pointer first
// (selected text, a picture, a formula, a code block), then what can be done with the page. Every action is also on a button or a
// key; the menu is the short way.
const MOD = MAC ? "⌘" : "Alt+";
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch {}
    ta.remove();
    if (!ok) return say(t("copy_fail", { err: "clipboard" }));
  }
  say(t("copied"), "ok");
}
async function copyImage(img) {
  try {
    const k = /\.svg(\?|$)/i.test(img.currentSrc || img.src) ? 3 : 1; // a vector picture is drawn larger
    const c = document.createElement("canvas");
    c.width = (img.naturalWidth || 600) * k;
    c.height = (img.naturalHeight || 400) * k;
    const g = c.getContext("2d");
    g.fillStyle = "#fff";
    g.fillRect(0, 0, c.width, c.height);
    g.drawImage(img, 0, 0, c.width, c.height);
    const blob = await new Promise((r) => c.toBlob(r, "image/png"));
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    say(t("copied"), "ok");
  } catch (err) { say(t("copy_fail", { err: err.message })); }
}
/** The words of a PDF page (pdf.js), lines kept. */
async function sourceText(n) {
  const c = await (await pdf.getPage(n)).getTextContent();
  return c.items.map((i) => i.str + (i.hasEOL ? "\n" : "")).join("").trim();
}
/** Add a term to the glossary: the glossary opens with a new line holding the text (Chinese = the translation, otherwise the original). */
async function addToGlossary(text) {
  await $("btn-gloss").onclick();
  const cjk = /[\u3400-\u9fff]/.test(text);
  const tr = glossRow(cjk ? { target: text } : { source: text });
  dlg.querySelector("tbody").appendChild(tr);
  tr.scrollIntoView({ block: "nearest" });
  tr.querySelector(cjk ? ".s" : ".t").focus();
}
const pageHint = { edit: MOD + "D", redo: MAC ? "⌘⇧R" : "Alt+Shift+R" };
function pageItems(n) {
  const sec = rightSections[n - 1], edit = sec.querySelector(".edit"), redo = sec.querySelector(".redo");
  return [
    { label: t("ctx_edit"), hint: pageHint.edit, disabled: edit.disabled || isEditing(sec), run: () => edit.click() },
    { label: t("ctx_redo"), hint: pageHint.redo, disabled: redo.disabled, run: () => redo.click() },
    { sep: true },
    { label: t("ctx_page_adoc"), disabled: !sec._src, run: () => copyText(sec._src) },
    { label: t("ctx_page_text"), disabled: !sec._src, run: () => copyText(sec.querySelector(".view").innerText.trim()) },
  ];
}
function menuItemsAt(e) {
  const tgt = e.target, sec = tgt.closest(".tr-page"), pdfDiv = tgt.closest(".pdf-page");
  const items = [], group = (...x) => { if (items.length && x.length) items.push({ sep: true }); items.push(...x); };
  if (sec) {
    if (isEditing(sec)) return [];
    const n = +sec.dataset.page, view = sec.querySelector(".view"), inView = view.contains(tgt);
    const sel = getSelection(), text = inView && !sel.isCollapsed && view.contains(sel.anchorNode) ? sel.toString().trim() : "";
    if (text) group({ label: t("ctx_copy"), hint: "Ctrl+C", run: () => copyText(text) },
      { label: t("ctx_gloss"), disabled: $("btn-gloss").disabled, run: () => addToGlossary(text) });
    const block = inView && tgt.closest(".imageblock"), img = block?.querySelector("img");
    if (img) {
      const busy = $("btn-figure").disabled, manual = info.pages[n - 1]?.manual?.some((f) => f.name === figureName(img));
      group({ label: t("ctx_img_save"), run: () => saveFigure(img.getAttribute("src")) },
        { label: t("ctx_img_zoom"), run: () => openBig(img) },
        { label: t("ctx_img_copy"), run: () => copyImage(img) },
        { sep: true },
        { label: t("ctx_fig_up"), disabled: busy, run: () => moveFigureBy(block, -1) },
        { label: t("ctx_fig_down"), disabled: busy, run: () => moveFigureBy(block, 1) },
        ...(manual ? [{ label: t("ctx_fig_del"), danger: true, disabled: busy, run: () => deleteFigure(n, figureName(img)) }] : []));
    }
    const w = inView && tgt.closest(".mathwrap");
    if (w) {
      const tex = w.dataset.tex, display = w.classList.contains("display");
      group({ label: t("ctx_math_tex"), run: () => copyText(tex) },
        { label: t("ctx_math_adoc"), run: () => copyText(display ? `[latexmath]\n++++\n${tex}\n++++` : `latexmath:[${tex}]`) },
        { label: t("ctx_math_svg"), run: () => saveFormula(w) });
    }
    const pre = inView && tgt.closest("pre");
    if (pre) {
      const code = pre.innerText.replace(/\n$/, ""), lang = pre.querySelector("code")?.dataset.lang;
      group({ label: t("ctx_code_copy"), run: () => copyText(code) },
        { label: t("ctx_code_adoc"), run: () => copyText(`${lang ? `[source,${lang}]\n` : ""}----\n${code}\n----`) });
    }
    group(...pageItems(n));
  } else if (pdfDiv) {
    const n = pdfDiv._n, redo = rightSections[n - 1]?.querySelector(".redo");
    if (!redo) return [];
    group({ label: t("ctx_redo"), hint: pageHint.redo, disabled: redo.disabled, run: () => redo.click() },
      { label: t("ctx_src_text"), run: async () => { try { copyText(await sourceText(n)); } catch (err) { say(t("copy_fail", { err: err.message })); } } },
      { sep: true },
      { label: t(figureMode ? "ctx_fig_mode_off" : "ctx_fig_mode"), disabled: $("btn-figure").disabled, run: () => $("btn-figure").click() });
  }
  return items;
}
document.addEventListener("contextmenu", (e) => {
  if (!pid || !info || e.target.closest("input, textarea, select, [contenteditable], .gedit, .editor, dialog, .ctx")) return;
  const items = menuItemsAt(e);
  if (items.length && showMenu(items, e.clientX, e.clientY, { keyboard: e.button !== 2 })) e.preventDefault(); // (the menu key / Shift+F10 give button 0)
});






