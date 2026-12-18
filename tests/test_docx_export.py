"""The Word export: the HTML of the page becomes paragraphs in the named styles of the manuscript template."""

import io
import zipfile

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

from pdftran import docx_export
from pdftran.export import Chapter
from pdftran.server import create_app

NS = 'xmlns="http://www.w3.org/1999/xhtml"'


def _build(html: str, images_dir=None, math=None, template=None, progress=None) -> Document:
    data = docx_export.build_docx("書名", [Chapter("c", f"<div {NS}>{html}</div>")], images_dir, math, template, progress)
    return Document(io.BytesIO(data))


def _lines(doc: Document) -> list[tuple[str, str]]:
    return [(p.style.name, p.text) for p in doc.paragraphs]


def _png(path, color=(200, 30, 30), size=(60, 40)):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, *size), False)
    pix.set_rect(pix.irect, color)
    path.write_bytes(pix.tobytes("png"))


def test_headings_paragraphs_and_the_character_styles():
    doc = _build(
        '<div class="sect1"><h2 id="a">第一章</h2><div class="sectionbody">'
        '<div class="paragraph"><p>看 <strong>粗體</strong>、<em>italic</em>、<em>中文斜體</em> 與 x<sup>9</sup>、H<sub>2</sub>O，'
        '<a href="http://x">連結文字</a> 和 <code>行內程式</code>。</p></div>'
        '<div class="sect2"><h3 id="b">第一節</h3><div class="sect3"><h4 id="c">中標</h4><div class="sect4"><h5 id="d">小標</h5></div></div></div>'
        "</div></div>"
    )
    assert _lines(doc)[:1] == [("0章名", "第一章")]
    assert [s for s, _ in _lines(doc)] == ["0章名", "Normal", "1節名", "2中標", "3小標"]
    runs = {r.text: r.style.name for r in doc.paragraphs[1].runs}
    assert runs["粗體"] == "1內文加粗 字元"
    assert runs["italic"] == "1內文斜體 字元"
    assert runs["中文斜體"] == "Default Paragraph Font"  # no italics for Chinese text
    assert runs["9"] == "7上標" and runs["2"] == "7下標"
    assert runs["連結文字"] == "Default Paragraph Font" and "行內程式" in doc.paragraphs[1].text
    assert doc.core_properties.title == "書名"


def test_lists_are_typed_text_between_marks_not_word_lists():
    doc = _build(
        '<div class="ulist"><ul><li><p>甲</p><div class="ulist"><ul><li><p>甲一</p></li></ul></div></li><li><p>乙</p></li></ul></div>'
        '<div class="olist arabic"><ol class="arabic"><li><p>一</p></li><li><p>二</p></li></ol></div>'
    )
    assert _lines(doc) == [
        ("Normal", "#項"), ("4□", "‧ 甲"), ("4□-1", "○ 甲一"), ("4□", "‧ 乙"), ("Normal", "###"),
        ("Normal", "#項"), ("4□", "1. 一"), ("4□", "2. 二"), ("Normal", "###"),
    ]


def test_program_code_is_one_paragraph_per_line_with_coloured_comments_and_the_source_page():
    doc = _build(
        '<div id="pdftran-p58" class="paragraph"><p>前文</p></div>'
        '<div class="listingblock"><div class="title">範例 1. 定義</div><div class="content"><pre class="highlight">'
        '<code class="language-python hljs" data-lang="python"><span class="hljs-keyword">def</span> f():\n\t'
        '<span class="hljs-comment"># 註解</span>\n\n    <b>pass</b>\n</code></pre></div></div>'
    )
    lines = _lines(doc)
    assert lines[1] == ("Normal", "#程 (原文p58) 範例 1. 定義")
    assert lines[2:6] == [("6程式", "def f():"), ("6程式", "    # 註解"), ("6程式", ""), ("6程式", "    pass")]
    assert lines[-1] == ("Normal", "###")
    comment = [r for r in doc.paragraphs[3].runs if "註解" in r.text][0]
    assert comment.style.name == "程式上色 字元"
    assert [r.style.name for r in doc.paragraphs[5].runs if r.text == "pass"] == ["6程式加粗 字元"]


def test_figure_gets_its_caption_the_texts_in_it_and_the_source_page(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    _png(images / "p003-1.png")
    doc = _build(
        '<div id="pdftran-p3" class="imageblock"><div class="content"><img src="images/p003-1.png" alt="圖片"/></div></div>'
        '<div class="paragraph"><p>圖 2.1 路由器的位置</p></div>'
        '<table class="tableblock"><caption class="title">圖中文字</caption><thead><tr><th><p>原文</p></th><th><p>譯文</p></th></tr></thead>'
        "<tbody><tr><td><p>Router</p></td><td><p>路由器</p></td></tr><tr><td><p>Switch</p></td><td><p>交換器</p></td></tr></tbody></table>"
        '<div class="paragraph"><p>下一段</p></div>',
        images_dir=images,
    )
    assert _lines(doc) == [
        ("7圖片", ""), ("7圖說", "#圖 (p003-1) 圖 2.1 路由器的位置"), ("7圖說", "---"), ("7圖說", "路由器   交換器"),
        ("Normal", ""), ("Normal", "下一段"),
    ]
    assert len(doc.inline_shapes) == 1
    assert not doc.tables  # the legend is lines of text, not a table


def test_figure_without_a_caption_still_carries_the_mark():
    doc = _build('<div id="pdftran-p9" class="imageblock"><div class="content"><img src="images/none.png"/></div></div>')
    assert ("7圖說", "#圖 (none)") in _lines(doc)  # the picture's file number; without a picture file it is the page
    doc = _build('<div id="pdftran-p9" class="imageblock"><div class="content"><p>no picture</p></div></div>')
    assert ("7圖說", "#圖 (原文p9)") in _lines(doc)


def test_a_figure_caption_is_bold_in_the_caption_style():
    doc = _build(
        '<div class="imageblock"><div class="content"><img src="images/x.png"/></div></div>'
        '<div class="paragraph"><p>Figure 3-1: The <strong>big</strong> picture</p></div>'
    )
    cap = [p for p in doc.paragraphs if p.style.name == "7圖說" and p.text.startswith("#圖")][0]
    assert [r.style.name for r in cap.runs if r.text == "big"] == ["2圖說加粗 字元"]


def test_admonitions_a_short_one_is_a_note_a_long_one_is_a_box():
    note = ('<div class="admonitionblock {k}"><table><tr><td class="icon"><div class="title">Note</div></td>'
            '<td class="content">{body}</td></tr></table></div>')
    one = note.format(k="warning", body='<div class="paragraph"><p>小心</p></div>')
    two = note.format(k="tip", body='<div class="title">提示</div><div class="paragraph"><p>甲</p></div><div class="paragraph"><p>乙</p></div>')
    doc = _build(one + two)
    assert _lines(doc) == [
        ("6筆圖", "!!!(警告)小心"),
        ("Normal", "#框"), ("5目的標", "提示"), ("5目的", "甲"), ("5目的", "乙"), ("Normal", "###"),
    ]


def test_table_header_row_repeats_and_cells_take_the_table_styles():
    doc = _build(
        '<table class="tableblock"><caption class="title">表 1. 對照</caption><thead><tr><th><p>名稱</p></th><th><p>說明</p></th></tr></thead>'
        '<tbody><tr><td><p>甲</p></td><td><p>很長很長的說明文字</p></td></tr><tr><td colspan="2"><p>橫跨兩欄</p></td></tr></tbody></table>'
    )
    assert _lines(doc) == [("Normal", "表 1. 對照")]
    t = doc.tables[0]
    assert t.style.name == "Table Grid" and len(t.rows) == 3
    assert [c.paragraphs[0].style.name for c in t.rows[0].cells] == ["8表格標", "8表格標"]
    assert t.rows[1].cells[0].paragraphs[0].style.name == "8表格"
    assert t.rows[0]._tr.trPr is not None and t.rows[0]._tr.trPr.find(docx_export.qn("w:tblHeader")) is not None
    assert t.rows[2].cells[0].text == "橫跨兩欄" and t.rows[2].cells[0]._tc is t.rows[2].cells[1]._tc


def test_display_and_inline_formulas_are_pictures(tmp_path):
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20"><rect width="40" height="20" fill="black"/></svg>'
    doc = _build(
        '<div class="paragraph"><p>設 <img class="math" src="math/m0001.svg" width="20.0" alt="" style="vertical-align: -2.50pt"/> 為真。</p></div>'
        '<div class="stemblock"><div class="content"><p class="mathdisp"><img class="math" src="math/m0001.svg" width="30.0" alt=""/></p></div></div>',
        math={"m0001": svg, "../evil": svg},
    )
    assert [s for s, _ in _lines(doc)] == ["Normal", "7圖片"]
    assert len(doc.inline_shapes) == 2
    assert doc.paragraphs[1].alignment == docx_export.WD_ALIGN_PARAGRAPH.CENTER  # the display formula is centred
    assert doc.paragraphs[0].alignment is None
    assert round(doc.inline_shapes[0].width.pt) == 20
    inline = doc.paragraphs[0].runs[1]
    assert inline._r.rPr.find(docx_export.qn("w:position")).get(docx_export.qn("w:val")) == "-5"


def test_a_display_formula_has_its_file_number_on_the_line_below():
    """Saved from the page it is `p032-eq2`: the 2nd formula of page 32 (inline ones count); the numbering starts again on each page."""
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20"><rect width="40" height="20"/></svg>'
    img = '<img class="math" src="math/m0001.svg" width="30.0" alt=""/>'
    doc = _build(
        f'<div id="pdftran-p32" class="paragraph"><p>設 {img} 為真，則</p></div>'
        f'<div class="stemblock"><div class="content"><p class="mathdisp">{img}</p></div></div>'
        f'<div id="pdftran-p33" class="stemblock"><div class="content"><p class="mathdisp">{img}</p></div></div>',
        math={"m0001": svg},
    )
    assert [x for x in _lines(doc) if x[0] != "Normal"] == [
        ("7圖片", ""), ("7圖說", "#圖 (p032-eq2)"), ("7圖片", ""), ("7圖說", "#圖 (p033-eq1)"),
    ]
    # the mark is after the picture, and an empty line follows it
    styles = [p.style.name for p in doc.paragraphs]
    assert styles[styles.index("7圖片") + 1] == "7圖說" and doc.paragraphs[styles.index("7圖片") + 2].text == ""


def test_the_block_after_a_page_anchor_gets_that_page_even_after_other_pages():
    doc = _build(
        '<div id="pdftran-p1" class="paragraph"><p>a</p></div>'
        '<div id="pdftran-p2" class="listingblock"><div class="content"><pre>x</pre></div></div>'
        '<div class="listingblock"><div class="content"><pre>y</pre></div></div>'
    )
    marks = [t for _, t in _lines(doc) if t.startswith("#程")]
    assert marks == ["#程 (原文p2)", "#程 (原文p2)"]


def test_text_between_chinese_characters_is_not_split_by_a_line_break():
    doc = _build('<div class="paragraph"><p>這是第一行\n這是第二行 and\nmore</p></div>')
    assert doc.paragraphs[0].text == "這是第一行這是第二行 and more"


def test_progress_is_reported_and_may_stop_the_export():
    seen = []
    _build("<p>a</p><p>b</p>", progress=lambda phase, f, pages=0: seen.append((phase, f)))
    assert seen[0][0] == "docx" and seen[-1][0] == "finish"

    def stop(phase, fraction, pages=0):
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError):
        _build("<p>a</p>", progress=stop)


# ---------------------------------------------------------------- templates
def _template_with(styles_to_drop=()):
    """A small .docx that has the manuscript styles except `styles_to_drop` (made by building a document and keeping its styles)."""
    data = docx_export.build_docx("t", [Chapter("c", f"<div {NS}><p>x</p></div>")])
    return data


def test_a_template_keeps_its_own_styles_and_is_emptied():
    base = docx_export.build_docx("t", [Chapter("c", f"<div {NS}><p>說明文字</p></div>")])
    doc = _build('<div class="sect1"><h2>章</h2></div>', template=base)
    assert [p.text for p in doc.paragraphs] == ["章"]  # the instructions of the template are gone
    assert doc.paragraphs[0].style.name == "0章名"


def test_dotx_is_accepted_and_an_old_dot_or_a_stranger_file_is_refused():
    base = docx_export.build_docx("t", [])
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as z, zipfile.ZipFile(buf, "w") as w:
        for item in z.infolist():
            blob = z.read(item.filename)
            if item.filename == "[Content_Types].xml":
                blob = blob.replace(docx_export.DOCUMENT_CT.encode(), docx_export.TEMPLATE_CT.encode())
            w.writestr(item, blob)
    docx, missing = docx_export.check_template(buf.getvalue())
    assert missing == [] and Document(io.BytesIO(docx))
    with pytest.raises(ValueError, match="舊版"):
        docx_export.check_template(docx_export.OLE_MAGIC + b"\0" * 100)
    with pytest.raises(ValueError, match="不是 Word"):
        docx_export.check_template(b"hello")
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as w:
        w.writestr("a.txt", "x")
    with pytest.raises(ValueError, match="不是 Word"):
        docx_export.check_template(plain.getvalue())


def test_check_template_lists_the_styles_a_plain_word_file_lacks():
    from docx import Document as D

    buf = io.BytesIO()
    D().save(buf)
    _, missing = docx_export.check_template(buf.getvalue())
    assert "0章名" in missing and "6程式" in missing and "內文" not in missing and "表格格線" not in missing


# ---------------------------------------------------------------- the server
def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFTRAN_FAKE", "1")
    return TestClient(create_app(tmp_path / "d"))


def test_word_export_endpoint_and_the_template_setting(sample_pdf, tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    pid = c.put("/api/projects?name=doc.pdf", content=sample_pdf.read_bytes()).json()["id"]
    body = {"title": "doc", "chapters": [{"title": "A", "xhtml": f'<div {NS}><div class="sect1"><h2>章名</h2></div></div>'}]}
    r = c.post(f"/api/projects/{pid}/export/docx", json=body)
    assert r.status_code == 200 and r.headers["content-type"].endswith("wordprocessingml.document")
    assert [p.text for p in Document(io.BytesIO(r.content)).paragraphs] == ["章名"]

    assert c.get("/api/settings").json()["docx_template"] is None
    buf = io.BytesIO()
    Document().save(buf)
    r = c.put("/api/docx-template?name=my.docx", content=buf.getvalue()).json()
    assert r["name"] == "my.docx" and "0章名" in r["missing"]
    assert c.get("/api/settings").json()["docx_template"] == "my.docx"
    assert c.put("/api/docx-template?name=x.docx", content=b"nope").status_code == 400
    assert c.get("/api/settings").json()["docx_template"] == "my.docx"  # a refused file changes nothing
    assert c.post(f"/api/projects/{pid}/export/docx", json=body).status_code == 200

    c2 = _client(tmp_path, monkeypatch)  # kept across restarts
    assert c2.get("/api/settings").json()["docx_template"] == "my.docx"
    assert c2.delete("/api/docx-template").json() == {"name": None}
    assert c2.get("/api/settings").json()["docx_template"] is None


def test_word_export_runs_as_a_job(sample_pdf, tmp_path, monkeypatch):
    import time

    c = _client(tmp_path, monkeypatch)
    pid = c.put("/api/projects?name=doc.pdf", content=sample_pdf.read_bytes()).json()["id"]
    body = {"title": "doc", "chapters": [{"title": "A", "xhtml": f"<div {NS}><p>內容</p></div>"}]}
    job = c.post(f"/api/projects/{pid}/export/docx/start", json=body).json()["job"]
    for _ in range(200):
        if c.get(f"/api/export-jobs/{job}").json()["state"] == "done":
            break
        time.sleep(0.05)
    r = c.get(f"/api/export-jobs/{job}/file?fmt=docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
