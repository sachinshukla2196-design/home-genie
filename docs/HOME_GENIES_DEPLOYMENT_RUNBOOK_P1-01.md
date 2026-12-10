# HOME GENIES — Deployment runbook: P1-01 index migration + release of `main` @ `041db6d`

For: the owner / whoever holds production MongoDB and Vercel access. Nothing here has been run against production.
Release contents: Programme 01, 02, 03 and 03-B (all on `main`).

**Why the order matters:** since Programme 01 the API refuses every money write (orders, payments, refunds, withdrawals,
settlements, stock) with HTTP 503 `FIN_INDEX_NOT_READY` until its protective unique indexes exist. Deploy the API before the
migration and checkout stops working. The migration is repeatable, never deletes records, and is a dry run unless `--apply` is given.

## 0. Before you start
- [ ] A quiet window (no checkout traffic expected for ~30 min).
- [ ] A **verified backup** of the production database (take it, then confirm you can list / restore it).
- [ ] A machine with Python 3.11+ and this repository checked out at `main` (`git checkout main && git pull`, HEAD `041db6d`).
- [ ] `pip install -r backend/requirements.txt` in a virtualenv.
- [ ] Production `MONGO_URL` and `DB_NAME` exported in that shell only (never commit or paste them anywhere).

All commands run from `backend/`.

## 1. Read-only checks (write nothing)
```bash
python scripts/db_maintenance_report.py > pre_report.json        # what the migration would create / refuse, duplicates, money areas
python scripts/vendor_foundation_migrate.py > pre_migrate.json   # migration dry run
python scripts/financial_reconciliation_report.py > pre_recon.json; echo "recon exit $?"   # 0 ok, 1 attention, 2 check error
```
**Stop and resolve before step 2 if** `pre_report.json` → `index_dry_run` lists any index it would *refuse* or any
`money_duplicates`, or `pre_migrate.json` → `duplicates` is non-empty. A unique index cannot be built over duplicate records; those
records need a person to decide (do not delete them blindly). Keep `pre_recon.json` as the baseline (attention items found here
pre-date this release).

## 2. Apply the indexes
```bash
python scripts/vendor_foundation_migrate.py --apply > migrate.json
python scripts/db_maintenance_report.py > post_report.json
```
Check: `migrate.json` → `indexes_failed` is `[]`; `post_report.json` → `money_protection` shows every area writable and
`last_migration` has outcome success. Running `--apply` again must change nothing.
This also creates the Programme 03 / 03-B indexes (withdrawal requests, settlement snapshots, `orders_late_payment_due`).

## 3. Deploy the API (`deploy/vercel-api`)
```bash
cd deploy/vercel-api && ./sync-backend.sh && vercel deploy --prod
```
(Vercel CLI logged in as the project owner. On the Hobby plan Vercel blocks deployments of commits not authored by the owner —
see `.github/workflows/deploy-frontend.yml`; deploy from the owner's account or a Pro team.)
If the API was already running before step 2, **wait 15 s or redeploy/restart** after the migration: a running instance caches
"not ready" for up to 15 s (P03B-OPS-01).

## 4. Deploy the frontend
GitHub → Actions → "Deploy frontend to Vercel" → Run workflow (or `vercel deploy --prod` in `frontend/`).
`REACT_APP_BACKEND_URL` must be the API's `https://` origin (the build refuses anything else).

## 5. Verify (≤ 15 min)
- [ ] `GET https://<api>/api/health` → `{"status":"ok"}`.
- [ ] As a finance user, call `GET /api/admin/finance/system-integrity` (API only; there is no screen for it yet): every money area ready.
- [ ] Place one small real order end to end with a staff card / UPI (owner's choice), see it marked paid, then cancel it from the
      customer's order page: the order shows cancelled and one refund case appears in Admin → Operations → Refunds (`awaiting_review`).
      Process that refund through the normal two-person flow.
- [ ] `python scripts/financial_reconciliation_report.py` → compare with `pre_recon.json`: no new attention items
      (`liabilities` and `cod` domains are new in this release — anything it reports is a pre-existing record to review, not a deploy fault).
- [ ] Vercel → API logs: no `money write refused` lines after the first minute.

## 6. Roll back
- Code: Vercel → Deployments → previous production deployment → "Promote to production" (API and frontend separately).
- Indexes: leave them. The older code does not depend on their absence, and they never delete data.
- Data: restore the step-0 backup only if a data problem is proven; it discards orders placed since.

## Still open at release (not fixed by deploying)
- If COD is offered: owner decisions P03C-OD-01 (cash reported on a cancelled held order) and P03C-OD-02 (excess COD cash) are open;
  the app refuses both safely and lists each case in the financial reconciliation report (`GET /api/admin/finance/reconciliation` or `backend/scripts/financial_reconciliation_report.py`; domains `cod`, `liabilities`). Review those lists daily.
- Programmes 03-C / 03-D / 03-E add no index and no migration; their reconciliation checks run on the existing endpoint, the script and
  the new Finance → Reconciliation screen. 03-E adds order fields (`refund_holds`, `cod_excess_paise`) written by the app; older cases
  without reservations still count. Run the reconciliation report on a production snapshot before go-live.
- **Programme 03-F (uncommitted at the time of writing; applies once released):** no index and no migration. New order / case
  fields written by the app: `refund_holds[].awaiting_cash` / `requested_paise` / `activated_at`, `refund_cases.awaiting_cash`; new
  settlement field `paying` (a 120 s payment lease). Operator notes: (1) a COD refund case opened before the cash is recorded shows
  "waiting for cash" and reserves ₹0 — reconciliation counts these as `liabilities_awaiting_cash` (informational, not a problem);
  (2) if marking a settlement paid fails with a server error, wait 2 minutes before retrying (the lease must expire; reject / pay are
  refused meanwhile with "just updated"); (3) new reconciliation checks to review daily: `ledger_payment_without_paid_settlement`
  (settlements) and `cancelled_order_with_captured_money_and_no_obligation` now also fires when the only covering case was closed
  without a refund (P03F-R05). The 03-F reconciliation dry run was proven on synthetic data only; run it on a production snapshot
  before go-live as above.
- **Image uploads (V6-01):** configure an image store on the API before go-live — the Cloudinary trio (`CLOUDINARY_CLOUD_NAME`,
  `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`; recommended) or `EMERGENT_LLM_KEY`; otherwise uploads answer "Image storage is not
  configured" (see `deploy/ENVIRONMENT.md`, `IMAGE_STORAGE_PROVIDER`).
Open launch-blocking owner decisions (29, `HOME_GENIES_OWNER_DECISION_REGISTER.md`), P03-A03 (cash-on-delivery collection on a
cancelled order — detected by reconciliation), VG-07 (production behaviour never verified — this runbook's step 5 is the first check).

## Programme 08 — Marketing Studio and HomeGenie sharing (2026-12-08, uncommitted; applies once released)
- **Indexes:** thirteen new specs in `db_indexes.SPECS` (`marketing_campaigns_id_unique`, `marketing_campaigns_coupon_lock_unique`,
  `marketing_campaigns_status_starts`, `campaign_events_campaign_kind`, `hg_links_code_unique`, `hg_links_owner_product_unique`,
  `hg_link_visits_code`, `customer_attributions_one_active`, `customer_attributions_customer_until`, `coupon_redemptions_campaign_hold`,
  `orders_marketing_link`, `orders_marketing_campaign`, `marketing_consents_subject_at`) are created by the same step 2
  (`vendor_foundation_migrate.py --apply`). Until they exist, creating HomeGenie links, saving a referral to a customer account and
  creating / approving campaigns return 503 (`money_guard` areas `attribution`, `marketing`); an order that would save a NEW referral is
  refused (503) like any money write, other orders and browsing are unaffected. After step 2, `post_report.json` → `money_protection` must list both areas as writable.
- **No data migration.** New collections are written by the app; existing orders are untouched (`orders.marketing` appears on new orders
  that used a tracked link or a live campaign banner).
- **Environment:** do NOT set `MARKETING_DEMO_CATALOGUE` in production. `scripts/marketing_demo.py` refuses any database other than a
  local `*_test` one on 127.0.0.1:27018.
- **Attribution rule (OD-P08-01, owner-approved 2026-12-08):** the first valid HomeGenie link wins for 15 days from when it was
  opened (`homegenie_sharing.ATTRIBUTION_WINDOW`; no setting or screen changes it). Release notes: codes held by browsers before this
  release have no signed time and are ignored (those visitors must open a link again); app versions cached from before the release send
  bare codes and get no attribution until they reload. Referral tokens are signed with a key derived from `JWT_SECRET`: rotating it
  invalidates tokens not yet saved to an account (saved attributions are unaffected).
- **Coupons:** campaigns with coupons can be approved and published, but coupon checkout is disabled (`COUPON_CHECKOUT_ENABLED = False`):
  an order carrying a coupon is refused with a clear message, until OD-P08-02 (a)–(f) are answered. Tell the marketing team so no
  customer is promised a discount at checkout, and HomeGenies are not asked to share coupons yet.
- **Verify after deploy:** open `/admin/marketing` (list loads, "Coupons cannot be applied" note visible); as an active HomeGenie open
  `/app/studio` and create one link; open `/s/<code>` in a private window (lands on sign-in, then the product).

## Product alignment (2026-12-10, uncommitted; applies once released)
- **No migration and no index.** Nothing is written to existing records by the release.
- **Team commission retired:** after release no order creates a team commission, whatever `commission_team_pct` holds. The stored
  production value (5) is left as it is and is ignored; a finance admin MAY set it to 0 in Admin → Settings for tidiness (any other value
  is refused). Do not change it by a database script. Legacy PENDING team commissions stop being released by the points cron and by
  "release now" (each cron run reports `legacy_team_held`); refunds still reverse them. Tell finance and support before release, and
  tell affected HomeGenies once the owner has answered OD-ALIGN-03. Team points already released are untouched.
- **Coupons:** single-use now means once per customer. A coupon created earlier as single-use keeps its stored limits (total 1). Coupon
  checkout stays disabled. A campaign can be opened to HomeGenie sharing only after it is published, by super_admin / admin with a reason.
- **Verify after deploy:** as a non-active HomeGenie open `/app/dashboard` (activation card), add ₹2,500+ to the cart (note says the order
  is large enough), open `/app/learn`; as an active HomeGenie open `/app/studio` → Promotions; Dashboard shows no team tile.

## Commission correction work order (2026-12-10, later, uncommitted; applies once released)

Nothing here has been run against staging or production.

1. **New collections.** These are created on first write, and no data migration is needed:
   - `attribution_candidates`
   - `referral_winners`
   - `reward_items`
   - `reward_redemptions`
   - `vendor_promotion_proposals`
2. **New indexes.** They are applied by the same `db_indexes.apply()` step as the other indexes. The non-unique ones are
   additive; the unique ones are on new, empty collections. The full list is in [HOME_GENIES_COMMISSION_CORRECTION_AND_MARKETPLACE_ALIGNMENT.md](HOME_GENIES_COMMISSION_CORRECTION_AND_MARKETPLACE_ALIGNMENT.md) §8.

   Run the index step on staging first. Confirm that `money_guard` reports every area OK, including `attribution`, `marketing` and
   `wallet`.
3. **Commission model v2 starts with the first order placed after release.** Orders placed earlier keep v1 (OD-ATTR-04). Before
   release, confirm OD-ATTR-01 … 05 with the owner.
4. **Settings.**
   - `rewards_redemption_enabled` defaults to OFF. Leave it OFF in production until OD-ALIGN-06 (tax on rewards, fulfilment) is
     decided.
   - Coupon checkout stays disabled (a code constant).
5. **The demo catalogue is never deployed.** `scripts/demo_environment.py` refuses anything except `127.0.0.1:27018` with a
   `*_demo_test` database. The images in `frontend/public/demo/` are shipped with the frontend build, but only demo products
   reference them.

   Optional: exclude `public/demo/` from the production build. It is about 328 KB.
6. **Rollback.** Redeploy the previous build. The new collections and indexes are harmless to the old code.

   Any v2 commission rows already credited stay valid records. Do not delete them, and reconcile them with
   `wallet_reconcile`.
