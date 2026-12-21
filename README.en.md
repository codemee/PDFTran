# PDFTran

[繁體中文](https://github.com/codemee/PDFTran/blob/main/README.md) | **English**

Translate text-based PDFs into **Traditional Chinese AsciiDoc**, and review them side by side: original PDF page on the left, translation on the right.

![Side-by-side view](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/main.en.png)

## Features

| Feature | Description |
|---|---|
| Page-by-page | Each page is translated together with the **previous page's source and translation** for continuity |
| Cross-page paragraphs | A last paragraph that obviously doesn't end is **merged into the next page's request**; the result belongs to the page where it starts; this also works when a figure, its caption or a footnote follows the unfinished paragraph |
| Glossary | Key terms are collected while translating; edit them and only the affected pages are re-translated |
| Page rows | **One page per row**: that page's PDF on the left, its translation on the right, **same height** and top-aligned; scrolling or paging moves both together (a long translation scrolls inside its card) |
| Graphical editor | Edit a page's translation **WYSIWYG** (headings, paragraphs, lists, bold / italic / code / links), or switch to AsciiDoc source; manual edits are flagged "edited" |
| AsciiDoc output | Source pages are marked with `// @page N` comments, usable by any AsciiDoc tool |
| Picture extraction | **Pictures in the PDF (photos, screenshots, illustrations) are extracted** and placed in the translation where they were in the original; preview, export and backups carry them along |
| LaTeX formula preview | Maths (LaTeX) in the translation is **drawn as typeset formulas**, inline and display, offline |
| Export | One click exports the translation as a **PDF with bookmarks and page numbers** (adjustable text size, 12 pt by default with a "Default" button; table headers repeat across pages; layout shows progress and can be cancelled), an **ePUB** that e-readers can reflow, a **Word** file in the styles of a template (for layout), or the raw **AsciiDoc** |
| Resume | Re-open later and continue from the first unfinished page |

## Install

**Download (no Python needed)**: get it from [Releases](https://github.com/codemee/PDFTran/releases) — Windows: `PDFTran-vX.Y.Z-windows-x64.zip`, extract and run `PDFTran.exe`; macOS (Apple silicon): `PDFTran-vX.Y.Z-macos-arm64.dmg`, drag PDFTran into Applications (unsigned: right-click → Open the first time).

**Run from source** — requires [uv](https://docs.astral.sh/uv/), Python 3.12+, and an [Anthropic API key](https://console.anthropic.com/).

```powershell
uv sync
```

Enter the API key with the **API key** button (the key icon, in the "…" panel at the top right) in the UI, or set the `ANTHROPIC_API_KEY` environment variable beforehand.

## Usage

### 1. Start the UI

```powershell
uv run pdftran serve
```

Your browser opens <http://127.0.0.1:8765/>.

### Desktop app mode

If you'd rather not use a browser, run it in an embedded window (pywebview); or use the packaged `PDFTran.exe` (see [packaging notes](https://github.com/codemee/PDFTran/blob/main/docs/en/windows-packaging.md)):

```powershell
uv sync --extra desktop
uv run pdftran
# or: uv run pdftran-app (same thing)
```

- Same UI as the web version; data lives in the same per-user folder.
- Only one window at a time; launching again says it is already running.
- On Windows the window has **no system title bar**: the top toolbar doubles as the title bar, with minimize / maximize / close at the top right; empty space drags, a double-click maximizes, all edges resize, and Windows 11 Snap Layouts work (details in the [title-bar notes](https://github.com/codemee/PDFTran/blob/main/docs/en/windows-titlebar.md)). Add `--native-titlebar` to get the system title bar.
- On macOS the traffic lights stay but the title bar is transparent: the top toolbar doubles as the title bar, empty space drags and a double-click zooms the window (details in the [macOS title-bar notes](https://github.com/codemee/PDFTran/blob/main/docs/en/macos-titlebar.md)).
- `pdftran --version` prints the version; `pdftran serve` is browser mode.
- Data that earlier builds kept in `%APPDATA%\PDFTran` is **copied** to the new place on first launch (the old copy is not deleted).
- Windows needs the [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) (built into Windows 11).

### 2. Toolbar

![Toolbar](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/toolbar.en.png)

Buttons are icons only: **hover an icon to see its label** (tooltip). Each function sits where it belongs:

| Where | Icon | Function |
|---|---|---|
| Top left | Document plus | Open PDF (creates a new project) |
| | Box with a down arrow (into the box) | **Import project**: pick a project `.zip` exported elsewhere |
| | Box with an up arrow (out of the box) | **Export project**: back up the current project as a `.zip` (greyed out with no project open) |
| | Trash can | **Remove project**: delete the current project (greyed out while translating) |
| The *original PDF* row | Play | Start / continue translating; becomes `Re-translate all` (a refresh icon) when everything is done; both states have no fill, like the other buttons |
| | Square | Stop (only while translating) |
| | Refresh (orange icon) | Re-translate affected pages (appears after a glossary edit; the corner number = pages) |
| | Image (toggle) | Attach the whole page picture when translating (off by default; a light-blue fill when on; costs more, see below) |
| | Crop frame (toggle) | **Mark a figure by hand**: when on, **drag a frame** around a figure on the source page and it is inserted into the translation (see below); greyed out while translating |
| | Book | Glossary |
| | ◀ ▶ and "page N / M" | Paging (at the right of that column); **type a page number** into the middle box and press Enter to jump there (out-of-range numbers stop at the first / last page; Esc cancels) |
| The *translation* row | A−　14　A+ | **Font size of the translation** (11–28 px); click the number to reset to the default 14; the setting is remembered |
| | Down arrow | Export to PDF / ePUB / AsciiDoc / images (only once everything is translated) |
| Top right | "…" | Opens a panel with the three items below (each with a text label) |
| In the "…" panel | Globe / "中" / "EN" | **UI language** (three states, see below) |
| | Half circle / sun / moon | **Colour theme** (three states, see below) |
| | Key | API key (the model can also be changed in its dialog; the app version is shown next to its title); the dot on the "…" button and next to the key: green = set, red = not set |

The font size applies to both the viewer and the graphical editor; headings scale with it.

![The "…" panel](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/more-panel.en.png)

**In a narrow window**: the project list's right edge lines up with the right edge of the PDF pane; when the project buttons after it (open, import, export, remove) do not fit, they move into a "»" panel next to the list. The minimum window width is 625 px.

### Keyboard shortcuts

Tooltips show the shortcut. Windows / Linux use **Alt**; on macOS **Alt** becomes **⌘** (**⌘,** opens settings; text size is **⌘+** / **⌘−**). While a dialog is open the shortcuts pause, and **Esc** closes it. The macOS shortcuts are not verified on a real Mac.

**Access keys** (Windows / Linux only; macOS has no such convention, so none are added): the buttons of dialogs have an underlined letter (in the Chinese UI the letter in brackets, like 儲存(S)); press **Alt+letter** to run one, for example Save / Cancel / the export formats in the glossary, settings and export dialogs. Field labels have one too: **Alt+letter** jumps into the field (in Settings, **Alt+M** opens the model list).

**Confirmation boxes** (discard an edit, delete a project, retranslate a page you edited by hand, delete a figure, close the window) are dialogs of the app, not of the system:

| Case | Keys |
|---|---|
| Nothing to type (confirmations) | Just press the letter shown on the button, e.g. **D** for "Delete(D)", **C** for "Cancel(C)". In destructive confirmations the focus starts on Cancel, so Enter never deletes by accident |
| Something to type (e.g. inserting a link) | **Alt+letter**, e.g. **Alt+O** for OK, **Alt+C** for Cancel |

| Shortcut | Action |
|---|---|
| **Alt+O** | Open a PDF |
| **Alt+R** | Start / resume translating; stop while it runs |
| **Alt+Shift+R** | Translate the current page again |
| **Alt+D** | Edit the current page |
| **Alt+T** | Retranslate the affected pages (only shown when some pages need it) |
| **Alt+G** | Glossary |
| **Alt+E** | Export |
| **Alt+I** / **Alt+F** | Show pictures / mark a figure in the PDF |
| **Alt+K** | Settings (API key) |
| **Alt+P** | Switch project (focus the project list) |
| **Alt+N** | Jump to the page box; type a number and press Enter |
| **Ctrl++** / **Ctrl+−** | Larger / smaller translation text |
| **PageUp / PageDown / Home / End** | Page through the book |
| **Ctrl+S** | Save the page being edited |
| **Ctrl+Enter** | Save, in the glossary dialog |
| **Ctrl++** / **Ctrl+−** / **Ctrl+0** | In the picture viewer: zoom in / out / fit the window |
| **Shift+F10** (or the menu key) | Open the context menu at the current position |

"The current page" is the one shown in the page box.

### Context menus

Right-click in the places below (pages being edited and input fields keep the system menu). While a menu is open use **↑ ↓ Home End** to move, **Enter** to run, **Esc** to close.

| Right-click on | Items |
|---|---|
| Selected text | Copy; **Add to glossary…** (Chinese goes into the "Translation" field, English into "Source", the cursor lands in the other one) |
| A figure in the translation | Save as file, view larger, copy picture, move up / down one block; "Delete this figure" only for figures marked by hand |
| A formula in the translation | Copy TeX, copy as latexmath, save as SVG |
| A code block in the translation | Copy code, copy as an AsciiDoc block (`[source,lang]` when it has a language) |
| A translation page | Edit this page, retranslate this page, copy this page (AsciiDoc / plain text) |
| A page of the original PDF | Retranslate this page, copy the page's source text (empty for scans, which have no text layer), mark figures on this page |

The shortcut of an item is shown at its right.

### UI language and colour theme

Same mechanism, icons and palette as the sibling project [TubeTran](https://github.com/codemee/tubetran): two **three-state buttons** in the "…" panel at the top right; each click goes to the next state and the icon shows the current one.

| Button | States (in order) | Icon |
|---|---|---|
| UI language | Follow system (default) → 繁體中文 → English | globe → 中 → EN |
| Colour theme | Follow system (default) → Light → Dark | half-filled circle → sun → moon |

![Dark theme with the English UI](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/theme-dark.en.png)

- The light theme is the palette of every other screenshot here (blue accent, yellow primary buttons).

- **Follow system**: the language comes from the system / browser language (Chinese → Traditional Chinese, anything else → English); the theme follows the system's light / dark setting and changes as soon as the system does.
- **Dark palette**: deep violet background, purple accent, neon-green highlights and orange warnings, the same as TubeTran's dark theme. PDF pages and figures stay on white.
- It only affects the **interface**: the translation is always Traditional Chinese. In the English UI, the backend's error messages are shown in English (technical messages without a mapping stay as they are).
- The choice is saved in `settings.json`, so it is remembered next time (including in the desktop app, whose port changes on every launch). Pick "Follow system" again to go back to the default.
- 中文說明：[README.md](https://github.com/codemee/PDFTran/blob/main/README.md)
### Pictures

![Pictures in the translation](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/figures.png)

When a PDF is opened, the **pictures** on its pages are saved as files; while translating, a picture marker stands where each one was, so the translation shows the picture at the same place, and its caption is translated and follows it.

| Item | Details |
|---|---|
| What is extracted | Raster pictures: photos, screenshots, scanned illustrations, charts embedded as pictures |
| Vector figures | Figures drawn with lines and text (flowcharts, network diagrams, function plots…): when one sits **right next to a caption** ("Figure 1-2 …", "圖 1-2 …", below or above it) it is extracted together with its labels and saved as an **SVG vector figure** (no blur when enlarged; the text in it is turned into paths, so no fonts are needed) |
| Text in a figure | The text in a figure ("Input layer", "Bias"…) is **taken out and translated**, and shown as a table under the figure (see below); the figure itself is not changed |
| What is not | Tiny dots and rules (< 10 pt), symbols inside a line of text, page-sized backgrounds, logos or ornaments repeated **in the same place** on page after page, pictures in the header / footer area; tables and shaded text boxes (only rectangles and horizontal / vertical lines, handled as ordinary text). Symbols and small icons **are kept**, and so is the same picture used again in other places (such as the icon of each box in a book); what was left out is reported in the status bar when a project is opened |
| Text in a picture | Short labels inside a picture (axis ticks, legends) are not translated as separate text; the picture is shown as it is. The caption ("Figure 1.7 …") is ordinary text and is translated |
| Where they live | The project's `images/` folder (raster `p002-1.png` = page 2, first picture; vector `p002-v1.svg`); the translation refers to them as `image::images/p002-v1.svg[圖片]` |
| Export | **PDF and ePUB** include them (ePUB keeps the SVG as vector; the PDF draws the SVG as a picture at 3× its size); **AsciiDoc** becomes a `.zip` (the `.adoc` plus `images/`) when there are pictures, otherwise they would be lost; **Export project** packs them too |
| Downloading figures | **One**: hover a figure in the translation and press the download button in its top-right corner (the zoom window's toolbar has one too); it is saved under its original name (e.g. `p002-v1.svg`). **All**: "Images" in the export window packs every figure of the translation into one `.zip` |
| Editing | In the graphical editor a picture block shows as the picture (click to edit its source); deleting that line removes the picture |

- **The table of a figure's text**:

  ![A figure and its text](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/figure-text.png)

  - After the picture line the source carries the text inside the figure that needs translating; the model translates it and the program lays it out as an "original | translation" table: **when the caption follows the figure directly the table goes after the caption**, otherwise right under the figure.
  - Numbers, units, plain symbols and variable names (x₀, w₁, z, +) are not listed; with nothing to translate there is no table.
  - It is an ordinary AsciiDoc table, so you can edit the translations in the editor; PDF and ePUB exports have it too.
  - Text in a raster picture (a photo, a screenshot) is handled when it is part of the PDF's text layer; **pixel text inside an image (a scan) is not**, since there is no text to take.
- **Vector figures are judged by how they are drawn, no caption needed**: a figure drawn by a plotting or diagram tool is not a picture in the PDF but a pile of drawing commands. A drawing made of **curves and slanted lines** is a figure (icons, symbols, sketches, diagrams), whatever its size and with or without a caption; thin lines and outlined boxes next to it (the nodes of a flow chart) and the short labels on it join the same figure, and those labels are not translated separately. Tables, shaded text boxes and rules are made of rectangles and horizontal / vertical lines only and are not taken for figures; neither is a drawing with running text on it (a rounded text box) or one in the header / footer band. **A figure drawn only with horizontal / vertical lines** (say a flow chart of boxes and right-angle connectors) still needs a "Figure N" caption to be found; for a missed one switch on "**attach the whole page picture**" or frame it yourself with "**Mark a figure by hand**" (below). A paragraph that merely mentions a figure ("Figure 1-7 shows …") is not taken for a caption.
- **A figure made of many small pictures becomes one**: a network diagram made of dozens of small icons (routers, servers, phones…) and the lines between them is merged into **one complete figure** instead of a string of small pictures; the caption stays text. A symbol inside a caption (the ♦ of "Figure 1.5 ♦ …") is recognised too, so the caption is no longer translated twice.
- **Move a figure**: hover over a figure in the translation and three buttons appear at its right: **download, ↑, ↓**. ↑ / ↓ move the figure up or down by **one block** (a paragraph, a heading or a whole list is one block), with no need to edit the AsciiDoc. The figure's text table directly below it **moves with it**; a page you moved a figure on is marked *edited*, so *Retranslate* asks first (a retranslation puts the figure back where the model places it). Not possible while translating.
- **Mark a figure by hand** (for figures the detection misses):
  1. Click the **crop frame** icon in the *original PDF* row to turn it on (the icon changes colour; not available while translating).
  2. **Press and drag** on a source page to frame the whole figure and release; a frame that is too small (just a click) is ignored. **Esc** cancels a drag; Esc again (or clicking the icon) turns the mode off.
  3. The area is saved as an SVG (a PNG when it is too big or cannot be one); the text inside the frame becomes part of the figure and is **not translated separately** (a caption is excepted: it is translated as usual; so is a text block only partly inside the frame).
  4. The figure goes to a fitting place in the translation: before the caption with its number when there is one, otherwise by how much text lies above and below it on the page (a figure right above a heading goes before that heading in the translation); fix it with the **↑ ↓ buttons** next to the figure (see *Move a figure* below) if it is off. On a page that is not translated yet, the model places it when it translates.
  5. A marked figure has a blue frame; with the mode on its corner shows a **✕** to delete it (the text comes back). Framing an existing figure (found by the detection or marked earlier) **replaces** it.
  - On a page that is already translated, the text that was inside the frame **stays in the translation**: use the page's *Retranslate* to fold it into the figure.
  - Hand-marked figures are protected: a new picture extraction or a new page plan does not overwrite them.
- **Figure and table size**: figures **scale with the font size** (A− / A＋); next to it two sliders set the **figure zoom** (a multiplier on top of the font-based size) and the **table font** (50%-150%; tables are already a little smaller than body text with tighter cells). Click the percentage to reset to 100%; the settings are remembered.
- **Figure zoom window**: **click a figure** to open a zoom window - ＋ / − or Ctrl+wheel to zoom, drag to pan, "100%" to fit the window, Esc to close.
- **Old projects get their pictures automatically**: pictures are extracted by scanning the whole PDF when a project is created (a PDF is opened); a project made before this feature, or before a later improvement of the detection (e.g. before vector figures), is **scanned once the first time it is opened**; the status bar tells you how many pictures were added; a vector figure an earlier version saved as a PNG is **replaced by an SVG**, other pictures a page already has are left alone. **Translating the text in a figure needs the model, so an old page gets its table only when that page is translated again**. On pages already translated the picture goes before the caption **with the same number** ("圖 1-2" for "Figure 1-2"), else before the first figure caption, else at the end of the page; fix the position with ↑ ↓ in the graphical editor. When you re-translate later, pictures are placed by their position in the original. Importing a project file exported by an older version works the same way.
- **Page planning of old projects**: older versions only checked the last block of a page for an unfinished paragraph, so a figure, caption or footnote after it hid the problem and the sentence was cut in two at the page end. For such an old project, "**re-translate all**" first **re-plans the pages** (the glossary is kept; the old translations are replaced anyway); translating only the missing pages leaves the plan alone.

### Maths (LaTeX)

![Formula preview](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/math.png)

LaTeX formulas in the translation are drawn with the bundled [KaTeX](https://katex.org/) (no network needed). A `]` inside a formula (such as `[0,1]`) that the model left without its backslash is escaped to `\]` automatically when a page is saved or a project is opened, so it no longer shows as red source. **Formulas can be saved as SVG**: hover a formula and press its download button (beside a display formula, above the top-right corner of an inline one), or press "Formulas" in the export window to pack every formula, one SVG each, into a `.zip` (`p012-eq3.svg` = formula 3 of page 12; the SVGs are made by the bundled [MathJax](https://www.mathjax.org/), with the glyphs turned into paths so no fonts are needed). While translating, the model writes formulas in the AsciiDoc syntax below, and you can type them yourself when editing:

| Kind | Syntax | Example |
|---|---|---|
| Inline | `latexmath:[formula]` (`stem:[formula]` works too) | `latexmath:[E = mc^2]` |
| Display (own line) | a `[latexmath]` block between `++++` lines | below |

```asciidoc
[latexmath]
++++
\int_0^\infty e^{-x^2}\,dx = \frac{\sqrt{\pi}}{2}
++++
```

- Formulas extracted from a PDF are often loose symbols; the model rebuilds them as LaTeX from context and keeps the original text when unsure. **Turning on "attach the whole page picture"** helps a lot, since the model can see the formula.
- A bad formula shows its faulty part in red and never breaks the page; `\(…\)` inside code blocks or inline code is not treated as maths.
- **Editor**: display formulas are drawn live (click to edit the source); inline formulas inside a paragraph show as `latexmath:[…]` source while editing and become formulas in the viewer once saved.
- **Export**: ePUB embeds MathML (readers that support it draw formulas); the PDF draws every formula as a picture (MathJax; inline ones sit on the text baseline, too-wide ones shrink to the page width) and falls back to the LaTeX source (purple monospace) only for a formula that cannot be drawn.

### Code syntax colouring

While translating, the model labels code blocks with their language (`[source,python]` and the like), and the **preview** colours such blocks accordingly (bundled [highlight.js](https://highlightjs.org/), no network needed; separate colours for the light and dark themes). A block without a language, or with one that is not known, stays plain text instead of being guessed; exported PDF / ePUB are coloured too. Pages translated before this feature have no language label: re-translate the page, or switch the editor to the AsciiDoc source and add a `[source,python]` line above the `----`.

### Status bar

The **status bar** at the bottom of the window shows the result of operations and the current progress:

![Status bar](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/statusbar.png)

| Colour | When | Examples |
|---|---|---|
| Grey (normal) | No message | "demo · 3 / 3 pages translated"; "Ready" before a PDF is open |
| Blue (working) | Busy; the dot pulses | "Uploading and parsing the PDF…", "Translating page 2… (1 / 3 done)" |
| Green (success) | An action finished; fades after 10 s | "Exported as PDF: …", "Translation finished, 3 pages — ready to export", "Saved changes to page N" |
| Blue (notice) | A result worth noticing; fades after 12 s | "Glossary saved; 3 pages marked as stale", "Translation stopped" |
| Red (error) | Something failed; **stays** until dismissed | "Page 3 failed: …" — close it with the ✕ at the right |

### Animations while translating

![Translating](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/translating.png)

| When | What you see |
|---|---|
| After pressing *Start translating* and before the first page begins (connecting to the model takes a moment) | A **"Starting translation…"** card at the top (a spinner); the play button turns into a spinner and the status bar says "Starting translation…"; the card goes away when the first page begins |
| A page is **being translated** | A **semi-transparent overlay on BOTH the PDF page and its translation card**, with a single scan line sweeping top to bottom (no other horizontal or flashing effects); the card's outline turns blue |
| At the same time | A message **"Translating page N…"** stays fixed in the **middle of the window**; you see it wherever you have scrolled, and **clicking it jumps to that page** (the same message in the status bar is clickable too) |

![The message stays in the middle when scrolled to another page](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/translating-scrolled.png)
| It moves to the next page | The overlay follows to the next page and the previous one disappears |
| The status bar | Reads **"Translating page N… (done / total)"**; **click that message to scroll to the page being translated** |

If the system is set to *reduce motion*, the scan line and the pulsing are turned off, leaving a static overlay and a slowly turning spinner.

### 3. Workflow

| Step | Action |
|---|---|
| ① | Click **Open PDF** (the document-plus icon) in the toolbar and pick a file; or simply **drag the PDF into the window** (dragging in a project backup `.zip` imports the project); the PDF **can be browsed on the left at once** while its text and pictures are read in the background; a progress card at the bottom shows the percentage and has a **Cancel** button (it stops and removes the half-made project); translating and exporting wait until reading is done |
| ② | Click **Start translating** (the play icon); finished pages appear on the right immediately |
| ③ | Each PDF page and its translation form one row and scroll together; page with the **◀ ▶** buttons or **PageUp / PageDown** (**Home / End** for first/last); scrolling snaps to page tops |
| ④ | Want to fix it yourself? Click **編輯** (Edit) on that page to open the graphical editor (below), **儲存** (Save, or Ctrl+S); **取消** discards |
| ④′ | Not happy with a page? Click its **重譯此頁** (Re-translate); the next page becomes "stale" because its previous-page context changed |
| ⑤ | Click **Glossary** (the book icon), edit and save; pages containing the changed terms become stale, then click **Re-translate affected pages** (the orange refresh icon; the number in its corner is the page count) |

#### Editing notes

![Graphical editor](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/gedit.png)

| Action | How |
|---|---|
| Edit text | Click into a heading / paragraph / list item and type |
| Bold, italic, inline code, link | Select text, then **B**, **I**, **</>**, **🔗** at the top (Ctrl+B / Ctrl+I work too) |
| Split a paragraph | Press Enter in it; the text after the caret becomes a new paragraph |
| Lists | Enter adds an item; Enter on an empty item leaves the list |
| Change block type | Hover a block and use the dropdown at its top right: paragraph / heading 2–4 / list / numbered list |
| Move, delete a block | **↑ ↓ 🗑** at the block's top right |
| Add a block | **＋ paragraph / heading / list / code** at the bottom |
| Code, tables, admonitions, … | Shown rendered; **click** to edit the source, **完成** (Done) to collapse |
| Switch to source | **原始碼** (Source) at the top; **圖形** (Graphical) to come back |

> Blocks you didn't touch are written back **verbatim**, so the graphical editor can't damage your existing AsciiDoc.

- In the editor, paragraphs after `// @span N-M` continue from this page onto the next; keep that marker. Deleting it removes that carried paragraph.
- A manually edited page shows **已編輯** (edited); its text becomes the *previous-page translation* context for the following page when that is translated.
- **重譯此頁** on an edited page asks first, because re-translation overwrites your edits.
- Editing and saving are disabled while a translation is running.

### 4. Glossary

The model reports key terms while translating and they are added automatically. You can edit, add, or delete them:

![Glossary](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/glossary.png)

- Terms you edit or add are **locked**; the model never changes them back.
- After saving, pages whose source contains the term are marked stale:

![Stale pages](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/stale.png)

### 5. Importing, exporting and removing projects

The three buttons right of *Open PDF* in the top bar manage the **whole project** (not to be confused with the next section, which exports only the translation):

| Button | What it does | Notes |
|---|---|---|
| **Export project** | Packs the current project into `<name>.pdftran.zip` | Holds the source PDF copy, translation, glossary and progress; for **backups** or **moving to another computer**. No API key or settings inside |
| **Import project** | Reads such a `.zip` back as a new project | **Never overwrites** an existing project: a clashing name gets `-2`, `-3`; for a project exported mid-translation, the page that was running goes back to "pending" so you can carry on |
| **Remove project** | Deletes the current project | Asks first; **cannot be undone** (your original PDF file is untouched — the project holds only a copy); not possible while translating, stop first |

- A wrong file (not exported by PDFTran, missing parts, page count not matching the saved state…) is reported in red in the status bar, and no half-made project is left behind.
- The desktop app opens a "Save as" window for the export; browser mode just downloads.
- Want a copy before removing? Press **Export project** first, and import it whenever you need it back.

### 6. Export the translation (PDF / ePUB / Word / AsciiDoc)

Click the **down arrow** (Export) in the *translation* row and pick a format:

![Export dialog](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/export.png)

| Format | Good for | Content |
|---|---|---|
| **PDF** | Printing, sharing, reading as is | A4; a title page, **bookmarks** (by heading level) and page numbers; the Chinese font is embedded, so it looks right on any device |
| **ePUB** | Phones, e-readers | One file per top-level section (`==`), with a table of contents; the reader controls font and layout |
| **Word** | Handing over to the layout people who use InDesign | A `.docx`; headings, text, code, captions and tables take the **styles of the template** (such as `0章名`, `6程式`, `7圖說`) and carry the marks the template asks for (`#程`, `#圖`, `#項`, `#框`, `!!!`); pictures and formulas are PNG |
| **AsciiDoc** | Further work in other AsciiDoc tools (Asciidoctor, editors, version control) | The project's own `.adoc`, **keeping the `// @page N` markers**; the same content as at the moment of export. With pictures it becomes a `.zip` (the `.adoc` plus `images/`) |

**Word template**: in the export window press "Choose…" next to "Word template" and pick the Flag manuscript template saved as `.docx` (or `.dotx`). An old `.dot` must be opened in Word and saved as `.docx` first. The choice is remembered; "Remove" goes back to the plain built-in styles. Styles the template lacks are listed when you choose it and are made plainly at export. The rules and the marks are in the [Word export notes](https://github.com/codemee/PDFTran/blob/main/docs/en/word-export.md).

The `.adoc` normally lives in `%LOCALAPPDATA%\PDFTran\projects\<project>\<project>.adoc` (see *Output* below); this option just saves a copy wherever you like.

- The desktop app opens a "Save as" window; browser mode just downloads. The default name is the PDF's name.
- The button works only **once every page is translated** (it is greyed out while translating or when pages are still missing). Pages marked "stale" after a glossary edit still export with their current translation.
- Edits you haven't **saved** are not included (the dialog warns about that too); save first, then export.
- The content is the translation as you see it (including your manual edits); tables, code blocks, lists, bold / italic and so on are kept.
- PDF and ePUB carry no `// @page N` markers; export AsciiDoc if you need them.

### 7. Command line (no UI)

```powershell
uv run pdftran translate doc.pdf            # whole document; re-run to resume
uv run pdftran translate doc.pdf --model claude-sonnet-5-5
```

## Output

All data lives in the **per-user data folder** (Windows: `%LOCALAPPDATA%\PDFTran`; macOS: `~/Library/Application Support/PDFTran`; Linux: `~/.local/share/PDFTran`); results are in `projects/<name>/`:

| File | Content |
|---|---|
| `<name>.adoc` | Translation (AsciiDoc) |
| `glossary.json` | Glossary |
| `state.json` | Progress and per-page data (for resuming) |
| `source.pdf` | Copy of the source PDF |
| `images/` | Pictures extracted from the PDF (the folder is absent when there are none) |

Source pages are marked with comments:

```asciidoc
// @page 5

== Scheduling
...

// @span 5-6        <- this paragraph starts on page 5 and continues on page 6

The scheduler watches for newly created Pods...
```

## Settings

| Item | How |
|---|---|
| API key, model | the **API key** button (key icon, in the "…" panel at the top right; see below), or env var `ANTHROPIC_API_KEY` |
| Model | env var `PDFTRAN_MODEL` (default `claude-sonnet-5-5`) or `translate --model` |
| Data folder | env var `PDFTRAN_DATA_DIR`, or `uv run pdftran --data-dir D:\out serve` |
| UI language, colour theme | the two buttons in the "…" panel at the top right (see "UI language and colour theme"); stored in `settings.json` as `lang` (`auto` / `zh-TW` / `en`) and `theme` (`auto` / `light` / `dark`) |
| Port | `serve --port 9000` |
| Try the UI without API calls | set `PDFTRAN_FAKE=1` (placeholder text instead of real translation) |

![Settings](https://raw.githubusercontent.com/codemee/PDFTran/main/docs/images/settings.en.png)

- The key is stored in the **OS credential store** (Windows Credential Manager / macOS Keychain / Linux Secret Service) and reused on the next launch; it is **never** written to project files or `settings.json`.
- **清除金鑰** (Clear key) also deletes it from the credential store.
- If no credential store is available (e.g. headless Linux), the key only lives in memory for that run, and the settings dialog says so.
- **Model list**: once you type or paste a key, PDFTran asks Anthropic which **models that key can use** and offers them in a dropdown (the saved model is pre-selected). A wrong key is reported at once ("invalid key or no permission"), so you can check a key before saving it. The refresh icon fetches the list again. You can **only pick from that queried list** (no free typing); when the list can't be fetched (no key, network problem) the dropdown is disabled and shows just the current model, which keeps being used.
- **Attach the whole page picture when translating** (**off** by default): click the **image icon** next to the translation tools in the *original PDF* row to switch it on or off (it gets a light-blue fill when on); no need to open the settings dialog. Normally only the **text** extracted from the PDF is sent to the model; when on, each page also carries its picture (a JPEG, long edge 1400 px) so the model can judge table structure, multi-column reading order, which caption belongs to which figure, and code indentation. The text stays the **source of truth**: words that appear only in the picture are not translated. The cost: about 2,000 more input tokens per page, and it is somewhat slower. Useful for table-heavy or complex layouts; the setting is read each time you press Start.
- Clicking Start without a key opens the settings dialog automatically; the small dot on the "…" button (and on the key in the panel) is green when ready and red when no key is set.

## Limitations

- **Text-based PDFs** only. These files are refused when you open them, with a message box that says why:

  | File | Why |
  |---|---|
  | An image-only PDF | No text layer, so nothing to translate |
  | A **scan** (including one already OCR-ed, with a text layer) | Each page is made of many tiny bitmaps, so pictures and text come out in pieces; this can't be handled properly yet |
  | A password-protected PDF | Its content can't be read |

  For a scan, re-export it as a text-based PDF with another tool first.
- Text inside images is not translated; a figure drawn only with horizontal / vertical lines and without a caption is not extracted (see *Pictures* above); complex multi-column layouts follow PyMuPDF's reading order.

## More docs

- [Design notes (technical details)](https://github.com/codemee/PDFTran/blob/main/docs/en/design.md)


