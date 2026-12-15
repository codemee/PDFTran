import io
import time
import zipfile

import math
import pymupdf
import pytest
from fastapi.testclient import TestClient

from pdftran import export, extract
from pdftran.carry import is_incomplete
from pdftran.extract import Paragraph, extract_pages
from pdftran.pipeline import IMAGES_VERSION, Project, list_projects, page_source_text, place_images, plan_pages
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
    """Page 1: text, a real figure, its caption. Page 2: text, a tiny dot, a page-sized background. Page 3: text."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=420, height=595)
    p1.insert_text((50, 100), "Chapter One", fontsize=22)
    p1.insert_textbox(pymupdf.Rect(50, 120, 370, 180), "A paragraph above the figure. It ends here.", fontsize=11)
    p1.insert_image(pymupdf.Rect(60, 200, 360, 400), stream=_picture())
    p1.insert_text((100, 300), "0.000250", fontsize=9)       # an axis label lying inside the figure
    p1.insert_textbox(pymupdf.Rect(50, 410, 370, 450), "Figure 1.1 A sample figure.", fontsize=10)
    p2 = doc.new_page(width=420, height=595)
    p2.insert_image(p2.rect, stream=_picture(seed=1), overlay=False, keep_proportion=False)  # background: covers the page
    p2.insert_image(pymupdf.Rect(60, 100, 66, 106), stream=_picture(20, 20, 2))   # a dot: too small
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
    assert not any(p.image for p in pages[1]) and not any(p.image for p in pages[2])   # dot and background skipped
    assert [f.name for f in (tmp_path / "images").iterdir()] == ["p001-1.png"]


def test_small_icons_joined_by_lines_are_one_figure(tmp_path):
    """A network diagram made of several small pictures and the lines between them is one figure, not one per icon."""
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=595)
    p.insert_textbox(pymupdf.Rect(50, 60, 370, 120), "A paragraph above the figure. It ends here.", fontsize=11)
    for k in range(4):
        y = 150 + k * 60
        p.insert_image(pymupdf.Rect(150, y, 190, y + 30), stream=_picture(40, 30, k))
        if k:
            p.draw_line((170, y - 30), (170, y))     # the line from the icon above
    p.insert_textbox(pymupdf.Rect(50, 390, 370, 420), "Figure 1.5 Access network.", fontsize=10)
    path = tmp_path / "icons.pdf"
    doc.save(path)
    pages = extract_pages(path, tmp_path / "images")
    figs = [q for q in pages[0] if q.image]
    assert len(figs) == 1
    assert not any(q.image for q in pages[0] if "Figure 1.5" in q.text)


def test_caption_with_a_symbol_after_the_number_is_a_caption():
    assert extract.caption_number("Figure 1.5 \x02 DSL Internet access") == "1.5"   # the ♦ comes through as a control character
    assert extract.caption_number("Figure 1.5 ♦ DSL Internet access") == "1.5"
    assert extract.caption_number("Figure 1.5 shows the DSL link and how it is used in homes.") is None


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


def _upgrade(client, pid) -> dict:
    """Ask for the background upgrade of an older project and wait until it is over; returns the final status."""
    job = client.post(f"/api/projects/{pid}/upgrade").json()
    deadline = time.time() + 90
    while job["state"] == "running" and time.time() < deadline:
        time.sleep(0.2)
        job = client.get(f"/api/projects/{pid}/upgrade").json()
    assert job["state"] == "done", job
    return job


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
    assert other.get(f"/api/projects/{pid}").json()["legacy"] is True          # opening only tells; the page asks for the upgrade
    assert _upgrade(other, pid)["changed"] == 1
    info = other.get(f"/api/projects/{pid}").json()
    assert info["legacy"] is False and info["images"] == 1
    assert _upgrade(other, pid)["changed"] == 0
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
    assert _upgrade(other, new_id)["changed"] == 1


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



# ---------------------------------------------------------------- diagrams without a "Figure N" caption
@pytest.fixture()
def pdf_with_uncaptioned_diagram(tmp_path):
    """Page 1: a family-tree diagram (slanted lines, many short labels, a plain caption). Page 2: a grid table with many short
    cells (horizontal / vertical rules only). Page 3: a boxed area with running text."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=420, height=595)
    p1.insert_text((50, 40), "Family of systems", fontsize=14)
    prev = pymupdf.Point(200, 90)
    for k in range(12):                                  # one connected tree: a slanted branch to every node
        node = pymupdf.Point(70 + (k % 3) * 120, 110 + k * 30)
        p1.draw_line(prev, node, color=(0, 0, 0))
        p1.draw_line(pymupdf.Point(200, 90), node, color=(0, 0, 0))
        p1.insert_text((node.x + 4, node.y + 4), f"Node{k}", fontsize=8)   # one label per line, so each is its own block
        prev = node
    p1.insert_textbox(pymupdf.Rect(50, 500, 370, 530), "Major steps of the family", fontsize=10)
    p2 = doc.new_page(width=420, height=595)
    for r in range(11):
        p2.draw_line(pymupdf.Point(50, 100 + r * 40), pymupdf.Point(370, 100 + r * 40), color=(0, 0, 0))
    for c in range(5):
        p2.draw_line(pymupdf.Point(50 + c * 80, 100), pymupdf.Point(50 + c * 80, 500), color=(0, 0, 0))
    for r in range(10):
        for c in range(4):
            p2.insert_text((56 + c * 80, 125 + r * 40), f"c{r}{c}", fontsize=9)
    p3 = doc.new_page(width=420, height=595)
    p3.draw_rect(pymupdf.Rect(40, 60, 380, 540), color=(0.5, 0.5, 0.5))
    for k in range(12):
        p3.draw_line(pymupdf.Point(60, 80 + k * 30), pymupdf.Point(340, 100 + k * 30), color=(0.7, 0.7, 0.7))
        p3.insert_text((70, 90 + k * 30), f"item{k}", fontsize=8)
    p3.insert_textbox(pymupdf.Rect(60, 450, 360, 530), "Long running text inside the box that is certainly prose and not a label. " * 3, fontsize=10)
    p4 = doc.new_page(width=420, height=595)                 # a reproduced document page: big frame, slanted lines, small long passages
    p4.draw_rect(pymupdf.Rect(40, 60, 380, 540), color=(0.5, 0.5, 0.5))
    for k in range(12):
        p4.draw_line(pymupdf.Point(60, 80 + k * 10), pymupdf.Point(100, 100 + k * 10), color=(0.7, 0.7, 0.7))
        p4.insert_text((120, 90 + k * 30), f"tag{k}", fontsize=8)
    for y in (400, 460):
        p4.insert_textbox(pymupdf.Rect(60, y, 360, y + 50), "A small-print passage of the reproduced document that is clearly running text. " * 2, fontsize=6)
    path = tmp_path / "diagram.pdf"
    doc.save(path)
    return path


def test_diagram_without_a_caption_number_is_a_figure(pdf_with_uncaptioned_diagram, tmp_path):
    pages = extract_pages(pdf_with_uncaptioned_diagram, tmp_path / "images")
    pics = [p for p in pages[0] if p.image]
    assert [p.image for p in pics] == ["p001-v1.svg"]
    assert not any(p.text.startswith("Node") for p in pages[0])                    # its labels are not separate paragraphs
    assert any("Major steps" in p.text for p in pages[0])                          # the caption stays text
    assert not any(p.image for p in pages[1])                                      # a table: only horizontal / vertical rules
    assert any(p.text.startswith("Long running text") for p in pages[2])           # running text inside the frame stays text, whatever is drawn there
    assert sum(p.text.startswith("A small-print passage") for p in pages[3]) == 2    # small-print passages are text, not swallowed by the drawing


def test_diagram_takes_in_the_pieces_drawn_next_to_its_main_body(tmp_path):
    """A page-sized diagram is often several drawings: the main body and, apart from it, a starburst or a callout. All of them
    belong to the figure (the picture was cut at the left edge of such a piece)."""
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=595)
    prev = pymupdf.Point(200, 90)
    for k in range(12):
        node = pymupdf.Point(110 + (k % 3) * 100, 110 + k * 30)
        page.draw_line(prev, node, color=(0, 0, 0))
        page.draw_line(pymupdf.Point(200, 90), node, color=(0, 0, 0))
        page.insert_text((node.x + 4, node.y + 4), f"Node{k}", fontsize=8)
        prev = node
    burst = [pymupdf.Point(60 + 20 * (1 + (i % 2)) * math.cos(i * math.pi / 8), 120 + 20 * (1 + (i % 2)) * math.sin(i * math.pi / 8)) for i in range(16)]
    page.draw_polyline(burst, color=(0, 0, 0), fill=(0.8, 0.8, 0.8), closePath=True)   # a starburst 10 pt left of the tree (apart from its cluster)
    blocks = extract._raw_page(page)
    region = extract._uncaptioned_diagram(page, blocks, [], 10.0)
    assert region is not None
    assert region.x0 <= 24 and region.x1 >= 300  # the starburst (x from about 22) is inside, not cut off at the main body's edge

def test_images_version_covers_uncaptioned_diagrams():
    assert IMAGES_VERSION >= 8


# ---------------------------------------------------------------- figures marked by hand
@pytest.fixture()
def manual_project(tmp_path):
    """Page 1: a paragraph, a drawing with two labels, "Figure 1.1" caption (found by the extraction), a last paragraph.
    Page 2: the same without the caption: the extraction finds nothing there."""
    doc = pymupdf.open()
    for captioned in (True, False):
        p = doc.new_page(width=420, height=595)
        p.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "First paragraph of the page. It ends here.", fontsize=11)
        p.draw_rect(pymupdf.Rect(120, 160, 300, 260), color=(0.2, 0.3, 0.7), fill=(0.85, 0.9, 1))
        p.draw_circle(pymupdf.Point(170, 210), 25, color=(0, 0, 0))
        p.insert_text((130, 180), "Alpha", fontsize=9)
        p.insert_text((220, 240), "Beta", fontsize=9)
        if captioned:
            p.insert_textbox(pymupdf.Rect(50, 290, 370, 320), "Figure 1.1 The picture", fontsize=10)
        p.insert_textbox(pymupdf.Rect(50, 340, 370, 400), "Last paragraph of the page. It ends here.", fontsize=11)
    pdf = tmp_path / "m.pdf"
    doc.save(pdf)
    return Project.create(tmp_path / "data" / "projects", "m", pdf.read_bytes(), "m")


FRAME = [100 / 420, 150 / 595, 320 / 420, 270 / 595]  # the drawing with its labels, as shares of the page


def _translated(proj, n, text):
    proj.pages[n - 1]["translation"] = text
    proj.pages[n - 1]["status"] = "done"


def test_manual_figure_goes_into_source_and_translation(manual_project):
    proj = manual_project
    _translated(proj, 2, "第一段。\n\n最後一段。")
    assert proj.pages[1]["images"] == []
    entry = proj.add_manual_figure(2, FRAME)
    page = proj.pages[1]
    assert entry["image"] == "p002-m1.svg" and (proj.dir / "images" / "p002-m1.svg").is_file()
    assert [bool(o.get("image")) for o in page["own"]] == [False, True, False]        # between the two paragraphs
    assert not any(o["text"] in ("Alpha", "Beta") for o in page["own"])               # its labels are part of the picture now
    assert entry["labels"] == ["Alpha", "Beta"] and page["images"] == ["p002-m1.svg"]
    assert page["translation"] == "第一段。\n\nimage::images/p002-m1.svg[圖片]\n\n最後一段。"
    assert "[IMG:p002-m1.svg]" in page_source_text(page)
    assert proj.summary()["pages"][1]["manual"] == [{"name": "p002-m1.svg", "frac": entry["frac"]}]
    assert "image::images/p002-m1.svg" in (proj.dir / "m.adoc").read_text(encoding="utf-8")


def test_manual_figure_on_an_untranslated_page_only_changes_the_source(manual_project):
    manual_project.add_manual_figure(2, FRAME)
    assert manual_project.pages[1]["translation"] == "" and manual_project.pages[1]["images"] == ["p002-m1.svg"]


def test_manual_figure_goes_before_its_caption(manual_project):
    proj = manual_project
    auto = next(o for o in proj.pages[0]["own"] if o.get("image"))
    assert auto["caption"] == "1.1" and not auto.get("manual")
    _translated(proj, 1, "第一段。\n\nimage::images/p001-v1.svg[圖片]\n\n圖 1.1 這張圖\n\n最後一段。")
    proj.add_manual_figure(1, FRAME)
    page = proj.pages[0]
    assert [o["image"] for o in page["own"] if o.get("image")] == ["p001-m1.svg"]       # the covered picture is replaced
    assert page["images"] == ["p001-m1.svg"] and not (proj.dir / "images" / "p001-v1.svg").exists()
    assert page["translation"] == "第一段。\n\nimage::images/p001-m1.svg[圖片]\n\n圖 1.1 這張圖\n\n最後一段。"
    assert page["own"][[i for i, o in enumerate(page["own"]) if o.get("image")][0] + 1]["text"].startswith("Figure 1.1")  # the caption stays text


def test_a_second_box_over_a_manual_figure_replaces_it(manual_project):
    proj = manual_project
    proj.add_manual_figure(2, FRAME)
    proj.add_manual_figure(2, [110 / 420, 155 / 595, 310 / 420, 265 / 595])
    page = proj.pages[1]
    assert [o["image"] for o in page["own"] if o.get("image")] == ["p002-m2.svg"] and page["images"] == ["p002-m2.svg"]
    assert not (proj.dir / "images" / "p002-m1.svg").exists()
    assert sum(not o.get("image") for o in page["own"]) == 2                         # the labels were restored and hidden again once


def test_removing_a_manual_figure_brings_the_text_back(manual_project):
    proj = manual_project
    before = [o["text"] for o in proj.pages[1]["own"]]
    _translated(proj, 2, "第一段。\n\n最後一段。")
    proj.add_manual_figure(2, FRAME)
    proj.remove_manual_figure(2, "p002-m1.svg")
    page = proj.pages[1]
    assert [o["text"] for o in page["own"]] == before and page["images"] == []
    assert page["translation"] == "第一段。\n\n最後一段。" and not (proj.dir / "images" / "p002-m1.svg").exists()
    with pytest.raises(ValueError):
        proj.remove_manual_figure(2, "p002-m1.svg")


def test_manual_figure_rejects_bad_boxes_and_a_running_translation(manual_project):
    proj = manual_project
    with pytest.raises(ValueError):
        proj.add_manual_figure(2, [0.1, 0.1, 0.1005, 0.1005])        # a slip of the mouse
    with pytest.raises(ValueError):
        proj.add_manual_figure(2, [0.1, "x", 0.5, 0.5])
    proj.running = True
    with pytest.raises(ValueError, match="翻譯進行中"):
        proj.add_manual_figure(2, FRAME)
    assert proj.pages[1]["images"] == []


def test_manual_figures_survive_a_new_plan_and_a_new_extraction(manual_project):
    proj = manual_project
    proj.add_manual_figure(2, FRAME)
    proj.state["images_version"] = 1                                   # an old extraction: the pictures are made again
    proj.upgrade_images()
    assert proj.pages[1]["images"] == ["p002-m1.svg"] and any(o.get("manual") for o in proj.pages[1]["own"])
    assert proj.replan()
    page = proj.pages[1]
    assert [o["image"] for o in page["own"] if o.get("image")] == ["p002-m1.svg"] and page["images"] == ["p002-m1.svg"]
    assert not any(o["text"] in ("Alpha", "Beta") for o in page["own"])


def test_manual_figure_api(manual_project, tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    r = client.post("/api/projects/m/pages/2/figures", json={"rect": FRAME})
    assert r.status_code == 200 and r.json() == {"name": "p002-m1.svg", "translated": False}
    assert client.get("/api/projects/m").json()["pages"][1]["manual"][0]["name"] == "p002-m1.svg"
    assert client.get("/api/projects/m/images/p002-m1.svg").status_code == 200
    assert client.post("/api/projects/m/pages/2/figures", json={"rect": [0, 0, 0.001, 0.001]}).status_code == 400
    assert client.post("/api/projects/m/pages/9/figures", json={"rect": FRAME}).status_code == 404
    assert client.delete("/api/projects/m/pages/2/figures/p002-m1.svg").status_code == 200
    assert client.delete("/api/projects/m/pages/2/figures/p002-m1.svg").status_code == 404


# ---------------------------------------------------------------- small and repeated pictures, drawings without a caption
@pytest.fixture()
def pdf_with_small_pictures(tmp_path):
    """Page 1: a sentence with a symbol inside its line, a 30 pt symbol of its own, a 6 pt dot, a logo. Pages 2-4: the same logo
    in the same place (decoration)."""
    logo = _picture(40, 40, 3)
    doc = pymupdf.open()
    p1 = doc.new_page(width=420, height=595)
    p1.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "A paragraph with a small symbol inside the line, which goes on for a while. It ends here.", fontsize=11)
    p1.insert_image(pymupdf.Rect(200, 64, 214, 76), stream=_picture(14, 12, 1))     # inside the line of text
    p1.insert_image(pymupdf.Rect(60, 150, 90, 180), stream=_picture(30, 30, 2))     # a symbol standing alone
    p1.insert_image(pymupdf.Rect(60, 200, 66, 206), stream=_picture(6, 6, 4))       # a dot
    p1.insert_image(pymupdf.Rect(200, 300, 240, 340), stream=logo)                  # the logo, but not where it is on the other pages
    p1.insert_textbox(pymupdf.Rect(50, 400, 370, 450), "Closing paragraph of the page. It ends here.", fontsize=11)
    for _ in range(3):
        p = doc.new_page(width=420, height=595)
        p.insert_textbox(pymupdf.Rect(50, 100, 370, 150), "Some text on the page. It ends here.", fontsize=11)
        p.insert_image(pymupdf.Rect(300, 500, 340, 540), stream=logo)               # the same place every time
    path = tmp_path / "small.pdf"
    doc.save(path)
    return path


def test_small_symbols_are_kept_and_only_dots_inline_symbols_and_decorations_are_left_out(pdf_with_small_pictures, tmp_path):
    stats = {}
    pages = extract_pages(pdf_with_small_pictures, tmp_path / "images", stats)
    pics = [p for p in pages[0] if p.image]
    assert sorted(round(p.y0) for p in pics) == [150, 300]       # the 30 pt symbol, and the logo (not in its usual place here)
    assert stats == {"small": 1, "inline": 1, "repeated": 3}
    assert not any(p.image for page in pages[1:] for p in page)  # the logo in the same place on pages 2-4 is decoration


def test_project_remembers_what_was_left_out(pdf_with_small_pictures, tmp_path):
    proj = Project.create(tmp_path / "o", "s", pdf_with_small_pictures.read_bytes(), "s")
    assert proj.summary()["skipped"] == {"small": 1, "inline": 1, "repeated": 3}


@pytest.fixture()
def pdf_with_drawings(tmp_path):
    """Page 1: a hint box (icon drawn with curves on a grey bar with a label, a grey description box). Page 2: a flow chart without
    caption. Page 3: a table (rules only). Page 4: running text inside a drawing made of curves."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=420, height=595)
    p1.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "An introduction paragraph that is long enough to be body text. It ends here.", fontsize=11)
    p1.draw_rect(pymupdf.Rect(40, 200, 380, 240), color=None, fill=(0.5, 0.5, 0.5))
    for cx in (62, 72, 82):
        p1.draw_circle(pymupdf.Point(cx, 220), 12, color=(0, 0, 0))                     # the icon: curves
    p1.insert_text((200, 225), "Hints & Tips", fontsize=12)
    p1.draw_rect(pymupdf.Rect(40, 250, 380, 300), color=(0.9, 0.9, 0.9), fill=(0.9, 0.9, 0.9))
    p1.insert_textbox(pymupdf.Rect(46, 254, 374, 298), "These boxes contain interesting tips. This is not what the book is all about, but we cannot help ourselves.", fontsize=10)
    p1.insert_textbox(pymupdf.Rect(50, 340, 370, 380), "Closing paragraph of the page. It ends here.", fontsize=11)
    p2 = doc.new_page(width=420, height=595)
    p2.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "A paragraph above the flow chart. It ends here.", fontsize=11)
    for y, label in ((150, "Start"), (230, "Process"), (310, "End")):
        p2.draw_rect(pymupdf.Rect(60, y, 160, y + 30), color=(0, 0, 0))
        p2.insert_textbox(pymupdf.Rect(62, y + 8, 158, y + 28), label, fontsize=9, align=1)
    for y in (180, 260):
        p2.draw_line(pymupdf.Point(100, y), pymupdf.Point(125, y + 50), color=(0, 0, 0))   # slanted connectors
        p2.draw_line(pymupdf.Point(125, y), pymupdf.Point(100, y + 50), color=(0, 0, 0))
        p2.draw_bezier(pymupdf.Point(130, y), pymupdf.Point(150, y + 20), pymupdf.Point(170, y + 20), pymupdf.Point(190, y + 50), color=(0, 0, 0))
        p2.draw_bezier(pymupdf.Point(135, y), pymupdf.Point(155, y + 20), pymupdf.Point(175, y + 20), pymupdf.Point(195, y + 50), color=(0, 0, 0))
    p3 = doc.new_page(width=420, height=595)
    for r in range(6):
        p3.draw_line(pymupdf.Point(50, 100 + r * 30), pymupdf.Point(370, 100 + r * 30), color=(0, 0, 0))
    for c in range(5):
        p3.draw_line(pymupdf.Point(50 + c * 80, 100), pymupdf.Point(50 + c * 80, 250), color=(0, 0, 0))
    p3.insert_text((60, 120), "cell", fontsize=9)
    p4 = doc.new_page(width=420, height=595)
    p4.draw_circle(pymupdf.Point(210, 250), 120, color=(0, 0, 0))
    for k in range(3):
        p4.draw_bezier(pymupdf.Point(100, 150 + k * 20), pymupdf.Point(150, 130 + k * 20), pymupdf.Point(270, 170 + k * 20), pymupdf.Point(320, 150 + k * 20), color=(0, 0, 0))
    p4.insert_textbox(pymupdf.Rect(110, 180, 310, 330), "Running text inside the drawing that is certainly prose and not a label. " * 4, fontsize=10)
    path = tmp_path / "drawings.pdf"
    doc.save(path)
    return path


def test_a_drawing_made_of_curves_is_a_picture_without_any_caption(pdf_with_drawings, tmp_path):
    pages = extract_pages(pdf_with_drawings, tmp_path / "images")
    icon = [p for p in pages[0] if p.image]
    assert [p.image for p in icon] == ["p001-v1.svg"] and 190 < icon[0].y0 < 215 and icon[0].y1 < 245
    texts = [p.text for p in pages[0] if not p.image]
    assert "Hints & Tips" in texts and any(t.startswith("These boxes") for t in texts)   # the bar's label and the box text stay text
    chart = [p for p in pages[1] if p.image]
    assert [p.image for p in chart] == ["p002-v1.svg"]
    assert not any(p.text in ("Start", "Process", "End") for p in pages[1])              # the chart's labels are part of the picture
    assert not any(p.image for p in pages[2])                                              # a table: rules only
    assert not any(p.image for p in pages[3])                                              # running text inside the drawing


def test_a_new_icon_goes_where_its_place_on_the_page_says(pdf_with_drawings, tmp_path):
    proj = Project.create(tmp_path / "o", "d", pdf_with_drawings.read_bytes(), "d")
    page = proj.pages[0]
    for o in [o for o in page["own"] if o.get("image")]:           # an old project: no picture yet
        (proj.dir / "images" / o["image"]).unlink()
        page["own"].remove(o)
    page["images"] = []
    page["translation"], page["status"] = "引言。\n\n提示\n\n說明。\n\n結尾。", "done"
    proj.state["images_version"] = 1
    proj.upgrade_images()
    blocks = proj.pages[0]["translation"].split("\n\n")
    assert blocks[1].startswith("image::images/p001-v1.svg") and len(blocks) == 5    # after the introduction, before the hint


def test_text_amount_and_headings_decide_where_a_figure_goes():
    from pdftran.pipeline import insert_image_at, place_hints

    blocks = ["* 項目一\n* 項目二" + "。" * 500, "車牌說明。", "== 5.2 工作坊", "內文一。" + "字" * 90, "內文二。" + "字" * 110]
    text = "\n\n".join(blocks)
    img = "image::images/p142-m1.svg[圖片]"
    # the source breaks the text above the figure into many blocks, the translation has one big list: characters count, not blocks
    own = [{"text": "x" * 60, "y0": 60 + 25 * k, "y1": 80 + 25 * k} for k in range(12)] + [
        {"text": "5.2 Workshops", "bold": True, "y0": 471, "y1": 491}, {"text": "y" * 560, "y0": 498, "y1": 565}]
    ratio, before, after = place_hints(own, 380, 465)
    assert before and not after and 0.4 < ratio < 0.6                        # a numbered, bold line right below the figure is a heading
    assert insert_image_at(text, "p142-m1.svg", ratio, "", before, after).split("\n\n")[2] == img   # before the translated heading
    assert insert_image_at(text, "p142-m1.svg", 0.5).split("\n\n").index(img) == 1                   # without the heading hint: by amount of text
    assert insert_image_at(text, "p142-m1.svg", ratio, "", False, True).split("\n\n")[3] == img     # text above is a heading: right after one
    assert insert_image_at("甲。\n\n乙。", "p001-m1.svg", 0.0).split("\n\n")[0].startswith("image::")


def test_pieces_of_one_figure_that_overlap_become_one_picture(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=595)
    p.insert_textbox(pymupdf.Rect(50, 60, 370, 110), "An introduction paragraph that is long enough to be body text. It ends here.", fontsize=11)
    for cx in (80, 340):                                     # two symbols far apart …
        p.draw_circle(pymupdf.Point(cx, 220), 14, color=(0, 0, 0))
        p.draw_circle(pymupdf.Point(cx + 6, 220), 14, color=(0, 0, 0))
    p.insert_text((58, 224), "A label that runs from the first symbol to the second one", fontsize=11)   # … joined by a label lying on both
    p.insert_textbox(pymupdf.Rect(50, 340, 370, 380), "Closing paragraph of the page. It ends here.", fontsize=11)
    path = tmp_path / "pieces.pdf"
    doc.save(path)
    pics = [x for x in extract_pages(path, tmp_path / "images")[0] if x.image]
    assert len(pics) == 1


# ---------------------------------------------------------------- moving a figure in the translation
def test_move_image_block_moves_the_figure_with_its_text_table():
    from pdftran.pipeline import LEGEND_TITLE, move_image_block

    table = LEGEND_TITLE + '\n[caption="",cols="1,1",options="header"]\n|===\n|原文 |譯文\n|Hint |提示\n|==='
    text = "\n\n".join(["_海報_", "海報像徽章。", "image::images/p141-v1.svg[圖片]", table, "* 項目一\n* 項目二", "結尾。"])
    up, moved = move_image_block(text, "p141-v1.svg", -1)
    assert moved and up.split("\n\n")[:2] == ["_海報_", "image::images/p141-v1.svg[圖片]"]
    assert up.split("\n\n")[2].startswith(LEGEND_TITLE)                      # the table stays right below its figure
    up2, _ = move_image_block(up, "p141-v1.svg", -1)
    assert up2.startswith("image::images/p141-v1.svg") and up2.split("\n\n")[1].startswith(LEGEND_TITLE)
    assert move_image_block(up2, "p141-v1.svg", -1) == (up2, False)           # already first: nothing moves
    down, moved = move_image_block(text, "p141-v1.svg", 1)
    assert moved and down.split("\n\n")[2].startswith("* 項目一") and down.split("\n\n")[3].startswith("image::")   # a list is one block
    with pytest.raises(ValueError):
        move_image_block(text, "nope.svg", 1)


def test_a_table_after_a_caption_stays_with_the_caption():
    from pdftran.pipeline import LEGEND_TITLE, move_image_block

    table = LEGEND_TITLE + "\n|===\n|a |b\n|==="
    text = "\n\n".join(["前言。", "image::images/p001-v1.svg[圖片]", "圖 1.1 說明", table, "後文。"])
    down, _ = move_image_block(text, "p001-v1.svg", 1)
    assert down.split("\n\n")[1] == "圖 1.1 說明" and down.split("\n\n")[2] == table.split("\n\n")[0] and "image::" in down.split("\n\n")[3]


def test_move_figure_api(manual_project, tmp_path):
    proj = manual_project
    _translated(proj, 2, "標題\n\n第一段。\n\n最後一段。")
    proj.add_manual_figure(2, FRAME)
    blocks = proj.pages[1]["translation"].split("\n\n")
    at = next(i for i, b in enumerate(blocks) if b.startswith("image::"))
    client = TestClient(create_app(tmp_path / "data"))
    url = "/api/projects/m/pages/2/figures/p002-m1.svg/move"
    r = client.post(url, json={"delta": -1})
    assert r.status_code == 200 and r.json() == {"moved": at > 0}
    after = Project.load(tmp_path / "data" / "projects", "m").pages[1]
    assert after["translation"].split("\n\n").index("image::images/p002-m1.svg[圖片]") == max(at - 1, 0)
    assert after["edited"] is True                                                    # moving by hand counts as editing the page
    assert client.post("/api/projects/m/pages/2/figures/nope.svg/move", json={"delta": 1}).status_code == 404
    assert client.post("/api/projects/m/pages/9/figures/p002-m1.svg/move", json={"delta": 1}).status_code == 404


def test_move_figure_refuses_while_translating(manual_project):
    proj = manual_project
    _translated(proj, 2, "第一段。\n\n最後一段。")
    proj.add_manual_figure(2, FRAME)
    proj.running = True
    with pytest.raises(ValueError, match="翻譯進行中"):
        proj.move_figure(2, "p002-m1.svg", -1)


# ---------------------------------------------------------------- reading a PDF in the background, progress and cancelling
def test_cancelling_the_reading_of_a_pdf_leaves_no_project(tmp_path, pdf_with_small_pictures):
    from pdftran.extract import Cancelled

    seen = []

    def stop_on_third_page(fraction: float) -> None:
        seen.append(fraction)
        if len(seen) >= 3:
            raise Cancelled()

    root = tmp_path / "projects"
    with pytest.raises(Cancelled):
        Project.create(root, "x", pdf_with_small_pictures.read_bytes(), "x", stop_on_third_page)
    assert len(seen) == 3 and seen == sorted(seen) and 0 <= seen[0] < seen[-1] < 1 and not (root / "x").exists()   # between pages, nothing left
    assert Project.create(root, "y", pdf_with_small_pictures.read_bytes(), "y").pages     # without a checkpoint it still works


def test_begin_shows_the_pdf_at_once_and_prepare_reports_progress(tmp_path, pdf_with_small_pictures):
    root = tmp_path / "projects"
    proj = Project.begin(root, "p", pdf_with_small_pictures.read_bytes(), "p")
    assert proj.pdf_path.exists() and len(proj.pages) >= 1 and proj.summary()["preparing"]["pct"] == 0
    assert all(pg["own"] == [] for pg in proj.pages) and list_projects(root) == []        # placeholders; not listed until finished
    proj.save()
    assert not (root / "p" / "state.json").exists()                                         # nothing is kept before it is finished
    seen = []
    proj.prepare(lambda f: seen.append(proj.summary()["preparing"]["pct"]))
    assert proj.summary()["preparing"] is None and (root / "p" / "state.json").exists() and list_projects(root) == ["p"]
    assert any(pg["own"] for pg in proj.pages) and seen == sorted(seen)
    stopped = Project.begin(root, "q", pdf_with_small_pictures.read_bytes(), "q")
    stopped.cancel_prepare()
    from pdftran.extract import Cancelled
    with pytest.raises(Cancelled):
        stopped.prepare()


def test_upload_api_opens_the_project_at_once_and_can_cancel(tmp_path, pdf_with_small_pictures, monkeypatch):
    import time

    client = TestClient(create_app(tmp_path / "data"))
    data = pdf_with_small_pictures.read_bytes()
    first = client.put("/api/projects?name=a.pdf", content=data).json()
    assert first["id"] == "a" and len(first["pages"]) >= 1                               # the summary comes back without waiting for the reading
    for _ in range(100):
        s = client.get("/api/projects/a").json()
        if not s["preparing"]:
            break
        time.sleep(0.05)
    assert not s["preparing"] and s["prepare_error"] is None
    assert [p["id"] for p in client.get("/api/projects").json()] == ["a"]
    # a project that is still being read cannot be translated, and cancelling removes it
    import pdftran.pipeline as pipeline

    def slow_reading(path, images_dir=None, stats=None, checkpoint=None):  # a big book: keeps reading until it is told to stop
        while True:
            checkpoint(0.3)
            time.sleep(0.02)

    monkeypatch.setattr(pipeline, "extract_pages", slow_reading)
    b = client.put("/api/projects?name=b.pdf", content=data, wait=False).json()
    assert client.get("/api/projects/b").json()["preparing"] is not None
    assert client.get("/api/projects/b/adoc").status_code == 200 and client.get("/api/projects/b/pdf").status_code == 200   # the page can open it
    assert client.post("/api/projects/b/translate").status_code == 409 and client.get("/api/projects/b/archive").status_code == 409
    assert client.post("/api/projects/b/prepare/cancel").json() == {"ok": True}
    for _ in range(100):
        if client.get("/api/projects/b").status_code == 404:
            break
        time.sleep(0.05)
    assert client.get("/api/projects/b").status_code == 404 and not (tmp_path / "data" / "projects" / "b").exists()
    assert client.put("/api/projects?name=c.pdf", content=b"not a pdf").status_code == 400


def test_reading_in_a_child_process_gives_the_same_pages_and_can_be_stopped(tmp_path, pdf_with_small_pictures):
    from pdftran.extract import Cancelled

    data = pdf_with_small_pictures.read_bytes()
    same = Project.create(tmp_path / "a", "p", data, "p")                     # in this process
    proj = Project.begin(tmp_path / "b", "p", data, "p")
    seen = []
    proj.prepare(lambda f: seen.append(f), isolated=True)                      # in a child process (the app does this)
    assert [pg["own"] for pg in proj.pages] == [pg["own"] for pg in same.pages]
    assert proj.state["skipped_images"] == same.state["skipped_images"] and proj.preparing is None
    assert (tmp_path / "b" / "p" / "state.json").exists()
    stopped = Project.begin(tmp_path / "c", "p", data, "p")
    stopped.cancel_prepare()
    with pytest.raises(Cancelled):
        stopped.prepare(isolated=True)
