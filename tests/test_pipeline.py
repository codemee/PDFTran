from pdftran import adoc, glossary
from pdftran.extract import Paragraph
from pdftran.pipeline import Project, plan_pages, page_source_text
from pdftran.translate import TranslationResult, build_user_message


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
    assert proj.summary()["pages"][1]["why"] == [{"k": "edit_term", "terms": ["Kubernetes"], "old": ["Kubernetes 叢集"]}]
    assert proj.state["glossary"][0]["locked"] is True
    fake = Fake()
    proj.run(fake, "stale")
    assert [r.page for r in fake.reqs] == [2]
    assert fake.reqs[0].glossary[0]["target"] == "K8s 叢集"
    # model-suggested term never overrides the locked one
    assert proj.state["glossary"][0]["target"] == "K8s 叢集"


def test_single_page_retranslate_marks_next_stale_only_when_the_last_paragraph_changed(sample_pdf, tmp_path):
    class Other(Fake):
        def __init__(self, text):
            super().__init__()
            self.text = text

        def __call__(self, req):
            res = super().__call__(req)
            res.page_translation = self.text
            return res

    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    proj.run(Fake(), [1])  # same last paragraph: the next page's context is as before
    assert [p["status"] for p in proj.pages] == ["done", "done", "done"]
    proj.run(Other("譯1\n\n全新的結尾"), [1])
    assert [p["status"] for p in proj.pages] == ["done", "stale", "done"]
    assert proj.summary()["pages"][1]["why"] == [{"k": "context", "page": 1}]


def test_new_terms_mark_the_pages_translated_without_them_stale(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())  # page 2 reports "Kubernetes"; only its own source contains it
    assert [p["status"] for p in proj.pages] == ["done", "done", "done"]

    class Reports(Fake):
        def __call__(self, req):
            res = super().__call__(req)
            res.new_terms = [{"source": "page boundary", "target": "分頁邊界"}]  # in page 2's source, reported on page 3
            return res

    proj.run(Reports(), [3])
    assert [p["status"] for p in proj.pages] == ["done", "stale", "done"]
    assert proj.summary()["pages"][1]["why"] == [{"k": "new_term", "page": 3, "terms": ["page boundary"]}]
    proj.run(Fake(), "stale")  # translated again: the reason goes away
    assert proj.summary()["pages"][1]["why"] == [] and proj.pages[1]["translated_at"] > 0


def test_retranslating_a_page_sends_the_next_page_too(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    first = Fake()
    proj.run(first)
    assert all(r.next_source is None for r in first.reqs)  # a first translation does not pay for the next page

    again = Fake()
    proj.run(again, [1, 2])
    assert again.reqs[0].next_source is None  # page 2 starts with page 1's unfinished paragraph: the carry settles that break
    req = again.reqs[1]
    assert req.next_source == page_source_text(proj.pages[2]) and req.next_translation == proj.pages[2]["translation"]
    assert "<next_source" in build_user_message(req) and "<next_translation>" in build_user_message(req)


def test_boundary_paragraphs_are_settled_on_both_sides(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    p1, p2, p3 = proj.pages
    assert p2["carry_in"] and not p3["carry_in"]
    p3["translation"] = "下頁第一段\n\n下頁第二段"
    p3["status"] = "done"
    p2["status"] = "done"
    p2["translation"] = "第二頁開頭\n\n第二頁最後半句"

    class Merge(Fake):
        def __call__(self, req):
            res = super().__call__(req)
            res.next_first_paragraph = ""
            return res

    proj.run(Merge(), [2])
    assert proj.pages[2]["translation"] == "下頁第二段"  # merged into page 2's last paragraph, removed from page 3
    assert proj.pages[2]["status"] == "done"  # nothing left to translate again


def test_previous_last_paragraph_is_removed_when_the_page_takes_it_over(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    assert not proj.pages[2]["carry_in"]
    proj.pages[1]["translation"] = "第二頁開頭\n\n----\ncode\n\nmore\n----\n\n第二頁最後半句"

    class Take(Fake):
        def __call__(self, req):
            res = super().__call__(req)
            res.previous_last_paragraph = ""
            return res

    proj.translate_page(3, Take())
    assert proj.pages[1]["translation"] == "第二頁開頭\n\n----\ncode\n\nmore\n----"  # a fenced block stays whole


def test_edge_edit_leaves_non_prose_blocks_alone():
    from pdftran.pipeline import edit_edge_paragraph

    text = "文字\n\nimage::images/a.png[圖片]"
    assert edit_edge_paragraph(text, True, "") == (text, False)
    assert edit_edge_paragraph("A\n\nB", True, "新的 B") == ("A\n\n新的 B", True)
    assert edit_edge_paragraph("A\n\nB", False, "") == ("B", True)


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


def test_new_term_does_not_mark_pages_that_already_use_its_target(sample_pdf, tmp_path):
    proj = Project.create(tmp_path / "o", "s", sample_pdf.read_bytes(), "s")
    proj.run(Fake())
    proj.pages[1]["translation"] += "\n\n這一頁已經寫成分頁邊界。"  # same wording as the term that arrives later

    class Reports(Fake):
        def __call__(self, req):
            res = super().__call__(req)
            res.new_terms = [{"source": "page boundary", "target": "分頁邊界"}]
            return res

    proj.run(Reports(), [3])
    assert [p["status"] for p in proj.pages] == ["done", "done", "done"]


def test_an_unescaped_bracket_in_a_formula_is_fixed_when_a_page_is_translated_edited_and_loaded(sample_pdf, tmp_path):
    bad, good = r"latexmath:[\mathbf{R}^{[0,1]}]", r"latexmath:[\mathbf{R}^{[0,1\]}]"

    class Forgetful:
        def __call__(self, req):
            return TranslationResult(page_translation=f"向量空間 {bad}", carry_translation=f"承接 {bad}" if req.carry_source else None)

    root = tmp_path / "out"
    proj = Project.create(root, "sample", sample_pdf.read_bytes(), "sample")
    proj.run(Forgetful())
    assert all(good in pg["translation"] and bad not in pg["translation"] for pg in proj.pages)       # a whole run
    assert good in next(pg["carry_translation"] for pg in proj.pages if pg.get("carry_translation"))
    proj.run(Forgetful(), [2])                                                                         # retranslating one page
    assert good in proj.pages[1]["translation"] and bad not in proj.pages[1]["translation"]
    proj.edit_page(1, f"手動 {bad}")                                                                   # a hand edit
    assert proj.pages[0]["translation"] == f"手動 {good}"
    proj.pages[2]["translation"] = f"舊的 {bad}"                                                       # a project saved before the fix
    proj.save()
    assert Project.load(root, "sample").pages[2]["translation"] == f"舊的 {good}"
