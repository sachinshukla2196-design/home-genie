# HOME GENIES — Programme 03-C: COD cash resolution integrity and cancelled-order protection (P03-A03 / P03B-R04)

**Status (2026-11-30, pre-P03-F consolidation audit):** committed in `a3c6ded` and pushed to `main` on 2026-11-28 19:41 (owner instruction "commit and push into main"); statements below that say "uncommitted" describe the state when this report was written. Follow-up fixes from the consolidation audit are uncommitted pending owner approval (see `HOME_GENIES_PROGRAMME_03E_REPORT.md` §9).

Date: 2026-11-28 · Repository `/home/guru/Desktop/home-genie` · Branch **`programme-03-payments-finance`** @ `0d77886` (same commit as
`main`) · Working tree **uncommitted**. Checkpoint: `~/home-genie-checkpoints/hg-20261128-1038-pre-p03c-full-worktree.tar.gz`
(3,403 entries incl. `.git`; `frontend/node_modules` and `frontend/build` excluded as regenerable; verified readable). Isolated test
MongoDB (127.0.0.1:27018, throwaway databases) only. No courier, gateway or notification provider exists for COD; none was called.

## 1. Executive summary
Cash on delivery can no longer be recorded as collected — directly, as a hold, or by resolving a hold — on a cancelled (or refunded)
order. The protection is in the database write itself: every COD money write is a conditional update (`cod_rules.write_guard`) that
re-checks, at the instant of the write, the payment state, that the order is not cancelled / refunded, and that the vendor groups are
split between supplied and not supplied exactly as when the amount was computed. Two closely related races found while tracing were
closed with the same pattern (a vendor rejection decided on a stale payment state; a stale amount after a rejection), and the
independent review's High finding (a hold resolved against an out-of-date amount) was fixed by applying the existing C-8 rule at
resolution. A read-only `cod` reconciliation domain reports every inconsistency the directive lists. No COD rule, refund rule,
role or maker-checker changed. Two policy questions are recorded, not decided (P03C-OD-01, P03C-OD-02).

## 2. The defect and its root cause
COD money has three write paths, all reached only through two endpoints (traced: no worker, sweep or other route writes COD cash):

| Path | Endpoint | Transition |
|---|---|---|
| Collection | `POST /api/orders/{id}/cod-collected` (`shop_routes.cod_collected`, admin / super_admin) | `cod_pending → paid` (+ `completion_due`, then vendor sales + commission plan via `order_completion`) |
| Hold | same endpoint, amount ≠ due or manual exception | `cod_pending → cod_discrepancy` |
| Resolution of a hold | `POST /api/admin/finance/cod-discrepancies/{id}/resolve` (finance, reviewer ≠ reporter) | `cod_discrepancy → paid` |

Cancellation paths that can meet a COD order: admin status change (allowed for `cod_pending` / `cod_discrepancy` by super_admin /
admin), customer cancel (`cod_pending`, all groups `new`), vendor reject / cancel of its group. Expiry and UPI-claim expiry touch only
online / claimed orders; admin removal refuses COD.

**Root cause (as found, `0d77886`):**
- The collection checked `status == "cancelled"` on its first READ; the claim was `{"id", "payment_status": "cod_pending"}` — not
  conditional on the order status. An admin cancellation keeps `payment_status: cod_pending`, so a cancellation landing between the
  read and the claim still matched.
- The resolution had no cancellation check at all, and its claim was `{"id", "payment_status": "cod_discrepancy"}`. Admins may cancel a
  held order; finance could then resolve it.
- The hold claim had the same gap, and a missed hold write returned "discrepancy recorded" anyway.
- The amount due (C-8: total − goods a vendor did not supply) was computed from the read; a vendor rejection after the read left the
  stale, larger amount to be recorded.
- Related: a vendor rejection decides `refund_due` from the payment state it read, but its write was not pinned to it.

**Reproduced on the old code (persisted state, order total ₹2,049.00 = 204,900 paise):**

| Scenario | HTTP | Persisted state |
|---|---|---|
| Hold → admin cancel → finance resolves | 200 | `status: cancelled`, `payment_status: paid`, 204,900 collected, no refund case, no obligation marker |
| Admin cancel lands between the collection's read and write | 200 | the same: cancelled + paid, nothing owed back |
| Vendor B rejects between the collection's read and write | 200 | 204,900 recorded as collected though 124,900 was due; B's 80,000 owed back with no record |

## 3. Implementation (smallest correct change; existing patterns only)
No transactions (standalone test server; 0 existing call sites); single-document conditional updates, as every other money transition.

- **`cod_rules.write_guard(order, payment_status)`** (`cod_rules.py:238`, pure): `{id, payment_status, status ∉ {cancelled, refunded},
  $and: [per vendor group: status ∈ / ∉ NOT_SUPPLIED as read]}`.
- **Collection / hold** (`shop_routes.cod_collected`, `:314`): both writes use the guard. A write that misses is decided from the order
  as it is THEN (`_cod_claim_missed`, `:469`): paid → "already" (finish an interrupted completion); held → "already held"; cancelled /
  refunded → 409 + audit `cod_collection_refused`; split changed → 409 "refresh, the amount may differ". The first-read refusal of a
  cancelled order is now audited too. A mismatch report that lost to a full confirmation is kept (`cod_report_after_collection`).
- **Exactly one `cod_collected` audit record** (`_cod_audit_claim`, `:418`): a two-phase marker on the order (`pending` → `done`). A
  retry recovers a missing record only when none exists and the original request is past a 120 s lease; a normal duplicate click
  never writes or relabels it; orders collected before the marker existed are recognised by their existing record.
- **Resolution** (`finance_routes.resolve_cod_discrepancy`, `:467`): cancelled / refunded → 409 + audit `cod_discrepancy_resolution_refused`;
  the claim uses the guard; the amount checked is the amount due NOW (C-8), with a specific refusal if a seller dropped out after the
  hold; the commission base excludes goods not supplied (same rule as a direct collection — review R02).
- **Vendor rejection / cancellation** (`vendor_routes.py:961`): the write is pinned to the payment state its refund decision was made on.
- **Admin cancel** (`admin_routes.py:426`) records `cancelled_at`, as the customer and expiry paths already do (no behaviour change;
  gives reconciliation a cancellation time).

## 4. State transitions (COD)
```
cod_pending ──collect (guard: cod_pending, open, same split; amount = due now)──▶ paid ──completion (keyed sales, plan)──▶ completed
cod_pending ──report mismatch / manual exception (guard)──▶ cod_discrepancy ──resolve (guard; amount due now; reviewer ≠ reporter)──▶ paid
cod_pending ──cancel (admin / customer; pinned to payment state)──▶ cancelled (cod_pending: nothing collected, nothing owed)
paid ──cancel (pinned)──▶ cancelled + refund_due_cancel ──▶ one cancel:<order> case (existing G1 / P03-B)
cod_discrepancy ──admin cancel (allowed, unchanged)──▶ cancelled + open hold ──▶ resolution REFUSED; reported cash → P03C-OD-01
any guarded write on cancelled / refunded / changed split ──▶ nothing written; 409; refusal audited
```
Preserved unchanged: who may confirm (D-03 open), hold rules (manual exception or any mismatch is held), maker ≠ checker, short
collections (commission held), refund ceilings, G1 cancellation refunds, vendor rejection refunds (G2 / B-001), integer paise.

## 5. Atomicity, idempotency, concurrency, crash recovery
- **One winner:** every transition is a single conditional update; duplicates, retries, lost responses and concurrent requests miss
  and are answered "already" — tested with 4 concurrent confirmations (one claim, one sale per vendor, one plan, one audit).
- **Cancel vs collect:** whichever write lands first wins; the other misses (cancel pinned to the payment state since P03-B; collection
  pinned to the status now). Tested both ways with the real handlers injected between read and write, and 6 truly concurrent runs —
  every end state valid (cancelled uncollected / collected active / collected then cancelled with exactly one `cancel:` case).
- **Crash points tested (persisted state checked, then recovered by the production paths):** before the claim (nothing written; retry
  succeeds), after the claim (durable `completion_due`; retry or the completion repair finishes once), after the ledger sales (repair
  twice → no duplicate sale), before the audit / between the audit marker and the record (order carries who / when / evidence; the
  record is recovered once after the lease), after a resolution claim (repair finishes once; never resolved twice), concurrent repair
  workers.

## 6. Reconciliation — `reconciliation.cod` (API `?domain=cod`, script), read-only
Attention checks: `cod_resolved_after_cancellation` (critical; collection after the cancellation time); `cancelled_cod_collection_without_obligation`
(critical); `cancelled_order_with_open_cod_discrepancy` (high; cancelled / refunded); `cod_hold_amount_changed`; `cod_collection_record_inconsistent`;
`cod_collected_more_than_order_total` (critical; wrong order / amount); `cod_amount_mismatch_unexplained`; `cod_discrepancy_state_mismatch`;
`cod_sale_recorded_without_collection` (critical; settlement basis without cash); `cod_sales_exceed_collected_cash`;
`cod_collected_for_unsupplied_goods` (cash for goods not supplied with no refund owed); `cod_evidence_reference_on_more_than_one_order`;
`cod_collection_recorded_more_than_once`. Informational counts: paid COD without evidence record (legacy), missing audit record, open
holds, cash due. Each issue: severity, order id / number, collection reference, vendor ids, amount (paise), currency, detected state,
reason, detection time, remediation category. One aggregation over the vendor ledger (no per-order scans; no new index needed).
Read-only proved by a whole-database fingerprint before / after, on a clean database and with issues present.

## 7. Test results
All runs on the final code; isolated test MongoDB (standalone, throwaway databases); no provider of any kind.

| Run | Result | Baseline (P03-B, `0d77886`) |
|---|---|---|
| New suite `test_p03c_cod_integrity` | **48 passed**, 0 failed, 0 skipped | — (new) |
| Same suite on an untouched copy of `0d77886` (red proof) | **27 failed**, 21 passed — every defect test fails (cancel-in-window collection, stale amount, resolution on / racing a cancelled order, hold racing a cancellation, vendor rejection on a stale payment state, hold resolved at the stale amount, refunded-status hold, unaudited refusal / conflicting report); the rest fail because the hooks / `cod` domain did not exist | — |
| COD suites | `test_cod_safeguards` 30 / 30, `test_cod_rules` 75 / 75, `test_cod_route_logic` 22 / 22 (fake DB extended, assertions unchanged); scripts `test_cod_and_badges` PASS, `test_commission_engine` PASS | all passed |
| Directly affected suites (cancellation, payment, refund, vendor ledger, settlement, stock, reconciliation, vendor fulfilment, P03 / P03-B: 21 suites) | all passed | all passed |
| Full backend regression (81 suites, each in its own process) | **1,775 passed, 1 failed, 0 skipped, 0 errors**; the failure is the pre-existing flaky test below — passed 5 / 5 when the suite was re-run. Equivalent: **1,776 = 1,728 + 48 new** | 80 suites, 1,728 |
| Live-server suites (canonical set) | **96 passed, 6 skipped**, 0 failed | 96 / 6 |
| Backend lint (pyflakes, changed files vs `0d77886`) | no new findings; 4 earlier findings gone (imports now used) | — |
| Frontend `npm run quality` with `CI=true` (as Vercel) | exit 0 — lint 176 files, 0 errors, 4 vendored warnings; unit tests **15 / 15**; build guards 14 ✓ 0 ✗; production build compiled | identical (no frontend file changed) |
| Browser (test build + throwaway API, Chrome headless, desktop 1366 + mobile 390) | **4 / 4 pass**: an admin's open "Record cash collection" form while the order is cancelled → "This order is cancelled, so cash cannot be confirmed for it", nothing recorded, refusal audited; finance resolving a hold on a cancelled order → refusal shown, hold still open, audited; no console errors, no horizontal overflow, design unchanged (screenshots reviewed) | — |

**Skips (6, live only, unchanged):** `test_production_hardening` 4 (retired flows), `test_upi_adminlogin` 2 (no card gateway on the test server).

**Flaky (pre-existing, not caused by this batch):** `test_stock_recovery::test_concurrent_checkouts_never_oversell_or_go_negative`
failed once in the full run (4 orders instead of 5). Investigated: 14 concurrent identical carts share one duplicate-submission
fingerprint; when a fingerprint takeover loses, that request gets 409 although stock remains. The same test fails **3 / 20** on an
untouched copy of `0d77886` and 2 / 15 on this tree, always the same signature; it never oversells or goes negative. No checkout code
changed in this batch. Registered as P03C-FLAKY-01.

**Harness notes:** the machine restarted during the work (Docker stopped, scratchpad cleared); the test database was restarted and
the regression re-run in full on the final code. `test_cod_and_badges` is a script, not a pytest suite (pytest collection of it
fails with 503 because it expects its own index setup); it was run as a script on a throwaway database with indexes and passed.

**Unverified:** replica-set / sharded behaviour (not needed: single-document conditional writes); real courier remittance flows
(none exist); production data shapes for legacy COD orders (reconciliation counts them as informational).

## 8. Independent architecture audit
An independent reviewer read the finished change (read-only, given the code and the directive's §11 questions, not the author's
conclusions). Its main answers: resolution after cancellation is closed on every request path; read→write staleness closed; cancel vs
collect closed both ways; no duplicate collection / sale / plan; permissions and maker-checker unchanged; reconciliation strictly
read-only. Findings and resolution:

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| P03C-R01 | **High** (pre-existing, in scope) | A hold was resolved against the amount computed when it was reported; a vendor rejecting during the hold left cash recorded for goods never delivered, nothing owed | **Fixed** — amount due now (C-8); stale amount refused with a specific message; `cod_hold_amount_changed` while held. Test `test_r01_r02_…` |
| P03C-R02 | Medium / High (pre-existing) | Resolution never set the commission base excluding goods not supplied | **Fixed** — same rule as a direct collection |
| P03C-R03 | Medium (introduced) | Audit marker set before the record (a crash between loses it); a normal duplicate click could label the only record "recovered" | **Fixed** — two-phase marker with a lease; tests `test_14`, `test_14b`, `test_05` (record not relabelled) |
| P03C-R04 | Medium | A held order can be cancelled (existing rule) and its reported cash has no path; a `refunded` status was not reported | Resolution refused; reconciliation includes `refunded`; policy → **P03C-OD-01**; admin may set `refunded` on an unpaid COD order (pre-existing) → remaining work P03C-R04 |
| P03C-R05 | Medium / High (introduced) | Reconciliation took the first fulfilment cancellation as the order's cancellation time → false "collected after cancellation" when one vendor cancelled before collection | **Fixed** — admin cancel records `cancelled_at`; only that time is used. Test `test_r05_…` |
| P03C-R06 | Medium (introduced) | Per-order vendor-ledger lookups without an index | **Fixed** — one aggregation |
| P03C-R07 | Low / Medium (introduced) | Legacy COD orders without evidence would keep the domain in attention forever; 1-paisa GST-exclusive rounding | Informational count; 1 paisa / group tolerance |
| P03C-R08 | Low (introduced) | Unsupplied-goods check counted any case kind; obligation check accepted closed cases; one counter for two reasons | **Fixed** |
| P03C-R09 / R10 | Low (pre-existing) | All groups unsupplied on `cod_pending` never cancels the order; `returned_to_origin` missing from the sale-blocking set | Remaining work (surfaced by reconciliation) |
| P03C-R11 | Low (introduced) | A mismatch report that lost to a full confirmation was discarded without trace | **Fixed** — `cod_report_after_collection` audit. Test `test_r11_…` |

**§11 answers (after the fixes):** COD cash cannot be resolved after cancellation on any path (collection, hold, resolution; repair and
completion skip cancelled orders); stale data cannot authorise a collection, a resolution or an out-of-date amount; cancellation and
collection cannot race into an invalid state; two requests cannot duplicate a collection, sale, plan or collection audit; a crash at
any tested point leaves a durable, recoverable state and a valid collection is never lost; cancellation never erases a valid collection
(it follows G1 with one refund case); stock handling is unchanged (restock intents, exactly once); vendor payable and commission are
keyed and cannot duplicate; settlement eligibility needs a paid, uncancelled order (unchanged) and reconciliation reports any sale
without cash; all values integer paise; every transition conditional; no new index; audit events distinguish refused, success,
recovered and late conflicting report; permissions unchanged.

## 9. Files changed
| File | Change |
|---|---|
| `backend/cod_rules.py` | `write_guard`, `CLOSED_ORDER_STATUSES` |
| `backend/shop_routes.py` | collection / hold guarded at the write; miss handling from the current state; refused attempts audited; one collection audit record (two-phase marker); late conflicting report audited; crash-injection hooks |
| `backend/finance_routes.py` | resolution refused on cancelled / refunded orders (audited); guarded claim; amount due now; commission base rule; hooks |
| `backend/vendor_routes.py` | rejection / cancellation write pinned to the payment state read |
| `backend/admin_routes.py` | admin cancellation records `cancelled_at` |
| `backend/reconciliation.py` | `cod` domain |
| `backend/tests/test_p03c_cod_integrity.py` (new) | 48 tests |
| `backend/tests/test_cod_route_logic.py` | its in-memory fake database learns `$in` / `$nin` / `$ne` / `$exists` / `$and` / `$elemMatch` (the handlers now use them) and an `audit_logs` collection; **no assertion changed** |
| docs | this report; P03 engineering report (audit register + reconciliation table), remaining-work register, owner decision register, roadmap, completion matrix, financial architecture audit, financial state machine, admin order operations (COD), permission matrix, deployment runbook, engineering log |

## 10. Remaining findings, owner decisions, readiness
Remaining work (register): P03C-R04 (admin may set `refunded` on an unpaid COD order), R07 (legacy evidence count), R09, R10, R12
(whole-array fulfilment write in `cancel_order_stock`), R13 (float rupee amounts in two audit records).
Owner decisions: **P03C-OD-01** (cash reported on a cancelled held order — recommendation: refuse cancelling while a hold is open),
**P03C-OD-02** (excess cash after a rejection during a hold). Existing: D-03 (who confirms COD), P0-02 (two-person money actions).
Readiness: local only, uncommitted. No index or migration added; P1-01 remains the production gate (money writes fail closed without
the protective indexes, unchanged). Not production ready (open launch decisions).

## 11. Safety declaration
No commit, stage, push, merge or deployment; no production access, credentials, gateways, couriers or notifications; no real money.
No test weakened (one fake database extended to understand the new query operators; assertions untouched). No business rule changed.
