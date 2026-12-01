from pdftran.extract import Paragraph, extract_pages
from pdftran.carry import is_incomplete


def P(t, heading=False):
    return Paragraph(text=t, heading=heading)


def test_extract_strips_header_footer_and_detects_heading(sample_pdf):
    pages = extract_pages(sample_pdf)
    assert len(pages) == 3
    texts = [p.text for pg in pages for p in pg]
    assert not any("Running Header" in t for t in texts)
    assert not any(t.strip() in {"1", "2", "3"} for t in texts)
    assert pages[0][0].text == "Chapter One" and pages[0][0].heading
    assert not pages[0][1].heading


def test_carry_heuristics():
    assert is_incomplete(P("keeps going across the"), None)
    assert is_incomplete(P("hyphen-"), None)
    assert not is_incomplete(P("A complete sentence."), P("Next starts upper."))
    assert not is_incomplete(P("He said “done.”"), None)
    assert not is_incomplete(P("Chapter Two", heading=True), None)
    assert is_incomplete(P("Looks finished."), P("but continues lowercase"))
    assert not is_incomplete(P("。".join(["完整的句子"]) + "。"), None)
