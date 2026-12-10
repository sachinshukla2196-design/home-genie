# HOME GENIES — Master roadmap (current, authoritative)

Reconciled 2026-11-24 on the working tree of `main` @ `d31cb74` (Programme 00 documents and Programme 01 work are **uncommitted**:
32 modified + 28 untracked files; checkpoint `~/home-genie-checkpoints/hg-20261124-*-pre-reconciliation-worktree.tar.gz`).
This document supersedes the sequencing sections of `HOME_GENIES_AUTONOMOUS_ROADMAP.md` and the batch sequence in
`HOME_GENIES_MASTER_IMPLEMENTATION_BACKLOG.md`; both stay as historical records.

Companion documents (current): `HOME_GENIES_CURRENT_MODULE_COMPLETION_MATRIX.md` (303 rows) · `HOME_GENIES_OWNER_DECISION_REGISTER.md`
(49 open decisions) · `HOME_GENIES_PROGRAMME_02_READINESS.md` · `HOME_GENIES_REMAINING_WORK_REGISTER.md` (184 open capability items,
defects, verification gaps). Historical evidence: all Programme 00 documents, `PROGRAMME_01_TECHNICAL_SPECIFICATIONS.md`,
`ENGINEERING_LOG_BATCH12_ONWARD.md`.

## 1. The programme sequence (unchanged from Programme 00)
| # | Programme | State | Open matrix items | Gate to start |
|---|---|---|---|---|
| 00 | Master architecture and completion audit | complete (documentation) | — | — |
| 01 | Money and data integrity (B-001…B-006, B-008, B-009) | **engineering complete; committed (`383e811`, on `main`); not deployed**; production index migration pending (P1-01) | 2 owner actions (E15, O21) | — |
| 02 | Security hardening and identity protection | **in progress**: W8, W6, W5, W4 done and W7 engineering done (2026-11-24; uncommitted; P1-08 presentation open); W1 CSP / frame protection done (2FA waits for P0-06), W2 / W3 (decisions) remain; see readiness document | 25 | Programme 01 committed; P1-01 executed before any Programme 01 deployment; decisions per workstream |
| 03 | Payments and finance governance | **decision blocked — not complete** (2026-12-04): first package, 03-B, 03-C, 03-D, 03-E, V6 and the consolidation fixes committed on `main` (`bf412c0`, `041db6d`, `a3c6ded`, `e105623`); 03-F close-out done locally (uncommitted, independent audit: no Critical / High); closure waits for owner decisions D-05 (or accepting P03-A05), P0-02, P03B-OD-02 (see the master completion register below); not deployed | 28 | P02 identity / masking done; P0-01, P0-02, P0-03, P0-04, D-02, D-03, P1-02…P1-05 |
| 04 | Customer service and notifications | not started | 20 | P03 refund execution (for refund messages); P0-08; L-01 |
| 05 | Operations and observability | not started (parts may run in parallel with 03 / 04) | 31 | P0-09 hosting choices; staging environment |
| 06 | Vendor completeness | not started | 33 | D-04, D-15, D-16, D-17, D-19, P1-06 |
| 07 | Tax and invoicing | not started | 7 | tax adviser: D-09, D-15, L-02; P06 HSN data |
| 08 | Admin Marketing Studio + HomeGenie product sharing and earnings (§4) | **Engineering complete for the policy-independent scope — awaiting review and commit approval** (2026-12-08, uncommitted; `HOME_GENIES_PROGRAMME_08_REPORT.md`); OD-P08-01 approved and implemented (first valid link, 15 days); coupon checkout still blocked by OD-P08-02 (a)–(f) | 18 | OD-P08-02 ⚠ (financial / tax items); OD-M1, OD-M3, OD-M8, OD-P08-03, OD-P08-04; P04 consent store for leads |
| — | Owner / legal items gating launch | open | 7 | D-01, D-05, D-06 (O7), D-12, D-14, L-03 (O20), legal text (O1) |
| — | Unscheduled (not in any programme yet) | owner to prioritise | 8 | promotions / coupons (configuration done in P08; checkout = OD-P08-02), shipping charges / serviceability, recently-viewed sync, server cart, leaderboard tests, badge UI, HomeGenie performance reports |

**Why the sequence is kept.** The evidence still supports the Programme 00 order: identity and personal-data exposure (P02) are the
largest remaining risk classes after money integrity; finance governance (P03) depends on P02's role and masking work and on owner money
decisions; customer messaging (P04) depends on P03 refund execution; P05 can overlap. **No reordering is proposed.** Two items are flagged
for P02 because of evidence found in this audit, without changing the sequence: the remaining capped stock-recovery loops (DEF-03, P02 W5
or P05) and the undefined-name build check (DEF-02, P02 W8), both reliability guards for everything that follows.
**Update 2026-11-24 (W8):** Programme 02 workstream W8 (frontend static checks and build protection) is implemented and verified;
its repository-tracked browser smoke suite (criterion c) is not and is carried as VG-01. Next per the readiness order: W6.
**Update 2026-11-24 (W4):** reports and exports secured (`HOME_GENIES_REPORTS_AND_EXPORTS_SECURITY_AUDIT_W4.md`): every report and
export inventoried and classified; bulk reports masked; every export audited; one formula-injection rule; money from paise; oversized
exports refused. No access was added; the role questions (incl. accounts_admin reading vendor identity documents) are recorded
under D-16 (D16-W4-1…6). Uncommitted, not deployed.
**Update 2026-11-24 (W5):** database index, integrity and repair audit done (`HOME_GENIES_DATABASE_INDEX_AND_REPAIR_AUDIT_W5.md`):
40 indexes specified after a static analysis of every database call site (member login and the repair sweeps that run inside
checkout / order views no longer scan all users / orders); three races
closed with unique constraints (double KYC submission, first use of a number sequence, repeated cron delivery); stock-marker pruning
complete and resumable; migration dry run, run records and corrected index verification. The production migration (P1-01) now also
creates these indexes; retention stays with P0-05. Uncommitted, not deployed.
**Update 2026-11-24 (W6):** dependency audit and controlled upgrades done (`HOME_GENIES_DEPENDENCY_AUDIT_W6.md`): production API
dependencies have 0 known advisories (were 4 packages, 1 critical / 14 high); the browser bundle has none; 26 npm findings remain in
the Create React App build toolchain (decision W6-01) and 5 Python findings in unused Emergent-only packages (D-10). One compatibility
shim (PyMongo lazy SRV, `core.py`). Upgrades are uncommitted and not deployed. Next per the readiness order: W7 (P1-08) or W5.
**Update 2026-11-24:** DEF-03 was corrected by a separate corrective package before Programme 02 (evidence in the remaining-work register
§8); it no longer needs a place in P02 W5 or P05. Programme 02 should re-run the full regression on its committed baseline (now 75
in-process suites, 1,587 tests after W7).

**Update 2026-11-27 (Programme 03, first package):** started on the owner's Programme 03 directive (the sequence is unchanged; the
three tasks needed no open decision). DEF-05 Stripe completion integrity, B-022 crash-safe idempotent withdrawal requests, B-023
immutable settlement order / bank snapshots, and a read-only financial reconciliation report across eight money domains
(`HOME_GENIES_PROGRAMME_03_ENGINEERING_REPORT.md`). Five new owner decisions (P03-OD-01 … 05). Matrix row statuses unchanged.
Programme 02's open workstreams (W2, W3, W1 second factor) still wait for their decisions; P1-01 remains the hard production gate and
now also creates the withdrawal indexes. In-process regression is now 79 suites.

**Update 2026-11-27 (Programme 03-B):** the two High audit findings are fixed locally — P03-A01 (customer cancellation of a paid
order) and P03-A02 (late payment on a cancelled order) now record the refund obligation in the same database update as the
transition, with repair sweeps and a reconciliation `liabilities` domain (`HOME_GENIES_PROGRAMME_03B_FINANCIAL_LIABILITY_INTEGRITY_REPORT.md`).
One owner decision added (P03B-OD-01, the existing revival rule). Uncommitted; P1-01 remains the production gate.

**Update 2026-11-28 (Programme 03-C):** P03-A03 fixed locally — a cancelled order can no longer be resolved as a COD collection
(collection, hold or hold resolution); every COD money write is conditional on the order's state at the write (payment state, not
cancelled, same vendor split), a vendor rejection is pinned to the payment state it read, a hold is resolved against the amount due
now, and reconciliation gains a read-only `cod` domain (`HOME_GENIES_PROGRAMME_03C_COD_INTEGRITY_REPORT.md`). Two owner decisions
added (P03C-OD-01 cash reported on a cancelled held order; P03C-OD-02 excess cash after a rejection during a hold). Uncommitted; P1-01
remains the production gate.

**Update 2026-11-28 (Programme 03-D):** P03C-R04 fixed (an unpaid order can no longer be marked refunded); review fixes for a
return refund that could be started before COD cash was recorded (High), a sale for goods returned to origin, untraced cash reported on cancelled
orders and an unpinned cancellation in the Refund action; 9 reconciliation checks added; P03C-OD-01 / -02 analysed with options
(`HOME_GENIES_PROGRAMME_03D_COD_REFUND_INTEGRITY_REPORT.md`; recommendation for OD-01 revised to C). Uncommitted; P1-01 remains the gate.

**Update 2026-11-28 (Programme 03-E + V6):** E1 refund reservations, approved COD Options C / A, reconciliation screen, programme-wide
audit (verdict: Programme 03 not complete — next batch P03-F close-out), six V6 corrections. Master completion register: §1a.
Uncommitted; P1-01 remains the gate.

**Update 2026-12-04 (Programme 03-F close-out):** every 03-F engineering item implemented and tested; independent audit (no Critical / High;
three Medium fixed); reconciliation dry run on production-shaped synthetic data; both flaky tests root-caused and fixed; gates green
(1,949 / 0 backend, live 96 / 6, frontend 67 / 67). **Programme 03 not complete:** owner decisions D-05 (or accept P03-A05), P0-02,
P03B-OD-02. Uncommitted; P1-01 remains the gate. Report: `HOME_GENIES_PROGRAMME_03F_REPORT.md`.

**Update 2026-12-05 (Programme 03 decision close-out):** owner approved D-05, P0-02 and P03B-OD-02; implemented and tested (return
window super admin only with reason and history; refund write-off and duplicate-payment refund need a second finance admin; a covered
refund obligation is re-opened once when its covering case closes without a refund). Independent review: no Critical; one High
(pre-existing, made worse), two Medium, four Low — all fixed with tests. Gates: 1,974 / 0 backend (89 suites), live 96 / 6,
frontend 67 / 67, browser 19 / 19. **Programme 03 meets its documented closure criteria** — recorded as engineering complete, awaiting
owner review and commit approval (uncommitted); deployment gated by P1-01. Report: `HOME_GENIES_PROGRAMME_03_DECISION_CLOSEOUT_REPORT.md`.

## 1a. Master completion register — Programme 00 to 08 (maintained from Programme 03-E, 2026-11-28)
Status vocabulary: Not started · Planned · In progress · Engineering complete · Audit pending · Decision blocked · Testing incomplete ·
Deployment blocked · Complete. A programme is **Complete** only with implementation evidence, tests, an independent audit, documentation,
no unresolved Critical / High issue (unless formally accepted), every needed owner decision, and an explicit deployment-readiness
assessment. Nothing below is deployed. Hard deployment gate for everything: **P1-01** (verified backup + production index migration).

| Prog. | Status | Scope | Completed batches (evidence) | Remaining batches | Dependencies | Blockers | Owner decisions | Security risks | Testing | Docs | Deployment gate | Next action |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 00 | **Complete** (documentation) | master architecture + completion audit | P00 audit, matrix, registers | — | — | — | — | — | n/a | complete | n/a | none (reference only) |
| 01 | **Deployment blocked** (engineering complete, committed) | money & data integrity B-001…B-009 | Programme 01 (committed `383e811`; suites in regression) | P1-01 runbook execution (owner) | — | P1-01 | P1-01 (owner action) | indexes missing in production ⇒ money writes refused (fail closed) | in full regression | complete (`PROGRAMME_01_*`, runbook) | P1-01 | owner runs the P1-01 runbook |
| 02 | **Decision blocked** (in progress) | security & identity: auth, sessions, 2FA, recovery, OAuth, KYC encryption / key custody, retention, roles, ownership, headers, FE/BE permission consistency | W4, W5, W6, W7 (engineering), W8, W1 CSP (committed in `383e811`) | W1 admin 2FA (P0-06), W2 KYC encryption (A-01, P0-05), W3 OAuth / identity (P0-07), W7 presentation (P1-08), D-16 field / role rules | P01 | owner decisions | P0-05, P0-06, P0-07, A-01, P1-08, D-06, D-16, W6-01 | KYC data unencrypted (A-01), no admin 2FA, broad finance read access (D-16) | in full regression | readiness document current | P1-01 | owner answers P0-06 / A-01 / P0-05 first |
| 03 | **Engineering complete — awaiting review and commit approval** (03-F and the decision close-out are committed in `f97066d`; the P03DC-OD-01 refund-reduction change of 2026-12-07 is uncommitted; not "Complete" until the owner reviews it) | payments, withdrawals, settlements, reconciliation, liabilities, COD, refunds, finance governance | first package + 03-B + 03-C + 03-D + 03-E + V6 (committed `a3c6ded`, `e105623`) + 03-F (`HOME_GENIES_PROGRAMME_03F_REPORT.md`) + decision close-out D-05 / P0-02 / P03B-OD-02 (`HOME_GENIES_PROGRAMME_03_DECISION_CLOSEOUT_REPORT.md`) (both committed `f97066d`) + P03DC-OD-01 (e) refund reduction maker-checker (uncommitted; `HOME_GENIES_P03DC_OD01_REFUND_REDUCTION_REPORT.md`) | none (owner review / commit) | P02 masking (done), P1-01 | P1-01 (deployment); production-snapshot reconciliation dry run (go-live); P03-A06 severity to confirm (D-06) | launch decisions only: D-02, D-03, P0-01, P0-03…P0-04, P1-02…P1-05, P03-OD-01…05, P03B-OD-01, P03F-OD-01, P03DC-OD-01 (D-05, P0-02, P03B-OD-02, P03C-OD-01 / -02, P03E-R06 approved & implemented) | single-person COD confirm (D-03); manual refund booking (no provider refunds, DEF-11); single-person actions listed in P03DC-OD-01 | full regression 1,974 / 0 (89 suites), live 96 / 6, frontend 67 / 67, browser 19 / 19 (close-out report §6) | reports + registers current | P1-01 | owner reviews 03-F + the decision close-out and decides on commit |
| 04 | **Not started** (V6-04 notification deletion fixed in 03-E as a correction only) | notifications lifecycle, delivery, read / unread, deletion / retention, preferences, authorisation, support tickets, escalation, communications, audit, retries | — | P04 audit + build | P03 refund execution; P0-08; L-01 | decisions | P0-08, L-01, P0-05 | notification ownership (V6-04 tested), PII in messages | — | plan only | P1-01 | P04 audit batch after 03-F |
| 05 | **Not started** | health, readiness, logging, monitoring, alerts, jobs, recovery workers, dashboards, runbooks, backup / restore, incidents, performance | — (P03 added reconciliation UI and system-integrity API used by ops) | P05 audit + build | hosting choices P0-09; staging | decisions | P0-09 | no alerting on failed repair jobs | — | runbook P1-01 only | P1-01 | can start in parallel after 03-F |
| 06 | **Not started** (V6-02 state / city, V6-03 staff permission checklist fixed in 03-E as corrections only) | vendor lifecycle end to end | — | P06 audit + build | D-04, D-15, D-16, D-17, D-19, P1-06 | decisions | as listed | staff permission escalation (V6-03 enforced server-side) | — | vendor audits exist | P1-01 | P06 audit after P04 |
| 07 | **Not started** | tax, invoices, credit / debit notes, refund documents, exports | — | P07 audit (qualified tax adviser) + build | D-09, D-15, L-02; P06 HSN data | tax adviser | D-09, D-15, L-02 | — | — | — | P1-01 | questions to a tax adviser |
| 08 | **Engineering complete for the policy-independent scope + OD-P08-01 — awaiting review and commit approval** (2026-12-08, uncommitted; not "Complete": OD-P08-02 (a)–(f) block coupon checkout, P25) | Admin campaigns / banners / promotional messages / coupons with approval before publish; HomeGenie catalogue, tracked links, QR, share actions, visit tracking, earnings; invite link separated (B-034) | `HOME_GENIES_PROGRAMME_08_REPORT.md` | owner review; decisions | OD-P08-02 ⚠ (coupon funding, commission / settlement base, GST, refunds) | decisions | OD-P08-01…04, OD-M1, OD-M3, OD-M8 | consent, abuse, promotional liability, attribution disputes | — | report + matrix P1–P30 | P1-01 (13 new indexes) | owner + tax adviser answer OD-P08-02 (a)–(f) |

## 2. Overall progress (from the current matrix, 303 rows)
| Measure | Value |
|---|---|
| Implemented and verified (backend-verified; no repository UI tests) | 139 / 303 = **45.9 %** (after W8 N10, W4 D37 / M2, W1 L5) |
| Implemented in any form (verified + verification incomplete) | 165 / 303 = 54.5 % |
| Engineering-actionable rows (excluding owner-blocked 36, integration-blocked 20, deprecated 8) | 239; verified 139 = **58.2 %** |
| Partially implemented | 18 |
| Backend complete, frontend incomplete | 15 |
| Not implemented | 35 (7 of them Marketing Studio) — 2026-12-08 after Programme 08 (matrix now 313 rows; 153 implemented and verified) |
| Owner decisions open | 49 (26 block launch; P1-01 blocks deploying Programme 01; W6-01 added by W6, non-blocking; W5-01 added by W5, conditional) |
These figures count capabilities, not effort; they rely on historical test runs (Programme 01, 2026-11-23: 71 suites, 1,449 passed;
live 96 passed, 6 skipped) — not re-run for this audit.

## 3. Dependencies (critical path)
```
P1-01 verified backup + production index migration  ──►  (only then) deploy Programme 01
Programme 01 committed ──► P02: W8 static checks → W6 upgrades → W7 Approvals → W5 indexes → W4 exports → W1 2FA/CSP (P0-06) → W2 KYC (A-01, P0-05) → W3 IdP (P0-07)
P02 (roles, masking, identity) ──► P03 (gateway P0-01, two-person scope P0-02, rates P0-03, vendor commission P0-04, D-02, D-03, P1-02…P1-05)
P03 refund execution ──► P04 refund messages; P0-08 provider; L-01 grievance mechanism
P0-09 hosting ──► P05 backups / monitoring / alerting / staging (can overlap P03–P04)
D-04 ──► P06 delivery proof; D-15 ──► P06 HSN ──► P07 invoicing (L-02, D-09)
B-034 + OD-M1/M3/M8 ──► P08 MVP (OD-M6 superseded by OD-P08-01); P04 consent store ──► P08 leads; OD-M4 ──► AI captions; OD-M5 + Meta approval ──► WhatsApp API
```

## 4. Marketing Studio — full retained scope (Programme 08)
Not reduced to a share button. Design: `HOME_GENIE_MARKETING_STUDIO_ARCHITECTURE.md`; matrix module P (P1–P30).
**Programme 08 (2026-12-08, uncommitted):** built the admin Marketing Studio (P21–P26) and the HomeGenie sharing and earnings panel (P1, P2, P4,
P12, P15, P28–P30); see `HOME_GENIES_PROGRAMME_08_REPORT.md`. Later that day the owner approved OD-P08-01: the FIRST valid
HomeGenie link wins for 15 days from when it was opened, saved to the account (P27, implemented); coupon ownership is admin-only and
coupon checkout (P25) stays disabled until OD-P08-02 (a)–(f) are answered.
- **Sharing and attribution:** server-issued product links (`/s/<code>`) with first-valid HomeGenie attribution for 15 days (OD-P08-01),
  link id and channel (M1); WhatsApp one-to-one sharing from the member's own WhatsApp (M2) and member-side campaign kits without bulk sending
  (M3); Instagram / Facebook (M4) and other channels (M5); link previews (P18); product pages for link recipients (P19, OD-M1).
- **Content:** AI-assisted captions (M6, OD-M4) and curated hashtags (M7); posters and QR creatives with current, date-stamped prices
  (M8, OD-M3); saved and approved templates (M11, OD-M8); compliance guard-rails — no earnings / recruitment / health-cure claims (P20).
- **Campaigns:** festival and seasonal campaigns (M9), personal campaign calendar with in-app reminders only (M10).
- **Measurement:** first-party click and conversion tracking (M12), channel attribution (M13), marketing performance dashboard (M15) — no
  fabricated reach or impressions.
- **Leads:** consent-based customer enquiries and lead tracking under DPDP (M14).
- **Future integrations:** official WhatsApp Business Platform with opted-in templates only (M16, OD-M5) and Meta Graph API publishing
  for members' own accounts (M17).
- **Rules:** no recruitment-based earnings, no unauthorised bulk messaging, no contact scraping, no spam automation, no fabricated
  analytics, no unofficial APIs, approved products at current prices only, correct attribution preserved.
- **Phases:** MVP (M1, M2, M4, M5, M6 template-only, M7, M8, M11, M12, M13, M15, P18) → phase 2 (M3, M9, M10, M14, M6 with AI) → phase 3
  (M16, M17).

## 5. Programme completion gates (apply to every programme)
1. Every in-scope matrix row reaches "Implemented and verified", or is explicitly recorded as blocked by a named decision / integration.
2. Full in-process regression, live-server suites, frontend build / lint / unit tests and the browser smoke suite are green (results
   recorded with counts and skip reasons).
3. No protected rule changed (financial boundaries, 30 / 10 / 5 and inactive depth logic, attribution, no recruitment earnings,
   maker-checker, refund / settlement authority, data isolation, approved design) — roadmap items that touch them are marked ⚠ in the
   decision register and need the owner's explicit answer.
4. Matrix, remaining-work register, decision register and specification documents updated; historical documents kept.
5. Nothing deployed or migrated in production without the owner; no production verification claimed without evidence.

## 6. Items that could alter protected rules (flagged, not changed)
| Item | Rule at risk | Decision |
|---|---|---|
| Locking or changing commission rates (B-012) | 30 / 10 / 5 percentages | P0-03 |
| Two-person scope for money actions (B-013) | maker-checker | P0-02 |
| COD confirmation authority | refund / payment authority | D-03 |
| Delivery confirmation by admins | payout eligibility | D-04 |
| Closing not-supplied refund cases without refund | commission on undelivered goods | P1-03 |
| New platform roles | money authority | D-16 |
| Marketing attribution changes (legacy links, ineligible codes, platform WhatsApp credit, vendor use) | attribution, financial boundaries | OD-M2, OD-M5, OD-M6, OD-M7 |
| Direct-selling compliance review | business model | L-03 |

## 7. Recommended next action
1. Owner: review and commit the Programme 00 / 01 / reconciliation work on a branch (nothing is committed today).
2. Owner: P1-01 — verified backup, then the production index migration — before any deployment of Programme 01.
3. Owner: answer the Programme 02 decisions that unblock the most work: P1-08 (W7), P0-06 (W1), A-01 + P0-05 (W2), P0-07 (W3), D-16 (W4).
4. Engineering: W8, W6, W5 and W4 are done (uncommitted); next W7 once P1-08 is answered, otherwise the parts of W1 that need no decision (CSP, session hardening).
5. Owner: deploy the W6 dependency upgrades together with Programme 01 (same deployment gate, P1-01); answer W6-01 (replace Create React
   App) and D-10 (retire the Emergent environment) to clear the remaining, non-runtime advisories.
