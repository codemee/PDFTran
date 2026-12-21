// Small shared parts of the interface: confirm / prompt dialogs with access keys (they replace the system confirm() and
// prompt(), whose buttons cannot carry one) and the context menu.
//
// Access keys. A dialog without a text field takes the plain letter (press D to delete); a dialog with a field needs
// Alt + the letter, because the letter is typed into the field. Codes (KeyD), not characters: an IME does not matter.
// The letter is shown in the label: underlined in a Latin word, "(D)" after a Chinese one.

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");

/** The label of a button with its access key marked. */
export function keyLabel(btn, text, key, suffix = false) {
  btn.dataset.key = key;
  const i = text.indexOf(key) >= 0 ? text.indexOf(key) : text.toLowerCase().indexOf(key.toLowerCase());
  const latin = !suffix && (/^[\x00-\x7f]*$/.test(text) || (i >= 0 && /[A-Za-z]/.test(text[i])));
  btn.innerHTML = latin && i >= 0
    ? esc(text.slice(0, i)) + "<u>" + esc(text[i]) + "</u>" + esc(text.slice(i + 1))
    : esc(text) + "(<u>" + key + "</u>)";
}

/** Key presses of a dialog: the buttons with a `data-key`, with Alt (`withAlt`) or without. */
function keysOf(dlg, withAlt) {
  dlg.addEventListener("keydown", (e) => {
    if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey !== withAlt || e.repeat) return;
    const b = [...dlg.querySelectorAll("button[data-key]")].find((x) => e.code === "Key" + x.dataset.key);
    if (!b || b.disabled) return;
    e.preventDefault();
    b.click();
  });
}

function makeDialog(cls) {
  const dlg = document.createElement("dialog");
  dlg.className = "popdlg " + cls;
  document.body.appendChild(dlg);
  return dlg;
}

/** Ask a yes / no question; resolves true for the OK button. `danger`: the OK button is red and the focus starts on Cancel. */
export function confirmBox(message, { ok, okKey, cancel = t("cancel"), cancelKey = "C", danger = false } = {}) {
  return new Promise((resolve) => {
    const dlg = makeDialog("confirm");
    dlg.setAttribute("role", "alertdialog");
    const msg = document.createElement("p");
    msg.className = "pd-msg";
    msg.textContent = message;
    const actions = document.createElement("div");
    actions.className = "dlg-actions";
    const sep = document.createElement("span");
    sep.className = "sep";
    const no = document.createElement("button");
    no.type = "button";
    keyLabel(no, cancel, cancelKey);
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = danger ? "danger" : "primary";
    keyLabel(yes, ok, okKey);
    no.onclick = () => dlg.close("");
    yes.onclick = () => dlg.close("ok");
    actions.append(sep, no, yes);
    dlg.append(msg, actions);
    dlg.setAttribute("aria-label", message.split("\n")[0]);
    keysOf(dlg, false);
    dlg.addEventListener("close", () => { const r = dlg.returnValue === "ok"; dlg.remove(); resolve(r); });
    dlg.showModal();
    (danger ? no : yes).focus();
  });
}

/** Tell the user something that must not be missed (the status bar is easy to overlook): a message box with one OK button. */
export function alertBox(message, { ok = t("ok"), okKey = "O" } = {}) {
  return new Promise((resolve) => {
    const dlg = makeDialog("confirm");
    dlg.setAttribute("role", "alertdialog");
    const msg = document.createElement("p");
    msg.className = "pd-msg";
    msg.textContent = message;
    const actions = document.createElement("div");
    actions.className = "dlg-actions";
    const sep = document.createElement("span");
    sep.className = "sep";
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "primary";
    keyLabel(yes, ok, okKey);
    yes.onclick = () => dlg.close("ok");
    actions.append(sep, yes);
    dlg.append(msg, actions);
    dlg.setAttribute("aria-label", message.split("\n")[0]);
    keysOf(dlg, false);
    dlg.addEventListener("close", () => { dlg.remove(); resolve(); });
    dlg.showModal();
    yes.focus();
  });
}

/** Ask for one line of text; resolves the text, or null when cancelled. Alt + the letter presses a button (the field takes letters). */
export function promptBox(label, value = "", { ok = t("ok"), okKey = "O", cancel = t("cancel"), cancelKey = "C" } = {}) {
  return new Promise((resolve) => {
    const dlg = makeDialog("prompt");
    const form = document.createElement("form");
    form.method = "dialog";
    const lab = document.createElement("label");
    lab.className = "pd-msg";
    lab.textContent = label;
    const input = document.createElement("input");
    input.type = "text";
    input.value = value;
    input.autocomplete = "off";
    input.spellcheck = false;
    lab.append(input);
    const actions = document.createElement("div");
    actions.className = "dlg-actions";
    const sep = document.createElement("span");
    sep.className = "sep";
    const no = document.createElement("button");
    no.type = "button";
    keyLabel(no, cancel, cancelKey);
    const yes = document.createElement("button");
    yes.type = "submit";
    yes.className = "primary";
    keyLabel(yes, ok, okKey);
    no.onclick = () => dlg.close("");
    form.onsubmit = (e) => { e.preventDefault(); dlg.close("ok"); };
    actions.append(sep, no, yes);
    form.append(lab, actions);
    dlg.append(form);
    keysOf(dlg, true);
    dlg.addEventListener("close", () => { const r = dlg.returnValue === "ok" ? input.value : null; dlg.remove(); resolve(r); });
    dlg.showModal();
    input.select();
  });
}

// ---------------------------------------------------------------- context menu
let menu = null, menuBack = null;
export function closeMenu(restoreFocus = false) {
  if (!menu) return;
  menu.remove();
  menu = null;
  if (restoreFocus && menuBack?.isConnected) menuBack.focus();
  menuBack = null;
}

/** Show a menu at the pointer (x, y in window coordinates). items: {label, run, hint?, disabled?, danger?} or {sep: true}.
 *  Arrow keys, Home / End, Enter / Space, Esc; clicking elsewhere, scrolling, resizing or switching away closes it. */
export function showMenu(items, x, y, { keyboard = false } = {}) {
  closeMenu();
  const list = items.filter((it, i, a) => !it.sep || (i > 0 && i < a.length - 1 && !a[i - 1].sep)); // no separator at an end or twice
  if (!list.some((it) => !it.sep)) return false;
  menuBack = document.activeElement;
  const m = document.createElement("div");
  m.className = "ctx";
  m.setAttribute("role", "menu");
  for (const it of list) {
    if (it.sep) {
      const s = document.createElement("div");
      s.className = "ctx-sep";
      s.setAttribute("role", "separator");
      m.append(s);
      continue;
    }
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("role", "menuitem");
    b.className = "ctx-item" + (it.danger ? " danger" : "");
    b.disabled = !!it.disabled;
    b.textContent = it.label;
    if (it.hint) { const h = document.createElement("span"); h.className = "ctx-hint"; h.textContent = it.hint; b.append(h); }
    b.onclick = () => { closeMenu(true); it.run(); };
    b.addEventListener("mouseenter", () => { if (!b.disabled) b.focus({ preventScroll: true }); }); // one highlight: the item the pointer is on
    m.append(b);
  }
  m.tabIndex = -1;
  document.body.append(m);
  menu = m;
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 4)) + "px";
  m.style.top = Math.max(4, Math.min(y, innerHeight - r.height - 4)) + "px";
  const items_ = () => [...m.querySelectorAll(".ctx-item:not(:disabled)")];
  m.addEventListener("keydown", (e) => {
    const all = items_(), i = all.indexOf(document.activeElement);
    if (e.key === "ArrowDown") all[(i + 1) % all.length]?.focus();
    else if (e.key === "ArrowUp") all[i < 0 ? all.length - 1 : (i - 1 + all.length) % all.length]?.focus();
    else if (e.key === "Home") all[0]?.focus();
    else if (e.key === "End") all[all.length - 1]?.focus();
    else if (e.key === "Escape") closeMenu(true);
    else if (e.key === "Tab") { closeMenu(true); return; }
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  // opened with the mouse: nothing is highlighted until the pointer or an arrow key picks an item; with the keyboard: the first one
  (keyboard ? items_()[0] ?? m : m).focus({ preventScroll: true });
  return true;
}
// closing: a press outside, the window changing, scrolling (the menu would hang where the text used to be)
document.addEventListener("pointerdown", (e) => { if (menu && !menu.contains(e.target)) closeMenu(); }, true);
document.addEventListener("scroll", () => closeMenu(), true);
window.addEventListener("resize", () => closeMenu());
window.addEventListener("blur", () => closeMenu());
