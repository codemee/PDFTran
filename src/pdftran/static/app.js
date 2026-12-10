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
// Syntax colouring (highlight.js, vendor/hljs, offline) for `[source,lang]` blocks in the preview only; a block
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
const adocToHtml = (src, mode = "html", imagesdir = pid ? `/api/projects/${pid}` : "") => {
  const html = asciidoctor.convert(src, { safe: "secure", standalone: false, attributes: { stem: "latexmath", imagesdir } });
  return renderMath(mode === "html" ? highlightCode(html) : html, mode);
};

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
function showWait(text) {
  const el = document.createElement("div");
  el.className = "wait";
  el.setAttribute("role", "status");
  el.innerHTML = '<div class="wait-card"><div class="wait-spin"></div><div class="wait-text"></div></div>';
  el.querySelector(".wait-text").textContent = text;
  document.body.appendChild(el);
  return () => el.remove();
}

$("project").onchange = (e) => e.target.value && openProject(e.target.value);

$("upload").onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) await uploadPdf(f);
};
async function uploadPdf(f) {
  say(t("uploading"), "busy");
  const done = showWait(t("uploading"));
  try {
    const r = await api(`/api/projects?name=${encodeURIComponent(f.name)}`, { method: "PUT", body: f });
    const s = await r.json();
    await refreshProjects(s.id);
    await openProject(s.id);
    say(t("opened", { name: f.name, n: s.pages.length }), "ok");
  } catch (err) { say(err.message); } finally { done(); }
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
  } catch (err) { say(t("import_fail", { err: err.message })); } finally { done(); }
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
    if (window.pdftranHasUnsaved && window.pdftranHasUnsaved() && !confirm(t("discard_edit"))) return;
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
  if (!confirm(t("confirm_remove", { name }))) return;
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

  const pdfPages = await Promise.all(info.pages.map((p) => pdf.getPage(p.n))); // (one after the other, 372 pages take seconds)
  if (viewObserver) viewObserver.disconnect();
  viewObserver = new IntersectionObserver((entries) => { // the translation of a page is only converted to HTML once it is near the window
    for (const en of entries) { en.target._near = en.isIntersecting; if (en.isIntersecting) renderView(en.target); }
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
    pdfDiv._page = pdfPages[p.n - 1];
    const layer = document.createElement("div"); // frames of the figures marked by hand; takes the mouse in figure mode
    layer.className = "mfig-layer";
    pdfDiv.appendChild(layer);
    pdfDiv._layer = layer;
    attachFigureDraw(layer, p.n);
    src.appendChild(pdfDiv);

    const sec = document.createElement("div");
    sec.className = "cell tr-page";
    sec.dataset.page = p.n;
    sec.innerHTML = `<div class="tr-inner"><div class="tr-head">
      <span class="badge"></span><span class="badge edited" hidden data-i18n="badge_edited" data-i18n-attr="title:badge_edited_tip"></span>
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
    sec.querySelector(".redo").onclick = () => {
      const edited = info.pages[p.n - 1]?.edited;
      if (edited && !confirm(t("confirm_redo_edited"))) return;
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
  if (!confirm(t("fig_confirm_delete"))) return;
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
  if (isEditing(sec) || !sec._near || sec._src === undefined || sec._shown === sec._src) return; // never overwrite what the user is typing
  sec._shown = sec._src;
  const view = sec.querySelector(".view");
  if (sec._src) view.innerHTML = adocToHtml(sec._src);
  else view.innerHTML = `<div class="placeholder" data-i18n="placeholder">${t("placeholder")}</div>`;
}
async function reloadAdoc() {
  if (!pid) return;
  const text = await (await api(`/api/projects/${pid}/adoc`)).text();
  const parts = text.split(/^\/\/ @page (\d+)\s*$/m); // [header, n, body, n, body ...]
  const byPage = {};
  for (let i = 1; i < parts.length; i += 2) byPage[+parts[i]] = parts[i + 1].trim();
  for (const sec of rightSections) {
    sec._src = byPage[+sec.dataset.page] ?? "";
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
function cancelEdit(sec) {
  if (isDirty(sec) && !confirm(t("discard_edit"))) return;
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
  if (cur) $("now-text").textContent = t("running_page", { n: cur.n });
  for (const p of s.pages) {
    const sec = rightSections[p.n - 1];
    if (!sec) continue;
    const b = sec.querySelector(".badge");
    b.textContent = statusLabel(p.status);
    b.className = "badge " + p.status;
    b.title = p.error || "";
    sec.querySelector(".redo").disabled = s.running || isEditing(sec);
    sec.querySelector(".edit").disabled = s.running;
    sec.querySelector(".save").disabled = s.running;
    sec.querySelector(".badge.edited").hidden = !p.edited;
  }
  const err = s.pages.find((p) => p.status === "error");
  // the status bar follows the run: error > progress; once it is over the owner clears its own message
  if (err) { say(t("page_failed", { n: err.n, err: serverMsg(err.error) }), "err"); statusOwns = true; }
  else if (s.running) { say(cur ? t("running_page_n", { n: cur.n, done, total }) : t("running"), "busy"); statusOwns = true; }
  else if (statusOwns && !starting) { statusOwns = false; say(""); }
  else refreshIdle();
  $("btn-run").hidden = s.running;
  $("btn-run").disabled = starting;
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
  $("btn-gloss").disabled = s.running;
  $("btn-figure").disabled = s.running || !pid; // marking changes the page's source: not while it is being translated
  if (s.running && figureMode) setFigureMode(false);
  paintFigures(s);
  $("btn-proj-delete").disabled = s.running; // a running translation must be stopped first
  // export only once everything is translated (pages made stale by a glossary edit still have their translation)
  const allDone = s.pages.length > 0 && s.pages.every((p) => ["done", "stale"].includes(p.status));
  $("btn-export").disabled = s.running || !allDone;
  setBtn("btn-export", null, t(allDone || s.running ? "export_tip" : "export_tip_wait"));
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
    say(left ? t("stopped", { done: doneN, total: s.pages.length }) : t("finished", { n: s.pages.length }), left ? "info" : "ok");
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
  $("export-pdf").disabled = $("export-epub").disabled = $("export-adoc").disabled = false;
  $("export-images").disabled = !(info.images > 0);
  mathAvailable = false;
  $("export-math").disabled = true; // enabled once the translation is known to have formulas
  api(`/api/projects/${pid}/adoc`).then((r) => r.text()).then((x) => {
    mathAvailable = /latexmath|stem:\[|\[stem\]/.test(x);
    $("export-math").disabled = !mathAvailable;
  }).catch(() => {});
  exportDlg.showModal();
};
$("export-cancel").onclick = () => exportDlg.close();
async function doExport(fmt) {
  const buttons = [$("export-pdf"), $("export-epub"), $("export-adoc")];
  buttons.forEach((b) => (b.disabled = true));
  $("export-note").textContent = fmt === "adoc" ? "" : t("export_working");
  try {
    const title = (info.source_name || pid).replace(/\.pdf$/i, "");
    const adoc = await (await api(`/api/projects/${pid}/adoc`)).text();
    let blob, ext = fmt, label = fmt === "adoc" ? "AsciiDoc" : fmt.toUpperCase();
    if (fmt === "adoc" && info.images > 0) { // the .adoc refers to images/…: ship both in a zip
      blob = await (await api(`/api/projects/${pid}/adoc-bundle`)).blob();
      ext = "zip"; label = t("export_adoc_zip");
    } else if (fmt === "adoc") blob = new Blob([adoc], { type: "text/plain;charset=utf-8" }); // the project's own .adoc, as is
    else {
      const chapters = exportChapters(adoc, title, fmt === "epub" ? "mathml" : "text"); // ePUB: MathML; PDF: the TeX source
      const r = await api(`/api/projects/${pid}/export/${fmt}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title, chapters }),
      });
      blob = await r.blob();
    }
    const saved = await saveBlob(blob, `${title.replace(/[\\/:*?"<>|]/g, "_")}.${ext}`);
    if (saved) { exportDlg.close(); say(t("exported", { label, path: saved }), "ok"); }
    else $("export-note").textContent = "";
  } catch (err) {
    $("export-note").textContent = t("export_fail", { err: err.message });
  } finally { buttons.forEach((b) => (b.disabled = false)); }
}
$("export-pdf").onclick = () => doExport("pdf");
$("export-epub").onclick = () => doExport("epub");
$("export-adoc").onclick = () => doExport("adoc");
$("export-images").onclick = async () => {
  const buttons = [$("export-pdf"), $("export-epub"), $("export-adoc"), $("export-images"), $("export-math")];
  buttons.forEach((b) => (b.disabled = true));
  $("export-note").textContent = "";
  try {
    const blob = await (await api(`/api/projects/${pid}/images-zip`)).blob();
    const title = (info.source_name || pid).replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_");
    const saved = await saveBlob(blob, `${title}-images.zip`);
    if (saved) { exportDlg.close(); say(t("exported", { label: t("img_zip_label"), path: saved }), "ok"); }
    else $("export-note").textContent = "";
  } catch (err) {
    $("export-note").textContent = t("export_fail", { err: err.message });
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
async function moveFigure(btn) {
  const block = btn.parentElement, sec = block.closest(".tr-page");
  const name = decodeURIComponent(new URL(block.querySelector("img").getAttribute("src"), location.href).pathname.split("/").pop());
  try {
    await api(`/api/projects/${pid}/pages/${sec.dataset.page}/figures/${encodeURIComponent(name)}/move`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delta: btn.classList.contains("fig-up") ? -1 : 1 }) });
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
async function texToSvg(tex, display) {
  const MJ = await loadMathJax();
  const svg = MJ.tex2svg(tex, { display }).querySelector("svg");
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
document.addEventListener("click", async (e) => {
  const b = e.target.closest && e.target.closest(".math-save");
  if (!b) return;
  e.stopPropagation();
  const w = b.closest(".mathwrap"), sec = w.closest("[data-page]");
  const name = sec ? formulaName(sec.dataset.page, [...sec.querySelectorAll(".view .mathwrap")].indexOf(w) + 1) : "equation.svg";
  try {
    const saved = await saveBlob(new Blob([await texToSvg(w.dataset.tex, w.classList.contains("display"))], { type: "image/svg+xml" }), name);
    if (saved) say(t("exported", { label: t("math_label"), path: saved }), "ok");
  } catch (err) { say(t("export_fail", { err: err.message })); }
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
  const buttons = [$("export-pdf"), $("export-epub"), $("export-adoc"), $("export-images"), $("export-math")];
  buttons.forEach((b) => (b.disabled = true));
  try {
    const list = await pageFormulas();
    if (!list.length) { $("export-note").textContent = t("no_formulas"); return; }
    const files = [];
    for (const [i, f] of list.entries()) {
      $("export-note").textContent = t("math_working", { i: i + 1, n: list.length });
      files.push({ name: f.name, svg: await texToSvg(f.tex, f.display) });
      if (i % 20 === 19) await new Promise((r) => setTimeout(r)); // let the dialog repaint
    }
    const r = await api(`/api/projects/${pid}/formulas-zip`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ files }) });
    const title = (info.source_name || pid).replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_");
    const saved = await saveBlob(await r.blob(), `${title}-formulas.zip`);
    if (saved) { exportDlg.close(); say(t("exported", { label: t("math_zip_label"), path: saved }), "ok"); }
    else $("export-note").textContent = "";
  } catch (err) {
    $("export-note").textContent = t("export_fail", { err: err.message });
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
  $("set-version").textContent = settings.version ? "v" + settings.version : "";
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






