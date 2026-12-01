"""Drive the web UI with Playwright (system Edge). Usage: ui_check.py <screenshot.png> [base_url]"""
import sys
import time

from playwright.sync_api import sync_playwright

shot = sys.argv[1]
base = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8765/"
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1400, "height": 800})
    logs = []
    pg.on("console", lambda m: logs.append(m.text))
    pg.on("pageerror", lambda e: logs.append("PAGEERROR " + str(e)))
    pg.on("requestfailed", lambda r: logs.append("REQFAIL " + r.url))
    pg.goto(base)
    pg.set_input_files("#upload", "samples/demo.pdf")
    try:
        pg.wait_for_selector(".pdf-page canvas", timeout=8000)
    except Exception:
        print("LOGS", logs)
        print(pg.inner_text("body")[:300])
        pg.screenshot(path=shot)
        raise
    pg.click("#btn-run")
    pg.wait_for_function("document.querySelectorAll('.badge.done').length === 3", timeout=30000)
    time.sleep(1)
    print("sections:", pg.eval_on_selector_all(".tr-page", "e=>e.map(x=>x.querySelector('.tr-body').innerText.slice(0,40))"))
    pg.evaluate("document.getElementById('left').scrollTop = document.querySelectorAll('.pdf-page')[2].offsetTop")
    time.sleep(0.5)
    print("active right:", pg.eval_on_selector(".tr-page.active", "e=>e.dataset.page"))
    pg.screenshot(path=shot)
    print("logs:", logs)
    b.close()
