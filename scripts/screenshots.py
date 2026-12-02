"""Take README screenshots of the running UI (seeded demo project). Usage: screenshots.py <out_dir> [base_url]"""
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
base = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8766/"
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1280, "height": 760}, locale=os.environ.get("SHOT_LOCALE", "zh-TW"))
    logs = []
    pg.on("pageerror", lambda e: logs.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    pg.goto(base)
    pg.wait_for_selector(".pdf-page canvas")
    pg.wait_for_selector(".view h2")
    if pg.get_attribute("#btn-images", "aria-pressed") == "true":  # the setting is remembered between runs: start from "off"
        pg.click("#btn-images")
    pg.evaluate("document.getElementById('rows').scrollTop = 0")
    time.sleep(1)
    pg.screenshot(path=str(out / "main.png"))

    pg.click("#btn-images")  # switch "attach the whole page picture" on so the toolbar shot shows its filled state
    time.sleep(0.4)
    pg.hover("#btn-gloss")  # icon-only buttons: the label is a tooltip
    time.sleep(0.8)
    pg.screenshot(path=str(out / "toolbar.png"), clip={"x": 0, "y": 0, "width": 1280, "height": 150})

    pg.click("#btn-export")  # export dialog (PDF / ePUB)
    time.sleep(0.5)
    pg.screenshot(path=str(out / "export.png"))
    pg.click("#export-cancel")

    pg.click("#more-btn")  # the "…" panel: language / colour theme / API key
    time.sleep(0.4)
    pg.screenshot(path=str(out / "more-panel.png"), clip={"x": 880, "y": 0, "width": 400, "height": 230})
    pg.click("#btn-settings")
    time.sleep(0.5)
    pg.screenshot(path=str(out / "settings.png"))
    pg.click("#set-cancel")

    pg.click(".row[data-page='1'] .edit")  # graphical editor
    pg.wait_for_selector(".row[data-page='1'] .blk")
    time.sleep(0.5)
    pg.screenshot(path=str(out / "gedit.png"))
    pg.click(".row[data-page='1'] .cancel")
    time.sleep(0.4)

    pg.click("#btn-gloss")
    time.sleep(0.5)
    pg.screenshot(path=str(out / "glossary.png"))
    # edit "Pod" -> "容器組" and save: affected pages become stale
    pg.fill("#gloss-table tbody tr:first-child .t", "容器組（Pod）")
    pg.click("#gloss-save")
    time.sleep(1)
    pg.screenshot(path=str(out / "stale.png"))
    pg.screenshot(path=str(out / "statusbar.png"), clip={"x": 0, "y": 716, "width": 1280, "height": 44})  # the message after saving the glossary
    print("stale button tooltip:", pg.get_attribute("#btn-stale", "data-tip"), "| errors:", logs)
    b.close()
