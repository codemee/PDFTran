"""Render the logo (src/pdftran/static/logo/pdftran.svg) into every format the app needs.

Needs Playwright + system Edge:  uv run --with playwright python scripts/make_icon.py

Outputs (all in src/pdftran/static/logo/):
  pdftran.ico         Windows: window title bar, taskbar, and the PyInstaller .exe icon (16-256 px)
  pdftran-macos.png   macOS: rounded plate with padding (the plain tile looks oversized in the Dock)
  pdftran.icns        macOS app bundle icon
and docs/images/icon-preview.png (a contact sheet to judge small sizes).
"""
import base64
import struct
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "src" / "pdftran" / "static" / "logo"
SVG = (LOGO / "pdftran.svg").read_text(encoding="utf-8")
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]
PREVIEW_SIZES = [16, 32, 48, 64, 128, 256, 512]


def render(page, size, scale=1.0):
    """Render the SVG at `size` px; scale < 1 shrinks it inside a transparent canvas (macOS padding)."""
    inner = round(size * scale)
    page.set_viewport_size({"width": size, "height": size})
    page.set_content(
        "<style>html,body{margin:0;background:transparent}"
        f"body{{width:{size}px;height:{size}px;display:grid;place-items:center}}"
        f"svg{{display:block;width:{inner}px;height:{inner}px}}</style>" + SVG
    )
    return page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": size, "height": size})


def write_ico(path, images):
    """PNG-compressed ICO (Windows Vista+): header + directory + PNG blobs."""
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    directory, blobs = b"", b""
    for size, png in images:
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(blobs))
        blobs += png
    path.write_bytes(head + directory + blobs)


def write_icns(path, images):
    """ICNS: 'icns' + total length, then (type, length, PNG) chunks. images: {icns_type: png_bytes}."""
    body = b"".join(t.encode() + struct.pack(">I", 8 + len(png)) + png for t, png in images.items())
    path.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page()
    pngs = {s: render(page, s) for s in sorted(set(ICO_SIZES + PREVIEW_SIZES))}
    write_ico(LOGO / "pdftran.ico", [(s, pngs[s]) for s in ICO_SIZES])

    mac = {s: render(page, s, scale=0.82) for s in (32, 64, 128, 256, 512, 1024)}
    (LOGO / "pdftran-macos.png").write_bytes(mac[1024])
    write_icns(
        LOGO / "pdftran.icns",
        {"ic11": mac[32], "ic12": mac[64], "ic07": mac[128], "ic13": mac[256], "ic08": mac[256], "ic14": mac[512], "ic09": mac[512], "ic10": mac[1024]},
    )

    def img(png, px):
        return f'<img width="{px}" height="{px}" src="data:image/png;base64,{base64.b64encode(png).decode()}">'

    def row(bg):
        return f'<div style="background:{bg};padding:14px;display:flex;gap:14px;align-items:flex-end">' + "".join(
            img(pngs[s], s if s <= 128 else 128) for s in (128, 64, 48, 32, 16)) + "</div>"

    sheet = (
        '<body style="margin:0;font:13px sans-serif"><div style="display:flex">'
        f'<div style="padding:24px;background:#f4f5f7">{img(pngs[512], 320)}</div>'
        '<div style="display:flex;flex-direction:column;gap:10px;padding:24px;background:#fff">'
        f"<div>實際大小：128 / 64 / 48 / 32 / 16 px</div>{row('#ffffff')}{row('#202124')}"
        f'<div>macOS（圓角留白）</div>{img(mac[256], 128)}</div></div></body>'
    )
    page.set_viewport_size({"width": 880, "height": 460})
    page.set_content(sheet)
    (ROOT / "docs" / "images").mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ROOT / "docs" / "images" / "icon-preview.png"))
    b.close()
print("wrote:", *sorted(f.name for f in LOGO.iterdir()))
