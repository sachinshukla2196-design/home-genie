# HOME GENIES — P03DC-OD-01: who may lower a refund amount (implementation report)

Date: 2026-12-07 · Branch `programme-03-payments-finance` over `f97066d` (= `origin/main`) · **Uncommitted** · Programme 03 status:
**Engineering complete — awaiting review and commit approval**.

## 1. Owner decision implemented
P03DC-OD-01 item (e), approved 2026-12-07. Items (a)–(d) of that register row (commission release / hold, rejecting a UPI claim,
switching dual approval off, other money settings) were not part of the approval and stay open.

| Rule | Where it is enforced |
|---|---|
| Only `super_admin` and `accounts_admin` may request a reduction | `returns_routes.request_reduction` (`REDUCTION_ROLES`), reached from every backend path that can ask for a lower amount: refund-case action `reduce`, `initiate` / `retry` below the case amount, and `POST /api/admin/orders/{id}/refund` below the case amount (that route is also `require_money_admin`) |
| A meaningful reason is required on both paths | `returns_routes.reduction_reason`: at least 10 characters including two words of 3+ letters. The order-refund path checks it before cancelling anything when `cancel_order` is set |
| A different finance admin must approve | `financial_approvals` kind `refund_reduction`; `approve` refuses the maker (403) and non-finance roles (403) |
| Until approval the case and its reservation keep the original amount | the request writes only the approval and an audit record; nothing is started |
| Support / plain admin may still start refunds at the full amount | unchanged initiate path; only an amount below the case amount becomes a request |

## 2. How it works
1. **Request (maker).** `request_reduction` re-reads the stored case. It must be `awaiting_review` or `failed`, and the new amount
   must be between ₹0.01 and less than the current amount (zero goes through Close without refund, P0-02). It is refused (409) when
   a reduction to another amount, or a write-off, is already waiting for the same case. It records an approval bound to
   `{status, amount_paise, updated_at, proposed_amount_paise, original_amount_paise}`, with a summary for the approver (current,
   proposed, reduced by, original), and audits `refund_case_reduction_requested`. The order-refund path also audits
   `refund_reduction_requested_from_order`.
2. **Approval (checker).** `execute_reduction` refuses (409, approval marked `failed`, nothing changed) if the case's status,
   amount or last update differ from the request. Otherwise one compare-and-set on the case, conditional on that same state:
   - sets `amount_paise`;
   - keeps the first `original_amount_paise`;
   - appends to `amount_changes` `{from, to, requested_by, approved_by, reason, requested_at, approved_at, approval_id, case_status}`.

   Then the reservation shrinks (`sync_refund_holds`) and `refund_case_reduce` is audited with the same fields.
3. **After approval** the case is started at the approved amount as before (any admin role), and confirmed by a finance admin who did
   not start it (unchanged).
4. **Customer.** The confirmation notice now states the amount actually refunded ("Your refund of ₹X for order N was confirmed (ref
   …)"). It never mentions approvals, reductions or staff.
5. **Reconciliation** (`refunds` domain):
   - `partial_writeoff_cases` / `partial_writeoff_paise` (information);
   - `reduction_requests_pending` (information);
   - `reductions_without_approval` (needs attention).

   Each approved reduction is listed as `refund_partially_written_off` (low, informational; it does not turn the domain to
   attention). A case lowered without an approval (data from before this policy) is listed as `refund_reduced_without_approval`
   (medium).
6. **Screens:**
   - **Operations → Refunds:** "Reduce amount" (finance only), the badge "Lower to ₹… waiting for approval", and the badge
     "lowered from ₹…".
   - **Operations → Approvals:** "Lower refund RFD… from ₹A to ₹B (₹C less) · originally ₹O".
   - **Orders → Refund:** asks for a reason when the amount is below the full amount, and shows the server's message.
   - **Reconciliation:** the new labels; money-valued checks are shown in rupees.

## 3. Safeguards (owner list)
| # | Safeguard | Implementation | Test |
|---|---|---|---|
| 1 | Same authorisation and reason on every backend path | `request_reduction` is the only maker; `initiate_case_as` can no longer lower (409) | `test_only_finance_roles…`, `test_a_meaningful_reason…` (×2), `test_initiate_case_as_never_lowers…` |
| 2 | Original, proposed, reason, requester, timestamps, approver recorded | `amount_changes` entry + two audit records | `test_a_reduction_applies_only_after…` |
| 3 | Approval bound to the exact state and amount; stale refused | payload pin + conditional write on status, amount, `updated_at` | `test_an_approval_is_refused_when_the_case_was_started…`, `…_amount_or_the_case_changed…` |
| 4 | No duplicate / conflicting requests; idempotent retries | one waiting request per case; same amount returns it; other amount 409; numbering from closed requests (see A1) | `test_duplicate_requests…`, `test_concurrent_conflicting…`, `test_a_request_racing_past…` |
| 5 | Original reservation kept until approval; reduced with the approval | holds untouched by the request; `sync_refund_holds` after the case write (see limitation R1) | `test_a_reduction_applies…`, `test_an_interrupted_approval…`, `test_the_sweep_repairs…` |
| 6 | Original amount kept; reduced part visible as partial write-off | `original_amount_paise`; reconciliation rows and counters | `test_reconciliation_shows…`; frontend `reconciliation.test.js` |
| 7 | Clear to the approver; customer told the actual amount | approval summary + Approvals line; notice from the booked amount | `test_a_reduction_applies…`, `test_the_customer_is_told…`; browser check |
| 8 | P0-02 and other approved rules preserved | write-off path unchanged; reduction ↔ write-off stale in both orders | `test_p0_02_write_off_controls…`; full regression |

## 4. Found while testing
**A1 (Medium, fixed).** `financial_approvals.submit_for_target` numbered a new request from all earlier requests for the target.
A second request that passed the "one waiting?" check before the first was stored, but counted after it, got the next number and
opened a second waiting request. This affected P0-02 write-offs too. It is now numbered from closed requests only: racers share one
key and the unique `_id` admits one. A deterministic test (`test_a_request_racing_past_the_waiting_check…`) fails on the old
numbering.

## 5. Changed files
- **Backend:**
  - `returns_routes.py`: `request_reduction`, `execute_reduction`, `reduction_reason`, `rupees_text`; initiate / retry / `reduce`
    routing; `initiate_case_as` no longer lowers; pending reduction on the Refunds list; the customer notice amount.
  - `financial_approvals.py`: kind, dispatch, effect check, numbering fix.
  - `admin_routes.py`: order-refund path; reason checked before a cancellation.
  - `reconciliation.py`: partial write-off visibility.
- **Frontend:** `AdminOperations.js`, `AdminOrders.js`, `AdminReconciliation.js`, `lib/reconciliation.js`.
- **Tests:**
  - New: `backend/tests/test_p03dc_od01_refund_reduction.py`.
  - Updated to the new policy (no assertion removed; each now also asserts the refusal of the old one-person lowering):
    `test_returns_refunds`, `test_p03e_refund_liability_cod_policy`, `test_p03_decision_closeout` (review1),
    `test_programme01_refund_integrity`.
  - `frontend/src/lib/reconciliation.test.js`: new labels.
- **Docs:** decision register, remaining-work register (P03DC-R02, B-013, P03DC-OD01-R1…R5, A1), completion matrix (D20, D21),
  roadmap, `FINANCIAL_STATE_MACHINE.md`, both permission matrices, engineering log, decision close-out report pointer, this
  report.

## 6. Verification
All on the isolated test MongoDB (127.0.0.1:27018), throwaway databases only.

| Gate | Command | Result |
|---|---|---|
| New suite | `~/.cache/hg-test/run_suites.sh test_p03dc_od01_refund_reduction` | **24 passed**; 6 consecutive runs clean |
| Changed suites | `run_suites.sh test_returns_refunds test_p03e_refund_liability_cod_policy test_p03_decision_closeout test_programme01_refund_integrity` | 25 / 27 / 24 / 11 passed |
| Full backend regression | `run_suites.sh $(bash ~/.cache/hg-test/all_suites.sh) test_p03dc_od01_refund_reduction` | **90 suites, 1,998 passed / 0 failed / 0 skipped** (previous gate 89 suites / 1,974; the new suite ran twice, 24 / 24, because the suite list already includes it) |
| Live server suites | `run_live.sh off …5 suites; run_live.sh on test_otp_auth test_health_dashboard` | **96 passed / 6 skipped / 0 failed** (unchanged) |
| Mutation checks | role check removed; `updated_at` pin removed from the pre-check and the write; reason check removed; old request numbering | every mutation fails a test (pin removed from the pre-check only: still refused by the conditional write, by design) |
| Frontend | `npx eslint src`; `CI=true npx craco test --watchAll=false`; `CI=true craco build` | 0 errors (2 known vendored warnings); **70 / 70** (67 + 3 new); build compiled successfully |
| pyflakes | changed backend files | no new warnings (4 pre-existing at `HEAD` in `admin_routes.py`) |
| Browser (desktop 1366 + mobile 390, strict) | `check_od1.py` against a throwaway API + production build | **17 / 17**; every console error / warning, page error, failed request and HTTP ≥ 400 captured; only the expected own-request approval 403 (exact URL, method, status, body) and its console line allowlisted; **0 other events**; API log 200 / expected 403 only, no tracebacks |

## 7. Remaining risks and limitations
- **R1:** case and reservation are two documents (no transactions). A crash between them leaves the reservation larger than the
  case, never smaller; finishing the approval or the sweep repairs it.
- **R2:** cases lowered before this change show as `reductions_without_approval` (attention) after deploy; review them once.
- **R3:** the P03E-R06 COD cap to collected cash is a system adjustment, not a reduction.
- **R4:** a waiting reduction does not block starting the refund at the full amount (the reduction then fails as stale). The
  order-refund path is two steps for a lower amount.
- **R5:** a reduction cannot be requested while a write-off waits; the reverse is allowed and safe.
- **Finished-after-takeover approvals:** the history keeps the first approver (`approved_by`); the audit record is written by
  whoever finished it.

No production data, deployment, migration, commit, push or merge.
