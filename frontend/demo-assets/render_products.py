"""Render every demo product SVG in ./products to 800x800 WebP in ../public/demo/products.

Usage (from anywhere):
    python frontend/demo-assets/render_products.py
Requires Playwright (with Chromium installed) and Pillow. Launches a single headless
browser page and reuses it for every file.
"""
import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
SRC = HERE / "products"
DST = HERE.parent / "public" / "demo" / "products"
SIZE = 800
QUALITY = 80

PAGE = """<!DOCTYPE html><html><head><style>
html,body{{margin:0;padding:0;width:{s}px;height:{s}px;overflow:hidden;background:#FBF6EE}}
svg{{display:block;width:{s}px;height:{s}px}}
</style></head><body>{svg}</body></html>"""


def main() -> int:
    svgs = sorted(SRC.glob("*.svg"))
    if not svgs:
        print(f"No SVG files found in {SRC}")
        return 1
    DST.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": SIZE, "height": SIZE}, device_scale_factor=1)
        for svg_path in svgs:
            page.set_content(PAGE.format(s=SIZE, svg=svg_path.read_text(encoding="utf-8")))
            png = page.screenshot(clip={"x": 0, "y": 0, "width": SIZE, "height": SIZE})
            img = Image.open(io.BytesIO(png)).convert("RGB")
            out = DST / (svg_path.stem + ".webp")
            img.save(out, "WEBP", quality=QUALITY, method=6)
            print(f"{out.name}: {out.stat().st_size / 1024:.1f} KB")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
