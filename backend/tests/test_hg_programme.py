"""Owner decisions of 2026-12-15 - the HomeGenie programme (hg_programme.py, commission.py, activation_routes.py).

  * Approval: application -> admin suitability assessment (mandatory note) -> approved. No purchase needed.
  * Qualifying purchase: the approved HG's FIRST personal purchase of at least Rs 2,500 product value EXCLUDING GST (approved selling
    price, before the benefit). Through another HG's link it is a customer purchase and does not qualify.
  * 30 % benefit on the selling price EXCLUDING GST, on that first qualifying purchase ONLY; provisional until the return window
    closes; a refund inside the window reverses it and pauses withdrawals; a paid replacement qualifying purchase clears the pause
    with no second benefit. Never 30 % and 10 % on one order. Any refund reverses the whole 10 %.
  * Duplicate payment events never create a second benefit; two qualifying orders paid together produce one benefit.

Each rule is tested on its own (pure functions) and end to end (orders, payments, refunds, withdrawals) on a THROWAWAY database on
the isolated test MongoDB. Run in its own process: `pytest tests/test_hg_programme.py -n 0`.
"""
import asyncio
import os

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME_HGP", "homegenies_hg_programme_test"), "JWT_SECRET": "hgp-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import shop_routes  # noqa: E402
import hg_programme as hp  # noqa: E402
from commission import distribute_sale_commissions  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

ADDR = {"full_name": "Asha Rao", "mobile": "9000066666", "line1": "3 Lane", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
PRICE = 1050.0                 # Rs 1,050 including 5 % GST = Rs 1,000 excluding GST
PRICE_EDGE = 2600.0            # Rs 2,600 including GST = Rs 2,476.19 excluding GST: BELOW the threshold although above Rs 2,500 with GST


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
            people = [("adm", "admin", "green", None), ("applicant", "distributor", "red", None)]
            people += [(f"new{i}", "distributor", "green", None) for i in range(1, 12)]          # approved, not yet qualified
            people += [("L1", "distributor", "green", qualified), ("L2", "distributor", "green", qualified)]
            people += [(f"cust{i}", "customer", "customer", None) for i in range(1, 8)]
            for key, role, status, q in people:
                u = {"id": new_id(), "distributor_id": "HGP" + key.upper(), "full_name": f"{key} Person", "mobile": f"9200099{len(S):03d}",
                     "email": f"{key}@example.test", "password_hash": hash_password("Pass-1234x"), "role": role, "status": status,
                     "account_status": "active", "created_at": now_iso(), "updated_at": now_iso(), **({"hg_qualification": q} if q else {})}
                await db.users.insert_one(dict(u))
                S[key] = u
            v = {"id": new_id(), "user_id": S["adm"]["id"], "business_name": "Test Traders", "status": "approved", "created_at": now_iso()}
            await db.vendors.insert_one(dict(v))
            for key, price in (("p", PRICE), ("edge", PRICE_EDGE)):
                pid = "hgp-" + key + "-" + new_id()[:6]
                await db.products.insert_one({"id": pid, "sku": pid.upper(), "name": f"Product {key}", "images": [], "mrp": price + 100,
                                              "selling_price": price, "gst_percent": 5, "stock": 100000, "category": "Sarees", "options": [],
                                              "is_active": True, "approval_status": "approved", "vendor_id": v["id"],
                                              "vendor_name": "Test Traders", "created_at": now_iso()})
                S[key] = pid
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


# ------------------------------------------------------------------------------------------------------------- helpers
def _order(c, who, qty=3, pid=None, token=None):
    body = {"items": [{"product_id": pid or S["p"], "quantity": qty}], "address": ADDR, "payment_method": "online"}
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
    return _get(c, o["id"])


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _user(c, key):
    return _run(c, lambda: db.users.find_one({"id": S[key]["id"]}, {"_id": 0}))


def _comms(c, oid):
    return _run(c, lambda: db.commissions.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _tok(c, hg, visitor):
    r = c.post("/api/homegenie/links", json={"product_id": S["p"]}, headers=_hdr(hg))
    assert r.status_code == 200, r.text
    r = c.post(f"/api/marketing/visit/{r.json()['link']['code']}", json={"visitor": "v-" + new_id()[:10]}, headers=_hdr(visitor))
    assert r.status_code == 200, r.text
    return r.json()["referral"]["token"]


def _refund(c, oid, amount=None, ref=None):
    return _run(c, lambda: shop_routes.reverse_order_financials(oid, refund_amount=amount, reference=ref or ("RF-" + new_id()[:6])))


# ================================================================ pure rules (each one on its own)
def test_the_threshold_is_rs_2500_of_product_value_excluding_gst():
    assert hp.QUALIFYING_MIN_PAISE == 250_000
    assert hp.meets_threshold(250_000) and not hp.meets_threshold(249_999)
    # Rs 2,600 with GST is Rs 2,476.19 without it: the GST-inclusive figure never counts
    assert hp.qualifying_value_paise({"subtotal_paise": 247_619, "total_paise": 260_000}) == 247_619
    assert not hp.meets_threshold(hp.qualifying_value_paise({"subtotal_paise": 247_619, "total_paise": 260_000}))


def test_the_benefit_base_is_the_selling_price_excluding_gst():
    # the owner's example: Rs 2,000 excluding GST + Rs 100 GST -> the 30 % is Rs 600, never 30 % of Rs 2,100
    from money import mul_pct
    order = {"subtotal_paise": 200_000, "gst_paise": 10_000, "total_paise": 210_000}
    assert hp.benefit_base_paise(order) == 200_000 and mul_pct(hp.benefit_base_paise(order), 30.0) == 60_000


def test_who_can_make_a_qualifying_purchase_is_decided_by_explicit_rules():
    approved = {"role": "distributor", "status": "green"}
    assert hp.personal_qualifying_at_order(approved, 250_000, None)
    assert not hp.personal_qualifying_at_order(approved, 249_999, None)                                  # below the threshold
    assert not hp.personal_qualifying_at_order({**approved, "status": "red"}, 300_000, None)             # not approved yet
    assert not hp.personal_qualifying_at_order(approved, 300_000, {"basis": "candidate"})                # through another HG's link
    assert hp.personal_qualifying_at_order(approved, 300_000, {"basis": "winner"})                       # own purchase, older lock
    assert not hp.personal_qualifying_at_order({**approved, "hg_qualification": {"status": "provisional"}}, 300_000, None)
    assert hp.personal_qualifying_at_order({**approved, "hg_qualification": {"status": "returned"}}, 300_000, None)   # replacement
    assert not hp.personal_qualifying_at_order({**approved, "activation": {"order_id": "o"}}, 300_000, None)          # earlier rule
    assert not hp.personal_qualifying_at_order({"role": "customer", "status": "customer"}, 300_000, None)


# ================================================================ approval
def test_approval_needs_an_assessment_and_no_purchase_and_sharing_waits_for_the_qualifying_purchase(c):
    r = c.post(f"/api/admin/activations/{S['applicant']['id']}/approve", json={}, headers=_hdr("adm"))
    assert r.status_code == 422                                                       # the assessment is mandatory
    r = c.post(f"/api/admin/activations/{S['applicant']['id']}/approve", json={"assessment_note": "short"}, headers=_hdr("adm"))
    assert r.status_code == 422
    listed = c.get("/api/admin/activations", headers=_hdr("adm")).json()["items"]
    assert S["applicant"]["id"] in [x["user"]["id"] for x in listed]                   # waiting applications, no purchase needed
    r = c.post(f"/api/admin/activations/{S['applicant']['id']}/approve",
               json={"assessment_note": "Identity checked, suitable for the programme."}, headers=_hdr("adm"))
    assert r.status_code == 200 and r.json()["status"] == "green", r.text
    u = _user(c, "applicant")
    assert u["hg_approval"]["assessment_note"].startswith("Identity") and u["hg_approval"]["approved_by"] == S["adm"]["id"]
    mine = c.get("/api/auth/me", headers=_hdr("applicant")).json()
    assert mine["status"] == "green" and set(mine["hg_approval"]) == {"approved_at", "rule"}     # the assessment stays internal
    me = c.get("/api/me/homegenie-activation", headers=_hdr("applicant")).json()
    assert me["state"] == "approved_awaiting_qualifying_purchase" and me["can_share"] is False
    r = c.post("/api/homegenie/links", json={"product_id": S["p"]}, headers=_hdr("applicant"))
    assert r.status_code == 403                                                       # no sharing before the qualifying purchase
    assert c.get("/api/homegenie/catalogue", headers=_hdr("applicant")).json()["can_share"] is False


# ================================================================ the first qualifying purchase and the 30 %
def test_the_first_qualifying_purchase_earns_30_percent_of_the_value_excluding_gst_and_unlocks_sharing(c):
    o = _order(c, "new1", qty=3)                       # Rs 3,150 with GST = Rs 3,000 excluding GST
    assert o["commission_model"] == "v3" and o["hg_personal_qualifying"] is True and o["subtotal_paise"] == 300_000
    _pay(c, o)
    rows = _comms(c, o["id"])
    assert [(r["type"], r["user_id"], r["percent"], r["amount_paise"], r["status"]) for r in rows] == \
        [("HG_PURCHASE_BENEFIT", S["new1"]["id"], 30.0, 90_000, "PENDING")]           # 30 % of Rs 3,000 = Rs 900 (not of Rs 3,150)
    q = _user(c, "new1")["hg_qualification"]
    assert q["order_id"] == o["id"] and q["kind"] == "first" and q["benefit"] is True and q["status"] == "provisional"
    me = c.get("/api/me/homegenie-activation", headers=_hdr("new1")).json()
    assert me["state"] == "qualified" and me["can_share"] is True
    # the card shows the qualifying value excluding GST, so the status view must carry it (browser check found Rs 0)
    assert me["qualification"]["value_paise"] == 300_000 and me["qualification"]["order_number"] == o["order_number"]
    assert c.post("/api/homegenie/links", json={"product_id": S["p"]}, headers=_hdr("new1")).status_code == 200


def test_a_purchase_below_rs_2500_excluding_gst_does_not_qualify_even_when_it_is_above_with_gst(c):
    o = _order(c, "new2", qty=1, pid=S["edge"])        # Rs 2,600 with GST, Rs 2,476.19 without
    assert o["hg_personal_qualifying"] is False
    _pay(c, o)
    assert _comms(c, o["id"]) == [] and "hg_qualification" not in _user(c, "new2")
    o = _order(c, "new2", qty=2)                       # Rs 2,000 excluding GST
    assert o["hg_personal_qualifying"] is False


def test_later_own_purchases_never_earn_the_30_percent_again(c):
    o1 = _pay(c, _order(c, "new3", qty=3))
    assert len(_comms(c, o1["id"])) == 1
    o2 = _order(c, "new3", qty=5)
    assert o2["hg_personal_qualifying"] is False
    _pay(c, o2)
    assert _comms(c, o2["id"]) == []


def test_duplicate_payment_events_and_concurrent_runs_create_one_benefit(c):
    o = _pay(c, _order(c, "new4", qty=3))
    _pay(c, o)                                          # the same payment confirmed again
    buyer = _user(c, "new4")

    async def many():
        return await asyncio.gather(*[distribute_sale_commissions(o, buyer) for _ in range(6)])
    _run(c, many)
    rows = _comms(c, o["id"])
    assert [r["type"] for r in rows] == ["HG_PURCHASE_BENEFIT"]
    assert _run(c, lambda: db.wallet_transactions.count_documents({"op_key": f"dist:{o['id']}:HG_PURCHASE_BENEFIT"})) == 1


def test_two_qualifying_orders_paid_together_earn_one_benefit(c):
    a, b = _order(c, "new5", qty=3), _order(c, "new5", qty=4)
    assert a["hg_personal_qualifying"] and b["hg_personal_qualifying"]            # both COULD qualify when placed

    oa, ob = _get(c, a["id"]), _get(c, b["id"])

    async def both():
        return await asyncio.gather(hp.claim_qualification(oa), hp.claim_qualification(ob))
    first, second = _run(c, both)
    assert sorted([bool(first), bool(second)]) == [False, True]                    # exactly one claim wins
    _pay(c, a), _pay(c, b)
    benefits = _run(c, lambda: db.commissions.count_documents({"user_id": S["new5"]["id"], "type": "HG_PURCHASE_BENEFIT"}))
    assert benefits == 1


def test_an_hg_buying_through_another_hgs_link_is_a_customer_only_that_hg_earns_10_percent_and_it_does_not_qualify(c):
    tok = _tok(c, "L1", "new6")
    o = _order(c, "new6", qty=3, token=tok)
    assert o["hg_personal_qualifying"] is False and o["seller_user_id"] == S["L1"]["id"]
    _pay(c, o)
    assert [(r["type"], r["user_id"], r["amount_paise"]) for r in _comms(c, o["id"])] == [("HG_LINK_COMMISSION", S["L1"]["id"], 30_000)]
    assert "hg_qualification" not in _user(c, "new6")                             # still needs a personal qualifying purchase


def test_the_hgs_own_qualifying_purchase_never_also_pays_a_locked_winner(c):
    # new7 bought through L2's link earlier (L2 is new7's locked winner); new7's own qualifying purchase pays only the 30 %
    _pay(c, _order(c, "new7", qty=1, token=_tok(c, "L2", "new7")))
    assert _run(c, lambda: db.referral_winners.find_one({"_id": S["new7"]["id"]}))["hg_user_id"] == S["L2"]["id"]
    o = _order(c, "new7", qty=3)
    assert o["hg_personal_qualifying"] is True
    _pay(c, o)
    assert [(r["type"], r["user_id"]) for r in _comms(c, o["id"])] == [("HG_PURCHASE_BENEFIT", S["new7"]["id"])]


# ================================================================ returns, suspension, replacement
def test_a_refund_inside_the_window_reverses_the_whole_benefit_and_pauses_withdrawals_until_a_replacement_purchase(c):
    o = _pay(c, _order(c, "new8", qty=3))
    _refund(c, o["id"], amount=500.0)                  # even a PARTIAL refund of the qualifying purchase
    b = _comms(c, o["id"])[0]
    assert b["status"] == "REVERSED" and b["reversed_paise"] == b["amount_paise"] == 90_000      # not credited at all
    u = _user(c, "new8")
    assert u["hg_qualification"]["status"] == "returned" and hp.purchase_suspended(u)
    r = c.post("/api/withdrawals", json={"amount": 1}, headers=_hdr("new8"))
    assert r.status_code == 403 and "paused" in r.json()["detail"]
    # links keep working and customer sales are still recorded while suspended
    o_c = _pay(c, _order(c, "cust1", qty=1, token=_tok(c, "new8", "cust1")))
    assert [(x["type"], x["user_id"], x["status"]) for x in _comms(c, o_c["id"])] == [("HG_LINK_COMMISSION", S["new8"]["id"], "PENDING")]
    assert c.get("/api/me/homegenie-activation", headers=_hdr("new8")).json()["state"] == "purchase_suspended"
    # a replacement qualifying purchase clears the pause once paid, with NO second 30 %
    o2 = _order(c, "new8", qty=3)
    assert o2["hg_personal_qualifying"] is True
    _pay(c, o2)
    assert _comms(c, o2["id"]) == []
    u = _user(c, "new8")
    assert not hp.purchase_suspended(u) and u["hg_qualification"]["kind"] == "replacement" and u["hg_qualification"]["benefit"] is False
    r = c.post("/api/withdrawals", json={"amount": 1}, headers=_hdr("new8"))
    assert r.status_code != 403                                                    # no longer paused (KYC etc. still apply)
    hist = _run(c, lambda: db.hg_suspension_history.find({"user_id": S["new8"]["id"]}, {"_id": 0}).sort("at", 1).to_list(None))
    assert [h["event"] for h in hist] == ["qualified", "suspended", "suspension_cleared"]      # append-only history


def test_a_refund_after_the_return_window_closed_does_not_suspend(c):
    o = _pay(c, _order(c, "new9", qty=3))
    old = "2026-01-01T00:00:00+00:00"                   # delivered long ago, by the vendor's own fulfilment record
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "delivered", "delivered_at": old,
                                                                   "fulfilments.$[].status": "delivered",
                                                                   "fulfilments.$[].events": [{"status": "delivered", "at": old}]}}))
    _refund(c, o["id"], amount=100.0)
    u = _user(c, "new9")
    assert u["hg_qualification"]["status"] == "provisional" and not hp.purchase_suspended(u)


def test_any_refund_reverses_the_whole_10_percent(c):
    o = _pay(c, _order(c, "cust2", qty=4, token=_tok(c, "L1", "cust2")))
    link = _comms(c, o["id"])[0]
    assert link["type"] == "HG_LINK_COMMISSION" and link["amount_paise"] == 40_000
    _refund(c, o["id"], amount=100.0)                   # Rs 100 of a Rs 4,200 order
    link = _comms(c, o["id"])[0]
    assert link["status"] == "REVERSED" and link["reversed_paise"] == 40_000


def test_an_unqualified_approved_hgs_link_cannot_exist_and_earns_nothing(c):
    assert c.post("/api/homegenie/links", json={"product_id": S["p"]}, headers=_hdr("new10")).status_code == 403
    o = _pay(c, _order(c, "cust3", qty=1))
    assert _comms(c, o["id"]) == []


def test_the_release_job_confirms_a_qualifying_purchase_only_after_its_return_window_and_a_later_refund_does_not_suspend(c):
    o = _pay(c, _order(c, "new11", qty=3))
    _run(c, hp.confirm_due_qualifications)
    assert _user(c, "new11")["hg_qualification"]["status"] == "provisional"                              # not delivered yet
    old = "2026-01-01T00:00:00+00:00"
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "delivered", "delivered_at": old,
                                                                   "fulfilments.$[].status": "delivered",
                                                                   "fulfilments.$[].events": [{"status": "delivered", "at": old}]}}))
    assert _run(c, hp.confirm_due_qualifications)["confirmed"] >= 1
    q = _user(c, "new11")["hg_qualification"]
    assert q["status"] == "confirmed" and q["confirmed_at"]
    assert _run(c, hp.confirm_due_qualifications)["confirmed"] == 0                                      # idempotent
    _refund(c, o["id"], amount=100.0)
    u = _user(c, "new11")
    assert u["hg_qualification"]["status"] == "confirmed" and not hp.purchase_suspended(u)
    hist = _run(c, lambda: db.hg_suspension_history.find({"user_id": S["new11"]["id"]}, {"_id": 0}).to_list(None))
    assert [h["event"] for h in hist] == ["qualified", "qualification_confirmed"]
