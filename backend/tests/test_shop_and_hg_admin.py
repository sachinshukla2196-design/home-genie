"""Work order 2026-12-11 (final business model + Shop): catalogue search for the Shop page, the category tree, product offers,
the retired inviter structure, HomeGenie earnings oversight (read-only) and the product-wise commission breakdown.

In-process, THROWAWAY database (dropped at the end); needs MONGO_URL in the environment (isolated test MongoDB only).
Run this file in its own pytest process (`pytest tests/test_shop_and_hg_admin.py -n 0`).
"""
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME_SHOP", "homegenies_shop_hgadmin_test"),
                   "JWT_SECRET": "shop-hgadmin-" + "k" * 40, "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app",
                   "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import db_indexes  # noqa: E402
from commission import product_lines  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

S = {}


def _hdr(key):
    return {"Authorization": f"Bearer {create_token(S[key]['id'])}"}


def _run(c, fn):
    return c.portal.call(fn)


def _p(pid, name, price, cat="Sarees", sub="Silk", stock=5, attrs=None, variants=None, created=None, **extra):
    return {"id": pid, "sku": pid.upper() + "-01", "name": name, "images": [], "mrp": price + 100, "selling_price": price, "gst_percent": 5,
            "stock": stock, "category": cat, "subcategory": sub, "brand": "Demo", "keywords": [], "options": [], "vendor_id": None,
            "attributes": attrs or {}, "variants": variants or [], "description": extra.pop("description", ""), "is_active": True,
            "approval_status": "approved", "created_at": created or now_iso(), **extra}


def _c(cid, uid, typ, amount, status="PENDING", released=None, reversed_p=0, order="o1", lines=None):
    return {"id": cid, "user_id": uid, "distributor_id": S_IDS.get(uid), "type": typ, "status": status, "percent": 10.0,
            "order_id": order, "order_number": order.upper(), "amount_paise": amount, "amount": amount / 100, "reversed_paise": reversed_p,
            "released_at": released, "created_at": now_iso(), "lines": lines or []}


S_IDS = {}


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            await db_indexes.apply()
            for key, role, status in (("super", "super_admin", "green"), ("admin", "admin", "green"), ("acct", "accounts_admin", "green"),
                                      ("sup", "support_admin", "green"), ("hg", "distributor", "green"), ("old", "distributor", "red"),
                                      ("cust", "customer", "red")):
                u = {"id": new_id(), "distributor_id": "HGT" + key.upper(), "full_name": key.title(), "mobile": f"91000191{len(S):02d}",
                     "email": None, "password_hash": hash_password("Pass-1234x"), "role": role, "status": status, "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                await db.users.insert_one(dict(u))
                S[key] = u
                S_IDS[u["id"]] = u["distributor_id"]
            old = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
            await db.products.insert_many([
                _p("a1", "Banarasi wedding saree", 3999, sub="Banarasi", attrs={"colour": "Green", "fabric": "Art silk"}, created=old),
                _p("a2", "Linen office saree", 1399, sub="Linen", attrs={"colour": "Beige", "fabric": "Linen blend"},
                   description="Crisp weave with tassels"),
                _p("a3", "Floral kurta", 749, cat="Fashion Products", sub="Kurtas & sets", attrs={"material": "Cotton"},
                   variants=[{"sku": "A3-01-M", "attributes": {"size": "M"}, "stock": 2}, {"sku": "A3-01-XL", "attributes": {"size": "XL"}, "stock": 0}]),
                _p("a4", "Glass spice jars", 549, cat="Household Essentials", sub="Storage", stock=0, attrs={"material": "Glass"}),
                _p("a5", "Hidden saree", 999, approval_status="pending", is_active=False),
            ])
            await db.orders.insert_one({"id": "o1", "order_number": "O1", "user_id": S["cust"]["id"], "payment_status": "paid",
                                        "items": [{"product_id": "a1", "taxable_paise": 380857}], "created_at": now_iso()})
            await db.commissions.insert_many([
                _c("c1", S["hg"]["id"], "HG_LINK_COMMISSION", 38086),
                _c("c2", S["hg"]["id"], "HG_PURCHASE_BENEFIT", 50000, status="RELEASED", released=now_iso()),
                _c("c3", S["hg"]["id"], "HG_LINK_COMMISSION", 1000, status="REVERSED", reversed_p=1000),
                _c("c4", S["hg"]["id"], "COMMISSION_TEAM", 700, status="HELD"),
                _c("c5", S["old"]["id"], "COMMISSION_REFERRAL", 300),
            ])
            await db.referral_relationships.insert_one({"id": "rr1", "user_id": S["hg"]["id"], "sponsor_user_id": S["old"]["id"]})
            await db.referral_winners.insert_one({"_id": S["cust"]["id"], "customer_id": S["cust"]["id"], "hg_user_id": S["hg"]["id"],
                                                  "order_id": "o1", "order_number": "O1", "link_code": "abcDEF1234", "won_at": now_iso()})
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


def _ids(c, **params):
    r = c.get("/api/catalog/search", params=params)
    assert r.status_code == 200, r.text
    return [p["id"] for p in r.json()["items"]], r.json()


# ================================================================ Shop search
def test_search_matches_words_then_falls_back_to_partial_text_and_attributes(c):
    ids, body = _ids(c, q="linen")
    assert ids == ["a2"] and body["match"] == "words"
    ids, body = _ids(c, q="tasse")                                         # part of a word in the description
    assert ids == ["a2"] and body["match"] == "contains"
    ids, body = _ids(c, q="Beige")                                         # a colour stored only as an attribute
    assert ids == ["a2"]
    ids, body = _ids(c, q="Storage")                                       # a sub-category name
    assert ids == ["a4"]
    ids, _ = _ids(c, q="Hidden")
    assert ids == []                                                       # never a product that is not on sale


def test_an_exact_sku_or_variant_sku_finds_only_that_product(c):
    ids, body = _ids(c, q="a2-01")
    assert ids == ["a2"] and body["match"] == "sku"
    ids, body = _ids(c, q="A3-01-XL")
    assert ids == ["a3"] and body["match"] == "sku"


def test_a_code_that_is_not_on_sale_is_not_split_into_words(c):
    # Work order 2026-12-15: "SAREE-99" (or the SKU of a paused product) used to be word-searched as "saree" + "99" and list every
    # saree. A code-shaped query is matched as text only, so it finds nothing; a hidden product's SKU finds nothing either.
    ids, body = _ids(c, q="SAREE-99")
    assert ids == [] and body["match"] == "contains"
    ids, _ = _ids(c, q="A5-01")                                            # the SKU of the product that is not on sale
    assert ids == []
    ids, body = _ids(c, q="A3-0")                                          # a partial code still lists that range
    assert ids == ["a3"] and body["match"] == "contains"
    ids, body = _ids(c, q="saree")                                         # plain words are unaffected
    assert set(ids) == {"a1", "a2"} and body["match"] == "words"


def test_search_input_is_treated_as_text_not_as_a_pattern(c):
    for q in (".*", "a.*", "(", "$where"):
        r = c.get("/api/catalog/search", params={"q": q})
        assert r.status_code == 200 and r.json()["total"] == 0, q


def test_variant_attributes_filter_and_sorts(c):
    r = c.get("/api/catalog/search", params=[("attr.size", "XL")]).json()
    assert [p["id"] for p in r["items"]] == ["a3"]
    assert _ids(c, sort="name")[0] == ["a1", "a3", "a4", "a2"]
    assert _ids(c, sort="price_desc")[0] == ["a1", "a2", "a3", "a4"]
    assert _ids(c, in_stock=True)[0].count("a4") == 0
    assert c.get("/api/catalog/search", params={"sort": "popular"}).status_code == 400


def test_featured_sort_puts_admin_picks_first_then_in_stock_then_newest(c):
    assert _ids(c, sort="featured")[0][-1] == "a4"                       # out of stock goes last when nothing is featured
    r = c.post("/api/admin/merch/sections", headers=_hdr("admin"), json={"kind": "featured_products", "title": "Picks",
                                                                           "product_ids": ["a3", "a1"]})
    assert r.status_code == 200, r.text
    assert c.post(f"/api/admin/merch/sections/{r.json()['id']}/status", headers=_hdr("admin"), json={"action": "publish"}).status_code == 200
    assert _ids(c, sort="featured")[0][:2] == ["a3", "a1"]


def test_the_category_tree_lists_all_four_categories_with_counts(c):
    t = c.get("/api/catalog/tree").json()
    cats = {x["category"]: x for x in t["categories"]}
    assert list(cats) == ["Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"]
    assert cats["Sarees"]["count"] == 2 and {s["name"]: s["count"] for s in cats["Sarees"]["subcategories"]} == {"Banarasi": 1, "Linen": 1}
    assert cats["Makeup, Beauty & Skincare"]["count"] == 0 and t["total"] == 4


def test_facets_include_variant_values(c):
    f = c.get("/api/catalog/facets", params={"category": "Fashion Products"}).json()
    assert set(f["attributes"]["size"]) == {"M", "XL"} and f["attributes"]["material"] == ["Cotton"]
    every = c.get("/api/catalog/facets").json()["attributes"]                # the whole shop: shared keys across categories
    assert set(every["colour"]) == {"Green", "Beige"} and set(every["material"]) == {"Cotton", "Glass"} and set(every["size"]) == {"M", "XL"}


# ================================================================ product offers (informational, coupon campaigns excluded)
def test_product_offers_show_live_coupon_free_campaigns_only(c):
    async def go():
        now = datetime.now(timezone.utc)
        base = {"status": "published", "starts_at": (now - timedelta(hours=1)).isoformat(), "ends_at": (now + timedelta(days=3)).isoformat(),
                "audience": "all", "product_ids": [], "categories": [], "min_order_paise": 0, "coupon": None, "summary": "s"}
        await db.marketing_campaigns.insert_many([
            {**base, "id": "m1", "name": "Saree week", "categories": ["Sarees"]},
            {**base, "id": "m2", "name": "Coupon offer", "categories": ["Sarees"], "coupon": {"code": "SAVE10"}},
            {**base, "id": "m3", "name": "Kurta only", "product_ids": ["a3"]},
            {**base, "id": "m4", "name": "Expired", "categories": ["Sarees"], "ends_at": (now - timedelta(hours=1)).isoformat()},
            {**base, "id": "m5", "name": "Draft", "categories": ["Sarees"], "status": "draft"},
        ])
    _run(c, go)
    r = c.get("/api/promotions/for-product/a1").json()
    assert [o["campaign_id"] for o in r["offers"]] == ["m1"] and "No discount is applied" in r["note"]
    assert [o["campaign_id"] for o in c.get("/api/promotions/for-product/a3").json()["offers"]] == ["m3"]
    assert c.get("/api/promotions/for-product/a5").status_code == 404     # not on sale


# ================================================================ inviter structure retired
def test_registration_ignores_an_inviter_code_and_records_no_relationship(c):
    body = {"full_name": "New Shopper", "mobile": "9100019999", "email": "new.shopper@example.test", "password": "Pass-1234x",
            "confirm_password": "Pass-1234x", "sponsor_id": S["hg"]["distributor_id"], "city": "Pune", "state": "Maharashtra",
            "pincode": "411001", "address": "1 Test Road"}
    r = c.post("/api/auth/register-request", json=body)
    assert r.status_code == 200, r.text
    u = _run(c, lambda: db.users.find_one({"mobile": "9100019999"}, {"_id": 0}))
    assert not u.get("sponsor_id") and not u.get("sponsor_user_id")
    assert _run(c, lambda: db.referral_relationships.count_documents({"user_id": u["id"]})) == 0
    r = c.post("/api/auth/register-request", json={**body, "mobile": "9100019998", "email": "x2@example.test", "sponsor_id": "NOSUCHCODE"})
    assert r.status_code == 200                                            # an unknown code is ignored, not an error


def test_the_referral_endpoint_no_longer_counts_invited_people(c):
    r = c.get("/api/referral", headers=_hdr("hg")).json()
    assert r["invitations_retired"] is True and not any(k in r for k in ("referral_count", "active_referrals", "total_referrals"))


# ================================================================ HomeGenie statement and points: retired team record kept apart
def test_statement_states_and_the_retired_team_record_is_not_an_earning(c):
    st = c.get("/api/commissions/statement", headers=_hdr("hg")).json()
    by = {i["id"]: i for i in st["items"]}
    assert (by["c1"]["state"], by["c2"]["state"], by["c3"]["state"], by["c4"]["state"]) == ("pending", "finalized", "reversed", "on_hold")
    assert by["c4"]["legacy"] is True and by["c4"]["held_because"] == "retired_team_record"
    assert st["legacy_team_held_paise"] == 700
    assert st["earned_paise"] == 38086 + 50000 + 1000 and st["pending_paise"] == 38086 and st["released_paise"] == 50000
    pts = c.get("/api/points/summary", headers=_hdr("hg")).json()
    assert pts["legacy_team_held"] > 0


# ================================================================ admin oversight (read-only)
def test_only_read_roles_see_hg_earnings_and_only_finance_sees_the_legacy_inventory(c):
    assert c.get("/api/admin/homegenie/commissions", headers=_hdr("sup")).status_code == 403
    assert c.get("/api/admin/homegenie/commissions", headers=_hdr("cust")).status_code in (401, 403)
    assert c.get("/api/admin/homegenie/legacy-inventory", headers=_hdr("admin")).status_code == 403
    assert c.get("/api/admin/homegenie/legacy-inventory", headers=_hdr("acct")).status_code == 200


def test_admin_commission_list_separates_current_and_legacy_with_states(c):
    r = c.get("/api/admin/homegenie/commissions", headers=_hdr("admin")).json()
    assert {i["id"] for i in r["items"]} == {"c1", "c2", "c3"} and r["group"] == "current"
    assert r["totals"]["HG_LINK_COMMISSION"]["records"] == 2 and r["totals"]["HG_PURCHASE_BENEFIT"]["amount_paise"] == 50000
    assert [i["id"] for i in c.get("/api/admin/homegenie/commissions", headers=_hdr("admin"), params={"state": "reversed"}).json()["items"]] == ["c3"]
    lg = c.get("/api/admin/homegenie/commissions", headers=_hdr("acct"), params={"group": "legacy"}).json()
    assert {i["id"]: i["state"] for i in lg["items"]} == {"c4": "on_hold", "c5": "pending"} and all(i["legacy"] for i in lg["items"])
    assert c.get("/api/admin/homegenie/commissions", headers=_hdr("admin"), params={"state": "paid"}).status_code == 400


def test_winners_list_names_without_contact_details(c):
    r = c.get("/api/admin/homegenie/winners", headers=_hdr("admin")).json()
    assert r["total"] == 1 and r["items"][0]["homegenie"]["id"] == "HGTHG" and r["items"][0]["order_number"] == "O1"
    flat = str(r)
    assert "9100019" not in flat and "@" not in flat                       # no mobile numbers or e-mail addresses


def test_legacy_inventory_reconciles_without_changing_anything(c):
    before = _run(c, lambda: db.commissions.find({}, {"_id": 0}).sort("id", 1).to_list(None))
    inv = c.get("/api/admin/homegenie/legacy-inventory", headers=_hdr("super")).json()
    assert inv["commissions"]["legacy_team"]["held_net_paise"] == 700
    assert inv["commissions"]["legacy_inviter"]["pending_net_paise"] == 300
    assert inv["commissions"]["current_10pct_link"]["fully_reversed_records"] == 1
    assert inv["invitation_structure"]["referral_relationships"] == 1 and "No record has been deleted" in inv["deletion"]
    assert _run(c, lambda: db.commissions.find({}, {"_id": 0}).sort("id", 1).to_list(None)) == before


# ================================================================ product-wise breakdown of one commission
def test_product_lines_always_add_up_to_the_commission_amount():
    order = {"items": [{"product_id": "x", "taxable_paise": 33333, "quantity": 1}, {"product_id": "y", "taxable_paise": 33333, "quantity": 2},
                       {"product_id": "z", "taxable_paise": 33334, "quantity": 1}]}
    for amount in (1, 2, 9999, 10000, 10001):
        lines = product_lines(order, amount, 100000)
        assert sum(ln["amount_paise"] for ln in lines) == amount and all(not ln["base_adjusted"] for ln in lines)
    assert product_lines(order, 0, 100000) == [] and product_lines({"items": []}, 50, 0) == []
    assert all(ln["base_adjusted"] for ln in product_lines(order, 500, 60000))
