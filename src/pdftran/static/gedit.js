// Block-based graphical AsciiDoc editor.
//
// A page's AsciiDoc is split into blocks. Headings, paragraphs and lists are edited WYSIWYG
// (bold / italic / code / links). Anything else (code listings, tables, admonitions, ...) is kept
// verbatim: rendered, and edited as source on demand. Blocks that were not touched are written back
// exactly as they were, so nothing is silently lost.

import { promptBox } from "./ui.js";

const WORD = /[\p{L}\p{N}_]/u;

export const escapeHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const escapeAttr = (s) => escapeHtml(s).replace(/"/g, "&quot;");

// ================================================================ inline: AsciiDoc -> HTML
const B = "(?<![\\p{L}\\p{N}_*])"; // constrained mark boundaries
const E = "(?![\\p{L}\\p{N}_*])";
const INLINE = [
  { re: /``(.+?)``/u, tag: "code", literal: true },
  { re: /\*\*(.+?)\*\*/u, tag: "strong" },
  { re: /__(.+?)__/u, tag: "em" },
  { re: /(?:link:(\S+?)|(https?:\/\/[^\s[\]]+))\[([^\]]*)\]/u, link: true },
  { re: new RegExp(B.replace("*", "`*") + "`(?!\\s)(.+?)(?<!\\s)`" + E.replace("*", "`*"), "u"), tag: "code", literal: true },
  { re: new RegExp(B + "\\*(?!\\s)(.+?)(?<!\\s)\\*" + E, "u"), tag: "strong" },
  { re: new RegExp(B.replace("*", "_*") + "_(?!\\s)(.+?)(?<!\\s)_" + E.replace("*", "_*"), "u"), tag: "em" },
];

export function inlineToHtml(src) {
  src = src.replace(/\n/g, " ");
  let out = "", pos = 0;
  while (pos < src.length) {
    let best = null;
    for (const p of INLINE) {
      const re = new RegExp(p.re.source, "gu");
      re.lastIndex = pos;
      const m = re.exec(src);
      if (m && (best === null || m.index < best.m.index)) best = { p, m };
    }
    if (!best) { out += escapeHtml(src.slice(pos)); break; }
    const { p, m } = best;
    out += escapeHtml(src.slice(pos, m.index));
    if (p.link) {
      const url = m[1] || m[2], text = m[3] || url;
      out += `<a href="${escapeAttr(url)}">${inlineToHtml(text)}</a>`;
    } else {
      out += `<${p.tag}>${p.literal ? escapeHtml(m[1]) : inlineToHtml(m[1])}</${p.tag}>`;
    }
    pos = m.index + m[0].length;
  }
  return out;
}

// ================================================================ inline: HTML -> AsciiDoc
const OPEN = "", CLOSE = "";
const MARK = { STRONG: "b", B: "b", EM: "i", I: "i", CODE: "c" };
const CONSTRAINED = { b: "*", i: "_", c: "`" };
const UNCONSTRAINED = { b: "**", i: "__", c: "``" };

function walk(node) {
  if (node.nodeType === 3) return node.nodeValue.replace(/ /g, " ");
  if (node.nodeType !== 1) return "";
  const kids = () => [...node.childNodes].map(walk).join("");
  const tag = node.tagName;
  if (MARK[tag]) return OPEN + MARK[tag] + kids() + CLOSE + MARK[tag];
  if (tag === "A") {
    const href = node.getAttribute("href") || "", text = kids();
    return href ? (text === href ? href : `${href}[${text}]`) : text;
  }
  if (tag === "BR") return " +\n";
  return kids();
}

export function htmlToInline(html) {
  const root = document.createElement("div");
  root.innerHTML = html;
  let s = walk(root);
  // marks must not start/end with whitespace; drop empty marks
  const ws = new RegExp(`${OPEN}([bic])(\\s+)`, "g"), we = new RegExp(`(\\s+)${CLOSE}([bic])`, "g");
  for (let prev = null; prev !== s;) {
    prev = s;
    s = s.replace(ws, `$2${OPEN}$1`).replace(we, `${CLOSE}$2$1`).replace(new RegExp(`${OPEN}([bic])${CLOSE}\\1`, "g"), "");
  }
  // resolve innermost marks first; use the unconstrained form next to word characters (e.g. CJK)
  const pair = new RegExp(`${OPEN}([bic])([^${OPEN}${CLOSE}]*)${CLOSE}\\1`);
  for (let m; (m = pair.exec(s));) {
    const [all, k, inner] = m;
    const before = s.slice(0, m.index).replace(new RegExp(`[${OPEN}${CLOSE}][bic]?`, "g"), "").slice(-1);
    const after = s.slice(m.index + all.length).replace(new RegExp(`^(?:[${OPEN}${CLOSE}][bic]?)+`), "")[0] || "";
    const un = (before && WORD.test(before)) || (after && WORD.test(after));
    const mark = (un ? UNCONSTRAINED : CONSTRAINED)[k];
    s = s.slice(0, m.index) + mark + inner + mark + s.slice(m.index + all.length);
  }
  return s.replace(/\s+$/g, "").replace(/^\s+/, "");
}

// ================================================================ blocks
const DELIM = /^(-{4,}|\.{4,}|={4,}|\*{4,}|_{4,}|\+{4,}|\/{4,}|\|={3,}|`{3,})\s*$/;
const SPAN = /^\/\/ @span (\d+)-(\d+)\s*$/;
const ATTR = /^\[[^\]\n]*\]\s*$/;
const TITLE = /^\.[^\s.].*$/;
const HEAD = /^(={1,6}) +(\S.*?)\s*$/;
const ITEM = /^(\*{1,5}|-|\.{1,5}|\d+\.) +(\S.*)$/;
const RAW_START = /^(NOTE|TIP|IMPORTANT|WARNING|CAUTION):\s|^(\/\/|\w+::\S|:[\w-]+:|<<<|''')|^\s|^\S[^\n]*?(::|;;)(\s|$)/;

const srcOf = (b) => [...b.pre, ...b.lines].join("\n");

export function parseBlocks(text) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let pre = [], i = 0;
  const push = (b) => { b.pre = pre; pre = []; b.dirty = false; blocks.push(b); };
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (SPAN.test(line)) {
      if (pre.length) push({ type: "raw", lines: [] });
      blocks.push({ type: "span", pre: [], lines: [line], dirty: false, to: +line.match(SPAN)[2] });
      i++; continue;
    }
    if (DELIM.test(line)) {
      const close = line.trim();
      let j = i + 1;
      while (j < lines.length && lines[j].trim() !== close) j++;
      push({ type: /^[-.]/.test(close) ? "code" : "raw", lines: lines.slice(i, j + 1) });
      i = j + 1; continue;
    }
    if (ATTR.test(line) || TITLE.test(line)) { pre.push(line); i++; continue; }
    const hm = line.match(HEAD);
    if (hm) { push({ type: "heading", lines: [line], level: hm[1].length, text: hm[2] }); i++; continue; }
    const chunk = [];
    while (i < lines.length && lines[i].trim() && !SPAN.test(lines[i])) chunk.push(lines[i++]);
    if (ITEM.test(chunk[0]) && chunk.every((l, k) => ITEM.test(l) || (k > 0 && !DELIM.test(l) && !ATTR.test(l) && !HEAD.test(l) && l.trim() !== "+" && !/^\s/.test(l)))) {
      const items = [];
      for (const l of chunk) {
        const m = l.match(ITEM);
        if (m) items.push({ marker: m[1], text: m[2] });
        else items[items.length - 1].text += " " + l.trim();
      }
      push({ type: "list", lines: chunk, items });
    } else if (!RAW_START.test(chunk[0]) && chunk.every((l, k) => (k === 0 || !(DELIM.test(l) || ITEM.test(l) || HEAD.test(l) || ATTR.test(l))) && !/\s\+$/.test(l) && l.trim() !== "+")) {
      push({ type: "paragraph", lines: chunk, text: chunk.join(" ") });
    } else {
      push({ type: "raw", lines: chunk });
    }
  }
  if (pre.length) push({ type: "raw", lines: [] });
  return blocks;
}

export function blockSrc(b) {
  if (!b.dirty) return srcOf(b);
  switch (b.type) {
    case "heading": return [...b.pre, "=".repeat(b.level) + " " + b.text].join("\n");
    case "paragraph": return [...b.pre, b.text].join("\n");
    case "list": return [...b.pre, ...b.items.map((it) => `${it.marker} ${it.text}`)].join("\n");
    default: return srcOf(b);
  }
}

export const serializeBlocks = (blocks) => blocks.map(blockSrc).filter((s) => s.trim()).join("\n\n");
export const normalize = (text) => serializeBlocks(parseBlocks(text));

const newBlock = (type, extra = {}) => ({ type, pre: [], lines: [], dirty: true, ...extra });

// ================================================================ the editor widget
export class GEditor {
  constructor(host, text, convert) {
    this.host = host;
    this.convert = convert; // AsciiDoc -> HTML (Asciidoctor.js)
    this.blocks = parseBlocks(text);
    this.initial = serializeBlocks(this.blocks);
    this.render();
  }

  getText() { this.collect(); return serializeBlocks(this.blocks); }
  get dirty() { return this.getText() !== this.initial; }

  // ---- DOM -> model
  collect() {
    for (const b of this.blocks) {
      if (!b.dirty || !b.el) continue;
      if (b.type === "heading" || b.type === "paragraph") b.text = htmlToInline(b.el.querySelector(".ce").innerHTML);
      else if (b.type === "list") b.items = [...b.el.querySelectorAll(".gli")].map((li) => ({ marker: li.dataset.marker, text: htmlToInline(li.querySelector(".ce").innerHTML) }));
    }
  }

  // ---- rendering
  render(focus) {
    this.host.innerHTML = "";
    this.blocks.forEach((b, idx) => this.host.appendChild(this.buildBlock(b, idx)));
    const bar = document.createElement("div");
    bar.className = "gadd";
    bar.innerHTML = `<span>${t("ge_add")}</span>` + [["paragraph", t("ge_para")], ["heading", t("ge_add_h")], ["list", t("ge_add_l")], ["code", t("ge_code")]]
      .map(([k, l]) => `<button data-add="${k}">＋ ${l}</button>`).join("");
    bar.onclick = (e) => { const k = e.target.dataset.add; if (k) this.insert(this.blocks.length, this.make(k)); };
    this.host.appendChild(bar);
    if (focus != null) this.focusBlock(focus);
  }

  /** The UI language changed: draw the blocks again (what was typed is kept). */
  relang() { this.collect(); this.render(); }

  make(type) {
    if (type === "heading") return newBlock("heading", { level: 2, text: "" });
    if (type === "list") return newBlock("list", { items: [{ marker: "*", text: "" }] });
    if (type === "code") return newBlock("code", { lines: ["----", "", "----"] });
    return newBlock("paragraph", { text: "" });
  }

  buildBlock(b, idx) {
    const el = document.createElement("div");
    el.className = `blk blk-${b.type}`;
    b.el = el;
    if (b.type === "span") {
      el.innerHTML = `<div class="span-div">${escapeHtml(t("ge_span", { n: b.to }))}</div>`;
      return el;
    }
    const editable = ["heading", "paragraph", "list"].includes(b.type);
    const tools = document.createElement("div");
    tools.className = "blk-tools";
    tools.innerHTML = `<button data-a="up" title="${t("ge_up")}">↑</button><button data-a="down" title="${t("ge_down")}">↓</button>` +
      (editable ? `<select class="blk-type" title="${t("ge_type")}">${[
        ["paragraph", t("ge_para")], ["h2", t("ge_h2")], ["h3", t("ge_h3")], ["h4", t("ge_h4")], ["ul", t("ge_ul")], ["ol", t("ge_ol")],
      ].map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select>` : `<span class="blk-label">${b.type === "code" ? t("ge_code") : t("ge_rawlabel")}</span>`) +
      `<button data-a="del" title="${t("ge_del")}">🗑</button>`;
    if (editable) tools.querySelector("select").value = this.typeKey(b);
    tools.onclick = (e) => {
      const a = e.target.dataset.a;
      if (a) this.action(a, b);
    };
    const sel = tools.querySelector("select");
    if (sel) sel.onchange = () => this.convertType(b, sel.value);
    el.appendChild(tools);

    const main = document.createElement("div");
    main.className = "blk-main";
    if (b.type === "heading" || b.type === "paragraph") {
      const ce = this.ce(b, b.text);
      if (b.type === "heading") ce.className += ` gh gh${b.level}`;
      main.appendChild(ce);
    } else if (b.type === "list") {
      this.renderItems(b, main);
    } else {
      this.renderRaw(b, main);
    }
    el.appendChild(main);
    return el;
  }

  typeKey(b) {
    if (b.type === "heading") return "h" + Math.min(Math.max(b.level, 2), 4);
    if (b.type === "list") return /^[.\d]/.test(b.items[0]?.marker || "*") ? "ol" : "ul";
    return "paragraph";
  }

  ce(b, text, extra = "") {
    const ce = document.createElement("div");
    ce.className = "ce " + extra;
    ce.contentEditable = "true";
    ce.dataset.ph = t("ge_empty");
    ce.spellcheck = false;
    ce.innerHTML = inlineToHtml(text || "");
    ce.addEventListener("input", () => { b.dirty = true; });
    ce.addEventListener("paste", (e) => {
      e.preventDefault();
      const t = (e.clipboardData.getData("text/plain") || "").replace(/\s*\n\s*/g, " ");
      document.execCommand("insertText", false, t);
    });
    ce.addEventListener("keydown", (e) => this.onKey(e, b, ce));
    return ce;
  }

  renderItems(b, main) {
    main.innerHTML = "";
    const counters = {};
    b.items.forEach((it, k) => {
      const depth = it.marker.replace(/\d+\./, ".").length;
      const ordered = /^[.\d]/.test(it.marker);
      let label = "•";
      if (ordered) { counters[depth] = (counters[depth] || 0) + 1; label = counters[depth] + "."; }
      else for (const d in counters) if (+d >= depth) counters[d] = 0;
      const li = document.createElement("div");
      li.className = "gli";
      li.dataset.marker = it.marker;
      li.style.paddingLeft = (depth - 1) * 22 + "px";
      li.innerHTML = `<span class="mk">${label}</span>`;
      li.appendChild(this.ce(b, it.text));
      main.appendChild(li);
    });
  }

  renderRaw(b, main) {
    main.innerHTML = "";
    const view = document.createElement("div");
    view.className = "raw-view";
    view.title = t("ge_edit_raw");
    view.innerHTML = this.convert(srcOf(b)) || `<em>${t("ge_blank")}</em>`;
    const ta = document.createElement("textarea");
    ta.className = "raw-src";
    ta.spellcheck = false;
    ta.hidden = true;
    const done = document.createElement("button");
    done.className = "raw-done";
    done.textContent = t("ge_done");
    done.hidden = true;
    view.onclick = () => {
      ta.value = srcOf(b);
      view.hidden = true; ta.hidden = false; done.hidden = false;
      ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight + 4, 360) + "px";
      ta.focus();
    };
    ta.oninput = () => { b.lines = ta.value.split("\n"); b.pre = []; b.dirty = true; ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight + 4, 360) + "px"; };
    done.onclick = () => { view.innerHTML = this.convert(srcOf(b)) || `<em>${t("ge_blank")}</em>`; view.hidden = false; ta.hidden = true; done.hidden = true; };
    main.append(view, ta, done);
  }

  // ---- structure operations
  action(a, b) {
    this.collect();
    const i = this.blocks.indexOf(b);
    if (a === "del") this.blocks.splice(i, 1);
    else if (a === "up" && i > 0) [this.blocks[i - 1], this.blocks[i]] = [this.blocks[i], this.blocks[i - 1]];
    else if (a === "down" && i < this.blocks.length - 1) [this.blocks[i + 1], this.blocks[i]] = [this.blocks[i], this.blocks[i + 1]];
    this.render();
  }

  insert(index, block, focus = true) {
    this.collect();
    this.blocks.splice(index, 0, block);
    this.render(focus ? index : undefined);
  }

  plainText(b) {
    if (b.type === "list") return b.items.map((it) => it.text).join(" ");
    return b.text || "";
  }

  convertType(b, key) {
    this.collect();
    const i = this.blocks.indexOf(b);
    const text = this.plainText(b);
    let nb;
    if (key === "paragraph") nb = newBlock("paragraph", { text });
    else if (key[0] === "h") nb = newBlock("heading", { level: +key[1], text });
    else if (b.type === "list") { nb = b; nb.items.forEach((it) => { it.marker = key === "ol" ? ".".repeat(it.marker.replace(/\d+\./, ".").length) : "*".repeat(it.marker.replace(/\d+\./, ".").length); }); nb.dirty = true; }
    else nb = newBlock("list", { items: [{ marker: key === "ol" ? "." : "*", text }] });
    nb.pre = b.pre;
    this.blocks[i] = nb;
    this.render(i);
  }

  focusBlock(i, atEnd = false) {
    const b = this.blocks[i];
    const ce = b?.el?.querySelector(".ce");
    if (!ce) return;
    ce.focus();
    const r = document.createRange();
    r.selectNodeContents(ce);
    r.collapse(!atEnd);
    const s = getSelection(); s.removeAllRanges(); s.addRange(r);
  }

  // ---- keyboard
  tailHtml(ce) {
    const sel = getSelection(), range = sel.getRangeAt(0);
    range.deleteContents();
    const r = range.cloneRange();
    r.selectNodeContents(ce);
    r.setStart(range.endContainer, range.endOffset);
    const holder = document.createElement("div");
    holder.appendChild(r.extractContents());
    return holder.innerHTML;
  }

  onKey(e, b, ce) {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      if (!getSelection().rangeCount) return;
      const i = this.blocks.indexOf(b);
      if (b.type === "list") {
        const li = ce.closest(".gli");
        const k = [...b.el.querySelectorAll(".gli")].indexOf(li);
        if (!ce.textContent.trim()) { // empty item: leave the list
          this.collect();
          b.items.splice(k, 1);
          b.dirty = true;
          const np = newBlock("paragraph", { text: "" });
          if (!b.items.length) this.blocks.splice(i, 1, np); else this.blocks.splice(i + 1, 0, np);
          this.render(this.blocks.indexOf(np));
          return;
        }
        const tail = htmlToInline(this.tailHtml(ce));
        this.collect();
        b.items.splice(k + 1, 0, { marker: b.items[k].marker, text: tail });
        b.dirty = true;
        this.renderItems(b, b.el.querySelector(".blk-main"));
        const nx = b.el.querySelectorAll(".gli")[k + 1].querySelector(".ce");
        nx.focus();
        const r = document.createRange(); r.selectNodeContents(nx); r.collapse(true);
        const s = getSelection(); s.removeAllRanges(); s.addRange(r);
        return;
      }
      const tail = htmlToInline(this.tailHtml(ce));
      b.dirty = true;
      this.collect();
      const np = newBlock("paragraph", { text: tail });
      this.blocks.splice(i + 1, 0, np);
      this.render(i + 1);
    } else if (e.key === "Backspace" && b.type === "paragraph" && !ce.textContent && this.blocks.length > 1) {
      e.preventDefault();
      this.collect();
      const i = this.blocks.indexOf(b);
      this.blocks.splice(i, 1);
      this.render();
      this.focusBlock(Math.max(0, i - 1), true);
    }
  }

  // ---- formatting (toolbar)
  format(cmd) {
    const ce = document.activeElement?.closest?.(".ce");
    if (!ce || !this.host.contains(ce)) return false;
    if (cmd === "bold" || cmd === "italic") document.execCommand(cmd);
    else if (cmd === "code") {
      const sel = getSelection();
      if (!sel.rangeCount) return false;
      const inCode = sel.anchorNode?.parentElement?.closest("code");
      if (inCode) { inCode.replaceWith(...inCode.childNodes); }
      else if (!sel.isCollapsed) {
        const code = document.createElement("code");
        code.appendChild(sel.getRangeAt(0).extractContents());
        sel.getRangeAt(0).insertNode(code);
      }
    } else if (cmd === "link") {
      this.askLink(ce);
      return true; // (the answer comes later; askLink reports the change itself)
    }
    ce.dispatchEvent(new Event("input"));
    return true;
  }

  /** Ask for the address in a dialog (Alt+O / Alt+C), then link the text that was selected before it opened. */
  async askLink(ce) {
    const sel = getSelection();
    const range = sel.rangeCount ? sel.getRangeAt(0).cloneRange() : null; // the dialog takes the focus and the selection with it
    const url = await promptBox(t("ge_link"), "https://");
    if (!url || url === "https://" || !ce.isConnected) return;
    ce.focus();
    if (range) { sel.removeAllRanges(); sel.addRange(range); }
    document.execCommand("createLink", false, url);
    ce.dispatchEvent(new Event("input"));
  }
}
