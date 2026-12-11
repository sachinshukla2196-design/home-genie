"""Create the recolour-way demo illustrations from existing project SVGs (owner work order 2026-12-11: 32-product demo catalogue).

Each variant takes one of our own SVGs in ./products and rotates the hue of the product's colours only: the cream background,
the soft shadow, whites / near-greys (saturation below 0.12) and - when `keep_gold` is set - gold / mustard trims stay unchanged.
Optionally only colours inside a source hue band are shifted. The result is written to ./products/<new-slug>.svg; then run
render_products.py to produce the WebP files. No third-party asset is used.

    python frontend/demo-assets/make_variants.py
"""
import colorsys
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent / "products"
KEEP = {"#FBF6EE", "#F3E7D6", "#FFFFFF", "#4A2C1F"}
# new slug: (base slug, hue shift in degrees, (source hue band start, end) or None, keep gold trims, saturation factor)
VARIANTS = {
    "georgette-party-saree": ("elegant-party-wear-saree", 115, None, True, 1.0),      # navy -> wine
    "banarasi-style-wedding-saree": ("soft-silk-festive-saree", 175, (290, 360), True, 0.95),  # magenta -> emerald, gold kept
    "linen-office-saree": ("everyday-cotton-saree", 205, (150, 200), True, 0.9),      # teal -> mustard-rose
    "green-printed-cotton-kurta": ("everyday-printed-kurti", 255, (200, 250), True, 0.85),  # blue -> green
    "red-structured-handbag": ("everyday-handbag", 325, None, False, 1.25),            # tan -> red
    "aloe-vera-face-gel": ("hydrating-moisturizer", 130, (300, 360), True, 1.1),       # pink jar -> green
    "lavender-body-wash": ("gentle-face-cleanser", 110, (130, 190), False, 1.0),       # mint label -> lavender
    "glass-spice-jar-trio": ("kitchen-storage-set", 300, (0, 130), False, 1.0),        # orange / green contents -> crimson / teal
    "bathroom-cleaning-kit": ("home-cleaning-kit", 150, None, False, 1.0),             # blue / red -> new colourway
}
HEX = re.compile(r"#([0-9A-Fa-f]{6})\b")


def _shift(hexstr, deg, band, keep_gold, sat):
    h = hexstr.upper()
    if "#" + h in KEEP:
        return "#" + h
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hh, ss, vv = colorsys.rgb_to_hsv(r, g, b)
    hue = hh * 360
    if ss < 0.12:
        return "#" + h                                     # whites, greys, near-neutrals
    if keep_gold and 30 <= hue <= 55 and ss > 0.35:
        return "#" + h                                     # gold / mustard trims stay gold
    if band and not (band[0] <= hue <= band[1] or (band[1] == 360 and hue < 5)):
        return "#" + h
    nh = ((hue + deg) % 360) / 360
    nr, ng, nb = colorsys.hsv_to_rgb(nh, min(ss * sat, 1.0), vv)
    return "#{:02X}{:02X}{:02X}".format(round(nr * 255), round(ng * 255), round(nb * 255))


def main():
    for slug, (base, deg, band, keep_gold, sat) in VARIANTS.items():
        src = (HERE / f"{base}.svg").read_text(encoding="utf-8")
        out = HEX.sub(lambda m: _shift(m.group(1), deg, band, keep_gold, sat), src)
        (HERE / f"{slug}.svg").write_text(out, encoding="utf-8")
        print(f"{slug}.svg  (from {base}.svg, hue {deg:+d})")


if __name__ == "__main__":
    main()
