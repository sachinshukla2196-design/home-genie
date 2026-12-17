# HOME GENIES — Phase 5: ledger, reconciliation, commissions, benefits, settlements and withdrawals

Work order: "Master implementation & production readiness instruction" (2026-12-15), Phase 5 only (brief sections 8, 9, 11, 12).
Nothing is committed, pushed, merged or deployed. No production database was read or written. The only database touched
outside the test database was the local demo database `hg_local_demo_test` (journal sync, then a re-seed).

**Phase 5 is partly complete.** Done: withdrawals, compliance suspension, the governance rules, the central journal, the
financial dashboard and the HG and vendor statements. **Not built:** COD collection agents and three-way COD
reconciliation (5d), because they need business decisions first (section 9). Razorpay test/live separation and "Razorpay as
the primary gateway" are open findings and are unchanged.

## 1. What was built, by rule

### 1a. Withdrawals (brief §9)
| Rule | Where | Test |
|---|---|---|
| No minimum amount. KYC and bank verification are re-checked before approval and before payout. | `wallet_routes.request_withdrawal`, `admin_routes.review_withdrawal` (existing) | `test_withdrawal_controls`, `test_p03_withdrawal_requests` |
| Maker-checker: the approver cannot also mark the payout as paid. | existing | same |
| **Rejection needs a reason (≥ 10 characters).** The reason is stored (`rejection_reason`), shown to the HG on her Withdrawals page and sent in her notification. The held amount returns once. | `admin_routes.review_withdrawal` | `test_rejection_needs_a_reason_the_homegenie_sees_and_returns_the_amount_once` |
| **New: "Payout failed"** (bank returned the transfer) on a *paid* request. A reason is required. The amount returns to *available* **exactly once**: atomic `applied_ops` guard, a credit ledger row `withdrawal_failed:{id}`, `total_withdrawn` reduced. Clicking twice or concurrently gives one credit. | `admin_routes._mark_payout_failed` | `test_a_failed_payout_restores_the_amount_exactly_once_and_the_wallet_still_reconciles`, `test_concurrent_failed_payout_clicks_restore_once`, `test_only_a_paid_withdrawal_can_fail` |
| Wallet reconciliation and the intent sweep understand failed payouts (two new drift checks). | `wallet_reconcile.py`, `withdrawal_intents.py` | same |

### 1b. Compliance suspension (brief §8)
| Rule | Where | Test |
|---|---|---|
| An Admin or Super Admin suspends an approved HG for fraud or a policy violation. Reason (10–1,000 characters) and at least one evidence line are mandatory. Finance and support roles get 403. | `hg_programme.suspend_for_compliance`, `POST /api/admin/homegenies/{id}/compliance-suspension` | `test_only_admins_suspend_and_reason_and_evidence_are_mandatory` |
| While suspended, shop, links, orders, sales and commission recording continue. **Money out stops**: no withdrawal request, approval or payout, and no reward redemption. | `hg_programme.money_out_block` used by `wallet_routes`, `admin_routes`, `rewards.redeem` | `test_compliance_suspension_holds_money_but_keeps_sharing_and_only_an_admin_reactivates` |
| Only an Admin or Super Admin reactivates, with a written resolution. | `reactivate_after_compliance`, `POST …/compliance-reactivation` | same |
| If the HG also has the Phase 4 purchase suspension, **both** must clear before money can go out. | `money_out_block` | `test_with_both_suspensions_both_must_clear` |
| History is append-only (`hg_suspension_history`): reason, evidence, actor, role and dates. The internal reason and evidence are **not** sent to the member or to non-approver admins. | `hg_programme`, `auth_routes./me`, `admin_routes.admin_users` | same |

### 1c. Governance and need-to-know (brief §11–12)
| Rule | Where |
|---|---|
| A manual wallet credit or vendor adjustment needs **evidence**, plus a **Super Admin** checker who is not the maker. | `financial_approvals.SUPER_ADMIN_CHECK_KINDS`, `admin_routes.WalletCreditBody`, `finance_routes.AdjustmentIn` |
| Only a Super Admin can change money-policy settings (commission %, benefit %, COD fee, withdrawals on/off, …). A Finance Admin applies the rules but cannot alter them. | `admin_routes.admin_update_settings`; settings screen locked |
| Only a Super Admin approves a vendor commercial agreement. | `commercial_terms.approve` |
| Need-to-know: the withdrawals list, the payments, commissions, wallet and withdrawals reports, vendor ledgers, settlements, the journal and the dashboard are now **finance only** (super_admin, accounts_admin). | `admin_routes`, `finance_routes` |

### 1d. Central double-entry journal (brief §12) — `backend/journal.py`
- **Append-only.** There is no update or delete path. Each entry's id is its source key, so reposting the same entry is a no-op
  and reposting *different* lines under an existing key is refused.
- **Balanced.** Each entry has debits equal to credits in integer paise, uses only known accounts, and gives each line exactly
  one side. Anything else is refused before it is stored.
- **Source reference.** Every entry carries `source` (collection, refund event, vendor-ledger key or wallet op-key).
- **A projection of the existing immutable ledgers.** Order collections, completed customer refunds, `vendor_ledger` rows and
  `wallet_transactions` rows are mapped into balanced entries. The 10 % commission, 30 % benefit, reversals, releases,
  withdrawal holds, payouts and failed payouts each have their own account.
- **Kept current.** The release job syncs the journal on each run, and finance can sync on demand.
- **Reconciliation** (`/admin/finance/journal/reconcile`) checks:
  - the whole journal and each entry balance;
  - each vendor's payable equals its `vendor_ledger` total;
  - HG available equals wallet available;
  - HG pending plus reserved equals wallet pending;
  - no paid order is missing its collection entry.
- Trial balance and entry listing come with date filters.

### 1e. Financial dashboard and statements (brief §12, §9)
- `/admin/finance/dashboard` (finance only) is computed from the journal, with a date filter. It shows:
  - collections and refunds;
  - vendor payable and settlements;
  - platform income: vendor commission and COD fees;
  - HG money: 10 % and 30 % earned, reversed, released, pending, held and available;
  - withdrawals paid and failed;
  - a reconciliation banner;
  - PDF and Excel export (audited).
- Collection-agent expenses are shown as "not recorded", because 5d is not built.
- HG statement: PDF and Excel with a date filter, own rows only, on the Withdrawals page. A suspended HG can still download it.
- Vendor statement: PDF and Excel with a date filter, own vendor only, on Finance → Statements.
- Spreadsheet cells are always text, so a name like `=HYPERLINK(…)` cannot run as a formula.

## 2. Files changed (Phase 5; all uncommitted)

**New**
- `backend/journal.py`
- `backend/statement_files.py`
- `backend/tests/test_phase5_journal.py` (11 tests)
- `backend/tests/test_phase5_withdrawals_compliance.py` (7 tests)
- `frontend/src/pages/admin/AdminFinanceDashboard.js`
- `frontend/src/components/ComplianceDialog.js`
- `frontend/src/pages/Withdrawals.test.js`
- `docs/HOME_GENIES_PHASE_5_REPORT.md`

**Backend changed**
- `hg_programme.py`
- `activation_routes.py` (compliance routes)
- `server.py`
- `admin_routes.py`
- `wallet_routes.py`
- `rewards.py`
- `auth_routes.py`
- `financial_approvals.py`
- `finance_routes.py`
- `commercial_terms.py`
- `cron_routes.py`
- `wallet_reconcile.py`
- `withdrawal_intents.py`
- `requirements.txt` (+`openpyxl==3.1.5`, `reportlab==4.2.5`, `et-xmlfile==2.0.0`, `chardet==7.7.0`; existing lines unchanged)

**Frontend changed**
- `App.js`
- `components/AdminLayout.js`
- `components/UserActionsMenu.js` (+ test)
- `i18n/translations.js` (en + hi)
- `pages/Withdrawals.js`
- `pages/admin/AdminWithdrawals.js`
- `pages/admin/AdminUsers.js`
- `pages/admin/AdminSettings.js`
- `pages/admin/AdminAgreements.js`
- `pages/admin/AdminOperations.js`
- `pages/admin/AdminReports.js`
- `pages/vendor/VendorFinance.js`

**Existing tests migrated to the new rules**

These tests now supply a reject reason or evidence, use a Super Admin checker, or expect 403 for non-finance roles:
- `test_withdrawal_controls`
- `test_role_eligibility_wallets`
- `test_p03_withdrawal_requests`
- `test_recovery_and_ledger`
- `test_production_hardening`
- `test_owner_decisions`
- `test_batch12_remediation`
- `test_admin_governance_batch2`
- `test_commission_model`
- `test_finance_ledger`
- `test_manual_money_controls`
- `test_p03_decision_closeout`
- `test_p03f_closeout`
- `test_security_batch0`
- `test_w4_export_security`
- `test_p03_settlement_snapshot`

No assertion about money amounts was loosened.

## 3. Database changes
- **New collection:**
  - `journal_entries` (append-only, `_id` = source key). The sync re-reads its sources each time (idempotent), so no separate state is kept.
- **New fields:**
  - `users.hg_suspensions.compliance` = {since, reason, evidence, by, by_role};
  - `withdrawal_requests.rejection_reason`, `failure_reason`, `failed_by`, `failed_at`, status `payout_failed`;
  - `financial_approvals.evidence`.
- **New wallet ledger row type:** WITHDRAWAL / FAILED (op `withdrawal_failed:{id}`).
- No existing records are rewritten. The journal is built from existing rows, so it can be rebuilt from scratch at any time.
- **No migration is needed for the new fields.** Absent means "not suspended" or "no reason".
- **Production:** before the dashboard is used there, the journal must be synced once. It is additive.

## 4. Environment verification
The tests used Mongo on 127.0.0.1:27018 and test databases only. The demo run used `hg_local_demo_test`; the script asserts
the database exists and its name ends in `_test` before writing. Nothing was deleted, so no backup was required.

## 5. Tests and actual results
| Check | Result |
|---|---|
| New suite `test_phase5_withdrawals_compliance` | **7 passed** |
| New suite `test_phase5_journal` (incl. the lag fix) | **11 passed** |
| Migrated suites, each run on its own after migration (31 suites) | all passed, e.g. `test_manual_money_controls` 47, `test_w4_export_security` 63, `test_security_batch0` 63, `test_p03f_closeout` 20 |
| Full backend regression, run 1 (started before 5c/5e) | 96 of 97 suites passed, 2,104 tests; the one failure (`test_p03f_closeout`, 2 tests using a Finance Admin as checker of a wallet credit) was migrated to a Super Admin checker and now passes 20/20 |
| Full backend regression, final (current tree, 98 suites) | **98 of 98 suites passed, 2,117 tests, 0 failures** |
| Frontend ESLint (changed files) | clean |
| Frontend Jest | 20 suites, **117 passed** |
| Frontend production build | **succeeded** (exit 0) |
| Journal on the local demo DB (`hg_local_demo_test`) | 108 entries, balanced, **0 reconciliation issues**; ₹1,199 in order clearing (collected, not yet allocated to a vendor) |
| Browser check (Playwright, built app + demo API) | **43/43 passed** after the lag fix (first run 41/42: the lag finding above) |

## 6. Screens and routes verified
These were checked in a real browser against the demo API on the production build. Each check also asserts the server state,
not just the screen.

**`/admin/withdrawals` (Accounts Admin)**
- A reject reason under 10 characters is refused on screen, and the request stays requested on the server.
- A valid reason is stored and shown on the row.
- "Payout failed" on Anita's paid ₹50:
  - status becomes `payout_failed`;
  - her available balance gains exactly 5,000 paise;
  - a second "failed" returns `already: true` with no second credit.

**`/app/withdrawals` (HG), English and Hindi**
- Priya sees the rejection reason and the Hindi status label "अस्वीकृत".
- Anita sees "Payout failed" with the bank's reason.
- The HG statement downloads as a real PDF (`%PDF`) and a real Excel file (`PK`).

**`/admin/users` (Admin): compliance suspension of Meera**
- A short reason or missing evidence is refused.
- After suspension:
  - the badge shows;
  - the server reports `compliance_suspended`, `can_withdraw=false`;
  - `/auth/me` contains only `since`, not the reason;
  - `POST /withdrawals` returns 403.
- Meera's page shows the pause notice in English and Hindi, with no request form.
- The Accounts Admin gets 403 on suspend.
- The reactivation dialog shows the history.
- After reactivation, `can_withdraw=true`.
- The history keeps `compliance_suspended` and `compliance_reactivated` (append-only).

**`/admin/settings`**
- Accounts Admin: money settings locked (note shown, switch disabled).
- Super Admin: unlocked.

**`/admin/finance/dashboard`**
- Opens reconciled on freshly seeded data ("Journal balanced and reconciled to every source record (108 entries)"), matching
  the server.
- 6 groups shown.
- PDF and Excel exports are real files.
- A bad date gives 400.
- Support Admin: the page shows "finance only" with no figures; the dashboard and withdrawals APIs give 403; the withdrawals
  page shows "finance only" rather than a false empty list.

**`/vendor/finance?tab=statements` (Kanchi Silk owner)**
- The statement downloads as a real PDF and a real Excel file.

**All pages:** no console errors.

**Screenshots** (in `/tmp/claude-1000/s/541422127344/scratchpad/`):
- `p5_admin_withdrawals.png`
- `p5_hg_withdrawals_hi.png`
- `p5_hg_paused_hi.png`
- `p5_admin_users_suspended.png`
- `p5_finance_dashboard.png`
- `p5_vendor_statements.png`

**Afterwards:** the demo database was re-seeded to its normal state, and the API (:8001) and static server (:3000) I started
were stopped.

## 7. Failures and risks
1. **5d is not built: COD collection agents and three-way COD reconciliation** (vendor-marked, agent record, bank deposit).
   - Today COD is confirmed by finance with evidence (Programme 03-C), and an unconfirmed COD order is already kept out of
     settlement and commission.
   - The agent role, agent KYC, agent dashboard, agent fees and bank-deposit matching are missing.
   - Building them changes who may confirm cash, which the current rules forbid sellers to do. Decisions are needed (§9).
2. **Razorpay.**
   - The checkout's main "Place order" button for online payment uses **Stripe** (`/payments/checkout`). Razorpay is the
     second button. The brief names Razorpay as primary.
   - There is no guard that keeps test keys (`rzp_test_…`) out of production or live keys out of test environments.
   - Neither was changed, because the switch needs your decision and real Razorpay test keys to verify.
3. **The journal is a projection, not the write path.**
   - It is posted from the immutable source ledgers, not in the same transaction as the payment.
   - Posting happens on each release-job run, on "Post new records", and now **every time the dashboard is opened or
     exported**.
   - *Found in the browser check and fixed:* right after the demo seed the journal was 67 records behind its sources, and the
     dashboard showed that lag as "7 reconciliation issues". The dashboard now posts pending records first, so anything it
     still reports is a real mismatch. Regression test:
     `test_the_dashboard_posts_pending_records_first_so_a_lagging_journal_is_not_reported_as_a_mismatch`.
   - The trial-balance and entries endpoints can still lag until the next posting.
4. **GST is not split out in the journal.** Vendor values stay GST-inclusive, as in `vendor_ledger`; GST liability is not a
   separate account.
5. **Not journaled:**
   - excess COD cash returned to a customer (`excess_only`);
   - gateway-to-bank transfers, since no such record exists. `cash:bank` therefore shows payouts only.
6. **PDF fonts.** The PDF uses a Latin-1 font, so Hindi names print as "?". Excel keeps them. A Devanagari font file would
   fix this.
7. **Funding risk (carried from Phase 4), now visible on real demo figures.**
   - HG payouts: ₹3,016.01 (10 %) + ₹3,941.43 (30 %) = ₹6,957.44.
   - Platform vendor-commission income: ₹5,978.42.
8. **Settings mismatch.** The admin "Bronze badge — monthly sales" settings differ from the brief's Bronze rule (₹1,00,000 in
   six months). Bronze and Make My Shop are still not built.

## 8. Commit status
- Phases 4 and 5 (as first reported) were committed as `4d59641` and pushed to `main` on your instruction ("push on main",
  2026-12-16).
- Everything from the demo correction (§10) is **uncommitted** in the working tree. Nothing has been pushed, merged or
  deployed since.

## 9. Decisions needing your approval
| # | Question | What is implemented now |
|---|---|---|
| D-P5-01 | Money-policy settings | **Super Admin only.** This replaces the earlier D-05 note that a Finance Admin keeps the other money settings. |
| D-P5-02 | Admin and support roles reading finance data (withdrawals list, finance reports, vendor ledgers, settlements) | **Removed** (need-to-know). Earlier tests had encoded "support can view finances". |
| D-P5-03 | Checker for manual wallet credits and vendor adjustments | **A Super Admin.** A Super Admin maker needs a second Super Admin. Refund write-offs and refund reductions keep the P03DC-OD-01 rule (a second finance admin). |
| D-P5-04 | Reward redemption during a suspension | **Blocked** under either suspension type. |
| D-P5-05 | "Payout failed" | Any finance user may mark it; reason mandatory; the amount returns to available; **KYC/bank is not reset automatically**. |
| D-P5-06 | Compliance reason visibility | Internal: the member sees only that a compliance review is in progress, not the reason or evidence. |
| D-P5-07 | Who suspends or reactivates for compliance | Admin and Super Admin (not Finance or Support). |
| D-P5-08 | Journal design | A projection from the immutable source ledgers; GST inside vendor values; COD excess refunds and gateway→bank transfers not journaled. |
| D-P5-09 | PDF fonts | Latin-1 now. Approve adding a Devanagari font for Hindi names in PDFs? |
| D-P5-10 | New dependencies | `openpyxl`, `reportlab` (+ `et-xmlfile`, `chardet`). |
| D-P5-11 | **5d COD agents** | Need answers: (a) do agents log in with their own role? (b) do vendors mark COD collected (today sellers may not confirm cash)? (c) how are agent fees set: flat, % or per order, approved by a Super Admin? (d) how are bank deposits recorded: manual entry with a reference, or a bank statement import? (e) may a payout to a vendor wait for the deposit to be reconciled? (This changes current COD settlement.) |
| D-P5-12 | **Razorpay** | Make Razorpay the main online-payment button? Add a test/live key-mode guard per environment? |
| D-P5-13 | Bronze settings | Replace the "monthly sales" Bronze settings with the brief's rule when Bronze is built? |

**Still open from Phase 4 (not yet confirmed):** D-P4-01 to D-P4-10 (see `HOME_GENIES_PHASE_4_REPORT.md` §8).


## 10. Demo acceptance (correction of 2026-12-17: demo data is mandatory)

### 10a. Audit of the demo environment before the correction
The seed (`run_local_demo.sh seed`) already rebuilt the dedicated demo database through the real workflows. It covered:
- 4 admin roles;
- 5 vendors in different states, and 5 vendor staff roles;
- the 32-product demo catalogue across the four pillars, plus vendors' own products, with variants and stock;
- online and COD orders in every fulfilment state;
- returns, vendor rejections, refunds;
- sharing scenarios;
- campaigns and rewards.

**Missing for Phase 5:**
- an exact ₹2,500 → ₹750 case;
- pending versus released for both the 30 % and the 10 % on one HomeGenie;
- failed, rejected and approved withdrawals;
- a current compliance suspension;
- a current purchase suspension;
- an approved but not yet qualified HomeGenie;
- manual credits and vendor adjustments needing Super Admin approval;
- a reconciled journal at the end of the seed;
- a written list of every demo login.

### 10b. Demo records added (all through the real API workflows; all labelled demo)
- **Product:**
  - Mysore Silk Saree — Classic Zari Border (Kanchi Silk House);
  - ₹2,625 incl. 5 % GST = ₹2,500.00 excl. GST.
- **HomeGenies:**
  - Sneha Kapoor — ₹750 benefit released, ₹250 commission released, ₹250 pending, ₹100 manual credit, four withdrawals;
  - Kavya Reddy — ₹750 released, then compliance-suspended with reason and evidence;
  - Nisha Bansal — ₹750 pending;
  - Ritu Malhotra — qualifying purchase refunded, purchase-suspended;
  - Swati Joshi — approved, not qualified.
- **Customers:**
  - Vikram Singh — Sneha's link, released;
  - Pallavi Deshmukh — Sneha's link, pending.
- **Withdrawals (Sneha):**
  - ₹400 paid, then *payout failed* (bank returned it) and returned once;
  - ₹200 *rejected* with a reason;
  - ₹300 *paid*;
  - ₹150 approved by Finance.
- **Manual money (all with evidence):**
  - ₹100 credit to Sneha, approved by the Super Admin;
  - ₹75 credit to Nisha, requested by Finance;
  - +₹250 adjustment to Kanchi Silk, approved by the Super Admin;
  - −₹120 adjustment to Ghar Essentials, requested by Finance.
- **End of seed:** the release job posts everything to the journal, and the seed **fails** unless reconciliation is clean.
- **Repeatable:** `seed` rebuilds from empty, so there are no duplicates. `verify` checks every figure read-only
  (`backend/scripts/demo_verify_finance.py`).
- **Logins and guide:** every login and role, and where to look, are in `docs/DEMO_ENVIRONMENT.md`.

### 10c. Browser demonstration
This ran on the built app against the demo API, logging in through the browser as each role, with database checks after
each step.

**Walkthrough: 38/40 on the first run.**
- The 2 failures were labelling/check issues, which led to fixes 1 and the check change below.
- Follow-up after the fixes: **9/9**.

**Shown from every affected dashboard:**
- **Sneha:**
  - dashboard benefit: 750 released;
  - commission: 250 pending + 250 released;
  - earnings tab;
  - wallet: ₹650 available / ₹400 pending;
  - withdrawals with the failed and rejected reasons, also in Hindi;
  - statement PDF and Excel (the Excel contains 750.00, 250.00 and 400.00).
- **Nisha:** 750 pending.
- **Ritu:** purchase pause, on Withdraw and on the dashboard.
- **Swati:** "approved, waiting for a qualifying purchase of ₹2,500 excl. GST".
- **Kavya:**
  - compliance pause on Withdraw;
  - reward redemption refused, and no redemption created;
  - after fix 2, the pause is stated up front in English and Hindi.
- **Admin:**
  - Kavya's suspension history with reason and evidence;
  - Ritu's "Purchase hold".
- **Accounts Admin:**
  - withdrawals list;
  - pending approvals with evidence;
  - **no approve button on her own requests** ("You requested this").
- **Super Admin, live; these results stay in the demo:**
  - approved the ₹75 credit: Nisha +₹75, one ledger row;
  - approved the −₹120 adjustment: one Ghar Essentials ledger row;
  - paid Sneha's ₹150 withdrawal: approver ≠ payer;
  - Sneha then sees it paid. Wallet: ₹650 available, ₹250 pending, ₹450 withdrawn.
- **Vendors:**
  - Kanchi Silk and Ghar Essentials ledgers show sales, commission, adjustments and the settlement;
  - the paid ₹500 settlement;
  - statement PDF and Excel.
- **Financial dashboard:**
  - reconciled (153 entries);
  - the 30 % (₹6,191.43), 10 % (₹3,516.01), collections (₹74,541.00) and net withdrawals (₹500.00) each **equal the sum of
    the database records**;
  - money still in clearing explained per order (ORD000017, ₹1,199.00, open refund case);
  - PDF and Excel;
  - Support Admin sees no figures.

**Check change:** the "console error" in the first run was the server's intended 403 refusing Kavya's redemption. It was
the only 403 in the API log.

**Screenshots:** `/tmp/claude-1000/s/541422127344/scratchpad/demo/` (temporary folder):
- `A1–A5` Sneha
- `B1–B4` Nisha, Ritu, Swati
- `C1–C4`, `C2b` Kavya and Admin
- `D1–D2` Finance
- `E1–E4` Super Admin and the results
- `F1–F3` vendors
- `G1–G2` dashboard

**Final check after all fixes:** 7/7.
- Vendor ledger in English and Hindi: commission label shown; all 18 commission rows show their order number.
- Dashboard: "held" label; still reconciled; no console errors.

**Tests after the correction:**

| Check | Result |
|---|---|
| Full backend regression | 97/98 suites, 2,118 tests |
| `test_phase5_journal` | 13 passed |
| `test_phase5_withdrawals_compliance` | 7 passed |
| `test_demo_catalogue` | 5 passed |
| Frontend Jest | 20 suites, 119 tests |
| Production build | OK |
| ESLint (changed files) | clean |

The one regression failure is `test_stock_reservation::test_overdue_online_order_is_cancelled_and_stock_restored_exactly_once`:
- a two-thread race test of the order-expiry sweep, which this work does not touch;
- it failed once, while memory was low;
- it passed 6 times in a row when rerun alone.

It is reported as intermittent, not fixed.

### 10d. Problems the demonstration found, and fixed
1. **Dashboard: "Withdrawals paid ₹900" was gross.** It included a ₹400 payout the bank returned. It now shows "sent to the
   bank" ₹900, "returned by the bank" ₹400 and "paid (net)" ₹500, which equals the paid requests (unit-tested).
2. **Kavya's Rewards page offered "Request this reward" while she was suspended** and refused only after she tried. The
   catalogue now reports the pause and its kind (never the internal reason). The page states it up front and hides the
   button. Tested in the backend and frontend, and in the browser in both languages.
3. **"Held for withdrawals ₹200" was misleading:** ₹100 is a withdrawal and ₹100 is points set aside for a reward request.
   It is renamed "Held for open withdrawal and reward requests".
4. **Vendor ledger (existing before this work):**
   - platform-commission rows showed the raw key "vx.led.COMMISSION" and an internal id fragment instead of the order number;
   - fixed: label in English and Hindi, a filter option, and order numbers filled in when the ledger is listed (tested).
5. **Money still in clearing had no explanation.** Reconciliation now explains each order, or reports it as
   `clearing_unexplained` (tested).

### 10e. Database verification (`run_local_demo.sh verify`, after the walkthrough)
"RESULT: all figures as expected". The checks:
- Sneha's order: ₹2,500.00 excl. / ₹2,625.00 incl. GST;
- one ₹750 benefit;
- the ₹250 commissions;
- Sneha's balances;
- Nisha's and Kavya's benefits;
- every withdrawal state, and that the failed payout was returned once;
- approver ≠ payer;
- both suspensions, Ritu's reversal, Swati not qualified;
- evidence and Super Admin checkers;
- the adjustment and settlement ledger rows;
- the journal balance.

### 10f. Still not demonstrable
- **Admin roles:** Operations and Vendor Manager do not exist in the app.
- **Not built:**
  - COD collection agents, deposits and three-way reconciliation (D-P5-11);
  - Bronze progress (the existing monthly-badge setting conflicts with the brief, D-P5-13);
  - Make My Shop.
- **Not seeded yet:** partial cancellation and product replacement.
