# HOME GENIES — Programme 03-D: COD refund-state integrity, open-hold cancellation, excess cash, COD state audit

**Status (2026-11-30, pre-P03-F consolidation audit):** committed in `a3c6ded` and pushed to `main` on 2026-11-28 19:41 (owner instruction "commit and push into main"); statements below that say "uncommitted" describe the state when this report was written. Follow-up fixes from the consolidation audit are uncommitted pending owner approval (see `HOME_GENIES_PROGRAMME_03E_REPORT.md` §9).

**Programme 03-F note (2026-12-04, uncommitted):** under owner-approved P03E-R06 the F1 case opened before the cash now reserves ₹0 and is
counted as `liabilities_awaiting_cash` (informational) instead of being reported as `liability_without_money_in`; the one assertion of
`test_f1_…` that expected that report was changed accordingly (policy-driven; the refusal to start the refund before cash is unchanged and
still asserted). See `HOME_GENIES_PROGRAMME_03F_REPORT.md`.

Date: 2026-11-28 · Repository `/home/guru/Desktop/home-genie` · Branch **`programme-03-payments-finance`** @ `0d77886`
(= `main` = `origin/main` = `origin/programme-03-payments-finance`; no branch moved) · Working tree **uncommitted** (Programme 03-C
work preserved, 03-D added on top). Checkpoint: `~/home-genie-checkpoints/hg-20261128-1557-pre-p03d-full-worktree.tar.gz` (3,406
entries incl. `.git`; `frontend/node_modules` and `frontend/build` excluded as regenerable; **restore-tested**: extracted copy has HEAD
`0d77886`, the same 20 changed / untracked files, an identical working-tree diff and a clean `git fsck`). Isolated test MongoDB only.

Legend used below: **FIXED** = engineering defect corrected in this batch · **DECISION** = owner decision pending, no policy
implemented · **LIMITATION** = known, accepted for now · **EXISTING** = pre-existing defect not addressed here (registered).

## 1. Executive summary
- **FIXED — P03D-01 (= P03C-R04):** an admin could mark an unpaid COD order (cash due, or held for review) — or an unpaid online
  order — as `refunded`, recording a refund of money never received and, because it is not a cancellation, keeping the order's stock
  reserved. The status change now accepts `refunded` only when the money was actually returned through the refund flow
  (`payment_status: refunded`); the write stays conditional on the status and payment state read. As defence in depth the refund
  reservation (`_reserve_refund`, the one write that records refunded money) is now also conditional on a money-in payment state.
- **DECISION — P03C-OD-01 (open hold + cancellation):** analysed (§4). Recommendation **changed** from 03-C's "refuse cancellation":
  that option has a dead end (a hold whose cash was never actually received can be neither resolved — no zero / "not collected"
  resolution exists — nor cancelled). Recommended: **Option C**, a finance action that records the actual cash outcome on the
  cancelled order, after which the existing refund rule applies. Code unchanged in policy; the cancellation now puts the reported cash
  on record (audit + response) and the admin sees a warning.
- **DECISION — P03C-OD-02 (excess cash):** analysed (§5). Excess can never become a sale, vendor revenue, commission or
  settlement-eligible money today (refused, held, detected). Recommended: record the cash actually received and owe the excess back to
  the customer through a refund case. Important consequence found: the vendor-sale scaling would INFLATE sales if a collection above
  the amount due were ever recorded — the current refusal must stay until that is designed.
- **FIXED — independent review:** a refund that could be started for a COD return before the cash was recorded (High, F1); a vendor sale for goods
  returned to origin (F2); cash reported on a cancelled order left no amount (F3); the Refund action's cancellation not pinned (F6).
- **Reconciliation:** 9 new checks (refund state without basis, refund above money in, excess cash on a hold, sale / commission on
  goods not supplied, cash reported on a cancelled order, a report conflicting with the collection, stale audit marker) and two
  corrected (open promises vs what can actually be refunded; false positives). Read-only, proved by whole-database fingerprints.

## 2. P03D-01 — root cause
**Original code** (`admin_routes.update_order_status`, `0d77886`): `allowed` statuses include `refunded`; the only refund guard was
`if body.status == "refunded" and payment_status in (paid, partially_refunded): 400 "use the Refund action"`. Any other payment state
passed. **Actual defect:** `PUT /api/admin/orders/{id}/status {"status": "refunded"}` on a `cod_pending` / `cod_discrepancy` (or online
`pending`) order wrote `status: refunded` with no payment, no refund event and no case. It was not a cancellation, so no restock intent
was recorded either (stock stayed reserved). **Financial consequence:** reports and the order show a refund that never happened; a
held order's reported cash is hidden behind a "refunded" label; the order can never be cancelled afterwards ("a refunded order cannot be
re-opened"), so its reserved stock is stranded. Reproduced on the pre-03-D code: all three variants answered 200
(`test_unpaid_order_cannot_be_marked_refunded[...]`).

Every other writer of refund state was traced (§6): refund cases are opened only for paid orders (`settle_paid_cancellation`,
`settle_vendor_rejection` / RTO, late payment via `needs_refund`, returns, admin refund — all check `PAID_STATES` on read); refunded
money is recorded only by `reverse_order_financials → _reserve_refund` (read requires a money-in state; write keyed by event and
conditional on the refunded total); the gateway duplicate-capture refund only marks the duplicate record.

## 3. Refund-state architecture
```
payment_status:  pending / claimed / cod_pending / cod_discrepancy        (no money in)
                 paid ──refund booked (exact, keyed, capped at money in)──▶ partially_refunded ──▶ refunded
order status:    … ──cancel (pinned to payment state; G1 obligation if paid)──▶ cancelled
                 … ──"refunded" (admin)── allowed ONLY when payment_status = refunded (03-D)
refund case:     awaiting_review ──initiate (maker)──▶ initiated ──confirm (finance ≠ maker; claim by reference; exact booking)──▶ confirmed ──▶ resolved
                 initiated ──fail──▶ failed ──retry──▶ initiated
obligation markers (written with the transition): refund_due_cancel · fulfilments.refund_due · needs_refund · late_payment_due
```
**Invalid (refused):** `refunded` status without refunded money (409); a refund booking on an order not in `paid / partially_refunded /
refunded` (read: rejected; write: no match → 409 conflict, nothing recorded); a booking above the refundable total (rejected, exact);
confirming one's own refund (403); a second reference on a case being confirmed (409). An obligation (case awaiting review / initiated)
never implies money moved: only `confirmed` with a completed booking does (B-002).
**Atomic safeguards:** status change pinned to `{status, payment_status}` read (P03-B) — so a payment or refund landing mid-request
makes it miss; refund reservation conditional on `refund_event_ids ∌ event`, the refunded total read, and (03-D) a money-in state.

## 4. P03D-02 — open COD hold and cancellation (P03C-OD-01)
**Lifecycle traced (code):** created `cod_pending` → vendors accept / reject (rejection pinned to the payment state, 03-C) → admin
reports cash: equal to due with courier / provider evidence → `paid`; otherwise → `cod_discrepancy` (hold: reported amount + evidence
recorded, finance notified in-app) → finance resolves (maker ≠ checker; amount due now; `confirm_full` = due, `accept_short` = 0 < x < due)
→ `paid` → completion (sales, commission plan). Cancellation: admin / super_admin may cancel a `cod_discrepancy` order (existing role
rule, money-in set); customer cancel refuses `cod_discrepancy`; vendor reject affects only its group.

**Reachable state combinations (status × payment × hold):**
| # | State | Reachable how | Assessment |
|---|---|---|---|
| 1 | active · cod_discrepancy · open | report mismatch / exception | normal (awaiting finance) |
| 2 | active · paid · resolved | resolution | normal |
| 3 | cancelled · paid · resolved + one `cancel:` case | resolve, then cancel (G1) | normal |
| 4 | **cancelled · cod_discrepancy · open** | admin cancels a held order | **contradictory: reported cash has no path** — resolution refused (03-C), cancellation reversal impossible; DETECTED (`cancelled_order_with_open_cod_discrepancy`) — DECISION P03C-OD-01 |
| 5 | refunded · cod_discrepancy · open | admin status "refunded" on a held order | **FIXED** (refused since 03-D); legacy DETECTED (`order_marked_refunded_without_refund`, with stock-reserved flag) |
| 6 | cancelled · paid (resolved after cancel), no obligation | resolution after cancel (pre-03-C) | **FIXED** in 03-C; DETECTED |
| 7 | active · cod_discrepancy · open, amount due < hold amount | vendor rejects during the hold | refused at the old amount (03-C); DETECTED (`cod_hold_amount_changed`) |
| 8 | any · cod_discrepancy · reported > due | courier collected more | cannot be recorded (422); DETECTED (`cod_hold_reports_excess_cash`) — DECISION P03C-OD-02 |
Races (tested both orders + genuinely concurrent): cancel vs resolution, cancel vs cash report — whichever write lands first wins, the
other misses (409); never cancelled + paid without obligation.

**Options for P03C-OD-01:**
| Option | Advantages | Risks | Operational implications |
|---|---|---|---|
| **A — refuse cancellation while a hold is open** | simplest; reuses existing paths (resolve → paid → cancel → G1 case); no cash in limbo | **dead end when the reported cash was never actually received** (manual exception, courier never remitted): no "not collected / zero" resolution exists, so the order can be neither resolved nor cancelled; customer-facing cancellations wait on finance | finance must resolve every hold before support can cancel; needs a "close hold: not collected" action anyway |
| **B — allow cancellation, permanently invalidate the hold** | never blocks operations | reported cash that WAS received silently disappears from the books (customer may be owed it; courier may hold it) — exactly the class of loss Programme 03 removes | finance would track such cash outside the app; reconciliation could only flag it forever |
| **C — allow cancellation; finance records the actual cash outcome separately** (recommended) | never blocks a cancellation; every reported rupee ends in a recorded outcome; reuses the refund-case flow (maker-checker) for any cash received | one new finance action to build; a period where the order is cancelled but the cash outcome is pending (already visible in reconciliation) | finance closes each cancelled hold: "cash received X (evidence)" → recorded as collected on the cancelled order with a refund obligation (existing G1 case, capped at X); or "not received" → hold closed, nothing owed |
**Recommendation: C.** Exact implementation consequences (after approval): a finance-only endpoint for `cancelled · cod_discrepancy`
orders, maker ≠ reporter, evidence mandatory; amount 0 → hold `closed_not_collected`; amount X > 0 → in ONE conditional update:
`payment_status paid`, `cod_collected_paise X`, `cod_collection` evidence, `refund_due_cancel` → the existing sweep opens one `cancel:` case
for X (refund ceiling already X via `refundable_total_paise`); no sales or commission (the order is cancelled; completion skips it).
Interim (in code now): cancellation allowed (unchanged); reported cash recorded in the audit and returned to the admin as a warning;
resolution refused; reconciliation reports it.

## 5. P03D-03 — excess COD cash (P03C-OD-02)
**Cases traced:** cash reported against the original total, then a vendor rejects before resolution (amount due falls); cash
reported above the total; vendor rejects AFTER collection (G2: sale reversed, `vreject:` case owed back — correct today); retry after
the split changed (409, 03-C); duplicate evidence reference (detected); cancellation during the process (§4).

| Risk | Today |
|---|---|
| excess recorded as a collection | **refused** (resolution checks the amount due now; a collection above due is held) |
| excess as vendor sale / settlement-eligible | impossible while refused; a sale on a group not supplied is DETECTED (`cod_sale_on_unsupplied_group`) |
| commission on rejected goods | resolution and collection set the commission base without goods not supplied; a plan above it without a covering case is DETECTED |
| excess lost without trace | the reported amount stays on the open hold; DETECTED (`cod_hold_reports_excess_cash`, amount = excess) |
**Options for P03C-OD-02:** (a) **record the cash actually received; the amount due is the sale basis; the excess is owed back to the
customer through a refund case** (recommended — no new money system, maker-checker kept, customer made whole); (b) correct at
source only: record the due amount, the courier / finance returns the excess outside the app with evidence attached to the hold
(simpler, but the excess never enters the books); (c) keep the excess as customer credit (needs a customer wallet that does not
exist — new subsystem; not recommended). **Exact consequences of (a):** the resolution must accept collected > due ONLY with the excess
routed to a refund case (`kind cod_excess`, keyed `codexcess:<order>`) in the same flow; `ledger.post_order_collected` scales vendor
sales by `collected / expected` whenever they differ — with collected > expected it would INFLATE vendor sales, so the sale basis must be
capped at the amount due before (a) is enabled; commission base unchanged (goods supplied only); reconciliation `cod_hold_reports_excess_cash`
then becomes "excess owed / refunded". Ledger: no vendor entry for the excess. Customer: refunded through the existing refund flow.
Vendor: unaffected (paid only for goods supplied).

## 6. Consolidated COD state machine (from source)
| # | Transition (current → new) | Trigger · actor · authorisation | Database write · atomic condition | Financial side effects | Idempotency | Audit | Crash recovery | Invalid handling |
|---|---|---|---|---|---|---|---|---|
| 1 | — → order `cod_pending` | `POST /api/orders` · customer · signed in, limits | insert; stock reserved by keyed stock txn; submission fingerprint | none (no money) | fingerprint / submission window | `order_created` | stock journal recovery | 409 / 429 |
| 2 | fulfilment new → accepted → packed → dispatched → delivered | vendor · staff permission per step | `{fulfilment status read, payment ∈ fulfillable, order not closed}` | none until money in | conditional on status | `fulfilment_<step>` | — | 409 refresh |
| 3 | fulfilment → rejected / cancelled / returned_to_origin | vendor · permission + reason | `{fulfilment status read, payment_status read}` (03-C) + restock intent + `refund_due` if paid | paid: sale reversal (keyed), one `vreject:` / `rto:` case | keyed | `fulfilment_<step>` | intents replay; `ensure_cases_for_flagged_orders` | 409 retry |
| 4 | active → cancelled (customer) | customer · own order, all groups new, not held | `{status ≠ cancelled, payment_status read, groups new}` + restock intent + `refund_due_cancel` if paid | paid: G1 case | conditional | `order_cancelled_by_customer` | intents; sweep | 400 / 409 |
| 5 | active → cancelled (admin) | admin · money-in orders need super_admin / admin | `{status read, payment_status read}` + intent + `refund_due_cancel` if paid + `cancelled_at` | paid: G1 case; held: reported cash audited (03-D) | conditional | `order_status_changed` (+ `cod_hold_open`) | intents; sweep | 403 / 409 |
| 6 | online `pending` → cancelled (expiry) | system | `{payment pending, status payment_pending, older than cutoff}` | none | conditional | `order_payment_timeout` | late-payment repair | — (COD never expires: P1-04) |
| 7 | `cod_pending` → `paid` (collection) | admin / super_admin (D-03) · not the attributed HomeGenie | `write_guard` (payment, not closed, vendor split) + `completion_due` | completion: invoice, keyed sales, keyed commission plan | conditional + keyed effects | `cod_collected` (one, two-phase) / `cod_collection_refused` / `cod_report_after_collection` | completion repair; audit recovery after lease | 400 / 409 / 422 |
| 8 | `cod_pending` → `cod_discrepancy` (hold) | same | `write_guard` | none | conditional | `cod_discrepancy_reported` | — | 409 |
| 9 | `cod_discrepancy` → `paid` (resolution) | finance (`require_finance`) · ≠ reporter · not the attributed HomeGenie | `write_guard` + amount due now + commission base + `completion_due` | as 7 (short: sale scaled, commission held) | conditional | `cod_discrepancy_resolved` / `…_resolution_refused` | completion repair | 403 / 404 / 409 / 422 |
| 10 | obligation recorded | transitions 3 / 4 / 5 / late payment | marker in the same update | — | keyed case `source_key` (unique index) | case events | `ensure_cases_for_flagged_orders`, `repair_late_payments` | — |
| 11 | case awaiting_review → initiated → confirmed | admin (maker) · finance ≠ maker (checker) | case conditional on its status; claim by reference | booking: `_reserve_refund` conditional on event, refunded total, money-in (03-D); commission clawback intents; vendor refund entries | event keyed `order:refund:ref` | case events, `refund_*` | re-confirm with same reference resumes | 400 / 403 / 409 |
| 12 | status → `refunded` | admin | pinned `{status, payment_status}`; allowed only when payment refunded (03-D) | none | conditional | `order_status_changed` | — | 400 / 409 |
| 13 | commission plan → release / reversal | system / finance | plan keyed by order; release after window and no open case; reversal intents keyed per refund event | wallet ledger (keyed) | keyed | financial ops | `financial_ops` intents | — |
| 14 | vendor ledger → settlement | finance | snapshot digest, bank check (B-023) | `SETTLEMENT_PAID` keyed | keyed | settlement audit | — | 409 |
**Impossible / contradictory / dangerous states** (all now refused at the write or detected): cancelled + paid without obligation;
cancelled + open hold (DECISION OD-01); refunded status without refund (FIXED; legacy detected); refund booked without money in or above it
(guarded; detected); hold reporting more than due (DECISION OD-02; detected); sale / commission on goods not supplied without reversal or
case (detected); every group not supplied on a `cod_pending` order that never cancels (EXISTING, P03C-R09).

## 7. Reconciliation added (read-only)
`liabilities`: `order_marked_refunded_without_refund` (high; detected state incl. `stock_still_reserved`), `refund_recorded_without_money_in`
(critical), `refund_exceeds_money_in` (critical; COD: above the cash collected). `cod`: `cod_hold_reports_excess_cash` (medium; amount =
excess), `cod_sale_on_unsupplied_group` (high; vendor id, net sale), `cod_commission_on_unsupplied_goods` (high; base excess),
`cod_cash_reported_on_closed_order` (medium; from refused attempts, amount reported), `cod_report_conflicts_with_collection` (medium),
`cod_audit_marker_stale` (informational). Corrected: `liabilities_exceed_money_in` compares open promises with what can actually be
refunded (COD: the cash collected — review F5); three false positives removed (F9). Every issue: severity, order id / number, references, vendors, paise, currency, state, reason,
detection time, remediation. Deterministic: one issue per (reason, order) — tested. Read-only: whole-database fingerprints before / after.

## 8. Test results
All on the final code; isolated test MongoDB (standalone, throwaway databases); no provider of any kind.

| Run | Result | Baseline |
|---|---|---|
| Dedicated `test_p03d_cod_refund_integrity` | **31 passed**, 0 failed, 0 skipped | — (new) |
| Same suite on the pre-03-D code (checkpoint copy: `0d77886` + 03-C) | **18 failed**, 13 passed — every refund-state, excess-cash, reconciliation and review-fix test fails; the 13 that pass cover behaviour 03-D preserves (open-hold races, existing refund path, crash recovery) | — |
| Full backend regression (82 suites, own process each) | **1,807 passed, 0 failed, 0 skipped, 0 errors** | 81 suites / 1,776 (03-C equivalent) + 31 new = 1,807 |
| Directly affected suites (COD, cancellation / refund, returns, vendor rejection, ledger / commission, settlement, reconciliation, P03 / P03-B / P03-C) | all passed within the full run, and again after the last edits (`test_returns_refunds` 25, `test_refund_return_controls` 37, `test_cod_route_logic` 22, `test_e2e_vendor_integration` 3, `test_p03c_cod_integrity` 48, `test_admin_order_ops_b13` 5) | all passed |
| Live-server suites | **96 passed, 6 skipped** | 96 / 6 |
| Frontend `npm run quality` with `CI=true` | exit 0 — lint 176 files, 0 errors, 4 vendored warnings; unit tests **15 / 15**; build guards 14 ✓ 0 ✗; production build compiled | identical |
| Browser (test build + throwaway API; desktop 1366 + mobile 390) | **4 / 4 pass**: marking an unpaid COD order "refunded" on the admin order page is refused with the reason, nothing changes; cancelling an order with a held COD collection shows the warning, the cash is not recorded; no console errors, no overflow, design unchanged (screenshots reviewed) | — |
| Static analysis (pyflakes, changed backend files vs `0d77886`) | no new findings; 4 earlier findings gone | — |

**Failures met during the work (all investigated, none dismissed):** (1) the first full run (before the review fixes) was stopped
and discarded as mixed code; (2) after the review fixes: `test_cod_route_logic` 3 failures — its second in-memory fake did not know
`$in` (the refund reservation's new money-in pin); the fake was taught `$in`, **assertions unchanged**; (3) `test_returns_refunds` 3
failures — the first F1 fix (deferring the refund case itself) changed behaviour that suite asserts (a COD return opens its case);
reproduced, understood, and the fix was **replaced** by the narrower one (case recorded as before; starting it refused until money
is in) — the suite passes unchanged. The pre-existing flaky checkout test (P03C-FLAKY-01) did not fail in this run.
**Skips:** 6 live (unchanged: 4 retired flows, 2 no card gateway). **Unverified:** replica-set behaviour (not relied on), real courier
remittance, production legacy data shapes (reconciliation reports them).

## 9. Independent audit
A separate read-only reviewer searched the whole backend (every status / payment / COD / hold / refund / cancellation / vendor
rejection / ledger / commission write, settlement eligibility, every repair job, reconciliation) — not only this batch's diff.
Answers: no path completes a refund without money in or above it (refund cases confirm only on a completed, capped booking; the
status change now refuses); an unpaid COD order cannot get a refunded status, booking, sale, commission plan or settlement
eligibility — but it COULD get a refund case (F1); excess cash never becomes a sale / revenue / commission / settlement money;
reconciliation strictly read-only.

| ID | Severity | Finding | Outcome |
|---|---|---|---|
| P03D-F1 | **High** (pre-existing) | Return inspected on a COD order whose cash was not yet confirmed opened a `return` refund case for up to the order total (`_complete_inspection` never checked payment) | **FIXED** — the obligation is still recorded as before (existing behaviour, asserted by the existing returns suite), but the refund cannot be STARTED (initiate: the maker step that leads to paying the customer) until the order's payment is recorded (409); confirmation already needed money in. Not a policy change: the return rule and when the obligation is recorded are unchanged; reconciliation lists such cases meanwhile (`liability_without_money_in`). Test `test_f1_…` (fails on pre-03-D code). A first attempt deferred the case itself; it changed tested existing behaviour (`test_returns_refunds`, 3 failures) and was reverted |
| P03D-F2 | Medium (pre-existing) | Group returned to origin before collection got a SALE (+ vendor commission) when the rest was collected | **FIXED** — `ledger._sale_eligible` uses `NO_NEW_SALE_FULFILMENT` (adds `returned_to_origin`); the reversal set is unchanged so the repair sweep does not start reversing historical RTO sales (finance's decision, B-001). Test `test_f2_…` (old: 80,000-paise sale for B) |
| P03D-F3 | Medium (partly new in 03-C) | Cash reported on a cancelled order left no amount on record | **FIXED** — the refusal audit keeps the reported amount / evidence (best effort: an invalid body reports nothing; refusal unchanged); reconciliation `cod_cash_reported_on_closed_order`, `cod_report_conflicts_with_collection`. Test `test_f3_…` |
| P03D-F4 | Medium (policy) | Holds reporting excess, or whose amount due fell, cannot complete | **DECISION** P03C-OD-02 (refused safely; detected) |
| P03D-F5 | Medium (pre-existing) | Concurrent case openers can together promise more than the order holds; reconciliation compared with the order total | Reconciliation **FIXED** (against what can actually be refunded; test `test_f5_…`); the opener race itself **DEFERRED** (remaining work P03D-F5) |
| P03D-F6 | Low (pre-existing) | Refund action's "also cancel" not pinned to the payment state (stuck `refund_due_cancel` possible); lets `accounts_admin` cancel | Pin **FIXED** (409; test `test_f6_…`); role question **DEFERRED** (P03D-F6b, no permission change in scope) |
| P03D-F7 | Low (pre-existing) | Cancellation restock rewrites the whole fulfilments array from an earlier read | **DEFERRED** (= P03C-R12) |
| P03D-F8 | Low (pre-existing / policy) | All groups not supplied on `cod_pending` never cancels the order | **DEFERRED** (= P03C-R09; P1-04) |
| P03D-F9 | Low (introduced in this batch's first draft) | False positives: legacy COD refunds (no evidence record), refund booked before a reversal, cases resolved without refund counted as cover | **FIXED** (test `test_f9_…`) |

## 10. Files changed
| File | Change |
|---|---|
| `backend/admin_routes.py` | `refunded` status only when the money was returned (P03D-01); cancelling a held order records the reported cash (audit + response); the Refund action's cancellation pinned to the payment state (F6) |
| `backend/shop_routes.py` | refund reservation pinned to a money-in payment state; refused / conflicting COD cash reports keep the reported amount (F3) |
| `backend/returns_routes.py` | a refund cannot be started (initiate) while the order's money is not recorded (F1) |
| `backend/ledger.py` | no new sale for a group returned to origin (F2) |
| `backend/order_completion.py` | completion audit no longer expects a sale for a group returned to origin (F2) |
| `backend/reconciliation.py` | 9 checks (3 `liabilities`, 6 `cod` incl. 1 informational); `liabilities_exceed_money_in` against the refundable total; false positives removed (F9) |
| `frontend/src/pages/admin/AdminOrderOps.js`, `AdminOrders.js` | show the server's warning after cancelling a held COD order (toast; no layout change) |
| `backend/tests/test_p03d_cod_refund_integrity.py` (new) | 31 tests |
| `backend/tests/test_cod_route_logic.py` | its refund fake learns `$in` (the reservation's new money-in pin); **no assertion changed** |
| `backend/tests/test_p03c_cod_integrity.py` | `test_r04` expects the refusal now (it recorded the pre-existing 200) and seeds the legacy state to keep proving detection — stricter |
| docs | this report; P03 engineering report (audit register, reconciliation table), remaining-work register, owner decision register (OD-01 / OD-02 options), financial architecture audit, financial state machine, admin order operations, permission matrix, deployment runbook, engineering log, roadmap, completion matrix |

## 11. Remaining work, risks, deployment
**Fixed engineering defects:** P03D-01; review F1, F2, F3, F6 (pin), F5 / F9 (reconciliation).
**Policy decisions pending:** P03C-OD-01 (recommend C), P03C-OD-02 (recommend a); existing D-03 (who confirms COD), P0-02.
**Known limitations:** reconciliation has no screen (API / script only, P03D-UX-01); holds reporting excess or a reduced amount stay
open until OD-02; a cancelled held order's cash is handled outside the app until OD-01.
**Existing defects not addressed (registered):** P03D-F5 opener race, P03D-F6b role on the Refund action's cancel, P03D-F7 / P03C-R12,
P03D-F8 / P03C-R09, P03C-R10 (historical RTO sales — finance's decision), P03C-R13, P03C-UX-01, P03C-FLAKY-01.
**Test failures:** none outstanding (see §8 for those met and resolved).
**Deployment blockers:** P1-01 (production index migration; no new index in 03-C / 03-D); launch-blocking owner decisions (30,
P03C-OD-01 only if COD is offered); nothing here is deployed or committed.
