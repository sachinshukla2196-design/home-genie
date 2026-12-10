# HOME GENIES V6 — Programme 08 report: Admin Marketing Studio + HomeGenie product sharing and earnings

> **Later change (2026-12-10).** The attribution rule OD-P08-01 ("first valid link opened wins") described here was replaced by the
> founder's purchase-winner rule. The commission paid on link sales is now the 10 % `HG_LINK_COMMISSION` (model v2). See
> [HOME_GENIES_COMMISSION_CORRECTION_AND_MARKETPLACE_ALIGNMENT.md](HOME_GENIES_COMMISSION_CORRECTION_AND_MARKETPLACE_ALIGNMENT.md).

Date: 2026-12-08 · Branch `programme-03-payments-finance` @ `e56f842` (= `origin/main`) · **all work uncommitted** · nothing deployed.

**Verdict: engineering complete for the policy-independent scope — awaiting owner review and commit approval. Programme 08 is NOT
"Complete":** two required behaviours are blocked by owner decisions that touch protected financial rules — first-valid attribution with
account persistence and repeat purchases (OD-P08-01) and applying coupons to orders (OD-P08-02). Both are isolated, documented, and
built as far as safely possible (see §6).

> **Follow-up the same day (§11):** the owner approved OD-P08-01 (first valid link wins, 15 days from opening, saved to the account)
> and the coupon-ownership part of OD-P08-02. OD-P08-01 is now implemented; coupon checkout stays disabled until OD-P08-02 (a)–(f) are
> answered. §1–§10 describe the state before that follow-up.

## 1. Initial state
- `/home/guru/Desktop/home-genie`, branch `programme-03-payments-finance`, HEAD `e56f842` equal to `origin/main`, clean tree, no stash.
- Present before: merchandising banners / sections (`merchandising.py`, Batch 13); HomeGenie share link `?ref=HG…` with browser-only
  last-click attribution (HG-01, `lib/sellerRef.js`, `shop_routes.create_order`); the approved commission engine (30 / 10 / 5, PENDING on
  payment, released after the return window, reversed on refund); HomeGenie metrics (`homegenie_metrics.py`); a Referral page that labelled
  a registration link "Shop with me" (B-034). Not present: campaigns, coupons, promotional consent, tracked links, visit tracking,
  campaign reporting, a HomeGenie sharing catalogue.

## 2. Already present vs implemented now
| Area | Before | Programme 08 |
|---|---|---|
| Campaigns / approval | merchandising sections, single admin publishes | campaign lifecycle with maker-checker approval before publish, finance approval for coupons, stale / concurrent protection, history + audit |
| Banners / promotional content | merchandising banners | campaign banners (live only), promotional messages in a separate opt-in Offers inbox |
| Coupons | none ("promotions / coupons" unscheduled) | configuration, eligibility, dates, total + per-customer limits, no stacking unless allowed, quote before checkout, usage-limit ledger — **not applied to orders (OD-P08-02)** |
| Reporting | none for campaigns | views (estimate), clicks (measured), redemptions (unavailable, labelled), attributed orders / paid / value (labelled) |
| HomeGenie sharing | one share button, raw member ID in the URL | catalogue with earning estimate, one opaque tracked link per HomeGenie + product, copy, QR, WhatsApp, Facebook, Instagram, device share; My links; Earnings |
| Attribution | browser-only last-click `?ref=` | same approved rule for tracked links + order snapshot; dormant first-valid engine (OD-P08-01) |
| Invite link | mislabelled "Shop with me" | "Invite to register — earns nothing", separate nav item and card |
| Demo | none | isolated demo catalogue items (separate collection, env-gated, test DB only) |

## 3. User-visible workflows completed (all verified in the browser, 51/51 checks, 0 console / network errors)
1. **Admin** (`/admin/marketing`): create a draft (banner, message, coupon, eligibility, dates, refund + cancellation rules) → submit →
   a different admin approves (a finance role if there is a coupon; the maker sees no Approve button and a note) → publish → pause (reason) /
   resume / end (reason). Preview shows exactly what customers see; "Try the coupon on a sample cart" shows the final amount; the
   performance table labels every metric. support_admin and accounts_admin see read-only (accounts_admin may approve coupon campaigns).
2. **Customer**: live campaign banners on the shop home and dashboard (no coupon codes shown); tapping one opens its page; Offers panel
   on Notifications — off by default, opt in to see promotional messages, opt out hides them; service notifications are unaffected.
3. **HomeGenie** (`/app/studio`, nav "Share & Sell"): browse products on sale with an earning estimate, "Get my link" → share dialog (copy,
   QR + download, WhatsApp, Facebook, Instagram, more apps); My links (visits approx., orders placed / paid, pending / released / reversed
   commission); Earnings; a separate "Invitation link (registration)" card → `/app/referral` ("Invite to register"). A non-active
   HomeGenie sees a locked note and disabled link buttons.
4. **Link recipient**: `/s/<code>` → server confirms and counts the visit → code kept in the browser → product (after sign-in); invalid /
   revoked / unavailable links say so and store nothing; the owner's own link says it is not counted.

## 4. Files changed
Backend new: `marketing_studio.py`, `homegenie_sharing.py`, `scripts/marketing_demo.py`, `tests/test_programme08_marketing.py`.
Backend changed: `shop_routes.py` (CreateOrder `share_link_code`, `campaign_ref`; attribution via `resolve_order_attribution`; snapshot;
bind after save), `server.py` (routers), `db_indexes.py` (11 specs), `money_guard.py` (areas `attribution`, `marketing`).
Frontend new: `pages/Studio.js`, `pages/ShareLanding.js`, `pages/admin/AdminMarketing.js`, `components/CampaignBanners.js`,
`components/OffersPanel.js`, `lib/campaignRef.js`, `lib/sellerRef.test.js`.
Frontend changed: `App.js` (routes `/s/:code`, `/app/studio`, `/admin/marketing`), `AppLayout.js` / `AdminLayout.js` (nav),
`AuthContext.js` (offer the held code at sign-in), `Checkout.js` (attribution payload + campaign ref), `lib/sellerRef.js` (link codes in
the same slot), `ProductDetail.js` (tracked link), `Products.js` / `Dashboard.js` (banners), `Notifications.js` (Offers), `Referral.js` +
`i18n/translations.js` (B-034, nav labels en / hi).
Docs: this report; roadmap; completion matrix (P1–P30, B9); decision register (OD-P08-01…04); remaining-work register (P08-R1…R14,
DEF-09, B-034); `HOME_GENIE_MARKETING_STUDIO_ARCHITECTURE.md`; `FINANCIAL_STATE_MACHINE.md`; both permission matrices; deployment
runbook; engineering log.

## 5. Data model, API, permission and audit changes
- **Collections:** `marketing_campaigns` (status, version, history, `coupon_lock`), `campaign_events` (keyed per campaign / kind / day /
  hashed visitor), `coupon_usage`, `coupon_redemptions`, `marketing_consents`, `hg_links`, `hg_link_visits`, `customer_attributions`
  (dormant model only), `marketing_demo_products`; `users.marketing_consent`; `orders.marketing` {link_code, product_id,
  link_owner_user_id, attribution_model, source, campaign_id, attribution_id}.
- **Indexes** (created by the existing migration; writes fail closed without them): see the runbook section "Programme 08".
- **APIs:** admin `/api/admin/marketing/campaigns` (list, get, create, update, `/action`, `/preview`, `/preview-quote`, `/performance`),
  `/admin/marketing/attribution`, `/admin/marketing/links` (+ `/revoke`); HomeGenie `/api/homegenie/catalogue`, `/homegenie/links`,
  `/homegenie/earnings`; public `/api/marketing/visit/{code}`, `/api/promotions/live`, `/api/promotions/{id}/event`; signed-in
  `/api/promotions/quote`, `/api/promotions/inbox`, `/api/me/marketing-consent`, `/api/attribution/claim`.
- **Permissions:** `HOME_GENIES_PERMISSION_MATRIX.md` §15. No role added or broadened.
- **Audit:** `marketing_campaign_created / edited / submit / approve / reject / withdraw / publish / pause / resume / end`,
  `hg_link_created`, `hg_link_revoked`, `marketing_consent_granted / withdrawn`, `order_attribution_withdrawn` (dormant model).

## 6. Owner decisions still required
| ID | Question | Recommended |
|---|---|---|
| **OD-P08-01** ⚠ | Replace the protected "last valid green seller link" with first-valid, saved to the account at sign-in, with repeat purchases? Windows? Inactive first HomeGenie? Cancelled first order? | Adopt first-valid with `window_days` = 30 (today's window) and no repeat window at first; nobody earns while the first HomeGenie is inactive; a cancelled first order does not re-open. Until then the approved rule stays. |
| **OD-P08-02** ⚠ | Coupon redemption: who funds a discount; commission / vendor settlement before or after it; GST; refunds; when a slot is returned | Platform-funded; commission and vendor settlement on the pre-discount value; refunds pro-rata of what was paid; GST via the tax adviser (L-02); slot returned on cancellation before dispatch |
| OD-P08-03 | Retention for anonymous visit / campaign-event data | 13 months |
| OD-P08-04 | Confirm interim campaign roles | as implemented (no new role, D-16) |
| OD-M1, OD-M3, OD-M8 | public product pages for link recipients; prices on posters; claims policy | unchanged recommendations in the register |

Why not "just implement" the brief's attribution rule: the brief also says not to invent attribution or repeat-purchase durations and
not to change an approved financial policy without an explicit owner decision; the protected-rules list names the attribution rule. The
engine is complete and tested in its dormant mode, so the switch is small once the numbers are given.

## 7. Tests and results
- Full backend regression (isolated test MongoDB, every suite in its own process): **91 suites, 2,025 passed / 0 failed / 0 skipped**
  (previous baseline 90 suites / 1,998); new `test_programme08_marketing` **27 passed** (re-run after the last backend edit: 27 passed).
- Live-server suites: **96 passed / 6 skipped** (same as baseline; skips are the existing environment-dependent ones).
- Frontend: lint **0 errors** (2 pre-existing vendored warnings in `hooks/use-toast.js`); unit tests **77 / 77** (70 + 7 new in
  `lib/sellerRef.test.js`); CI production build compiled.
- pyflakes: no new warnings (the 4 reported in `shop_routes.py` / `server.py` exist at HEAD).
- Mutation checks (scratch copy, real tree untouched): 10 of 11 caught directly — self-approval, stacking, coupon finance approval,
  single-use binding, IP stored on visits, self-referral via link, pause without reason, per-customer limit, approved rule persisting to
  the account, newer referral replacing the first (strong variant). The weak "skip the existing-record check" variant is still blocked by
  the unique one-active-attribution index (defence in depth).
- Browser (production build + throwaway API, strict capture of console errors / warnings, page errors, failed requests, HTTP >= 400):
  **51 / 51 checks, 0 unexpected events**, desktop 1366×900 and mobile 390×844, roles admin, second admin, accounts_admin,
  support_admin, customer, active and inactive HomeGenie, anonymous visitor.


## 8. Risks, limitations, deferred work
P08-R1…R14 in the remaining-work register. Most important: coupons are not redeemable (OD-P08-02); first-valid attribution is dormant
(OD-P08-01); attribution is browser-only under the approved rule and recipients must sign in (OD-M1); no Open Graph previews for `/s/`
links; new page text is English only (nav translated); visit counts are approximate (no money effect).

## 9. Boundaries respected
No production data, migration, backup, deployment or launch; no real campaign, customer message or transaction (all data in throwaway
databases on the isolated test MongoDB 127.0.0.1:27018, dropped or disposable); no commit, push, merge or remote change; no reset /
clean / discard; no approved financial policy changed (commission rates, attribution rule, payable timing, refund and maker-checker
rules unchanged).

## 10. Completion criteria
Roadmap §5 gates: (1) every in-scope row implemented and verified or explicitly blocked by a named decision — **met** (P25 / P27 blocked by
OD-P08-02 / OD-P08-01); (2) regression, live, frontend and browser suites green — **met** (§7); (3) no protected rule changed — **met**;
(4) docs updated — **met**; (5) nothing deployed — **met**. Programme 08 is therefore engineering-complete for its policy-independent
scope but not "Complete" while OD-P08-01 and OD-P08-02 are open.

## 11. Follow-up: OD-P08-01 implemented, OD-P08-02 coupon ownership (2026-12-08, uncommitted)
Starting point: the uncommitted Programme 08 work above (38 paths), branch `programme-03-payments-finance` @ `e56f842` (= `origin/main`).

**Referral attribution (OD-P08-01, in force).**
- When a customer opens a valid HomeGenie link (`/s/<code>` or a legacy `?ref=HG…`) of an ACTIVE HomeGenie who is not the visitor, the
  server returns a **signed referral token** carrying its own clock (HMAC; key derived from `JWT_SECRET`). The browser keeps only the
  FIRST token until its 15 days are over; later links are ignored (`lib/sellerRef.js`).
- At sign-in (or when a signed-in customer opens a link, or with the first order) the token is saved to the account:
  `customer_attributions`, one ACTIVE record per customer (unique index), `first_valid_at` = the click, `holds_until` = click + exactly
  15 × 24 h (UTC; the same in every time zone). Saving it never moves the window; opening a link again never extends it.
- Each order placed before `holds_until` is attributed, on any product and any device, while the HomeGenie is active and is not the
  buyer; at or after `holds_until` it is not (`[first_valid_at, holds_until)`). Commission then follows the existing engine unchanged
  (30 % direct on the pre-GST value, PENDING on payment, released after the return window, reversed per refund event, idempotent).
- An inactive / ineligible HomeGenie's attribution passes to nobody (`orders.marketing.not_earning`). Self-referral never creates a
  record. A revoked link is not honoured. After a window ends the customer is unattributed until they open a link again; a link opened
  during the earlier window does not count afterwards (`superseded`).
- Bare codes (`seller_ref` / `share_link_code`) are accepted by the API for compatibility but IGNORED: their click time is unknown, so
  using them could pay commission outside the window. Old browser slots without a signed time are discarded.
- Limitation (reported, not approximated): before sign-in the referral lives in the browser where the link was opened; it reaches the
  account only when the visitor signs in on that browser. With links opened on two devices, the first one saved to the account wins.

**Coupons (OD-P08-02, approved part).** Only authorised admin roles create, configure, approve, publish, pause or end coupons;
HomeGenies and customers are refused on every coupon endpoint (tested). New: SINGLE-USE coupons (exactly one redemption in total);
usage ledger `hold → redeemed | released | expired` — a coupon is used only when an order completes, never by viewing, quoting,
entering a code or an abandoned checkout (a lapsed hold is swept back); paused coupons answer "not running". **Coupon checkout is
DISABLED** (`COUPON_CHECKOUT_ENABLED = False`): `POST /api/orders` with `coupon_code` / `coupon_codes` is refused (409) before anything is
reserved, held, attributed or charged. Coupon use never touches referral attribution. Still open (owner + tax adviser): who funds a
discount; commission and vendor settlement before or after it; GST; refund allocation and whether a refund returns a coupon use; when
HomeGenies may share coupons.

**Files (this follow-up).** Backend: `homegenie_sharing.py` (rule, tokens, claim, resolve, `/marketing/ref-visit`, admin customer
history), `marketing_studio.py` (single use, checkout switch, ledger), `shop_routes.py` (`attribution_token`, coupon refusal),
`db_indexes.py` (+2 lookup indexes, now 13 for Programme 08), `money_guard.py` (comment), `scripts/demo_environment.py` (tokens).
Tests: `test_programme08_marketing.py` (33 tests), `test_homegenie_batch5.py` (HG-01 via the real link flow), 20 suites + `p01_harness.py`
now attribute test orders with a signed token instead of a bare code (assertions unchanged). Frontend: `lib/sellerRef.js` (+ tests),
`context/AuthContext.js`, `pages/ShareLanding.js`, `pages/Checkout.js` (comment), `pages/Studio.js`, `pages/ProductDetail.js` (comment),
`pages/admin/AdminMarketing.js` (single use, checkout notice, attribution counts). Docs: this report, decision register, remaining-work
register (P08-R1…R3 updated, R15–R18), completion matrix (P27 → Implemented and verified), roadmap, architecture, financial state
machine, permission matrices, runbook, engineering log.

**Migration.** No data migration. Two new non-unique indexes (`customer_attributions_customer_until`, `coupon_redemptions_campaign_hold`)
are created by the existing index migration at deployment; prepared, NOT executed against any real database.

**Tests (all on the isolated test MongoDB 127.0.0.1:27018, throwaway databases, run one at a time).**

| Check | Result |
|---|---|
| Backend regression (every suite in its own process) | 91 suites, **2,032 passed, 0 failed, 0 skipped**. The full run gave 2,022 passed and 10 failed, all in `test_role_eligibility_wallets` (one buyer ordering through several HomeGenies; the new rule correctly kept the first); after starting each journey from a buyer with no saved attribution, 17 / 17 |
| `test_programme08_marketing` | 33 passed (was 27) |
| Live-server suites | 96 passed, 6 skipped (unchanged) |
| Frontend lint | 0 errors; 4 warnings, all in untouched vendored files |
| Frontend unit tests | 80 / 80, twice (one earlier run during memory exhaustion had 2 failures that did not reproduce) |
| Frontend production build (CI mode) | passed |
| pyflakes | no new warnings against HEAD |
| Browser check (production build, throwaway API, desktop and mobile, 9 roles / visitors) | **61 / 61, 0 console errors, page errors, failed requests or HTTP errors**: first link kept and a later one ignored; signed token, never a bare code; sign-in saves the FIRST HomeGenie to the account; signed-in visitor saved at once; legacy `?ref=` exchanged for a token; `/register` sponsor code ignored; 15-day policy text; single-use coupon form; checkout-off notice |

Found and fixed while testing: a claim losing a race to a concurrent claim answered `superseded` instead of `kept_existing` (§ engineering
log). The Docker VM hosting the test MongoDB was killed once by the out-of-memory killer (7 GB machine); that run was discarded.
