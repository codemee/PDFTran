"""Decide whether the last paragraph of a page is unfinished (continues on next page)."""

from __future__ import annotations

import statistics

from .extract import Paragraph, caption_number

_TERMINALS = set(".?!:;。？！：；…")
_CLOSERS = "\"'”’)）」』]】"


FOOTNOTE_SIZE = 0.9  # a block set in less than this share of the body size is a footnote / note, not running text


def body_size(pages: list[list[Paragraph]]) -> float:
    """The body font size of a document: the median over the text, weighted by length."""
    sizes: list[float] = []
    for paras in pages:
        for p in paras:
            if p.size > 0 and not p.image:
                sizes.extend([round(p.size, 1)] * min(len(p.text), 400))
    return statistics.median(sizes) if sizes else 0.0


def is_float(p: Paragraph, body: float) -> bool:
    """A block that sits at the foot of a page without being part of the running text: a figure, its caption, a footnote."""
    if p.image or caption_number(p.text) is not None:
        return True
    return bool(body) and 0 < p.size <= body * FOOTNOTE_SIZE and not p.heading


def first_text(paras: list[Paragraph], body: float) -> Paragraph | None:
    """The first block of running text of a page (leading figures, captions, small running heads are skipped)."""
    return next((p for p in paras if not is_float(p, body) and not p.heading), None)


def find_tail(paras: list[Paragraph], next_first: Paragraph | None, body: float = 0.0) -> int | None:
    """Index of the paragraph that continues on the next page, or None.

    It is the last paragraph of running text: figures, captions and footnotes below it do not count, because a
    figure or a footnote can sit between the unfinished sentence and the bottom of the page."""
    i = len(paras) - 1
    while i >= 0 and is_float(paras[i], body):
        i -= 1
    if i < 0:
        return None
    return i if is_incomplete(paras[i], next_first) else None


def is_incomplete(last: Paragraph, next_first: Paragraph | None) -> bool:
    """Heuristic: True if `last` obviously does not end on this page.

    A false positive is cheap (a complete paragraph just gets translated with
    the next page), so we lean towards "incomplete".
    """
    text = last.text.rstrip()
    if not text or last.heading or last.image:  # a picture is always complete
        return False
    if text.endswith("-") or text.endswith("—") or text.endswith(","):
        return True
    stripped = text.rstrip(_CLOSERS)
    ends_terminal = bool(stripped) and stripped[-1] in _TERMINALS
    if next_first is not None and not next_first.heading and not next_first.image:
        nxt = next_first.text.lstrip()
        if nxt and nxt[0].islower():
            return True
    return not ends_terminal
