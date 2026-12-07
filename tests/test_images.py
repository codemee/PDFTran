import io
import time
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient

from pdftran import export
from pdftran.carry import is_incomplete
from pdftran.extract import Paragraph, extract_pages
from pdftran.pipeline import IMAGES_VERSION, Project, place_images, plan_pages
from pdftran.server import create_app
from pdftran.translate import TranslationResult


def _picture(w=300, h=200, seed=0):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    pix.set_rect(pix.irect, (30 + seed * 40, 120, 200))
    for x in range(0, w, 10):          # some detail so it is a believable picture
        pix.set_rect(pymupdf.IRect(x, 0, x + 3, h), (250, 250, 250))
    return pix.tobytes("png")


@pytest.fixture()
def pdf_with_images(tmp_path):
    """Page 1: text, a real figure, its caption. Page 2: text, a tiny icon, a page-sized background. Page 3: text."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=420, height=595)
    p1.insert_text((50, 100), "Chapter One", fontsize=22)
    p1.insert_textbox(pymupdf.Rect(50, 120, 370, 180), "A paragraph above the figure. It ends here.", fontsize=11)
    p1.insert_image(pymupdf.Rect(60, 200, 360, 400), stream=_picture())
    p1.insert_text((100, 300), "0.000250", fontsize=9)       # an axis label lying inside the figure
    p1.insert_textbox(pymupdf.Rect(50, 410, 370, 450), "Figure 1.1 A sample figure.", fontsize=10)
    p2 = doc.new_page(width=420, height=595)
    p2.insert_image(p2.rect, stream=_picture(seed=1), overlay=False, keep_proportion=False)  # background: covers the page
    p2.insert_image(pymupdf.Rect(60, 100, 80, 120), stream=_picture(20, 20, 2))   # icon: too small
    p2.insert_textbox(pymupdf.Rect(50, 150, 370, 250), "Second page text that is long enough to count. It ends here.", fontsize=11)
    p3 = doc.new_page(width=420, height=595)
    p3.insert_textbox(pymupdf.Rect(50, 100, 370, 200), "Third page text. It ends here.", fontsize=11)
    path = tmp_path / "figs.pdf"
    doc.save(path)
    return path


def test_extracts_real_figures_only_in_reading_order(pdf_with_images, tmp_path):
    pages = extract_pages(pdf_with_images, tmp_path / "images")
    kinds = [("IMG" if p.image else "txt") for p in pages[0]]
    assert kinds == ["txt", "txt", "IMG", "txt"]            # heading, paragraph, figure, caption
    fig = next(p for p in pages[0] if p.image)
    assert fig.image == "p001-1.png" and fig.text == "[IMG:p001-1.png]"
    assert not any("0.000250" in p.text for p in pages[0])   # labels inside a figure are not separate paragraphs
    assert (tmp_path / "images" / "p001-1.png").stat().st_size > 100
    assert not any(p.image for p in pages[1]) and not any(p.image for p in pages[2])   # icon and background skipped
    assert [f.name for f in (tmp_path / "images").iterdir()] == ["p001-1.png"]


def test_without_images_dir_nothing_is_extracted(pdf_with_images):
    assert not any(p.image for page in extract_pages(pdf_with_images) for p in page)


def test_a_picture_is_never_an_unfinished_paragraph():
    pic = Paragraph(text="[IMG:p001-1.png]", image="p001-1.png")
    assert is_incomplete(pic, Paragraph(text="lowercase start")) is False
    assert is_incomplete(Paragraph(text="ends without a stop"), pic) is True       # a picture is no "continuation"


def test_plan_pages_records_the_pictures(pdf_with_images, tmp_path):
    pages = plan_pages(extract_pages(pdf_with_images, tmp_path / "images"))
    assert pages[0]["images"] == ["p001-1.png"] and pages[1]["images"] == []


def test_place_images():
    names = ["p001-1.png"]
    kept = place_images("標題\n\n[IMG:p001-1.png]\n\n圖 1.1 說明", names)
    assert kept == "標題\n\nimage::images/p001-1.png[圖片]\n\n圖 1.1 說明"
    assert place_images("只有文字", names) == "只有文字\n\nimage::images/p001-1.png[圖片]"      # dropped marker: appended
    assert place_images("a [IMG:p001-1.png] b [IMG:p001-1.png]", names).count("image::") == 1   # repeated: once
    assert "IMG" not in place_images("x\n\n[IMG:nope.png]", names)                            # unknown: removed
    assert place_images("x\n\nimage::images/p001-1.png[]", names).count("image::") == 1        # model wrote the macro itself
    assert place_images("沒有圖的頁面", []) == "沒有圖的頁面"


def test_translation_puts_pictures_into_the_adoc(pdf_with_images, tmp_path):
    seen = []

    def echo(req):                      # keeps markers, like a model following the prompt
        seen.append(req.page_source)
        return TranslationResult(page_translation=req.page_source.replace("Chapter One", "第一章"), carry_translation=None, new_terms=[])

    proj = Project.create(tmp_path / "p", "figs", pdf_with_images.read_bytes(), "figs")
    assert (proj.dir / "images" / "p001-1.png").is_file() and proj.summary()["images"] == 1
    assert "[IMG:p001-1.png]" in seen_first(proj, echo, seen)
    adoc = (proj.dir / "figs.adoc").read_text(encoding="utf-8")
    assert "image::images/p001-1.png[圖片]" in adoc and "[IMG:" not in adoc


def seen_first(proj, translator, seen):
    proj.run(translator)
    return seen[0]


def _client(tmp_path, pdf):
    def factory():
        return lambda req: TranslationResult(page_translation=req.page_source, carry_translation=None, new_terms=[])

    c = TestClient(create_app(tmp_path / "data", translator_factory=factory))
    pid = c.put("/api/projects?name=figs.pdf", content=pdf.read_bytes()).json()["id"]
    c.post(f"/api/projects/{pid}/translate", json={"pages": "pending"})
    for _ in range(50):
        info = c.get(f"/api/projects/{pid}").json()
        if not info["running"] and all(p["status"] == "done" for p in info["pages"]):
            break
        time.sleep(0.1)
    return c, pid


def test_server_serves_pictures_and_bundles_them(pdf_with_images, tmp_path):
    c, pid = _client(tmp_path, pdf_with_images)
    assert c.get(f"/api/projects/{pid}").json()["images"] == 1
    r = c.get(f"/api/projects/{pid}/images/p001-1.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert c.get(f"/api/projects/{pid}/images/nope.png").status_code == 404
    assert c.get(f"/api/projects/{pid}/images/..%2Fstate.json").status_code == 404
    bundle = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/adoc-bundle").content))
    assert set(bundle.namelist()) == {f"{pid}.adoc", "images/p001-1.png"}
    flat = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/images-zip").content))
    assert flat.namelist() == ["p001-1.png"] and flat.read("p001-1.png")[:4] == b"\x89PNG"  # only the pictures, no folder


def test_formulas_zip_is_flat_and_checks_the_names(pdf_with_images, tmp_path):
    c, pid = _client(tmp_path, pdf_with_images)
    svg = '<svg xmlns="http://www.w3.org/2000/svg"/>'
    r = c.post(f"/api/projects/{pid}/formulas-zip", json={"files": [{"name": "p001-eq1.svg", "svg": svg}, {"name": "p012-eq2.svg", "svg": svg}]})
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.namelist() == ["p001-eq1.svg", "p012-eq2.svg"] and z.read("p001-eq1.svg").decode() == svg
    for bad in ([], [{"name": "../x.svg", "svg": svg}], [{"name": "p001-eq1.svg"}], "nope"):
        assert c.post(f"/api/projects/{pid}/formulas-zip", json={"files": bad}).status_code == 400


def test_export_embeds_the_pictures(pdf_with_images, tmp_path):
    c, pid = _client(tmp_path, pdf_with_images)
    chapter = {"title": "A", "xhtml": '<div xmlns="http://www.w3.org/1999/xhtml"><p>內容</p><img src="images/p001-1.png" alt="圖片"/></div>'}
    body = {"title": "figs", "chapters": [chapter]}
    epub = zipfile.ZipFile(io.BytesIO(c.post(f"/api/projects/{pid}/export/epub", json=body).content))
    assert "OEBPS/images/p001-1.png" in epub.namelist()
    assert 'href="images/p001-1.png" media-type="image/png"' in epub.read("OEBPS/content.opf").decode()
    pdf = pymupdf.open("pdf", c.post(f"/api/projects/{pid}/export/pdf", json=body).content)
    assert any(page.get_images() for page in pdf)             # the picture is really inside the PDF


def test_epub_ignores_pictures_that_do_not_exist(tmp_path):
    ch = [export.Chapter("A", '<div xmlns="http://www.w3.org/1999/xhtml"><img src="images/ghost.png" alt=""/></div>')]
    z = zipfile.ZipFile(io.BytesIO(export.build_epub("書", ch, images_dir=tmp_path)))
    assert not any(n.startswith("OEBPS/images/") for n in z.namelist())


def test_archive_roundtrip_keeps_the_pictures(pdf_with_images, tmp_path):
    c, pid = _client(tmp_path, pdf_with_images)
    blob = c.get(f"/api/projects/{pid}/archive").content
    assert "images/p001-1.png" in zipfile.ZipFile(io.BytesIO(blob)).namelist()
    other = TestClient(create_app(tmp_path / "other"))
    new_id = other.post("/api/projects/import", content=blob).json()["id"]
    assert other.get(f"/api/projects/{new_id}/images/p001-1.png").content == c.get(f"/api/projects/{pid}/images/p001-1.png").content
    # an archive whose state names a picture it does not contain is rejected
    broken = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as src, zipfile.ZipFile(broken, "w") as dst:
        for item in src.infolist():
            if not item.filename.startswith("images/"):
                dst.writestr(item, src.read(item))
    r = other.post("/api/projects/import", content=broken.getvalue())
    assert r.status_code == 400 and "圖片" in r.json()["detail"]


def test_prompt_explains_picture_markers():
    from pdftran.translate import SYSTEM_PROMPT

    assert "[IMG:" in SYSTEM_PROMPT and "carry_source" in SYSTEM_PROMPT.split("[IMG:")[1]


def _make_legacy(proj):
    """Turn a project into what an older version produced: no pictures, no markers, labels as paragraphs."""
    import shutil

    shutil.rmtree(proj.dir / "images", ignore_errors=True)
    for page in proj.pages:
        page.pop("images", None)
        page["own"] = [o for o in page["own"] if not o.get("image")]
    proj.save()


def test_old_projects_get_their_pictures_when_opened(pdf_with_images, tmp_path):
    def translator(req):
        return TranslationResult(page_translation="## 標題\n\n上面的段落。\n\n圖 1.1 範例圖片的說明。", carry_translation=None, new_terms=[])

    proj = Project.create(tmp_path / "p", "figs", pdf_with_images.read_bytes(), "figs")
    proj.run(translator)
    _make_legacy(proj)
    assert proj.legacy and not (proj.dir / "images").exists()

    assert proj.upgrade_images() == 1
    assert not proj.legacy and (proj.dir / "images" / "p001-1.png").is_file()
    assert proj.pages[0]["images"] == ["p001-1.png"] and proj.pages[1]["images"] == []
    assert any(o.get("image") for o in proj.pages[0]["own"])                     # re-translation will place it too
    text = proj.pages[0]["translation"]
    assert text.index("image::images/p001-1.png[圖片]") < text.index("圖 1.1")      # in front of the caption
    assert "image::" not in proj.pages[1]["translation"]
    assert proj.upgrade_images() == 0                                            # only once
    assert "image::images/p001-1.png" in (proj.dir / "figs.adoc").read_text(encoding="utf-8")


def test_old_project_upgraded_through_the_api_and_by_retranslating(pdf_with_images, tmp_path):
    c, pid = _client(tmp_path, pdf_with_images)
    folder = tmp_path / "data" / "projects" / pid
    import json, shutil

    shutil.rmtree(folder / "images")
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    for p in state["pages"]:
        p.pop("images", None)
        p["own"] = [o for o in p["own"] if not o.get("image")]
        p["translation"] = p["translation"].replace("image::images/p001-1.png[圖片]", "")
    (folder / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    other = TestClient(create_app(tmp_path / "data"))          # a fresh server reading the old-style folder
    info = other.get(f"/api/projects/{pid}").json()
    assert info["upgraded"] == 1 and info["images"] == 1
    assert other.get(f"/api/projects/{pid}").json()["upgraded"] == 0
    assert other.get(f"/api/projects/{pid}/images/p001-1.png").status_code == 200


def test_old_archives_stay_importable_and_get_upgraded(pdf_with_images, tmp_path):
    import json

    c, pid = _client(tmp_path, pdf_with_images)
    blob = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/archive").content))
    state = json.loads(blob.read("state.json"))
    for p in state["pages"]:
        p.pop("images", None)
    old = io.BytesIO()
    with zipfile.ZipFile(old, "w") as z:
        z.writestr("source.pdf", blob.read("source.pdf"))
        z.writestr("state.json", json.dumps(state))
    other = TestClient(create_app(tmp_path / "other"))
    new_id = other.post("/api/projects/import", content=old.getvalue()).json()["id"]
    assert other.get(f"/api/projects/{new_id}").json()["upgraded"] == 1


# ---------------------------------------------------------------- vector figures (found through their captions)
@pytest.fixture()
def pdf_with_vector_figure(tmp_path):
    """One page: a figure drawn with vector graphics + labels + caption; a shaded text box; a table; a paragraph
    that merely refers to a figure above some drawing."""
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=595)
    p.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "An introduction paragraph that is long enough to be body text. It ends here.", fontsize=11)
    # the figure: shapes + labels around it, caption below
    p.draw_rect(pymupdf.Rect(120, 160, 300, 260), color=(0.2, 0.3, 0.7), fill=(0.85, 0.9, 1))
    p.draw_circle(pymupdf.Point(170, 210), 25, color=(0, 0, 0))
    p.draw_line(pymupdf.Point(80, 190), pymupdf.Point(145, 205), color=(0, 0, 0))
    p.insert_text((60, 195), "x1", fontsize=8)
    p.insert_text((200, 215), "SIGN", fontsize=10)
    p.insert_textbox(pymupdf.Rect(50, 290, 370, 320), "Figure 1-2 The perceptron", fontsize=10)
    # a shaded box with running text: not a figure
    p.draw_rect(pymupdf.Rect(50, 350, 370, 440), color=(0.6, 0.6, 0.6), fill=(0.93, 0.93, 0.93))
    p.insert_textbox(pymupdf.Rect(58, 356, 362, 436), "Many users like to back up their own files using the archive program. " * 3, fontsize=9)
    # a table with a "Table" caption: not a figure
    for y in (470, 490, 510):
        p.draw_line(pymupdf.Point(50, y), pymupdf.Point(250, y), color=(0, 0, 0))
    p.insert_text((60, 485), "cell", fontsize=9)
    p.insert_textbox(pymupdf.Rect(50, 525, 370, 545), "Table 1-1 Some values", fontsize=10)
    path = tmp_path / "vec.pdf"
    doc.save(path)
    return path


def test_caption_number():
    from pdftran.extract import caption_number

    assert caption_number("Figure 1-2\u2002 The perceptron") == "1-2"
    assert caption_number("Figure 1–2 The perceptron") == "1-2"       # en dash
    assert caption_number("圖 1-2 感知器") == "1-2"
    assert caption_number("Fig. 3: A network") == "3"
    assert caption_number("Figure 1-7 shows these four data points") is None   # a reference in running text
    assert caption_number("Figure 2.1 illustrates a point.") is None
    assert caption_number("Table 1-2 Values") is None


def test_vector_figure_is_found_through_its_caption(pdf_with_vector_figure, tmp_path):
    pages = extract_pages(pdf_with_vector_figure, tmp_path / "images")
    pics = [p for p in pages[0] if p.image]
    assert [p.image for p in pics] == ["p001-v1.svg"] and pics[0].caption == "1-2"
    assert pics[0].labels == ["SIGN"]                                         # "x1" is a symbol, not worth translating
    texts = [p.text for p in pages[0] if not p.image]
    assert not any(t in ("x1", "SIGN") for t in texts)                       # labels belong to the figure
    assert any(t.startswith("Figure 1-2") for t in texts)                    # the caption stays text
    assert any("archive program" in t for t in texts)                        # the shaded text box stays text
    assert any(t.startswith("Table 1-1") for t in texts) and any(t == "cell" for t in texts)
    kinds = [("IMG" if p.image else "txt") for p in pages[0]]
    assert kinds.index("IMG") < next(i for i, p in enumerate(pages[0]) if p.text.startswith("Figure 1-2"))
    svg = (tmp_path / "images" / "p001-v1.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg") and "<path" in svg and "<text" not in svg   # vector, the text turned into paths
    with pymupdf.open(str(tmp_path / "images" / "p001-v1.svg")) as drawn:
        assert drawn[0].rect.width > 150 and drawn[0].rect.height > 60
    caption_y = next(p.y0 for p in pages[0] if p.text.startswith("Figure 1-2"))
    assert pics[0].y1 < caption_y                                            # the picture stops above the caption


def test_v1_projects_get_their_vector_figures(pdf_with_vector_figure, tmp_path):
    def translator(req):
        return TranslationResult(page_translation="開頭段落。\n\n圖 1-2 感知器\n\n資料表之後的文字。", carry_translation=None, new_terms=[])

    proj = Project.create(tmp_path / "p", "vec", pdf_with_vector_figure.read_bytes(), "vec")
    assert proj.state["images_version"] == IMAGES_VERSION and proj.pages[0]["images"] == ["p001-v1.svg"]
    proj.run(translator)
    # make it look like a version-1 project: raster-only extraction, no vector figure anywhere
    (proj.dir / "images" / "p001-v1.svg").unlink()
    page = proj.pages[0]
    page["images"] = []
    page["own"] = [o for o in page["own"] if not o.get("image")]
    page["translation"] = page["translation"].replace("image::images/p001-v1.svg[圖片]\n\n", "")
    proj.state["images_version"] = 1
    proj.save()
    assert proj.legacy and "image::" not in proj.pages[0]["translation"]

    assert proj.upgrade_images() == 1
    page = proj.pages[0]
    assert page["images"] == ["p001-v1.svg"] and (proj.dir / "images" / "p001-v1.svg").is_file()
    assert next(o for o in page["own"] if o.get("image"))["caption"] == "1-2"
    t = page["translation"]
    assert t.index("image::images/p001-v1.svg[圖片]") < t.index("圖 1-2 感知器")   # in front of its caption
    assert not proj.legacy and proj.upgrade_images() == 0


def test_picture_goes_before_the_caption_with_its_number():
    from pdftran.pipeline import insert_image_blocks

    text = "圖 1-1 第一張\n\n中間的文字\n\n圖 1-2 第二張"
    out = insert_image_blocks(text, ["p001-v1.svg"], {"p001-v1.svg": "1-2"})
    assert out.index("image::") > out.index("中間的文字") and out.index("image::") < out.index("圖 1-2")
    # no number known: before the first caption
    assert insert_image_blocks(text, ["x.png"]).index("image::") < text.index("圖 1-1") + 20


# ---------------------------------------------------------------- SVG figures and the text inside them
def test_figure_text_becomes_a_table_under_the_figure():
    from pdftran.pipeline import add_legends, place_images

    items = [{"source": "Input layer", "target": "輸入層"}, {"source": "x", "target": "x"}, {"source": "A|B", "target": "甲|乙"}]
    names, anchors = ["a.svg"], {"a.svg": "1-2"}
    text = "前文\n\n[IMG:a.svg]\n\n圖 1-2 感知器\n\n後文"
    out = place_images(text, names, anchors, {"a.svg": items})
    blocks = out.split("\n\n")
    assert blocks[1].startswith("image::images/a.svg[") and blocks[2] == "圖 1-2 感知器"      # caption right under the figure
    assert blocks[3].startswith(".圖中文字") and blocks[4] == "後文"                         # the table follows the caption
    assert "|Input layer |輸入層" in blocks[3] and "|x |x" not in blocks[3]               # untranslated rows are left out
    assert r"A\|B" in blocks[3]                                                            # a | in a cell is escaped
    # no caption after the figure: the table goes directly under it
    out = place_images("前文\n\n[IMG:a.svg]\n\n後文", names, anchors, {"a.svg": items})
    assert out.split("\n\n")[2].startswith(".圖中文字")
    assert add_legends(out, {"a.svg": items}, anchors).count(".圖中文字") == 1               # never twice
    # nothing to show: no table; a copy of the label block in the prose is dropped
    assert ".圖中文字" not in place_images("[IMG:a.svg]", names, anchors, {"a.svg": [{"source": "x", "target": "x"}]})
    assert "[圖中文字]" not in place_images("[IMG:a.svg]\n[圖中文字]\nInput layer\n[/圖中文字]", names, anchors, {})


def test_labels_travel_in_the_page_source_and_come_back_as_a_table(pdf_with_vector_figure, tmp_path):
    seen = []

    def translator(req):
        seen.append(req.page_source)
        import re

        prose = re.sub(r"\n\[圖中文字\]\n.*?\n\[/圖中文字\]", "", req.page_source, flags=re.S)
        return TranslationResult(page_translation=prose.replace("Figure 1-2 The perceptron", "圖 1-2 感知器"), carry_translation=None, new_terms=[],
                                 figure_texts=[{"image": "p001-v1.svg", "items": [{"source": "SIGN", "target": "符號函數"}]}])

    proj = Project.create(tmp_path / "p", "vec", pdf_with_vector_figure.read_bytes(), "vec")
    proj.run(translator)
    assert "[IMG:p001-v1.svg]\n[圖中文字]\nSIGN\n[/圖中文字]" in seen[0]
    t = proj.pages[0]["translation"]
    assert t.index("image::images/p001-v1.svg[") < t.index("圖 1-2 感知器") < t.index(".圖中文字")
    assert "|SIGN |符號函數" in t and "[圖中文字]" not in t


def test_figure_texts_are_read_tolerantly():
    from pdftran.translate import parse_tool_input

    r = parse_tool_input({"page_translation": "x", "carry_translation": None, "new_terms": [],
                          "figure_texts": [{"image": "a.svg", "items": [{"source": "Input", "target": "輸入"}, "Hidden => 隱藏"]}, {"image": "b.svg", "items": []}, "junk"]})
    assert r.figure_texts == [{"image": "a.svg", "items": [{"source": "Input", "target": "輸入"}, {"source": "Hidden", "target": "隱藏"}]}]
    assert parse_tool_input({"page_translation": "x"}).figure_texts == []


def test_svg_safety_check():
    from pdftran.archive import is_safe_svg

    assert is_safe_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>')
    assert is_safe_svg(b'<?xml version="1.0"?><svg><use xlink:href="#a"/><image href="data:image/png;base64,AAAA"/></svg>')
    for bad in (b"<svg><script>alert(1)</script></svg>", b'<svg onload="x()"></svg>', b'<svg><a href="javascript:x()"/></svg>',
                b'<svg><image href="http://evil.example/x.png"/></svg>', b"<svg><foreignObject/></svg>", b"not svg", b"\xff\xfe"):
        assert not is_safe_svg(bad), bad


def test_server_serves_svg_safely_and_rejects_unsafe_imports(pdf_with_vector_figure, tmp_path):
    c, pid = _client(tmp_path, pdf_with_vector_figure)
    r = c.get(f"/api/projects/{pid}/images/p001-v1.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert "sandbox" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    blob = c.get(f"/api/projects/{pid}/archive").content
    assert "images/p001-v1.svg" in zipfile.ZipFile(io.BytesIO(blob)).namelist()
    evil = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as src, zipfile.ZipFile(evil, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, b'<svg onload="alert(1)"><script>1</script></svg>' if item.filename.endswith(".svg") else src.read(item))
    other = TestClient(create_app(tmp_path / "other"))
    bad = other.post("/api/projects/import", content=evil.getvalue())
    assert bad.status_code == 400 and "SVG" in bad.json()["detail"]
    assert other.get("/api/projects").json() == []                                           # nothing was left behind
    assert other.post("/api/projects/import", content=blob).status_code == 200              # the genuine one is fine


def test_export_embeds_svg_figures(pdf_with_vector_figure, tmp_path):
    c, pid = _client(tmp_path, pdf_with_vector_figure)
    chapter = {"title": "A", "xhtml": '<div xmlns="http://www.w3.org/1999/xhtml"><p>內容</p><img src="images/p001-v1.svg" alt="圖片"/></div>'}
    body = {"title": "vec", "chapters": [chapter]}
    epub = zipfile.ZipFile(io.BytesIO(c.post(f"/api/projects/{pid}/export/epub", json=body).content))
    assert "OEBPS/images/p001-v1.svg" in epub.namelist()
    assert 'href="images/p001-v1.svg" media-type="image/svg+xml"' in epub.read("OEBPS/content.opf").decode()
    pdf = pymupdf.open("pdf", c.post(f"/api/projects/{pid}/export/pdf", json=body).content)
    assert any(page.get_images() for page in pdf)                                             # drawn into the PDF
    bundle = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/adoc-bundle").content))
    assert "images/p001-v1.svg" in bundle.namelist()


def test_png_vector_figures_of_version_2_become_svg(pdf_with_vector_figure, tmp_path):
    def translator(req):
        return TranslationResult(page_translation="開頭。\n\n圖 1-2 感知器\n\n之後。", carry_translation=None, new_terms=[])

    proj = Project.create(tmp_path / "p", "vec", pdf_with_vector_figure.read_bytes(), "vec")
    proj.run(translator)
    # what version 2 left behind: the figure as a PNG, referenced by name, no labels
    (proj.dir / "images" / "p001-v1.svg").unlink()
    (proj.dir / "images" / "p001-v1.png").write_bytes(b"\x89PNG old")
    page = proj.pages[0]
    page["images"] = ["p001-v1.png"]
    for o in page["own"]:
        if o.get("image"):
            o.update(image="p001-v1.png", text="[IMG:p001-v1.png]", labels=[])
    page["translation"] = page["translation"].replace("p001-v1.svg", "p001-v1.png")
    proj.state["images_version"] = 2
    proj.save()
    assert "images/p001-v1.png[" in proj.pages[0]["translation"]

    assert proj.upgrade_images() == 1
    page = proj.pages[0]
    assert page["images"] == ["p001-v1.svg"] and "images/p001-v1.svg[" in page["translation"] and "p001-v1.png" not in page["translation"]
    assert not (proj.dir / "images" / "p001-v1.png").exists() and (proj.dir / "images" / "p001-v1.svg").is_file()
    assert next(o for o in page["own"] if o.get("image"))["labels"] == ["SIGN"]
    assert proj.state["images_version"] == IMAGES_VERSION and proj.upgrade_images() == 0




def test_narrow_tall_vector_figure_is_found(tmp_path):
    """A flow chart only 39pt wide (Paar, Fig. 3.1) is still a figure."""
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=595)
    p.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "An introduction paragraph that is long enough to be body text. It ends here.", fontsize=11)
    for y in (150, 190, 230):
        p.draw_rect(pymupdf.Rect(190, y, 229, y + 14), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(210, 164), pymupdf.Point(210, 190), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(210, 204), pymupdf.Point(210, 230), color=(0, 0, 0))
    p.insert_textbox(pymupdf.Rect(50, 260, 370, 285), "Fig. 3.1 Principle of a round product cipher", fontsize=9)
    path = tmp_path / "narrow.pdf"
    doc.save(path)
    pics = [q for q in extract_pages(path, tmp_path / "images")[0] if q.image]
    assert [q.image for q in pics] == ["p001-v1.svg"] and pics[0].caption == "3.1"


def test_images_go_before_bold_captions_and_are_relocated():
    from pdftran.pipeline import insert_image_blocks, relocate_images

    text = "Intro.\n\n*圖 3.2* 擴散\n\nDES 是。\n\n*圖 3.3* DES 區塊加密法\n\nTail."
    out = insert_image_blocks(text, ["a.svg", "b.svg"], {"a.svg": "3.2", "b.svg": "3.3"})
    assert out.split("\n\n") == ["Intro.", "image::images/a.svg[圖片]", "*圖 3.2* 擴散", "DES 是。",
                                 "image::images/b.svg[圖片]", "*圖 3.3* DES 區塊加密法", "Tail."]
    wrong = "Intro.\n\n*圖 3.2* 擴散\n\nDES 是。\n\nimage::images/a.svg[圖片]\n\n*圖 3.3* DES\n\nimage::images/b.svg[圖片]\n\nTail."
    fixed = relocate_images(wrong, {"a.svg": "3.2", "b.svg": "3.3"})
    assert fixed.split("\n\n") == ["Intro.", "image::images/a.svg[圖片]", "*圖 3.2* 擴散", "DES 是。",
                                   "image::images/b.svg[圖片]", "*圖 3.3* DES", "Tail."]
    assert relocate_images(fixed, {"a.svg": "3.2", "b.svg": "3.3"}) == fixed


def test_figure_with_hairlines_is_found(tmp_path):
    """Paar Fig. 3.13: a dimension line and ticks (0pt high) around two boxes; the boxes alone are only 11pt high."""
    doc = pymupdf.open()
    p = doc.new_page(width=440, height=666)
    p.insert_textbox(pymupdf.Rect(54, 60, 386, 110), "An introduction paragraph that is long enough to be body text. It ends here.", fontsize=10)
    p.draw_line(pymupdf.Point(143, 246), pymupdf.Point(298, 246), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(143, 259), pymupdf.Point(187, 259), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(241, 259), pymupdf.Point(285, 259), color=(0, 0, 0))
    p.draw_rect(pymupdf.Rect(143, 264, 298, 275), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(187, 264), pymupdf.Point(187, 275), color=(0, 0, 0))
    p.insert_text((205, 289), "P = parity bit", fontsize=6)
    p.insert_textbox(pymupdf.Rect(54, 301, 386, 320), "Fig. 3.13 Location of the eight parity bits", fontsize=8)
    path = tmp_path / "hair.pdf"
    doc.save(path)
    pics = [q for q in extract_pages(path, tmp_path / "images")[0] if q.image]
    assert [q.image for q in pics] == ["p001-v1.svg"] and pics[0].caption == "3.13"
    assert pics[0].y0 < 250 and pics[0].y1 > 285          # the hairlines and the label are inside


def test_running_head_stays_out_of_the_figure_and_small_pseudocode_goes_in(tmp_path):
    """Paar Fig. 3.16 / 3.20: the figure starts right under the running head; a small pseudocode box sits beside it."""
    doc = pymupdf.open()
    p = doc.new_page(width=440, height=666)
    p.insert_text((54, 44), "3.4 Decryption     71", fontsize=8)                      # the running head
    p.insert_textbox(pymupdf.Rect(54, 400, 386, 480), "A body paragraph that is long enough to set the body size. " * 4, fontsize=10)
    p.draw_rect(pymupdf.Rect(200, 60, 350, 80), color=(0, 0, 0))                     # figure: boxes and arrows
    p.draw_rect(pymupdf.Rect(200, 120, 350, 140), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(275, 80), pymupdf.Point(275, 120), color=(0, 0, 0))
    p.draw_rect(pymupdf.Rect(200, 180, 350, 200), color=(0, 0, 0))
    p.draw_line(pymupdf.Point(275, 140), pymupdf.Point(275, 180), color=(0, 0, 0))
    p.insert_textbox(pymupdf.Rect(60, 100, 180, 160), "generateRoundKeys() for i = 1 to 31 do addRoundKey(STATE, Ki) sBoxLayer(STATE) end for", fontsize=6.5)
    p.insert_textbox(pymupdf.Rect(54, 215, 386, 235), "Fig. 3.20 Internal structure and pseudocode", fontsize=8.5)
    path = tmp_path / "head.pdf"
    doc.save(path)
    pages = extract_pages(path, tmp_path / "images")
    pics = [q for q in pages[0] if q.image]
    assert [q.image for q in pics] == ["p001-v1.svg"]
    assert pics[0].y0 > 50                                                            # the running head (y 36-46) is not drawn in
    assert pics[0].y0 < 70                                                            # … but the figure itself starts at its first box
    texts = [q.text for q in pages[0] if not q.image]
    assert not any("generateRoundKeys" in t for t in texts)                          # the pseudocode box is part of the figure

