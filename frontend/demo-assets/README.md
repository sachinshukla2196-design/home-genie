# Demo product illustrations

`products/*.svg` are original vector illustrations drawn for the Home Genies demo catalogue.
They contain no third-party assets, so no licence is needed beyond the project's own.
They are placeholders for the isolated demo only; replace them with real product photography before any live listing.

Re-render the 800×800 WebP files in `public/demo/products/` after editing an SVG
(needs Python with Playwright + Chromium and Pillow; uses one headless browser):

    python frontend/demo-assets/render_products.py
