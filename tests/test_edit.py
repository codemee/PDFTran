from pdftran import adoc
from tests.test_pipeline import Fake
from pdftran.pipeline import Project


def test_parse_block_roundtrip_and_markers():
    text = "第一段\n\n// @span 2-3\n\n跨頁段落\n\n// @page 9\n\n// @span 5-6\n\n別人的"
    head, carried = adoc.parse_block(2, text)
    assert carried == {3: "跨頁段落"}
    assert "@page" not in head and "別人的" in head  # foreign span text is kept, markers dropped
    assert adoc.parse_block(2, "只有譯文") == ("只有譯文", {})


def test_edit_page_updates_translation_carry_and_flags(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    block = proj.page_text(1)
    assert "// @span 1-2" in block and "承接2" in block
    proj.edit_page(1, block.replace("譯1", "改過的譯文").replace("承接2", "改過的承接"))
    assert proj.pages[0]["translation"] == "改過的譯文" and proj.pages[1]["carry_translation"] == "改過的承接"
    s = {p["n"]: p["edited"] for p in proj.summary()["pages"]}
    assert s == {1: True, 2: True, 3: False}
    text = (proj.dir / "s.adoc").read_text(encoding="utf-8")
    assert "改過的譯文" in text and "改過的承接" in text

    # deleting the span marker drops the carried paragraph from page 2's slot
    proj.edit_page(1, "只留這段")
    assert proj.pages[1]["carry_translation"] is None and "// @span" not in proj.page_text(1)

    # machine re-translation clears the edited flags
    proj.run(Fake(), [1])
    assert not proj.summary()["pages"][0]["edited"]


def test_edit_pending_page_marks_done(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.edit_page(2, "手寫譯文")
    assert proj.pages[1]["status"] == "done"


def test_edit_api(sample_pdf, tmp_path):
    import time
    from fastapi.testclient import TestClient
    from pdftran.server import create_app

    c = TestClient(create_app(tmp_path / "d", translator_factory=Fake))
    pid = c.put("/api/projects?name=s.pdf", content=sample_pdf.read_bytes()).json()["id"]
    assert c.get(f"/api/projects/{pid}/pages/1").json()["text"] == ""
    assert c.put(f"/api/projects/{pid}/pages/1", json={"text": "手動\n\n內容"}).json()["text"] == "手動\n\n內容"
    assert "手動" in c.get(f"/api/projects/{pid}/adoc").text
    assert c.get(f"/api/projects/{pid}/pages/99").status_code == 404
    assert c.get(f"/api/projects/{pid}").json()["pages"][0]["edited"] is True
