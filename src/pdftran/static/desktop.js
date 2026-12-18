// Desktop app (pywebview, Windows): the frameless window's own buttons, drag region and edge resizing.
// In a browser (`pdftran serve`) there is no window.pywebview and this file does nothing.
// Approach: docs/en/windows-titlebar.md (follows FEditor's write-up and the sibling project TubeTran).
(function () {
  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;
  const topbar = $("topbar");
  const maxBtn = $("win-max");
  let api = null;
  let maximized = false;

  // Empty toolbar space (and the logo) drags the window. pywebview only honours the class on the element that is
  // clicked directly, so buttons and inputs inside the bar are unaffected. A maximized window cannot be dragged
  // (double-click the empty space or press restore).
  const dragTargets = () => [topbar, ...topbar.querySelectorAll(".brand, .sep")];

  function paint() {
    root.classList.toggle("maxed", maximized);
    maxBtn.dataset.state = maximized ? "restore" : "max";
    maxBtn.setAttribute("aria-label", t(maximized ? "win_restore" : "win_max"));
    for (const el of dragTargets()) el.classList.toggle("pywebview-drag-region", !maximized);
    $("resize-handles").hidden = maximized;
    reportMaxButton();
  }

  // Windows 11 Snap Layouts: the backend lays a transparent child window over the maximize button (WebView2 keeps
  // the mouse away from the top-level window), so report the button's position whenever it changes. With the overlay
  // in place mouse events never reach the page; the hover / pressed look is pushed by the backend (__maxButtonState).
  let lastMaxRect = "";
  function reportMaxButton() {
    if (!api || !api.set_max_button) return;
    const r = maxBtn.getBoundingClientRect(), k = window.devicePixelRatio || 1;
    const key = [r.left, r.top, r.width, r.height, k].join();
    if (key === lastMaxRect) return;
    lastMaxRect = key;
    api.set_max_button(r.left, r.top, r.width, r.height, k);
  }
  window.__maxButtonState = (s) => {
    maxBtn.classList.toggle("pointer-hover", s === 1);
    maxBtn.classList.toggle("pointer-down", s === 2);
  };

  async function toggleMax() {
    try {
      const s = await api.window_toggle_maximize();
      maximized = !!s.maximized;
      paint();
    } catch (_) {}
  }

  function setupResize() {
    for (const h of $("resize-handles").children) {
      h.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const edge = h.dataset.edge, k = window.devicePixelRatio || 1;
        const sx = e.screenX, sy = e.screenY;
        let seq = 0, pending = null, raf = 0;
        h.setPointerCapture(e.pointerId);
        api.resize_begin(edge, k);
        // one update per frame (screen coordinates × scale = physical px) so the bridge is not flooded
        const send = () => {
          raf = 0;
          if (pending) { api.resize_to(edge, pending.dx, pending.dy, ++seq); pending = null; }
        };
        const move = (ev) => {
          pending = { dx: Math.round((ev.screenX - sx) * k), dy: Math.round((ev.screenY - sy) * k) };
          if (!raf) raf = requestAnimationFrame(send);
        };
        const up = (ev) => {
          h.removeEventListener("pointermove", move);
          h.removeEventListener("pointerup", up);
          h.removeEventListener("pointercancel", up);
          move(ev); send();
          api.resize_end();
        };
        h.addEventListener("pointermove", move);
        h.addEventListener("pointerup", up);
        h.addEventListener("pointercancel", up);
      });
    }
  }

  // The drag itself is pywebview's. Here we only tell the system: when a drag really starts (a few pixels) broadcast
  // "window move started", and "ended" on release. FancyZones needs these events to show its zones on a Shift-drag
  // and to snap the window in on release. A plain click is not a drag and broadcasts nothing.
  function setupDrag() {
    let down = null, begun = false;
    topbar.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || maximized || !e.target.classList.contains("pywebview-drag-region")) return;
      down = { x: e.screenX, y: e.screenY }; begun = false;
    });
    window.addEventListener("mousemove", (e) => {
      if (!down || begun) return;
      if (Math.abs(e.screenX - down.x) + Math.abs(e.screenY - down.y) >= 4) { begun = true; api.window_move_begin(); }
    });
    const finish = () => { if (begun) api.window_move_end(); down = null; begun = false; };
    window.addEventListener("mouseup", finish);
    window.addEventListener("blur", finish);
  }

  // Closing with unsaved edits. The close button asks here; Alt+F4 / the taskbar never reach the page, so the page
  // also reports its state to the backend in advance (set_unsaved), which cancels that close and calls askLeaveThenClose.
  const unsavedMsg = () => t("unsaved_close"); // read when needed: the UI language can change
  const hasUnsaved = () => !!(window.pdftranHasUnsaved && window.pdftranHasUnsaved());
  window.askLeaveThenClose = () => {
    // Asynchronous: the backend waits for this call to return, so the question is asked after it.
    setTimeout(async () => { if (await askClose()) api.window_close(); }, 0);
    return true;
  };
  // the page's own dialog (access keys, see ui.js); the system confirm() only if the page has not set it up
  const askClose = () => (window.pdftranAskClose ? window.pdftranAskClose() : Promise.resolve(confirm(unsavedMsg())));

  window.repaintDesktop = () => { if (maxBtn) maxBtn.setAttribute("aria-label", t(maximized ? "win_restore" : "win_max")); };

  async function init() {
    if (api) return;
    api = window.pywebview && window.pywebview.api;
    if (!api || !api.window_state) { api = null; return; }
    let s;
    try { s = await api.window_state(); } catch (_) { api = null; return; }
    if (s.mac_unified) { // macOS: transparent title bar, the toolbar is the title bar; the system draws the traffic lights
      root.classList.add("mac-unified");
      for (const el of dragTargets()) el.classList.add("pywebview-drag-region");
      topbar.addEventListener("dblclick", (e) => { if (e.target.classList.contains("pywebview-drag-region")) api.window_zoom(); });
      return;
    }
    if (!s.custom) return; // the system title bar is used: no custom buttons needed
    root.classList.add("custom-chrome");
    $("win-ctrls").hidden = false;
    maximized = !!s.maximized;
    paint();
    setupResize();
    $("win-min").addEventListener("click", () => api.window_minimize());
    maxBtn.addEventListener("click", toggleMax);
    $("win-close").addEventListener("click", async () => { if (!hasUnsaved() || await askClose()) api.window_close(); });
    topbar.addEventListener("dblclick", (e) => { if (e.target.classList.contains("pywebview-drag-region")) toggleMax(); });
    setupDrag();
    let reported = "";
    setInterval(() => { // keep the backend's idea of "unsaved edits" current (cheap: only editing cards are examined)
      const now = hasUnsaved() ? unsavedMsg() : "";
      if (now !== reported) { reported = now; api.set_unsaved(now); }
    }, 800);
    // the size can be changed from outside (window managers, snapping): re-check, so the button and handles stay right
    let resizeTimer = 0;
    new ResizeObserver(reportMaxButton).observe(topbar);
    window.addEventListener("resize", reportMaxButton);
    setInterval(reportMaxButton, 2000); // safety net: the position may also change by font loading or zoom
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(async () => {
        try { const st = await api.window_state(); if (!!st.maximized !== maximized) { maximized = !!st.maximized; paint(); } } catch (_) {}
      }, 150);
    });
  }

  if (window.pywebview && window.pywebview.api) init();
  else window.addEventListener("pywebviewready", init);
})();
