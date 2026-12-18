# PDFTran Design Notes

[繁體中文](../zh-TW/design.md) | **English** | [Back to README](../../README.en.md)

## Data flow

```
PDF ──extract──▶ paragraphs per page ──plan_pages──▶ per page { own, carry_in, carry_origin }
                                                        │
                  previous page source/translation ─────┤
                  + relevant glossary terms             ▼
                                         Claude (forced tool call: submit_translation)
                                                        ▼
                                  state.json ──assemble──▶ <name>.adoc
                                                        ▼
                      FastAPI (REST + SSE) ──▶ browser: PDF.js | Asciidoctor.js
```

## Modules

| Module | Responsibility |
|---|---|
| `extract.py` | PyMuPDF blocks; font size ≥ body median × 1.15 is a heading; strips repeated headers/footers and bare page numbers; joins hyphenated line breaks |
| `carry.py` | Decides whether a page's last paragraph is unfinished |
| `pipeline.py` | `plan_pages` fixes per-page content and carry relations up front; `Project` handles state, sequential translation, resume |
| `translate.py` | Prompt, tool schema, `ClaudeTranslator`; `DemoTranslator` for trying the UI without the API |
| `glossary.py` | Term merging, locking, relevance filtering, affected-page computation |
| `adoc.py` | Assembles `.adoc`, parses page markers |
| `export.py` | Export: lays out the chapter XHTML sent by the page as a PDF (PyMuPDF `Story` with its built-in CJK fallback font; headings → bookmarks; `subset_fonts` shrinks the font) or an EPUB 3 (zip: nav + ncx, one file per chapter) |
| `docx_export.py` | Word export: writes the same chapter XHTML as a `.docx` with the style names and text marks of the Flag manuscript template (python-docx; the template is uploaded by the user, missing styles are made plainly). See [Word export notes](word-export.md) |
| `archive.py` | Project archives: `pack` zips the project folder (`source.pdf`, `state.json`, `glossary.json`, `.adoc`); `unpack` validates and creates a **new** project (`state.json` fields and types, the PDF's page count must equal the recorded one, `running` pages go back to `pending`, a clashing name gets `-2`, a failure leaves no files behind); `delete` only removes a folder under `projects/` that really is a project |
| `server.py` / `cli.py` | Web API and command line |
| `static/` | Frontend (no build step; PDF.js 6.x and Asciidoctor.js 2.2.8 vendored in `vendor/`; PDF.js |

## What the model receives

Each page's request (`build_user_message` / `user_content` in `translate.py`):

| Content | Notes |
|---|---|
| `<page_source>` | The page's extracted text (headers/footers removed; headings prefixed `[H]`) |
| `<carry_source>` | The unfinished paragraph carried from the previous page |
| `<previous_source>` / `<previous_translation>` | The previous page's source and translation |
| `<next_source>` / `<next_translation>` | **Only when a page that already has a translation is translated again**, and only if the next page does not start with a carry-over: the next page's source and (if translated) its translation. The model may answer with `previous_last_paragraph` / `next_first_paragraph` (`null` = leave, `""` = remove, text = replace) so a paragraph running over the page break is settled on both sides instead of appearing twice. Running text only: figures, code blocks and headings are never edited. A next page that was settled this way is not marked stale |
| `<glossary>` | The terms relevant to this page |
| **Page picture** (optional, off by default) | `render_page_image`: a JPEG with a 1400 px long edge (about 2,000 input tokens), the first content block of the message; the system prompt then gets one more rule (`IMAGE_RULE`): the picture is only for judging layout, the content follows `<page_source>`, and words found only in the picture are not translated |

- The UI is the toggle `#btn-images` next to the translation tools in the *original PDF* row (`aria-pressed` is the state; a click saves at once with `PUT /api/settings` and reverts if saving fails).
- Stored as `page_images` in `settings.json` (only a real `true` counts). Read once per `POST .../translate` and passed to `Project.run(page_images=…)`.
- Only **this** page's picture is attached, not the previous page's (its text is already in the context).
- If a picture can't be rendered (e.g. a damaged file) only a warning is printed and the page is translated from its text; it never fails the page.
- Scanned files without a text layer are **not supported yet**: even with pictures on, a page without text has nothing to translate.

## Cross-page paragraphs

`plan_pages` decides before translating, so results are reproducible:

| Case | Handling |
|---|---|
| Last paragraph unfinished (no sentence-ending punctuation, ends with `-` `,` `—`, or next page starts lowercase) and not a heading | Removed from the page; becomes the next page's `carry_in`, `carry_origin` = that page |
| Figures, captions or footnotes follow the unfinished paragraph | `carry.find_tail` skips the "floating blocks" at the foot of the page (`is_float`: pictures, captions, footnotes set at ≤ 90 % of the body size) and judges the **last paragraph of running text**; if it is unfinished it is taken out of that page's `own` (not necessarily the last entry) while the figure and caption stay. For the next page `first_text` (skipping leading figures, captions and small-print running heads) is the "first paragraph of the next page". The body size comes from `body_size` (median weighted by length) |
| Last page | Tail is never split off |
| A page that is entirely a continuation | Its `carry_in` is cleared and the text keeps travelling forward, preserving the original start page |

The carried paragraph's translation sits at the **end** of the starting page's block (`// @span`), so with a figure in front of it the reading order becomes "figure, caption, whole paragraph".

Old projects: a `plan_version` in `state.json` below `PLAN_VERSION` (2) means the project was planned the old way (last block only). Pressing "re-translate all" first runs `Project.replan`, which re-plans from the PDF (`own`, `images`, `carry_in`, `carry_origin`; `carry_translation` is cleared, the glossary is kept), since every page is translated again and the old translations are replaced anyway; translating only what is missing leaves the plan alone.

Progress and cancelling when a PDF is opened: `PUT /api/projects` only runs `Project.begin` (stores the PDF, counts the pages with PyMuPDF, builds empty page placeholders, `preparing = {pct, pages}`) and returns the summary, the front end opens the project at once and pdf.js reads `source.pdf` directly, so the original can be browsed immediately. `Project.prepare`, which reads text and pictures, is started in a background thread with `isolated=True`, which puts the actual reading in a **child process** (`multiprocessing` spawn, progress and result over a pipe, cancelling is `terminate`; the packaged app relies on the `freeze_support()` at the start of `cli.main`): PyMuPDF holds the GIL while it reads, so inside the same process a 1220-page book starved the web server (loading the PDF took seconds, requests nearly a second), while with a child process requests are back to tens of milliseconds. `/adoc` returns `adoc.assemble(state)` while reading (there is no file yet). In the child: `extract_pages` and `_extract_images` call `checkpoint(fraction)` per page (text, picture info and pictures take a third each); `prepare`'s `step` checks the `cancel` event and every 1 % updates `preparing.pct` and `version += 1`, which the SSE stream pushes to the progress card (`#preparing`). `save()` writes nothing while reading and `state.json` is written when it is done, so an unfinished project is not listed; at start `create_app` removes folders that have a `source.pdf` but no `state.json`. Cancel: `POST /api/projects/{id}/prepare/cancel` sets the event, `extract.Cancelled` makes the thread remove the folder and the registry entry; a failed reading sets `prepare_error`, which the front end shows before removing the project. Translating, editing, marking figures, the glossary and project export answer 409 while reading. `Project.create` stays as the synchronous `begin` + `prepare` (command line, tests).

Heading level: the model sometimes writes a chapter title with a single `=` (AsciiDoc's document title, which the viewer does not show). `adoc.fix_title_levels` turns a standalone `= Title` line outside code / passthrough blocks into `== Title`; it is applied when a translation is stored, in `page_block`, and when an old project is loaded (which also rewrites the `.adoc`); the prompt also asks for headings to start at `==`.

`]` inside formulas: AsciiDoc ends `latexmath:[ … ]` at the first `]` without a backslash, so `latexmath:[\mathbf{R}^{[0,1]}]` is cut after `[0,1`, the formula is unbalanced and shows as red source. The prompt asks for `\]`, but the model sometimes forgets. `adoc.fix_math_brackets` (with the heading fix: `adoc.tidy`) scans inline formulas line by line: a `]` that closes an inner `[`, sits inside braces or follows `\right` gets a backslash, and the first other `]` is taken as the end of the formula; escaped text is left alone (idempotent), code / passthrough blocks are skipped, and a formula with no end is kept as it is. It runs where the heading fix does: when a page (a whole run or a single page, including carried and neighbouring boundary paragraphs) or a hand edit is stored, and when an old project is loaded (which also rewrites the `.adoc`).

The model returns `carry_translation` (carry + the page's first paragraph merged into one) and `page_translation` (the rest), so the program never guesses paragraph boundaries. A false positive is cheap: a complete paragraph merely gets translated with the next page.

## Page marker spec

AsciiDoc comment lines, invisible in any renderer:

| Marker | Meaning |
|---|---|
| `// @page N` | Start of page N's translation block (the frontend splits on it) |
| `// @span N-M` | A paragraph inside page N's block that actually runs from page N to M (does **not** start a new block) |

A carried paragraph belongs to its starting page, so page N's block is only complete once page N+1 is translated.

## Desktop app (`desktop.py`)

| Item | Approach |
|---|---|
| Structure | uvicorn in a background thread (`127.0.0.1`, random free port) + a pywebview window loading it; closing the window stops the server |
| Local API protection | A random token per launch; the window opens `/?token=…`, the server sets an `HttpOnly; SameSite=Strict` cookie and redirects to `/`; requests without the cookie get 401 (not enabled in web mode) |
| Single instance | Binds a fixed local port `49213` (override with `PDFTRAN_INSTANCE_PORT`); a bind failure means another instance is running |
| WebView storage | `storage_path` points to `<data dir>/webview`, never the install dir |
| Window icon | `webview.start(icon=…)` points at `static/logo/pdftran.ico` (on macOS the icon is the logo on its own squircle plate, `scripts/make_macos_icon.py`; the packaged `.app` passes no `icon`, so the Dock keeps the bundle's `.icns` at a fixed size whether or not the app is running); `SetCurrentProcessExplicitAppUserModelID` makes the taskbar show our icon, not python.exe's |
| DPI | Per-monitor DPI awareness (PerMonitorV2) is declared before any window exists, so size/position are right on mixed-scale monitors |
| No console | A windowed exe has `sys.stdout` = None: with arguments it attaches to the parent terminal, otherwise it writes `<data dir>/pdftran.log`; if the window can't open, a dialog explains why (including how to unblock files) |
| Dependency | pywebview is optional (`--extra desktop`); the CLI/web versions don't need it |

## Manual page editing

| Item | Description |
|---|---|
| Unit of editing | One block per page: `page_block(n)` = the page translation + paragraphs carried from this page onto later pages (separated by `// @span n-m`) |
| Saving | `parse_block` reverses it: text before the first `@span` becomes `translation`; each `@span` body is written back to that later page's `carry_translation`; stray `// @page` lines are removed; a `@span` not starting at this page is treated as plain text |
| Deleting a marker | That carried paragraph's `carry_translation` is cleared (text left in place merges into the page translation) |
| Flags | `page.edited` (this page) and `page.carry_edited` (its carried paragraph was changed); the summary's `edited` is either. Machine re-translation clears them |
| Status | A `pending`/`error` page that is hand-written becomes `done`; the next page is NOT marked `stale` |
| Restriction | 409 while a translation is running |
| Frontend | Card states: view / graphical edit (default) / source (textarea); SSE reloads never overwrite a card being edited; leaving with unsaved text prompts |

### Graphical editor (`static/gedit.js`)

There is no mature, lossless WYSIWYG for AsciiDoc; round-tripping through HTML silently breaks tables, admonitions, attributes. So the editor is **block-based**:

| Item | Description |
|---|---|
| Parsing | `parseBlocks`: headings, paragraphs and lists are editable; code listings (`----`/`....`), tables, admonitions, attribute lines, block macros, description lists, paragraphs with hard breaks, etc. are `raw`/`code` and **kept verbatim**; `// @span` is a non-editable divider |
| Lossless | Each block keeps its source lines; only modified (`dirty`) blocks are regenerated. `scripts/gedit_check.py` verifies on real projects that `parse → serialize` equals the original line by line |
| Inline syntax | AsciiDoc ↔ HTML covers bold / italic / inline code / links only; anything else is plain text and is never rewritten |
| Constrained vs unconstrained | A mark adjacent to word characters (including CJK) is emitted as `**`, `__`, double backticks (unconstrained), otherwise Asciidoctor would not render it |
| Input | contenteditable; paste is plain text; Enter splits a paragraph / adds a list item; the toolbar uses `execCommand` (supported by Chromium / WebView2) |
| Check | `uv run --with playwright python scripts/gedit_check.py <server url>` (read-only); not in `pytest` because it needs a browser |

## Data folder (desktop-app friendly)

| Path (relative to the user data folder) | Content |
|---|---|
| `projects/<id>/` | One project per PDF: `source.pdf`, `state.json`, `glossary.json`, `<id>.adoc` |
| `settings.json` | Preferences (model name, text size, zoom, language, theme, `last_project` = the project that was open last, opened again at the next start). **The API key is not in this file**: it is stored in the OS credential store (`credentials.py` via `keyring`, service `PDFTran`); with no store available it stays in memory only |

The folder is resolved by `paths.py`: Windows `%LOCALAPPDATA%\PDFTran`, macOS `~/Library/Application Support/PDFTran`, Linux `$XDG_DATA_HOME` or `~/.local/share/PDFTran`; override with `PDFTRAN_DATA_DIR` or `--data-dir`. The app never writes to its install directory or the current working directory, so it also works when packaged read-only.

## State

`<data dir>/projects/<id>/state.json`

| Field | Description |
|---|---|
| `pages[].status` | `pending` / `running` / `done` / `stale` / `error` |
| `pages[].own` | The page's paragraphs (tail removed) |
| `pages[].carry_in` / `carry_origin` | Unfinished paragraph from the previous page and its start page |
| `pages[].translation` / `carry_translation` | Page translation / carried paragraph translation |
| `glossary[]` | `source`, `target`, `note`, `first_page`, `locked` |

On reload, a leftover `running` is reset to `pending`.

## State transitions

| Event | Result |
|---|---|
| Single-page re-translation finishes | The next page becomes `stale` only if this page's **last paragraph** changed (the end of the context it was translated with) and the model did not already settle the next page's first paragraph |
| A page's translation reports new glossary terms | Other translated pages whose source contains a new term **and whose translation does not use its target** become `stale` (`glossary.inconsistent_pages`; pages that already use the same rendering are left alone) |
| Glossary saved | `done` pages whose source contains an added / re-translated / removed term become `stale` |
| Translation error | That page is `error` and the batch stops; start again to resume from it |

**Why a page needs retranslating**: every time a page becomes `stale` the reason is kept in its `stale_why` (`pipeline._mark_stale`; cleared by a new translation; `pages[].why` in the summary): `new_term` (a term added while translating page N), `edit_term` (a glossary edit, with the old rendering in `old`), `context` (the previous page was translated again and its last paragraph changed). The front end shows it in a hover panel on the "needs retranslation" badge and marks the words with a highlighter, in the translation (`markView`) and on the PDF (`GET /api/projects/{id}/pages/{n}/find?q=…`, PyMuPDF `search_for`, page-fraction boxes, only asked for pages near the window). Each translated page also gets `translated_at`.


## Glossary rules

- The model reports via `new_terms`; an existing source (case-insensitive) is **never overwritten**.
- Terms the user adds or re-translates get `locked = true` and are never changed by the model.
- Each request carries only terms that occur in the page source plus the carried paragraph, to save tokens.

## API

| Method & path | Description |
|---|---|
| `GET /api/projects` | List projects |
| `PUT /api/projects?name=x.pdf` | Upload a PDF (raw bytes as body) and create a project |
| `GET /api/projects/{id}` | Summary + glossary |
| `GET /api/projects/{id}/pdf` / `adoc` | Source PDF / current AsciiDoc |
| `POST /api/projects/{id}/translate` | `{"pages": "pending" \| "stale" \| "all" \| [n,…]}` |
| `POST /api/projects/{id}/stop` | Stop after the current page |
| `GET` / `PUT /api/projects/{id}/pages/{n}` | Get / save page n's AsciiDoc (`{"text": …}`) |
| `GET /api/projects/{id}/images/{name}` | A picture extracted from the PDF (PNG / JPEG) |
| `GET /api/projects/{id}/adoc-bundle` | Zip of the `.adoc` plus `images/` (used by the AsciiDoc export when there are pictures) |
| `GET /api/projects/{id}/archive` | The whole project as a zip (for backups; a snapshot taken under the project lock) |
| `POST /api/projects/import` | Body is that zip; creates a new project and returns its summary; a bad file gets 400 (the message is meant to be shown to the user) |
| `DELETE /api/projects/{id}` | Deletes the project folder; 409 while it is translating |
| `POST /api/projects/{id}/export/{pdf\|epub}` | body `{"title", "chapters": [{"title", "xhtml"}]}`; returns the file bytes. The page renders HTML with Asciidoctor.js, splits it at top-level sections and serialises each chapter to well-formed XHTML with `XMLSerializer` (the server validates it; invalid → 400). The desktop app then writes the file through `save_file` (pywebview's save dialog) |
| `POST /api/projects/{id}/export/{pdf\|epub}/start` | same body; starts the export in the background and returns `{"job"}`. The body may carry `font_pt` (PDF text size, default 12, clamped to 8–20; headings and code follow in em, and the page scales the formula pictures to it; the preference is `pdf_font_pt` in `settings.json`, `null` = the default). The PDF layout runs in a child process (PyMuPDF holds the GIL, so in a thread the progress and the cancel button would only be answered at the end). `GET /api/export-jobs/{job}` gives `{state, phase, pct, pages}` (phases: pictures, math, layout, finish; layout progress = the last block Story has placed / all blocks), `GET .../file` hands the file over once, `POST .../cancel` ends the child |
| `POST /api/projects/{id}/export/docx` (and `…/start`) | As above, for Word; `math` is the formulas' SVG as for the PDF. The chapters carry `pdftran-pN` anchors (what the page turns `// @page N` into). Phase name `docx` |
| `PUT /api/docx-template?name=x.docx`, `DELETE …` | Sets / removes the Word template (body = the bytes of a `.docx` or `.dotx`); stored as `docx-template.docx` in the data folder, its name in `settings.json` as `docx_template`. Replies `{name, missing}` (the styles the template lacks); an old `.dot` or a non-Word file gets 400 |
| `POST /api/projects/{id}/upgrade`, `GET`, `POST .../upgrade/cancel` | an older project (`legacy` in the summary) gets its pictures found again in the background with progress (`{state, pct, changed}`); cancelling leaves it as it was and it is asked again next time. The page shows both the upgrade and the exports on a translucent progress card with a bar and a cancel button |
| `POST /api/models` | The models this key can use (Anthropic `models.list`). A `api_key` in the body is used if present (lets a new key be checked before saving; it is **not** stored by this call), otherwise the stored one; an invalid key gives 401, other failures 502 |
| `PUT /api/projects/{id}/glossary` | Save glossary, returns the `stale` page numbers |
| `GET /api/projects/{id}/pages/{n}/find?q=…` | Where the words are on that PDF page (page-fraction boxes), for highlighting |
| `GET /api/projects/{id}/events` | SSE; pushes a summary whenever progress or content changes |

## Frontend layout (one page per row)

- A single scroll container #rows; each page is one CSS grid row (PDF left, translation right). Both sides live in the same row, so **no scroll-sync code is needed** and tops always line up.
- Row height comes from the PDF page; the translation card fills the row via `position: absolute; inset: 0` (same height as the PDF) and a long translation scrolls inside `.tr-body`.
- Rows use `scroll-snap-type: y proximity` to snap to page tops; bottom padding lets the last page reach the top too.
- Current page = last row whose top is at/above the sticky header; ◀ ▶, PageUp/PageDown and Home/End page via scrollIntoView.
- The visual style is flat: soft grey surfaces, one accent colour, no heavy borders; the toolbar is icons only. Icons are an inline SVG `<symbol>` set at the top of `index.html` (24×24 line style); buttons reference them with `<use href="#i-…">`, and `setBtn()` swaps them dynamically (e.g. play → refresh).
- Button labels became tooltips: a `data-tip` attribute plus a CSS `::after` (shown after 0.35 s hover), with `aria-label` for assistive tech.
- Translation animation: the backend bumps `version` (without writing to disk) **when a page starts**, so the SSE stream can tell the page "this one is `running`" while the model is still working (SSE polling is now 0.2 s). The page adds `.row.translating` to that row and CSS fades in the `.busy` overlays (semi-transparent plus one scan line sweeping top to bottom, no text) on both the PDF and the translation sides. The "Translating page N…" label is a single message, `#now-translating`: `position: fixed` in the middle of the window, its text and visibility updated by `applyStatus` from the page whose status is `running`, so it is visible wherever the user has scrolled; clicking it calls `goPage` for that page. That is deliberately the only moving effect: between pressing translate and the first page starting there is the "Starting translation…" card (`#starting`: rotation only, no horizontal movement), the play button's spinner and a status-bar message. The column gap is `--col-gap` (22px); the header row uses the same variable so it stays aligned with the columns.
- The "starting" state `setStarting()` covers the gap between pressing translate and the first `running` report (building the model client); it shows the `#starting` card, the play button's spinner and the status-bar message. It ends on a `running` report, a failed request, nothing to translate, 3 s after the request finished with no `running` (the run was already over), or a 30 s safety timeout.
- Each column header holds its own controls: the *original PDF* row has the translation tools and the pager, the *translation* row has the font size and export, and settings sit at the far right of the top bar. The translation card header no longer repeats the page number (the PDF on its left already carries it), and progress is shown in the bottom status bar. These elements normally rest in a hidden `#holder` and `buildRows()` moves them into the headers whenever the rows are rebuilt.
- The translation font size is the CSS variable `--tr-font` (applied to `.tr-body` and `.gedit`) and is stored as `font_size` in `settings.json` (11–28, default 14): the desktop app's port changes on every launch, so a browser localStorage would not survive.
- A global `[hidden] { display: none !important }` rule: otherwise styles such as `.ib { display: inline-grid }` override the `hidden` attribute.
- PDF pages render lazily (IntersectionObserver) and are re-sized on window resize.

## Pictures (`extract.py`, `pipeline.place_images`)

Flow: **extract → marker → the model keeps the marker → turned into `image::`**.

| Stage | How |
|---|---|
| Extraction (`_extract_images`) | `page.get_image_info(xrefs=True)` gives each raster picture's position; `get_pixmap(clip=…)` renders it at the original resolution (1–4×, long edge capped at 1800 px) to PNG (JPEG q85 if the PNG exceeds 600 KB). Rendering instead of copying the xref handles masks, CMYK and rotation. Saved as `images/p<page>-<n>.png` in the project |
| Filtering | Left out and counted in `stats` (`extract_pages(..., stats)`, kept in `state.skipped_images` / `summary().skipped`, reported in the status bar when a project is opened): width or height < 10 pt or area < 150 pt² (`small`); a picture no taller than a line (≤ 1.6 × body size) whose centre lies inside a text block, an inline symbol (`inline`); the same picture (width × height × size × bit depth) **in the same place** (10 pt grid) on at least half of the pages and at least 3 (`repeated`: logos, ornaments; the same picture elsewhere does not count). Left out without counting: covering ≥ 80 % of the page (background / scan), inside the header / footer band. Symbols and small icons are therefore kept |
epeated: logos, ornaments; the same picture elsewhere does not count). Left out without counting: covering ≥ 80 % of the page (background / scan), inside the header / footer band. Symbols and small icons are therefore kept |
| Vector figures (`_vector_figures`) | Measured on real PDFs, what `cluster_drawings()` finds is mostly table rules and shaded text boxes (36–270 words inside); treating them all as figures would duplicate the text, so **only drawings right next to a figure caption** count. A caption is a block starting with `Figure N` / `Fig. N` / `圖 N` followed by a separator (en / em space, colon, period, dash) or a capitalised / CJK word; running text such as "Figure 1-7 shows …" is not one (`caption_number`). Steps: (1) skip if a raster picture lies within 40 pt above the caption; (2) within 60 pt above the caption (else below) and 60 pt horizontally, take the nearest drawing cluster (≥ 30×20 pt) as the seed; (3) repeatedly merge other clusters within 18 pt and **short text** (≤ 60 characters, not heading-sized) within 14 pt (32 pt beside the figure, level with it, where input / output names stand further out), never crossing the caption; (4) give up if the region contains a long text block (`_has_prose`: a shaded text box), is too small, lies in the header / footer band or overlaps a raster picture. What passes is written as `p<page>-v<n>.svg` (`_save_svg`: the region is first placed into a new one-page PDF with `show_pdf_page(clip=…)`, so the drawings stay vector, then `get_svg_image(text_as_path=True)` **turns the text into paths**; an SVG over 3 MB or containing `<script` falls back to a PNG from `get_pixmap(clip=…)`, ≤ 3×, long edge 1800 px); the caption itself stays text |
| Text in a figure (`figure_labels`) | Short text blocks (≤ 60 characters, containing ≥ 3 consecutive Latin letters; numbers, units and symbols like `x1` are excluded) lying inside the figure (3 pt tolerance), de-duplicated in reading order, stored in the picture paragraph's `labels` (raster pictures too when the PDF has a text layer over them). After the picture marker `page_source_text` appends a `[圖中文字]` … `[/圖中文字]` block; the prompt tells the model **not** to put it in `page_translation` but to return `figure_texts` (a tool field: `[{image, items:[{source, target}]}]`, read tolerantly by `parse_tool_input`). The program lays it out with `legend_block` as a `.圖中文字` AsciiDoc table (`caption=""` keeps Asciidoctor from numbering it "Table 1.", `\|` escaped, untranslated rows skipped) and `add_legends` puts it **after the caption that directly follows the figure** (right under the figure when the number does not match), never twice; `place_images` also strips a copy of the block the model left in the prose |
| Position | A picture becomes a `Paragraph(image=name, text="[IMG:name]")` inserted before the first paragraph whose top lies below its own, so it flows into `page_source` with the text |
| Diagrams without a figure number (`_uncaptioned_diagram`, `IMAGES_VERSION` 8) | Family trees, timelines and other vector diagrams without a "Figure N" caption. All must hold: the page has **exactly one** drawing cluster covering 25%–80% of the page; ≥ 8 short texts lie near it (6 pt); no running text inside and fewer than 2 text blocks over 60 characters (rules out small-print document pages such as a reproduced patent); ≥ 10 slanted lines or curves inside (tables and boxes use only horizontal / vertical rules); not in the header / footer band, not overlapping a raster picture. Only checked when the page has no numbered-caption vector figure and no raster picture; the region includes labels sticking out past the edge, and labels inside are not translated separately |
| Vector drawings without a caption (`_vector_drawings`, `IMAGES_VERSION` 9) | A vector figure is judged by how it is drawn, not by a caption: paths in `get_drawings()` with **curves (`c`, `qu`) or slanted lines** are seeds (tables, shaded boxes and rules have only rectangles and horizontal / vertical lines). Seeds within 18 pt form a group; thin lines (≤ 3 pt) and outlined boxes (a visible stroke, no fill, no running text inside: flow-chart nodes; grey bars, white backdrops and filled boxes do not count) next to it join, repeatedly until nothing changes; groups that touch or overlap once their labels are added are then fused into one figure (a collage on one page is not cut into overlapping pieces); the short texts on it (≤ 60 characters, not headings) are its labels (`figure_labels`, not translated separately). Conditions: ≥ 6 curve / slanted segments, shorter side ≥ 10 pt, area 150 pt² to 60 % of the page, not in the header / footer band, no running text inside (`_has_prose`), fewer than 2 blocks of > 60 characters lying wholly inside (rules out a small-print document page), overlapping an accepted picture by no more than 30 %. Captioned vector figures and page-sized diagrams are handled first (`_vector_figures`, `_uncaptioned_diagram`); this only adds what they missed; **a figure of horizontal / vertical lines only still needs a caption**. When an older, translated project gets its pictures, a new one goes before the caption with its number, else at the position worked out from the text above and below it and from headings (`place_hints`, `insert_image_at`) |
| Figures made of many small pictures (`_merge_rasters`, `IMAGES_VERSION` 11) | A network diagram made of dozens of small icons and the lines between them used to be saved as one picture per raster image. Now the raster pictures that pass the filters and the **single strokes** (`get_drawings()`, not `cluster_drawings`: its clusters may swallow the heading and body text above and below the figure and then count as "containing prose") lying within `GROW_GAP` (18 pt) of each other are chained into groups; a group holding two or more raster pictures becomes one figure, saved by `save_region` as an SVG (a PNG when too big). Strokes around a caption block (−4 / +8 pt: its ♦, the rule under it) do not join, and the clip always stops before the caption; a group with running text in it is not merged. `_is_figure_text` also takes a note of ≤ 120 characters set at ≤ 85% of the body size as figure text, otherwise a note such as "Existing phone line: …" made the whole figure look like a text box |
| Caption recognition (`caption_number`) | A symbol or control character (Unicode category C / S) after the number counts as a separator: the ♦ of "Figure 1.5 ♦ DSL …" comes out of PyMuPDF as `\x02`, so the caption was not recognised, taken for an unfinished paragraph, carried to the next page and translated twice |
| Project upgrade (`upgrade_images`, `IMAGES_VERSION` 11–15) | An old small picture that the new extraction no longer has and that lies inside the vertical span of a new one is removed from the page, the translation and the disk (it was merged; hand-marked figures stay); a picture of the same name gets its span and figure texts (`labels`) refreshed; `_return_captions` gives a caption wrongly carried to the next page back to its own page (adding it to the translation when missing) and clears the next page
| Moving a figure (`Project.move_figure`) | `.fig-up` / `.fig-down` next to a figure of the translation (added by `decorateFigures`, with the download button) call `POST /api/projects/{id}/pages/{n}/figures/{name}/move` `{delta}`. `move_image_block` cuts the translation into blocks (`split_blocks`); an image block and the text table directly after it are one group (a table after a caption belongs to the caption), swapped with the neighbouring group; a list or a caption is one block; at the first / last place nothing moves (`moved: false`). A move marks the page `edited` and goes through the normal save and version bump, so the front end reloads the translation over SSE. 409 while translating, 404 for an unknown figure |
| Figures marked by hand (`Project.add_manual_figure`) | With the "mark a figure" toggle (`#btn-figure`) on, a `.mfig-layer` over each PDF page takes the mouse; the dragged frame is sent as **shares of the page** (0..1, top-left origin) with `POST /api/projects/{id}/pages/{n}/figures` `{rect}`, so zoom and column width do not matter; `DELETE …/figures/{name}` removes it. The backend saves it with `extract.save_region` (shared with the detection) as `pNNN-mK.svg` (PNG as a fallback; the `m` keeps names apart) and adds a picture paragraph to the page's `own` (`manual: true`, `rect` = page coordinates in pt, `frac` = the shares, `hidden` = the source paragraphs folded into the figure). Text blocks lying entirely inside the frame (a caption excepted) leave `own`; `labels` come from `figure_labels`. A figure the frame covers (manual: overlap > 30%; detected: vertical overlap > 50%) is replaced. A translated page gets its image block through `insert_image_at`: before the caption with the same number, else with `place_hints` and `insert_image_at`: the share of the page's text **characters** (not paragraphs: the source splits a paragraph into several blocks while the translation makes a list one block) that lies above the figure is matched to the translation's block boundary with the closest cumulative share; when the source text right below the figure is a heading (`_heading_like`: the heading flag, short and bold, or a numbered line such as "5.2 …") only boundaries before a translated heading count, and right after one when the text above is a heading; deleting uses `remove_image_blocks` (with the figure's text table) and restores `hidden`. Neither marking nor deleting is possible while translating (409). `replan` and `upgrade_images` keep hand-marked figures (`_reapply_manual`; a detected figure at the same place is dropped). `summary()` has `manual: [{name, frac}]` per page, from which `paintFigures` draws the frames |
| Labels inside a picture | Text blocks lying entirely inside a picture's box and ≤ 60 characters (axis ticks, legend) are dropped instead of being translated separately; longer text (captions are usually outside) stays |
| Carry-over | `carry.is_incomplete`: a picture is always complete and never continues the previous page's paragraph; the prompt also forbids merging a leading picture line into `carry_source` |
| Prompt | Keep `[IMG:…]` verbatim on its own line at the matching place; translate the caption and put it after |
| Restoring (`place_images`) | Turns the kept markers into `image::images/<name>[圖片]`; a marker the model dropped is **appended at the end of the page** (pictures are never lost); unknown or repeated markers are removed; a macro the model wrote itself is not duplicated |
| Preview | `adocToHtml` sets `imagesdir=/api/projects/{id}`, served by `GET /api/projects/{id}/images/{name}` (names restricted to `[\w-]+\.(png|jpg)`) |
| Export | The page converts with `imagesdir=""`, so references stay relative (`images/x.png`); ePUB puts the used pictures into `OEBPS/images/` and the manifest (`image/svg+xml` for SVG); PDF uses an in-memory `pymupdf.Archive` so `Story` finds the files: an SVG is first drawn as a PNG at 3× its size and then placed (width from the SVG's size in pt, ≤ 420 pt), a raster picture gets a width from its pixel count. AsciiDoc with pictures goes through `GET …/adoc-bundle` (zip: `.adoc` + `images/`) |
| Archive and safety | `archive.pack` includes `images/`; an SVG served by `GET …/images/{name}` carries `Content-Security-Policy: default-src 'none'; … sandbox` and `nosniff` (opened on its own it still cannot run anything); on import `is_safe_svg` rejects an SVG with `<script`, `on…=` handlers, `javascript:`, external references (`href` / `src` may only be `#` or `data:image/`) or `foreignObject`; `unpack` restores only the files listed in each page's `images`, names must match the whitelist, and a missing file rejects the import |

An old project (a page has no `images` field, or `images_version` in `state.json` is below `IMAGES_VERSION` = 2: 1 = raster pictures only, 2 = also vector figures; `Project.legacy`) is brought up to date by `Project.upgrade_images` the first time `GET /api/projects/{id}` opens it (and before a translation starts): it rescans the PDF and saves the pictures, inserts the picture paragraphs into each page's `own` by `y0` (removing the short label paragraphs inside the figure), and on pages already translated puts the picture before **the caption with the same number** (`Paragraph.caption`, e.g. `1-2` for "圖 1-2") with `insert_image_blocks`, else before the first figure caption, else at the end. Only pictures a page does not have yet are handled (existing ones are left alone), and `images_version = 2` is written afterwards, so it happens once (`images_version` 3: SVG vector figures + figure texts; a vector figure an earlier version stored as a PNG is matched by file stem (`p003-v1`), replaced by the SVG, its references in the translation are rewritten and the old file deleted); an old page's figure-text translation needs the model, so it appears when that page is translated again; the response's `upgraded` is the number added and the frontend reports it in the status bar. A project file exported by an older version stays "old" after import and is upgraded when opened. The `place_images` rescue for a dropped marker shares `insert_image_blocks`.

## LaTeX maths (`renderMath()` in `app.js`)

- Asciidoctor.js only wraps formulas: `latexmath:[…]` and `stem:[…]` (converted with `stem=latexmath`) become `\(…\)`, a `[latexmath]` block becomes `\[…\]`.
- `renderMath(html, mode)` post-processes the converted HTML as a string: it skips `<pre>` and `<code>`, un-escapes HTML entities in the rest of the `\(…\)` / `\[…\]` spans and hands them to KaTeX (`vendor/katex/`, with woff2 fonts, works offline; `throwOnError:false`, so a bad formula shows in red).
- Because it works on strings, the viewer, the graphical editor's block preview (`toHtml`) and the export share it. `mode`: `html` (preview), `mathml` (ePUB, `output:"mathml"`; `export.py` adds `properties="mathml"` to chapter files containing `<math`), `img` (PDF: PyMuPDF's `Story` has no MathML, so every formula is turned into an SVG by MathJax and posted with the chapters; `export.build_pdf` turns it into a PNG [4x, transparent] in the `Story` archive; inline formulas get a `vertical-align` to sit on the baseline, too-wide ones shrink to 470 pt; a formula that fails is left out; grey bands in the PDF: a MuPDF `Story` bug - a block with a background and **vertical padding** (`padding-top/bottom`) leaves a 10 pt grey band at the top of every following page (the ghost of its padding; padding on the sides only, or none, is fine). Code blocks (`pre`) therefore use borders of the same colour instead of vertical padding; table header cells need their padding and borders, so `build_pdf` gives each `th` an id, reads its area with `element_positions` and paints the shading once below the text with `draw_rect(overlay=False)`), `text` (the fallback when MathJax cannot load: the TeX source in `<code class="math">`).
- **Formulas as SVG**: in the preview `renderMath` wraps each formula in `<span class="mathwrap" data-tex="…">` with a download button. KaTeX cannot make an SVG (HTML + fonts), so MathJax's `tex-svg.js` (`vendor/mathjax/`, 2 MB, Apache-2.0, loaded on first use, `fontCache: "none"` so each SVG is self-contained; `currentColor` → black, `ex` sizes → px, the TeX source goes in `<desc>`) converts the TeX. "Formulas" in the export window converts every formula of the saved `.adoc` in the page (named `pNNN-eqK.svg`, page and order of appearance) and posts them to `POST /api/projects/{id}/formulas-zip`, which only validates the names and zips them. Preview and SVG may differ slightly in glyph shapes.
- Paragraphs in the graphical editor are `contenteditable`, so inline formulas stay source text (not rendered): `htmlToInline` could not rebuild KaTeX's DOM. Display formulas are raw blocks and go through `toHtml`, so they render.
- The system prompt asks the model to write formulas in this syntax; formulas extracted from PDFs are often loose symbols, so it keeps the original text when unsure.

## Keyboard (`app.js`)

| Item | Notes |
|---|---|
| Shortcuts | Windows / Linux: `Alt` + letter, text size `Ctrl` + `+` / `-`; macOS: `Cmd` + letter (settings `Cmd+,`). Matched by `e.code` (independent of the IME); ignored while a button is disabled or hidden; paused while a dialog is open. Tooltips get the shortcut from `addKeyHint` |
| Access keys | Non-macOS only: the buttons of the glossary / settings / export dialogs (`ACCESS`), an underlined letter in English labels and a bracketed letter in Chinese ones, via `accessKey` |
| Post-processing | `adoc.fix_cjk_emphasis`: `_x_`, `*x*` and `` `x` `` touching Chinese text become the doubled marks (AsciiDoc's single-mark emphasis does not apply next to Chinese) |

## Status bar (`say()` in `app.js`)

`#statusbar` at the bottom of the window replaces the message text that used to sit in the top bar; every message goes through `say(text, kind)`:

| kind | Behaviour |
|---|---|
| `err` (default) | Stays until dismissed or replaced by the next message |
| `ok` / `info` | Fades back to the idle line after 10 / 12 s |
| `busy` | Work in progress; the caller ends it with `say("")` |
| idle (`say("")`) | Shows "project name · N / M pages translated"; `applyStatus` keeps it current |

`applyStatus` manages its own messages while translating (failed page > progress). `statusOwns` remembers that it put the message there, so it only clears its own and never overwrites an export or save message. When a run ends (`onEvent` sees `running` go from true to false) it posts "translation finished" or "translation stopped".

## Tests

```powershell
uv run pytest
```

Covers extraction and header/footer removal, tail detection, carry chains, previous-page context, resume, glossary locking and affected pages, and the API flow (fake translator, no Claude calls).


## UI language and colour theme (`static/i18n.js`, `app.js`)

Ported from the sibling project TubeTran (same keys, icons, palette). Only the **interface** changes; the translation target stays Traditional Chinese.

| Piece | How it works |
|---|---|
| Preference | `lang` = `auto` / `zh-TW` / `en`, `theme` = `auto` / `light` / `dark`; `auto` = follow the system. Saved in `settings.json` (`PUT /api/settings`, nonsense → `auto`) because the desktop window's port changes on every launch, and mirrored in `localStorage` (`lang`, `theme`) |
| First paint | `GET /` returns `index.html` with `<!--PREFS-->` replaced by `window.__PREFS = {lang, theme}`; the inline script in `<head>` sets `data-theme`, `<html lang>` and `data-lang` before any CSS paints (no flash) |
| Palette | CSS variables in `style.css`. Light = the original palette; dark = TubeTran's (violet / purple / neon green / orange) in `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }` and `:root[data-theme="dark"]`. `auto` sets no `data-theme`, so the system decides. PDF pages and figures stay white |
| Text | `i18n.js`: `I18N["zh-TW" \| "en"]`, `t(key, params)` (`{name}` placeholders), `applyStaticI18n()` for `data-i18n` (text), `data-i18n-html`, `data-i18n-attr="attr:key;attr:key"` |
| Backend messages | Still Chinese on the wire. `api()` passes `detail` through `serverMsg()` (regex table `SERVER_MSG_EN`; unknown messages stay as they are) and keeps the original in `error.raw` for logic that must not depend on the language (e.g. "key missing" → open settings) |
| Switching | The two buttons cycle `auto → … → auto` (`data-state` picks the icon in CSS). `repaintLang()` redraws what was written with a language: static text, project list, status bar, button tips, page cards, open graphical editors (`GEditor.relang()`) |
| Tests | `tests/test_settings.py`: preferences persisted / clamped, `PREFS` injected, both dictionaries have identical keys and every key used in HTML / JS exists |

Adding a language: add a dictionary to `I18N`, extend `getLangPref`, `LANG_ORDER`, `LANGS` in `server.py` and the button icon.
