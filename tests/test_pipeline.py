from pdftran import adoc, glossary
from pdftran.extract import Paragraph
from pdftran.pipeline import Project, plan_pages, page_source_text
from pdftran.translate import TranslationResult


def paras(*texts):
    return [Paragraph(text=t) for t in texts]


def test_plan_moves_tail_to_next_page():
    pages = plan_pages([paras("Done.", "unfinished tail"), paras("rest of it.", "Next.")])
    assert [p["text"] for p in pages[0]["own"]] == ["Done."]
    assert pages[1]["carry_in"] == "unfinished tail" and pages[1]["carry_origin"] == 1
    assert pages[0]["carry_in"] is None


def test_plan_last_page_keeps_tail_and_chain():
    pages = plan_pages([paras("a b"), paras("c d"), paras("end of it.")])
    # page 2 is entirely continuation: chain passes through untranslated
    assert pages[1]["carry_in"] is None and pages[1]["own"] == []
    assert pages[2]["carry_in"] == "a b c d" and pages[2]["carry_origin"] == 1


class Fake:
    def __init__(self):
        self.reqs = []

    def __call__(self, req):
        self.reqs.append(req)
        return TranslationResult(
            page_translation=f"譯{req.page}",
            carry_translation=f"承接{req.page}" if req.carry_source else None,
            new_terms=[{"source": "Kubernetes", "target": "Kubernetes 叢集"}] if req.page == 2 else [],
        )


def test_run_context_carry_glossary_and_resume(sample_pdf, tmp_path):
    root = tmp_path / "out"
    proj = Project.create(root, "sample", sample_pdf.read_bytes(), "sample")
    fake = Fake()
    proj.run(fake)
    r1, r2, r3 = fake.reqs
    assert r1.previous_translation is None
    assert r2.previous_translation == "譯1" and "Chapter One" in r2.previous_source
    assert r2.carry_source and "keeps going" in r2.carry_source
    assert "page boundary" in r2.page_source
    assert r3.glossary == []  # term not in page 3 source -> filtered out

    text = (root / "sample" / "sample.adoc").read_text(encoding="utf-8")
    blocks = adoc.split_pages(text)
    assert set(blocks) == {1, 2, 3}
    assert "// @span 1-2" in blocks[1] and "承接2" in blocks[1]
    assert "承接2" not in blocks[2]

    # resume: nothing left to do
    again = Project.load(root, "sample")
    fake2 = Fake()
    again.run(fake2)
    assert fake2.reqs == []


def test_glossary_edit_marks_only_affected_pages_stale(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    gl = proj.state["glossary"]
    assert [t["source"] for t in gl] == ["Kubernetes"]
    stale = proj.update_glossary([{**gl[0], "target": "K8s 叢集"}])
    assert stale == [2]
    assert proj.state["glossary"][0]["locked"] is True
    fake = Fake()
    proj.run(fake, "stale")
    assert [r.page for r in fake.reqs] == [2]
    assert fake.reqs[0].glossary[0]["target"] == "K8s 叢集"
    # model-suggested term never overrides the locked one
    assert proj.state["glossary"][0]["target"] == "K8s 叢集"


def test_single_page_retranslate_marks_next_stale(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    proj.run(Fake(), [1])
    assert [p["status"] for p in proj.pages] == ["done", "stale", "done"]


def test_glossary_merge_unit():
    g = []
    glossary.merge_terms(g, [{"source": "API", "target": "API"}, {"source": "api", "target": "x"}], 1)
    assert len(g) == 1


def test_a_page_announces_that_it_is_running_before_the_model_answers(sample_pdf, tmp_path):
    """The page animation needs to know which page is being translated *while* the model works,
    so the version (what the SSE stream watches) must change when a page starts, not only when it ends."""
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    seen = []

    def watcher(req):
        seen.append((req.page, proj.version, proj.summary()["pages"][req.page - 1]["status"]))
        return TranslationResult(page_translation="譯")

    before = proj.version
    proj.translate_page(1, watcher)
    page, version_during, status_during = seen[0]
    assert status_during == "running" and version_during > before
