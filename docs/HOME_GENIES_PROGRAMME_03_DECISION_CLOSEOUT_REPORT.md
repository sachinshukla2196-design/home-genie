# HOME GENIES — Programme 03 decision close-out (2026-12-05)

Branch `programme-03-payments-finance` over `e105623`. **Uncommitted** (on top of the uncommitted Programme 03-F work, which is
preserved unchanged except where these decisions required it). No production data, deployment, migration, push, merge, real
transaction or customer contact. Scope: only the three owner decisions approved in the "Programme 03 decision closeout" directive.

## 1. D-05 — who may change the return window
**Approved:** only the specifically authorised admin role may change the return window; a reason is required; an audit record is kept.

**Behaviour now**
- The authorised role is **super_admin**. It is defined once in `core.RETURN_WINDOW_ROLES` and mirrored in `frontend/src/lib/roles.js` as `returnWindow`; the sync test checks the two match.
  - This is engineering's reading of "the specifically authorised role". It follows the recommendation in `OWNER_DECISION_REGISTER.md` (D-05: "super admin only, audited").
  - If the owner names another role, only that constant changes.
- The rule covers both return-window settings:
  - `returns_policy.window_days`: customer returns and payout eligibility, `PUT /api/admin/returns/policy`;
  - `business_settings.return_window_days`: the commission hold frozen into each plan, `PUT /api/admin/settings`.
- A change requires:
  - the authorised role, otherwise 403;
  - a reason of 5–300 characters, otherwise 400.
- The change is recorded three ways:
  - a history entry (`window_history` / `return_window_history`: old, new, reason, by, role, at), written **in the same update** as the new value, so a crash cannot lose it;
  - a `return_window_changed` audit record carrying the reason;
  - the existing policy / settings audit record, which now also carries the reason.
- Concurrency:
  - a compare-and-set on the policy version and on the stored window, so a concurrent change is refused (409), not overwritten;
  - an unchanged window is never rewritten.
- Other roles keep their other rights:
  - an admin still edits the other returns-policy fields; `window_days` is now optional and omitted means unchanged;
  - an accounts admin still edits the other money settings.
- Screen (Settings): the window field is locked for other roles with a note. When it is changed, a "Reason for changing the return window" field appears and is required.

## 2. P0-02 — maker-checker for actions that reduce or remove an obligation
**Approved:** maker-checker for high-risk or irreversible financial actions, at minimum refund write-offs and other actions that reduce
or remove a financial obligation; the initiator never approves their own action.

**Behaviour now**: both actions use the existing `financial_approvals` framework. It enforces requester ≠ approver on the server, claims each request with compare-and-set, takes over stale claims (never by the requester), and retries transient refusals.

**Closing a refund case without a refund** (`refund_writeoff`)
- Applies from `awaiting_review`, `initiated` or `failed`. "Close" only *requests* it, and there is one waiting request per case.
- A different finance admin approves it.
- The approval is pinned to what the requester saw: the case's state, its amount and any confirmation claim. A case that moved on is never written off by it; the approval fails and nothing changes.
- The approver sees the case's original amount if it was lowered earlier.
- The write-off itself is a compare-and-set, idempotent if retried after a crash, and recorded on the case (`writeoff{requested_by, approved_by, approval_id, amount, original amount}`).
- An approval whose effect has started is never marked `failed`; it can only be finished.
- Closing a *paid* (confirmed) case stays one finance step.

**Marking a duplicate captured payment refunded** (`duplicate_refund`)
- Requested by one finance admin, applied only after a different one approves.
- Conditional on the payment still being refund-due.
- The audit record is written exactly once, including after a crash.

**Lowering a refund case's amount when starting it** (found by the independent review)
- Lowering is an obligation reduction, so it is now recorded on the case (`original_amount_paise`, never overwritten, plus `amount_changes`), audited with both amounts, and shown in Operations → Refunds ("lowered from ₹…").
- Only a finance admin who is not an initiator can confirm the lowered refund (existing rule).
- Who may lower is not changed. That is decision P03DC-OD-01 (e).
- **Later update (2026-12-07):** P03DC-OD-01 (e) was approved and implemented (uncommitted): lowering is now requested by a finance admin with a reason and applied only after a different finance admin approves it. See `HOME_GENIES_P03DC_OD01_REFUND_REDUCTION_REPORT.md`.

**Inventory of money actions**

| Already two-person (unchanged) | Single-person, not an obligation reduction (unchanged; owner question P03DC-OD-01) |
|---|---|
| Refund confirm (initiator ≠ confirmer) | Commission release-now / hold |
| Legacy Refund action (maker step only) | UPI claim reject |
| Wallet credit, vendor ledger adjustment | Settlement / withdrawal steps (own separation rules) |
| COD hold resolve and close-cancelled (reporter ≠ reviewer) | Finance policy `require_dual_approval` toggle |
| Vendor bank change (vendor requests, finance decides) | Other money settings (with P0-03) |
| UPI claim confirm, KYC verify (submitter / editor ≠ verifier) | |

## 3. P03B-OD-02 — re-opening a covered obligation
**Approved:** when a case covering a refund obligation closes without a refund, re-open the obligation automatically, show the
follow-up clearly, and prevent duplicate obligations or refunds.

**Behaviour now**
- **Coverage is recorded.** When G1 (cancellation), a late payment or G2 (vendor rejection / return to origin) opens less than it would have because other open cases already promise the money (approved rule, unchanged), the covered part is recorded on the order. The record (`refund_coverage`) holds the obligation key and kind, the amount covered, the covering cases and what each promised at that moment. It is written once, before the obligation's own case is opened and before its marker is cleared.
- **The re-open.** When a covering case is closed without a refund, **one** case `reopen:<obligation key>:<closed case id>` opens. It has the obligation's own kind and vendor, sits in `awaiting_review`, and is reserved like every case. Its amount is:

  `min(coverage not yet re-opened, what the closed case covered, refundable − open cases)`

- **Never twice:**
  - the unique source key;
  - the amount is first claimed on the coverage record with compare-and-set (`refund_coverage_version`), then the case is opened for exactly the claim; a crash between the two is finished from the claim;
  - the order's reservation invariant (refunded + reservations ≤ refundable);
  - the late-payment sweep treats a re-opened late obligation as its own case, so a deliberate two-person write-off of it is final.
- **What does not re-open anything:**
  - a covering case that was paid;
  - writing off the obligation's *own* case, because that is a deliberate two-person decision.
- **Shown clearly:**
  - an admin notification ("Refund owed again");
  - a `refund_obligation_reopened` audit record;
  - an "Owed again: case … was closed without a refund" badge in Operations → Refunds;
  - a reconciliation count `obligations_to_reopen` (needs attention; dry run, writes nothing).
- **Recovery:** the write-off does the re-open at once. If that is interrupted, the obligation sweep finishes it; the sweep also runs on the Refunds page and in the daily cron. New partial index `orders_refund_coverage_open`.

## 4. Tests
- **New suite:** `backend/tests/test_p03_decision_closeout.py`, 24 tests.
  - D-05 (3): role, reason, history and audit, concurrent change.
  - P0-02 (7): requester ≠ approver, non-finance refused, a repeat returns the waiting request, rejection then a new request, concurrent approvers, stale request, crash then finish once, paid close unchanged, duplicate refund.
  - P03B-OD-02 (7): full / partial / paid cover, own case, G2 vendor lines, interrupted re-open plus a dry-run fingerprint, race with the coverage record.
  - Review fixes (7): one per finding.
- **Each rule's test fails when the rule is removed.** Mutation runs on a scratch copy: write-off single-step, no re-open, any role / no reason, maker may approve, no coverage cap, no policy compare-and-set, write-off not idempotent, and each of the seven review fixes reverted. Every one makes the intended tests fail.
- **Existing tests updated, all policy-driven, no assertion removed:**
  - `test_returns_refunds` (2): window by super admin with a reason; write-off via approval;
  - `test_programme01_refund_integrity`, `test_refund_return_controls`, `test_p03e_refund_liability_cod_policy` (2; the crash point moved into the approved write-off), `test_admin_operations_batch7` (duplicate refund): write-off / duplicate via approval;
  - `test_admin_governance_batch2`, `test_commission_model`: the window is a super-admin change; invalid values still refused (422);
  - `test_p03f_closeout`: the F-R05 test split into *re-opened* plus *legacy coverage still reported*;
  - `test_w7_role_sets_in_sync`: `returnWindow` mapping;
  - `p01_harness`: `approve` / `writeoff` helpers.

## 5. Independent review (read-only agent)
No Critical findings. One High (pre-existing, made worse), two Medium and four Low. All are fixed, each with a test that fails when its fix is reverted (`test_review1…7`). Details: remaining-work register P03DC-A1…A7.

## 6. Gates (all on the isolated test MongoDB, 127.0.0.1:27018)
| Gate | Command | Result |
|---|---|---|
| Full regression | `~/.cache/hg-test/run_suites.sh $(bash ~/.cache/hg-test/all_suites.sh)` | **89 suites, 1,974 passed / 0 failed / 0 skipped** (03-F: 88 / 1,949; +24 new, +1 from the F-R05 split) |
| Live server suites | `run_live.sh off test_regrequest_flow test_it11_emailless test_production_hardening test_upi_adminlogin test_cycle9_upi_ref`; `run_live.sh on test_otp_auth test_health_dashboard` | **96 passed / 6 skipped** (unchanged) |
| Frontend quality | `CI=true REACT_APP_BACKEND_URL=https://api.example.test npm run quality` | exit 0: lint 0 errors (4 vendored warnings, unchanged), 67 / 67 tests, build guard, production build |
| Static check | `python -m pyflakes backend/*.py` vs `HEAD` | 26 / 26, identical messages: no new warning |
| Browser check | Playwright on a throwaway build, API and database; desktop 1366 and mobile 390 | **19 / 19**: window locked for accounts admin; reason required then saved with history; close-without-refund only requested; requester cannot approve; second admin applies it; obligation re-opened once and badged; lowered amount shown; no console errors; no mobile overflow |

## 7. Programme 03 closure assessment (criteria of the 03-F report §10)
| Criterion | Met? |
|---|---|
| Every Critical / High fixed and verified | Yes (incl. review A1) |
| Every Medium fixed or owner-accepted | Yes: P03-A05 fixed (D-05); review A2 and A3 fixed. **P03-A06** keeps severity "to confirm" (which admin role verifies KYC / bank details; verification is already two-person). It belongs to D-06, Programme 02's KYC scope, and was not a closure blocker in 03-F; the owner should confirm |
| Required decisions resolved or excluded | Yes: D-05, P0-02, P03B-OD-02 approved and implemented |
| Settlement pin, reconciliation dry run, flaky tests | Yes (03-F, unchanged) |
| All gates pass, no unexplained failure | Yes (§6) |
| Documentation accurate | Yes (§9) |
| No production deployment or migration | Yes |

**Verdict:** Programme 03 **meets its documented closure criteria**. It is recorded as **"Engineering complete — closure criteria met;
awaiting owner review and commit approval"**, not "Complete". The precise open gates:
1. owner review of this report and of 03-F, and commit approval (everything since `e105623` is uncommitted);
2. **P1-01**: verified production backup plus the index migration, which also creates `orders_refund_coverage_open`. This gates any deployment;
3. a reconciliation dry run on a production snapshot (a go-live step from 03-F);
4. owner confirmation of P03-A06's severity (with D-06).

Non-blocking: P03DC-OD-01 (whether further single-person actions need two people), P03F-OD-01, and the Low items with a named programme.

## 8. Residual risks and limitations
- **P03DC-R01:** obligations covered *before* this change have no coverage record, so they are not re-opened automatically. A cancelled paid order left uncovered is still reported (`cancelled_order_with_captured_money_and_no_obligation`). An old vendor-rejection or late-payment remainder is not reported by that check.
- **P03DC-R02:** a covering case lowered and then *confirmed* for less is not re-owed for the difference. The decision covers closing without a refund. The reduction is now recorded, audited and shown.
- **P03DC-R03:** until the migration creates the new index, the re-open sweep's selection is unindexed. This affects performance only.
- **P03DC-R04:** Operations → Duplicate payments still offers "Record refund" while a request waits. The server returns the waiting request.
- **P03DC-R05:** the late-payment re-open has one end-to-end test (review #3) but no partial-coverage test.
- The authorised role for D-05 is engineering's reading (super_admin). It is one constant if the owner intends another role.
- Approvals for write-offs take the second admin's time. A write-off now always needs two finance admins, and there are two finance roles (super_admin, accounts_admin).

## 9. Documents updated
Decision register (D-05, P0-02 and P03B-OD-02 approved and implemented; P03DC-OD-01 added; counts 57 → 55, launch blockers 29 → 27) ·
remaining-work register (P03-A05, P03E-R08, P03F-R05 closed; B-013, O6; P03DC-R01…R05, P03DC-A1…A7) · completion matrix (O6 status;
D21, D38, D39 evidence) · roadmap (Programme 03 row and update) · financial state machine (write-off, re-open) · engineering log ·
03-F report (pointer to this report).

## 10. Files changed in this batch (uncommitted)
- **Backend:** `core.py`, `returns_routes.py`, `admin_routes.py`, `financial_approvals.py`, `shop_routes.py`, `reconciliation.py`, `db_indexes.py`.
- **Frontend:** `src/lib/roles.js`, `src/lib/reconciliation.js`, `src/pages/admin/AdminSettings.js`, `src/pages/admin/AdminOperations.js`.
- **Tests:**
  - new: `tests/test_p03_decision_closeout.py`;
  - updated: `tests/p01_harness.py`, `test_admin_governance_batch2.py`, `test_admin_operations_batch7.py`, `test_commission_model.py`, `test_p03e_refund_liability_cod_policy.py`, `test_p03f_closeout.py`, `test_programme01_refund_integrity.py`, `test_refund_return_controls.py`, `test_returns_refunds.py`, `test_w7_role_sets_in_sync.py`.
- **Docs:** this report, plus the documents in §9.
