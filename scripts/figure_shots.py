"""Make docs/images/figures.png and figure-text.png from a self-made sample (no third-party pages).

Needs a PDFTran server running with PDFTRAN_FAKE=1 and an empty PDFTRAN_DATA_DIR:
    $env:PDFTRAN_FAKE = "1"; $env:PDFTRAN_DATA_DIR = "<temp dir>"
    python -m pdftran.cli serve --no-browser --port 8767
    uv run --no-project --with playwright --with pymupdf python scripts/figure_shots.py docs/images
Also writes samples/figure-demo.pdf (the sample itself).
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import pymupdf
from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8767"
PDF = Path("samples/figure-demo.pdf")


def build_pdf(path: Path) -> None:
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=595)
    p.insert_text((50, 40), "Pipeline Handbook", fontsize=8)
    p.insert_text((50, 90), "Stream Processing Basics", fontsize=18)
    p.insert_textbox(
        pymupdf.Rect(50, 105, 370, 190),
        "A stream processor reads events one at a time instead of waiting for a complete batch. "
        "Each event passes through a small number of stages, and every stage does one job, so "
        "the stages can be developed, tested and scaled on their own. The stages of a typical "
        "pipeline are shown in Figure 1-1.",
        fontsize=10.5,
    )
    # the figure: four boxes joined by arrows, a side-channel below
    names = ["Source", "Parser", "Filter", "Sink"]
    x = 60
    for i, name in enumerate(names):
        r = pymupdf.Rect(x, 215, x + 60, 245)
        p.draw_rect(r, color=(0.2, 0.3, 0.7), fill=(0.88, 0.92, 1))
        p.insert_textbox(pymupdf.Rect(x, 224, x + 60, 245), name, fontsize=9, align=1)
        if i < 3:
            p.draw_line(pymupdf.Point(x + 60, 230), pymupdf.Point(x + 80, 230), color=(0, 0, 0), width=1.2)
            p.draw_line(pymupdf.Point(x + 74, 226), pymupdf.Point(x + 80, 230), color=(0, 0, 0), width=1.2)
            p.draw_line(pymupdf.Point(x + 74, 234), pymupdf.Point(x + 80, 230), color=(0, 0, 0), width=1.2)
        x += 80
    p.draw_line(pymupdf.Point(150, 245), pymupdf.Point(150, 275), color=(0.5, 0.5, 0.5), dashes="[3 2] 0")
    p.draw_rect(pymupdf.Rect(110, 275, 190, 297), color=(0.7, 0.3, 0.2), fill=(1, 0.93, 0.88))
    p.insert_textbox(pymupdf.Rect(110, 282, 190, 297), "Dead letters", fontsize=8.5, align=1)
    p.insert_textbox(pymupdf.Rect(50, 312, 370, 330), "Figure 1-1  A four-stage pipeline", fontsize=9)
    p.insert_textbox(
        pymupdf.Rect(50, 350, 370, 460),
        "Events that cannot be parsed are not dropped. They are sent to a separate queue, often "
        "called the dead letter queue, where an operator can inspect them later and replay them "
        "once the cause has been fixed. This keeps one malformed event from stopping the whole "
        "stream.",
        fontsize=10.5,
    )
    path.parent.mkdir(exist_ok=True)
    doc.save(path)


def call(method: str, url: str, data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(BASE + url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"{}")


build_pdf(PDF)
OUT.mkdir(parents=True, exist_ok=True)
pid = call("PUT", "/api/projects?name=figure-demo.pdf", PDF.read_bytes())["id"]
call("POST", f"/api/projects/{pid}/translate", json.dumps({"which": "all"}).encode(), {"Content-Type": "application/json"})
time.sleep(3)

with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1280, "height": 760}, locale=os.environ.get("SHOT_LOCALE", "zh-TW"))
    pg.goto(BASE)
    pg.wait_for_selector(".pdf-page canvas")
    pg.wait_for_selector(".tr-body .imageblock img")
    pg.click("#btn-images") if pg.get_attribute("#btn-images", "aria-pressed") == "true" else None
    time.sleep(1)
    pg.evaluate("document.getElementById('rows').scrollTop = 0")
    pg.screenshot(path=str(OUT / "figures.png"))
    # the figure text table sits under the figure: scroll the translation card to it
    pg.evaluate("document.querySelector('.tr-body .imageblock').scrollIntoView({block: 'start'})")
    time.sleep(0.5)
    pg.screenshot(path=str(OUT / "figure-text.png"))
    b.close()
print("done:", pid)
