# Demo product illustrations

`products/*.svg` are original vector illustrations drawn for the Home Genies demo catalogue.
They contain no third-party assets, so no licence is needed beyond the project's own.
They are placeholders for the isolated demo only; replace them with real product photography before any live listing.

Re-render the 800×800 WebP files in `public/demo/products/` after editing an SVG
(needs Python with Playwright + Chromium and Pillow; uses one headless browser):

    python frontend/demo-assets/render_products.py

Nine of the illustrations are recolour-ways of the original drawings (hue-rotated, background and gold trims unchanged),
made by `make_variants.py` - see the `VARIANTS` table there for which base each comes from:

    python frontend/demo-assets/make_variants.py      # writes the variant SVGs into products/
    python frontend/demo-assets/render_products.py    # renders only missing WebPs; add --force to redo all

Every product has two images: `<slug>.webp` (full illustration) and `<slug>-detail.webp`
(a 1.75x close-up crop of the same drawing, used as the second gallery image).
