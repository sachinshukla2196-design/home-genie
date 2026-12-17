"""HOME GENIES — read-only check of the Phase 5 financial demo in the local demo database (hg_local_demo_test).

    python scripts/demo_verify_finance.py        (also run by:  bash backend/scripts/run_local_demo.sh verify)

It only READS. Every figure is computed from the stored records (orders, commissions, wallets, wallet ledger, withdrawal
requests, approvals, vendor ledger, journal) and compared with the expected demo outcome. Exit code 1 if anything differs.
"""
import sys

from pymongo import MongoClient

URL, NAME = "mongodb://127.0.0.1:27018", "hg_local_demo_test"
db = MongoClient(URL, serverSelectionTimeoutMS=3000)[NAME]
fails = []


def check(label, got, want):
    ok = got == want
    if not ok:
        fails.append(label)
    print(f"  [{'ok' if ok else 'DIFFERENT'}] {label}: {got}" + ("" if ok else f"   (expected {want})"))


def rs(p):
    return f"Rs {p / 100:,.2f}"


def hg(mobile):
    return db.users.find_one({"mobile": mobile}, {"_id": 0}) or {}


def comms(user, ctype):
    return list(db.commissions.find({"user_id": user.get("id"), "type": ctype}, {"_id": 0}))


def wallet(user):
    return db.wallets.find_one({"user_id": user.get("id")}, {"_id": 0}) or {}


print(f"database: {NAME} on {URL} (read only)")
sneha, kavya, nisha, ritu, swati = (hg(m) for m in ("9840000107", "9840000108", "9840000109", "9840000110", "9840000111"))

print("\n1. Sneha Kapoor — qualifying purchase of Rs 2,500 excl. GST and the 30 % benefit")
q = db.orders.find_one({"id": (sneha.get("hg_qualification") or {}).get("order_id")}, {"_id": 0}) or {}
check("qualifying order value excl. GST", rs(q.get("subtotal_paise", 0)), "Rs 2,500.00")
check("qualifying order paid incl. 5 % GST", rs(q.get("total_paise", 0)), "Rs 2,625.00")
b = comms(sneha, "HG_PURCHASE_BENEFIT")
check("30 % benefit records (once only)", [(rs(x["amount_paise"]), x["status"]) for x in b], [("Rs 750.00", "RELEASED")])

print("\n2. Sneha's 10 % sharing commissions (whole order excl. GST)")
lc = sorted((rs(x["amount_paise"]), x["status"], x["order_number"]) for x in comms(sneha, "HG_LINK_COMMISSION"))
check("link commissions (released + pending)", [(a, s) for a, s, _ in lc], [("Rs 250.00", "PENDING"), ("Rs 250.00", "RELEASED")])

print("\n3. Pending versus released balances (wallet = ledger)")
w = wallet(sneha)
check("Sneha available", rs(w.get("available_balance_paise", 0)), "Rs 650.00")
w150 = (db.withdrawal_requests.find_one({"user_id": sneha.get("id"), "amount_paise": 15000}, {"_id": 0}) or {}).get("status")
if w150 == "paid":       # after the browser walkthrough, where a Super Admin paid it
    check("Sneha pending (Rs 250 pending commission; the Rs 150 request has been paid)", rs(w.get("pending_balance_paise", 0)), "Rs 250.00")
else:
    check("Sneha pending (Rs 250 pending commission + Rs 150 held for an approved withdrawal)", rs(w.get("pending_balance_paise", 0)), "Rs 400.00")
check("Nisha's benefit (provisional, inside the return window)", [(rs(x["amount_paise"]), x["status"]) for x in comms(nisha, "HG_PURCHASE_BENEFIT")],
      [("Rs 750.00", "PENDING")])
check("Kavya's benefit (released)", [(rs(x["amount_paise"]), x["status"]) for x in comms(kavya, "HG_PURCHASE_BENEFIT")], [("Rs 750.00", "RELEASED")])

print("\n4. Withdrawals (approver != payer; failed payout returned exactly once; reason on rejection)")
wds = {r["amount_paise"]: r for r in db.withdrawal_requests.find({"user_id": sneha.get("id")}, {"_id": 0})}
check("Rs 400: paid, then the bank returned it", (wds.get(40000) or {}).get("status"), "payout_failed")
check("  ... returned to available once (ledger rows)", db.wallet_transactions.count_documents(
    {"user_id": sneha.get("id"), "op_key": f"withdrawal_failed:{(wds.get(40000) or {}).get('id')}"}), 1)
check("Rs 200: rejected", (wds.get(20000) or {}).get("status"), "rejected")
check("  ... with the reason she sees", bool((wds.get(20000) or {}).get("rejection_reason")), True)
check("Rs 300: paid", (wds.get(30000) or {}).get("status"), "paid")
check("Rs 150: approved by Finance (paid by a Super Admin in the browser walkthrough)", (wds.get(15000) or {}).get("status") in ("approved", "paid"), True)
paid = wds.get(30000) or {}
check("  paid request: approver and payer are different people", bool(paid.get("approved_by")) and paid.get("approved_by") != paid.get("paid_by"), True)

print("\n5. Suspensions")
check("Kavya compliance-suspended (reason + evidence stored)", bool(((kavya.get("hg_suspensions") or {}).get("compliance") or {}).get("evidence")), True)
check("Ritu purchase-suspended after her qualifying purchase was refunded", bool((ritu.get("hg_suspensions") or {}).get("purchase")), True)
check("Ritu's 30 % reversed in full", [x["status"] for x in comms(ritu, "HG_PURCHASE_BENEFIT")], ["REVERSED"])
check("Swati approved but not qualified", (swati.get("status"), bool(swati.get("hg_qualification"))), ("green", False))
hist = [h["event"] for h in db.hg_suspension_history.find({"user_id": kavya.get("id")}, {"_id": 0, "event": 1}).sort("at", 1)]
check("Kavya's history is kept (append-only)", "compliance_suspended" in hist, True)

print("\n6. Manual money: evidence + Super Admin checker")
mc2 = (db.financial_approvals.find_one({"_id": "wallet_credit:local-demo-mc2"}, {"_id": 0, "status": 1}) or {}).get("status")
for key, want in (("wallet_credit:local-demo-mc1", "approved"), ("wallet_credit:local-demo-mc2", mc2 if mc2 in ("pending", "approved") else "pending")):
    a = db.financial_approvals.find_one({"_id": key}, {"_id": 0}) or {}
    who = (db.users.find_one({"id": a.get("checker_id")}, {"_id": 0, "role": 1}) or {}).get("role")
    check(f"{key.split(':')[1]}: status / evidence / checker role", (a.get("status"), bool(a.get("evidence")), who),
          (want, True, "super_admin" if want == "approved" else None))
adj = list(db.financial_approvals.find({"kind": "vendor_adjustment"}, {"_id": 0, "status": 1, "evidence": 1}))
got = sorted((a["status"], bool(a.get("evidence"))) for a in adj)
check("vendor adjustments: first approved by a Super Admin, second pending or approved, both with evidence",
      got in ([("approved", True), ("pending", True)], [("approved", True), ("approved", True)]), True)
if got == [("approved", True), ("approved", True)]:
    check("second adjustment (-Rs 120) posted to the vendor ledger", db.vendor_ledger.count_documents({"type": "ADJUSTMENT", "amount_paise": -12000}), 1)
if mc2 == "approved":
    check("Nisha's Rs 75 credit reached her available balance", rs(wallet(nisha).get("available_balance_paise", 0)), "Rs 75.00")
check("approved vendor adjustment posted to the vendor ledger", db.vendor_ledger.count_documents({"type": "ADJUSTMENT", "amount_paise": 25000}), 1)

print("\n7. Vendor settlements and their ledger rows")
for s in db.settlements.find({}, {"_id": 0, "number": 1, "status": 1, "amount_paise": 1, "vendor_id": 1}):
    rows = db.vendor_ledger.count_documents({"vendor_id": s["vendor_id"], "type": "SETTLEMENT_PAID", "amount_paise": -s["amount_paise"]})
    print(f"  settlement {s['number']}: {s['status']}, {rs(s['amount_paise'])}, ledger rows: {rows}")
    if s["status"] == "paid" and rows != 1:
        fails.append(f"settlement {s['number']} ledger")

print("\n8. Central journal")
tot_d = tot_c = 0
for e in db.journal_entries.find({}, {"lines": 1}):
    tot_d += sum(x["debit"] for x in e["lines"])
    tot_c += sum(x["credit"] for x in e["lines"])
check("journal balanced (debits = credits)", tot_d == tot_c, True)
print(f"  entries: {db.journal_entries.count_documents({})}, total debits {rs(tot_d)}")
print("  (the full reconciliation against every source runs on the Financial dashboard and in the seed)")

print("\nRESULT:", "all figures as expected" if not fails else f"{len(fails)} difference(s): {fails}")
sys.exit(1 if fails else 0)
