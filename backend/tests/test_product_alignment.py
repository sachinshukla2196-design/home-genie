"""Product-alignment work order (2026-12-10): team commission retired; HomeGenie activation explained to the member.

  * Team commission (5%, one more level up) is RETIRED: no new team commission is decided for any order, its setting can only be
    0, and no screen data shows a live team rate. Records credited before the retirement stay as history: refunds still reverse
    them, but the cron and "release now" never release them (they wait for the owner's decision, OD-ALIGN-03).
  * A member can see the owner-approved activation rule (ONE order of Rs 2,500+ before GST, paid / COD collected, not cancelled or
    refunded, then admin review) and where they stand, and can check a cart against it. Read-only: nothing here activates anyone.

Integration: THROWAWAY MongoDB (dropped at the end). Run in its own process: `pytest tests/test_product_alignment.py -n 0`.
"""
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": "homegenies_product_alignment_test", "JWT_SECRET": "alignment-test-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("WEBHOOK_CRON_SECRET", None)
os.environ.pop("ADMIN_EMAIL", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import shop_routes  # noqa: E402
from commission import (TXN_TEAM, distribute_sale_commissions, release_commission_now, release_due_points)  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

S = {}
OLD = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()


def _hdr(key):
    return {"Authorization": f"Bearer {create_token(S[key])}"}


def _person(key, role="distributor", status="green", sponsor=None):
    uid = new_id()
    S[key] = uid
    return {"id": uid, "distributor_id": f"HG{70000 + len(S):06d}", "full_name": f"{key} person", "mobile": f"91700{len(S):05d}",
            "email": f"{key}-{uid[:6]}@example.com", "password_hash": hash_password("x" * 12), "role": role, "status": status,
            "account_status": "active", "sponsor_user_id": sponsor, "created_at": now_iso(), "updated_at": now_iso()}


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app, raise_server_exceptions=False) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            from db_indexes import apply
            await apply()
            team = _person("team")
            referrer = _person("referrer", sponsor=team["id"])
            seller = _person("seller", sponsor=referrer["id"])
            people = [team, referrer, seller, _person("buyer"), _person("super", role="super_admin"),
                      _person("finance", role="accounts_admin"), _person("red", status="red"), _person("red2", status="red"),
                      _person("cust", role="customer", status="customer")]
            await db.users.insert_many([dict(u) for u in people])
            for key, price, gst, variants in (("p1050", 1050.0, 5, None), ("p118", 118.0, 18, None),
                                              ("pvar", 500.0, 5, [{"sku": "PV-L", "price": 840.0, "attributes": {"Size": "L"}}])):
                pid = "pa-" + key + "-" + new_id()[:6]
                await db.products.insert_one({"id": pid, "sku": pid.upper(), "name": key, "images": [], "mrp": price, "selling_price": price,
                                              "gst_percent": gst, "stock": 100, "category": "Sarees", "is_active": True,
                                              "approval_status": "approved", "created_at": now_iso(), **({"variants": variants} if variants else {})})
                S[key] = pid
        client.portal.call(seed)
        yield client
        client.portal.call(lambda: server.client.drop_database(os.environ["DB_NAME"]))


def _run(c, fn):
    return c.portal.call(fn)


def _order(c, buyer="buyer", seller="seller", sub_paise=100000, **over):
    oid = new_id()
    total = sub_paise + sub_paise // 20
    o = {"id": oid, "order_number": "PA-" + oid[:6].upper(), "user_id": S[buyer], "seller_user_id": S[seller] if seller else None,
         "payment_method": "online", "payment_status": "paid", "status": "delivered", "delivered_at": OLD,
         "subtotal": sub_paise / 100, "subtotal_paise": sub_paise, "total": total / 100, "total_paise": total, "fulfilments": [],
         "items": [], "refunded_paise": 0, "refunded_amount": 0.0, "paid_at": now_iso(), "created_at": now_iso(), **over}
    _run(c, lambda: db.orders.insert_one(dict(o)))
    return o


def _comms(c, oid):
    return _run(c, lambda: db.commissions.find({"order_id": oid}, {"_id": 0}).to_list(10))


# ================================================================ team commission retired
def test_a_new_sale_creates_no_team_commission_whatever_the_stored_rate(c):
    _run(c, lambda: db.business_settings.update_one({"id": "business_settings"}, {"$set": {"commission_team_pct": 5.0}}))  # legacy value
    try:
        o = _order(c)
        b = _run(c, lambda: db.users.find_one({"id": S["buyer"]}, {"_id": 0}))
        assert _run(c, lambda: distribute_sale_commissions(o, b))["credited"] == 2
        assert sorted((x["type"], x["user_id"], x["amount_paise"]) for x in _comms(c, o["id"])) == sorted(
            [("COMMISSION_DIRECT", S["seller"], 30000), ("COMMISSION_REFERRAL", S["referrer"], 10000)])
        plan = _run(c, lambda: db.commission_plans.find_one({"_id": o["id"]}))
        assert all(i["type"] != TXN_TEAM for i in plan["items"]) and plan["funding"]["commission_paise"] == 40000
        assert _run(c, lambda: db.commissions.count_documents({"user_id": S["team"]})) == 0
    finally:
        _run(c, lambda: db.business_settings.update_one({"id": "business_settings"}, {"$set": {"commission_team_pct": 0.0}}))


def test_the_team_rate_can_only_be_zero_and_is_not_published(c):
    for v in (5.0, 0.5, 20.0):
        r = c.put("/api/admin/settings", headers=_hdr("super"), json={"commission_team_pct": v})
        assert r.status_code == 422 and "retired" in r.json()["detail"], v
    assert c.put("/api/admin/settings", headers=_hdr("finance"), json={"commission_team_pct": 0}).status_code == 200
    assert c.put("/api/admin/settings", headers=_hdr("super"), json={"commission_team_pct": 0.0, "company_phone": "9100000000"}).status_code == 200
    pub = c.get("/api/settings/public").json()
    assert "commission_team_pct" not in pub and pub["team_commission"] == "retired"
    dash = c.get("/api/dashboard", headers=_hdr("referrer")).json()
    assert "team_pct" not in dash["plan"] and dash["plan"]["team_commission"] == "retired"
    assert "team_commission" not in dash["stats"] and {"referral_commission", "legacy_team_commission"} <= set(dash["stats"])


def _legacy_order(c):
    """An order whose plan was frozen BEFORE the retirement (it names the team member) and is distributed afterwards."""
    o = _order(c)
    base = 100000
    items = [{"type": t, "label": lbl, "user_id": S[who], "distributor_id": None, "percent": pct, "amount_paise": base * pct // 100,
              "seller_user_id": S["seller"], "seller_distributor_id": None}
             for t, lbl, who, pct in (("COMMISSION_DIRECT", "Direct sales commission", "seller", 30),
                                      ("COMMISSION_REFERRAL", "Referral commission", "referrer", 10),
                                      (TXN_TEAM, "Team sales commission", "team", 5))]
    _run(c, lambda: db.commission_plans.insert_one({"_id": o["id"], "order_id": o["id"], "order_number": o["order_number"], "items": items,
                                                    "funding": {}, "eligibility_rule": "distributor_green_v1", "base_paise": base,
                                                    "base": base / 100, "currency_symbol": "Rs ", "window": 7, "created_at": OLD,
                                                    "completed_at": None}))
    b = _run(c, lambda: db.users.find_one({"id": S["buyer"]}, {"_id": 0}))
    assert _run(c, lambda: distribute_sale_commissions(o, b))["credited"] == 3       # a decision frozen earlier is honoured as history
    _run(c, lambda: db.commissions.update_many({"order_id": o["id"]}, {"$set": {"created_at": OLD}}))
    return o


def test_legacy_team_commission_is_kept_but_never_released(c):
    o = _legacy_order(c)
    team = next(x for x in _comms(c, o["id"]) if x["type"] == TXN_TEAM)
    assert team["amount_paise"] == 5000 and team["status"] == "PENDING"
    res = _run(c, release_due_points)
    assert res["legacy_team_held"] >= 1
    by_type = {x["type"]: x for x in _comms(c, o["id"])}
    assert by_type["COMMISSION_DIRECT"]["status"] == "RELEASED" and by_type["COMMISSION_REFERRAL"]["status"] == "RELEASED"
    assert by_type[TXN_TEAM]["status"] == "PENDING" and by_type[TXN_TEAM]["released_at"] is None
    now = _run(c, lambda: release_commission_now(team["id"]))
    assert now["ok"] is False and now["code"] == 409 and "retired" in now["detail"]
    r = c.put(f"/api/admin/commissions/{team['id']}/status", headers=_hdr("super"), json={"action": "release", "reason": "Manual release attempt test"})
    assert r.status_code == 409 and "retired" in r.json()["detail"]   # the admin "release now" refuses it too
    assert _run(c, lambda: db.commissions.find_one({"id": team["id"]}))["status"] == "PENDING"
    w = _run(c, lambda: db.wallets.find_one({"user_id": S["team"]}))
    assert w["available_balance_paise"] == 0 and w["pending_balance_paise"] >= 5000
    assert _run(c, lambda: db.wallet_transactions.count_documents({"op_key": f"release:{team['id']}"})) == 0


def test_a_refund_still_reverses_a_legacy_team_commission(c):
    o = _legacy_order(c)
    before = _run(c, lambda: db.wallets.find_one({"user_id": S["team"]}))["pending_balance_paise"]
    _run(c, lambda: shop_routes.reverse_order_financials(o["id"], {"id": S["super"]}, None, reference="PA-RF", reason="test"))
    team = next(x for x in _comms(c, o["id"]) if x["type"] == TXN_TEAM)
    assert team["status"] == "REVERSED" and team["reversed_paise"] == 5000
    assert _run(c, lambda: db.wallets.find_one({"user_id": S["team"]}))["pending_balance_paise"] == before - 5000


# ================================================================ activation, explained to the member (read-only)
def _act(c, who):
    r = c.get("/api/me/homegenie-activation", headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def test_the_rule_is_shown_before_any_purchase_and_account_creation_alone_is_not_enough(c):
    d = _act(c, "red")
    assert d["applies"] is True and d["state"] == "no_qualifying_order" and d["orders"] == []
    assert d["min_subtotal_paise"] == 250000
    assert "Rs 2,500 before GST" in d["rule"] and "not added together" in d["rule"] and "on its own does not" in d["rule"]
    assert _act(c, "cust")["state"] == "not_applicable" and _act(c, "super")["applies"] is False
    green = _act(c, "seller")
    assert green["state"] == "active" and "orders" not in green


def test_only_a_valid_single_order_counts_and_only_the_members_own_orders_are_shown(c):
    _order(c, buyer="red", seller=None, sub_paise=249999)                                        # 1 paisa short: not listed
    _order(c, buyer="red", seller=None, sub_paise=150000)
    _order(c, buyer="red", seller=None, sub_paise=150000)                                        # 3,000 in total, never added up
    assert _act(c, "red")["state"] == "no_qualifying_order"
    _order(c, buyer="red", seller=None, sub_paise=300000, status="cancelled")
    _order(c, buyer="red", seller=None, sub_paise=300000, payment_status="refunded", refunded_paise=315000)
    _order(c, buyer="red2", seller=None, sub_paise=500000)                                       # someone else's qualifying order
    d = _act(c, "red")
    assert d["state"] == "no_qualifying_order"
    assert sorted(o["reason"] for o in d["orders"]) == ["order_cancelled_or_unfulfillable", "order_refunded"]
    assert all(set(o) == {"order_number", "subtotal_paise", "qualifies", "waiting", "reason", "explanation"} for o in d["orders"])
    _order(c, buyer="red", seller=None, sub_paise=250000, payment_status="pending", status="pending")
    d = _act(c, "red")
    assert d["state"] == "order_in_progress" and any(o["reason"] == "payment_not_confirmed" and o["waiting"] for o in d["orders"])
    _order(c, buyer="red", seller=None, sub_paise=250000)                                        # exactly 2,500 before GST, paid
    d = _act(c, "red")
    assert d["state"] == "awaiting_review" and sum(o["qualifies"] for o in d["orders"]) == 1
    assert _run(c, lambda: db.users.find_one({"id": S["red"]}))["status"] == "red"                # showing it activates nothing
    assert c.post("/api/me/homegenie-activation", headers=_hdr("red"), json={"status": "green"}).status_code == 405
    assert _act(c, "red2")["state"] == "awaiting_review" and len(_act(c, "red2")["orders"]) == 1


def test_the_cart_check_uses_the_orders_own_gst_arithmetic(c):
    chk = lambda who, items: c.post("/api/me/homegenie-activation/check", headers=_hdr(who), json={"items": items})  # noqa: E731
    r = chk("red", [{"product_id": S["p1050"], "quantity": 2}])
    d = r.json()
    assert r.status_code == 200 and d["applies"] is True
    assert d["subtotal_before_gst_paise"] == 200000 and d["meets_minimum"] is False and d["short_by_paise"] == 50000
    d = chk("red", [{"product_id": S["p1050"], "quantity": 2}, {"product_id": S["p118"], "quantity": 5},
                    {"product_id": S["pvar"], "quantity": 1, "variant_sku": "pv-l"}, {"product_id": "nope", "quantity": 1}]).json()
    expected = 200000 + shop_routes._taxable_part(59000, 18.0) + shop_routes._taxable_part(84000, 5.0)
    assert d["subtotal_before_gst_paise"] == expected and d["meets_minimum"] is True and d["short_by_paise"] == 0
    assert d["unpriced_items"] == 1
    assert chk("seller", [{"product_id": S["p1050"], "quantity": 3}]).json()["applies"] is False       # already active
    assert chk("red", [{"product_id": S["p1050"], "quantity": 0}]).status_code == 422
    assert chk("red", []).status_code == 422
    assert c.post("/api/me/homegenie-activation/check", json={"items": [{"product_id": S["p1050"], "quantity": 1}]}).status_code == 401
    assert _run(c, lambda: db.orders.count_documents({"user_id": S["red"], "subtotal_paise": expected})) == 0   # nothing recorded
