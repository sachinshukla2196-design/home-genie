"""Programme 08 - Admin Marketing Studio (Workstream A) and HomeGenie product sharing and earnings (Workstream B).

Covers: authorization (HomeGenies and customers can never manage coupons); campaign lifecycle with approval before publish
(maker-checker, finance approval for coupons, stale and concurrent actions); coupon eligibility, stacking, single-use coupons and
the usage ledger (hold -> redeemed / released / expired; concurrency, idempotency, abandoned checkouts never consume a coupon);
coupon checkout DISABLED (OD-P08-02: an order with a coupon is refused and changes nothing); paused / expired / exhausted coupons
refused; marketing consent and the separation of promotional and service messages; campaign performance labels; tracked links
(idempotent, concurrent); visit privacy; attribution under OD-P08-01 (signed referral tokens, first valid wins, persistence on
sign-in and across devices, the exact 15-day boundary, no commission outside the window, no transfer from an inactive HomeGenie,
self-referral, revoked links, links opened during an earlier window, bare codes ignored, concurrent claims and orders, retries);
commission once per order and its reversal on refund (idempotent, attribution unchanged); demo isolation.

In-process, THROWAWAY database on the isolated test MongoDB only; no gateway or message provider is called.
Run in its own process: `pytest tests/test_programme08_marketing.py -n 0`.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_programme08_test"), "JWT_SECRET": "p08-" + "m" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)
os.environ.pop("MARKETING_DEMO_CATALOGUE", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import db_indexes  # noqa: E402
import shop_routes  # noqa: E402
import homegenie_sharing  # noqa: E402
import marketing_studio  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

ADDR = {"full_name": "Meera Iyer", "mobile": "9000077777", "line1": "7 Road", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
WHY = "Stock issue at the warehouse"


def _hdr(key):
    return {"Authorization": f"Bearer {create_token(S[key]['id'])}"}


def _run(c, fn):
    return c.portal.call(fn)


def _iso(days=0, hours=0):
    return (datetime.now(timezone.utc) + timedelta(days=days, hours=hours)).isoformat()


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app, raise_server_exceptions=False) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            await db_indexes.apply()
            for key, role, did, status in (
                    ("cust", "customer", "CUP80001", "customer"), ("cust2", "customer", "CUP80002", "customer"),
                    ("cust3", "customer", "CUP80003", "customer"), ("cust4", "customer", "CUP80004", "customer"),
                    ("cust5", "customer", "CUP80005", "customer"), ("cust6", "customer", "CUP80006", "customer"),
                    ("hg", "distributor", "HG800001", "green"), ("hg2", "distributor", "HG800002", "green"),
                    ("hgred", "distributor", "HG800003", "red"), ("adm", "admin", "P8ADM", "green"), ("adm2", "admin", "P8ADM2", "green"),
                    ("sup", "super_admin", "P8SUP", "green"), ("fin", "accounts_admin", "P8FIN", "green"),
                    ("support", "support_admin", "P8SUPP", "green"), ("va", "vendor", "P8VA", "green")):
                u = {"id": new_id(), "distributor_id": did, "full_name": f"{key} Person", "mobile": f"91000880{len(S):02d}",
                     "email": f"{key}@example.test", "password_hash": hash_password("Pass-1234x"), "role": role, "status": status,
                     "account_status": "active", "created_at": now_iso(), "updated_at": now_iso()}
                if u.get("role") == "distributor" and u.get("status") == "green":   # an established HG (qualifying purchase done)
                    u["hg_qualification"] = {"order_id": "pre-existing", "status": "confirmed", "kind": "first", "benefit": True}
                await db.users.insert_one(dict(u))
                S[key] = u
            for key, cat, price in (("pA", "Sarees", 1050.0), ("pB", "Household Essentials", 210.0), ("pC", "Sarees", 525.0)):
                pid = "p8-" + key + "-" + new_id()[:6]
                await db.products.insert_one({"id": pid, "sku": pid.upper(), "name": f"Product {key}", "images": [], "mrp": price,
                                              "selling_price": price, "gst_percent": 5, "stock": 500, "category": cat, "options": [],
                                              "is_active": True, "approval_status": "approved", "created_at": now_iso()})
                S[key] = pid
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


CLOCK = {"now": None}


@pytest.fixture(autouse=True)
def _attribution_clock(monkeypatch):
    """The attribution engine's clock, set per test where the 15-day boundary matters (orders still use the real clock)."""
    CLOCK["now"] = None
    real = homegenie_sharing._now_dt
    monkeypatch.setattr(homegenie_sharing, "_now_dt", lambda: CLOCK["now"] or real())
    yield
    CLOCK["now"] = None


# ------------------------------------------------------------------------------------------------------------- helpers
def _body(**over):
    b = {"name": "Diwali offer", "summary": "Festive picks", "starts_at": _iso(hours=-1), "ends_at": _iso(days=10),
         "audience": "all", "categories": [], "product_ids": [], "min_order_paise": 0,
         "banner": {"title": "Festive picks", "subtitle": "For your home", "image_desktop": "/brand/hero.png", "alt": "Festive banner",
                    "link": "/app/products?category=Sarees"},
         "message": None, "coupon": None,
         "terms": {"refund_rule": "Refunds follow the normal return policy", "cancellation_rule": "Cancelling an order cancels the offer"}}
    b.update(over)
    return b


def _create(c, who="adm", **over):
    r = c.post("/api/admin/marketing/campaigns", json=_body(**over), headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _act(c, cid, who, action, **kw):
    return c.post(f"/api/admin/marketing/campaigns/{cid}/action", json={"action": action, **kw}, headers=_hdr(who))


def _live(c, approver="adm2", **over):
    cp = _create(c, **over)
    assert _act(c, cp["id"], "adm", "submit").status_code == 200
    r = _act(c, cp["id"], approver, "approve")
    assert r.status_code == 200, r.text
    r = _act(c, cp["id"], "adm", "publish")
    assert r.status_code == 200, r.text
    return r.json()


COUPON = {"code": "FEST10", "kind": "percent", "percent": 10, "max_discount_paise": 20000, "total_limit": 100, "per_customer_limit": 1,
          "stackable": False}


def _order(c, who, pid=None, qty=1, **kw):
    r = c.post("/api/orders", json={"items": [{"product_id": pid or S["pA"], "quantity": qty}], "address": ADDR,
                                    "payment_method": "online", **kw}, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _pay(c, o):
    sid = "cs_" + o["id"][:12]
    _run(c, lambda: db.payment_transactions.insert_one({"id": new_id(), "session_id": sid, "order_id": o["id"], "user_id": o["user_id"],
                                                        "amount": o["total"], "status": "initiated", "payment_status": "pending",
                                                        "created_at": now_iso()}))
    _run(c, lambda: shop_routes._process_paid_order(sid))
    return _get(c, o["id"])


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _link(c, who="hg", pid=None):
    r = c.post("/api/homegenie/links", json={"product_id": pid or S["pA"]}, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()["link"]["code"]


def _reset_attr(c, *keys):
    ids = [S[k]["id"] for k in keys]
    _run(c, lambda: db.customer_attributions.delete_many({"customer_id": {"$in": ids}}))
    _run(c, lambda: db.attribution_candidates.delete_many({"customer_id": {"$in": ids}}))
    _run(c, lambda: db.referral_winners.delete_many({"_id": {"$in": ids}}))


def _visit(c, code, who=None):
    r = c.post(f"/api/marketing/visit/{code}", json={"visitor": "v-" + new_id()[:10]}, headers=_hdr(who) if who else {})
    assert r.status_code == 200, r.text
    return r.json()


def _tok(c, hg="hg", pid=None):
    """A HomeGenie's link for a product, opened now (by the attribution clock): the signed referral token the browser keeps."""
    ref = _visit(c, _link(c, hg, pid))["referral"]
    assert ref and ref["token"]
    return ref["token"]


def _claim(c, who, token):
    r = c.post("/api/attribution/claim", json={"attribution_token": token}, headers=_hdr(who))
    assert r.status_code == 200, r.text
    return r.json()


def _records(c, who):
    return _run(c, lambda: db.customer_attributions.find({"customer_id": S[who]["id"]}, {"_id": 0}).to_list(None))


def _openings(c, who):
    """The link openings recorded on the customer's account (purchase-winner rule)."""
    return _run(c, lambda: db.attribution_candidates.find({"customer_id": S[who]["id"]}, {"_id": 0}).to_list(None))


def _winner(c, who):
    return _run(c, lambda: db.referral_winners.find_one({"_id": S[who]["id"]}, {"_id": 0}))


def _pay_all(c, orders):
    """Pay several orders at the same moment (one event loop, concurrent payment processing)."""
    sids = []
    for o in orders:
        sid = "cs_" + o["id"][:12]
        sids.append(sid)
        _run(c, lambda: db.payment_transactions.insert_one({"id": new_id(), "session_id": sid, "order_id": o["id"], "user_id": o["user_id"],
                                                            "amount": o["total"], "status": "initiated", "payment_status": "pending",
                                                            "created_at": now_iso()}))

    async def go():
        import asyncio
        await asyncio.gather(*[shop_routes._process_paid_order(sid) for sid in sids])
    _run(c, go)
    return [_get(c, o["id"]) for o in orders]


T0 = datetime(2026, 12, 31, 18, 30, 0, tzinfo=timezone.utc)        # midnight in India: the window is 15 x 24 h whatever the zone


# ======================================================================================================== authorization
def test_campaign_authorization(c):
    for who in ("cust", "hg", "va"):
        assert c.get("/api/admin/marketing/campaigns", headers=_hdr(who)).status_code == 403
        assert c.post("/api/admin/marketing/campaigns", json=_body(), headers=_hdr(who)).status_code == 403
    assert c.get("/api/admin/marketing/campaigns").status_code == 401
    # read-only admin roles can read but not author
    assert c.get("/api/admin/marketing/campaigns", headers=_hdr("support")).status_code == 200
    for who in ("support", "fin"):
        assert c.post("/api/admin/marketing/campaigns", json=_body(), headers=_hdr(who)).status_code == 403
    cp = _create(c)
    assert _act(c, cp["id"], "support", "submit").status_code == 403


def test_homegenies_and_customers_cannot_create_or_change_coupons(c):
    cp = _create(c, name="Admin coupon", coupon=dict(COUPON, code="ADMONLY1"))
    for who in ("hg", "hg2", "cust", "va"):
        h = _hdr(who)
        assert c.post("/api/admin/marketing/campaigns", json=_body(coupon=dict(COUPON, code="HGMADE1")), headers=h).status_code == 403
        assert c.put(f"/api/admin/marketing/campaigns/{cp['id']}", json=_body(coupon=dict(COUPON, code="ADMONLY1", total_limit=999)),
                     headers=h).status_code == 403
        for action in ("submit", "approve", "publish", "pause", "resume", "end"):
            assert _act(c, cp["id"], who, action, reason="Extend the offer please").status_code == 403
        assert c.post(f"/api/admin/marketing/campaigns/{cp['id']}/preview-quote", json={"items": [{"product_id": S["pA"], "quantity": 1}]},
                      headers=h).status_code == 403
    stored = _run(c, lambda: db.marketing_campaigns.find_one({"id": cp["id"]}))
    assert stored["status"] == "draft" and stored["version"] == 1 and stored["coupon"]["total_limit"] == COUPON["total_limit"]
    assert _run(c, lambda: db.marketing_campaigns.count_documents({"coupon.code": "HGMADE1"})) == 0


def test_sharing_panel_authorization(c):
    for who in ("cust", "adm", "va"):
        assert c.get("/api/homegenie/catalogue", headers=_hdr(who)).status_code == 403
        assert c.post("/api/homegenie/links", json={"product_id": S["pA"]}, headers=_hdr(who)).status_code == 403
        assert c.get("/api/homegenie/links", headers=_hdr(who)).status_code == 403
    # a HomeGenie who is not active can browse but not create a link
    r = c.get("/api/homegenie/catalogue", headers=_hdr("hgred"))
    assert r.status_code == 200 and r.json()["can_share"] is False
    assert c.post("/api/homegenie/links", json={"product_id": S["pA"]}, headers=_hdr("hgred")).status_code == 403
    # only super_admin / admin revoke links; support cannot
    code = _link(c, "hg", S["pC"])
    assert c.post(f"/api/admin/marketing/links/{code}/revoke", json={"reason": WHY}, headers=_hdr("support")).status_code == 403


# ===================================================================================================== campaign lifecycle
def test_campaign_validation(c):
    h = _hdr("adm")
    r = c.post("/api/admin/marketing/campaigns", json=_body(ends_at=_iso(hours=-2)), headers=h)
    assert r.status_code == 400 and "end must be after" in r.json()["detail"]
    r = c.post("/api/admin/marketing/campaigns", json={k: v for k, v in _body().items() if k != "ends_at"}, headers=h)
    assert r.status_code == 422
    r = c.post("/api/admin/marketing/campaigns", json=_body(audience="everyone"), headers=h)
    assert r.status_code == 422
    r = c.post("/api/admin/marketing/campaigns", json=_body(banner=None), headers=h)
    assert r.status_code == 400 and "banner, a promotional message or a coupon" in r.json()["detail"]
    r = c.post("/api/admin/marketing/campaigns", json=_body(terms={"refund_rule": "x", "cancellation_rule": "y"}), headers=h)
    assert r.status_code == 422
    bad = _body()
    bad["banner"]["title"] = "Earn Rs 5000 a week"
    r = c.post("/api/admin/marketing/campaigns", json=bad, headers=h)
    assert r.status_code == 400 and "claims" in r.json()["detail"]
    r = c.post("/api/admin/marketing/campaigns", json=_body(message={"title": "Guaranteed glow", "body": "This cream cures acne"}), headers=h)
    assert r.status_code == 400
    r = c.post("/api/admin/marketing/campaigns", json=_body(coupon={**COUPON, "max_discount_paise": None}), headers=h)
    assert r.status_code == 400 and "maximum discount" in r.json()["detail"]
    r = c.post("/api/admin/marketing/campaigns", json=_body(coupon={**COUPON, "per_customer_limit": 5, "total_limit": 2}), headers=h)
    assert r.status_code == 400
    bad = _body()
    bad["banner"]["image_desktop"] = "https://evil.example/x.png"
    assert c.post("/api/admin/marketing/campaigns", json=bad, headers=h).status_code == 400
    assert c.post("/api/admin/marketing/campaigns", json=_body(product_ids=["nope"]), headers=h).status_code == 400


def test_lifecycle_with_approval_before_publish(c):
    cp = _create(c, name="Lifecycle one")
    cid = cp["id"]
    assert cp["status"] == "draft" and cp["version"] == 1
    # cannot publish or approve a draft
    assert _act(c, cid, "adm", "publish").status_code == 409
    assert _act(c, cid, "adm2", "approve").status_code == 409
    assert _act(c, cid, "adm", "submit").json()["status"] == "in_review"
    # editing outside draft is refused
    assert c.put(f"/api/admin/marketing/campaigns/{cid}", json=_body(name="Changed"), headers=_hdr("adm")).status_code == 409
    # maker cannot approve their own campaign
    r = _act(c, cid, "adm", "approve")
    assert r.status_code == 403 and "different administrator" in r.json()["detail"]
    # reject needs a reason, goes back to draft
    assert _act(c, cid, "adm2", "reject").status_code == 400
    assert _act(c, cid, "adm2", "reject", reason="Banner text needs changes").json()["status"] == "draft"
    r = c.put(f"/api/admin/marketing/campaigns/{cid}", json=_body(name="Lifecycle one v2"), headers=_hdr("adm"))
    assert r.status_code == 200 and r.json()["version"] == 2
    assert _act(c, cid, "adm", "submit").status_code == 200
    # an approval for an older version is refused
    assert _act(c, cid, "adm2", "approve", version=1).status_code == 409
    r = _act(c, cid, "adm2", "approve", version=2)
    assert r.status_code == 200 and r.json()["approved_version"] == 2 and r.json()["approved_by"] == S["adm2"]["id"]
    # preview shows exactly the customer-facing content
    pv = c.get(f"/api/admin/marketing/campaigns/{cid}/preview", headers=_hdr("support")).json()
    assert pv["banner"]["title"] == "Festive picks" and pv["state"] == "approved"
    # approved but not published -> not shown
    assert cid not in [b["campaign_id"] for b in c.get("/api/promotions/live").json()["banners"]]
    assert _act(c, cid, "adm", "publish").json()["state"] == "live"
    assert cid in [b["campaign_id"] for b in c.get("/api/promotions/live").json()["banners"]]
    # pause needs a reason; paused campaigns are not shown; resume shows again; end is final
    assert _act(c, cid, "adm", "pause").status_code == 400
    assert _act(c, cid, "adm", "pause", reason="Pricing under review today").json()["state"] == "paused"
    assert cid not in [b["campaign_id"] for b in c.get("/api/promotions/live").json()["banners"]]
    assert _act(c, cid, "adm", "resume").json()["state"] == "live"
    assert _act(c, cid, "adm", "end", reason="Campaign finished early by request").json()["state"] == "ended"
    assert cid not in [b["campaign_id"] for b in c.get("/api/promotions/live").json()["banners"]]
    assert _act(c, cid, "adm", "resume").status_code == 409
    full = c.get(f"/api/admin/marketing/campaigns/{cid}", headers=_hdr("adm")).json()
    assert [h["action"] for h in full["history"]] == ["created", "submit", "reject", "edited", "submit", "approve", "publish", "pause",
                                                       "resume", "end"]
    audits = _run(c, lambda: db.audit_logs.distinct("action", {"entity_id": cid}))
    assert {"marketing_campaign_approve", "marketing_campaign_publish", "marketing_campaign_end"} <= set(audits)


def test_scheduled_and_expired_states(c):
    future = _live(c, name="Future", starts_at=_iso(days=2), ends_at=_iso(days=5))
    assert future["state"] == "scheduled"
    assert future["id"] not in [b["campaign_id"] for b in c.get("/api/promotions/live").json()["banners"]]
    # once its end date passes, a published campaign shows as expired and is not displayed (no job needed)
    _run(c, lambda: db.marketing_campaigns.update_one({"id": future["id"]}, {"$set": {"starts_at": _iso(days=-3), "ends_at": _iso(hours=-1)}}))
    assert c.get(f"/api/admin/marketing/campaigns/{future['id']}", headers=_hdr("adm")).json()["state"] == "expired"
    # an approved campaign whose end date has passed cannot be published
    cp = _create(c, name="Late")
    _act(c, cp["id"], "adm", "submit")
    _act(c, cp["id"], "adm2", "approve")
    _run(c, lambda: db.marketing_campaigns.update_one({"id": cp["id"]}, {"$set": {"ends_at": _iso(hours=-1)}}))
    assert _act(c, cp["id"], "adm", "publish").status_code == 409


def test_coupon_campaign_needs_finance_approval_and_unique_code(c):
    cp = _create(c, name="Coupon one", coupon=dict(COUPON, code="UNIQ-1"))
    _act(c, cp["id"], "adm", "submit")
    r = _act(c, cp["id"], "adm2", "approve")
    assert r.status_code == 403 and "finance" in r.json()["detail"]
    assert _act(c, cp["id"], "fin", "approve").status_code == 200
    # the same code cannot be approved for a second campaign while the first is approved / running
    cp2 = _create(c, name="Coupon two", coupon=dict(COUPON, code="UNIQ-1"))
    _act(c, cp2["id"], "adm", "submit")
    r = _act(c, cp2["id"], "sup", "approve")
    assert r.status_code == 409 and "already used" in r.json()["detail"]
    # ending the first frees the code
    assert _act(c, cp["id"], "adm", "end", reason="Replaced by a newer offer").status_code == 200
    assert _act(c, cp2["id"], "sup", "approve").status_code == 200


def test_concurrent_publish_and_approval(c):
    cp = _create(c, name="Race")
    _act(c, cp["id"], "adm", "submit")
    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(lambda who: _act(c, cp["id"], who, "approve").status_code, ["adm2", "sup", "adm2", "sup"]))
    assert codes.count(200) == 1 and set(codes) <= {200, 409}
    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(lambda _: _act(c, cp["id"], "adm", "publish").status_code, range(4)))
    assert codes.count(200) == 1
    hist = c.get(f"/api/admin/marketing/campaigns/{cp['id']}", headers=_hdr("adm")).json()["history"]
    assert [h["action"] for h in hist].count("publish") == 1 and [h["action"] for h in hist].count("approve") == 1


# ======================================================================================================= coupon engine
def _camp(cid, **over):
    base = {"id": cid, "status": "published", "starts_at": _iso(days=-1), "ends_at": _iso(days=1), "audience": "all",
            "categories": [], "product_ids": [], "min_order_paise": 0, "coupon": dict(COUPON, code=cid.upper())}
    cp = over.pop("coupon", {})
    base.update(over)
    base["coupon"].update(cp)
    return base


LINES = [{"product_id": "a", "category": "Sarees", "line_paise": 100000}, {"product_id": "b", "category": "Household Essentials", "line_paise": 20000}]


def test_coupon_eligibility_rules():
    ev = marketing_studio.evaluate
    ctx = {"first_order": True}
    r = ev([_camp("c1")], LINES, ctx)
    assert r["discount_paise"] == 12000 and r["final_paise"] == 108000 and r["redemption_enabled"] is False
    r = ev([_camp("c1", coupon={"max_discount_paise": 5000})], LINES, ctx)
    assert r["discount_paise"] == 5000                                         # percentage capped
    r = ev([_camp("c1", categories=["Household Essentials"])], LINES, ctx)
    assert r["discount_paise"] == 2000 and r["lines"][0]["discount_paise"] == 0 # only eligible items are discounted
    r = ev([_camp("c1", product_ids=["zzz"])], LINES, ctx)
    assert r["coupons"][0]["reason"] == "no_eligible_items"
    r = ev([_camp("c1", min_order_paise=200000)], LINES, ctx)
    assert r["coupons"][0]["reason"] == "below_minimum"
    r = ev([_camp("c1", audience="returning_customers")], LINES, ctx)
    assert r["coupons"][0]["reason"] == "audience"
    r = ev([_camp("c1", audience="new_customers")], LINES, {"first_order": False})
    assert r["coupons"][0]["reason"] == "audience"
    r = ev([_camp("c1", ends_at=_iso(hours=-1))], LINES, ctx)
    assert r["coupons"][0]["reason"] == "not_active"
    r = ev([_camp("c1", status="paused")], LINES, ctx)
    assert r["coupons"][0]["reason"] == "not_active"
    r = ev([_camp("c1")], LINES, {"first_order": True, "used_total": {"c1": 100}})
    assert r["coupons"][0]["reason"] == "limit_reached"
    r = ev([_camp("c1")], LINES, {"first_order": True, "used_by_customer": {"c1": 1}})
    assert r["coupons"][0]["reason"] == "customer_limit_reached"
    r = ev([_camp("c1", coupon={"kind": "flat", "percent": None, "flat_paise": 500000})], LINES, ctx)
    assert r["discount_paise"] == 120000 and r["final_paise"] == 0            # a flat amount never exceeds what is payable


def test_coupon_stacking():
    ev = marketing_studio.evaluate
    ctx = {"first_order": True}
    r = ev([_camp("s1"), _camp("s2")], LINES, ctx)                           # neither allows stacking
    assert r["coupons"][0]["eligible"] and r["coupons"][1]["reason"] == "does_not_stack" and r["discount_paise"] == 12000
    r = ev([_camp("s1", coupon={"stackable": True}), _camp("s2")], LINES, ctx)  # the second does not allow it
    assert r["coupons"][1]["reason"] == "does_not_stack"
    r = ev([_camp("s1"), _camp("s2", coupon={"stackable": True})], LINES, ctx)  # the first does not allow it
    assert r["coupons"][1]["reason"] == "does_not_stack"
    r = ev([_camp("s1", coupon={"stackable": True, "percent": 50, "max_discount_paise": 10**9}),
            _camp("s2", coupon={"stackable": True, "percent": 50, "max_discount_paise": 10**9})], LINES, ctx)
    assert all(x["eligible"] for x in r["coupons"])
    assert r["discount_paise"] == 60000 + 30000 and r["final_paise"] == 30000  # the second applies to what is still payable
    r = ev([_camp("s1", coupon={"stackable": True}), _camp("s1", coupon={"stackable": True})], LINES, ctx)
    assert r["coupons"][1]["reason"] == "duplicate"


def test_customer_quote_and_admin_preview(c):
    cp = _live(c, approver="fin", name="Quote", coupon=dict(COUPON, code="QUOTE10"), categories=["Sarees"])
    r = c.post("/api/promotions/quote", json={"items": [{"product_id": S["pA"], "quantity": 1}, {"product_id": S["pB"], "quantity": 1}],
                                              "codes": ["quote10", "NOPE1"]}, headers=_hdr("cust6"))
    assert r.status_code == 200, r.text
    q = r.json()
    assert q["items_total_paise"] == 105000 + 21000
    assert q["coupons"][0]["eligible"] and q["coupons"][0]["discount_paise"] == 10500 and q["final_paise"] == 126000 - 10500
    assert q["coupons"][0]["terms"]["refund_rule"] and "Cannot be combined" in q["coupons"][0]["terms"]["coupon"]
    assert q["coupons"][1]["reason"] == "not_found" and q["redemption_enabled"] is False and "OD-P08-02" in q["redemption_note"]
    assert c.post("/api/promotions/quote", json={"items": [{"product_id": S["pA"], "quantity": 1}], "codes": ["X"]}).status_code == 401
    # admin preview ignores status and dates, and says so
    draft = _create(c, name="Preview", coupon=dict(COUPON, code="PREV10"))
    r = c.post(f"/api/admin/marketing/campaigns/{draft['id']}/preview-quote",
               json={"items": [{"product_id": S["pA"], "quantity": 2}], "first_order": True}, headers=_hdr("support"))
    assert r.status_code == 200 and r.json()["discount_paise"] == 20000 and "ignored" in r.json()["note"]
    assert cp["id"]


def _usage(c, key):
    return (_run(c, lambda: db.coupon_usage.find_one({"_id": key})) or {}).get("used", 0)


def test_usage_ledger_holds_are_concurrency_safe_and_idempotent(c):
    camp = {"id": "lim-" + new_id()[:6], "coupon": dict(COUPON, total_limit=5, per_customer_limit=2)}
    custs = [f"cust-{i}" for i in range(20)]
    with ThreadPoolExecutor(10) as ex:
        res = list(ex.map(lambda i: _run(c, lambda: marketing_studio.hold_redemption(camp, custs[i], f"o{i}")), range(20)))
    assert res.count("held") == 5 and res.count("limit_reached") == 15
    assert _usage(c, camp["id"]) == 5
    # a retry for the same order does not take a second slot
    winner = res.index("held")
    assert _run(c, lambda: marketing_studio.hold_redemption(camp, custs[winner], f"o{winner}")) == "held"
    assert _usage(c, camp["id"]) == 5
    # release (order cancelled / payment failed) is idempotent and frees exactly one slot
    assert _run(c, lambda: marketing_studio.release_redemption(camp["id"], f"o{winner}", "order cancelled")) is True
    assert _run(c, lambda: marketing_studio.release_redemption(camp["id"], f"o{winner}", "order cancelled")) is False
    assert _usage(c, camp["id"]) == 4
    # the per-customer limit holds under concurrency too
    camp2 = {"id": "pc-" + new_id()[:6], "coupon": dict(COUPON, total_limit=100, per_customer_limit=2)}
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda i: _run(c, lambda: marketing_studio.hold_redemption(camp2, "same", f"x{i}")), range(8)))
    assert res.count("held") == 2 and res.count("customer_limit_reached") == 6


def test_coupon_is_used_only_when_the_order_completes(c):
    camp = {"id": "use-" + new_id()[:6], "coupon": dict(COUPON, total_limit=2, per_customer_limit=1)}
    past = datetime.now(timezone.utc) - timedelta(hours=3)
    # an abandoned checkout: the hold lapses and the next sweep gives the slot back (the coupon was never used)
    assert _run(c, lambda: marketing_studio.hold_redemption(camp, "a", "oa", now=past)) == "held"
    assert _usage(c, camp["id"]) == 1
    assert _run(c, lambda: marketing_studio.sweep_expired_holds(camp["id"])) == 1
    assert _run(c, lambda: marketing_studio.sweep_expired_holds(camp["id"])) == 0           # given back exactly once
    assert _usage(c, camp["id"]) == 0
    assert _run(c, lambda: marketing_studio.hold_redemption(camp, "b", "ob")) == "held"
    assert _usage(c, camp["id"]) == 1
    rec = _run(c, lambda: db.coupon_redemptions.find_one({"_id": f"{camp['id']}:oa"}))
    assert rec["status"] == "expired"
    # the completed order's use becomes a redemption, once
    assert _run(c, lambda: marketing_studio.confirm_redemption(camp, "ob")) == "redeemed"
    assert _run(c, lambda: marketing_studio.confirm_redemption(camp, "ob")) == "redeemed"
    assert _usage(c, camp["id"]) == 1
    # a redeemed use is never given back by the ledger (what a refund does to it is OD-P08-02)
    assert _run(c, lambda: marketing_studio.release_redemption(camp["id"], "ob", "refund")) is False
    # a late confirmation of a lapsed hold succeeds only if a slot is still free ...
    assert _run(c, lambda: marketing_studio.confirm_redemption(camp, "oa")) == "redeemed"
    assert _usage(c, camp["id"]) == 2
    assert _run(c, lambda: db.coupon_redemptions.find_one({"_id": f"{camp['id']}:oa"}))["late_confirm"] is True
    # ... and never beyond the limit (a new checkout sweeps lapsed holds before it takes a slot)
    camp1 = {"id": "late-" + new_id()[:6], "coupon": dict(COUPON, total_limit=1, per_customer_limit=1)}
    assert _run(c, lambda: marketing_studio.hold_redemption(camp1, "a", "o1", now=past)) == "held"
    assert _run(c, lambda: marketing_studio.hold_redemption(camp1, "b", "o2")) == "held"          # the lapsed slot was swept first
    assert _run(c, lambda: marketing_studio.confirm_redemption(camp1, "o1")) == "limit_reached"
    assert _run(c, lambda: marketing_studio.confirm_redemption(camp1, "nope")) == "not_held"
    assert _usage(c, camp1["id"]) == 1


def test_single_use_coupon(c):
    """Founder direction 2026-12-10: a single-use coupon can be used ONCE PER CUSTOMER (the total limit is set separately).
    Concurrency-safe per customer and in total; quoting or entering the code never uses it; only completion does."""
    h = _hdr("adm")
    r = c.post("/api/admin/marketing/campaigns", json=_body(coupon=dict(COUPON, code="ONCE-BAD", single_use=True, total_limit=5, per_customer_limit=2)), headers=h)
    assert r.status_code == 400 and "single-use" in r.json()["detail"] and "each customer" in r.json()["detail"]
    cp = _live(c, approver="fin", name="Single use", coupon=dict(COUPON, code="ONCE-1", single_use=True, total_limit=3, per_customer_limit=1))
    terms = c.get(f"/api/admin/marketing/campaigns/{cp['id']}/preview", headers=h).json()["coupon_terms"]
    assert "Single use" in terms and "each customer can use it once" in terms
    # quoting and entering the code use nothing
    for who in ("cust", "cust2", "cust3"):
        q = c.post("/api/promotions/quote", json={"items": [{"product_id": S["pA"], "quantity": 1}], "codes": ["once-1"]}, headers=_hdr(who)).json()
        assert q["coupons"][0]["eligible"] is True and q["redemption_enabled"] is False
    assert _usage(c, cp["id"]) == 0
    # ten checkouts at once by the SAME customer: exactly one can hold it
    with ThreadPoolExecutor(10) as ex:
        res = list(ex.map(lambda i: _run(c, lambda: marketing_studio.hold_redemption(cp, "buyer-a", f"so{i}")), range(10)))
    assert res.count("held") == 1 and res.count("customer_limit_reached") == 9
    winner = res.index("held")
    assert _run(c, lambda: marketing_studio.confirm_redemption(cp, f"so{winner}")) == "redeemed"
    assert _run(c, lambda: marketing_studio.hold_redemption(cp, "buyer-a", "so-again")) == "customer_limit_reached"
    assert _usage(c, cp["id"]) == 1
    # other customers may each use it once, until the total limit (3) is reached - also under concurrency
    with ThreadPoolExecutor(10) as ex:
        res = list(ex.map(lambda i: _run(c, lambda: marketing_studio.hold_redemption(cp, f"buyer-{i}", f"sx{i}")), range(10)))
    assert res.count("held") == 2 and res.count("limit_reached") == 8
    assert _usage(c, cp["id"]) == 3
    assert _run(c, lambda: marketing_studio.hold_redemption(cp, "late-buyer", "so-late")) == "limit_reached"
    q = c.post("/api/promotions/quote", json={"items": [{"product_id": S["pA"], "quantity": 1}], "codes": ["ONCE-1"]}, headers=_hdr("cust4")).json()
    assert q["coupons"][0]["reason"] == "limit_reached"


def test_paused_expired_and_exhausted_coupons_are_refused(c):
    cp = _live(c, approver="fin", name="Refusals", coupon=dict(COUPON, code="STATE-1", total_limit=3))
    quote = lambda: c.post("/api/promotions/quote", json={"items": [{"product_id": S["pA"], "quantity": 1}], "codes": ["STATE-1"]},  # noqa: E731
                           headers=_hdr("cust5")).json()["coupons"][0]
    assert quote()["eligible"] is True
    assert _act(c, cp["id"], "adm", "pause", reason="Stock check before the weekend").status_code == 200
    assert quote()["reason"] == "not_active"
    assert _act(c, cp["id"], "adm", "resume").status_code == 200
    _run(c, lambda: db.marketing_campaigns.update_one({"id": cp["id"]}, {"$set": {"ends_at": _iso(hours=-1)}}))
    assert quote()["reason"] == "not_active"                                                    # expired
    _run(c, lambda: db.marketing_campaigns.update_one({"id": cp["id"]}, {"$set": {"ends_at": _iso(days=5)}}))
    _run(c, lambda: db.coupon_usage.update_one({"_id": cp["id"]}, {"$set": {"used": 3}}, upsert=True))
    assert quote()["reason"] == "limit_reached"                                                 # exhausted
    assert _act(c, cp["id"], "adm", "end", reason="Offer period is complete").status_code == 200
    assert quote()["reason"] == "not_found"


def test_coupon_checkout_is_disabled_and_changes_nothing(c):
    assert marketing_studio.COUPON_CHECKOUT_ENABLED is False
    cp = _live(c, approver="fin", name="Checkout off", coupon=dict(COUPON, code="NOCHK-1"))
    _reset_attr(c, "cust3")
    token = _tok(c, "hg", S["pB"])
    counts = lambda: _run(c, lambda: _counts())        # noqa: E731

    async def _counts():
        return (await db.orders.count_documents({"user_id": S["cust3"]["id"]}), await db.coupon_redemptions.count_documents({}),
                await db.coupon_usage.count_documents({"_id": {"$regex": "^" + cp["id"]}}),
                await db.customer_attributions.count_documents({"customer_id": S["cust3"]["id"]}), await db.commissions.count_documents({}))
    before = counts()
    for extra in ({"coupon_code": "NOCHK-1"}, {"coupon_codes": ["nochk-1"]}, {"coupon_code": "NOCHK-1", "attribution_token": token}):
        r = c.post("/api/orders", json={"items": [{"product_id": S["pA"], "quantity": 1}], "address": ADDR, "payment_method": "cod", **extra},
                   headers=_hdr("cust3"))
        assert r.status_code == 409 and "cannot be used at checkout" in r.json()["detail"]
    # nothing was ordered, held, used, attributed or paid - not even the referral token sent with the refused order
    assert counts() == before
    # without the coupon the same customer orders normally at the normal price (and the referral then counts)
    o = _order(c, "cust3", attribution_token=token)
    assert o["seller_user_id"] == S["hg"]["id"] and o["total"] == 1050.0 and "coupon" not in o


# ============================================================================================ consent and promo messages
def test_marketing_consent_and_message_separation(c):
    cp = _live(c, name="Message", banner=None, message={"title": "Weekend picks", "body": "New sarees are in. Take a look."})
    notif_before = _run(c, lambda: db.notifications.count_documents({}))
    r = c.get("/api/promotions/inbox", headers=_hdr("cust2")).json()
    assert r == {"opted_in": False, "messages": []}                           # default: not opted in
    assert c.get("/api/me/marketing-consent", headers=_hdr("cust2")).json()["opt_in"] is False
    assert c.put("/api/me/marketing-consent", json={"opt_in": True}, headers=_hdr("cust2")).status_code == 200
    msgs = c.get("/api/promotions/inbox", headers=_hdr("cust2")).json()["messages"]
    assert [m["campaign_id"] for m in msgs if m["campaign_id"] == cp["id"]] and msgs[0]["terms"]["refund_rule"]
    assert c.put("/api/me/marketing-consent", json={"opt_in": False}, headers=_hdr("cust2")).status_code == 200
    assert c.get("/api/promotions/inbox", headers=_hdr("cust2")).json()["messages"] == []
    # nothing was written to the service-notification stream; consent evidence is kept
    assert _run(c, lambda: db.notifications.count_documents({})) == notif_before
    ev = _run(c, lambda: db.marketing_consents.find({"subject_user_id": S["cust2"]["id"]}).sort("_id", 1).to_list(None))
    assert [e["granted"] for e in ev] == [True, False]


# =================================================================================================== campaign reporting
def test_campaign_performance_labels_and_attribution(c):
    cp = _live(c, name="Measured")
    cid = cp["id"]
    for kind, visitor in (("view", "visitor-aaaa1"), ("view", "visitor-aaaa1"), ("view", "visitor-bbbb2"), ("click", "visitor-aaaa1")):
        assert c.post(f"/api/promotions/{cid}/event", json={"kind": kind, "visitor": visitor}).json()["recorded"] is True
    assert c.post(f"/api/promotions/{cid}/event", json={"kind": "view", "visitor": "visitor-cccc3"},
                  headers={"User-Agent": "facebookexternalhit/1.1"}).json()["recorded"] is False
    o = _order(c, "cust3", campaign_ref=cid)
    assert o["marketing"]["campaign_id"] == cid
    o2 = _order(c, "cust3", pid=S["pB"], campaign_ref="not-a-campaign")
    assert "campaign_id" not in (o2.get("marketing") or {})
    m = {x["key"]: x for x in c.get(f"/api/admin/marketing/campaigns/{cid}/performance", headers=_hdr("support")).json()["metrics"]}
    assert m["views"]["value"] == 2 and m["views"]["quality"] == "estimate"
    assert m["clicks"]["value"] == 1 and m["clicks"]["quality"] == "measured"
    assert m["redemptions"]["value"] is None and m["redemptions"]["quality"] == "unavailable"
    assert m["attributed_orders"]["value"] == 1 and m["attributed_paid_orders"]["value"] == 0
    _pay(c, o)
    m = {x["key"]: x for x in c.get(f"/api/admin/marketing/campaigns/{cid}/performance", headers=_hdr("adm")).json()["metrics"]}
    assert m["attributed_paid_orders"]["value"] == 1 and m["attributed_value_paise"]["value"] == 105000
    stored = _run(c, lambda: db.campaign_events.find_one({"campaign_id": cid}))
    assert set(stored) == {"_id", "campaign_id", "kind", "ist_day", "at"}       # no IP, user agent or visitor id stored


# ======================================================================================================= links and visits
def test_links_idempotent_and_concurrent(c):
    with ThreadPoolExecutor(6) as ex:
        codes = list(ex.map(lambda _: c.post("/api/homegenie/links", json={"product_id": S["pB"]}, headers=_hdr("hg2")).json()["link"]["code"],
                            range(6)))
    assert len(set(codes)) == 1 and homegenie_sharing.is_code(codes[0])
    assert _run(c, lambda: db.hg_links.count_documents({"owner_user_id": S["hg2"]["id"], "product_id": S["pB"]})) == 1
    assert S["hg2"]["distributor_id"] not in codes[0]                         # the member id is not exposed in the link
    other = _link(c, "hg", S["pB"])
    assert other != codes[0]                                                    # unique per HomeGenie and product
    r = c.post("/api/homegenie/links", json={"product_id": "missing"}, headers=_hdr("hg"))
    assert r.status_code == 404
    cat = c.get("/api/homegenie/catalogue", headers=_hdr("hg2")).json()
    row = next(i for i in cat["items"] if i["id"] == S["pB"])
    assert row["link"]["code"] == codes[0] and row["earning_estimate_paise"] == 2000 and cat["can_share"] is True   # 10 % of 200.00 pre-GST


def test_visit_tracking_privacy_and_self_visits(c):
    code = _link(c, "hg2", S["pA"])
    for v in ("browser-one-1", "browser-one-1", "browser-two-2"):
        r = c.post(f"/api/marketing/visit/{code}", json={"visitor": v}).json()
        assert {k: r[k] for k in ("valid", "self", "product_id", "code")} == {"valid": True, "self": False, "product_id": S["pA"], "code": code}
        assert homegenie_sharing.read_token(r["referral"]["token"])["code"] == code
        assert set(r["referral"]) == {"token", "expires_at", "expires_ms"}
    r = c.post(f"/api/marketing/visit/{code}", json={"visitor": "browser-own-9"}, headers=_hdr("hg2"))
    assert r.json()["self"] is True and r.json()["referral"] is None
    c.post(f"/api/marketing/visit/{code}", json={"visitor": "browser-bot"}, headers={"User-Agent": "WhatsApp/2.23"})
    docs = _run(c, lambda: db.hg_link_visits.find({"code": code}).to_list(None))
    assert len(docs) == 2
    assert all(set(d) == {"_id", "code", "owner_user_id", "product_id", "ist_day", "at"} for d in docs)
    assert c.post("/api/marketing/visit/AAAAAAAAAA", json={}).json() == {"valid": False, "reason": "unknown"}
    assert c.post("/api/marketing/visit/bad", json={}).json()["valid"] is False


# ============================================================ attribution: purchase winner (founder 2026-12-10, replaces OD-P08-01)
def test_rule_in_force_is_the_purchase_winner_with_15_day_link_windows(c):
    a = c.get("/api/admin/marketing/attribution", headers=_hdr("support")).json()
    assert a["policy"] == {"model": "purchase_winner", "window_days": 15, "decision": homegenie_sharing.DECISION}
    assert "OD-P08-01" in a["change_note"] and "founder" in a["change_note"]
    text = c.get("/api/homegenie/links", headers=_hdr("hg")).json()["policy"]["text"]
    assert "FIRST paid purchase" in text and "15 days" in text and "never replaces the winner" in text
    for stale in ("30 days", "first HomeGenie link", "one order", "first link opened"):
        assert stale not in text
    assert homegenie_sharing.ATTRIBUTION_WINDOW == timedelta(days=15)


def test_tokens_are_signed_and_bare_codes_never_attribute(c):
    _reset_attr(c, "cust2")
    code = _link(c, "hg", S["pA"])
    token = _visit(c, code)["referral"]["token"]
    raw, sig = token.split(".")
    for bad in (raw + "." + ("0" * 32), raw[:-2] + "AA." + sig, "x", "", "a.b.c",
                homegenie_sharing.issue_token(code=code, at=datetime.now(timezone.utc) + timedelta(hours=1))):   # from the future
        assert _claim(c, "cust2", bad)["status"] in ("invalid", "none")
    # a token signed with another key is refused
    import hmac as _h, hashlib as _hl
    forged = raw + "." + _h.new(b"another-key", raw.encode(), _hl.sha256).hexdigest()[:32]
    assert _claim(c, "cust2", forged)["status"] == "invalid"
    # bare codes (older app versions, hand-made requests) are ignored: their click time is unknown
    o = _order(c, "cust2", share_link_code=code, seller_ref=S["hg"]["distributor_id"])
    assert o["seller_user_id"] is None and "marketing" not in o
    assert _records(c, "cust2") == []


def test_the_first_paid_purchase_through_a_link_decides_the_winner_on_any_device(c):
    _reset_attr(c, "cust5")
    a, b = _tok(c, "hg", S["pA"]), _tok(c, "hg2", S["pA"])                 # hg's link opened first, then hg2's
    first = _claim(c, "cust5", a)
    assert first["status"] == "recorded" and set(first) == {"status", "counts_until"}   # no HomeGenie identity in the answer
    assert _claim(c, "cust5", b)["status"] == "recorded"                    # every valid opening is recorded
    assert _claim(c, "cust5", a)["status"] == "already_recorded"            # a retry changes nothing
    assert _winner(c, "cust5") is None                                       # opening links awards nobody
    # another device, no token: the purchase is made through the most recently opened link that still counts (hg2's)
    o1 = _order(c, "cust5", pid=S["pB"])
    assert o1["seller_user_id"] == S["hg2"]["id"] and o1["marketing"]["basis"] == "candidate"
    assert o1["marketing"]["product_id"] == S["pA"] and o1["items"][0]["product_id"] == S["pB"]   # cross-product purchase counts
    assert _winner(c, "cust5") is None                                       # placing an order decides nothing until it is paid
    _pay(c, o1)
    w = _winner(c, "cust5")
    assert w["hg_user_id"] == S["hg2"]["id"] and w["order_id"] == o1["id"]
    # afterwards a link from another HomeGenie never replaces the winner, on the order or at sign-in
    assert _claim(c, "cust5", _tok(c, "hg", S["pC"]))["status"] == "has_winner"
    o2 = _order(c, "cust5", pid=S["pC"], attribution_token=a)
    assert o2["seller_user_id"] == S["hg2"]["id"] and o2["marketing"]["basis"] == "winner"
    ops = _openings(c, "cust5")
    assert len(ops) == 2 and {x["hg_user_id"] for x in ops} == {S["hg"]["id"], S["hg2"]["id"]} and {x["via"] for x in ops} == {"login"}
    assert next(x for x in ops if x["hg_user_id"] == S["hg2"]["id"])["order_ids"] == [o1["id"]]


def test_window_is_exactly_15_days_from_the_click_and_never_moves(c):
    _reset_attr(c, "cust6")
    code = _link(c, "hg2", S["pA"])
    CLOCK["now"] = T0
    token = _visit(c, code)["referral"]["token"]
    CLOCK["now"] = T0 + timedelta(days=10)                                  # signs in 10 days later
    r = _claim(c, "cust6", token)
    assert r == {"status": "recorded", "counts_until": "2027-01-15T18:30:00.000000+00:00"}   # click + 15 days, not sign-in + 15
    assert _openings(c, "cust6")[0]["opened_at"] == "2026-12-31T18:30:00.000000+00:00"
    CLOCK["now"] = T0 + timedelta(days=15) - timedelta(seconds=1)           # the last second inside the window
    inside = _order(c, "cust6", pid=S["pA"])
    assert inside["seller_user_id"] == S["hg2"]["id"]
    CLOCK["now"] = T0 + timedelta(days=15)                                  # exactly 15 days: outside
    outside = _order(c, "cust6", pid=S["pA"])
    assert outside["seller_user_id"] is None and "marketing" not in outside
    assert _claim(c, "cust6", token)["status"] == "expired"                 # the old token cannot restart it
    _pay(c, outside)                                                         # paid first: no link, no winner, no commission
    assert _winner(c, "cust6") is None
    _pay(c, inside)                                                          # placed inside the window: this purchase wins
    assert _winner(c, "cust6")["hg_user_id"] == S["hg2"]["id"]
    comm = _run(c, lambda: db.commissions.find({"order_id": {"$in": [inside["id"], outside["id"]]}}).to_list(None))
    assert [(x["order_id"], x["type"], x["user_id"], x["amount_paise"]) for x in comm] == \
        [(inside["id"], "HG_LINK_COMMISSION", S["hg2"]["id"], 10000)]       # 10 % of the 1000.00 pre-GST price


def test_a_later_link_never_resets_the_window_of_an_earlier_one(c):
    _reset_attr(c, "cust4")
    a, b = _link(c, "hg", S["pB"]), _link(c, "hg2", S["pB"])
    CLOCK["now"] = T0
    first = _visit(c, a)["referral"]["token"]
    assert _claim(c, "cust4", first)["counts_until"] == "2027-01-15T18:30:00.000000+00:00"
    CLOCK["now"] = T0 + timedelta(days=5)
    assert _claim(c, "cust4", _visit(c, b)["referral"]["token"])["counts_until"] == "2027-01-20T18:30:00.000000+00:00"
    windows = {x["hg_user_id"]: x["expires_at"] for x in _openings(c, "cust4")}
    assert windows[S["hg"]["id"]] == "2027-01-15T18:30:00.000000+00:00"    # the earlier window did not move
    assert _order(c, "cust4", pid=S["pB"])["seller_user_id"] == S["hg2"]["id"]    # unpaid: decides nothing
    CLOCK["now"] = T0 + timedelta(days=15, hours=1)                         # hg's window is over, hg2's still counts
    assert _claim(c, "cust4", first)["status"] == "expired"
    assert _order(c, "cust4", pid=S["pB"], attribution_token=first)["seller_user_id"] == S["hg2"]["id"]
    CLOCK["now"] = T0 + timedelta(days=20)                                  # both windows are over
    assert _order(c, "cust4", pid=S["pB"])["seller_user_id"] is None
    CLOCK["now"] = T0 + timedelta(days=21)
    assert _claim(c, "cust4", _visit(c, a)["referral"]["token"])["status"] == "recorded"   # opening a link again counts afresh
    assert _order(c, "cust4", pid=S["pB"])["seller_user_id"] == S["hg"]["id"]
    assert _winner(c, "cust4") is None and len(_openings(c, "cust4")) == 3


def test_inactive_homegenie_does_not_pass_the_attribution_on(c):
    _reset_attr(c, "cust4")
    won = _pay(c, _order(c, "cust4", pid=S["pA"], attribution_token=_tok(c, "hg", S["pA"])))
    assert _winner(c, "cust4")["hg_user_id"] == S["hg"]["id"] and won["seller_user_id"] == S["hg"]["id"]
    _run(c, lambda: db.users.update_one({"id": S["hg"]["id"]}, {"$set": {"status": "red"}}))
    try:
        o = _order(c, "cust4", pid=S["pC"], attribution_token=_tok(c, "hg2", S["pC"]))
        assert o["seller_user_id"] is None and o["marketing"]["not_earning"] == "homegenie_not_active"   # nobody earns
        assert o["marketing"]["basis"] == "winner"
        paid = _pay(c, o)
        assert paid["seller_user_id"] is None
        assert _run(c, lambda: db.commissions.count_documents({"order_id": o["id"]})) == 0
        assert _winner(c, "cust4")["hg_user_id"] == S["hg"]["id"]                                       # never passed on
        # a link of an inactive HomeGenie is not a valid referral: no token is issued for it
        assert _visit(c, _link(c, "hg2", S["pB"]))["referral"] is not None
        assert c.post("/api/marketing/ref-visit", json={"ref": S["hgred"]["distributor_id"]}).json()["referral"] is None
    finally:
        _run(c, lambda: db.users.update_one({"id": S["hg"]["id"]}, {"$set": {"status": "green"}}))
    assert _order(c, "cust4", pid=S["pC"])["seller_user_id"] == S["hg"]["id"]   # active again: the winner earns again


def test_self_referral_never_creates_an_attribution(c):
    code = _link(c, "hg2", S["pC"])
    assert _visit(c, code, who="hg2") == {"valid": True, "self": True, "product_id": S["pC"], "code": code, "referral": None}
    anon = _visit(c, code)["referral"]["token"]                              # opened while signed out
    _run(c, lambda: db.customer_attributions.delete_many({"customer_id": S["hg2"]["id"]}))
    assert _claim(c, "hg2", anon)["status"] == "self"
    o = _order(c, "hg2", pid=S["pC"], attribution_token=anon)
    assert o["seller_user_id"] is None
    assert _run(c, lambda: db.customer_attributions.count_documents({"customer_id": S["hg2"]["id"]})) == 0
    r = c.post("/api/marketing/ref-visit", json={"ref": S["hg2"]["distributor_id"]}, headers=_hdr("hg2")).json()
    assert r == {"valid": True, "self": True, "referral": None}


def test_revoked_unknown_and_malformed_links(c):
    _reset_attr(c, "cust2")
    code = _link(c, "hg", S["pC"])
    token = _visit(c, code)["referral"]["token"]
    r = c.post(f"/api/admin/marketing/links/{code}/revoke", json={"reason": "short"}, headers=_hdr("adm"))
    assert r.status_code == 400
    assert c.post(f"/api/admin/marketing/links/{code}/revoke", json={"reason": WHY}, headers=_hdr("adm")).status_code == 200
    assert c.post(f"/api/marketing/visit/{code}", json={}).json() == {"valid": False, "reason": "revoked"}
    assert _claim(c, "cust2", token)["status"] == "revoked"                  # opened before it was revoked: still not honoured
    assert _order(c, "cust2", pid=S["pC"], attribution_token=token)["seller_user_id"] is None
    assert c.post("/api/marketing/ref-visit", json={"ref": "HG999999"}).json() == {"valid": False, "reason": "unknown"}
    assert c.post("/api/marketing/ref-visit", json={"ref": "hg1 ; drop"}).json() == {"valid": False, "reason": "unknown"}
    assert c.post("/api/marketing/ref-visit", json={"ref": ""}).status_code == 422


def test_legacy_ref_link_parity(c):
    _reset_attr(c, "cust")
    r = c.post("/api/marketing/ref-visit", json={"ref": S["hg"]["distributor_id"].lower()}).json()
    assert r["valid"] is True and r["self"] is False and r["referral"]["token"]
    o = _order(c, "cust", pid=S["pB"], attribution_token=r["referral"]["token"])
    assert o["seller_user_id"] == S["hg"]["id"] and o["marketing"]["source"] == "legacy_ref" and "link_code" not in o["marketing"]
    ops = _openings(c, "cust")
    assert len(ops) == 1 and ops[0]["via"] == "order" and ops[0]["source"] == "legacy_ref"   # saved to the account with the order


def test_concurrent_claims_orders_and_payments_create_one_winner(c):
    _reset_attr(c, "cust3")
    a, b = _tok(c, "hg", S["pA"]), _tok(c, "hg2", S["pA"])
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda i: _claim(c, "cust3", a if i % 2 else b)["status"], range(8)))
    assert set(res) <= {"recorded", "already_recorded"} and res.count("recorded") == 2
    assert len(_openings(c, "cust3")) == 2 and _winner(c, "cust3") is None   # one record per opening, and nobody has won
    # concurrent first orders, each carrying a different token, then paid at the same moment: exactly one winner, and every
    # one of those orders ends up with that winner's 10 % and nobody else's
    items = [S["pA"], S["pB"], S["pC"], S["pA"]]
    toks = [a, b, a, b]
    with ThreadPoolExecutor(4) as ex:
        orders = list(ex.map(lambda i: c.post("/api/orders", json={"items": [{"product_id": items[i], "quantity": i + 1}], "address": ADDR,
                                                                  "payment_method": "online", "attribution_token": toks[i]},
                                              headers=_hdr("cust3")).json(), range(4)))
    assert len(_openings(c, "cust3")) == 2                                    # the same openings, not new ones
    paid = _pay_all(c, orders)
    w = _winner(c, "cust3")
    assert w["hg_user_id"] in (S["hg"]["id"], S["hg2"]["id"]) and w["order_id"] in [o["id"] for o in orders]
    assert {o["seller_user_id"] for o in paid} == {w["hg_user_id"]}
    comms = _run(c, lambda: db.commissions.find({"order_id": {"$in": [o["id"] for o in orders]}}).to_list(None))
    assert len(comms) == 4 and {(x["type"], x["user_id"]) for x in comms} == {("HG_LINK_COMMISSION", w["hg_user_id"])}


# ================================================================================== commission, refunds and earnings view
def test_commission_once_and_reversed_on_refund(c):
    _reset_attr(c, "cust2")
    code = _link(c, "hg2", S["pB"])
    o = _order(c, "cust2", attribution_token=_visit(c, code)["referral"]["token"])
    paid = _pay(c, o)
    _run(c, lambda: shop_routes._process_paid_order("cs_" + o["id"][:12]))          # a duplicate payment notification
    from commission import distribute_sale_commissions
    _run(c, lambda: distribute_sale_commissions(paid, {"id": paid["user_id"]}))         # and a direct retry
    comms = _run(c, lambda: db.commissions.find({"order_id": o["id"]}).to_list(None))
    assert [(x["type"], x["user_id"], x["amount_paise"]) for x in comms] == [("HG_LINK_COMMISSION", S["hg2"]["id"], 10000)]  # 10 % of 1000.00
    links = {lk["code"]: lk for lk in c.get("/api/homegenie/links", headers=_hdr("hg2")).json()["links"]}
    assert links[code]["orders_paid"] == 1 and links[code]["pending_paise"] == 10000
    # refund: reversed once, a retry of the same refund changes nothing
    r1 = _run(c, lambda: shop_routes.reverse_order_financials(o["id"], reference="p08-refund", reason="test refund"))
    r2 = _run(c, lambda: shop_routes.reverse_order_financials(o["id"], reference="p08-refund", reason="test refund"))
    assert r1["reversed"] == 1 and r2.get("duplicate") is True
    cm = _run(c, lambda: db.commissions.find_one({"order_id": o["id"], "type": "HG_LINK_COMMISSION"}))
    assert cm["status"] == "REVERSED" and cm["reversed_paise"] == 10000
    links = {lk["code"]: lk for lk in c.get("/api/homegenie/links", headers=_hdr("hg2")).json()["links"]}
    assert links[code]["reversed_paise"] == 10000 and links[code]["pending_paise"] == 0
    e = c.get("/api/homegenie/earnings", headers=_hdr("hg2")).json()
    assert e["via_tracked_links"]["reversed_paise"] >= 10000 and e["referral"]["reversed_paise"] >= 10000
    # the refund reverses this order's commission only; the winner is unchanged and the next order still counts for them
    # (existing refund / reversal rules, nothing re-opened or moved - owner decision recorded as OD-ATTR-03)
    assert _winner(c, "cust2")["hg_user_id"] == S["hg2"]["id"]
    assert _order(c, "cust2", pid=S["pC"])["seller_user_id"] == S["hg2"]["id"]


def test_hg_views_never_expose_customer_identity(c):
    _reset_attr(c, "cust")
    _order(c, "cust", attribution_token=_tok(c, "hg2", S["pA"]))
    for path in ("/api/homegenie/links", "/api/homegenie/earnings", "/api/homegenie/catalogue"):
        body = c.get(path, headers=_hdr("hg2")).text
        for k in ("cust", "cust2", "cust3", "cust4", "cust5", "cust6"):
            assert S[k]["mobile"] not in body and S[k]["email"] not in body and S[k]["id"] not in body
        assert ADDR["full_name"] not in body and ADDR["mobile"] not in body


# =========================================================================================================== demo isolation
def test_demo_items_are_isolated(c, monkeypatch):
    async def seed():
        await db.marketing_demo_products.insert_one({"id": "demo-saree", "name": "Demo item - saree (not for sale)",
                                                     "category": "Sarees", "price": 0, "image": None, "demo": True})
    _run(c, seed)
    monkeypatch.setenv("MARKETING_DEMO_CATALOGUE", "1")
    # real products exist, so demo items are not shown
    assert all(not i["demo"] for i in c.get("/api/homegenie/catalogue", headers=_hdr("hg")).json()["items"])
    # with no real product (here: a search that only demo items could match is still real-only), they appear labelled
    hidden = _run(c, lambda: db.products.update_many({}, {"$set": {"is_active": False}}))
    try:
        cat = c.get("/api/homegenie/catalogue", headers=_hdr("hg")).json()
        assert cat["demo"] is True and cat["items"][0]["demo"] is True and cat["items"][0]["link"] is None
        r = c.post("/api/homegenie/links", json={"product_id": "demo-saree"}, headers=_hdr("hg")).json()
        assert r["demo"] is True and r["link"] is None
    finally:
        _run(c, lambda: db.products.update_many({}, {"$set": {"is_active": True}}))
    assert hidden.modified_count >= 3
    # a demo item can never be ordered, so it can never create stock, settlement, commission or customer-facing records
    r = c.post("/api/orders", json={"items": [{"product_id": "demo-saree", "quantity": 1}], "address": ADDR, "payment_method": "cod"},
               headers=_hdr("cust"))
    assert r.status_code == 400
    assert _run(c, lambda: db.products.count_documents({"id": {"$regex": "^demo-"}})) == 0
    assert _run(c, lambda: db.hg_links.count_documents({"product_id": {"$regex": "^demo-"}})) == 0
    monkeypatch.delenv("MARKETING_DEMO_CATALOGUE")
    _run(c, lambda: db.products.update_many({}, {"$set": {"is_active": True}}))
    assert c.get("/api/homegenie/catalogue?q=Demo", headers=_hdr("hg")).json()["items"] == []


# ================================================================ product-alignment work order (2026-12-10): HomeGenie sharing of promotions
def _share(c, cid, who, enabled, **kw):
    return c.post(f"/api/admin/marketing/campaigns/{cid}/sharing", json={"enabled": enabled, **kw}, headers=_hdr(who))


def _promos(c, who):
    return c.get("/api/homegenie/promotions", headers=_hdr(who)).json()


def test_homegenies_share_a_promotion_only_after_an_admin_publishes_it_and_allows_sharing(c):
    draft = _create(c, name="Share later")
    assert _share(c, draft["id"], "adm", True, reason="Good for festive sharing").status_code == 409        # not published
    cp = _live(c, name="Share me")
    assert cp["homegenie_sharing"] is False
    assert all(x["id"] != cp["id"] for x in _promos(c, "hg")["items"])                                     # published is not enough
    for who in ("hg", "cust", "hgred", "va"):
        assert _share(c, cp["id"], who, True, reason="Good for festive sharing").status_code == 403       # not an admin
    assert _share(c, cp["id"], "support", True, reason="Good for festive sharing").status_code == 403      # admin role without authority
    assert _share(c, cp["id"], "adm", True).status_code == 400                                              # a reason is required
    assert _share(c, cp["id"], "adm", True, reason="Good for festive sharing", version=cp["version"] + 1).status_code == 409   # stale
    r = _share(c, cp["id"], "adm", True, reason="Good for festive sharing", version=cp["version"])
    assert r.status_code == 200 and r.json()["homegenie_sharing"] is True
    assert r.json()["history"][-1]["action"] == "allow_sharing" and r.json()["history"][-1]["reason"] == "Good for festive sharing"
    assert _run(c, lambda: db.audit_logs.count_documents({"action": "marketing_campaign_allow_sharing", "entity_id": cp["id"]})) == 1
    item = next(x for x in _promos(c, "hg")["items"] if x["id"] == cp["id"])
    assert item["path"] == "/app/products?category=Sarees" and item["title"] == "Festive picks"
    assert set(item) == {"id", "name", "summary", "ends_at", "title", "subtitle", "image", "path", "eligibility"}  # no money, no people
    for who in ("hgred", "cust"):                                                                           # only ACTIVE HomeGenies
        d = _promos(c, who)
        assert d["can_share"] is False and d["items"] == []
    # paused: not offered; resumed: offered again (the permission stays); stopped: gone; ended: permission cleared
    assert _act(c, cp["id"], "adm", "pause", reason="Stock check before the weekend").status_code == 200
    assert all(x["id"] != cp["id"] for x in _promos(c, "hg")["items"])
    assert _act(c, cp["id"], "adm", "resume").status_code == 200
    assert any(x["id"] == cp["id"] for x in _promos(c, "hg")["items"])
    assert _share(c, cp["id"], "adm", False).status_code == 200
    assert all(x["id"] != cp["id"] for x in _promos(c, "hg")["items"])
    assert _share(c, cp["id"], "adm2", True, reason="Allowed again for the weekend").status_code == 200
    assert _act(c, cp["id"], "adm", "end", reason="Offer period is complete").status_code == 200
    assert _run(c, lambda: db.marketing_campaigns.find_one({"id": cp["id"]}))["homegenie_sharing"] is False
    assert all(x["id"] != cp["id"] for x in _promos(c, "hg")["items"])


def test_a_coupon_promotion_is_never_shared_while_coupons_cannot_be_used(c):
    cp = _live(c, approver="fin", name="Coupon share", coupon=dict(COUPON, code="SHARE-CP1"))
    r = _share(c, cp["id"], "sup", True, reason="Good for festive sharing")
    assert r.status_code == 409 and "cannot be used at checkout" in r.json()["detail"]
    assert r.json()["detail"].count("OD-P08-02") == 1
    # even if the flag were set outside the API, the HomeGenie list leaves it out
    _run(c, lambda: db.marketing_campaigns.update_one({"id": cp["id"]}, {"$set": {"homegenie_sharing": True}}))
    d = _promos(c, "hg")
    assert all(x["id"] != cp["id"] for x in d["items"]) and d["coupons_withheld"] >= 1
    view = c.get(f"/api/admin/marketing/campaigns/{cp['id']}", headers=_hdr("adm")).json()
    assert view["funding"]["status"] == "not_decided" and view["funding"]["commission_base"] == "pre_discount"
    _run(c, lambda: db.marketing_campaigns.update_one({"id": cp["id"]}, {"$set": {"homegenie_sharing": False}}))


def test_a_full_refund_gives_a_used_coupon_back_once_and_only_from_redeemed(c):
    """Founder direction (OD-P08-02 e), prepared in the ledger and not called by any order path while checkout is disabled."""
    cp = _live(c, approver="fin", name="Restore", coupon=dict(COUPON, code="RESTORE-1", total_limit=1, per_customer_limit=1))
    assert _run(c, lambda: marketing_studio.hold_redemption(cp, "rb-1", "ro-1")) == "held"
    assert _run(c, lambda: marketing_studio.restore_after_refund(cp["id"], "ro-1", "refund")) is False        # held: not a use yet
    assert _run(c, lambda: marketing_studio.confirm_redemption(cp, "ro-1")) == "redeemed"
    assert _usage(c, cp["id"]) == 1 and _usage(c, f"{cp['id']}:customer:rb-1") == 1
    assert _run(c, lambda: marketing_studio.release_redemption(cp["id"], "ro-1", "cancel")) is False         # release never touches a use
    with ThreadPoolExecutor(5) as ex:                                                                         # repeated / concurrent refunds
        res = list(ex.map(lambda _: _run(c, lambda: marketing_studio.restore_after_refund(cp["id"], "ro-1", "refund")), range(5)))
    assert res.count(True) == 1
    assert _usage(c, cp["id"]) == 0 and _usage(c, f"{cp['id']}:customer:rb-1") == 0
    assert _run(c, lambda: db.coupon_redemptions.find_one({"_id": f"{cp['id']}:ro-1"}))["status"] == "restored"
    assert _run(c, lambda: marketing_studio.hold_redemption(cp, "rb-1", "ro-2")) == "held"                   # usable again, still limited
    assert _run(c, lambda: marketing_studio.hold_redemption(cp, "rb-2", "ro-3")) == "limit_reached"
