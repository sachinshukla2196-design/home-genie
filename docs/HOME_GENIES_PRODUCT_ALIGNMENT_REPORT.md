# Home Genies — Product Alignment, Marketing Studio, Earnings & Production Readiness (2026-12-10, uncommitted)

> **Superseded in part (2026-12-10, later).** The founder's commission-correction work order decided OD-ALIGN-01 (30 % on a
> HomeGenie's own purchases, 10 % to the winning link HomeGenie, 0 % to inviters) and OD-ALIGN-05 (purchase-winner attribution).
> Statements below that describe "30 % to the link HomeGenie / 10 % to the inviter" or "first valid link wins" are history.
> See [HOME_GENIES_COMMISSION_CORRECTION_AND_MARKETPLACE_ALIGNMENT.md](HOME_GENIES_COMMISSION_CORRECTION_AND_MARKETPLACE_ALIGNMENT.md).

Work order: "Autonomous Product Alignment, Marketing Studio, Earnings & Production-Readiness". Branch `programme-03-payments-finance`,
HEAD `e56f842` (= `origin/main`), on top of the uncommitted Programme 08 work (63 paths before this work order). Nothing committed,
pushed, deployed or migrated.

## 1. What the code did, compared with the work order

| Topic | Work order says | Code did (before this work) | Outcome |
|---|---|---|---|
| Team / downline | Remove team commission (incl. 5 %) | 5 % to the referrer's sponsor on every sale | **Retired** (§2) |
| 30 % | "Direct-purchase benefit" on a HomeGenie's OWN eligible purchases | 30 % to the HomeGenie whose LINK produced the sale; own purchases earn nothing (owner rule, Phase 3B.1) | **Unchanged — OD-ALIGN-01** |
| 10 % | Referral commission to the HomeGenie whose link the customer used | 10 % to the person who INVITED the selling HomeGenie (sponsor) | **Unchanged — OD-ALIGN-01** |
| ₹2,500 | "Purchasing at least ₹2,500 in qualifying products" | ONE order ≥ ₹2,500 before GST, paid / COD collected, not cancelled / refunded, admin approval (owner rule, Phase 3B.1) | Kept, explained; **OD-ALIGN-02** confirms single vs cumulative |
| Referral winner | First PURCHASE through a link wins, continues for future transactions | OD-P08-01 (approved 2026-12-08): first valid LINK OPENED wins for 15 days | Kept; **OD-ALIGN-05** asks two precise cases |
| Milestones | Individual only, no team | Monthly badges on own link sales (Bronze / Silver / Gold / Diamond), recognition only | Already individual; **OD-ALIGN-07** confirms labels / thresholds |
| Rewards | Catalogue + redemption | None exists (points = commission, 1 point = ₹1, withdrawable) | Honest "no catalogue" notice; **OD-ALIGN-06** |
| Customer → HomeGenie | Any user qualifies by buying ₹2,500 | Account type chosen at registration; customers cannot be activated | **OD-ALIGN-04** |

Changing who earns the 30 % and the 10 % would change who is paid what on every order — a protected financial rule — and the work order
also says to preserve them. The two descriptions cannot both hold, so nothing was changed and the owner is asked (OD-ALIGN-01).
All user-facing copy and the Learn page describe what the code actually does.

## 2. Team commission retired (explicit owner instruction)
- `commission._freeze_plan` decides direct + referral only. The team member is never looked up; `commission_team_pct` is never read.
- `PUT /api/admin/settings`: `commission_team_pct` can only be 0 (any other value → 422); re-sending the stored value is a no-op. Default
  for new installs 0. Public settings and the dashboard API publish `team_commission: "retired"` instead of a rate.
- **History kept, nothing rewritten.** A legacy `COMMISSION_TEAM` record (and a plan frozen before the retirement) stays as it is. The
  points cron skips it (it reports `legacy_team_held`), "release now" refuses it (409), refunds still reverse it (`HG_COMMISSION_TYPES`).
  Released team points already in wallets are untouched. What happens to the held ones: **OD-ALIGN-03**.
- UI: team tile and team rate removed from the dashboard and Admin → Settings; an earlier team amount is shown separately with a plain
  explanation; the statement labels such rows "Team (retired, earlier record)"; landing "30% · 10% · 5% Team" and "Attractive Earnings"
  replaced; the journey no longer counts sign-ups (step 4 = a sale through a product link). A dead comment describing a 9-level
  "positional team sales matrix" (never implemented) was removed from `shop_routes.py`.
- Ordinary invitations (the separate registration link, earns nothing) and product-link sharing are kept.

## 3. Activation explained (read-only)
- `GET /api/me/homegenie-activation`: the rule, the member's state (`no_qualifying_order`, `order_in_progress`, `awaiting_review`,
  `active`, or `not_applicable` for customers / staff), and the member's own orders of ₹2,500+ with the reason each does or does not
  count. No cumulative progress is shown (orders are never added together).
- `POST /api/me/homegenie-activation/check`: this cart's value before GST using the order's own GST arithmetic, whether it meets ₹2,500
  and how much is missing. Writes nothing.
- UI: activation card (dashboard, Share products, Learn), cart note, journey / FAQ / pending-banner text now state the ₹2,500 single
  order and that creating an account gives no HomeGenie benefits.

## 4. Marketing Studio and coupons
- Founder directions recorded on OD-P08-02: commission on the pre-discount price (decided, `COMMISSION_BASE_WITH_COUPON`), sharing only
  after publish + explicit admin permission (implemented), single-use = once per customer (implemented), full refund gives a used coupon
  back if its rules allow and an exchange keeps it (prepared in the ledger, `restore_after_refund`, not called; partial refunds open).
- New: `POST /api/admin/marketing/campaigns/{id}/sharing` (super_admin / admin, reason, version check, audited, campaign history;
  published / paused only; never a coupon campaign while checkout is disabled; ending or returning to draft clears it) and
  `GET /api/homegenie/promotions` (active HomeGenies only; no money, no personal data; coupon campaigns withheld).
- Admin screen: single-use checkbox no longer forces a total limit of 1; a funding note ("not decided"); a HomeGenie sharing section.
- **Coupon checkout stays DISABLED** (`COUPON_CHECKOUT_ENABLED = False`): an order with a coupon is still refused (409) before anything
  is reserved. Open: (a) who funds admin coupons, (c) vendor settlement, (d) GST (tax adviser), partial refunds.
- Not built: vendor-proposed, vendor-funded promotions (needs the (a) / (c) economics) — AL-R7.

## 5. HomeGenie panel, Learn page, rewards
- Share products: Promotions tab; "What the amounts mean" (pending / released / reversed in plain words); a Learn link; the activation
  card for non-active members; share dialog wording for promotions.
- "Share & Sell" banners and the quick action now open Share products (they opened the registration-invite page).
- Learn (`/app/learn`, English and Hindi): shopping, activation, how commission works (live rates), product links, the 15-day rule,
  points, monthly badges (live thresholds), rewards (none yet), tips and support. No video links.
- Rewards: a notice that no catalogue exists; no item, value or promise shown.

## 6. Production-readiness notes (found, not changed — outside this work order or needing a decision)
- O20: the remaining sponsor-based 10 % may fall under the Consumer Protection (Direct Selling) Rules 2021 — legal review (OD-ALIGN-01).
- Badges count `payment_status == "paid"` orders by creation month; a refunded order drops out, a partially refunded one counts in full
  (recognition only, no money) — note for OD-ALIGN-07.
- `/api/me/homegenie-activation` reads the member's orders with `subtotal_paise ≥ 250000`; legacy orders without `subtotal_paise` are
  not listed — the same limitation as the admin candidate list.

## 7. Tests (all run on 2026-12-10 against the isolated test MongoDB; nothing touched production)
- New `tests/test_product_alignment.py`: 7 passed. Extended `tests/test_programme08_marketing.py`: 36 passed (3 new, the single-use test
  rewritten for "once per customer").
- Existing suites that expected a third (team) commission were updated to expect two and to assert that the team member gets NO record
  and NO balance (no assertion was removed or loosened; the funding / residual numbers follow the 30 % + 10 % plan):
  `test_crash_safe_distribution`, `test_commission_model`, `test_activation`, `test_role_eligibility_wallets`, `test_money_exact`,
  `test_admin_governance_batch2`, `test_refunds_and_retention`, `test_crash_safe_finance`, `test_cod_safeguards`,
  `test_manual_money_controls`.
- First full backend regression: 92 suites, 2,000 passed, 42 failed — all 42 in the last three suites above (still expecting the team
  record); after the update they pass (16, 30, 47). **Final full regression on the finished code: 92 suites, 2,042 passed, 0 failed,
  0 skipped** (previous baseline 91 suites / 2,032).
- Live-server suites: 96 passed, 6 skipped (same as before; the skips are the existing environment-dependent ones).
- Frontend: lint 0 errors (4 warnings in untouched vendored files); unit tests 89 / 89 (80 + 9 new in `ActivationCard.test.js`);
  CI production build compiled.
- Browser (production build + throwaway API and database, strict capture of console errors / warnings, page errors, failed requests,
  HTTP >= 400): **30 / 30 checks, 0 unexpected events**, desktop 1366×900 and mobile 390×844 — inactive HomeGenie (no order; paid
  ₹3,000 order awaiting review), customer, admin, active HomeGenie; English and Hindi. A first run had 2 failures and 18 aborted
  requests, all caused by the check script itself (reading a tab before it loaded; navigating before requests finished); the script
  was fixed to wait, nothing was filtered. Servers stopped, throwaway database dropped.
- pyflakes: no new warnings in the changed backend files (the remaining ones exist at HEAD).

## 8. Migrations
None prepared, none executed. No new collection, field backfill or index. Production stores `commission_team_pct = 5`; the code
no longer reads it, and an admin may set it to 0 for tidiness (runbook, "Product alignment"). Legacy team commission records are left
exactly as they are.

## 9. Open decisions (owner / tax adviser / legal)
| Id | Question | Until answered |
|---|---|---|
| OD-ALIGN-01 | Who earns the 30 % and the 10 % (own purchases vs link sales; link HomeGenie vs sponsor) | Code unchanged; copy describes the code |
| OD-ALIGN-02 | ₹2,500 = one order (implemented) or cumulative | One order, explained as such |
| OD-ALIGN-03 | Pending legacy team commission: pay, cancel (audited) or keep held | Held |
| OD-ALIGN-04 | Can a customer account become a HomeGenie | No switch |
| OD-ALIGN-05 | Referral winner: case (A) first link opened wins over a later first purchase via another link; case (B) no attribution after 15 days | As OD-P08-01 |
| OD-ALIGN-06 | Rewards catalogue, points, fulfilment, tax | "No catalogue" notice |
| OD-ALIGN-07 | Badge labels / thresholds, no reward attached | As implemented |
| OD-P08-02 (a), (c), (d), partial refunds | Who funds admin coupons; vendor settlement; GST (tax adviser); coupon on partial refund | Coupon checkout disabled |
| O20 | Direct Selling Rules 2021 review of the sponsor-based 10 % | — |

## 10. Recommended next step
The owner answers OD-ALIGN-01 first (it decides the earnings model the rest depends on), then OD-ALIGN-03 and OD-ALIGN-05; then review
and approve this change set for commit. Coupon checkout stays off until OD-P08-02 (a), (c), (d) are answered and the tax adviser has
confirmed the GST treatment.
