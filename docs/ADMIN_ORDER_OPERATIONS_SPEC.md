# HOME GENIES — Admin order operations (Batch 13, Phase 9; ADM-06)

Code: `backend/admin_order_ops.py`, `admin_routes.update_order_status` (reason), frontend `pages/admin/AdminOrderOps.js`
(Order lookup + order detail), link from the existing Orders page. Tests: `tests/test_admin_order_ops_b13.py`.

## Order list — `GET /api/admin/order-ops/orders` (any admin role)
Server-side filters: free text (order number, order id, delivery name, customer name / mobile / account id), vendor, payment status,
order status, vendor fulfilment step, method (prepaid / COD), refund state (none / partial / full / open refund case), has return,
IST date range. Sorting by date, total or number; paging (default 25). Each row: number, date, statuses, total, refunded, lines,
vendors and each vendor's step, customer name with **masked** mobile, flags (needs refund, refund due after cancel, duplicate payment).
The older `GET /api/admin/orders` (used by the payment-exception workflows on the Orders page) is unchanged.

## Export — `GET /api/admin/order-ops/orders.csv`
super_admin, admin, accounts_admin (support refused). Same filters, max 5,000 rows, no addresses, masked mobile, spreadsheet-formula
safe, and every export is audited with its filters.

## Order detail — `GET /api/admin/order-ops/orders/{id}`
One read of every source: order money (goods GST-inclusive, GST contained, COD fee, total, refunded, payment reference, invoice,
duplicate captures, COD collection / discrepancy, expected COD cash, commission base); the **address snapshot**; the customer (full
contact for super_admin / admin / support_admin, masked for accounts_admin); the attributed HomeGenie; **each vendor separately**
(goods value, lines, status, tracking, timeline, delivery evidence note, delivered time, refund due, its ledger entries and net, and
whether its money is payable now with the finance rule's reason); the whole-order delivery and commission eligibility; payment
attempts; commissions (member, type, amount, reversed, status); returns; refund cases and refund events; the audit history.
Webhook events are stored per gateway event, not per order, so they are not listed (documented gap).

## Actions
No new money action. Status change keeps its endpoint and permission and now records a **reason** (the detail screen requires
one); for vendor goods it is recorded as `status_set_by_admin` and is not a delivery (owner decision D-04 open). Refunds, COD
confirmation, UPI confirmation, returns and refund cases keep their own endpoints, permissions, two-person rules and audits.
An admin cannot create a delivery record to make an order payable: delivery comes only from the vendor fulfilment.

## COD cash: what admins and finance see (Programme 03-C, 2026-11-28)
- **Confirm cash collected** (admin / super_admin) on a cancelled order: refused ("This order is cancelled, so cash cannot be confirmed
  for it"), and the attempt is recorded in the audit log (`cod_collection_refused`). If the order is cancelled, or a seller rejects its
  part, while the admin is confirming, the confirmation is refused with 409 - refresh: the amount to collect may have changed.
- **Confirming twice** (double click, lost response, retry) changes nothing and answers "already recorded". A mismatch report that
  arrives after another admin's full confirmation is kept in the audit log (`cod_report_after_collection`).
- **Resolve a COD hold** (finance, a different person from the reporter): refused with 409 when the order was cancelled
  (`cod_discrepancy_resolution_refused` in the audit log). The amount checked is what is due now: if a seller did not supply part
  of the order after the hold was reported, only the reduced amount can be recorded.
- **A held order that is cancelled** keeps its reported cash outside the app until the owner decides P03C-OD-01; it appears in the
  finance reconciliation (`cod` domain, `cancelled_order_with_open_cod_discrepancy`). Handle the cash by the finance process.
- **Seller rejects while a payment / collection lands**: the rejection gets 409; the seller retries and the refund owed for its lines
  is then recorded as usual.

## Refund status and COD holds (Programme 03-D, 2026-11-28)
- **"Refunded" status** can be chosen only for an order whose money was returned through the refund flow. On an unpaid order
  (COD cash not collected or held, online payment not received) it is refused: "Nothing has been paid on this order, so it cannot be
  marked refunded. Cancel it instead (its stock is returned)." Paid orders still use the Refund action.
- **Cancelling an order with a held COD collection** is allowed (unchanged, pending owner decision P03C-OD-01); the admin now sees a
  warning that the reported cash is not recorded as collected and that finance must review it. The reported amount is in the audit log.
- **A return on a COD order whose cash is not yet confirmed**: inspection, restock and the refund case happen as usual, but finance
  cannot start the refund until the cash collection is recorded ("This order's payment is not recorded yet…"). Confirm the cash first.

## COD outcomes and reconciliation screen (Programme 03-E, 2026-11-28)
- **Cancelled order with a held COD collection:** finance (a different person from the reporter) records the actual cash outcome:
  `POST /api/admin/finance/cod-discrepancies/{id}/close-cancelled` with the cash received (0 if none), evidence type and reference,
  and a reason. Cash above 0 needs courier / provider evidence; all of it becomes the customer's cancellation refund case.
- **More cash than is due** (a seller did not supply part, or the courier collected more): resolve the hold with `confirm_excess`;
  the amount due is recorded as the sale, the excess becomes its own refund case for the customer (two-person confirmation as usual).
- **Finance → Reconciliation** (`/admin/finance/reconciliation`, super admin / accounts admin): read-only report of every money check,
  filters, search, detail view and system integrity. Nothing on that screen changes any record.
