# HOME GENIES — Final business model, legacy retirement, demo catalogue and Shop (owner work order 2026-12-11)

Status: implemented, seeded locally and tested; **uncommitted** (commit, push, deploy and production changes were not authorised).
Base: `main` at `aa9d7b0`, working branch `programme-03-payments-finance`.

## A. Starting state
- Commission model v2 (30 % own-purchase benefit `HG_PURCHASE_BENEFIT`, 10 % product-link commission `HG_LINK_COMMISSION`) and the
  purchase-winner attribution were already implemented (aa9d7b0). Team commission was retired 2026-12-10.
- Still present: the inviter (sponsor) structure — registration accepted and validated an inviter code, recorded
  `referral_relationships`, sent "new referral joined" notifications; an Invite page and nav entry; an invite card in Share & Sell;
  `/api/referral` returned counts of invited people.
- Demo catalogue: 23 products (Sarees 5, other categories 6), one image each, no attributes; 14 demo scenarios.
- No public shop: browsing required sign-in (`/app/products`), product cards on the home page led to the login page; product pages
  showed one image, no breadcrumbs, no attribute table. Search used the text index only (no partial words, SKUs or attribute values).

## B. Policy as implemented (no new financial rule was invented)
| Rule | Where |
|---|---|
| Not MLM: nobody earns from anyone's registration or from people "below" them; no team, no downline, no inviter commission | `commission._v2_items`, `auth_routes.INVITER_LINKS_RETIRED` |
| Becoming a HomeGenie: ONE paid order ≥ ₹2,500 before GST, then admin review and approval (audited) | unchanged (`activation_routes`); OD-ALIGN-02 now confirmed |
| 30 % benefit: only for approved, active HomeGenies, on their own paid purchases; own ledger type | `HG_PURCHASE_BENEFIT` |
| 10 % commission: winner of the customer's attribution; pre-GST order base (unchanged); now also shown **per product** (largest-remainder split that always adds up to the paisa) | `HG_LINK_COMMISSION`, `commission.product_lines` |
| Nothing for clicks, unpaid or failed orders; idempotent per order | demo scenarios 19, 20; existing engine tests |
| Each link opening has its own 15 days; the most recently opened valid link before the first paid purchase wins; that purchase locks the winner; the winner persists after a refund; an inactive winner means no transfer | `homegenie_sharing.settle_referral_winner`; scenarios 16–18 |
| Customer offers are separate from commission; coupon checkout stays disabled | `/api/promotions/for-product` shows coupon-less campaigns as information only |

Open questions are listed in section I (nothing was decided on the owner's behalf).

## C. Demo database
- **Database used:** `hg_local_demo_test` on the isolated local test MongoDB `127.0.0.1:27018` (Docker container `hg-test-mongo`).
  The seeder refuses any other host or any database name not ending in `_demo_test`. Existing demo/test databases were not touched.
- **Seeder:** `backend/scripts/demo_environment.py` (through the application's own API routes), data in
  `backend/scripts/demo_catalogue_data.py`; wrapper `backend/scripts/run_local_demo.sh`. No public seeding endpoint exists.
- **Executed and verified: yes** (2026-12-11, `run_local_demo.sh seed` then `verify`):
  - 32 demo products, **8 per category**, every one demo-marked (`is_demo`, `demo_batch_id = local-demo`) and owned by the fictional
    vendor "HOME GENIES Demo Catalogue (illustrative)":
    - Sarees: Banarasi, Cotton, Embroidered, Georgette, Handloom, Linen, Printed, Silk
    - Fashion Products: Accessories, Bags, Ethnic wear, Footwear, Jewellery, Kurtas & sets
    - Makeup, Beauty & Skincare: Bath & body, Haircare, Makeup, Skincare
    - Household Essentials: Appliances (small), Bath, Cleaning, Home decor, Kitchen & dining, Storage
  - 43 products on sale in total (the 32 plus the demo vendors' own products), 2 images per demo product (64 WebP files),
    category attributes validated by the vendor API, 6 products with purchasable variants (size, colour, shade, net quantity).
  - 27 accounts, 23 orders, 13 commission records, 5 referral winners, 1 published "featured" section, 1 live promotion.
- **Images:** original illustrations only (no hotlinking, no third-party assets). 23 drawn earlier; 9 new recolour-ways of them
  made by `frontend/demo-assets/make_variants.py`; a close-up per product rendered by `render_products.py`. Colours in names and
  attributes describe what each picture shows.
- **Re-seed:** `bash backend/scripts/run_local_demo.sh seed` (drops and rebuilds only `hg_local_demo_test`; idempotent — the test
  re-seeds and checks there are still exactly 32).
- **Cleanup:** `bash backend/scripts/run_local_demo.sh cleanup` (dry run) / `cleanup --apply` (removes only records carrying the
  batch marker).
- **20 demo scenarios** (all with simulated manual-UPI payments confirmed by a demo finance admin; no gateway, no message):
  1 regular shopper · 2 not yet qualified · 3 qualifying ₹2,500 purchase · 4 waiting for admin approval · 5 active HG's own purchase
  (30 %) · 6 product link · 7 customer opens it · 8 buys through it · 9 10 % commission · 10 promotion published · 11 sharing enabled ·
  12 HG sees it · 13 points and milestones · 14 rewards · **15** simulated payment → 10 % finalised by the release job ·
  **16** vendor cannot supply → refund confirmed by a second finance admin → 10 % reversed · **17** the same customer then buys
  through another HG's link → the first HG stays the winner and earns · **18** an inactive HG's link gives no referral and no
  commission · **19** a repeated payment confirmation creates no second commission · **20** opening a link without paying earns nothing.
  The seeder records what it observed (`scenario_checks` in the report) and `tests/test_demo_catalogue.py` re-checks it.

## D. Shop
- **SHOP button** beside the language selector on the home page (desktop and mobile); hero "explore", category tiles and product
  cards on the home page now open the shop.
- **`/shop`** (public): search across name, description, category, sub-category, SKU / variant SKU, brand, keywords and attribute
  values (word search first; partial text second; an exact SKU finds only that product); left category sidebar with expandable
  sub-categories and counts (`/api/catalog/tree`), a drawer on phones; filters for price (min/max), availability, brand, colour,
  size, material and fabric (variant values included); active-filter chips, Clear and Clear all, result count; sorting Featured
  (admin-curated section first, then in stock, then newest), Price low→high / high→low, Newest, Name A→Z (Best match while
  searching); responsive grid with a second image on hover; products with variants say "Choose options". The URL keeps the state.
- **`/shop/:id`**: breadcrumbs, gallery with thumbnails, category · sub-category, price and discount, availability ("Only N left"),
  highlights, variant chooser, quantity, Add to cart, Buy now (guests are sent to log in and come back to the cart), offers on this
  product (informational, no discount applied), product details table (category attributes), related and recently viewed.
- The signed-in catalogue `/app/products` uses the same component. Cart and checkout are the existing ones.
- No ratings, reviews or popularity numbers are shown (the catalogue has none).

## E. HomeGenie and admin
- Member app: Invite page and nav removed (`/app/referral` → Share & Sell), invite card removed, registration inviter field removed,
  outdated attribution sentence corrected. The statement shows each record's state (pending / finalised / reversed / on hold), the
  per-product split, and retired team records separately as history (not counted in earnings or pending points).
- Already present and kept: status and activation card, 30 % and 10 % sections, Share & Sell links and promotions, points,
  milestones, rewards, Learn, attributed orders without customer contact details.
- Admin > **HomeGenie earnings** (`/admin/homegenie`, read-only): current commissions (separate 30 % / 10 % totals, filters by
  type, state, HomeGenie, order; per-product lines), referral winners (names and member IDs only), earlier-rule records, and the
  legacy reconciliation (finance roles). Roles in the permission matrix §18. No two-person control was changed.

## F. Legacy audit and reconciliation
- Tools (both read-only): `GET /api/admin/homegenie/legacy-inventory` (finance roles) and
  `python backend/scripts/legacy_commission_inventory.py [--json]` (refuses non-local databases).
- **The production database was not inspected** (not authorised). The owner should run the script against a restored backup copy.
- Example on the older local test database `homegenies_demo_test` (read only): team 7 records, ₹1,258.85 credited, ₹494.85 released,
  **₹764.00 held**; inviter (v1) 8 records, ₹2,777.20 credited, ₹1,249.20 released, **₹1,528.00 pending**; direct v1 8 records,
  ₹8,331.60 credited, ₹3,747.60 released, ₹4,584.00 pending; 3 inviter relationships; 1 paid withdrawal ₹50.
- What happens now: team records stay held (OD-ALIGN-03); pending v1 records release on schedule (OD-ATTR-04); the invitation
  structure is kept read-only and drives nothing (OD-LEG-01). **No record was deleted or changed.** Permanent deletion needs a
  backed-up, separately approved migration (OD-LEG-02); none was written or run.

## G. Tests
All runs used the isolated test MongoDB (127.0.0.1:27018) or the local demo database `hg_local_demo_test`; no payment,
SMS or email provider was configured.

- Backend, full regression (95 suites): **2,089 passed, 1 failed**. The failure was `test_w7_role_sets_in_sync`: the new
  `hgEarnings` frontend role set had no backend twin. After mapping it to `hg_admin.READ_ROLES`, that suite showed 2 passed.
- New suite `test_shop_and_hg_admin.py`: **16 passed**. After the whole-shop facets change it was re-run (16 passed),
  together with `test_discovery_merch_b13` (11 passed).
- Live-server suites (regrequest_flow, it11_emailless, production_hardening, upi_adminlogin, cycle9_upi_ref, otp_auth,
  health_dashboard): **96 passed, 6 skipped, 0 failed**.
- Frontend: lint showed 0 errors and 4 warnings (all 4 existed before this work); Jest showed **18 suites, 104 tests passed**.
  The production build (https backend URL) and the local UI build (http://127.0.0.1:8001) both compiled.
- Demo seed on `hg_local_demo_test`, verified by `run_local_demo.sh verify`:
  - 32 demo products (8 per category), all demo-marked, 2 images each; 43 products on sale in total.
  - 27 accounts, 23 orders, 13 commission records, 5 referral winners, 1 featured section and 1 live promotion.
  - All 20 scenario checks matched the expected outcome.
- Browser check (Playwright against the built site and the demo API):
  - SHOP opens `/shop` with 43 products; search, category, subcategory, colour and sort filters all appear in the URL.
  - The product page shows breadcrumbs, a working gallery, offers and attributes.
  - A guest's Buy Now goes to login and then back to the cart.
  - `/app/referral` redirects to the Studio, and no Invite navigation remains.
  - The admin earnings screen lists 13 records and 5 winners; the reconciliation tab is hidden for a non-finance admin.
  - On mobile there is no horizontal overflow and the filter drawer works.
  - There were no console errors.
- Fixes found during this check: exact SKU search (a hyphenated SKU used to match every product); attribute filters on the
  whole-shop view; the search icon overlapping the placeholder; header wrapping on the landing page; the admin filter layout.

## H. How to inspect locally
1. Start the test MongoDB: `docker start hg-test-mongo` (Docker Desktop must be running).
2. Seed (already done; repeat any time): `PYTHON=<backend venv>/bin/python bash backend/scripts/run_local_demo.sh seed`
3. Terminal 1: `PYTHON=<backend venv>/bin/python bash backend/scripts/run_local_demo.sh backend` (API on http://127.0.0.1:8001)
4. Terminal 2: `bash backend/scripts/run_local_demo.sh frontend` (website on **http://localhost:3000**)
5. Open http://localhost:3000 → **SHOP** → search "linen", "maroon" or "DEMO-HOU-007"; open a category in the sidebar; open a product.
6. Sign in at http://localhost:3000/login (local demo passwords, also in `demo_environment.py` `PW`):

| Who | Login | Password |
|---|---|---|
| HomeGenie (active, main) Priya Sharma | 9840000103 | Genie@Demo2026 |
| HomeGenie (active) Anita Verma | 9840000102 | Genie@Demo2026 |
| HomeGenie waiting for approval Kiran Desai | 9840000105 | Genie@Demo2026 |
| Customer Asha Nair (bought through Priya's link) | 9810000104 | Customer@Demo2026 |
| Customer Deepa Menon (refund, then repeat purchase) | 9810000106 | Customer@Demo2026 |
| Admin | `demo.admin` at /admin-secure-login | Demo@Admin2026 |
| Super admin | `demo.superadmin` | Demo@SuperAdmin2026 |
| Accounts admin (finance) | `demo.accounts` | Demo@Accounts2026 |
| Demo catalogue vendor | owner@catalogue.demo.homegenies.test at /vendor/login | Vendor@Demo2026 |

The full account list is in `~/.cache/home-genies-demo/demo-report.json` (outside the repository, mode 600). These passwords exist
only in the local demo database.

## I. Remaining decisions (owner)
- OD-COMM-02 — 10 % on the whole order (implemented) or only the linked product / some categories?
- OD-COMM-03 — the 30 % benefit can exceed the platform's revenue on the order (flagged in logs, e.g. the demo kettle order). Who funds it, or is it capped?
- OD-ATTR-01 — 30 % + 10 % stacking when an active HomeGenie buys through another's link.
- OD-ATTR-02 — does a referral winner ever expire? (inactive = no transfer is confirmed)
- OD-ALIGN-03 / OD-ATTR-04 — money left by retired rules (team held; v1 inviter pending).
- OD-LEG-01 — keep, anonymise or delete the retired invitation structure.
- OD-LEG-02 — retention period and authorisation for any permanent deletion of legacy financial records.
- OD-ALIGN-04 — can a customer account convert to a HomeGenie?
- OD-P08-02 — coupon checkout stays disabled until its funding, GST and refund rules are decided.
- GST treatment, settlement dates and payment triggers were not changed.
