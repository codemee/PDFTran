import io
import xml.etree.ElementTree as ET
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient

from pdftran import export
from pdftran.extract import Cancelled
from pdftran.server import create_app

NS = 'xmlns="http://www.w3.org/1999/xhtml"'


def _chapters(n=3):
    return [
        export.Chapter(
            f"第 {i} 章",
            f'<div {NS}><div class="sect1"><h2 id="s{i}">第 {i} 章</h2><div class="sectionbody">'
            f'<div class="paragraph"><p>這是<strong>第 {i} 章</strong>的內容，含 <code>code()</code>。English text.</p></div>'
            f'<div class="sect2"><h3>小節 {i}</h3><ul><li><p>甲</p></li><li><p>乙</p></li></ul></div>'
            "</div></div></div>",
        )
        for i in range(1, n + 1)
    ]


def test_epub_is_a_valid_package():
    data = export.build_epub("測試書", _chapters())
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    assert names[0] == "mimetype" and z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    assert z.read("mimetype") == b"application/epub+zip"
    for n in names:                                   # every XML part is well-formed
        if n.endswith((".xhtml", ".opf", ".ncx", ".xml")):
            ET.fromstring(z.read(n))
    opf = z.read("OEBPS/content.opf").decode()
    assert "<dc:title>測試書</dc:title>" in opf and "zh-Hant" in opf
    assert opf.count("<itemref") == 4                 # title page + 3 chapters
    nav = z.read("OEBPS/nav.xhtml").decode()
    assert "第 2 章" in nav and 'href="ch002.xhtml"' in nav
    assert "這是" in z.read("OEBPS/ch001.xhtml").decode()


def test_epub_flags_pages_with_mathml():
    math = export.Chapter("數學", f'<div {NS}><p>E = <math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math></p></div>')
    z = zipfile.ZipFile(io.BytesIO(export.build_epub("書", [_chapters(1)[0], math])))
    opf = z.read("OEBPS/content.opf").decode()
    assert opf.count('properties="mathml"') == 1 and 'href="ch002.xhtml" media-type="application/xhtml+xml" properties="mathml"' in opf
    ET.fromstring(z.read("OEBPS/ch002.xhtml"))


def test_pdf_has_text_outline_and_page_numbers():
    data = export.build_pdf("測試書", _chapters(40))
    doc = pymupdf.open("pdf", data)
    assert doc.page_count > 2
    assert "測試書" in doc[0].get_text()
    assert "這是第 1 章的內容" in doc[1].get_text().replace("\n", "")
    toc = doc.get_toc()
    assert toc[0][0] == 1 and all(b[0] <= a[0] + 1 for a, b in zip(toc, toc[1:]))  # a valid outline
    assert {t[2] for t in toc} == set(range(1, doc.page_count + 1)) or max(t[2] for t in toc) > 1
    assert str(doc.page_count) in doc[-1].get_text()  # the page number at the bottom
    assert doc.metadata["title"] == "測試書"


def test_parse_chapters_rejects_bad_input():
    with pytest.raises(ValueError):
        export.parse_chapters([])
    with pytest.raises(ValueError):
        export.parse_chapters([{"title": "x"}])
    with pytest.raises(ValueError):
        export.parse_chapters([{"title": "x", "xhtml": "<p>unclosed"}])
    ok = export.parse_chapters([{"title": "x", "xhtml": f"<div {NS}><p>ok<br/></p></div>"}])
    assert ok[0].title == "x"


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFTRAN_FAKE", "1")
    return TestClient(create_app(tmp_path / "d"))


def test_export_endpoint(sample_pdf, tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    pid = c.put("/api/projects?name=doc.pdf", content=sample_pdf.read_bytes()).json()["id"]
    body = {"title": "doc", "chapters": [{"title": "A", "xhtml": f"<div {NS}><p>內容</p></div>"}]}
    r = c.post(f"/api/projects/{pid}/export/epub", json=body)
    assert r.status_code == 200 and r.headers["content-type"] == "application/epub+zip"
    assert zipfile.ZipFile(io.BytesIO(r.content)).testzip() is None
    r = c.post(f"/api/projects/{pid}/export/pdf", json=body)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert c.post(f"/api/projects/{pid}/export/odt", json=body).status_code == 404
    assert c.post(f"/api/projects/{pid}/export/pdf", json={"chapters": []}).status_code == 400
    assert c.post("/api/projects/nope/export/pdf", json=body).status_code == 404

def test_pdf_table_with_a_colgroup_keeps_its_columns_readable():
    table = ('<table class="tableblock"><colgroup><col style="width: 50%;"/><col style="width: 50%;"/></colgroup>'
             "<tbody><tr><td><p>High-Level Language / Applications</p></td><td><p>高階語言 / 應用程式</p></td></tr></tbody></table>")
    doc = pymupdf.open("pdf", export.build_pdf("t", [export.Chapter("c", table)]))
    words = doc[1].get_text("words")
    widest = max(w[2] - w[0] for w in words if w[4].startswith("Applications") or w[4].startswith("High"))
    assert widest > 40  # with the colgroup every cell was squeezed to a few points and the words broke letter by letter
    assert "".join(w[4] for w in words if "應" in w[4] or "高" in w[4])  # the translated cell is on the page, not lost

def test_pdf_and_epub_colour_highlighted_code():
    code = ('<div class="listingblock"><div class="content"><pre class="highlight"><code class="language-java hljs" data-lang="java">'
            '<span class="hljs-comment">// note</span>\n<span class="hljs-keyword">class</span> Main {}</code></pre></div></div>')
    doc = pymupdf.open("pdf", export.build_pdf("t", [export.Chapter("c", code)]))
    colours = {s["text"].strip(): s["color"] for b in doc[1].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]}
    assert colours["// note"] != colours["Main {}"] and colours["class"] != colours["Main {}"]  # tokens are coloured, the rest is not
    epub = zipfile.ZipFile(io.BytesIO(export.build_epub("t", [export.Chapter("c", code)])))
    assert ".hljs-keyword" in epub.read("OEBPS/style.css").decode()

def test_pdf_draws_formulas_as_pictures():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20"><rect width="40" height="20" fill="#000000"/></svg>'
    xhtml = ('<p>前 <img class="math" src="math/m0001.svg" width="30.0" alt="" style="vertical-align: -2.00pt"/> 後</p>'
             '<p class="mathdisp"><img class="math" src="math/m0002.svg" width="100.0" alt=""/></p>'
             '<p>壞的 <img class="math" src="math/m0003.svg" width="30.0" alt=""/> 公式</p>')
    pdf = export.build_pdf("t", [export.Chapter("c", xhtml)], math={"m0001": svg, "m0002": svg, "m0003": "not an svg", "../evil": svg})
    doc = pymupdf.open("pdf", pdf)
    assert len(doc[1].get_image_info()) == 2  # the two good formulas are pictures; the broken one is left out, the export goes on
    assert "壞的" in doc[1].get_text() and "公式" in doc[1].get_text()

def test_pdf_table_header_shading_is_painted_by_build_pdf_without_stray_grey_bands():
    rows = "".join(f"<tr><td><p>row {i}</p></td><td><p>列 {i}</p></td></tr>" for i in range(120))
    table = f"<table><thead><tr><th>原文</th><th>譯文</th></tr></thead><tbody>{rows}</tbody></table><p>後面的段落，很長的一行文字。</p>"
    doc = pymupdf.open("pdf", export.build_pdf("t", [export.Chapter("c", table)]))
    assert len(doc) > 3  # the table runs over several pages

    def grey(page):
        return [d["rect"] for d in page.get_drawings() if d.get("fill") and abs(d["fill"][0] - 0.93) < 0.02 and d["rect"].width > 5]

    # Story itself paints the cell backgrounds again on every page after a page break (grey bands in the viewer), so the
    # header shading is painted by build_pdf: once, under the header text
    assert len(grey(doc[1])) == 2
    header = {w[4]: pymupdf.Rect(w[:4]) for w in doc[1].get_text("words") if w[4] in ("原文", "譯文")}
    assert all(any(r.contains(h) for r in grey(doc[1])) for h in header.values())
    # on the pages the table goes on, only the repeated header row is shaded (two cells, at the top), no stray bands
    last = max(i for i, p in enumerate(doc) if p.search_for("row 119"))
    for i in range(2, last + 1):
        assert len(grey(doc[i])) == 2 and all(r.y0 < 70 for r in grey(doc[i]))
    assert all(grey(p) == [] for p in list(doc)[last + 1:])

def test_pdf_code_block_leaves_no_grey_band_on_the_following_pages():
    paras = "".join(f"<p>段落 {i} 很長的一行文字，用來佔滿版面。</p>" for i in range(120))
    xhtml = f'<p>前言</p><pre class="highlight"><code>code line 1\ncode line 2</code></pre>{paras}'
    doc = pymupdf.open("pdf", export.build_pdf("t", [export.Chapter("c", xhtml)]))
    assert len(doc) > 3

    def bands(page):  # Story paints the vertical padding of a box with a background again at the top of every later page
        return [d["rect"] for d in page.get_drawings() if d.get("fill") and d["fill"][0] > 0.9 and d["rect"].width > 400]

    assert len(bands(doc[1])) >= 1  # the code block itself keeps its background
    assert all(bands(p) == [] for p in list(doc)[2:])

def test_pdf_layout_reports_its_progress_and_can_be_cancelled():
    paras = "".join(f"<p>段落 {i} 很長的一行文字，用來佔滿版面。</p>" for i in range(150))
    chapters = [export.Chapter("c", paras)]
    seen = []
    export.build_pdf("t", chapters, progress=lambda phase, fraction, pages=0: seen.append((phase, fraction, pages)))
    layout = [s for s in seen if s[0] == "layout"]
    assert len(layout) > 3 and [s[2] for s in layout] == list(range(1, len(layout) + 1))  # one report per page
    fractions = [s[1] for s in layout]
    assert fractions == sorted(fractions) and 0 < fractions[0] < 1 and fractions[-1] == 1.0
    assert seen[-1][0] == "finish"

    def stop(phase, fraction, pages=0):
        if phase == "layout" and pages >= 2:
            raise Cancelled()

    with pytest.raises(Cancelled):
        export.build_pdf("t", chapters, progress=stop)


def test_export_runs_as_a_job_with_progress_file_and_cancel(sample_pdf, tmp_path, monkeypatch):
    import time

    c = _client(tmp_path, monkeypatch)
    pid = c.put("/api/projects?name=doc.pdf", content=sample_pdf.read_bytes()).json()["id"]
    paras = "".join(f"<div {NS}><p>段落 {i} 很長的一行文字，用來佔滿版面。</p></div>" for i in range(150))
    body = {"title": "doc", "chapters": [{"title": "A", "xhtml": f"<div {NS}>{paras}</div>"}]}

    def wait_for(job, states):
        for _ in range(300):
            st = c.get(f"/api/export-jobs/{job}").json()
            if st["state"] in states:
                return st
            time.sleep(0.05)
        raise AssertionError(st)

    job = c.post(f"/api/projects/{pid}/export/pdf/start", json=body).json()["job"]
    assert wait_for(job, {"done"})["pct"] == 100
    r = c.get(f"/api/export-jobs/{job}/file?fmt=pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert c.get(f"/api/export-jobs/{job}").status_code == 404  # the file is handed over once

    big = {**body, "chapters": [{"title": "A", "xhtml": f"<div {NS}>{paras * 20}</div>"}]}  # long enough to be cancelled while it runs
    job = c.post(f"/api/projects/{pid}/export/pdf/start", json=big).json()["job"]
    c.post(f"/api/export-jobs/{job}/cancel")
    assert wait_for(job, {"cancelled", "done"})["state"] == "cancelled"
    assert c.get(f"/api/export-jobs/{job}/file?fmt=pdf").status_code == 409  # nothing to fetch

    job = c.post(f"/api/projects/{pid}/export/epub/start", json=body).json()["job"]
    wait_for(job, {"done"})
    assert c.get(f"/api/export-jobs/{job}/file?fmt=epub").content[:2] == b"PK"
    assert c.post(f"/api/projects/{pid}/export/pdf/start", json={"chapters": []}).status_code == 400

def _table(rows: int, head: bool = True) -> str:
    body = "".join(f"<tr><td><p>row {i}</p></td><td><p>內容 {i}</p></td></tr>" for i in range(rows))
    thead = "<thead><tr><th><p>COLHEAD-A</p></th><th><p>COLHEAD-B</p></th></tr></thead>" if head else ""
    return f'<table class="tableblock">{thead}<tbody>{body}</tbody></table>'


def test_pdf_table_header_is_repeated_on_every_page_the_table_goes_on():
    doc = pymupdf.open("pdf", export.build_pdf("t", [export.Chapter("c", "<p>前言</p>" + _table(120) + "<p>後記</p>")]))
    pages = [i for i, p in enumerate(doc) if "row 0" in p.get_text() or "row 119" in p.get_text() or "row 60" in p.get_text()]
    hits = [len(p.search_for("COLHEAD-A")) for p in doc]
    assert doc.page_count > 4 and hits[0] == 0
    first = next(i for i, p in enumerate(doc) if "row 0" in p.get_text())
    last = max(i for i, p in enumerate(doc) if p.search_for("row 119"))
    assert all(hits[i] == 1 for i in range(first, last + 1))      # the header row once on each page of the table, the first one included
    assert all(h == 0 for h in hits[last + 1:])                    # nothing after the table
    for i in range(first + 1, last + 1):                           # drawn like the first one: the same shading on every page
        assert any(d.get("fill") and abs(d["fill"][0] - 0.933) < 0.01 for d in doc[i].get_drawings())
    assert doc[last].search_for("row 119")[0].y0 > doc[last].search_for("COLHEAD-A")[0].y1  # the rows start below the repeated header


def test_pdf_short_tables_and_tables_without_a_header_row_are_left_alone():
    doc = pymupdf.open("pdf", export.build_pdf("t", [export.Chapter("c", _table(5) + "<p>中間</p>" + _table(150, head=False))]))
    assert sum(len(p.search_for("COLHEAD-A")) for p in doc) == 1   # the short table only, once


def test_pdf_font_size_is_clamped_and_the_text_and_headings_follow_it():
    assert export.clamp_font_pt(12) == 12 and export.clamp_font_pt("15.5") == 15.5
    assert export.clamp_font_pt(1) == 8 and export.clamp_font_pt(99) == 20           # clamped to the range
    assert export.clamp_font_pt("x") == export.PDF_FONT_PT and export.clamp_font_pt(None) == export.PDF_FONT_PT
    assert export.clamp_font_pt(float("nan")) == export.PDF_FONT_PT

    chapters = [export.Chapter("c", "<h2>大標題</h2>" + "<p>" + "這是一段內文。" * 40 + "</p>" + "<pre>code line</pre>")]

    def sizes(pt):
        doc = pymupdf.open("pdf", export.build_pdf("t", chapters, font_pt=pt))
        spans = [s for p in doc for b in p.get_text("dict")["blocks"] if b["type"] == 0 for l in b["lines"] for s in l["spans"]]
        pick = lambda word: max(s["size"] for s in spans if word in s["text"])
        return pick("大標題"), pick("這是一段"), pick("code line")

    h, body, code = sizes(12)
    assert abs(body - 12) < 0.3 and abs(h - 18) < 0.5 and abs(code - 11) < 0.5     # the default: 12 pt, h2 18, code 11
    h, body, code = sizes(16)
    assert abs(body - 16) < 0.3 and abs(h - 24) < 0.5 and abs(code - 14.67) < 0.5  # everything follows in proportion


def test_pdf_font_size_setting_is_kept_and_can_go_back_to_the_default(tmp_path, monkeypatch):
    monkeypatch.setattr("pdftran.credentials.load_key", lambda: None)
    c = TestClient(create_app(tmp_path))
    s = c.get("/api/settings").json()
    assert s["pdf_font_pt"] == 12 and s["pdf_font_default"] == 12 and s["pdf_font_range"] == [8, 20]
    assert c.put("/api/settings", json={"pdf_font_pt": 14}).json()["pdf_font_pt"] == 14
    assert c.put("/api/settings", json={"pdf_font_pt": 99}).json()["pdf_font_pt"] == 20
    c.put("/api/settings", json={"pdf_font_pt": 15})
    assert TestClient(create_app(tmp_path)).get("/api/settings").json()["pdf_font_pt"] == 15   # survives a restart
    assert c.put("/api/settings", json={"pdf_font_pt": None}).json()["pdf_font_pt"] == 12      # null = the default again


def test_export_request_carries_the_font_size_to_the_pdf(sample_pdf, tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    pid = c.put("/api/projects?name=doc.pdf", content=sample_pdf.read_bytes()).json()["id"]
    body = {"title": "t", "chapters": [{"title": "c", "xhtml": "<p>" + "文字" * 600 + "</p>"}]}
    small = pymupdf.open("pdf", c.post(f"/api/projects/{pid}/export/pdf", json={**body, "font_pt": 9}).content).page_count
    large = pymupdf.open("pdf", c.post(f"/api/projects/{pid}/export/pdf", json={**body, "font_pt": 18}).content).page_count
    assert large > small


def test_flatten_svg_viewports_puts_the_inner_svg_where_it_belongs():
    """MathJax's tall brackets are pieces in inner <svg x y viewBox> elements; PyMuPDF draws them at the corner unless flattened."""
    import pymupdf
    from pdftran.export import flatten_svg_viewports

    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 40 40">'
           '<svg x="10" y="10" width="10" height="10" viewBox="5 5 5 5"><rect x="5" y="5" width="5" height="5" fill="black"/></svg></svg>')

    def inked(text):
        with pymupdf.open(stream=text.encode(), filetype="svg") as d:
            a = d[0].get_pixmap(alpha=True).samples[3::4]
        return [(i % 40, i // 40) for i, v in enumerate(a) if v]

    cells = inked(flatten_svg_viewports(svg))
    assert min(x for x, _ in cells) == 10 and min(y for _, y in cells) == 10
    assert max(x for x, _ in cells) == 19 and max(y for _, y in cells) == 19  # 5 x 5 user units drawn 10 x 10 (the viewBox scale)
    assert flatten_svg_viewports("<svg/>") == "<svg/>"
    assert flatten_svg_viewports("<svg><svg") == "<svg><svg"  # unreadable: left alone
