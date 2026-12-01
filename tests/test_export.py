import io
import xml.etree.ElementTree as ET
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient

from pdftran import export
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
    assert c.post(f"/api/projects/{pid}/export/docx", json=body).status_code == 404
    assert c.post(f"/api/projects/{pid}/export/pdf", json={"chapters": []}).status_code == 400
    assert c.post("/api/projects/nope/export/pdf", json=body).status_code == 404
