# HOME GENIES — local demo environment

This is a beta application. There are no real HomeGenies, vendors, customers or transactions. Every development check,
browser check and demonstration uses this **demo environment**. Every record is labelled demo: `is_demo: true` and
`demo_batch_id: local-demo`, `.demo.homegenies.test` e-mail addresses, `DEMO…` payment and payout references, and
"(demo)" in reasons.

## 1. Commands

Requirements:
- the local test MongoDB running (`docker start hg-test-mongo`, on 127.0.0.1:27018);
- the backend Python packages installed;
- `npm install` done in `frontend/`.

| Command | What it does |
|---|---|
| `bash backend/scripts/run_local_demo.sh seed` | **Setup and full reset.** Drops and rebuilds only `hg_local_demo_test`, through the app's real API workflows. Safe to rerun: each run starts empty, so nothing is ever duplicated. It stops with an error if the books do not reconcile. |
| `bash backend/scripts/run_local_demo.sh verify` | Read only. Counts what is in the demo database, then checks every Phase 5 financial figure (§4). Exit code 1 on any difference. |
| `bash backend/scripts/run_local_demo.sh backend` | Demo API on http://127.0.0.1:8001 |
| `bash backend/scripts/run_local_demo.sh frontend` | Website on http://localhost:3000 |
| `bash backend/scripts/run_local_demo.sh status` | Confirms the API on :8001 is the demo API |

There is no separate partial "scenario reset". `seed` rebuilds everything in about 2 minutes, which also restores every
scenario.

Safety:
- The seed refuses any database other than `*_demo_test` on 127.0.0.1:27018.
- `run_local_demo.sh` blanks every payment, SMS, e-mail and storage key, so no real provider is ever contacted.
- Payments use the app's manual UPI path, confirmed by the demo finance admin with a demo reference.
- No production data or credentials are used.

## 2. Demo logins (local demo only)

Admin panel: `/admin-secure-login`. Vendor panel: `/vendor/login`. HomeGenies and customers: `/login`, with mobile number
or e-mail.

| Role | Account | Login | Password |
|---|---|---|---|
| Super Admin | Demo Super Admin | `demo.superadmin` | `Demo@SuperAdmin2026` |
| Admin | Demo Admin | `demo.admin` | `Demo@Admin2026` |
| Finance (accounts admin) | Demo Accounts Admin | `demo.accounts` | `Demo@Accounts2026` |
| Support | Demo Support Admin | `demo.support` | `Demo@Support2026` |
| Vendor owner (approved) | Kanchi Silk House | `owner@kanchisilk.demo.homegenies.test` | `Vendor@Demo2026` |
| Vendor owner (approved) | Ghar Essentials | `owner@gharessentials.demo.homegenies.test` | `Vendor@Demo2026` |
| Vendor owner (suspended) | Rangoli Fashion Studio | `owner@rangoli.demo.homegenies.test` | `Vendor@Demo2026` |
| Vendor applicant (onboarding) | Banaras Weaves Collective | `owner@banarasweaves.demo.homegenies.test` | `Vendor@Demo2026` |
| Vendor owner (demo catalogue, 32 products) | HOME GENIES Demo Catalogue | `owner@catalogue.demo.homegenies.test` | `Vendor@Demo2026` |
| Vendor staff (Kanchi Silk) | Arjun store manager · Divya product manager · Karan order manager · Meena inventory · Suresh finance viewer | `9830000100` … `9830000104` | `Staff@Demo2026` |

**HomeGenies** (password `Genie@Demo2026` for all):

| Login | HomeGenie | Situation |
|---|---|---|
| `9840000107` | **Sneha Kapoor** | **Phase 5 finance demo:** ₹750 benefit, ₹250 + ₹250 commission, every withdrawal outcome |
| `9840000108` | Kavya Reddy | **Compliance-suspended:** withdrawals and rewards paused; links work |
| `9840000109` | Nisha Bansal | Qualified; ₹750 benefit **pending** (return window) |
| `9840000110` | Ritu Malhotra | **Purchase-suspended:** qualifying purchase refunded |
| `9840000111` | Swati Joshi | Approved, **not yet qualified** (purchase below ₹2,500 excl. GST) |
| `9840000103` | Priya Sharma | Active; most sharing scenarios; one withdrawal **requested** (left for you) |
| `9840000102` | Anita Verma | Active; paid withdrawal; locked-winner scenario |
| `9840000101` | Meera Iyer | Active |
| `9840000106` | Lata Pillai | Qualifying purchase refunded, then replaced: suspension cleared, no second 30 % |
| `9840000105` | Kiran Desai | Application waiting for assessment (Admin → Activations) |
| `9840000104` | Neha Gupta | Registered, not approved |

**Customers** (password `Customer@Demo2026` for all):

| Login | Customer | Situation |
|---|---|---|
| `9810000101` | Rohit Mehra | |
| `9810000102` | Kavita Joshi | |
| `9810000103` | Imran Khan | |
| `9810000104` | Asha Nair | Bought via Priya's link |
| `9810000105` | Sunita Rao | No link |
| `9810000106` | Deepa Menon | Refunded, then bought again |
| `9810000107` | Farah Siddiqui | Inactive HomeGenie's link |
| `9810000108` | Ravi Kulkarni | Unpaid order |
| `9810000109` | Vikram Singh | Via Sneha's link: ₹250 released |
| `9810000110` | Pallavi Deshmukh | Via Sneha's link: ₹250 pending |

The seed also writes this list, with each account's link, to `~/.cache/home-genies-demo/demo-report.json` (mode 600).

## 3. Phase 5 financial demonstration — where to look

1. **₹2,500 qualifying purchase → ₹750 benefit.**
   - Sneha bought the *Mysore Silk Saree — Classic Zari Border*, Kanchi Silk House, ₹2,625 incl. 5 % GST = ₹2,500.00
     excl. GST.
   - The 30 % is ₹750, **released**: her Dashboard → "My personal purchase benefit", and Share & Sell → Earnings.
2. **10 % sharing commission.**
   - Vikram bought the same saree through Sneha's link: ₹250, **released**.
   - Pallavi bought it through her link inside the return window: ₹250, **pending**.
3. **Pending versus released.**
   - Sneha's Points / Withdraw pages: ₹650 available.
   - Nisha's ₹750 benefit is still pending.
4. **Withdrawals.**
   - Sneha's Withdraw page and Admin → Withdrawals (finance roles only) show:
     - ₹400 *payout failed*, with the bank's reason, returned to her balance once;
     - ₹200 *rejected*, with the written reason;
     - ₹300 *paid*;
     - ₹150 approved by Finance and paid by the Super Admin (approver ≠ payer).
   - Priya's ₹100 request is left *requested* for you to try.
5. **Compliance suspension.**
   - Kavya: Withdraw and Rewards show the pause and offer no request button.
   - Admin → Users → Kavya → "Reactivate after review…" shows the reason, evidence and history. Only Admin or Super Admin can
     reactivate.
   - Ritu shows "Purchase hold".
6. **Manual wallet credit.** Admin → Operations → Approvals:
   - ₹100 to Sneha: requested by Finance with evidence, approved by the Super Admin.
   - ₹75 to Nisha: approved by the Super Admin in the browser walkthrough.
   - Finance sees "You requested this" and cannot approve its own request.
7. **Vendor adjustments.**
   - +₹250 to Kanchi Silk House and −₹120 to Ghar Essentials, each with evidence and Super Admin approval.
   - Each appears in the vendor's Finance → Ledger.
8. **Vendor settlement.**
   - Ghar Essentials ₹500 *paid*, with its `SETTLEMENT_PAID` ledger row.
   - Kanchi Silk House ₹1,000 *requested*, left for you.
9. **Financial dashboard.** Admin → Financial dashboard (finance roles):
   - computed from the central journal, with date filters and PDF/Excel export;
   - "Journal balanced and reconciled to every source record".
   - Money not yet allocated is listed per order with its reason: ORD000017, an open refund case.
10. **Statements.** PDF and Excel with date filters, for:
    - a HomeGenie: Withdraw → "Download my statement";
    - a vendor: Finance → Statements.

## 4. What `verify` checks

The checks are in `backend/scripts/demo_verify_finance.py`. Each one is computed from stored records:
- Sneha's ₹2,500 / ₹2,625 order and her single ₹750 benefit;
- both ₹250 commissions (released and pending);
- Sneha's wallet;
- Nisha's and Kavya's benefits;
- every withdrawal outcome, and that the failed payout was returned once;
- approver ≠ payer;
- both suspensions and their history;
- Swati not qualified;
- the evidence and Super Admin checker on manual money;
- the vendor ledger rows for the adjustments and the paid settlement;
- the journal balance.

## 5. Not in the demo yet

| Item | Why |
|---|---|
| Operations and Vendor Manager admin roles | These roles do not exist in the application. Admin roles today: super_admin, admin, accounts_admin (Finance), support_admin. Not invented. |
| COD collection agents, deposits, three-way reconciliation | Module not built; your COD rule decisions are needed first. COD orders exist (one delivered and cash confirmed by finance, one accepted). |
| Bronze progress | Not built. The rule in the brief (₹1,00,000 in six months) differs from the existing "monthly badge" setting shown on the Rewards page (₹10,000). Decision D-P5-13. |
| Make My Shop | Not built |
| Partial cancellation, product replacement | Not seeded yet. Full cancellations (vendor rejections), refunds, an approved return and Lata's replacement qualifying purchase are seeded. |
