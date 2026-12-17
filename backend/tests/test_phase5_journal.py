"""Phase 5 (instruction section 12) - the central double-entry journal (journal.py).

  * Every entry balances, at write time: an unbalanced entry, an unknown account, a line with both or neither side, or a non-integer
    amount is refused and NOTHING is stored.
  * Append-only and idempotent: the same source posts once (retries, concurrent sweeps); a different entry under an existing key is
    refused, never overwritten.
  * Fed from the immutable source records: customer collections (with the COD fee as admin revenue), customer refunds, vendor
    ledger rows, HomeGenie wallet rows (10 % and 30 % in separate accounts, releases, clawbacks, withdrawals held / paid / failed).
  * reconcile() proves the journal equals every source (vendor payables per vendor, HomeGenie wallets per member, collections) and
    catches a source that drifts.

Throwaway database on the isolated test MongoDB. Run on its own: `pytest tests/test_phase5_journal.py -n 0`.
"""
import asyncio
import os

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME_P5J", "homegenies_p5_journal_test"), "JWT_SECRET": "p5j-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import shop_routes  # noqa: E402
import journal as J  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id, add_wallet_transaction  # noqa: E402

ADDR = {"full_name": "Asha Rao", "mobile": "9000066666", "line1": "3 Lane", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
PRICE = 1050.0                 # Rs 1,050 including 5 % GST = Rs 1,000 excluding GST


def _hdr(key):
    return {"Authorization": f"Bearer {create_token(S[key]['id'])}"}


def _run(c, fn):
    return c.portal.call(fn)


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app, raise_server_exceptions=False) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            import db_indexes
            await db_indexes.apply()
            await db.business_settings.update_one({"id": "business_settings"}, {"$set": {"return_window_days": 7}})
            qualified = {"order_id": "earlier", "status": "confirmed", "kind": "first", "benefit": True}
            people = [("sup", "super_admin", "green", None), ("fin1", "accounts_admin", "green", None), ("fin2", "accounts_admin", "green", None),
                      ("support", "support_admin", "green", None), ("newhg", "distributor", "green", None), ("L1", "distributor", "green", qualified),
                      ("cust", "customer", "customer", None), ("vowner", "vendor", "green", None), ("vother", "vendor", "green", None)]
            for key, role, status, q in people:
                u = {"id": new_id(), "distributor_id": "P5J" + key.upper(), "full_name": f"{key} Person", "mobile": f"9400099{len(S):03d}",
                     "email": f"{key}@example.test", "password_hash": hash_password("Pass-1234x"), "role": role, "status": status,
                     "account_status": "active", "created_at": now_iso(), "updated_at": now_iso(), **({"hg_qualification": q} if q else {})}
                await db.users.insert_one(dict(u))
                S[key] = u
            await db.kyc_records.insert_one({"id": new_id(), "user_id": S["L1"]["id"], "status": "verified", "created_at": now_iso()})
            v = {"id": new_id(), "user_id": S["vowner"]["id"], "business_name": "Journal Traders", "status": "approved", "created_at": now_iso()}
            await db.vendors.insert_one(dict(v))
            await db.vendors.insert_one({"id": new_id(), "user_id": S["vother"]["id"], "business_name": "Other Traders", "status": "approved",
                                         "created_at": now_iso()})
            S["vendor"] = v
            pid = "p5j-" + new_id()[:6]
            await db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Journal product", "images": [], "mrp": PRICE + 100,
                                          "selling_price": PRICE, "gst_percent": 5, "stock": 100000, "category": "Sarees", "options": [],
                                          "is_active": True, "approval_status": "approved", "vendor_id": v["id"],
                                          "vendor_name": "Journal Traders", "created_at": now_iso()})
            S["p"] = pid
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


def _order(c, who, qty=3, token=None):
    body = {"items": [{"product_id": S["p"], "quantity": qty}], "address": ADDR, "payment_method": "online"}
    if token:
        body["attribution_token"] = token
    r = c.post("/api/orders", json=body, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _pay(c, o):
    sid = "cs_" + new_id()[:12]
    _run(c, lambda: db.payment_transactions.insert_one({"id": new_id(), "session_id": sid, "order_id": o["id"], "user_id": o["user_id"],
                                                        "amount": o["total"], "status": "initiated", "payment_status": "pending",
                                                        "created_at": now_iso()}))
    _run(c, lambda: shop_routes._process_paid_order(sid))


def _tok(c, hg, visitor):
    r = c.post("/api/homegenie/links", json={"product_id": S["p"]}, headers=_hdr(hg))
    assert r.status_code == 200, r.text
    r = c.post(f"/api/marketing/visit/{r.json()['link']['code']}", json={"visitor": "v-" + new_id()[:10]}, headers=_hdr(visitor))
    return r.json()["referral"]["token"]


def _bal(tb, account):
    return next(r for r in tb["accounts"] if r["account"] == account)["balance_paise"]


# ====================================================================== write-time rules (pure / direct)
def test_an_unbalanced_or_malformed_entry_is_refused_and_nothing_is_stored(c):
    bad = [
        [J.dr("cash:bank", 100), J.cr("vendor:payable", 99)],                       # does not balance
        [J.dr("cash:nowhere", 100), J.cr("vendor:payable", 100)],                   # unknown account
        [{"account": "cash:bank", "debit": 100, "credit": 100}, J.cr("vendor:payable", 0)],   # both sides on one line
        [{"account": "cash:bank", "debit": 1.5, "credit": 0}, {"account": "vendor:payable", "debit": 0, "credit": 1.5}],  # not paise
        [],
    ]
    for lines in bad:
        with pytest.raises(J.UnbalancedEntry):
            _run(c, lambda: J.post("test:bad:" + new_id(), "test", lines, {"type": "test"}))
    assert _run(c, lambda: db.journal_entries.count_documents({"kind": "test"})) == 0


def test_posting_is_idempotent_and_a_conflicting_repost_is_refused_not_overwritten(c):
    key = "test:once:" + new_id()
    lines = [J.dr("cash:bank", 500), J.cr("expense:hg_other", 500)]

    async def four():
        return await asyncio.gather(*[J.post(key, "test_once", lines, {"type": "test"}) for _ in range(4)], return_exceptions=True)
    outs = _run(c, four)
    assert sum(1 for o in outs if isinstance(o, tuple) and o[1]) == 1
    with pytest.raises(J.UnbalancedEntry):
        _run(c, lambda: J.post(key, "test_once", [J.dr("cash:bank", 600), J.cr("expense:hg_other", 600)], {"type": "test"}))
    assert _run(c, lambda: db.journal_entries.find_one({"_id": key}))["total_paise"] == 500
    _run(c, lambda: db.journal_entries.delete_many({"kind": "test_once"}))        # test-only cleanup of the synthetic entry


def test_the_cod_fee_is_admin_revenue_in_the_collection_entry(c):
    order = {"id": "o-cod", "order_number": "ORDX", "paid_at": now_iso(), "payment_method": "cod", "total_paise": 107_500, "cod_fee_paise": 2_500}
    key, _, lines, _, _ = J.collection_entry(order)
    assert key == "collect:o-cod"
    assert lines == [J.dr("cash:cod", 107_500, "o-cod"), J.cr("clearing:orders", 105_000, "o-cod"), J.cr("revenue:cod_fee", 2_500, "o-cod")]
    assert J.collection_entry({**order, "paid_at": None}) is None                    # unpaid orders are not collections


# ====================================================================== end to end: sources -> journal -> reconcile
def test_the_journal_carries_every_source_balances_and_reconciles(c):
    # 1. the approved HG's first qualifying purchase (Rs 3,150 incl GST = Rs 3,000 ex-GST): 30 % benefit = Rs 900
    first = _order(c, "newhg", qty=3)
    _pay(c, first)
    # 2. a customer buys through L1's link: 10 % of Rs 3,000 = Rs 300
    sale = _order(c, "cust", qty=3, token=_tok(c, "L1", "cust"))
    _pay(c, sale)
    # 3. a partial refund of that sale reverses the whole 10 % and gives back Rs 1,050
    _run(c, lambda: shop_routes.reverse_order_financials(sale["id"], refund_amount=1050.0, reference="RF-J1"))
    # 4. L1 has Rs 500 credited (approved credit), withdraws Rs 200: approved, paid, then the bank returns it
    _run(c, lambda: add_wallet_transaction(S["L1"]["id"], "MANUAL_ADMIN_CREDIT", 500.0, "CREDITED", reference="test", description="funding"))
    wd = c.post("/api/withdrawals", json={"amount": 200, "request_key": new_id()}, headers=_hdr("L1")).json()
    assert c.put(f"/api/admin/withdrawals/{wd['id']}", json={"action": "approve"}, headers=_hdr("fin1")).status_code == 200
    assert c.put(f"/api/admin/withdrawals/{wd['id']}", json={"action": "mark_paid", "payout_reference": "UTR-J-1"},
                 headers=_hdr("fin2")).status_code == 200
    assert c.put(f"/api/admin/withdrawals/{wd['id']}", json={"action": "mark_failed", "note": "Bank returned the transfer"},
                 headers=_hdr("fin1")).status_code == 200

    # finance only: support cannot run or read the journal
    assert c.post("/api/admin/finance/journal/sync", headers=_hdr("support")).status_code == 403
    assert c.get("/api/admin/finance/journal/trial-balance", headers=_hdr("support")).status_code == 403
    out = c.post("/api/admin/finance/journal/sync", headers=_hdr("fin1")).json()
    assert out["errors"] == [] and out["posted"] > 0, out
    again = c.post("/api/admin/finance/journal/sync", headers=_hdr("fin2")).json()
    assert again["posted"] == 0 and again["already"] == out["posted"] + out["already"]              # idempotent

    tb = c.get("/api/admin/finance/journal/trial-balance", headers=_hdr("fin1")).json()
    assert tb["balanced"] and tb["total_debit_paise"] == tb["total_credit_paise"] > 0
    assert _bal(tb, "cash:gateway") == 315_000 + 315_000 - 105_000            # two collections, one refund out
    assert _bal(tb, "expense:hg_purchase_benefit") == 90_000                  # 30 % of Rs 3,000 ex-GST, in its own account
    assert _bal(tb, "expense:hg_link_commission") == 0                         # Rs 300 posted, then reversed in full by the refund
    assert _bal(tb, "expense:hg_manual_credit") == 50_000
    assert _bal(tb, "cash:bank") == 0                                          # Rs 200 paid out, Rs 200 returned by the bank
    assert _bal(tb, "hg:available") == 50_000                                  # L1: the credit is fully available again
    link = _run(c, lambda: db.journal_entries.find({"source.wallet_type": "HG_LINK_COMMISSION"}, {"_id": 0}).to_list(None))
    assert [ln["account"] for ln in link[0]["lines"]] == ["expense:hg_link_commission", "hg:pending"]

    rec = c.get("/api/admin/finance/journal/reconcile", headers=_hdr("fin1")).json()
    assert rec["ok"] is True and rec["issues"] == [], rec
    assert rec["unallocated_collections_paise"] == 0                           # every rupee collected is allocated (vendor goods)

    # date filter: nothing is dated before the data existed
    assert c.get("/api/admin/finance/journal/trial-balance?date_to=2020-01-01", headers=_hdr("fin1")).json()["entries"] == 0
    assert c.get("/api/admin/finance/journal/trial-balance?date_from=bad", headers=_hdr("fin1")).status_code == 422
    # every entry names its source
    rows = c.get(f"/api/admin/finance/journal/entries?source_id={sale['id']}", headers=_hdr("fin1")).json()["items"]
    assert {r["kind"] for r in rows} >= {"customer_collection", "customer_refund", "vendor_sale_collected"}


def test_reconcile_catches_a_source_that_drifts_from_the_journal(c):
    _run(c, lambda: db.wallets.update_one({"user_id": S["L1"]["id"]}, {"$inc": {"available_balance_paise": 1}}))
    rec = _run(c, J.reconcile)
    assert rec["ok"] is False and any(i["check"] == "hg_available" and i["user_id"] == S["L1"]["id"] for i in rec["issues"])
    _run(c, lambda: db.wallets.update_one({"user_id": S["L1"]["id"]}, {"$inc": {"available_balance_paise": -1}}))
    assert _run(c, J.reconcile)["ok"] is True


def test_the_release_job_posts_new_money_to_the_journal(c):
    o = _order(c, "cust", qty=1)
    _pay(c, o)
    assert not _run(c, lambda: db.journal_entries.find_one({"_id": f"collect:{o['id']}"}))
    r = c.post("/api/cron/release-points", headers={"Authorization": "Bearer cron-test-secret"})
    assert r.status_code == 200, r.text
    assert _run(c, lambda: db.journal_entries.find_one({"_id": f"collect:{o['id']}"}))
    assert _run(c, J.reconcile)["ok"] is True


# ====================================================================== dashboard and statements (instruction sections 9, 10, 12)
def test_the_dashboard_is_computed_from_the_journal_and_is_finance_only(c):
    assert c.get("/api/admin/finance/dashboard", headers=_hdr("support")).status_code == 403
    d = c.get("/api/admin/finance/dashboard", headers=_hdr("fin1")).json()
    tb = c.get("/api/admin/finance/journal/trial-balance", headers=_hdr("fin1")).json()
    assert d["balanced"] and d["reconciliation"]["ok"] is True
    assert d["homegenie"]["purchase_benefit_net_paise"] == _bal(tb, "expense:hg_purchase_benefit") == 90_000
    # Rs 300 on the refunded sale was reversed in full; the customer's later Rs 1,000 order pays her locked winner L1 Rs 100
    assert d["homegenie"]["link_commission_net_paise"] == 10_000 and d["homegenie"]["reversed_paise"] == 30_000
    assert d["collections"]["total_paise"] == d["collections"]["online_paise"] > 0 and d["refunds_paid_paise"] == 105_000
    assert d["profit"]["net_paise"] == d["profit"]["revenue_paise"] - d["profit"]["expenses_paise"]
    assert d["position_at_end"]["net_paise"] == d["profit"]["net_paise"]        # all time: equity = accumulated profit
    assert d["collection_agent_expenses_paise"] is None                         # not invented: the agent model is pending
    assert c.get("/api/admin/finance/dashboard?date_from=2026-12-31&date_to=2026-01-01", headers=_hdr("fin1")).status_code == 400
    empty = c.get("/api/admin/finance/dashboard?date_to=2020-01-01", headers=_hdr("fin1")).json()
    assert empty["entries"] == 0 and empty["collections"]["total_paise"] == 0


def test_dashboard_exports_are_real_pdf_and_excel_files(c):
    import io
    import openpyxl
    pdf = c.get("/api/admin/finance/dashboard/export?format=pdf", headers=_hdr("fin1"))
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content[:5] == b"%PDF-"
    x = c.get("/api/admin/finance/dashboard/export?format=xlsx", headers=_hdr("fin1"))
    assert x.status_code == 200 and "spreadsheetml" in x.headers["content-type"]
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    cells = {r[0]: r[1] for r in ws.iter_rows(values_only=True) if r and r[0]}
    assert cells["HomeGenie 30% personal purchase benefit (net)"] == "900.00" and cells["Journal balanced"] == "yes"
    assert c.get("/api/admin/finance/dashboard/export?format=doc", headers=_hdr("fin1")).status_code == 400
    assert c.get("/api/admin/finance/dashboard/export?format=pdf", headers=_hdr("support")).status_code == 403
    assert _run(c, lambda: db.audit_logs.count_documents({"action": {"$regex": "export"}, "user_id": S["fin1"]["id"]})) >= 2


def test_a_homegenie_downloads_only_her_own_statement_and_formulas_stay_text(c):
    import io
    import openpyxl
    _run(c, lambda: add_wallet_transaction(S["L1"]["id"], "MANUAL_ADMIN_CREDIT", 1.0, "CREDITED", reference="t",
                                           description="=HYPERLINK(\"http://evil\")"))
    x = c.get("/api/wallet/statement/export?format=xlsx", headers=_hdr("L1"))
    assert x.status_code == 200, x.text
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    texts = [v for row in ws.iter_rows(values_only=True) for v in row if isinstance(v, str)]
    assert "Withdrawal payout failed (amount returned)" in texts and "Credit (approved)" in texts
    assert not any(t.startswith("=") for t in texts)                             # the injected formula is stored as text
    assert not any("30% personal purchase benefit" in t for t in texts)          # newhg's benefit is not in L1's statement
    pdf = c.get("/api/wallet/statement/export?format=pdf&date_from=2020-01-01&date_to=2099-12-31", headers=_hdr("L1"))
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    assert c.get("/api/wallet/statement/export?format=pdf", headers=_hdr("cust")).status_code == 403
    assert c.get("/api/wallet/statement/export?format=pdf&date_from=2026-13-01", headers=_hdr("L1")).status_code == 400
    # a suspended HomeGenie can still download her statement (view, not withdraw)
    _run(c, lambda: db.users.update_one({"id": S["L1"]["id"]}, {"$set": {"hg_suspensions.compliance": {"since": now_iso()}}}))
    assert c.get("/api/wallet/statement/export?format=pdf", headers=_hdr("L1")).status_code == 200
    _run(c, lambda: db.users.update_one({"id": S["L1"]["id"]}, {"$unset": {"hg_suspensions": ""}}))


def test_a_vendor_downloads_only_its_own_settlement_statement(c):
    import io
    import openpyxl
    x = c.get("/api/vendor/finance/statement/export?format=xlsx", headers=_hdr("vowner"))
    assert x.status_code == 200, x.text
    rows = list(openpyxl.load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True))
    assert any(r[1] == "Sale" for r in rows if r and len(r) > 1) and any(r[3] == "Net for the period" for r in rows if r and len(r) > 3)
    other = openpyxl.load_workbook(io.BytesIO(c.get("/api/vendor/finance/statement/export?format=xlsx", headers=_hdr("vother")).content)).active
    assert not any(r[1] == "Sale" for r in other.iter_rows(values_only=True) if r and len(r) > 1)
    assert c.get("/api/vendor/finance/statement/export?format=pdf", headers=_hdr("vowner")).content[:5] == b"%PDF-"
    assert c.get("/api/vendor/finance/statement/export?format=pdf", headers=_hdr("L1")).status_code == 403


def test_the_dashboard_posts_pending_records_first_so_a_lagging_journal_is_not_reported_as_a_mismatch(c):
    """Phase 5 browser check finding: right after new money (here a paid order) the journal lagged its sources until the next
    release-job run, and the dashboard showed that lag as reconciliation issues. The dashboard now posts pending records first."""
    o = _order(c, "cust", qty=1)
    _pay(c, o)
    assert not _run(c, lambda: db.journal_entries.find_one({"_id": f"collect:{o['id']}"}))
    assert _run(c, J.reconcile)["ok"] is False                                   # the lag itself is visible to reconcile
    d = c.get("/api/admin/finance/dashboard", headers=_hdr("fin1")).json()
    assert d["sync"]["posted"] >= 1 and d["sync"]["errors"] == 0
    assert d["reconciliation"]["ok"] is True and d["balanced"]
    assert _run(c, lambda: db.journal_entries.find_one({"_id": f"collect:{o['id']}"}))
    again = c.get("/api/admin/finance/dashboard", headers=_hdr("fin1")).json()
    assert again["sync"]["posted"] == 0                                          # idempotent: nothing posted twice
    assert c.get("/api/admin/finance/dashboard", headers=_hdr("support")).status_code == 403


def test_money_left_in_clearing_is_explained_per_order_or_reported(c):
    """Demo correction: 'no unexplained differences'. A paid order the vendor rejects leaves the money in clearing until finance
    refunds it: the open refund case explains it. Clearing money with no open refund case is a reconciliation issue."""
    o = _order(c, "cust", qty=1)
    _pay(c, o)
    r = c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr("vowner"), json={"status": "rejected", "note": "Item damaged at our warehouse"})
    assert r.status_code == 200, r.text
    d = c.get("/api/admin/finance/dashboard", headers=_hdr("fin1")).json()
    rows = {x["order_id"]: x for x in d["reconciliation"]["clearing_explained"]}
    assert o["id"] in rows and rows[o["id"]]["reason"] == "owed_to_customer_refund_case_open"
    paid = _run(c, lambda: db.orders.find_one({"id": o["id"]}, {"_id": 0, "total_paise": 1}))["total_paise"]
    assert rows[o["id"]]["balance_paise"] == paid > 0                           # the whole payment is held for the customer
    assert d["reconciliation"]["ok"] is True
    x = c.get("/api/admin/finance/dashboard/export?format=xlsx", headers=_hdr("fin1"))
    assert x.status_code == 200
    # an amount in clearing that no open refund case explains is reported, never hidden
    _run(c, lambda: J.post("test:ghost-collection", "customer_collection", [J.dr("cash:gateway", 500), J.cr("clearing:orders", 500, "ghost-order")],
                           {"type": "test"}))
    rec = _run(c, J.reconcile)
    assert rec["ok"] is False and any(i["check"] == "clearing_unexplained" and i["order_id"] == "ghost-order" for i in rec["issues"])


def test_vendor_ledger_commission_rows_show_the_order_number_and_can_be_filtered(c):
    """Phase 5 demo finding: platform-commission rows showed an internal id fragment instead of the order number."""
    import ledger as L
    o = _order(c, "cust", qty=1)
    _pay(c, o)
    vid = _run(c, lambda: db.vendors.find_one({"user_id": S["vowner"]["id"]}, {"_id": 0, "id": 1}))["id"]
    _run(c, lambda: L.post_entry(vid, "COMMISSION", -1050, f"test-commission:{o['id']}", order_id=o["id"]))   # no order number stored
    _run(c, J.sync)                                                              # keep the journal in step for the later tests
    r = c.get("/api/vendor/finance/ledger?type=COMMISSION&page_size=100", headers=_hdr("vowner"))
    assert r.status_code == 200, r.text
    rows = [x for x in r.json()["items"] if x.get("order_id")]
    assert rows and all(x["type"] == "COMMISSION" for x in rows)
    nums = {o["id"]: o["order_number"] for o in _run(c, lambda: db.orders.find({}, {"_id": 0, "id": 1, "order_number": 1}).to_list(500))}
    assert all((x.get("meta") or {}).get("order_number") == nums[x["order_id"]] for x in rows)
    assert c.get("/api/vendor/finance/ledger?type=COMMISSION", headers=_hdr("vother")).json()["items"] == []   # own vendor only
