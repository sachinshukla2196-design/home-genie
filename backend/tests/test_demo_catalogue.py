"""Demo catalogue and demo scenarios (founder work order 2026-12-10 Part 9; work order 2026-12-11 Parts 4 and 10).

Runs the REAL seeder (scripts/demo_environment.py, through the application's own API routes) in a throwaway *_demo_test database
on the isolated test MongoDB and checks: the guard refuses any other database, the 32 illustrative products (8 per category) with
their own two-image galleries and valid category attributes, demo markers on every document, the 20 scenarios under the commission
model v2 and the purchase-winner rule, idempotent re-seeding and complete cleanup. The seed contacts no payment gateway and sends no message.
"""
import json
import os
import subprocess
import sys

import pytest
from pymongo import MongoClient

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
IMAGES = os.path.join(BACKEND, "..", "frontend", "public", "demo", "products")
sys.path.insert(0, BACKEND)
from catalogue import validate_attributes  # noqa: E402
from catalogue_templates import TEMPLATES  # noqa: E402
from scripts.demo_catalogue_data import PRODUCTS  # noqa: E402

DB = (os.environ.get("DB_NAME") or "hg_demo_catalogue") + "_demo_test"
URL = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27018")
BATCH = "demo-test-catalogue"


def _seed(cmd="seed", db=DB, url=URL, *extra, tmp=None):
    env = {**os.environ, "DB_NAME": db, "MONGO_URL": url, "DEMO_BATCH_ID": BATCH,
           "DEMO_REPORT": os.path.join(tmp or "/tmp", f"{db}-report.json")}
    return subprocess.run([sys.executable, "scripts/demo_environment.py", cmd, *extra], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=900)


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    tmp = str(tmp_path_factory.mktemp("demo"))
    r = _seed(tmp=tmp)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-4000:]
    m = MongoClient(URL)
    yield m[DB], json.load(open(os.path.join(tmp, f"{DB}-report.json"))), tmp
    m.drop_database(DB)
    m.close()


def test_the_seeder_refuses_any_database_that_is_not_an_isolated_demo_database():
    r = _seed(db="homegenies")
    assert r.returncode != 0 and "refusing" in (r.stdout + r.stderr)
    r = _seed(url="mongodb://db.example.invalid:27017")
    assert r.returncode != 0 and "refusing" in (r.stdout + r.stderr)


def test_the_catalogue_has_32_products_with_their_own_images_in_the_four_categories(seeded):
    db, report, _ = seeded
    rows = list(db.products.find({"sku": {"$regex": "^DEMO-"}}, {"_id": 0}))
    assert len(rows) == len(PRODUCTS) == 32 and report["demo_catalogue"]["products"] == 32
    by_cat = {}
    for p in rows:
        by_cat.setdefault(p["category"], []).append(p)
        assert p["subcategory"] in TEMPLATES[p["category"]]["subcategories"]
        assert p["is_demo"] is True and p["demo_batch_id"] == BATCH and p["approval_status"] == "approved"
        assert p["vendor_id"] == report["demo_catalogue"]["vendor_id"]
        assert len(p["images"]) == 2                                                    # main illustration + close-up
        for img in p["images"]:
            assert img.startswith("/demo/products/") and os.path.isfile(os.path.join(IMAGES, os.path.basename(img)))
            assert p["image_alt"][img]
        assert "Illustrative demo product" in p["description"]
        assert p["attributes"] and validate_attributes(p["category"], p["attributes"]) == p["attributes"]
    assert {k: len(v) for k, v in by_cat.items()} == {"Sarees": 8, "Fashion Products": 8, "Makeup, Beauty & Skincare": 8, "Household Essentials": 8}
    assert all(len({p["subcategory"] for p in v}) >= 4 for v in by_cat.values())         # spread over the sub-categories
    assert len({i for p in rows for i in p["images"]}) == 64 == report["demo_catalogue"]["images"]   # no image is repeated
    assert sum(1 for p in rows if p.get("variants")) >= 6
    vendor = db.vendors.find_one({"id": report["demo_catalogue"]["vendor_id"]})
    assert "Demo" in vendor["business_name"] and vendor["is_demo"] is True


def test_every_seeded_document_carries_the_demo_marker(seeded):
    db, _, _ = seeded
    for coll in db.list_collection_names():
        if coll.startswith("system."):
            continue
        assert db[coll].count_documents({"$or": [{"is_demo": {"$ne": True}}, {"demo_batch_id": {"$ne": BATCH}}]}) == 0, coll


def test_the_scenarios_follow_the_commission_model_and_the_purchase_winner_rule(seeded):
    db, report, _ = seeded
    user = lambda mobile: db.users.find_one({"mobile": mobile})                       # noqa: E731
    priya, anita, asha, kiran = user("9840000103"), user("9840000102"), user("9810000104"), user("9840000105")
    demo_ids = [p["id"] for p in db.products.find({"sku": {"$regex": "^DEMO-"}}, {"id": 1})]
    demo_orders = list(db.orders.find({"items.product_id": {"$in": demo_ids}}))
    assert all(o["commission_model"] == "v3" for o in demo_orders)
    # 4: each approved HomeGenie's FIRST qualifying purchase earned the 30 % exactly once (owner decisions 2026-12-15)
    for hg in (priya, anita, user("9840000101")):
        q = db.users.find_one({"id": hg["id"]})["hg_qualification"]
        assert q["kind"] == "first" and q["benefit"] is True and q["value_paise"] >= 250000
        assert db.commissions.count_documents({"user_id": hg["id"], "type": "HG_PURCHASE_BENEFIT"}) == 1
        b = db.commissions.find_one({"user_id": hg["id"], "type": "HG_PURCHASE_BENEFIT"})
        assert b["order_id"] == q["order_id"] and b["amount_paise"] == round(q["value_paise"] * 30 / 100)   # on the value excl. GST
    # 5: Priya's later own purchase (the demo kettle) -> no second 30 %, and nobody else earns
    own = next(o for o in demo_orders if o["user_id"] == priya["id"])
    assert own["hg_personal_qualifying"] is False and db.commissions.count_documents({"order_id": own["id"]}) == 0
    # 7-9: Asha bought through Priya's link -> 10 % to Priya only; Priya is Asha's winner
    via = next(o for o in demo_orders if o["user_id"] == asha["id"])
    rows = list(db.commissions.find({"order_id": via["id"]}))
    assert [(r["type"], r["user_id"], r["percent"]) for r in rows] == [("HG_LINK_COMMISSION", priya["id"], 10.0)]
    assert db.referral_winners.find_one({"_id": asha["id"]})["hg_user_id"] == priya["id"]
    assert db.commissions.count_documents({"type": "COMMISSION_TEAM"}) == 0
    assert db.referral_relationships.count_documents({}) == 0 and all(not u.get("sponsor_id") for u in db.users.find({}))   # no invitations
    # 1: a regular shopper's purchase without a link earns nobody anything
    sunita = user("9810000105")
    reg = next(o for o in demo_orders if o["user_id"] == sunita["id"])
    assert db.commissions.count_documents({"order_id": reg["id"]}) == 0
    # 3/4: Kiran's application waits for the admin's assessment; her purchase before approval earns nothing and approves nothing
    k = next(o for o in demo_orders if o["user_id"] == kiran["id"])
    assert k["payment_status"] == "paid" and kiran["status"] != "green" and "hg_qualification" not in kiran
    assert db.commissions.count_documents({"order_id": k["id"]}) == 0
    # 10-12: one live promotion that HomeGenies may share, and Priya sees it
    cp = db.marketing_campaigns.find_one({"name": "Festive sarees (demo)"})
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    assert cp["status"] == "published" and cp["starts_at"] <= now < cp["ends_at"]          # published and inside its dates = live
    assert cp["homegenie_sharing"] is True and report["demo_promotions_for_priya"] >= 1
    # 14: rewards exist only in the demo database; redemption was opened there; Priya's demo request waits for review
    assert db.reward_items.count_documents({}) == 3 and db.business_settings.find_one({})["rewards_redemption_enabled"] is True
    assert db.reward_redemptions.find_one({"user_id": priya["id"]})["status"] == "requested"
    assert db.vendor_promotion_proposals.find_one({})["status"] == "submitted"
    assert len(report["demo_scenarios"]) == 21
    # 15-20 (work order 2026-12-11 Part 10), as observed by the seeder and re-checked here
    chk = report["scenario_checks"]
    assert chk["15_finalised"] == ["finalized"] and chk["16_reversed"] == ["reversed"]
    assert chk["17_locked_winner"] == {"winner": True, "earner": [True]}
    assert chk["18_inactive_hg"] == {"referral_issued": False, "commissions": 0, "winner": 0}
    assert chk["19_duplicate_payment"]["commissions_before"] == chk["19_duplicate_payment"]["commissions_after"] == 1
    assert chk["20_click_and_unpaid"] == {"commissions": 0, "winner": 0}
    # 21: Lata's qualifying purchase refunded inside the window -> 30 % reversed in full, withdrawals paused (HTTP 403); her paid
    #     replacement qualifying purchase cleared the pause without a second 30 %
    assert chk["21_refunded_qualifying_purchase"] == {"benefit": ["reversed"], "suspended": True, "withdrawal_http": 403,
                                                      "replacement_commissions": 0, "cleared": True, "qualification": "replacement"}
    lata = user("9840000106")
    hist = [h["event"] for h in db.hg_suspension_history.find({"user_id": lata["id"]}).sort("at", 1)]
    assert hist == ["qualified", "suspended", "suspension_cleared"]
    deepa = user("9810000106")
    assert db.referral_winners.find_one({"_id": deepa["id"]})["hg_user_id"] == anita["id"]
    d_orders = sorted(db.orders.find({"user_id": deepa["id"]}), key=lambda o: o["created_at"])
    first = db.commissions.find_one({"order_id": d_orders[0]["id"]})
    assert first["status"] == "REVERSED" and first["reversed_paise"] == first["amount_paise"] and first["user_id"] == anita["id"]
    second = list(db.commissions.find({"order_id": d_orders[1]["id"]}))
    assert [(r["type"], r["user_id"]) for r in second] == [("HG_LINK_COMMISSION", anita["id"])]
    assert sum(ln["amount_paise"] for ln in second[0]["lines"]) == second[0]["amount_paise"]     # product-wise breakdown adds up


def test_reseeding_gives_the_same_catalogue_and_cleanup_removes_the_whole_batch(seeded):
    db, _, tmp = seeded
    r = _seed(tmp=tmp)
    assert r.returncode == 0, r.stderr[-3000:]
    assert db.products.count_documents({"sku": {"$regex": "^DEMO-"}}) == 32              # rebuilt, never duplicated
    r = _seed("cleanup", DB, URL, "--apply", tmp=tmp)
    assert r.returncode == 0, r.stderr[-3000:]
    left = {c: db[c].count_documents({"demo_batch_id": BATCH}) for c in db.list_collection_names() if not c.startswith("system.")}
    assert sum(left.values()) == 0, left
