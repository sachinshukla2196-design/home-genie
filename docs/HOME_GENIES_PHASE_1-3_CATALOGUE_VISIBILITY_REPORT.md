# HOME GENIES — Phases 1-3: why the Shop was empty, the fix, and the catalogue trace

Work order: "Master implementation & production readiness instruction" (2026-12-15). Phases 1-3 only. Everything is uncommitted.

## 1. Root cause (Phase 1 audit)

There are three separate environments, and the demo catalogue existed in only one of them.

| Environment | API → database | Products on sale | Demo catalogue (32) |
|---|---|---|---|
| Live site home-genie-9zfc.vercel.app | home-genie-7ize.vercel.app → production database (not inspected; public read-only calls only) | **0** in all four categories | no |
| Older local Docker stack: `hg-backend` container (port 8001) | `hg-mongo` → `homegenies_local` | 12 older test products (6 of them have no vendor) | no |
| Local demo (`backend/scripts/run_local_demo.sh`) | `hg-test-mongo` 127.0.0.1:27018 → `hg_local_demo_test` | 43 | **yes** |

- The commit pushed to `main` on 2026-12-11 was deployed, so the live site now has the SHOP button and Shop page. Its database
  has no approved, listed product, so the Shop is empty. The code is not hiding products: the public catalogue API answers
  normally with `total: 0`.
- The demo seeder is deliberately locked to the isolated test MongoDB (`127.0.0.1:27018`, database name ending `_demo_test`).
  It never wrote to production or to `homegenies_local`, and it must not.
- The frontend for local development (`frontend/.env.development.local`) calls `http://localhost:8001`. If the older `hg-backend`
  container holds that port, the local Shop shows `homegenies_local` rather than the demo catalogue.
- The visibility rule `SHOP_VISIBLE` (`approval_status` approved or unset, `is_active`, not archived) is correct. Applied by hand
  to `homegenies_local` it gives the same 12 products.

### Code defects found while tracing (fixed)
1. **An empty shop on any API failure.** `Catalogue.js` turned a failed request into "0 products", so a stopped or unreachable
   server looked exactly like an empty catalogue. It now shows "We couldn't load the products" with **Try again**. The category
   list shows the same error. An empty catalogue with no filters says "No products are on sale yet" instead of "no products match
   these filters".
2. **An unavailable SKU listed unrelated products.** A code such as `DEMO-HOU-007`, searched while that product was paused, fell
   through to word search ("demo" + "hou" + "007") and listed 31 unrelated products. Code-shaped queries (a digit and a
   separator) now skip word search and use the exact escaped "contains" match. A partial code such as `DEMO-HOU` still lists that
   range. The paused product itself was never shown.
3. **The demo runner gave no warning of a port clash.** `run_local_demo.sh backend` and `frontend` now refuse to start when the
   port is taken. A new `run_local_demo.sh status` checks that the API on :8001 really reads the demo database and prints
   products per category, or prints `MISMATCH`.

### Not changed (decision or owner action)
- **Live database:** no demo data was written. Products reach the live Shop only through vendor submission and admin approval,
  or a separate staging deployment with its own database would be needed to show demo data online (owner decision; see §5).
- **`homegenies_local`:** left untouched. 6 of its products have no `vendor_id`, which breaks "every product belongs to one
  vendor". They would be fixed in the Phase 4 local cleanup, after a backup.

## 2. Files changed
- `frontend/src/components/shop/Catalogue.js`: error state with Try again, category-list error line, and a distinct "nothing on sale yet" state.
- `frontend/src/i18n/translations.js`: 5 new `shop.*` strings, in English and Hindi.
- `frontend/src/components/shop/Catalogue.states.test.js` (new): 2 tests.
- `backend/discovery.py`: code-shaped queries are never word-searched.
- `backend/tests/test_shop_and_hg_admin.py`: new test `test_a_code_that_is_not_on_sale_is_not_split_into_words`.
- `backend/scripts/run_local_demo.sh`: port checks, the `status` command, and the empty-shop explanation in its header.

**Database changes: none.** The trace paused one demo product and set its stock to 0, then restored both; it ended with the
database as it started.

## 3. Phase 3: one product traced through every interface (API, local demo)
Product `DEMO-HOU-007` "Glass Spice Jar Trio", vendor "HOME GENIES Demo Catalogue", Household Essentials / Storage, ₹549,
stock 40. Result: **23 of 23 checks passed**, run twice.
- **Guest:** SKU search finds exactly this product; category and sub-category filter work; the product page shows 2 images and
  the same price; no internal fields are returned.
- **HomeGenie (Priya):** product discovery lists it at the same price. The shareable catalogue (43) equals the shop catalogue (43).
- **Vendor:** sees its 32 products and only its own; pausing another vendor's product returns 404.
- **Admin:** the central catalogue lists it and lists every product (46 = everything in the database, any vendor, any status).
- **Vendor pauses the listing:** it disappears from shop search (SKU and name), from the product page (404) and from HomeGenie
  discovery, and a new order is refused ("A product in your cart is unavailable"). Resuming restores it everywhere.
- **Stock 0:** the product page shows it out of stock and an order is refused (409 "Not enough stock").

### Browser check (built site + demo API): 16 of 16 passed, no console errors
- The SHOP button opens /shop with 43 products.
- SKU search shows exactly one product; an unknown code shows "No products match".
- Product page with gallery.
- A blocked API shows the error and Try again, and Try again then loads the products.
- Mobile at 390 px: products shown, no sideways scroll.
- HomeGenie Studio lists shareable products and its search finds the product; the HomeGenie in-app shop shows the same 43.
- The vendor's products screen shows its own catalogue only.
- The admin products screen shows the product, from more than one vendor.

## 4. Tests run
- Frontend: lint 0 errors (4 warnings that existed before); Jest **19 suites, 106 tests passed**; UI build compiled.
- Backend: `test_shop_and_hg_admin` 17 passed; `test_discovery_merch_b13` 11 passed; `test_demo_catalogue` 5 passed.
  Full regression: 95 suites, 2,091 passed, 0 failed.

## 5. How to see the demo catalogue on this machine
```
docker start hg-test-mongo                     # Docker Desktop must be running
docker stop hg-backend 2>/dev/null             # the older stack, if it is running, holds port 8001
PYTHON=<backend venv>/bin/python bash backend/scripts/run_local_demo.sh backend    # terminal 1
bash backend/scripts/run_local_demo.sh frontend                                    # terminal 2 -> http://localhost:3000
PYTHON=<backend venv>/bin/python bash backend/scripts/run_local_demo.sh status     # proves the shop shows the demo catalogue
```

## 6. Full backend regression
95 suites, **2,091 passed, 0 failed** (2026-12-15, isolated test MongoDB).
