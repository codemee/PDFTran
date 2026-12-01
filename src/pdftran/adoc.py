"""Assemble the AsciiDoc output and parse page markers.

Marker spec (AsciiDoc comment lines, invisible in any renderer):

    // @page 5        starts the translation of source page 5
    // @span 5-6      a paragraph that starts on page 5 and ends on page 6
                      (placed inside page 5's block; does NOT start a new section)
"""

from __future__ import annotations

import re

PAGE_RE = re.compile(r"^// @page (\d+)\s*$", re.M)
SPAN_RE = re.compile(r"^// @span (\d+)-(\d+)\s*$", re.M)


_TITLE_LINE = re.compile(r"^=([ \t]+\S.*)$")
_FENCES = ("----", "....", "++++", "////")


def fix_title_levels(text: str) -> str:
    """Turn a heading written with a single `=` into a level-1 section (`==`).

    A single `=` is the title of the whole document (the first line of the assembled file); the model sometimes uses it
    for a chapter title, and the viewer then hides it. Lines inside code / passthrough / comment blocks are left alone."""
    out, fence = [], None
    for line in text.split("\n"):
        stripped = line.strip()
        if fence:
            if stripped == fence:
                fence = None
        elif len(stripped) >= 4 and stripped == stripped[0] * len(stripped) and stripped[0] * 4 in _FENCES:
            fence = stripped
        else:
            m = _TITLE_LINE.match(line)
            if m:
                line = "==" + m.group(1)
        out.append(line)
    return "\n".join(out)


def page_block(state: dict, n: int) -> str:
    """The editable AsciiDoc of page n: its translation plus paragraphs carried over from n to later pages."""
    pages = state["pages"]
    page = pages[n - 1]
    parts = [fix_title_levels((page.get("translation") or "").strip())]
    for q in pages:
        if q.get("carry_origin") == n and q.get("carry_translation"):
            parts.append(f"// @span {n}-{q['n']}\n\n{fix_title_levels(q['carry_translation'].strip())}")
    return "\n\n".join(p for p in parts if p)


def assemble(state: dict) -> str:
    title = state.get("source_name") or "Translation"
    out = [f"= {title}", ":lang: zh-Hant", ""]
    for p in state["pages"]:
        out.append(f"// @page {p['n']}")
        out.append("")
        block = page_block(state, p["n"])
        if block:
            out.append(block)
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def parse_block(n: int, text: str) -> tuple[str, dict[int, str]]:
    """Inverse of page_block: returns (page translation, {later page: carried paragraph translation}).

    A stray `// @page N` line is dropped (it would split the page); `// @span` markers whose start
    isn't page n are ignored, so their text stays part of the page translation.
    """
    text = PAGE_RE.sub("", text)
    pieces = SPAN_RE.split(text)  # [head, a, b, body, a, b, body, ...]
    head = pieces[0]
    carried: dict[int, str] = {}
    for i in range(1, len(pieces), 3):
        a, b, body = int(pieces[i]), int(pieces[i + 1]), pieces[i + 2]
        if a == n and b > n:
            carried[b] = body.strip()
        else:
            head += "\n\n" + body
    return head.strip(), carried


def split_pages(adoc: str) -> dict[int, str]:
    """Return {page number: AsciiDoc text of that page's block}."""
    matches = list(PAGE_RE.finditer(adoc))
    result: dict[int, str] = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(adoc)
        result[int(m.group(1))] = adoc[m.end():end].strip()
    return result
