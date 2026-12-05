# HOME GENIES — Programme 03-F: financial integrity close-out

Date: 2026-12-04 · Repository `/home/guru/Desktop/home-genie` · Branch **`programme-03-payments-finance`** @ **`e105623`** (= `main`)
· **Uncommitted** (local working tree only; nothing staged, committed, pushed, merged, deployed or migrated).

**Programme 03 status: NOT complete.** Every Programme 03-F engineering item is implemented and tested, all Critical / High
findings are closed, and the gates are green, but three owner decisions are still open, so the closure criteria are not met (§10).

## 1. Scope and starting point
Directive "PROGRAMME 03-F: FINANCIAL INTEGRITY CLOSE-OUT" with one approved owner decision, **P03E-R06: "Approved: wait for actual COD cash
collection before reserving refund money."** Starting point `e105623`. At the start the working tree was clean and no other session
was writing. One machine reboot happened during the work; no state was lost.

## 2. Item-by-item disposition
| Item | Meaning (as audited) | Disposition | Evidence |
|---|---|---|---|
| **P03E-R06** | A COD refund case opened before the cash is confirmed reserved against the order total | **Approved · implemented · tested** (§3) | 7 `test_r06_…`, audit tests 2 / 5 / 7 (`test_p03f_closeout`) |
| **P03E-R07** | An opener that stalled > 120 s between reserving and inserting could lose its reservation | **Fixed**: re-reserve after insert, lower the case only if less is available (the case is not counted against itself, audit #4) | `test_r07_…`, `test_audit4_…` |
| **P03E-R09** (settlement balance pin) | `mark_paid` checked the balance on a read only | **Fixed** (§4) | 4 tests in `test_p03_settlement_snapshot` |
| **P03-A07** | A failed approval could not be retried after partial execution | **Fixed**: transient refusals (429 / 503 / 504) go back to `pending` only if nothing was written; partly applied requests stay `approving` and finish once; wallet credits finish an interrupted wallet move (audit #3) | `test_a07_…`, `test_audit3_…` |
| **P03-A09** | Manual payment by HomeGenie ID could pick an expired order; no post-check | **Fixed**: the automatic pick skips cancelled / refunded orders; post-check that this payment completed the order, including the late-payment case (audit #6). Money for a cancelled order can still be recorded order-specifically (`PUT /admin/payments/upi-confirm/{order_id}` → late-payment rule) | `test_a09_…`, `test_audit6_…` |
| **P03-A10** | Ledger not-supplied set omitted `returned_to_origin` | **Already fixed in 03-D** (verified, `ledger.NO_NEW_SALE_FULFILMENT`) | `test_p03d_…::test_f2_…` |
| **P03-A05** | Return-window policy changeable by `admin` (Medium) | **Open — owner decision D-05.** Restricting who may change it is a permission / policy change | — |
| **P03D-F4** | Holds reporting more than due could not complete | **Closed** (P03C-OD-02 Option A implemented in 03-E; verified) | `test_e3_…` (2) |
| **P03F-R05** | Obligation markers cleared while covered; nothing re-opens if the covering case closes without paying | **Made visible** (reconciliation counts only covering cases → Critical issue). Automatic re-opening = **owner decision P03B-OD-02** (not implemented) | `test_f_r05_…` |
| **P03F-R06** | ≤ 1 paisa rounding remainder per vendor share on excess-cash orders | **Deferred** to B-024 (ledger reversal arithmetic) | — |
| **P03F-R07** | Crash after COD resolution / hold close lost the audit record | **Fixed**: recovered once on the reviewer's retry (`recovered: true`); a concurrent retry can duplicate (P03F-A7b, Low) | `test_f_r07_…` |
| **P03F-R08** | Cash handed over after a hold was closed with 0 has no recording path | **Owner decision** — new question **P03F-OD-01** | — |
| **P03E-R08 / write-off maker-checker** | Closing a refund case without refund is single-person | **Open — P0-02** not decided, so not implemented | — |
| **P03C-FLAKY-01** | Concurrent identical carts: 4 orders instead of 5 at times | **Root-caused and fixed** (§7) | 15 / 15 consecutive passes |
| **P03E-FLAKY-02** | Read-only reconciliation check failed once in ~90 runs | **Root-caused and fixed** (§7) | deterministic reproduction; 7 suites × 3 under a 1 s TTL monitor |

## 3. P03E-R06 — no refund money reserved before COD cash
Behaviour, exactly as approved:
- **Before the cash.** A COD case may be opened and tracked before the cash is confirmed. `refund_holds[]` gets `{amount_paise: 0, requested_paise, awaiting_cash: true}`, and the case is marked `awaiting_cash`. ₹0 is reserved. Starting the refund is refused until the cash is in (03-D, unchanged).
- **Cash confirmed.** Confirmed means `payment_status` is paid, partially refunded or refunded, set by a COD collection or by a finance resolution. `order_completion` and the sweep call `sync_refund_holds` → `_activate_awaiting_hold`, which:
  - computes the room left in the cash actually collected: collected − refunded − other holds − legacy open cases;
  - activates the hold at `min(requested, room)` with a compare-and-set on `refund_hold_version` plus `$elemMatch` on the waiting hold;
  - lowers the case to that amount (never raises it) and records the event "Cash recorded: X paise reserved [of Y requested]".
- **Partial cash.** Only what was collected is reserved; two waiting cases never reserve more than the cash together, concurrent openers and activations included.
- **No cash, ever.** Nothing is reserved. A waiting hold whose case closed, or was never created after the grace period, is released.
- **Expected cash is never money.** No sale, vendor payable, commission, settlement or revenue entry is created from expected COD cash (`test_r06_expected_cod_cash_never_reaches_any_ledger`).
- **Crash recovery.**
  - A crash between activating the hold and updating the case is repaired by `sync_refund_holds`; the repair is pinned to the case amount it read, so it never raises a case lowered meanwhile (audit #5).
  - A reservation is pinned to the payment state and collected cash it read, so one computed before the cash cannot be written after it (audit #2).
- **Scope.** COD orders only; non-COD orders keep the earlier behaviour (an unpaid online order with a case is still an orphan liability; `test_p03b…::test_recon_detects_orphan_liability`).
- **Reconciliation.** Waiting cases are counted as `liabilities_awaiting_cash` (informational) instead of `liability_without_money_in`.

**Policy-driven test change (1).** One assertion in `test_p03d_cod_refund_integrity::test_f1_…` expected the waiting case to be *reported*. It now
asserts the approved behaviour instead: the case is `awaiting_cash`, ₹0 is reserved, it is not reported, and it is counted as waiting. The
refusal to start the refund before cash is unchanged and still asserted.

## 4. Settlement balance pin (P03E-R09)
The first version (an undo after the `paid` claim) was rejected by the independent audit (A1, Medium). The final design uses a payment
lease:
- **Lease.** `approved` → **lease** (`paying: {by, reference, at}`; the status stays `approved`). The settlement:
  - remains the vendor's one open settlement (unique index);
  - stays counted as in progress;
  - is invisible to the `paid`-only posting sweep.
- **Re-check.** The balance is read again with the same formula as the pre-check. If the settlement no longer fits, the lease is released and the refusal is audited (`settlement_pay_refused`, `balance_changed_during_payment`), with 409 "Nothing was recorded". Otherwise the settlement moves to `paid`, conditional on the same lease, and only then is the ledger entry posted.
- **Concurrency.** Other transitions (reject, fail, another pay) are refused while the lease is live. A lease left by a crash expires after 120 s, and any finance admin can then pay (once).
- **Reconciliation** now checks both directions: `paid_without_ledger_entry`, and the new `ledger_payment_without_paid_settlement`.
- **Evidence.** All four tests fail on `e105623`:
  - `test_p03f_balance_change_during_payment_records_nothing`;
  - `…_a_payment_in_progress_blocks_every_other_transition_and_the_sweep`;
  - `…_a_crashed_payment_lease_expires_and_the_settlement_pays_once`;
  - `…_recon_reports_a_settlement_payment_whose_settlement_is_not_paid`.

## 5. Write-off maker-checker and P0-02
Not implemented. P0-02 (which money actions need two people, including closing a refund case without refund) is not decided, so P03E-R08 stays
open and reconciliation keeps flagging such closures. Nothing was changed for it.

## 6. Reconciliation dry run (production-shaped, non-production data)
**Source.** A deterministic synthetic dataset (seed 303) built in a throwaway database on the isolated test MongoDB
(`backend/tests/test_p03f_reconciliation_dry_run.py`). No production data was used.

It holds about 1,000 orders in production shapes:
- online orders paid with their payment attempt, a fifth of them legacy float-only (no paise fields);
- vendor goods with keyed sale entries;
- COD orders collected with evidence, held, cash due, or cancelled before cash;
- partially refunded orders, and cancelled paid orders with legacy case records that have no reservation;
- 20 cases waiting for COD cash (R06);
- **250 cancellation obligations still to be turned into cases**, more than one sweep batch, with **a live sweep checkpoint left in the middle of them**.

**Seeded inconsistencies.** 9 kinds on 19 orders, 25 findings in all:

| Domain | Seeded kinds |
|---|---|
| Liabilities | cancelled money with no obligation; refund recorded without money in; liabilities exceeding money in; `refunded` without a refund |
| COD | COD resolved after cancellation; COD sale on an unsupplied group; COD excess without a refund case; open COD hold on a cancelled order; one evidence reference on two orders |

**Results.**
- Every seeded finding is reported, and nothing else is reported in the liabilities and COD domains: no false positives on the clean, legacy or waiting shapes.
- All 250 pending obligations are counted despite the checkpoint and batching.
- The 20 waiting cases are counted as informational.
- **Strictly read-only:** a whole-database fingerprint is unchanged, including `job_checkpoints`, `job_runs` and `job_failures`.
- Two runs give identical findings.

**Limitations.**
- The data is synthetic, not sampled from production.
- Volumes are about 1,000 orders, far below production.
- The wallets, withdrawals, settlements, stock and commissions domains were exercised for read-only behaviour only (no seeded issues). They have their own seeded tests in `test_p03_reconciliation` and the domain suites.
- **Before go-live, run the report on a production snapshot** (runbook).

## 7. Flaky tests
- **P03C-FLAKY-01.**
  - *Cause:* the 14 concurrent carts were identical, so they shared one checkout-submission fingerprint (duplicate-submission protection). Which request owns that fingerprint is timing-dependent, while the test asserted exactly 5 × 200 / 9 × 409.
  - *Fix:* each cart gets its own address, which gives distinct fingerprints; the exact 5 / 9 assertion is kept. A new test keeps identical carts and asserts what must always hold: never oversold, stock never negative, stock = 5 − orders made.
  - *Result:* 15 / 15 consecutive passes.
- **P03E-FLAKY-02.**
  - *Cause:* `tests/conftest.py` sets `ORDER_SUBMIT_WINDOW_SECONDS=0`, so every submission claim a test creates is already expired. MongoDB's own TTL monitor (every 60 s) deletes those claims at an arbitrary moment, so a whole-database read-only comparison whose window contains a TTL pass sees documents disappear. Measured exposure: 38 expired claims present and a window of about 0.5–0.7 s, i.e. about 1 % per run, which matches 1 failure in about 90 runs.
  - *Evidence:*
    1. the same failure was captured in this programme's full regression on a sibling suite (diff = `order_submissions` only);
    2. the FLAKY-02 test fails deterministically when exactly what the TTL monitor does (deleting the expired claims) happens inside its window;
    3. with the TTL monitor at 1 s, another fingerprint test in the same suite failed.
  - *Ruled out with evidence:* late-payment lease expiry, `_init_db` re-running on a request, auth / middleware writes, competing runs, sweep checkpoints, startup tasks.
  - *Fix (test infrastructure; no assertion removed):* `tests/fingerprint_util.py`. The seven Programme 03 read-only fingerprints leave out only documents MongoDB may expire within 5 minutes. Every other write is still detected, including writes to TTL collections with a later expiry (`test_flaky02_fingerprint_…`).
  - *Result:* the deterministic reproduction now passes, and all 7 suites passed 3 times each with the TTL monitor at 1 s.
  - *Diagnostics:* the FLAKY-02 test's assertions now print the reported issues and the changed collections if they ever fail.

No sleeps were added, and no assertion was weakened or removed.

## 8. Independent programme-wide audit (read-only agent, 2026-12-04)
**No Critical or High findings.** Every finding was checked against the code. Each fixed finding has a test that fails on the code before the
fix, for the reason the audit gave.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| A1 | Medium (new) | Settlement undo could leave `approved` + posted payment, or break the one-open index (500, later paid above balance via the sweep); recon blind to it | **Fixed** — lease design (§4); reverse reconciliation check |
| A2 | Medium (new) | Reservation computed from a read before the COD cash was recorded, written after it (reserved total against less cash) | **Fixed** — one read, pinned to payment state and cash |
| A3 | Medium (pre-existing, exposed by A07) | Wallet credit interrupted after its ledger row: retry reported "already applied" with the wallet unmoved; revert to pending allowed a reject | **Fixed** — keyed wallet move always attempted; partly applied never back to pending |
| A4 | Low | R07 re-check counted the case against itself | **Fixed** |
| A5 | Low | Activation repair could raise a case lowered meanwhile | **Fixed** (pinned to the amount read) |
| A6 | Low | Manual payment landing as a late payment reported as applied | **Fixed** |
| A7a | Low | Awaiting holds whose case closed / never existed never released | **Fixed** |
| A7b | Low | Concurrent retry can duplicate a recovered audit record | **Registered** (P03F-A7b) |

## 9. Tests and gates
| Gate | Command | Result |
|---|---|---|
| Focused | `~/.cache/hg-test/run_suites.sh test_p03f_closeout test_p03_settlement_snapshot test_p03f_reconciliation_dry_run …` | all pass (closeout **19**, settlement **15**, dry run **1**) |
| New tests failing on old code | `e105623` / pre-audit copy | 03-F items: 11 / 12 fail on `e105623` (the 12th, "expected cash never reaches a ledger", already held). Audit tests 6 / 6 fail on the pre-audit code. Settlement 4 / 4 fail on `e105623` |
| Full backend regression | each of 88 suites in its own process on the isolated test MongoDB (`all_suites.sh` + `run_suites.sh`) | **1,949 passed, 0 failed, 0 skipped** (03-E: 1,919 + 1 flaky; `e105623` added 4) |
| Live-server suites | `run_live.sh off test_regrequest_flow test_it11_emailless test_production_hardening test_upi_adminlogin test_cycle9_upi_ref` · `on test_otp_auth test_health_dashboard` | **96 passed, 6 skipped** (unchanged reasons) |
| Frontend | `CI=true REACT_APP_BACKEND_URL=https://api.example.test npm run quality` | exit 0 — lint 0 errors (4 vendored warnings), **67 / 67** tests, 13 build guards + config check, production build compiled |
| Browser | — | not required: no UI code changed (only server messages) |
| Static | `pyflakes` on every changed file | no new warnings (the 8 remaining are identical on `e105623`) |

Existing tests changed:
- `test_p03d…::test_f1` — policy-driven, §3.
- `test_stock_recovery` — the FLAKY-01 fix plus one new test.
- `test_p03b…::test_recon_clean_state…` — failure messages only.
- The seven Programme 03 fingerprint helpers now use the shared fingerprint.

## 10. Programme 03 closure assessment
| Criterion | Met? |
|---|---|
| Every Critical / High fixed and verified | **Yes** |
| Every Medium fixed or owner-accepted | **No** — P03-A05 (D-05) open |
| Required decisions resolved or excluded | **No** — D-05, P0-02 (write-off maker-checker, P03E-R08), P03B-OD-02 (automatic re-opening, P03F-R05) |
| Settlement pin verified | Yes |
| Reconciliation dry run done | Yes (synthetic; a production-snapshot run remains a go-live step) |
| Flaky tests root-caused / fixed or listed | Yes (both fixed) |
| All gates pass, no unexplained failure | Yes |
| Documentation accurate | Yes (§11) |
| No production deployment or migration | Yes |

**Update 2026-12-05:** the three decisions below were approved and implemented — see
`HOME_GENIES_PROGRAMME_03_DECISION_CLOSEOUT_REPORT.md` §7 for the current closure assessment (criteria met; uncommitted).

**Verdict (2026-12-04): Programme 03 is not complete.** Blockers, all owner decisions:
- **D-05**, or acceptance of P03-A05;
- **P0-02**;
- **P03B-OD-02**.

Non-blocking open items:
- P03F-OD-01 (new, Info);
- Low items deferred with a named programme: P03-A08, A11–A14, P03B-R07, P03C-R09 / R10 / R12 / R13, P03D-F6b / F7 / F8, P03F-R06, P03F-A7b, the V6 review items.

## 11. Documents updated
This report;
- `HOME_GENIES_REMAINING_WORK_REGISTER.md`, `HOME_GENIES_OWNER_DECISION_REGISTER.md` (R06 with the exact approved wording; P03F-OD-01);
- `FINANCIAL_STATE_MACHINE.md` (awaiting-cash reservations, settlement lease, approval retry);
- `HOME_GENIES_FINANCIAL_ARCHITECTURE_AUDIT.md` (03-F resolution);
- `HOME_GENIES_DEPLOYMENT_RUNBOOK_P1-01.md` (03-F operations, reconciliation checks);
- `HOME_GENIES_PROGRAMME_03D_…` and `03E_…` reports (notes);
- `ENGINEERING_LOG_BATCH12_ONWARD.md`;
- `HOME_GENIES_CURRENT_MODULE_COMPLETION_MATRIX.md`, `HOME_GENIES_MASTER_ROADMAP_CURRENT.md`.

## 12. Files changed (uncommitted)
- **Backend:**
  - `returns_routes.py` — R06, R07, audit 2 / 4 / 5 / 7a;
  - `order_completion.py` — activation on completion;
  - `reconciliation.py` — awaiting cases, P03F-R05 covering cases, settlement reverse check;
  - `finance_routes.py` — settlement lease, F-R07 audit recovery;
  - `financial_approvals.py` — A07, audit 3;
  - `admin_routes.py` — wallet credit completion, audit 3;
  - `shop_routes.py` — A09, audit 6.
- **Tests:**
  - new: `tests/test_p03f_closeout.py`, `tests/test_p03f_reconciliation_dry_run.py`, `tests/fingerprint_util.py`;
  - changed: `test_p03_settlement_snapshot.py`, `test_stock_recovery.py`, `test_p03d_cod_refund_integrity.py`, `test_p03b_liability_integrity.py`, `test_p03c_cod_integrity.py`, `test_p03e_refund_liability_cod_policy.py`, `test_p03_reconciliation.py`.
- **No** frontend, index or migration change.

## 13. Recommended next step
Owner decisions D-05 (or accept P03-A05), P0-02 and P03B-OD-02; then a short batch implementing whatever is decided and closing Programme 03.
Until then, no new programme starts (per directive). Commit only after owner review.
