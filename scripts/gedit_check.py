"""Browser-side checks for static/gedit.js (needs Playwright). Not part of `pytest`.

Usage: uv run --with playwright python scripts/gedit_check.py <base_url_of_a_server_with_real_projects>
Only reads (GET); never saves anything.
"""
import json
import sys
import urllib.request
from collections import Counter

from playwright.sync_api import sync_playwright

base = sys.argv[1].rstrip("/")
get = lambda path: json.load(urllib.request.urlopen(base + path))

pages = []
for proj in get("/api/projects"):
    for n in range(1, proj["pages"] + 1):
        pages.append((proj["id"], n, get(f"/api/projects/{proj['id']}/pages/{n}")["text"]))
print(f"{len(pages)} pages from real projects")

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page()
    pg.goto(base + "/")
    pg.evaluate("window.__g = import('/gedit.js')")
    res = pg.evaluate(
        """async (pages) => {
          const g = await window.__g;
          const strip = (s) => s.split("\\n").filter((l) => l.trim()).join("\\n");
          const bad = [], types = {};
          for (const [id, n, text] of pages) {
            const blocks = g.parseBlocks(text);
            for (const b of blocks) types[b.type] = (types[b.type] || 0) + 1;
            if (strip(g.serializeBlocks(blocks)) !== strip(text)) bad.push(id + "#" + n);
          }
          return { bad, types };
        }""",
        pages,
    )
    print("lossless round-trip failures:", res["bad"], "| block types:", res["types"])

    cases = pg.evaluate(
        """async () => {
          const g = await window.__g, out = {};
          const rt = (s) => g.htmlToInline(g.inlineToHtml(s));
          out.plain = rt("一般文字 abc");
          out.bold = rt("這是 *粗體* 字");
          out.cjkBold = rt("這是**粗體**字");
          out.code = rt("輸入 `cat` 和 `ls` 指令");
          out.cjkCode = rt("使用``cat``指令");
          out.link = rt("see https://example.com[the site] now");
          out.nested = rt("*粗 _斜_ 體*");
          out.star = rt("a * b * c");
          // editing a DOM-produced mark next to CJK must use the unconstrained form
          out.cjkFromDom = g.htmlToInline("使用<b>粗體</b>字");
          out.spaceFromDom = g.htmlToInline("use <b>bold </b>text");
          out.emptyMark = g.htmlToInline("a<b></b>b");
          return out;
        }"""
    )
    exp = {
        "plain": "一般文字 abc",
        "bold": "這是 *粗體* 字",
        "cjkBold": "這是**粗體**字",
        "code": "輸入 `cat` 和 `ls` 指令",
        "cjkCode": "使用``cat``指令",
        "link": "see https://example.com[the site] now",
        "nested": "*粗 _斜_ 體*",
        "star": "a * b * c",
        "cjkFromDom": "使用**粗體**字",
        "spaceFromDom": "use *bold* text",
        "emptyMark": "ab",
    }
    fails = {k: (cases[k], v) for k, v in exp.items() if cases[k] != v}
    print("inline conversion failures:", fails or "none")
    b.close()
    sys.exit(1 if res["bad"] or fails else 0)
