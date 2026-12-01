import io

import pymupdf
from fastapi.testclient import TestClient

from pdftran.extract import PAGE_IMAGE_EDGE, render_page_image
from pdftran.pipeline import Project
from pdftran.server import create_app
from pdftran.translate import IMAGE_RULE, SYSTEM_PROMPT, ClaudeTranslator, TranslationRequest, TranslationResult, user_content
from tests.test_pipeline import Fake


def test_render_page_image_is_a_bounded_jpeg(sample_pdf):
    jpg = render_page_image(sample_pdf, 1)
    assert jpg[:2] == b"\xff\xd8"                                   # JPEG
    pix = pymupdf.Pixmap(jpg)
    assert max(pix.width, pix.height) == PAGE_IMAGE_EDGE            # long edge = the configured size
    small = pymupdf.Pixmap(render_page_image(sample_pdf, 2, max_edge=300))
    assert max(small.width, small.height) == 300
    assert len(jpg) < 1_000_000                                     # a page picture stays small


class Capture:
    """Records what the model would receive."""

    def __init__(self):
        self.reqs = []

    def __call__(self, req):
        self.reqs.append(req)
        return TranslationResult(page_translation="譯")


def test_pipeline_sends_page_images_only_when_asked(sample_pdf, tmp_path):
    off = Project.create(tmp_path / "a", "s", sample_pdf.read_bytes(), "s")
    cap = Capture()
    off.run(cap)
    assert [r.page_image for r in cap.reqs] == [None, None, None]   # the default: text only

    on = Project.create(tmp_path / "b", "s", sample_pdf.read_bytes(), "s")
    cap = Capture()
    on.run(cap, page_images=True)
    assert all(r.page_image and r.page_image[:2] == b"\xff\xd8" for r in cap.reqs)
    assert len({r.page_image for r in cap.reqs}) == 3               # each page gets its own picture


def test_a_page_that_cannot_be_rendered_is_still_translated_from_text(sample_pdf, tmp_path, monkeypatch):
    import pdftran.pipeline as pipeline

    monkeypatch.setattr(pipeline, "render_page_image", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    cap = Capture()
    proj.run(cap, page_images=True)
    assert [p["status"] for p in proj.pages] == ["done"] * 3 and cap.reqs[0].page_image is None


class FakeClient:
    def __init__(self):
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        from types import SimpleNamespace as NS

        return NS(content=[NS(type="tool_use", name="submit_translation",
                              input={"page_translation": "譯", "carry_translation": None, "new_terms": []})], stop_reason="tool_use")


def test_claude_message_has_the_image_first_and_the_rule_only_with_an_image():
    c = FakeClient()
    t = ClaudeTranslator(client=c)
    t(TranslationRequest(page=3, page_source="x"))
    plain = c.calls[-1]
    assert plain["messages"][0]["content"].__class__ is str and plain["system"] == SYSTEM_PROMPT   # text-only: unchanged

    t(TranslationRequest(page=3, page_source="x", page_image=b"\xff\xd8abc"))
    withimg = c.calls[-1]
    blocks = withimg["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg"
    assert blocks[1]["type"] == "text" and "第 3 頁" in blocks[1]["text"] and "<page_source" in blocks[1]["text"]
    assert withimg["system"] == SYSTEM_PROMPT + IMAGE_RULE and "以 <page_source> 的文字為準" in IMAGE_RULE


def test_user_content_is_plain_text_without_an_image():
    assert isinstance(user_content(TranslationRequest(page=1, page_source="x")), str)


def test_option_is_off_by_default_persisted_and_used_by_the_translate_endpoint(sample_pdf, tmp_path, monkeypatch):
    import time

    seen = []

    def factory():
        def tr(req):
            seen.append(req.page_image is not None)
            return TranslationResult(page_translation="譯")

        return tr

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = TestClient(create_app(tmp_path / "d", translator_factory=factory))
    assert c.get("/api/settings").json()["page_images"] is False
    pid = c.put("/api/projects?name=s.pdf", content=sample_pdf.read_bytes()).json()["id"]

    def run_and_wait(pages):
        c.post(f"/api/projects/{pid}/translate", json={"pages": pages})
        for _ in range(60):
            if not c.get(f"/api/projects/{pid}").json()["running"]:
                return
            time.sleep(0.1)

    run_and_wait("all")
    assert seen == [False, False, False]                              # off: text only
    assert c.put("/api/settings", json={"page_images": "yes"}).json()["page_images"] is False   # only a real true counts
    assert c.put("/api/settings", json={"page_images": True}).json()["page_images"] is True
    seen.clear()
    run_and_wait("all")
    assert seen == [True, True, True]                                 # on: every page carries its picture
    assert TestClient(create_app(tmp_path / "d")).get("/api/settings").json()["page_images"] is True  # survives a restart
