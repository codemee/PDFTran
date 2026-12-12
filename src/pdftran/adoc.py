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


_MACRO = re.compile(r"\b(?:latexmath|stem):\[")
_RIGHT_DELIMS = ("\\right", "\\bigr", "\\Bigr", "\\biggr", "\\Biggr")


def _escape_math_line(line: str) -> str:
    """Escape the `]` inside the formulas of one line (see `fix_math_brackets`)."""
    out, pos = [], 0
    while True:
        m = _MACRO.search(line, pos)
        if not m:
            out.append(line[pos:])
            return "".join(out)
        out.append(line[pos:m.end()])
        i, depth, braces, buf, closed = m.end(), 0, 0, [], False
        while i < len(line):
            c = line[i]
            if c == "\\" and i + 1 < len(line):  # an escaped character: `\]` closes an inner `[` just like `]` does
                if line[i + 1] == "]":
                    depth = max(depth - 1, 0)
                buf.append(line[i:i + 2])
                i += 2
                continue
            if c == "[":
                depth += 1
            elif c == "{":
                braces += 1
            elif c == "}":
                braces -= 1
            elif c == "]":
                head = "".join(buf).rstrip()
                if depth > 0 or braces > 0 or head.endswith(_RIGHT_DELIMS):  # closes an inner `[`, sits inside braces or after \right: not the macro's end
                    depth = max(depth - 1, 0)
                    buf.append("\\]")
                    i += 1
                    continue
                closed = True
                i += 1
                break
            buf.append(c)
            i += 1
        if not closed:  # no end found: leave the rest of the line as it is
            out.append(line[m.end():])
            return "".join(out)
        out.append("".join(buf) + "]")
        pos = i


def fix_math_brackets(text: str) -> str:
    """Write the `]` inside an inline formula as `\\]`.

    AsciiDoc ends `latexmath:[ … ]` at the first `]` without a backslash, so `latexmath:[\\mathbf{R}^{[0,1]}]` is cut after
    `[0,1`, the formula is unbalanced and shows as red source. The model is told to escape such brackets and sometimes
    does not. A `]` that closes an inner `[`, sits inside braces or follows `\\right` is escaped; the first other `]` is
    the end of the formula. Already escaped text stays as it is. Lines inside code / passthrough / comment blocks are left alone."""
    out, fence = [], None
    for line in text.split("\n"):
        stripped = line.strip()
        if fence:
            if stripped == fence:
                fence = None
        elif len(stripped) >= 4 and stripped == stripped[0] * len(stripped) and stripped[0] * 4 in _FENCES:
            fence = stripped
        elif "[" in line and ("latexmath:[" in line or "stem:[" in line):
            line = _escape_math_line(line)
        out.append(line)
    return "\n".join(out)


_CJK = "\u2e80-\u9fff\u3000-\u303f\uff00-\uffef"
# constrained emphasis: _x_, *x*, `x` (not touching a letter, digit or the mark itself on the outside)
_EMPH = {m: re.compile(rf"(?<![A-Za-z0-9{re.escape(m)}\\])({re.escape(m)})([^\s{re.escape(m)}](?:[^{re.escape(m)}\n]*?[^\s{re.escape(m)}])?)({re.escape(m)})(?![A-Za-z0-9{re.escape(m)}])") for m in "_*`"}
_CJK_RE = re.compile(f"[{_CJK}]")
_SKIP_LINE = re.compile(r"latexmath:|stem:\[|pass:|\+\+\+|^\s*(?://|image::?|include::)")


def _unconstrain(seg: str) -> str:
    for mark, rx in _EMPH.items():
        def fix(m: re.Match, mark=mark) -> str:
            before = seg[m.start() - 1] if m.start() else ""
            after = seg[m.end()] if m.end() < len(seg) else ""
            if (before and _CJK_RE.match(before)) or (after and _CJK_RE.match(after)):
                return f"{mark * 2}{m.group(2)}{mark * 2}"
            return m.group(0)
        if mark in seg:
            seg = rx.sub(fix, seg)
    return seg


def fix_cjk_emphasis(text: str) -> str:
    """Write `_x_`, `*x*` and `` `x` `` next to Chinese text as `__x__`, `**x**` and ``` ``x`` ```.

    AsciiDoc's single-mark emphasis (constrained) ends only before a space or punctuation, but a Chinese character counts as a
    letter: `_硬體：_邏輯閘` stays as literal underscores. The doubled mark (unconstrained) works anywhere. Only spans that
    touch a Chinese character are changed; code / passthrough / comment blocks, formulas and the text inside `code` are left alone."""
    out, fence = [], None
    for line in text.split("\n"):
        stripped = line.strip()
        if fence:
            if stripped == fence:
                fence = None
        elif len(stripped) >= 4 and stripped == stripped[0] * len(stripped) and stripped[0] * 4 in _FENCES:
            fence = stripped
        elif not _SKIP_LINE.search(line) and _CJK_RE.search(line) and ("_" in line or "*" in line or "`" in line):
            parts = re.split(r"(``?[^`\n]*``?)", line)  # odd parts are code spans: keep their text, still fix the mark pair outside
            for i in range(1, len(parts), 2):  # a `code` span touching a Chinese character needs the doubled mark too
                p = parts[i]
                if len(p) > 2 and p[1] != "`" and ((parts[i - 1][-1:] and _CJK_RE.match(parts[i - 1][-1])) or (parts[i + 1][:1] and _CJK_RE.match(parts[i + 1][0]))):
                    parts[i] = "`" + p + "`"
            line = "".join(p if i % 2 else _unconstrain(p) for i, p in enumerate(parts))
        out.append(line)
    return "\n".join(out)


def tidy(text: str) -> str:
    """What a translation goes through before it is kept: title levels, formula brackets, emphasis next to Chinese."""
    return fix_cjk_emphasis(fix_math_brackets(fix_title_levels(text)))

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
