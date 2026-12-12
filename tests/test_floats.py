from pdftran import adoc
from pdftran.carry import body_size, find_tail, is_float
from pdftran.extract import Paragraph
from pdftran.pipeline import Project, plan_pages
from pdftran.translate import TranslationResult


def P(text, size=10.0, **kw):
    return Paragraph(text=text, size=size, **kw)


IMG = P("[IMG:p001-1.png]", 0.0, image="p001-1.png")
CAPTION = P("Figure 1-1\u2002 A biological neuron")
UNFINISHED = P("A biological neuron consists of one cell body and outputs stimulus on its")
FINISHED = P("A complete paragraph that ends here.")
FOOTNOTE = P("1. Hereafter, we do not discuss biological neurons.", 8.0)


def test_unfinished_paragraph_before_a_figure_is_still_the_tail():
    assert find_tail([FINISHED, UNFINISHED, IMG, CAPTION], P("axon, which continues"), 10.0) == 1
    assert find_tail([UNFINISHED, FOOTNOTE], P("axon, which continues"), 10.0) == 0           # a footnote below it
    assert find_tail([UNFINISHED, IMG, CAPTION, FOOTNOTE], None, 10.0) == 0                   # all of them
    assert find_tail([UNFINISHED], None, 10.0) == 0                                           # nothing below it (as before)


def test_no_tail_when_the_text_before_the_figure_is_finished():
    assert find_tail([FINISHED, IMG, CAPTION], P("Another start."), 10.0) is None
    assert find_tail([IMG, CAPTION], P("lowercase"), 10.0) is None                            # only floats on the page
    assert find_tail([], None, 10.0) is None


def test_floats_and_body_size():
    assert is_float(IMG, 10.0) and is_float(CAPTION, 10.0) and is_float(FOOTNOTE, 10.0)
    assert not is_float(FINISHED, 10.0) and not is_float(P("A heading", 8.0, heading=True), 10.0)
    assert body_size([[FINISHED, FINISHED, FOOTNOTE], [IMG]]) == 10.0


def test_plan_pages_carries_a_paragraph_that_a_figure_separates_from_the_page_end():
    heading = P("Chapter 1", 35.0, heading=True)
    pages = plan_pages([[heading, UNFINISHED, IMG, CAPTION], [P("axon, which is transmitted to other neurons."), FINISHED]])
    assert [o["text"] for o in pages[0]["own"]] == ["Chapter 1", "[IMG:p001-1.png]", CAPTION.text]   # the figure stays on page 1
    assert pages[1]["carry_in"] == UNFINISHED.text and pages[1]["carry_origin"] == 1


# ---------------------------------------------------------------- a chapter title written with a single "="
def test_a_single_equals_title_becomes_a_section():
    text = "= 第 1 章 感知器\n\n內文\n\n== 小節\n\n----\n= not a heading\n----\n\n==== 範例\n\n= 另一個標題"
    out = adoc.fix_title_levels(text)
    assert out.split("\n")[0] == "== 第 1 章 感知器" and out.endswith("== 另一個標題")
    assert "\n= not a heading\n" in out and "\n==== 範例\n" in out and "\n== 小節\n" in out     # code and deeper levels untouched
    assert adoc.fix_title_levels("沒有標題") == "沒有標題" and adoc.fix_title_levels("a = b") == "a = b"


def test_titles_are_fixed_when_translated_loaded_and_assembled(sample_pdf, tmp_path):
    def translator(req):
        return TranslationResult(page_translation="= 第一章\n\n內容", carry_translation="= 承接\n\n文字" if req.carry_source else None, new_terms=[])

    proj = Project.create(tmp_path / "p", "doc", sample_pdf.read_bytes(), "doc")
    proj.run(translator)
    assert proj.pages[0]["translation"].startswith("== 第一章")
    assert "\n== 第一章" in (proj.dir / "doc.adoc").read_text(encoding="utf-8")
    # a project saved by an earlier version still has "= …": loading repairs it, and the .adoc file too
    proj.pages[0]["translation"] = "= 舊的章名\n\n內容"
    proj.save()
    (proj.dir / "doc.adoc").write_text("= doc\n\n// @page 1\n\n= 舊的章名\n", encoding="utf-8")
    again = Project.load(tmp_path / "p", "doc")
    assert again.pages[0]["translation"].startswith("== 舊的章名")
    assert "== 舊的章名" in (again.dir / "doc.adoc").read_text(encoding="utf-8")


# ---------------------------------------------------------------- old plans are replaced when everything is translated again
def test_translating_everything_again_replans_an_old_project(tmp_path):
    import pymupdf

    doc = pymupdf.open()
    p1 = doc.new_page(width=420, height=595)
    p1.insert_textbox(pymupdf.Rect(50, 60, 370, 120), "A biological neuron consists of one cell body and outputs stimulus on its", fontsize=11)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), False)
    pix.set_rect(pix.irect, (30, 120, 200))
    p1.insert_image(pymupdf.Rect(60, 200, 360, 400), stream=pix.tobytes("png"))
    p1.insert_textbox(pymupdf.Rect(50, 410, 370, 450), "Figure 1-1 A biological neuron.", fontsize=10)
    p2 = doc.new_page(width=420, height=595)
    p2.insert_textbox(pymupdf.Rect(50, 60, 370, 120), "axon, which is transmitted to other neurons. It ends here.", fontsize=11)
    pdf = tmp_path / "bio.pdf"
    doc.save(pdf)

    proj = Project.create(tmp_path / "p", "bio", pdf.read_bytes(), "bio")
    assert proj.state["plan_version"] == 2 and proj.pages[1]["carry_in"].startswith("A biological neuron")
    # the plan an older version made: the paragraph stays on page 1, nothing is carried
    tail = proj.pages[1]["carry_in"]
    proj.pages[0]["own"].insert(0, {"text": tail, "size": 11.0, "bold": False, "heading": False, "y0": 60.0, "y1": 90.0, "image": "", "caption": "", "labels": []})
    proj.pages[1]["carry_in"] = proj.pages[1]["carry_origin"] = None
    proj.state["plan_version"] = 1
    proj.save()

    seen = []

    def translator(req):
        seen.append(req.carry_source)
        return TranslationResult(page_translation="譯", carry_translation="承接的譯文" if req.carry_source else None, new_terms=[])

    proj.run(translator, "pending")                       # only what is missing: the plan is left alone
    assert proj.pages[1]["carry_in"] is None and proj.state["plan_version"] == 1
    proj.run(translator, "all")                           # everything again: re-planned first
    assert proj.state["plan_version"] == 2 and proj.pages[1]["carry_in"] == tail and proj.pages[1]["carry_origin"] == 1
    assert seen[-1] == tail and proj.pages[1]["carry_translation"] == "承接的譯文"
    assert "// @span 1-2" in (proj.dir / "bio.adoc").read_text(encoding="utf-8")


def test_brackets_inside_inline_formulas_are_escaped():
    fix = adoc.fix_math_brackets
    assert fix(r"則 latexmath:[\mathbf{R}^{[0,1]}] 是") == r"則 latexmath:[\mathbf{R}^{[0,1\]}] 是"     # the case that showed up red
    assert fix(r"latexmath:[A[i]]") == r"latexmath:[A[i\]]"
    assert fix(r"latexmath:[\left[ x \right]]") == r"latexmath:[\left[ x \right\]]"
    assert fix(r"latexmath:[\left(0, 1\right]]") == r"latexmath:[\left(0, 1\right\]]"
    for fine in (r"latexmath:[[0, 1\]]", r"latexmath:[x^2 + y^2]", r"stem:[\mathbf{R}^{[0,1\]}]", "沒有公式 [a] 與 [b]", r"latexmath:[(0, 1)] 與 latexmath:[a]"):
        assert fix(fine) == fine                                                                       # nothing to do: unchanged
    assert fix(fix(r"latexmath:[\mathbf{R}^{[0,1]}]")) == r"latexmath:[\mathbf{R}^{[0,1\]}]"          # idempotent
    assert fix(r"a latexmath:[x[1]] b latexmath:[\mathbf{R}^{[0,1]}] c") == r"a latexmath:[x[1\]] b latexmath:[\mathbf{R}^{[0,1\]}] c"
    assert fix("latexmath:[\\mathbf{R}^{[0,1") == "latexmath:[\\mathbf{R}^{[0,1"                       # no end: left alone
    code = "----\nlatexmath:[\\mathbf{R}^{[0,1]}]\n----"
    assert fix(code) == code                                                                           # code blocks stay untouched

def test_emphasis_touching_chinese_text_uses_the_doubled_mark():
    from pdftran import adoc

    assert adoc.tidy("* _硬體：_邏輯閘") == "* __硬體：__邏輯閘"
    assert adoc.tidy("這是 *粗體*文字 和 `程式`碼") == "這是 **粗體**文字 和 ``程式``碼"
    for same in ("plain _it_ here", "中文 _it_ 中文", "snake_case_name 中文", "latexmath:[a_b_c]中文 _x_", "----\n_硬體：_邏輯\n----"):
        assert adoc.tidy(same) == same
