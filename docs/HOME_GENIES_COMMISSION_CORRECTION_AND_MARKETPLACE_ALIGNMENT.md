# HOME GENIES — Commission correction, marketplace alignment, Marketing Studio, demo catalogue

Founder work order of 2026-12-10 ("Master Architect & Autonomous Builder"). Branch `programme-03-payments-finance`. This work is
**uncommitted**. Nothing has been deployed, no production migration has run and no production data was touched.

This document is the architecture reference for the changes. Owner decisions are in
[HOME_GENIES_OWNER_DECISION_REGISTER.md](HOME_GENIES_OWNER_DECISION_REGISTER.md), in the section "Commission correction and
purchase-winner attribution".

---

## 1. The business model as implemented

| Rule | Implemented as |
|---|---|
| Not MLM. Inviting someone earns nothing. | No inviter, sponsor, team or downline is looked up for any new order. `COMMISSION_TEAM` is never created. A v1 `COMMISSION_REFERRAL` (10 % to the inviter) is never created for a v2 order. |
| Activation | One paid order of at least ₹2,500 **before GST**, then admin approval. This is unchanged and was owner-approved in Phase 3B.1. |
| 30 % direct-purchase benefit | `HG_PURCHASE_BENEFIT`, paid to the **buyer**, only when the buyer is an active HomeGenie (role `distributor`, status `green`). The buyer must be active both when the order is placed (`orders.hg_benefit_at_order`) and when payment is confirmed. The purchase that activates a member does not earn it. |
| 10 % referral commission | `HG_LINK_COMMISSION`, paid to the HomeGenie who wins the customer through a product link (section 2). It is never paid on a self-referral. |
| Both on one order | When an active HomeGenie buys through another active HomeGenie's link, both rules apply independently: 30 % to the buyer and 10 % to the link owner. See OD-ATTR-01. |
| Base | The product price before GST (`order.subtotal`; `commission_base_paise` when some goods were never supplied). This base is unchanged. |
| Lifecycle | Credited as PENDING when paid, released after delivery plus the return window, reversed on refunds. The ledger, wallet, release job and reversal code are the same as before. |
| Points | 1 HomeGenie Point = `point_value` rupees. The existing setting defaults to 1. Points are always shown as points, never as cash. |

### 1.1 Cutover: which rule an order follows

Each order carries `commission_model: "v2"`, written when the order is created. An order without it was placed under v1 and keeps
v1 for life:

- `COMMISSION_DIRECT`: 30 % to the link HomeGenie.
- `COMMISSION_REFERRAL`: 10 % to that HomeGenie's inviter.

Earlier records are never rewritten. The engine labels them as "earlier rule", and so do the statements, the Studio and the
dashboard. The cutover itself is OD-ATTR-04.

### 1.2 Order → ledger → wallet → release (v2)

1. `POST /api/orders` stores:
   - `commission_model: "v2"`;
   - `hg_benefit_at_order`: whether the buyer is active now;
   - the attribution candidate resolved from the signed referral token (or from the customer's saved openings).
2. The payment is confirmed through any path (gateway, Razorpay webhook, admin UPI, admin manual, COD collection or COD discrepancy
   resolution). Every path runs `order_completion.complete_paid_order`, which calls `commission.distribute_sale_commissions`.
3. `distribute_sale_commissions` freezes a **commission plan** (`commission_plans`, `_id` = order id):
   - The benefit row is included only if the buyer is eligible at order time and now.
   - The link row is included only if `homegenie_sharing.settle_referral_winner` returns an active winner other than the buyer.
4. Each plan item is credited once:
   - `db.commissions` row id `dist:<order>:<TYPE>`;
   - `wallet_transactions` row with a unique `op_key`;
   - a wallet move keyed in `wallets.applied_ops`.

   A crash at any point is finished by a retry of the same payment or by `repair_incomplete_completions`. A retry never adds a
   second effect.
5. `release_due_points` moves PENDING → AVAILABLE after `payout_block(order)` clears: delivered, past the returns-policy window,
   and no open return or refund.
6. Refunds reverse each row in proportion, exactly once per refund event (`reversal_records`).

Tests:

- [test_commission_v2.py](../backend/tests/test_commission_v2.py): 21 tests.
- The v1→v2 assertions in the Programme 01, lifecycle-race, money-exact, refund-control and payout suites were updated. Each
  now requires exactly one row of each kind, both wallets reconciled, and each row reversed exactly once.

## 2. Purchase-winner attribution

Code: `backend/homegenie_sharing.py` and `frontend/src/lib/sellerRef.js`.

1. **Opening a valid link.** A valid link is `/s/<code>`, or a legacy `?ref=HG…` link of an active HomeGenie who is not the visitor.
   - The server returns an HMAC-signed token carrying the code and the server's own clock time.
   - Once the customer is signed in, the opening is saved to `attribution_candidates`. The `_id` is a hash of (customer, code,
     opened_at), so the same opening is stored only once.
   - Claim answers:
     - `recorded`
     - `already_recorded`
     - `has_winner`
     - `none`
     - `invalid`
     - `expired`
     - `revoked`
     - `self`

     A `recorded` answer also returns `counts_until`.
2. **Each opening counts for 15 days from its own click.** A later link never resets an earlier one. The browser keeps the latest
   valid token, and an expired token never replaces a valid one.
3. **Opening a link awards nothing.** An order is "made through" the most recently opened link that still counts:
   - within its 15 days;
   - the link is not revoked;
   - the HomeGenie is active;
   - the HomeGenie is not the buyer.
4. **The first PAID purchase through a valid link decides the winner.**
   - The winner is stored in `referral_winners`, with `_id` = customer id. There is one per customer by construction, so two
     purchases paid at the same moment cannot both win.
   - The winner is decided inside the commission decision when payment is confirmed. Failed, unpaid or cancelled orders never
     decide it.
5. **After that the winner keeps the customer** for later purchases, whatever links are opened. No end date is set (OD-ATTR-02).
6. **If the winner stops being active**, those orders earn nothing, and the commission is never passed to anyone else. The order
   is also not stamped with an inactive seller.
7. **A refund does not unlock the winner** (OD-ATTR-03).
8. **Self-referral is refused at every step.** Forged or edited tokens are ignored, and a bare code without a token attributes
   nothing.

Privacy: HomeGenies see counts, order states and money. They never see a customer's name, mobile number or e-mail address. The
customer first name that the earlier earnings view showed has been removed.

Tests: `test_programme08_marketing.py` (36). It covers:

- the 15-day boundary;
- a later link never resetting the window;
- concurrent claims, orders and payments producing one winner;
- an inactive HomeGenie;
- legacy ref parity;
- reversal once.

`sellerRef.test.js` covers the browser side.

## 3. Points, milestones and rewards

- **Points summary.** `GET /api/points/summary`, HomeGenies only (others get 403). Fields:
  - available
  - pending
  - released
  - reversed
  - redeemed (fulfilled reward requests)
  - set aside for rewards
  - set aside for withdrawals
  - withdrawn (paid withdrawals only)
  - by kind
  - history

  Every figure is in points (paise ÷ `point_value_paise`). Nothing is shown as cash.
- **Milestones.** These are the existing badges (`badges.py`): monthly, individual, on paid sales through the member's own links,
  with admin-editable thresholds. They are recognition only. No threshold, bonus or reward was invented (OD-ALIGN-07 stays open).
- **Rewards.** Code: `backend/rewards.py`, [RewardsCatalogue.js](../frontend/src/components/RewardsCatalogue.js) and
  [AdminRewards.js](../frontend/src/pages/admin/AdminRewards.js).
  - Admins enter every item and its points price.
  - Item states: `draft`, `planned` (shown, never redeemable), `available` and `unavailable`.
  - Only a finance admin (`super_admin` or `accounts_admin`) who did not last edit an item can make it available.
  - **Redemption is OFF by default** (`rewards_redemption_enabled`). Only a super admin can switch it, and must give a reason.
    Tax on rewards (194R), delivery obligations and fulfilment are open (OD-ALIGN-06).
  - Redemption flow: request → approve → fulfil, by a different admin from the approver. Reject and cancel return the points and
    stock.
  - Safety: points are held with a conditional wallet update (`reward_hold:<id>`), and stock is claimed once per redemption. One
    `REWARD_REDEMPTION` ledger row is written per move. The id is derived from the member's idempotency key, so a retry is the
    same request.
  - With no catalogue, members see an empty state. No delivery date or availability is promised.

## 4. Marketing Studio: vendor proposals, admin coupons, HomeGenie sharing

- **Vendor proposals.** Code: `backend/vendor_promotions.py`, [VendorPromotions.js](../frontend/src/pages/vendor/VendorPromotions.js)
  and [AdminVendorPromotions.js](../frontend/src/pages/admin/AdminVendorPromotions.js).
  - Proposals come from the vendor owner only, for the vendor's own approved products or one category it sells in.
  - The proposal holds the discount (percent with an optional cap, or flat) and the vendor's funding share.
  - The terms are frozen by a hash on submit. Approval is bound to that version, and nobody at HOME GENIES can edit the financial
    terms.
  - Approval needs `super_admin` or `accounts_admin` and a reason. Reject and "changes requested" need a reason, and
    `admin` may also take those two actions.
  - An approved proposal becomes **one** campaign draft. The draft then goes through the normal maker-checker approval and
    publishing.
- **Admin coupons.** These are unchanged from Programme 08: admin-created, no stacking, single-use means once per customer.
- **Coupon checkout stays disabled.** `marketing_studio.COUPON_CHECKOUT_ENABLED = False`. An order carrying a coupon is refused,
  and no vendor discount is applied at checkout (OD-P08-02 (a), (c), (d) and partial refunds remain open).
- **HomeGenie sharing.** A campaign is shared only after it is published **and** an admin explicitly enables sharing with a reason.
  A coupon campaign cannot be opened for sharing while checkout is disabled.

## 5. HomeGenie panel (sections A–H)

The dashboard for a HomeGenie account
([Dashboard.js](../frontend/src/pages/Dashboard.js), [HomeGeniePanel.js](../frontend/src/components/HomeGeniePanel.js)) has a
sticky section navigation and these sections:

| Section | Contents |
|---|---|
| A. Status & benefits | Activation state, both rules, and the "no team commission" statement. |
| B. My purchase benefit | `HG_PURCHASE_BENEFIT` rows from the commission statement. |
| C. Share & earn | Links, tracked visits and the referral commission (HomeGeniePerformance). |
| D. My promotions | Published campaigns with sharing enabled. |
| E. My points | The points summary. |
| F. My milestones | The badges. |
| G. My rewards | Catalogue state and the member's requests. |
| H. Learn | Links to the tutorials. |

All panel text is in English and Hindi (1,068 keys in each language; parity is tested). The Studio has `?tab=` deep links and
shows earnings in points.

**Learn** ([Learn.js](../frontend/src/pages/Learn.js)) has 13 tutorials in English and Hindi:

1. welcome
2. user vs HomeGenie
3. activation
4. benefit
5. start
6. links
7. sharing
8. referral
9. tracking
10. points
11. badges
12. rewards
13. tips

There are no video links, no play buttons and no team topics.

## 6. Demo catalogue and demo environment: seeding guide

- **Products.** 23 illustrative products in the four pillars:

  | Pillar | Products |
  |---|---|
  | Sarees | 5 |
  | Fashion Products | 6 |
  | Makeup, Beauty & Skincare | 6 |
  | Household Essentials | 6 |

  Each uses an existing catalogue-template subcategory and has its **own** image: `frontend/public/demo/products/<slug>.webp`, 23
  files, about 328 KB in total. The images are original illustrations drawn for this project from SVG sources in
  `frontend/demo-assets/products/`. They are not photographs and not hotlinked, and no licence claim is made.
- **Demo vendor.** The products are sold by an isolated demo vendor, "HOME GENIES Demo Catalogue (illustrative)":
  - the brand is "HOME GENIES Demo";
  - every description carries "Illustrative demo product. Not a live listing; no real supplier is implied.";
  - no medical, therapeutic or guaranteed-result claims are made.
- **Running it.** `python scripts/demo_environment.py seed`, then `cleanup` (a dry run) or `cleanup --apply`.
  - The script **refuses** to run unless `MONGO_URL` is the isolated local test MongoDB (`127.0.0.1:27018`) and `DB_NAME` ends
    in `_demo_test`.
  - Everything is created through the application's own API routes, in-process. No payment gateway is contacted and no message is
    sent.
  - Every document is tagged `is_demo: true` and `demo_batch_id`, so cleanup removes exactly that batch.
  - Re-seeding the same batch gives the same 23 products.
- **14 scenarios**, listed in the seed report (`demo_scenarios`):
  1. regular shopper
  2. not yet qualified
  3. qualifying purchase
  4. admin approval
  5. active HomeGenie's own purchase (30 %)
  6. product link
  7. customer opens the link
  8. purchase through the link
  9. 10 % referral commission
  10. promotion published
  11. sharing enabled
  12. HomeGenie shares it
  13. points and milestones
  14. rewards: two planned placeholders and one demo-only reward request

  The reward-redemption switch is turned on **in the demo database only**. The points prices of the planned placeholders are
  labelled as demo values, not decisions.
- **Earlier seeder repairs.** The seeder had drifted from rules added after it was written. Each fix follows the current rule:
  - the return-window changes now carry the D-05 reason;
  - UPI confirmation is done by a finance admin with the exact amount (FIN-01);
  - phase A opens the returns-policy window to 0 as well, because release eligibility follows it;
  - the paid vendor settlement opens and then restores that window around the settlement.
- **Tests.** [test_demo_catalogue.py](../backend/tests/test_demo_catalogue.py), 5 tests. It checks:
  - the guard refusals;
  - the 23 products, their images and categories;
  - the demo markers;
  - every scenario under v2;
  - idempotent re-seeding and complete cleanup.

## 7. Permissions added

| Endpoint | Who |
|---|---|
| `GET /api/points/summary` | HomeGenie (distributor) only |
| `GET /api/rewards/catalogue`, `POST /api/rewards/redeem`, `GET /api/rewards/redemptions`, `POST /api/rewards/redemptions/{id}/cancel` | Signed-in member. Redeeming also requires redemption to be switched on and the member to be an active HomeGenie. |
| `GET/POST/PUT /api/admin/rewards/items` | Create: `super_admin`, `admin`. Edit: those plus `accounts_admin`. Making an item available: `super_admin` or `accounts_admin`, and never the person who last edited it. |
| `POST /api/admin/rewards/redemption-switch` | `super_admin`, with a reason of at least 10 characters |
| `GET /api/admin/rewards/redemptions`, `POST …/{id}/action` | `super_admin`, `accounts_admin`. Fulfil must be done by someone other than the approver. |
| `GET/POST/PUT /api/vendor/promotions…` (create, edit, submit, withdraw) | Vendor owner only; staff are refused |
| `GET /api/admin/vendor-promotions` | Any admin |
| `POST /api/admin/vendor-promotions/{id}/decision` | Approve: `super_admin`, `accounts_admin`. Reject or request changes: those two plus `admin`. A reason is always required. |
| `POST /api/admin/vendor-promotions/{id}/campaign` | `super_admin`, `accounts_admin`, `admin` (draft only) |

## 8. Deployment notes (nothing was executed)

New collections, created on first write:

- `attribution_candidates`
- `referral_winners`
- `reward_items`
- `reward_redemptions`
- `vendor_promotion_proposals`

New indexes, applied by the existing `db_indexes.apply()` index step at start-up or by the index migration script (non-unique
ones are additive; the unique ones are on new, empty collections):

| Index | Unique |
|---|---|
| `attribution_candidates_customer_opened` | no |
| `referral_winners_hg` | no |
| `reward_items_id_unique` | yes |
| `reward_redemptions_id_unique` | yes |
| `reward_redemptions_user` | no |
| `reward_redemptions_status` | no |
| `vendor_promotion_proposals_id_unique` | yes |
| `vendor_promotion_proposals_vendor` | no |
| `vendor_promotion_proposals_status` | no |

No data migration is needed: v1 orders keep v1. Run the index step on staging first and confirm `money_guard` reports every area
OK. **No production migration has been run.**

## 9. Open items

The open decisions are OD-ATTR-01 … OD-ATTR-05 (new), plus OD-ALIGN-03, -04, -06 and -07 and OD-P08-02, which stay open. All are
in the decision register.

Engineering follow-ups are in [HOME_GENIES_REMAINING_WORK_REGISTER.md](HOME_GENIES_REMAINING_WORK_REGISTER.md), in the section
"Commission correction & alignment".
