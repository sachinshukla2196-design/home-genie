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

## 8. Uncommitted status
All Phase 4 and Phase 5 changes are uncommitted on branch `programme-03-payments-finance`. Nothing was pushed, merged,
deployed or published.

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
