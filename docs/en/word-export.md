# Word Export Notes

[繁體中文](../zh-TW/word-export.md) | **English** | [Design notes](design.md) | [Back to README](../../README.en.md)

Exports the translation as a `.docx` for the layout people who set the book in InDesign. The text is written with the **style names** and the **text marks** of the Flag manuscript template (IS-2020a), so nobody has to tidy the formatting afterwards.

## Flow

```
.adoc ──Asciidoctor.js──▶ HTML ──split at ==, XMLSerializer──▶ chapter XHTML ──POST──▶ docx_export.py ──▶ .docx
        (as for PDF, ePUB)         ▲ "// @page N" becomes an anchor [[pdftran-pN]]               │
                                                                      template (docx-template.docx in the data folder, optional)
```

| Item | How |
|---|---|
| Module | `docx_export.py`: `build_docx` (conversion), `check_template` (validation), `STYLE` (the style table) |
| Template | A `.docx` or `.dotx` chosen in the export window, stored as `docx-template.docx` in the data folder (the file name is in `settings.json` as `docx_template`). An old `.dot` cannot be read; Word must save it as `.docx` first |
| Template content | The **body is emptied** when converting (its instructions are not part of the book); styles, page margins and the page number stay |
| Missing styles | A style the template lacks (or no template at all) is made with a plain look, so the export always works; the upload reports which ones are missing |
| Pictures | Always PNG: an SVG figure is drawn by PyMuPDF at 3× its size; a raster picture is half its pixel count in pt; never wider than the page |
| Formulas | As for the PDF: the page turns them into SVG with MathJax, the server draws PNG (4×); inline ones sit on the baseline through `w:position` |
| Page numbers | The HTML has no `// @page` comments, so the page first turns each into `[[pdftran-pN]]` (Asciidoctor makes it the `id` of the next block); the conversion remembers the "current page" in document order and uses it for `(原文pN)` |
| Progress | The same export job (`/export/docx/start`), phase `docx`, counted in top-level blocks; it can be cancelled |
| API | `POST /api/projects/{id}/export/docx` and `…/start`; `PUT`, `DELETE /api/docx-template` (`?name=`, body = the file bytes) |

## Style table

### Paragraphs

| Source | Style | Notes |
|---|---|---|
| `==` / `===` / `====` / `=====` and deeper | `0章名` / `1節名` / `2中標` / `3小標` | The document title (`=`) is not written |
| Ordinary paragraph | `內文` (internal file name `Normal`) | Line breaks inside a paragraph: no space between two Chinese characters |
| Lists | outer `4□`, inner `4□-1` | A `#項` line before and a `###` line after; items start with a typed `‧` / `○` / `●` or `1.` / `a.` / `A.`; **no Word lists** |
| Program code | `6程式` | `#程 (原文pN) title` before, `###` after; one paragraph per line; Tabs become 4 spaces; indentation kept |
| Picture | `7圖片` | The picture on a line of its own |
| Caption | `7圖說` | `#圖 (p058-1) caption`, the brackets hold the picture's file number as it is when the figure is saved (the file name without extension: `p058-1.svg` → `p058-1`); a figure without caption still gets `#圖 (p058-1)`; an empty line ends it |
| Formula on its own line | `7圖片` (centred) + `7圖說` | The formula is a PNG; the next line is `#圖 (p032-eq2)`, then an empty line. The number is the file name the formula has when saved as SVG (`p<page>-eq<n>`, n counts from 1 on each page, inline and display formulas together); inline formulas get no mark |
| Texts in a picture | `7圖說` | A `---` line after the caption, then their translations in the picture's order, separated by 3 spaces |
| Short note (one paragraph) | `6筆圖` | Starts with `!!!`; WARNING and CAUTION are `!!!(警告)`, the others get no layout hint |
| Box (several paragraphs), sidebar, example | `5目的` | `#框(警告)` / `#框` before, `###` after; the title of the box is `5目的標` |
| Tables | table style `表格格線`; header cells `8表格標`, others `8表格` | Column widths follow the text and stay within the page; header rows repeat across pages; column / row spans work; the table's title is a `內文` paragraph |
| Quote | `內文` | The author on a line of its own: "—— name" |
| Footnotes | `內文` | `(●註N)` in the text, the note `(●註N) …` at the end of that chapter (Asciidoctor gathers footnotes at the end of the document) |

### Characters

| Source | Style | Notes |
|---|---|---|
| Bold | `1內文加粗 字元` | `6程式加粗 字元` inside code; `2圖說加粗 字元` inside captions |
| Italic | `1內文斜體 字元` | Not for text with Chinese characters (the template says no italics for Chinese) |
| Superscript, subscript | `7上標`, `7下標` | |
| Comments in code | `程式上色 字元` | Only comments are coloured; no other syntax colours are written |
| Inline code, links | no style | A link keeps only its text |

### Styles not used

`0篇名`, `5目的-1`, `9步驟`, `9首頁說明`, `9習題`: AsciiDoc has nothing to map to them.

## Known limits

- Program code inside a table cell has its `#程` / `###` marks inside the cell too.
- Footnote texts are gathered at the end of the document, not under their paragraphs.
- Formulas are always pictures, not Word equations.
- An old `.dot` template cannot be used directly; save it as `.docx` in Word first.

## Tests

`tests/test_docx_export.py`: headings and character styles, lists, program code (indentation, comments, page), figures with captions and texts in them, notes and boxes, tables (header row, spans), formula pictures, page anchors, template validation (`.dotx`, `.dot`, non-Word files), the API and the background job.
