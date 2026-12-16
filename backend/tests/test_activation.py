"""HomeGenie approval (RED -> GREEN) and commission recipient integrity - owner decisions 2026-12-15.

Approval = application + the admin's suitability assessment (a mandatory note). No purchase is needed to be approved; the first
personal qualifying purchase afterwards (tests/test_hg_programme.py) unlocks sharing and the 30 %. The retired DIRECT / REFERRAL /
TEAM payouts are never created: a sponsor earns nothing, and only a qualified HG's link earns 10 %.
Integration: needs a THROWAWAY MongoDB. Run in its own process: `pytest tests/test_activation.py -n 0`.
"""
import asyncio
import os

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": "homegenies_activation_test", "JWT_SECRET": "activation-test-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("WEBHOOK_CRON_SECRET", None)
os.environ.pop("ADMIN_EMAIL", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import activation_routes  # noqa: E402
from commission import distribute_sale_commissions  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

PW = "Activation-Pass-1234"
S = {}
NOTE = "Identity and suitability reviewed; approved."
COD_EVIDENCE = {"type": "courier_confirmation", "reference": "AWB-ACT-1", "recorded_by": "x", "verified_by_system": False}
QUALIFIED = {"order_id": "earlier", "status": "confirmed", "kind": "first", "benefit": True}


def _hdr(uid):
    return {"Authorization": f"Bearer {create_token(uid)}"}


def _person(key, role="distributor", status="green", sponsor=None, **extra):
    uid = new_id()
    S[key] = uid
    return {"id": uid, "distributor_id": "A" + uid[:7].upper(), "full_name": key, "mobile": "9" + f"{abs(hash(uid)) % 10**9:09d}",
            "email": f"{key}-{uid[:6]}@example.com", "password_hash": hash_password(PW), "role": role, "status": status,
            "account_status": "active", "sponsor_user_id": sponsor, "created_at": now_iso(), "updated_at": now_iso(), **extra}


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            from db_indexes import apply
            await apply()
            team = _person("team", hg_qualification=QUALIFIED)
            referrer = _person("referrer", sponsor=team["id"], hg_qualification=QUALIFIED)
            seller = _person("seller", sponsor=referrer["id"], hg_qualification=QUALIFIED)
            people = [team, referrer, seller, _person("buyer", role="customer", status="customer"), _person("admin", role="admin"),
                      _person("super", role="super_admin"), _person("finance", role="accounts_admin"),
                      _person("support", role="support_admin"), _person("vendor", role="vendor"), _person("other", role="distributor")]
            await db.users.insert_many([dict(u) for u in people])
        client.portal.call(seed)
        yield client
        client.portal.call(lambda: server.client.drop_database(os.environ["DB_NAME"]))


def _red(c, key, **extra):
    p = _person(key, status="red", **extra)
    c.portal.call(lambda: db.users.insert_one(dict(p)))
    return p["id"]


def _order(c, user_id, subtotal=2500.0, method="online", pstatus="paid", seller=None, **extra):
    oid = new_id()
    sub_p = round(subtotal * 100)
    total_p = sub_p + round(sub_p * 0.05) + (4900 if method == "cod" else 0)
    o = {"id": oid, "order_number": "AC-" + oid[:6].upper(), "user_id": user_id, "seller_user_id": seller,
         "payment_method": method, "payment_status": pstatus, "status": "processing", "subtotal": sub_p / 100, "subtotal_paise": sub_p,
         "total": total_p / 100, "total_paise": total_p, "fulfilments": [], "items": [], "refunded_paise": 0, "refunded_amount": 0.0,
         "paid_at": now_iso(), "created_at": now_iso(), "commission_model": "v3", "hg_personal_qualifying": False,
         **({"marketing": {"basis": "candidate", "link_code": "lnk"}} if seller else {}), **extra}
    if method == "cod" and "cod_collection" not in extra and pstatus == "paid":
        o["cod_collection"] = {**COD_EVIDENCE, "expected_paise": total_p, "collected_paise": total_p}
    c.portal.call(lambda: db.orders.insert_one(dict(o)))
    return oid


def _approve(c, who, uid, note=NOTE):
    return c.post(f"/api/admin/activations/{uid}/approve", headers=_hdr(S[who]), json={"assessment_note": note})


def _user(c, uid):
    return c.portal.call(lambda: db.users.find_one({"id": uid}, {"_id": 0}))


# ================================================================ approval: application + assessment
def test_an_application_is_listed_for_assessment_and_never_approved_automatically(c):
    uid = _red(c, "r-listed")
    items = c.get("/api/admin/activations", headers=_hdr(S["admin"])).json()["items"]
    assert uid in [i["user"]["id"] for i in items]
    _order(c, uid, 5000.0)                                                   # a purchase does not approve anyone
    assert _user(c, uid)["status"] == "red"
    assert all(i["user"]["id"] not in (S["seller"], S["buyer"], S["admin"]) for i in items)    # only applications are listed


def test_approval_needs_a_written_assessment(c):
    uid = _red(c, "r-note")
    for body in ({}, {"assessment_note": ""}, {"assessment_note": "ok"}, {"assessment_note": "x" * 1001}, {"order_id": "o1"}):
        r = c.post(f"/api/admin/activations/{uid}/approve", headers=_hdr(S["admin"]), json=body)
        assert r.status_code == 422, body
    assert _user(c, uid)["status"] == "red" and "hg_approval" not in _user(c, uid)


def test_approval_records_the_assessment_the_approver_history_audit_and_notification(c):
    uid = _red(c, "r-ok")
    r = _approve(c, "admin", uid)
    assert r.status_code == 200 and r.json()["status"] == "green", r.text
    u = _user(c, uid)
    a = u["hg_approval"]
    assert u["status"] == "green" and a["assessment_note"] == NOTE and a["approved_by"] == S["admin"] and a["approved_at"]
    assert a["rule"] == "assessment_v2" and "activation" not in u and "hg_qualification" not in u     # approved, not yet qualified
    assert c.portal.call(lambda: db.activation_history.count_documents({"user_id": uid})) == 1
    assert c.portal.call(lambda: db.audit_logs.count_documents({"action": "homegenie_approved", "entity_id": uid})) == 1
    assert c.portal.call(lambda: db.notifications.count_documents({"user_id": uid})) >= 1
    assert c.portal.call(lambda: db.commissions.count_documents({"user_id": uid})) == 0               # approval pays nothing


def test_duplicate_approval_changes_nothing(c):
    uid = _red(c, "r-dup")
    assert _approve(c, "admin", uid).status_code == 200
    first = _user(c, uid)["hg_approval"]
    again = _approve(c, "super", uid, "A second assessment that must not apply.")
    assert again.status_code == 200 and again.json().get("already") is True
    assert _user(c, uid)["hg_approval"] == first
    assert c.portal.call(lambda: db.activation_history.count_documents({"user_id": uid})) == 1


def test_two_concurrent_approvals_approve_once(c):
    uid = _red(c, "r-race")
    admin = {"id": S["admin"], "role": "admin"}
    sup = {"id": S["super"], "role": "super_admin"}

    async def race():
        return await asyncio.gather(activation_routes.approve_activation(uid, None, admin=admin, body={"assessment_note": NOTE}),
                                    activation_routes.approve_activation(uid, None, admin=sup, body={"assessment_note": NOTE}))
    results = c.portal.call(race)
    assert sorted(bool(r.get("already")) for r in results) == [False, True]
    u = _user(c, uid)
    assert u["status"] == "green" and u["hg_approval"]["approved_by"] in (S["admin"], S["super"])
    assert c.portal.call(lambda: db.activation_history.count_documents({"user_id": uid})) == 1


def test_an_already_green_user_is_not_changed(c):
    before = _user(c, S["seller"])
    r = _approve(c, "admin", S["seller"])
    assert r.json().get("already") is True
    assert _user(c, S["seller"]) == before


def test_only_admin_and_super_admin_can_approve_and_you_cannot_approve_yourself(c):
    uid = _red(c, "r-auth")
    for who in ("finance", "support", "vendor", "other", "buyer"):
        assert _approve(c, who, uid).status_code == 403, who
    assert c.get("/api/admin/activations", headers=_hdr(S["finance"])).status_code == 403
    assert _user(c, uid)["status"] == "red"
    c.portal.call(lambda: db.users.update_one({"id": S["admin"]}, {"$set": {"status": "red"}}))
    try:
        assert _approve(c, "admin", S["admin"]).status_code == 403
    finally:
        c.portal.call(lambda: db.users.update_one({"id": S["admin"]}, {"$set": {"status": "green"}}))


def test_only_homegenie_applications_can_be_approved(c):
    assert _approve(c, "admin", S["buyer"]).status_code == 404               # a customer account
    assert _approve(c, "admin", "no-such-user").status_code == 404
    assert _user(c, S["buyer"])["status"] == "customer"


def test_users_cannot_make_themselves_green_through_profile_updates(c):
    uid = _red(c, "r-self")
    r = c.put("/api/admin/users/" + uid, headers=_hdr(uid), json={"status": "green"})
    assert r.status_code in (401, 403)
    assert _user(c, uid)["status"] == "red"


def test_the_members_own_view_follows_the_programme_states(c):
    uid = _red(c, "r-view")
    v = c.get("/api/me/homegenie-activation", headers=_hdr(uid)).json()
    assert v["applies"] and v["state"] == "awaiting_approval" and v["can_share"] is False and v["min_subtotal_paise"] == 250000
    _approve(c, "admin", uid)
    v = c.get("/api/me/homegenie-activation", headers=_hdr(uid)).json()
    assert v["state"] == "approved_awaiting_qualifying_purchase" and v["can_share"] is False
    assert c.get("/api/me/homegenie-activation", headers=_hdr(S["seller"])).json()["state"] == "qualified"
    assert c.get("/api/me/homegenie-activation", headers=_hdr(S["buyer"])).json()["applies"] is False


# ================================================================ approval never creates or replays commission
def test_an_order_decided_while_the_seller_was_not_qualified_is_not_replayed_after_approval(c):
    uid = _red(c, "r-red-seller")
    buyer_order = _order(c, S["buyer"], seller=uid)
    order = c.portal.call(lambda: db.orders.find_one({"id": buyer_order}, {"_id": 0}))
    buyer = _user(c, S["buyer"])
    assert c.portal.call(lambda: distribute_sale_commissions(order, buyer)).get("credited") == 0      # seller RED at the event
    assert _approve(c, "admin", uid).status_code == 200
    assert c.portal.call(lambda: distribute_sale_commissions(order, buyer)).get("credited") == 0      # later GREEN does not retro-pay
    assert c.portal.call(lambda: db.commissions.count_documents({"order_id": buyer_order})) == 0


def test_an_approved_but_not_yet_qualified_homegenie_earns_no_link_commission(c):
    uid = _red(c, "r-unqualified")
    _approve(c, "admin", uid)
    oid = _order(c, S["buyer"], 1000.0, seller=uid)
    order = c.portal.call(lambda: db.orders.find_one({"id": oid}, {"_id": 0}))
    buyer = _user(c, S["buyer"])
    assert c.portal.call(lambda: distribute_sale_commissions(order, buyer)).get("credited") == 0
    assert c.portal.call(lambda: db.commissions.count_documents({"order_id": oid})) == 0


# ================================================================ no sponsor / team / direct payouts (retired model)
def _paid_order(c, buyer_key, seller_key="seller"):
    oid = _order(c, S[buyer_key], 1000.0, seller=S[seller_key])
    return oid, c.portal.call(lambda: db.orders.find_one({"id": oid}, {"_id": 0})), _user(c, S[buyer_key])


def _rows(c, oid):
    return c.portal.call(lambda: db.commissions.find({"order_id": oid}, {"_id": 0}).to_list(10))


def test_a_customer_purchase_pays_only_the_link_homegenies_10_percent_and_no_sponsor(c):
    oid, order, buyer = _paid_order(c, "buyer")
    assert c.portal.call(lambda: distribute_sale_commissions(order, buyer))["credited"] == 1
    assert [(r["type"], r["user_id"], r["amount_paise"]) for r in _rows(c, oid)] == [("HG_LINK_COMMISSION", S["seller"], 10000)]
    assert not any(r["user_id"] in (S["referrer"], S["team"]) for r in _rows(c, oid))


def test_a_sponsor_buying_through_the_link_is_a_customer_and_gets_nothing_back(c):
    oid, order, buyer = _paid_order(c, "referrer")                           # buyer is the link HG's sponsor
    c.portal.call(lambda: distribute_sale_commissions(order, buyer))
    assert [(r["type"], r["user_id"]) for r in _rows(c, oid)] == [("HG_LINK_COMMISSION", S["seller"])]


def test_a_homegenie_never_earns_10_percent_on_their_own_purchase_even_if_attribution_were_forced(c):
    oid, order, buyer = _paid_order(c, "seller")
    assert c.portal.call(lambda: distribute_sale_commissions(order, buyer))["credited"] == 0
    assert _rows(c, oid) == []


def test_retry_does_not_duplicate_or_redirect(c):
    oid, order, buyer = _paid_order(c, "team")
    c.portal.call(lambda: distribute_sale_commissions(order, buyer))
    again = c.portal.call(lambda: distribute_sale_commissions(order, buyer))
    assert again.get("credited") == 0 and [r["type"] for r in _rows(c, oid)] == ["HG_LINK_COMMISSION"]
    assert c.portal.call(lambda: db.wallet_transactions.count_documents({"op_key": {"$regex": f"^dist:{oid}:"}})) == 1


def test_the_cod_proof_guard_still_applies_to_a_cod_order_with_a_legitimate_buyer(c):
    oid = _order(c, S["buyer"], 1000.0, method="cod", seller=S["seller"],
                 cod_collection={**COD_EVIDENCE, "type": "manual_exception", "expected_paise": 1, "collected_paise": 1})
    order = c.portal.call(lambda: db.orders.find_one({"id": oid}, {"_id": 0}))
    buyer = _user(c, S["buyer"])
    assert c.portal.call(lambda: distribute_sale_commissions(order, buyer))["reason"] == "cod_collection_not_proven"


# ================================================================ admin authority
def test_the_activation_screen_and_endpoints_refuse_accounts_admin_by_direct_url(c):
    uid = _red(c, "r-fin-refused")
    assert c.get("/api/admin/activations", headers=_hdr(S["finance"])).status_code == 403
    assert _approve(c, "finance", uid).status_code == 403
    assert _user(c, uid)["status"] == "red"


def test_no_other_admin_route_can_set_a_distributor_green(c):
    uid = _red(c, "r-bypass")
    for path, method, body in ((f"/api/admin/users/{uid}", "put", {"status": "green"}), (f"/api/admin/users/{uid}", "put", {"role": "admin"})):
        r = getattr(c, method)(path, headers=_hdr(S["super"]), json=body)
        assert r.status_code in (200, 422)
        assert _user(c, uid)["status"] == "red" and _user(c, uid)["role"] == "distributor"


def test_vendor_role_conversion_is_refused_and_the_application_is_unaffected(c):
    """Vendor Pillar (owner-locked): an existing account is never converted into a vendor. The application keeps its role and
    status and stays in the assessment queue."""
    uid = _red(c, "r-vendor-conv")
    did = _user(c, uid)["distributor_id"]
    before = _user(c, uid)
    r = c.post("/api/admin/vendors/invite", headers=_hdr(S["admin"]), json={"identifier": did})
    assert r.status_code == 410, r.text
    assert _user(c, uid) == before and before["role"] == "distributor" and before["status"] == "red"
    assert any(i["user"]["id"] == uid for i in c.get("/api/admin/activations", headers=_hdr(S["admin"])).json()["items"])
