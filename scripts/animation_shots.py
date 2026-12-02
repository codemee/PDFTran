"""Take the README screenshots of the translating animations with a deliberately slow fake translator.

Usage: animation_shots.py <out_dir>   (starts its own server on a temp data folder; no API key, no real data touched)
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from pdftran.server import create_app
from pdftran.translate import DemoTranslator

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)


class Slow(DemoTranslator):
    def __call__(self, req):
        time.sleep(4)
        return super().__call__(req)


def factory():
    time.sleep(2.5)  # connecting to the model: what the "starting" card covers
    return Slow()


data = Path(tempfile.mkdtemp(prefix="pdftran_anim_"))
app = create_app(data, translator_factory=factory)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8803, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
time.sleep(1.5)

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1280, "height": 760}, locale=os.environ.get("SHOT_LOCALE", "zh-TW"))
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto("http://127.0.0.1:8803/")
    pg.set_input_files("#upload", "samples/demo.pdf")
    pg.wait_for_selector(".pdf-page canvas")
    time.sleep(0.8)
    pg.click("#btn-run")
    pg.wait_for_selector("#starting:not([hidden])")
    time.sleep(0.6)
    pg.screenshot(path=str(out / "starting.png"))
    pg.wait_for_selector(".row.translating")
    time.sleep(1.2)
    pg.screenshot(path=str(out / "translating.png"))
    # scroll to another page: the message stays in the middle of the window and says which page is being translated
    pg.evaluate("document.getElementById('rows').scrollTop = document.querySelectorAll('.row')[2].offsetTop - 60")
    time.sleep(0.8)
    box = pg.eval_on_selector("#now-translating", "e=>{const r=e.getBoundingClientRect();return [r.x+r.width/2, r.y+r.height/2, innerWidth/2, innerHeight/2]}")
    print("pill centre:", [round(v) for v in box[:2]], "window centre:", [round(v) for v in box[2:]], "| text:", pg.inner_text("#now-text"))
    pg.screenshot(path=str(out / "translating-scrolled.png"))
    print("status:", pg.inner_text("#sb-text"), "| errors:", errs)
    b.close()
server.should_exit = True
