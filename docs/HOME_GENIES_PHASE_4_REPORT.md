# HOME GENIES — Phase 4: retire the MLM logic, implement the approved HomeGenie model

Work order: "Master implementation & production readiness instruction" (2026-12-15), Phase 4 only, with the owner's confirmed
decisions of 2026-12-15 (environments, GST exclusion, first-purchase-only 30 %, ₹2,500 threshold excluding GST). Nothing is
committed, pushed, merged or deployed. No production database was read or written.

## 1. The rules as implemented

| Rule | Where | Test |
|---|---|---|
| HG = application → admin suitability assessment (mandatory note, 10–1000 chars) → approval. No purchase is needed to be approved. | `activation_routes.py` | `test_activation.py`, `test_hg_programme.py` |
| Qualifying purchase = the approved HG's **first personal** purchase with product value **≥ ₹2,500 excluding GST**, at the approved selling price (not MRP), before the 30 %. Several orders are never added together. Through another HG's link it does not qualify. | `hg_programme.qualifying_value_paise`, `meets_threshold`, `personal_qualifying_at_order` | threshold tests (₹2,499.99 / ₹2,500 / ₹2,600 incl. GST = ₹2,476.19 ex-GST → **not** qualifying) |
| 30 % personal purchase benefit = 30 % of the value **excluding GST**, on that first qualifying purchase **only**. ₹2,000 + ₹100 GST → ₹600. | `commission._current_items`, `hg_programme.benefit_base_paise` | `test_the_benefit_base_is_the_selling_price_excluding_gst`, exact-paise test (₹3,000.09 incl. GST → ₹2,857.23 → ₹857.17) |
| Later own purchases: no 30 %, and nobody earns 10 % on them. | `_current_items` | `test_later_own_purchases_never_earn_the_30_percent_again` |
| Never 30 % and 10 % on one order. An HG buying through another HG's link is a customer there: 10 % to the link HG only. | `distribute_sale_commissions` | `test_an_hg_buying_through_another_hgs_link_…`, `test_the_hgs_own_qualifying_purchase_never_also_pays_a_locked_winner` |
| Sharing and the 10 % open only after the qualifying purchase is paid. | `commission.is_commission_eligible` → `hg_programme.is_qualified`; link creation 403 | `test_an_unqualified_approved_hgs_link_cannot_exist_and_earns_nothing` |
| The 30 % is provisional until the return window closes. A refund (full **or partial**) inside the window reverses it in full and starts a **purchase-related suspension**: links keep working, sales and provisional commissions are still recorded, **withdrawals return 403**. | `hg_programme.on_order_refunded`, `shop_routes._reverse_commission`, `wallet_routes.request_withdrawal` | `test_a_refund_inside_the_window_…` |
| A paid **replacement** qualifying purchase (≥ ₹2,500 ex-GST) clears the suspension, with **no second 30 %**. | `hg_programme.claim_qualification` (kind `replacement`) | same test |
| After the window closes, the release job marks the qualifying purchase **confirmed** (same payout test as the commission); a later refund no longer suspends. | `hg_programme.confirm_due_qualifications`, called from `cron_routes` after the release | `test_the_release_job_confirms_…` |
| Any refund on an order reverses that order's **whole** 10 % (never a proportional part), also after release. | `shop_routes._reverse_commission` | `test_any_refund_reverses_the_whole_10_percent` and the migrated refund suites |
| Duplicate payment events and concurrent runs: one benefit, one wallet row. Two qualifying orders paid together: exactly one wins. | atomic conditional updates in `claim_qualification`; plan keyed by order id | `test_duplicate_payment_events_…`, `test_two_qualifying_orders_paid_together_earn_one_benefit` |
| Suspension history is append-only (`hg_suspension_history`: qualified / suspended / suspension_cleared / qualification_confirmed). | `hg_programme._history` | asserted in the refund and confirmation tests |
| No inviter, team, downline or recruitment payout on any new order. | `commission.py` (v1 items removed) | `test_activation.py`, `test_commission_model.py`, `test_role_eligibility_wallets.py` |

The 30 % benefit and the ₹2,500 threshold are separate functions with separate tests (safeguard 6).

## 2. Files changed

**New**
- `backend/hg_programme.py` — programme rules (pure functions + atomic DB steps), status view, confirmation sweep.
- `backend/scripts/local_db_backup.sh` — per-database backup with trial restore and manifest (refuses non-local containers).
- `backend/scripts/legacy_mlm_cleanup.py` — guarded legacy cleanup (local DB names only, fresh verified backup manifest required, dry run by default).
- `backend/tests/test_hg_programme.py` — 16 tests for the rules above.
- `docs/HOME_GENIES_PHASE_4_REPORT.md` — this report.

**Backend changed**: `commission.py` (model v3; v1/v2 item builders removed; legacy unplanned orders, see D-P4-07),
`activation_routes.py` (assessment approval, application list, member status), `shop_routes.py` (order flag
`hg_personal_qualifying`, whole reversal, refund → suspension), `order_completion.py`, `wallet_routes.py` (withdrawal pause),
`homegenie_sharing.py` (texts), `auth_routes.py` (`/auth/me` hides the internal assessment note), `cron_routes.py`
(confirmation sweep), `scripts/demo_environment.py` (approval first; scenario 21).

**Frontend changed**: `components/ActivationCard.js` (programme states from the server; `hgProgramme()` helper; cart note only for
approved HGs who still need the qualifying purchase), `pages/admin/AdminActivations.js` (applications list, mandatory assessment),
`pages/Dashboard.js`, `pages/Studio.js` (sharing unlocks on qualification, not on approval), `pages/Learn.js`,
`pages/admin/AdminUsers.js` (comment), `i18n/translations.js` (English and Hindi for every changed text),
`components/ActivationCard.test.js`. During the browser check: `rupees()` two-decimal fix and the dashboard's provisional card.

**Tests migrated to the approved rules** (each change cites "owner decisions 2026-12-15"): fixtures now give established HGs a
confirmed qualifying purchase; synthetic orders record the link; expectations that encoded the retired rules (30 % on every own
purchase, 30 %+10 % on one order, proportional reversal, DIRECT/REFERRAL payouts) were changed to the approved ones. Crash-safety
suites keep their two-recipient coverage by running on **historical v1 frozen plans**, which `resume_distribution` must still
finish exactly once. No idempotency, crash, wallet, ledger or authority assertion was removed.

## 3. Database changes

- New collection `hg_suspension_history` (append-only). New user fields `hg_approval`, `hg_qualification`, `hg_suspensions`.
  New order fields `hg_personal_qualifying`, `commission_model: "v3"`. Plans store `model` and `qualification`.
- **Local cleanup only** (all after verified backups; see §4): legacy commissions of type TEAM/REFERRAL/DIRECT, their wallet
  rows and plans, `referral_relationships`, and `sponsor_*` user fields were removed from four local databases and the affected
  wallets recomputed from their ledgers. No production migration was run.

## 4. Backups and environment verification (safeguards 1–3)

| Container | Databases | Location | Verified |
|---|---|---|---|
| `hg-mongo` (no published port, local Docker network) | 3 | `~/home-genies-backups/2026-12-15_141852/hg-mongo/` | trial restore + count match, all 3 |
| `hg-test-mongo` (127.0.0.1:27018) | 33 | `~/home-genies-backups/2026-12-15_141906/hg-test-mongo/` | trial restore + count match, all 33 |

Each database was backed up separately (gzip archive + sha256 + manifest). The cleanup script refuses anything but local hosts and
`homegenies_local` / `*_test` names, and refuses to run unless a manifest under 24 h old matches the live counts.

| Database | Removed | Wallets after (ledger = wallet) |
|---|---|---|
| `homegenies_local` | 7 DIRECT commissions, 7 wallet rows, sponsor fields of 21 users | 11 checked, 0 mismatches |
| `homegenies_demo_test` | 8 commissions (TEAM 7, REFERRAL 1), 11 wallet rows, 3 relationships, 11 sponsor links | 7 checked, 0 mismatches — **15 legacy records kept**, see D-P4-06 |
| `hg_f3_test_commission_engine_test` | 3 commissions, 3 rows, 1 plan, 4 sponsor links | 4 checked, 0 mismatches |
| `hg_local_demo_test` | empty `referral_relationships` collection, 18 null sponsor fields | 13 checked, 0 mismatches |

Valid products, vendors, accounts, orders and demo scenarios were not touched.

## 5. Tests and actual results

All runs are local, against the throwaway test Mongo (`hg-test-mongo`, 127.0.0.1:27018); every suite uses its own `*_test` database.

| Check | Result |
|---|---|
| Full backend regression (96 suites) after the Phase 4 code | **2,099 passed, 0 failed, 0 skipped** |
| First run before the test migration (for the record) | 148 failed / 1,951 passed: every failure encoded a retired rule or a fixture without an approved, qualified HG; migrated as described in §2 |
| `test_hg_programme.py` (new) | 16 passed |
| `test_activation.py` (rewritten) | 20 passed |
| Re-run after the last backend fix (status view now carries the qualifying value) | `test_hg_programme` 16, `test_activation` 20, `test_product_alignment` 7, `test_demo_catalogue` 5: all passed |
| Frontend unit tests (Jest, one worker) | 19 suites, 109 tests passed |
| ESLint | changed files clean; full run 0 errors, 4 warnings that were already there |
| Production build (craco, local demo API URL) | compiled successfully |
| Demo seed (`run_local_demo.sh seed`, local `hg_local_demo_test` only, after a fresh verified backup `~/home-genies-backups/2026-12-15_175535/`) | all 21 scenario checks as expected, including scenario 21 (refund inside the window → benefit reversed, suspended, withdrawal 403, replacement purchase earns 0 and clears the suspension) |
| Browser check (Playwright, built site + demo API) | 27 of 27 checks passed, 0 console errors (§6) |

Tests named by the owner's safeguard 7:

| Required | Test |
|---|---|
| GST exclusion | `test_the_benefit_base_is_the_selling_price_excluding_gst`, exact-paise test in `test_money_exact.py`, first-purchase test (₹3,150 incl. GST → 30 % of ₹3,000 = ₹900) |
| First-purchase eligibility | `test_the_first_qualifying_purchase_…`, `test_a_purchase_below_rs_2500_excluding_gst_does_not_qualify_even_when_it_is_above_with_gst`, purchase before approval earns nothing |
| Returns | refund inside the window (reversal, suspension, 403, replacement), refund after the window (no suspension), whole 10 % reversal |
| Duplicate events | duplicate payment events; two qualifying orders paid together → one benefit |
| Subsequent HG purchases | `test_later_own_purchases_never_earn_the_30_percent_again` |

## 6. Screens and routes verified

Checked in a real browser (Chromium/Playwright) on the built site at `localhost:3000` against the demo API at `127.0.0.1:8001`
and the local demo database. Every check below was confirmed against the server, not only on screen.

| Screen / route | What was verified |
|---|---|
| `/admin/activations` (Demo Admin) | waiting applications listed (Imran, Kiran, Neha…); a 2-character note is refused on screen **and nothing is sent**; a proper note → `POST /api/admin/activations/{id}/approve` 200; the row leaves the list; `/auth/me` then shows `status: green`, `hg_approval {approved_at, rule}` and **not** the internal note; his earlier (pre-approval) purchases did **not** qualify him |
| `/app/dashboard` — Kiran (application waiting) | card state `awaiting_approval`; `/app/studio` locked |
| `/app/dashboard` — Imran (approved, no qualifying purchase yet) | card state `approved_awaiting_qualifying_purchase`; Studio locked |
| `/app/cart` — Imran | ₹1,099 incl. GST → "₹1,046.67 excluding GST … ₹1,453.33 more"; ₹2,799 incl. GST → "₹2,665.71 excluding GST: large enough"; amounts come from the server's GST arithmetic |
| `/app/dashboard`, `/app/studio`, `/app/cart` — Priya (qualified, confirmed) | active banner, Studio unlocked, no cart note; `/app/learn#activation` shows "ORD000003 · ₹3,141.90 excluding GST · return window closed, 30 % benefit confirmed" |
| `/app/dashboard`, `/app/studio` — Lata (benefit refunded, replacement purchase) | sharing active again, Studio unlocked, dashboard shows "Replacement qualifying purchase ORD000025 · ₹2,665.71 excluding GST (no second 30 % benefit)"; the benefit history shows ORD000024 reversed |
| Hindi (`anj_lang=hi`) | Kiran's card, Imran's card and the cart note render in Hindi with correct amounts |

**Found and fixed during the browser check** (the unit tests had not caught them):
1. The qualifying value showed as **₹0**: `/api/me/homegenie-activation` left `value_paise` out of the qualification. Fixed in
   `hg_programme.status_view` (now also returns `confirmed_at`); an assertion was added to `test_hg_programme.py`.
2. ₹3,141.90 showed as "₹3,141.9": `rupees()` now always prints two decimals when there are paise; unit test added.
3. A qualified HG whose qualifying purchase is still inside the return window could not see that on the dashboard (the card was
   hidden once sharing opened). The dashboard now shows the compact card while the qualification is `provisional`.

Not verified in the browser in this phase: the confirmation sweep (verified by the test suite only; it runs inside the release
job), withdrawals (403 verified by API in tests and in demo scenario 21), and the mobile layout of the new admin modal.

## 7. Failures and risks

1. **Existing real HomeGenies on a live system.** Sharing and the 10 % now need a qualifying purchase on record. HGs approved
   under the earlier rule keep working if they have `activation.order_id`; a green HG with neither that nor `hg_qualification`
   **loses sharing** after deployment. A production data migration must be planned and approved before any release (D-P4-08).
2. **Refund timing edge.** Suspension is decided when the refund is executed. A return opened inside the window but completed
   after the window has closed (and after the sweep confirmed the qualification) does not suspend. The 30 % itself is still
   reversed (D-P4-09).
3. **Concurrent demo seed.** While re-seeding `hg_local_demo_test`, my first run failed with `401 User not found` and the stored
   batch timestamp (12:27:39 UTC) is later than my successful run (12:27:04 UTC). Another seed appears to have run against the
   same local database at the same time; I did not start it. The final data checks out (21 scenarios as expected), but if you
   or a script re-seed, run one at a time — the seeder drops and rebuilds that database by design.
4. **The demo database now differs from a fresh seed in one place:** the browser check approved Imran Khan (HG, demo) through
   the admin screen. He is approved and not yet qualified. Re-seeding restores the original state.
5. Admin pages for applications are English only (member screens are bilingual).
6. **Not done yet** (explicit parts of the instruction): the Bronze level, "Make My Shop", and the compliance (non-purchase)
   suspension type. Only the purchase-related suspension exists. *Correction (2026-12-16):* an earlier version of this report
   said these needed new rules. That was wrong: the instruction (sections 7 and 8) already sets them — Bronze = ₹1,00,000 of
   personal purchases (net of the 30 %) and customer sales (ex-GST, ex-delivery) within six months of approval, reset on a miss;
   Make My Shop unlocked by Bronze; compliance suspension by Admin with held commissions and Admin-only reactivation. Compliance
   suspension is being built in Phase 5 (it blocks withdrawals); Bronze and Make My Shop remain open and are not complete.
7. 15 legacy records were kept in `homegenies_demo_test` because withdrawals were funded from them (D-P4-06); 6 products in
   `homegenies_local` have no vendor (found in Phase 1–3, untouched).
8. Small display observation: in "My personal purchase benefit", a reversed record shows "0 pts" on its row while the
   "Reversed" tile shows 799 pts. The data is correct; the row wording could be clearer. Not changed.

## 8. Decisions needing your approval

These are interpretations I had to make where the confirmed rules did not say. Each is implemented and tested, and each is easy to
change. Please confirm or correct.

| # | Decision | What I implemented |
|---|---|---|
| D-P4-01 | An approved HG who buys through **another** HG's link | is a customer on that order: 10 % to the link HG, and the order does **not** count as her qualifying purchase |
| D-P4-02 | The HG's own qualifying purchase when a winning link HG is already locked for her | pays only her 30 %; nobody earns 10 % on it (never 30 % + 10 % on one order) |
| D-P4-03 | Replacement purchase after a refund inside the window | clears the suspension; **no second 30 %** |
| D-P4-04 | Which refunds suspend | any refund — cancellation or return, full or **partial** — of the qualifying order inside the window; the 30 % is reversed **in full** |
| D-P4-05 | 10 % on a partly refunded order | the whole 10 % of that order is reversed (no proportional part), also after release |
| D-P4-06 | 15 legacy records in `homegenies_demo_test` | kept, because withdrawals were funded from them; removing them would break those wallets' ledgers |
| D-P4-07 | Old orders (created before model v2, no plan) paid only now | decided under the current model with the recorded seller as the link: 10 % to that seller, no inviter |
| D-P4-08 | HGs approved under the earlier rule (`activation.order_id`) | treated as qualified (with no new 30 %). Others without a qualifying purchase lose sharing — needs a migration plan for live data |
| D-P4-09 | When the 30 % becomes final | when the release job finds the order delivered and past the return window (same payout test as commissions) |
| D-P4-10 | Admin assessment note | mandatory, 10–1,000 characters, kept internal (never returned to the member) |

## 9. Status

All changes are uncommitted in the working tree on branch `programme-03-payments-finance`. Nothing was pushed, merged, deployed
or published.
