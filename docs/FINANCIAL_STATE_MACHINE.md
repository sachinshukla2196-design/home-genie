# HOME GENIES — Financial state machine (as built, Batch 12; updated through Programme 03-F, 2026-12-04)

All amounts are integer paise. Customer money, vendor money (`vendor_ledger`) and HomeGenie commissions (`commissions`,
`wallets`, `wallet_transactions`) are separate collections and code paths.

## Order payment
```
online:  pending ──(gateway capture / webhook, verified amount)──▶ paid
         pending ──upi-claim──▶ claimed ──finance confirm (finance roles)──▶ paid
                                 claimed ──24 h (configurable)──▶ claim_expired (order cancelled, stock released once)
                                 claimed ──finance reject──▶ pending
cod:     cod_pending ──cash confirmed (admin / super_admin: D-03 open)──▶ paid
         cod_pending ──amount ≠ expected or manual evidence──▶ cod_discrepancy ──independent finance review──▶ paid
paid ──refund cases confirmed──▶ partially_refunded ──▶ refunded
```
**Refund obligations at the transition (Programme 03-B).** A cancellation of a paid order writes `refund_due_cancel` in the same
conditional update that cancels it (customer and admin; the claim is pinned to the payment state read) → one `cancel:<order>` refund
case → marker cleared. A payment claimed on an already-cancelled order writes `late_payment_due` (leased) in the same update that marks
it paid → the unchanged rule: expiry-cancelled + stock available → restored (earns); otherwise `needs_refund` → one `late:<order>`
case → marker cleared. Interrupted steps are finished by the obligation sweep / `repair_late_payments`; recording an obligation never
executes a refund.

Expected COD cash = order total − goods a vendor did not supply (C-8).
**COD writes are conditional (Programme 03-C).** The collection (`cod_pending → paid`), the hold (`cod_pending → cod_discrepancy`)
and the resolution (`cod_discrepancy → paid`) each apply only while the order is still in that payment state, is not cancelled /
refunded, and has the same supplied / not-supplied vendor split as when the amount was computed; otherwise nothing is written and
the request is answered from the order as it is then (409 on a cancellation or a changed split, "already" on a duplicate). A
resolution is checked against the amount due at resolution time. A cancelled order is never newly resolved as a COD collection;
cash reported on a cancelled held order is owner decision P03C-OD-01. A vendor rejection is pinned to the payment state it read.
**Refund reservations (Programme 03-E).** Every refund case first reserves its amount on the order (`refund_holds`, compare-and-set);
`refunded + reservations ≤ refundable` (COD: cash collected) always. A confirmed booking turns its reservation into refunded money in
the same update; closing or lowering a case releases / shrinks it. **Before COD cash (Programme 03-F, owner-approved P03E-R06):** on a
COD order whose cash is not yet confirmed a case is opened and tracked (`awaiting_cash`) but reserves ₹0 (hold `amount_paise` 0,
`requested_paise` kept). `awaiting (₹0) ──cash confirmed (paid / partially_refunded / refunded)──▶ active (min(requested, room left in
the cash collected))` and the case is lowered to that amount; never collected ⇒ stays ₹0 and cannot be initiated (03-D). Expected cash
is never refundable money, a sale, vendor payable, commission, settlement or revenue. Non-COD orders are unchanged. **COD hold on a cancelled order (approved Option C):**
`cancelled · cod_discrepancy` ──finance close (≠ reporter, evidence)──▶ 0: `closed_not_collected` (cash-due, nothing owed) | X:
`paid` + X recorded + `refund_due_cancel` → one `cancel:` case for X; never a sale. **Excess cash (approved Option A):**
`cod_discrepancy` ──`confirm_excess`──▶ `paid` with cash X, due D (sales basis), excess X−D owed back (`codexcess:` case).
**Refund state (Programme 03-D).** An order shows `refunded` only after its money was returned through the refund flow
(`payment_status: refunded`); an unpaid order is cancelled, never "refunded". Refunded money is recorded only by a confirmed
refund case's exact booking, conditional on a money-in payment state and capped at the money received (COD: the cash collected).
A refund case may be recorded before the order's payment is (a return on a COD order whose cash is unconfirmed), but it cannot be initiated until the payment is recorded. A vendor group
returned to origin never receives a new sale. A second gateway capture is flagged as a duplicate
payment (`duplicate_payments[].status: refund_due → refunded`), never applied.

## Delivery (the anchor of every payout clock)
Per vendor fulfilment: `new → accepted → packed → dispatched → delivered` (or `rejected` / `cancelled` / `delivery_failed` →
`returned_to_origin`). Each step needs its staff permission. The order is `delivered` when every vendor group is finished
(delivered, or ended without supplying) and at least one delivered. Admin status changes on vendor goods, COD cash confirmation
and steps on a cancelled order **do not** create a delivery (C-5). Platform-own goods (no vendor fulfilment) use the order record.

## Payout eligibility (`eligibility.payout_block`) — one rule for both money systems
Payable when: not cancelled · payment `paid` / `partially_refunded` · no refund obligation · no duplicate payment awaiting refund ·
delivered (per vendor for settlement, whole order for commission) · the longer of the return window and the commission hold has
passed · no open return / refund case. COD commission additionally needs proven collection (C-10: partly refunded still counts).

## HomeGenie commission
`PENDING ──eligible (cron or finance release)──▶ RELEASED` · refund events claw back proportionally on the goods value (C-11) →
`PARTIALLY_REVERSED` / `REVERSED`. Base = taxable subtotal of supplied goods (C-8). Percentages 30 / 10 (S-7). **Team 5 % RETIRED
2026-12-10** (owner instruction): no new `COMMISSION_TEAM` record is created. A legacy one stays `PENDING` / `PARTIALLY_REVERSED`
(refunds still reverse it) and is never moved to `RELEASED` by the cron or by "release now" (409) until OD-ALIGN-03 is answered.

## Vendor ledger
`SALE_COLLECTED` (+) on payment · `COMMISSION` (−, per approved agreement) · `REFUND` (− share of each refund) · `SALE_REVERSAL`
(− what is still attributed after earlier refunds, C-6) · `ADJUSTMENT` (maker-checker) · `SETTLEMENT_PAID` (−). Entries are
append-only with unique `source_key`; `reconcile_ledger` rebuilds anything missing.

## Settlement
`requested (creator) ──approve (≠ creator)──▶ approved ──mark paid (≠ approver; ≤ eligible money)──▶ paid` or `rejected` /
`failed`. One open settlement per vendor (unique partial index). Creator = payer allowed today (D-02 open).
**Balance pin (Programme 03-F, P03E-R09):** `approved ──conditional paid claim──▶ paid` is followed by a fresh balance read; if the
settlement no longer fits (`> min(pending, available)`) the claim is undone (`paid ──undo, same payer──▶ approved`), audited
(`settlement_pay_refused`) and the payer is told nothing was recorded; the ledger entry is posted only after the re-check.

## Refund case
`awaiting_review ──initiate (maker; recorded in initiators)──▶ initiated ──confirm (finance, not any initiator)──▶ confirmed ──▶ resolved`;
`initiated ──fail──▶ failed ──retry (initiator preserved)──▶ initiated`. The admin "Refund" button is the maker step (C-4).
**Close without refund (write-off; owner-approved P0-02, 2026-12-05):** from `awaiting_review` / `initiated` / `failed`, "resolve" only
REQUESTS it (`financial_approvals` kind `refund_writeoff`, one waiting request per case); a different finance admin approves it and only
then `──▶ resolved (outcome no_refund, writeoff{requested_by, approved_by, approval_id})` by compare-and-set on the case's state and
amount; a case that moved on meanwhile is left alone (the approval fails). Closing a `confirmed` case stays one finance step
(outcome `refunded`).
**Lowering the amount (owner-approved P03DC-OD-01 (e), 2026-12-07):** never a transition and never one person. From `awaiting_review`
/ `failed`, "reduce" (or "initiate" / "retry" / the admin order refund below the case amount) by super_admin / accounts_admin with a
meaningful reason only REQUESTS it (`financial_approvals` kind `refund_reduction`, bound to the case's status, amount and last update;
one waiting request per case). The case, its status and its reservation stay at the original amount. A different finance admin approves
it; only then, by compare-and-set on that exact state, `amount_paise` becomes the approved amount, `original_amount_paise` keeps the
first amount and `amount_changes` gets {from, to, requested_by, approved_by, reason, requested_at, approved_at, approval_id}; the
reservation then shrinks to it. A case that moved on meanwhile is left alone (the approval fails). The case is then started at the
approved amount (by any admin role, as before). The reduced part is a partial write-off (reconciliation `partial_writeoff_*`).
**Re-opened obligation (owner-approved P03B-OD-02):** an obligation (G1 `cancel:`, late `late:`, G2 `vreject:` / `rto:`) that other open
cases covered records that coverage on the order (`refund_coverage`); when a covering case reaches `resolved / no_refund`, ONE case
`reopen:<obligation key>:<closed case id>` (the obligation's kind, `reopen{…}` details) opens in `awaiting_review` for
min(coverage not yet re-opened, closed case amount, refundable − open cases), reserved like every case. Paid covering cases re-open
nothing; writing off the obligation's own case re-opens nothing.

## Maker-checker (wallet credit, vendor adjustment, refund write-off, refund reduction, duplicate payment refunded)
`pending ──approve (finance, ≠ maker; CAS)──▶ approving ──executor (idempotent key)──▶ approved` / `failed`; `pending ──reject──▶
rejected`. An `approving` claim older than 5 minutes can be taken over by another finance admin (never the maker) (C-18).
A transient refusal by the executor (429 / 503 / 504) returns `approving ──▶ pending` (same checker, `last_error`, attempt count) so it
can be approved again; the executors are keyed, so a retry never repeats money (Programme 03-F, P03-A07).

## Withdrawal
`requested ──approve (finance; KYC verified now)──▶ approved ──mark paid (≠ approver; KYC verified now; reference)──▶ paid`, or
`rejected` (reservation returned) (C-13).

## Programme 08 (2026-12-08, uncommitted) — marketing states (no money moves here)
**Campaign** (`marketing_campaigns.status`): `draft ──submit──▶ in_review ──approve (≠ creator / submitter / last editor; finance role when
a coupon is attached; bound to the reviewed version)──▶ approved ──publish──▶ published ⇄ paused (pause needs a reason) ; approved /
published / paused ──end (reason)──▶ ended`; `in_review ──reject (reason)──▶ draft`; `in_review / approved ──withdraw──▶ draft` (needs
approval again). Only a draft is editable; every edit bumps `version`; every transition is a compare-and-set on (status, version). Shown
state adds the clock: published + before start = `scheduled`, inside the window = `live`, after the end = `expired`. A coupon code is
locked (`coupon_lock`, unique) while its campaign is approved / published / paused.
**Coupon checkout: DISABLED** (`COUPON_CHECKOUT_ENABLED = False`; OD-P08-02 (a)–(f) open): an order that carries a coupon is refused (409)
before anything is reserved, held, attributed or charged; no discount enters any money state.
**Coupon usage ledger** (`coupon_redemptions`, one record per campaign + order; ready, NOT called by any order path):
`hold` (takes a per-customer then a total slot by conditional increment; never above the limits; idempotent) → `held` (expires after the
unpaid-order window) ; `held ──confirm (order completed)──▶ redeemed` (the ONLY state that uses the coupon) ; `held ──release (cancelled /
failed)──▶ released` ; `held ──hold expired, swept──▶ expired` (abandoned checkout). Released / expired give both slots back exactly once
(compare-and-set). A late confirm of a lapsed hold succeeds only if a slot is free. `redeemed` is never given back by the ledger (what a
refund does to a used coupon is OD-P08-02 (e)). **2026-12-10 (founder directions):** `redeemed ──full refund / cancellation after
completion──▶ restored` (`restore_after_refund`, prepared, not called; gives both slots back exactly once; a partial refund is still
open; an exchange keeps the coupon used). Single-use coupon = per-customer limit 1 (once per customer); the total limit is separate.
**HomeGenie sharing of a campaign:** `homegenie_sharing` false ──allow (super_admin / admin, reason, only when published / paused, never
for a coupon campaign while checkout is disabled)──▶ true ──stop──▶ false; ending or returning the campaign to draft resets it to false.
**HomeGenie attribution: purchase winner (founder work order 2026-12-10; replaces OD-P08-01, in force, uncommitted).** Each valid opening
is saved on the account in `attribution_candidates` (`_id` = hash of customer + code + click time; one row per opening). It counts for 15
days from its own click, and a later link never resets an earlier one:
`attribution_candidates (opened) ──order placed within 15 d, link active, HomeGenie active, not the buyer──▶ order candidate`.
The candidate is the most recently opened opening that still counts (OD-ATTR-05).
`referral_winners (none) ──first PAID order with a candidate (decided inside the commission decision)──▶ winner [_id = customer id, unique]`.
The winner is permanent: later orders follow it whatever links are opened (OD-ATTR-02). If the winner is inactive, the order earns
nothing for anyone. A refund does not unlock the winner (OD-ATTR-03). Unpaid, failed or cancelled orders never create a winner.
Concurrent payments produce one winner (insert on the unique `_id`; the loser reads the existing winner).
**v2 commission rows per order:** `HG_PURCHASE_BENEFIT` (buyer, 30 %) and `HG_LINK_COMMISSION` (winner, 10 %). Each follows
`pending ──released (delivered + window, no open case)──▶ available`, with a proportional reversal per refund event. v1 rows (`COMMISSION_DIRECT`,
`COMMISSION_REFERRAL`) keep their states; `COMMISSION_TEAM` is held (OD-ALIGN-03).
**Reward redemption (`REWARD_REDEMPTION` ledger rows):** `reserving ──points held (available → pending, op reward_hold:<id>) + stock claimed──▶
requested ──approve (finance)──▶ approved ──fulfil (a different finance admin; op reward_used:<id>)──▶ fulfilled`. Then
`requested ──cancel (member)──▶ cancelled`, and `requested | approved ──reject (finance)──▶ rejected`; cancel and reject return the points
(op reward_returned:<id>) and the stock exactly once. Redemption is OFF unless a super admin switches it on (OD-ALIGN-06).
**Earlier rule, kept for history — HomeGenie attribution (OD-P08-01, owner-approved 2026-12-08, superseded 2026-12-10).** Opening a valid link (active HomeGenie, not the visitor) issues a
signed referral token with the server's click time. `customer_attributions` (one ACTIVE per customer, unique index):
`(none) ──claim at sign-in, or first order, with a token opened < 15 days ago──▶ active [first_valid_at = click, holds_until = click + 15 d]
──holds_until passed──▶ expired`. While active, later tokens never replace it and nothing moves `holds_until`. Each order placed before
`holds_until` is attributed (`orders.seller_user_id`) if the HomeGenie is active now and is not the buyer; otherwise it carries
`marketing.not_earning` and nobody earns. A token opened before the end of an earlier window is refused after it (`superseded`).
Orders are listed on the record (`$addToSet`, idempotent). Commission, release and reversal are unchanged and act per order.
**Commission** is unchanged: the existing engine credits PENDING on payment, releases after delivery + the return window, and reverses on
refunds (idempotent per refund event). Demo catalogue items cannot be ordered, so they never reach any money state.
