"""Generate the macOS app icon: the logo on its own Apple-template squircle (as in the sibling PicView project).

macOS puts a gray backing plate under icons that bring no squircle of their own, and shows full-bleed icons larger than
the system apps (Finder, Maps, App Store). The squircle therefore occupies 824 px of the 1024 px canvas, with the soft
shadow of the system template, so the Dock / Launchpad / Finder size is the same whether or not the app is running.

    uv run --with playwright --with pillow python scripts/make_macos_icon.py

Needs Google Chrome (or Edge) only to rasterise pdftran.svg. Writes pdftran-macos.png (1024) and pdftran.icns.
"""
import io
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "src" / "pdftran" / "static" / "logo"
S, T, SS = 1024, 824, 4  # canvas, squircle size, supersampling
M = (S - T) // 2


def rasterise_logo(size=1024) -> Image.Image:
    svg = (LOGO / "pdftran.svg").read_text(encoding="utf-8")
    with sync_playwright() as p:
        for channel in ("chrome", "msedge"):
            try:
                b = p.chromium.launch(channel=channel)
                break
            except Exception:  # noqa: BLE001
                continue
        else:
            sys.exit("Google Chrome or Edge is required to render pdftran.svg")
        page = b.new_page(viewport={"width": size, "height": size})
        page.set_content(f"<style>html,body{{margin:0;background:transparent}}svg{{display:block;width:{size}px;height:{size}px}}</style>" + svg)
        png = page.screenshot(omit_background=True)
        b.close()
    return Image.open(io.BytesIO(png)).convert("RGBA")


def squircle_mask(n=5.0) -> Image.Image:
    """Superellipse (close to Apple's continuous-corner shape), drawn supersampled."""
    N = T * SS
    pts = []
    for i in range(720):
        t = 2 * math.pi * i / 720
        c, s = math.cos(t), math.sin(t)
        pts.append(((math.copysign(abs(c) ** (2 / n), c) + 1) / 2 * (N - 1), (math.copysign(abs(s) ** (2 / n), s) + 1) / 2 * (N - 1)))
    big = Image.new("L", (N, N), 0)
    ImageDraw.Draw(big).polygon(pts, fill=255)
    return big.resize((T, T), Image.LANCZOS)


def compose() -> Image.Image:
    art = rasterise_logo()
    art = art.crop(art.getchannel("A").getbbox())
    mask = squircle_mask()
    top, bot = (250, 252, 254), (214, 224, 234)
    plate = Image.new("RGBA", (T, T))
    d = ImageDraw.Draw(plate)
    for y in range(T):
        k = y / (T - 1)
        d.line([(0, y), (T, y)], fill=tuple(round(top[i] * (1 - k) + bot[i] * k) for i in range(3)) + (255,))
    plate.putalpha(mask)
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (T, T), (0, 0, 0, 0))
    shadow.putalpha(mask.point(lambda a: a * 70 // 255))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(shadow, (M, M + 10), shadow)
    canvas = Image.alpha_composite(canvas, layer.filter(ImageFilter.GaussianBlur(14)))
    canvas.alpha_composite(plate, (M, M))
    r = int(T * 0.66) / max(art.size)
    art = art.resize((round(art.width * r), round(art.height * r)), Image.LANCZOS)
    canvas.alpha_composite(art, ((S - art.width) // 2, (S - art.height) // 2 + 4))
    return canvas


if __name__ == "__main__":
    icon = compose()
    icon.save(LOGO / "pdftran-macos.png")
    icon.save(LOGO / "pdftran.icns")
    print("wrote pdftran-macos.png, pdftran.icns")
