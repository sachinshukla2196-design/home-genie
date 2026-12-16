"""Founder work order 2026-12-10 - commission model v2, "purchase winner" attribution, rewards redemption, vendor promotions.

Updated for the owner decisions of 2026-12-15 (commission_model "v3"; the 30 % rules are in tests/test_hg_programme.py):
  * a qualified HomeGenie's later own purchase -> nothing (the 30 % is for the first qualifying purchase only);
  * a purchase through a HomeGenie's product link -> 10 % sharing commission to the WINNING link HomeGenie;
  * inviters / sponsors / teams earn 0 %; registration earns nothing;
  * never both: an HG buying through another HG's link is a customer (only that HG's 10 %);
  * once per order under retries and concurrency; reversed by refunds; released by the release job.
Attribution: link openings are recorded per account with their own 15 days; the FIRST PAID purchase through a valid link locks
the winner (one per customer, also under concurrent payments); later links never replace it; failed / unpaid orders never decide
it; self-referral, forged and expired tokens are ignored; revoked links and inactive HomeGenies never earn and never pass on.
Rewards: off by default; server-side checks; points held once (concurrency, idempotency); reject returns, fulfil uses (different
admin); the wallet stays equal to what its ledger implies. Vendor promotions: owner-only, own products, frozen terms, finance
approval, one campaign draft, discount never applied at checkout.

In-process, THROWAWAY database on the isolated test MongoDB only; no gateway or message provider is called.
Run in its own process: `pytest tests/test_commission_v2.py -n 0`.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_commission_v2_test"), "JWT_SECRET": "v2-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import shop_routes  # noqa: E402
import homegenie_sharing  # noqa: E402
from commission import distribute_sale_commissions, release_due_points  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402
from wallet_reconcile import expected_aggregates  # noqa: E402

ADDR = {"full_name": "Asha Rao", "mobile": "9000066666", "line1": "3 Lane", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
PRICE, BASE = 1050.0, 100000          # Rs 1,050 incl. 5 % GST -> Rs 1,000 before GST (the commission base)
FUTURE = datetime.now(timezone.utc) + timedelta(days=90)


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
            await db.business_settings.update_one({"id": "business_settings"}, {"$set": {"return_window_days": 0}})
            people = [("inviter", "distributor", "HG910001", "green", None), ("hgA", "distributor", "HG910002", "green", "inviter"),
                      ("hgB", "distributor", "HG910003", "green", "inviter"), ("hgC", "distributor", "HG910005", "green", None),
                      ("rw1", "distributor", "HG910006", "green", None), ("rw2", "distributor", "HG910007", "green", None),
                      ("red", "distributor", "HG910004", "red", "hgA"), ("adm", "admin", "V2ADM", "green", None),
                      ("sup", "super_admin", "V2SUP", "green", None), ("fin", "accounts_admin", "V2FIN", "green", None),
                      ("fin2", "accounts_admin", "V2FIN2", "green", None), ("vend", "vendor", "V2VEN", "green", None),
                      ("vend2", "vendor", "V2VEN2", "green", None)]
            people += [(f"cust{i}", "customer", f"CU91{i:04d}", "customer", None) for i in range(1, 16)]
            for key, role, did, status, sponsor in people:
                u = {"id": new_id(), "distributor_id": did, "full_name": f"{key} Person", "mobile": f"9100099{len(S):03d}",
                     "email": f"{key}@example.test", "password_hash": hash_password("Pass-1234x"), "role": role, "status": status,
                     "account_status": "active", "created_at": now_iso(), "updated_at": now_iso(),
                     **({"sponsor_user_id": S[sponsor]["id"]} if sponsor else {}),
                     # owner decisions 2026-12-15: these HomeGenies are approved AND have made their qualifying purchase (benefit used)
                     **({"hg_qualification": {"order_id": f"pre-{key}", "status": "confirmed", "kind": "first", "benefit": True}}
                        if role == "distributor" and status == "green" else {})}
                await db.users.insert_one(dict(u))
                S[key] = u
            for vkey in ("vend", "vend2"):
                v = {"id": new_id(), "user_id": S[vkey]["id"], "business_name": f"{vkey} Traders", "status": "approved",
                     "categories": ["Sarees"], "created_at": now_iso()}
                await db.vendors.insert_one(dict(v))
                S[vkey + "_v"] = v
            for key, vkey in (("pA", "vend"), ("pB", "vend"), ("pX", "vend2")):
                pid = "v2-" + key + "-" + new_id()[:6]
                await db.products.insert_one({"id": pid, "sku": pid.upper(), "name": f"Product {key}", "images": [], "mrp": PRICE,
                                              "selling_price": PRICE, "gst_percent": 5, "stock": 10000, "category": "Sarees",
                                              "options": [], "is_active": True, "approval_status": "approved", "vendor_id": S[vkey + "_v"]["id"],
                                              "vendor_name": f"{vkey} Traders", "created_at": now_iso()})
                S[key] = pid
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


CLOCK = {"now": None}


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    CLOCK["now"] = None
    real = homegenie_sharing._now_dt
    monkeypatch.setattr(homegenie_sharing, "_now_dt", lambda: CLOCK["now"] or real())
    yield
    CLOCK["now"] = None


# ------------------------------------------------------------------------------------------------------------- helpers
def _order(c, who, token=None, pid=None, **extra):
    body = {"items": [{"product_id": pid or S["pA"], "quantity": 1}], "address": ADDR, "payment_method": "online", **extra}
    if token:
        body["attribution_token"] = token
    r = c.post("/api/orders", json=body, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _sid(o):
    sid = "cs_" + o["id"][:12]
    _run(c_global(), lambda: db.payment_transactions.insert_one({"id": new_id(), "session_id": sid, "order_id": o["id"],
                                                                 "user_id": o["user_id"], "amount": o["total"], "status": "initiated",
                                                                 "payment_status": "pending", "created_at": now_iso()}))
    return sid


_C = {}


def c_global():
    return _C["c"]


@pytest.fixture(autouse=True)
def _remember(c):
    _C["c"] = c


def _pay(c, o):
    sid = _sid(o)
    _run(c, lambda: shop_routes._process_paid_order(sid))
    return _get(c, o["id"])


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _comms(c, oid):
    return _run(c, lambda: db.commissions.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _by_type(c, oid):
    return {x["type"]: x for x in _comms(c, oid)}


def _link(c, who, pid=None):
    r = c.post("/api/homegenie/links", json={"product_id": pid or S["pA"]}, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()["link"]["code"]


def _tok(c, hg, pid=None, visitor=None):
    r = c.post(f"/api/marketing/visit/{_link(c, hg, pid)}", json={"visitor": "v-" + new_id()[:10]},
               headers=_hdr(visitor) if visitor else {})
    assert r.status_code == 200, r.text
    return (r.json().get("referral") or {}).get("token")


def _claim(c, who, token):
    r = c.post("/api/attribution/claim", json={"attribution_token": token}, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _winner(c, who):
    return _run(c, lambda: db.referral_winners.find_one({"_id": S[who]["id"]}, {"_id": 0}))


def _wallet(c, who):
    return _run(c, lambda: db.wallets.find_one({"user_id": S[who]["id"]}, {"_id": 0})) or {}


def _earned_nothing(c, who):
    rows = _run(c, lambda: db.commissions.find({"user_id": S[who]["id"]}, {"_id": 0}).to_list(None))
    return not rows


# ================================================================ commission model
def test_a_qualified_homegenies_later_own_purchase_earns_no_30_percent_and_nobody_else_earns(c):
    # owner decisions 2026-12-15: the 30 % applies to the FIRST qualifying purchase only (tests/test_hg_programme.py covers it)
    o = _order(c, "hgA")
    assert o["commission_model"] == "v3" and o["hg_personal_qualifying"] is False and o["seller_user_id"] is None
    _pay(c, o)
    assert _comms(c, o["id"]) == []
    assert _run(c, lambda: db.commissions.count_documents({"order_id": o["id"], "user_id": S["inviter"]["id"]})) == 0
    assert _run(c, lambda: db.commissions.count_documents({"type": "COMMISSION_TEAM"})) == 0


def test_a_customer_buying_through_a_link_pays_10_percent_to_that_homegenie_only(c):
    tok = _tok(c, "hgA")
    o = _order(c, "cust1", tok)
    assert o["seller_user_id"] == S["hgA"]["id"] and o["hg_personal_qualifying"] is False
    assert o["marketing"]["attribution_model"] == "purchase_winner" and o["marketing"]["basis"] == "candidate"
    _pay(c, o)
    got = _by_type(c, o["id"])
    assert set(got) == {"HG_LINK_COMMISSION"}
    link = got["HG_LINK_COMMISSION"]
    assert link["user_id"] == S["hgA"]["id"] and link["percent"] == 10.0 and link["amount_paise"] == 10000
    # the HomeGenie's inviter (an active HomeGenie) earns nothing; nothing goes to the customer
    assert _run(c, lambda: db.commissions.count_documents({"order_id": o["id"], "user_id": {"$in": [S["inviter"]["id"], S["cust1"]["id"]]}})) == 0


def test_a_homegenie_buying_through_another_homegenies_link_is_a_customer_only_that_homegenie_gets_10(c):
    # owner decisions 2026-12-15: never 30 % and 10 % on one order; through another HG's link the buyer is a customer
    tok = _tok(c, "hgB")
    o = _order(c, "hgC", tok)
    _pay(c, o)
    got = _by_type(c, o["id"])
    assert set(got) == {"HG_LINK_COMMISSION"}
    assert got["HG_LINK_COMMISSION"]["user_id"] == S["hgB"]["id"] and got["HG_LINK_COMMISSION"]["amount_paise"] == 10000
    assert _run(c, lambda: db.commissions.count_documents({"order_id": o["id"], "user_id": S["inviter"]["id"]})) == 0


def test_registration_with_an_invitation_earns_the_inviter_nothing(c):
    r = c.post("/api/auth/register-request", json={"full_name": "New Member", "mobile": "9555500001", "email": "new.member@example.test",
                                                    "password": "Pass-1234xY", "confirm_password": "Pass-1234xY",
                                                    "sponsor_id": S["inviter"]["distributor_id"], "city": "Pune", "state": "MH",
                                                    "pincode": "411001", "address": "1 Road"})
    assert r.status_code in (200, 201), r.text
    assert _run(c, lambda: db.commissions.count_documents({"user_id": S["inviter"]["id"]})) == 0
    assert _run(c, lambda: db.wallet_transactions.count_documents({"user_id": S["inviter"]["id"]})) == 0


def test_an_inactive_member_earns_no_benefit_and_activation_later_does_not_change_an_earlier_order(c):
    o = _order(c, "red", pid=None)
    assert o["hg_personal_qualifying"] is False
    _run(c, lambda: db.users.update_one({"id": S["red"]["id"]}, {"$set": {"status": "green"}}))    # activated before payment
    try:
        _pay(c, o)
        assert _comms(c, o["id"]) == []                               # placed while inactive: no benefit, and no sponsor payment
        assert _run(c, lambda: db.commissions.count_documents({"user_id": S["hgA"]["id"], "order_id": o["id"]})) == 0
    finally:
        _run(c, lambda: db.users.update_one({"id": S["red"]["id"]}, {"$set": {"status": "red"}}))


def test_the_client_cannot_choose_the_beneficiary_the_model_or_the_benefit(c):
    o = _order(c, "cust2", seller_user_id=S["hgB"]["id"], seller_distributor_id="HG910003", commission_model="v1",
               hg_benefit_at_order=True, hg_personal_qualifying=True, seller_ref="HG910003", share_link_code="abcdefghij")
    assert o["seller_user_id"] is None and o["commission_model"] == "v3" and o["hg_personal_qualifying"] is False
    _pay(c, o)
    assert _comms(c, o["id"]) == []


def test_retries_and_concurrent_distribution_credit_each_commission_once(c):
    tok = _tok(c, "hgB")
    o = _order(c, "hgC", tok, pid=S["pB"])
    o = _pay(c, o)
    buyer = _run(c, lambda: db.users.find_one({"id": S["hgC"]["id"]}, {"_id": 0}))

    async def many():
        return await asyncio.gather(*[distribute_sale_commissions(o, buyer) for _ in range(6)])
    _run(c, many)
    rows = _comms(c, o["id"])
    assert sorted(r["type"] for r in rows) == ["HG_LINK_COMMISSION"]
    keys = [f"dist:{o['id']}:{t}" for t in ("HG_LINK_COMMISSION", "HG_PURCHASE_BENEFIT")]
    assert _run(c, lambda: db.wallet_transactions.count_documents({"op_key": {"$in": keys}})) == 1


def test_a_full_refund_reverses_the_commission_and_the_release_job_pays_only_what_stands(c):
    tok = _tok(c, "hgB")
    o = _pay(c, _order(c, "hgC", tok))
    r = _run(c, lambda: shop_routes.reverse_order_financials(o["id"], reference="RF-V2-1"))
    assert r["reversed"] == 1
    got = _by_type(c, o["id"])
    assert all(x["status"] == "REVERSED" for x in got.values())
    # a second order is delivered long ago and released by the job
    o2 = _pay(c, _order(c, "hgC", tok, pid=S["pB"]))
    old = "2026-01-01T00:00:00+00:00"              # delivered long ago, by the vendor's own fulfilment record
    _run(c, lambda: db.orders.update_one({"id": o2["id"]}, {"$set": {"status": "delivered", "delivered_at": old,
                                                                    "fulfilments.$[].status": "delivered",
                                                                    "fulfilments.$[].events": [{"status": "delivered", "at": old}]}}))
    _run(c, lambda: release_due_points(FUTURE))
    got2 = _by_type(c, o2["id"])
    assert all(x["status"] == "RELEASED" and x["released_paise"] == x["amount_paise"] for x in got2.values())
    assert all(x["status"] == "REVERSED" for x in _by_type(c, o["id"]).values())          # never released


# ================================================================ purchase-winner attribution
def test_opening_links_awards_nothing_and_the_latest_valid_link_is_the_one_a_purchase_is_made_through(c):
    ta, tb = _tok(c, "hgA"), _tok(c, "hgB")
    assert _claim(c, "cust3", ta)["status"] == "recorded"
    assert _claim(c, "cust3", ta)["status"] == "already_recorded"
    assert _claim(c, "cust3", tb)["status"] == "recorded"
    assert _winner(c, "cust3") is None                                    # no purchase yet: nobody has won
    o = _order(c, "cust3")                                                # no token: the account's openings decide
    assert o["seller_user_id"] == S["hgB"]["id"] and o["marketing"]["basis"] == "candidate"
    _pay(c, o)
    assert _winner(c, "cust3")["hg_user_id"] == S["hgB"]["id"]
    # a later purchase through hgA's link still counts for the winner, hgB
    o2 = _order(c, "cust3", _tok(c, "hgA"))
    assert o2["seller_user_id"] == S["hgB"]["id"] and o2["marketing"]["basis"] == "winner"
    _pay(c, o2)
    assert _by_type(c, o2["id"])["HG_LINK_COMMISSION"]["user_id"] == S["hgB"]["id"]
    assert _claim(c, "cust3", _tok(c, "hgA"))["status"] == "has_winner"


def test_an_unpaid_or_cancelled_purchase_never_decides_the_winner(c):
    o = _order(c, "cust4", _tok(c, "hgA"))
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "cancelled", "payment_status": "failed"}}))
    assert _winner(c, "cust4") is None
    o2 = _order(c, "cust4", _tok(c, "hgB"))
    _pay(c, o2)
    assert _winner(c, "cust4")["hg_user_id"] == S["hgB"]["id"]


def test_two_purchases_paid_at_the_same_time_through_different_links_have_one_winner(c):
    for rnd in range(3):
        who = f"cust{5 + rnd}"
        oa = _order(c, who, _tok(c, "hgA"))
        ob = _order(c, who, _tok(c, "hgB"))                              # the later link is the provisional one now
        sa, sb = _sid(oa), _sid(ob)

        async def both():
            return await asyncio.gather(shop_routes._process_paid_order(sa), shop_routes._process_paid_order(sb))
        _run(c, both)
        win = _winner(c, who)
        assert win and win["hg_user_id"] in (S["hgA"]["id"], S["hgB"]["id"])
        links = [x for o in (oa, ob) for x in _comms(c, o["id"]) if x["type"] == "HG_LINK_COMMISSION"]
        assert len(links) == 2 and {x["user_id"] for x in links} == {win["hg_user_id"]}          # only the winner earns
        assert _run(c, lambda: db.referral_winners.count_documents({"customer_id": S[who]["id"]})) == 1
        assert {_get(c, oa["id"])["seller_user_id"], _get(c, ob["id"])["seller_user_id"]} == {win["hg_user_id"]}


def test_each_link_counts_for_15_days_from_its_own_opening_and_the_winner_stays_afterwards(c):
    CLOCK["now"] = datetime.now(timezone.utc) - timedelta(days=16)
    old = _tok(c, "hgA")
    CLOCK["now"] = None
    assert _claim(c, "cust8", old)["status"] == "expired"
    o = _order(c, "cust8", old)
    assert o["seller_user_id"] is None                                    # an expired opening is not a link this order went through
    CLOCK["now"] = datetime.now(timezone.utc) - timedelta(days=14)
    fresh = _tok(c, "hgB")
    CLOCK["now"] = None
    o2 = _order(c, "cust8", fresh)
    assert o2["seller_user_id"] == S["hgB"]["id"]
    _pay(c, o2)
    CLOCK["now"] = datetime.now(timezone.utc) + timedelta(days=60)       # long after every window
    o3 = _order(c, "cust8")
    assert o3["seller_user_id"] == S["hgB"]["id"] and o3["marketing"]["basis"] == "winner"


def test_self_referral_and_forged_tokens_are_ignored(c):
    own = c.post(f"/api/marketing/visit/{_link(c, 'hgA')}", json={"visitor": "v-self"}, headers=_hdr("hgA")).json()
    assert own["self"] is True and own["referral"] is None
    tok = _tok(c, "hgA")
    assert _claim(c, "hgA", tok)["status"] == "self"
    o = _order(c, "hgA", tok)
    assert o["seller_user_id"] is None                                    # own purchase: benefit only, never a referral
    assert _claim(c, "cust9", tok[:-2] + ("aa" if not tok.endswith("aa") else "bb"))["status"] == "invalid"
    o2 = _order(c, "cust9", "forged.token")
    assert o2["seller_user_id"] is None and _winner(c, "cust9") is None


def test_an_opening_saved_on_one_device_counts_on_another_after_sign_in(c):
    assert _claim(c, "cust10", _tok(c, "hgA"))["status"] == "recorded"     # phone: opened the link, signed in
    o = _order(c, "cust10")                                               # laptop: no token in this browser
    assert o["seller_user_id"] == S["hgA"]["id"]


def test_a_revoked_link_or_an_inactive_homegenie_never_earns_and_never_passes_to_anyone_else(c):
    code = _link(c, "hgA", S["pB"])
    tok = c.post(f"/api/marketing/visit/{code}", json={"visitor": "v-rv"}).json()["referral"]["token"]
    assert _claim(c, "cust11", _tok(c, "hgB")) ["status"] == "recorded"
    assert _claim(c, "cust11", tok)["status"] == "recorded"
    r = c.post(f"/api/admin/marketing/links/{code}/revoke", json={"reason": "Misuse of this link reported"}, headers=_hdr("adm"))
    assert r.status_code == 200
    o = _order(c, "cust11")
    assert o["seller_user_id"] == S["hgB"]["id"]                          # the revoked link no longer counts; the earlier valid one does
    # a winner who stops being active: later orders earn nothing for anyone
    _pay(c, o)
    _run(c, lambda: db.users.update_one({"id": S["hgB"]["id"]}, {"$set": {"status": "red"}}))
    try:
        o2 = _order(c, "cust11", _tok(c, "hgC"))
        assert o2["seller_user_id"] is None and o2["marketing"]["not_earning"] == "homegenie_not_active"
        _pay(c, o2)
        assert _comms(c, o2["id"]) == []
    finally:
        _run(c, lambda: db.users.update_one({"id": S["hgB"]["id"]}, {"$set": {"status": "green"}}))


def test_customers_see_no_homegenie_identity_and_homegenies_see_no_customer_data(c):
    r = _claim(c, "cust12", _tok(c, "hgA"))
    assert set(r) <= {"status", "counts_until"}
    o = _pay(c, _order(c, "cust12"))
    e = c.get("/api/homegenie/earnings", headers=_hdr("hgA")).json()
    text = str(e)
    assert "cust12" not in text and "9000066666" not in text and "Asha" not in text
    assert e["referral"]["orders"] >= 1 and "purchase_benefit" in e
    perf = c.get("/api/homegenie/metrics/orders", headers=_hdr("hgA"))
    if perf.status_code == 200:
        assert "Asha" not in str(perf.json()) and "9000066666" not in str(perf.json())
    assert o["id"]


# ================================================================ rewards
def _give_points(c, who, rupees):
    from financial_ops import ensure_ledger, move_wallet_once
    p = rupees * 100
    key = f"test_credit:{who}:{new_id()}"

    async def go():
        await ensure_ledger({"id": new_id(), "user_id": S[who]["id"], "type": "TEST_CREDIT", "status": "CREDITED", "direction": "credit",
                             "amount": float(rupees), "amount_paise": p, "reference": key, "op_key": key, "created_at": now_iso()})
        await move_wallet_once(S[who]["id"], {"available_balance": p, "total_earned": p}, key)
    _run(c, go)


def _consistent(c, who):
    w = _wallet(c, who)
    rows = _run(c, lambda: db.wallet_transactions.find({"user_id": S[who]["id"]}, {"_id": 0}).to_list(None))
    exp = expected_aggregates(rows)
    for k in ("available_balance", "pending_balance", "total_earned", "total_withdrawn"):
        assert w[k + "_paise"] == exp[k], (k, w[k + "_paise"], exp[k])


def _item(c, points, stock=5, status="draft", who="adm"):
    r = c.post("/api/admin/rewards/items", json={"name": f"Mixer grinder {new_id()[:4]}", "points_required": points, "stock": stock,
                                                 "fulfilment_note": "Delivered to the member's address after approval.",
                                                 "status": status}, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _make_available(c, item, who="fin"):
    body = {k: item[k] for k in ("name", "points_required", "stock", "fulfilment_note")} | {"status": "available", "version": item["version"]}
    return c.put(f"/api/admin/rewards/items/{item['id']}", json=body, headers=_hdr(who))


def _redeem(c, who, item_id, key=None):
    return c.post("/api/rewards/redeem", json={"item_id": item_id, "idempotency_key": key or "k-" + new_id()[:12]}, headers=_hdr(who))


def test_rewards_are_off_by_default_and_items_need_a_second_finance_admin_to_become_redeemable(c):
    item = _item(c, 500)
    assert c.get("/api/rewards/catalogue", headers=_hdr("hgA")).json()["redemption_enabled"] is False
    assert _redeem(c, "hgA", item["id"]).status_code == 409
    assert c.post("/api/admin/rewards/items", json={"name": "Scooter", "points_required": 1, "stock": 1, "fulfilment_note": "x" * 12,
                                                    "status": "available"}, headers=_hdr("adm")).status_code == 409
    assert c.post("/api/admin/rewards/items", json={"name": "Scooter", "points_required": 1, "stock": 1, "fulfilment_note": "x" * 12},
                  headers=_hdr("hgA")).status_code == 403
    assert _make_available(c, item, "adm").status_code == 403                          # not a finance role
    assert c.post("/api/admin/rewards/redemption-switch", json={"enabled": True, "reason": "Owner approved the pilot"},
                  headers=_hdr("adm")).status_code == 403
    r = c.post("/api/admin/rewards/redemption-switch", json={"enabled": True, "reason": "Owner approved the pilot"}, headers=_hdr("sup"))
    assert r.status_code == 200 and r.json()["redemption_enabled"] is True
    assert _make_available(c, item, "fin").json()["status"] == "available"
    assert _run(c, lambda: db.audit_logs.count_documents({"action": "rewards_redemption_switch"})) == 1


def test_a_redemption_holds_points_once_and_concurrent_requests_cannot_overspend(c):
    item = _item(c, 700, stock=10)
    item = _make_available(c, item).json()
    _give_points(c, "rw1", 1000)
    assert _redeem(c, "cust13", item["id"]).status_code == 403                         # customers cannot redeem
    planned = _item(c, 10, status="planned")
    assert _redeem(c, "rw1", planned["id"]).status_code == 409                        # illustrative items cannot be redeemed
    keys = [f"conc-{i}-{new_id()[:6]}" for i in range(8)]

    async def many():
        from rewards import redeem, RedeemIn
        user = await db.users.find_one({"id": S["rw1"]["id"]}, {"_id": 0})
        outs = []
        for res in await asyncio.gather(*[redeem(RedeemIn(item_id=item["id"], idempotency_key=k), None, user) for k in keys],
                                        return_exceptions=True):
            outs.append(res)
        return outs
    outs = _run(c, many)
    ok = [o for o in outs if isinstance(o, dict) and o.get("status") == "requested"]
    assert len(ok) == 1                                                               # 1000 points cover one 700-point reward
    w = _wallet(c, "rw1")
    assert w["available_balance_paise"] == 30000 and w["pending_balance_paise"] >= 70000
    # a retry with the same key is the same redemption
    again = _redeem(c, "rw1", item["id"], key=keys[[i for i, o in enumerate(outs) if o in ok][0]])
    assert again.status_code == 200 and again.json()["id"] == ok[0]["id"]
    _consistent(c, "rw1")
    left = _run(c, lambda: db.reward_items.find_one({"id": item["id"]}))["stock_left"]
    assert left == 9


def test_reject_returns_points_and_stock_once_and_fulfil_uses_them_with_a_different_admin(c):
    item = _make_available(c, _item(c, 200, stock=1)).json()
    _give_points(c, "rw2", 500)
    r1 = _redeem(c, "rw2", item["id"]).json()
    assert r1["status"] == "requested"
    assert _redeem(c, "hgA", item["id"]).status_code == 409                          # the only one is taken
    assert c.post(f"/api/admin/rewards/redemptions/{r1['id']}/action", json={"action": "reject", "reason": "short"},
                  headers=_hdr("fin")).status_code == 400
    for _ in range(2):
        r = c.post(f"/api/admin/rewards/redemptions/{r1['id']}/action", json={"action": "reject", "reason": "Supplier cannot deliver this month"},
                   headers=_hdr("fin"))
        assert r.status_code in (200, 409)
    assert _run(c, lambda: db.reward_redemptions.find_one({"id": r1["id"]}))["status"] == "rejected"
    assert _wallet(c, "rw2")["available_balance_paise"] == 50000
    assert _run(c, lambda: db.reward_items.find_one({"id": item["id"]}))["stock_left"] == 1
    _consistent(c, "rw2")
    r2 = _redeem(c, "rw2", item["id"]).json()
    assert c.post(f"/api/admin/rewards/redemptions/{r2['id']}/action", json={"action": "approve"}, headers=_hdr("adm")).status_code == 403
    assert c.post(f"/api/admin/rewards/redemptions/{r2['id']}/action", json={"action": "approve"}, headers=_hdr("fin")).status_code == 200
    assert c.post(f"/api/admin/rewards/redemptions/{r2['id']}/action", json={"action": "fulfil", "fulfilment_reference": "DLV-1"},
                  headers=_hdr("fin")).status_code == 403                             # the approver cannot also hand it over
    r = c.post(f"/api/admin/rewards/redemptions/{r2['id']}/action", json={"action": "fulfil", "fulfilment_reference": "DLV-1"}, headers=_hdr("fin2"))
    assert r.status_code == 200 and r.json()["status"] == "fulfilled"
    assert c.post(f"/api/rewards/redemptions/{r2['id']}/cancel", json={}, headers=_hdr("rw2")).status_code == 409
    w = _wallet(c, "rw2")
    assert w["available_balance_paise"] == 30000 and w["total_withdrawn_paise"] == 20000
    _consistent(c, "rw2")


# ================================================================ vendor promotions
def _proposal(c, who="vend", **over):
    body = {"title": "Festive saree week", "description": "10% off our sarees", "scope": "products", "product_ids": [S["pA"]],
            "discount": {"kind": "percent", "percent": 10}, "vendor_funding_pct": 100, "funding_note": "We fund the whole discount",
            "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "ends_at": (datetime.now(timezone.utc) + timedelta(days=8)).isoformat(), **over}
    return c.post("/api/vendor/promotions", json=body, headers=_hdr(who))


def test_vendor_proposals_need_own_products_finance_approval_and_never_change_after_approval(c):
    assert _proposal(c, product_ids=[S["pX"]]).status_code == 400                    # another vendor's product
    assert _proposal(c, "hgA").status_code == 403 and _proposal(c, "adm").status_code == 403
    p = _proposal(c).json()
    assert c.get("/api/admin/vendor-promotions", headers=_hdr("adm")).json()["items"] == []     # unsent drafts stay private
    p = c.post(f"/api/vendor/promotions/{p['id']}/submit", json={"version": p["version"]}, headers=_hdr("vend")).json()
    assert p["status"] == "submitted" and p["terms_hash"]
    body = {"action": "approve", "version": p["version"], "reason": "Good festive offer, vendor funded"}
    assert c.post(f"/api/admin/vendor-promotions/{p['id']}/decision", json=body, headers=_hdr("adm")).status_code == 403
    assert c.post(f"/api/admin/vendor-promotions/{p['id']}/decision", json={**body, "reason": "ok"}, headers=_hdr("fin")).status_code == 400
    r = c.post(f"/api/admin/vendor-promotions/{p['id']}/decision", json=body, headers=_hdr("fin"))
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["approved_terms"]["vendor_funding_pct"] == 100
    assert c.post(f"/api/admin/vendor-promotions/{p['id']}/decision", json=body, headers=_hdr("fin2")).status_code == 409
    edit = {"title": "Festive saree week", "scope": "products", "product_ids": [S["pA"]], "discount": {"kind": "percent", "percent": 40},
            "vendor_funding_pct": 0, "starts_at": p["starts_at"], "ends_at": p["ends_at"], "version": r.json()["version"]}
    assert c.put(f"/api/vendor/promotions/{p['id']}", json=edit, headers=_hdr("vend")).status_code == 409   # frozen after approval
    one = c.post(f"/api/admin/vendor-promotions/{p['id']}/campaign", headers=_hdr("adm")).json()
    two = c.post(f"/api/admin/vendor-promotions/{p['id']}/campaign", headers=_hdr("adm")).json()
    assert one["campaign_id"] == two["campaign_id"] and two["already"] is True
    camp = c.get(f"/api/admin/marketing/campaigns/{one['campaign_id']}", headers=_hdr("adm")).json()
    assert camp["status"] == "draft" and camp["coupon"] is None
    assert camp["funding"]["status"] == "vendor_proposal_approved" and camp["funding"]["discount_applied_at_checkout"] is False
    assert _run(c, lambda: db.audit_logs.count_documents({"entity_id": p["id"], "action": {"$regex": "^vendor_promotion_"}})) >= 3
    # coupon checkout is still refused
    r = c.post("/api/orders", json={"items": [{"product_id": S["pA"], "quantity": 1}], "address": ADDR, "coupon_code": "FEST10"},
               headers=_hdr("cust14"))
    assert r.status_code == 409


# ================================================================ points dashboard (Part 6)
def test_the_points_summary_shows_points_by_state_and_kind_never_money(c):
    s = c.get("/api/points/summary", headers=_hdr("rw2")).json()
    # rw2 (previous test): 500 test points, one 200-point reward handed over, one rejected and returned
    assert (s["available"], s["redeemed"], s["set_aside_for_rewards"], s["set_aside_for_withdrawals"], s["withdrawn"]) == (300, 200, 0, 0, 0)
    assert [h for h in s["history"] if h["type"] == "REWARD_REDEMPTION" and h["status"] == "PAID"][0]["points"] == 200
    assert not any(k.endswith("_paise") or k.endswith("_rupees") for k in s)          # points only, never money
    assert c.get("/api/points/summary", headers=_hdr("cust13")).status_code == 403    # customers have no points
    # the earned figures match the commission statement exactly (hgB: hgC's orders through hgB's link - one refunded, one released)
    s, st = c.get("/api/points/summary", headers=_hdr("hgB")).json(), c.get("/api/commissions/statement", headers=_hdr("hgB")).json()
    assert (s["pending"], s["released"], s["reversed"]) == (st["pending_paise"] // 100, st["released_paise"] // 100, st["reversed_paise"] // 100)
    assert s["by_kind"]["referral"]["reversed"] > 0 and s["by_kind"]["referral"]["released"] > 0
    assert s["by_kind"]["purchase_benefit"] == {"pending": 0, "released": 0, "reversed": 0}     # already qualified: no further 30 %
    assert s["by_kind"]["earlier_rules"] == {"pending": 0, "released": 0, "reversed": 0}
