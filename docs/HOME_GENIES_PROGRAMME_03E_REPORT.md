# HOME GENIES — Programme 03-E: refund liability reservations, approved COD policies, reconciliation UI, Programme 03 audit, V6 corrections

**Status (2026-11-30, pre-P03-F consolidation audit):** committed in `a3c6ded` and pushed to `main` on 2026-11-28 19:41 (owner instruction "commit and push into main"); statements below that say "uncommitted" describe the state when this report was written. Follow-up fixes from the consolidation audit were committed in `e105623` (§9).

**Programme 03-F note (2026-12-04, uncommitted):** the items this report left open are dispositioned in `HOME_GENIES_PROGRAMME_03F_REPORT.md` — P03E-R06 owner-approved and implemented, P03E-R07 / R09 fixed, P03E-FLAKY-02 root-caused (MongoDB's TTL monitor deleting already-expired test submission claims inside the read-only comparison window; the failure was in the test's fingerprint, not in reconciliation) and fixed, P03E-R08 still waits for P0-02.

Date: 2026-11-28 · Repository `/home/guru/Desktop/home-genie` · Branch **`programme-03-payments-finance`** @ `0d77886`
(= `main` = both `origin` refs; no branch moved) · Working tree **uncommitted** (03-C and 03-D preserved, 03-E and V6 added).
Checkpoint: `~/home-genie-checkpoints/hg-20261128-1734-pre-p03e-v6-full-worktree.tar.gz` (3,409 entries incl. `.git`; `node_modules`
and `frontend/build` excluded as regenerable; restore-tested: HEAD `0d77886`, 28 changed / untracked entries, identical diff,
identical untracked files, clean `git fsck`). Isolated test MongoDB only; no provider called.

Owner approvals applied in this batch (directive 2026-11-28): **P03C-OD-01 → Option C**, **P03C-OD-02 → Option A**; six V6 corrections.

## 1. E1 — refund liability concurrency (P03D-F5)
**Root cause.** Every refund-case opener (cancellation, vendor rejection / RTO, late payment, return, admin refund, now COD excess) read
the open-case total and then inserted its case: two concurrent openers could together promise more than the order holds (the booking
cap rejected the second only at confirmation — possibly after an external payout).
**Implementation (one authoritative mechanism, existing patterns).** `returns_routes.reserve_refund_hold` — before a case exists its
amount is reserved on the ORDER document (`refund_holds: [{key = case source key, amount_paise, kind, at}]`, compare-and-set on
`refund_hold_version`): `refunded + Σ holds + new ≤ refundable total` (COD: the cash collected) is checked and written in one
conditional single-document update; losers re-read and get only what is left (0 → no case). Legacy open cases without a hold still
count. `open_refund_case` reserves first (idempotent per key). The booking (`shop_routes._reserve_refund`) turns the case's hold
into refunded money in the SAME update. Closing a case without refund / lowering it releases / shrinks the hold after the case change
(`sync_refund_holds`; a crash in between leaves the reservation too large, never too small). A hold whose case never got created
(crash after reserving) is dropped after 120 s; the obligation markers re-open the case through the existing sweep (which reuses the
same key's hold). Sweep pass `refund_holds_sync`; reconciliation `refunds.refund_holds_out_of_sync`.
**Partial refunds** reserve exactly their amount; the remainder stays available. **No false completion:** a hold is never a refund.

## 2. E2 — cancelled order with an open COD hold (approved Option C)
`POST /api/admin/finance/cod-discrepancies/{id}/close-cancelled` (finance roles; reviewer ≠ reporter; attributed HomeGenie refused;
evidence reference + reason mandatory; cash > 0 needs courier / provider evidence). One conditional update on
`{cancelled, cod_discrepancy, hold open}`:
- **0 received** → hold `closed_not_collected`, outcome recorded, payment back to cash-due on the cancelled order (nothing owed);
- **X received** → X recorded as collected (`cod_collection.context = cancelled_order_outcome`), hold `closed_cash_received`, and the
  existing cancellation obligation marker in the same update → one G1 `cancel:<order>` case for X (reserved, capped at X). The
  legitimate amount due on a cancelled order is 0, so all of X is the customer's — a separate liability from any sale. No sale,
  vendor payable, commission or settlement eligibility (the order is cancelled and never completed).
The hold and its original evidence are kept; the outcome is added. Ordinary resolution of a cancelled order stays refused. Repeat →
404 (nothing open); concurrent closes → one outcome. Audited (`cod_hold_closed_on_cancelled_order`). Crash after the record → the
marker sweep opens the case.

## 3. E3 — excess COD cash (approved Option A)
Resolution `confirm_excess` (finance, reviewer ≠ reporter, courier / provider evidence): `valid_supply_amount` = goods actually
supplied; `legitimate_amount_due = expected_cod_paise(order)` (supplied goods + the existing COD fee rule — unchanged);
`eligible_sales = min(cash, due)`; `excess = cash − due` (integer paise). In ONE update: cash recorded, `cod_expected_paise = due`,
`cod_excess_paise`, marker `cod_excess_due`; then one refund case `codexcess:<order>` (kind `cod_excess`) — re-opened by the sweep after
a crash. Guarantees: `ledger.post_order_collected` scales sales only DOWN (short collection), never up; commission base = supplied
goods (C-8); `collection_is_proven` accepts cash above due only when the excess is recorded as owed; the refund pro-rating basis
excludes the excess; refunding the excess claws back no commission and posts no vendor entry (`excess_only` booking); refund ceiling =
cash collected when it exceeds the total. Excess is never vendor revenue, commission, settlement money or platform revenue.

## 4. E4 — finance reconciliation screen
`/admin/finance/reconciliation` (new `AdminReconciliation.js`, helpers `lib/reconciliation.js`): summary, per-domain status and
counts, severity, issue list across domains with domain / severity / reason filters, search, pagination, detail view (all fields,
₹ from integer paise by string arithmetic, detected state, links to the order page), remediation text, refresh, system-integrity
panel, 390 px card layout. Finance roles only (mirrors `finance_routes.FINANCE_ROLES = {super_admin, accounts_admin}`; others see
"Finance administrators only" and no request is sent). GET only — no repair, refund, payment, settlement or status action.

## 5. E5 — consolidated Programme 03 audit (independent, read-only, whole finance lifecycle)
Verdict: **Programme 03 not complete** (below). Findings and outcome:

| # | Severity | Finding | Outcome |
|---|---|---|---|
| A1 | **High** (new in 03-E) | The ledger repair sweep (`reconcile_ledger`, every maintenance run) posted vendor refund shares for an excess-cash refund — vendors would lose a share of a legitimate sale | **Fixed** — excess refunds never post vendor shares (also skipped by the dry-run count). Test `test_a1_…` |
| A2 | **High** (new path) | Cash recorded on a cancelled order (Option C close) let the repair sweep post a SALE and a vendor COMMISSION for delivered groups of a cancelled order | **Fixed** — `_sale_eligible` never posts a new sale on a cancelled order (completion audit already excluded them). Test `test_a2_…` |
| A3 | Medium / High (new) | Cash above the order total on a cancelled order: the cancellation case was capped at the total, the rest unowed | **Fixed** — recorded as excess, the one cancellation case covers all of it. Test `test_a3_…` |
| A4 | Medium (new impact) | The admin Refund action could pick up and lower the `cod_excess` case | **Fixed** — never picked. Test `test_a4_…` |
| A5 | Medium (new) | A booked-but-not-yet-confirmed case counted twice (inside `refunded` and as an open legacy case), so new reservations came out short | **Fixed** — booked events excluded. Test `test_a5_…` |
| A6 | Low / Medium | A case opened before COD cash is recorded (03-D F1) reserves against the order total; a later short acceptance lowers the ceiling | Open — booking cap prevents money leaving; `liabilities_exceed_money_in` reports it. Remaining work P03E-R06 |
| A7 | Low | An opener stalled longer than 120 s between reserving and creating its case could lose its reservation | Open (booking cap still protects money) — P03E-R07 |
| A8 | Info | Case-less booking path is dead code; resolving a case as "no refund" is a single-person write-off (owner decision P0-02 already asks); settlement `mark_paid` balance check unpinned (pre-existing, low); reconciliation's refunds dry run bounded to 20 s | Registered |
Checks that held: reconciliation read-only; maker-checker on refund cases and settlements; COD write guards; excess never scales a
sale; booking capped and pinned to money-in; cancellations pinned to the payment state.
**What remains before Programme 03 can be complete:** commit 03-C…03-E (owner); remaining work A6 / A7 / P03-A05…A14 (register);
owner decisions D-02, D-03, P0-01…P0-04, P1-02…P1-05, P03-OD-01…05, P03B-OD-01, P0-02 (write-offs); production P1-01 and a
reconciliation dry run on a production snapshot before go-live (legacy cases without reservations).

## 6. V6 corrections
Six approved corrections delivered and tested in isolation — details, root causes, security review and open questions:
`HOME_GENIES_V6_CORRECTIONS_REPORT.md`.

## 7. Tests (final code)
| Run | Result | Baseline |
|---|---|---|
| Dedicated: `test_p03e_refund_liability_cod_policy` | **23 passed** | new |
| Same suite on the pre-03-E code (checkpoint copy, first 18 tests) | **17 failed**, 1 passed (the cancel / vendor-rejection race, already safe) | — |
| V6 suites: `test_v6_01_image_upload` 47, `test_v6_02_03_vendor_city_staff` 27, `test_v6_04_notifications` 16 | **90 passed** | new |
| Full backend regression (86 suites, own process each) | **1,919 passed, 1 failed, 0 skipped** — the failure: `test_p03b_liability_integrity::test_recon_clean_state_has_no_false_positive_and_is_read_only` (unchanged since P03-B); passed in 14 / 14 re-runs (8 alone, 6 whole-suite through the same runner); the runner did not capture its assertion, so the cause is **unexplained** — recorded as P03E-FLAKY-02. Equivalent 1,920 = 1,807 (03-D) + 113 new | 82 suites / 1,807 |
| Existing tests adjusted (assertions unchanged) | 4 tests built over-promised refund cases through `open_refund_case`, which the E1 invariant now forbids; their over-promised case is seeded as a pre-03-E record so they keep proving the booking cap / detection (`test_programme01_refund_integrity` ×2, `test_p03b_liability_integrity` ×2, `test_programme01_cross_module` ×1) | — |
| Live-server suites | **96 passed, 6 skipped** | 96 / 6 |
| Frontend `npm run quality` with `CI=true` | exit 0 — lint 193 files, 0 errors, 4 vendored warnings; **67 / 67** unit tests (13 suites); build guards 14 ✓; production build compiled | 15 tests / 4 suites |
| Browser (test build + throwaway API; desktop 1366 + mobile 390) | **12 / 12 pass** (actions menu, reconciliation page incl. refusal for a non-finance admin, notification delete, state / city, staff checklist, honest upload error); no console errors, no overflow | — |
| Static analysis (pyflakes, 25 changed / new backend files vs `0d77886`) | no new findings; 5 earlier findings gone | — |
**Not verified:** a successful image upload against a real Emergent or Cloudinary store (fakes only; production configuration
unknown); replica-set behaviour (not relied on); the five E5 audit-fix tests were written after the fixes (they encode the audit's
scenarios; not run against the intermediate code).

## 8. Remaining work, next batch, readiness
**Remaining (register):** P03E-R06 (reservations before COD cash), P03E-R07 (slow opener), P03E-FLAKY-02, P03C-FLAKY-01, P03-A05…A14,
P03D-F6b / F7 / F8, P03C-R09 / R10 / R12 / R13, P03D-UX-01 → **done** (reconciliation screen), V6 review L1 / L2 / L3 / L6.
**Owner decisions:** P03C-OD-01 / -02 **approved and implemented**; open: 56 (29 launch blockers). New questions (not decisions):
referral-code management screen; production image store; credit-menu visibility.
**Next recommended batch — P03-F "Programme 03 close-out":** objective — finish Programme 03 to "Engineering complete" so it can be
committed and audited as a whole. Priority: High. Dependencies: owner commit of 03-C…03-E. Scope: P03E-R06 / R07 (reservation
policy for pre-collection cases; opener lease), P03-A05 / A07 / A09 / A10, settlement `mark_paid` balance pin, write-off maker-checker
if P0-02 is answered, reconciliation dry run against an anonymised production-shaped dataset, flaky-test root causes (P03C-FLAKY-01,
P03E-FLAKY-02). Acceptance: every Programme 03 High / Medium closed or owner-accepted; dedicated + full regression + live + frontend +
browser green; Programme 03 report "complete except owner decisions"; nothing deployed.
**Readiness:** local only. Not deployed, not committed. Production gates: P1-01; an image store for uploads; launch decisions (29).

## 9. Pre-P03-F consolidation audit (2026-11-30)
Scope: the committed changeset `a3c6ded` (03-C, 03-D, 03-E, V6 — 76 files; no secrets, environment files, logs, binaries or build output;
one generated artifact, `frontend/src/data/indiaCities.json`, intended). Two fresh, independent, read-only audits (financial; security)
that were not given earlier conclusions. **No Critical or High.**

| # | Severity | Finding | Outcome (uncommitted, pending owner approval) |
|---|---|---|---|
| F1 | **Medium** (introduced in `a3c6ded`) | Commission never credited on an excess-cash COD order: the commission proof read a trimmed order without `cod_excess_paise`; the plan froze uncompleted | **Fixed** (`commission.py`, `order_completion.py` projections). Test `test_f1_…` (fails on `a3c6ded`). Plans already frozen in production, if any, are completed by the existing daily release sweep (`commission_plans_resume`) once deployed |
| F2 | Medium (policy) | A refund case opened before COD cash is recorded reserves against the order total; a later short acceptance leaves reservations above the cash | = P03E-R06 → P03-F (needs the owner's choice: no reservation before cash, or shrink with the resolution). Booking cap still protects money; reconciliation reports it |
| F3 | Low / Medium (introduced) | A retry of "cash collected" on a cancelled order closed with cash could write a false `cod_collected` audit | **Fixed** (`shop_routes._cod_already`). Test `test_f3_…` (fails on `a3c6ded`) |
| F4 | Low (pre-existing) | Reconciliation dry runs resumed after a live sweep's checkpoint, silently skipping earlier records | **Fixed** (`sweeps.run_sweep`: dry runs always make a full pass). Test `test_f4_…` (fails on `a3c6ded`) |
| F7 | Low (introduced) | Legacy one-step fully refunded cancelled COD orders flagged critical | **Fixed** (`reconciliation.cod`). Test `test_f7_…` (fails on `a3c6ded`) |
| F5, F6, F8, F9 | Low / Info | Markers cleared when no case opened; 1-paisa reversal remainder on excess orders; audit lost after a crash in two finance actions (order keeps who / when); cash handed over after a zero close has no path | Registered (P03F-R05 … R09) |
| S1 … S6 | Low / Info (security) | Old profile photos stay public; storage quota abuse; URL from host header; referral API still callable by all admin roles after the UI removal; Emergent worst-case time over 60 s; Cloudinary redirect not pinned to our cloud | Registered (V6-R-L1, L2, P03F-S2, S4, S5, S6) |
Verified as holding (both audits, with file:line evidence in the audit notes): COD write guards and pins; Option C and Option A as
approved; 03-D refund-state rules; reservation compare-and-set, conversion and idempotency; excess never in sales / commission /
vendor / settlement; reconciliation read-only and finance-gated; V6 authorization on every action, no secret reaches the frontend,
notification ownership and dedupe intact, staff permissions enforced at save and action time.

