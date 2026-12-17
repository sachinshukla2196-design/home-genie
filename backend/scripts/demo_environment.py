"""HOME GENIES — local DEMO environment for manual testing (Admin, Vendor and HomeGenie panels).

    seed     python scripts/demo_environment.py seed      builds the demo data through the REAL API routes (in-process)
    cleanup  python scripts/demo_environment.py cleanup   shows what would be removed (dry run)
             python scripts/demo_environment.py cleanup --apply   removes every record carrying this batch's demo marker

SAFETY
- Runs ONLY against the isolated local test MongoDB (127.0.0.1:27018) and a database whose name ends in "_demo_test".
  It refuses anything else, so it can never touch production or Atlas.
- No payment gateway is contacted: payments use the app's manual UPI path (customer claim -> admin confirmation with a
  reference), COD uses the app's collection confirmation, settlements/withdrawals are recorded with demo references only.
- Every document created by the seed carries   is_demo: true   and   demo_batch_id: <batch>   (added after the run to every
  collection of the dedicated demo database), so cleanup removes exactly the demo batch and nothing else.

All data goes through the application's own workflows (applications, onboarding, approvals, products, staff invitations,
orders, payment confirmation, fulfilment, COD collection, returns, refund cases, activation, KYC, withdrawals, settlements and
the commission release job), so stock, ledgers, commissions and wallets stay internally consistent.
"""
import json
import os
import sys
from datetime import date, datetime, timezone

BATCH = os.environ.get("DEMO_BATCH_ID", "demo-" + datetime.now(timezone.utc).strftime("%Y%m%d"))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))


def _guard():
    url, name = os.environ.get("MONGO_URL", ""), os.environ.get("DB_NAME", "")
    if "127.0.0.1:27018" not in url and "localhost:27018" not in url:
        raise SystemExit("refusing: the demo environment runs only on the isolated local test MongoDB (127.0.0.1:27018)")
    if not name.endswith("_demo_test"):
        raise SystemExit("refusing: DB_NAME must be a dedicated *_demo_test database")


_guard()
os.environ.setdefault("CRON_SECRET", "demo-cron-" + BATCH)
os.environ.setdefault("JWT_SECRET", "demo-jwt-" + "x" * 40)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
from homegenie_sharing import issue_token  # noqa: E402  (orders carry a signed referral token; the server decides the winner)
from scripts.demo_catalogue_data import PRODUCTS as DEMO_PRODUCTS, REWARDS as DEMO_REWARDS, product_body  # noqa: E402
import db_indexes  # noqa: E402
import core  # noqa: E402
from core import db, hash_password, new_id, now_iso  # noqa: E402

PW = {   # demo passwords (local only)
    "super_admin": "Demo@SuperAdmin2026", "admin": "Demo@Admin2026", "support_admin": "Demo@Support2026", "accounts_admin": "Demo@Accounts2026",
    "vendor": "Vendor@Demo2026", "staff": "Staff@Demo2026", "genie": "Genie@Demo2026", "customer": "Customer@Demo2026",
}
REPORT = {"batch": BATCH, "accounts": [], "counts": {}, "notes": []}
c = None
TOK = {}


# ------------------------------------------------------------------ helpers
def ok(r, what, codes=(200,)):
    if r.status_code not in codes:
        raise SystemExit(f"FAILED: {what}: {r.status_code} {r.text[:400]}")
    return r.json() if r.content else {}


def H(key):
    return {"Authorization": f"Bearer {TOK[key]}"}


def account(panel, name, role, login, password, link):
    REPORT["accounts"].append({"panel": panel, "account": name, "role": role, "login": login, "password": password, "link": link})


def login_user(key, ident, password):
    TOK[key] = ok(c.post("/api/auth/login", json={"email": ident, "password": password}), f"login {key}")["token"]


def login_admin(key, username, password):
    TOK[key] = ok(c.post("/api/auth/admin-login", json={"username": username, "password": password}), f"admin login {key}")["token"]


def run(coro_fn):
    return c.portal.call(coro_fn)


ADDR = {"Rohit": {"full_name": "Rohit Mehra", "mobile": "9810000101", "line1": "B-14, Green Park", "city": "New Delhi", "state": "Delhi", "pincode": "110016"},
        "Kavita": {"full_name": "Kavita Joshi", "mobile": "9810000102", "line1": "C-7, Sector 21", "city": "Noida", "state": "Uttar Pradesh", "pincode": "201301"},
        "Imran": {"full_name": "Imran Khan", "mobile": "9810000103", "line1": "45, DLF Phase 2", "city": "Gurugram", "state": "Haryana", "pincode": "122002"}}


def order(cust_key, addr, items, seller=None, cod=False):
    body = {"items": items, "address": addr, "payment_method": "cod" if cod else "online"}
    if seller:
        body["attribution_token"] = issue_token(ref=seller)
    return ok(c.post("/api/orders", headers=H(cust_key), json=body), f"order by {cust_key}")


def pay(cust_key, order_id, ref):
    ok(c.post("/api/payments/upi-claim", headers=H(cust_key), json={"order_id": order_id, "reference": ref}), "upi claim")
    # FIN-01 / finance roles: only a finance administrator confirms, and must state the exact amount received
    total = ok(c.get(f"/api/orders/{order_id}", headers=H(cust_key)), "read order")["total"]
    ok(c.put(f"/api/admin/payments/upi-confirm/{order_id}", headers=H("accounts"), json={"reference": ref, "amount": total}), "upi confirm")


def fulfil(vkey, order_id, steps):
    notes = {"rejected": "Item damaged at our warehouse during quality check", "cancelled": "Stock damaged before dispatch",
             "delivered": "Delivered to customer, recipient signed (demo)"}
    for st in steps:
        body = {"status": st, "note": notes.get(st, "")}
        if st == "dispatched":
            body.update({"carrier": "Delhivery (demo)", "tracking_number": f"DEMO{order_id[:8].upper()}"})
        ok(c.post(f"/api/vendor/orders/{order_id}/fulfilment", headers=H(vkey), json=body), f"fulfil {st}")


def release_commissions(tag):
    ok(c.post("/api/cron/release-points", headers={"Authorization": f"Bearer {os.environ['CRON_SECRET']}"}, json={"run_id": f"{BATCH}-{tag}"}), "release job")


def insert_admins():
    async def go():
        for i, (role, user, name) in enumerate((("super_admin", "demo.superadmin", "Demo Super Admin"), ("admin", "demo.admin", "Demo Admin"),
                                                ("support_admin", "demo.support", "Demo Support Admin"), ("accounts_admin", "demo.accounts", "Demo Accounts Admin"))):
            await db.users.insert_one({"id": new_id(), "distributor_id": f"DEMOADM{i + 1}", "username": user, "full_name": name, "mobile": f"981000000{i + 1}",
                                       "email": f"{user}@demo.homegenies.test", "password_hash": hash_password(PW[role]), "role": role,
                                       "status": "green", "account_status": "active", "created_at": now_iso(), "updated_at": now_iso()})
    run(go)


# ------------------------------------------------------------------ vendor onboarding through the real flow
def onboard_and_approve(vid, sections, docs, commission_pct):
    for section, body in sections.items():
        ok(c.put(f"/api/admin/vendors/{vid}/onboarding/{section}", headers=H("admin"), json=body), f"onboarding {section}")
    for t in docs:
        d = ok(c.post(f"/api/admin/vendors/{vid}/onboarding/documents", headers=H("admin"),
                      json={"type": t, "url": f"https://cdn.demo.homegenies.test/kyc/{vid[:8]}/{t}.pdf", "note": "Demo document"}), f"doc {t}")
        ok(c.post(f"/api/admin/vendor-documents/{d['id']}/review", headers=H("support"), json={"status": "verified"}), f"verify {t}")
    ag = ok(c.post(f"/api/admin/finance/vendors/{vid}/agreements", headers=H("accounts"),
                   json={"commission_pct": commission_pct, "fixed_fee_paise": 0, "settlement_schedule": "monthly",
                         "effective_from": date.today().isoformat(), "notes": "Demo commercial agreement"}), "agreement draft")
    ok(c.post(f"/api/admin/finance/agreements/{ag['id']}/approve", headers=H("super")), "agreement approve")
    ok(c.post(f"/api/admin/vendors/{vid}/submit-for-approval", headers=H("admin")), "submit for approval")
    return ok(c.post(f"/api/admin/vendors/{vid}/final-review", headers=H("super"), json={"action": "approve", "reason": "Demo approval"}), "final approve")


def sections_for(legal_name, display, btype, roles, desc, cats, person, pan, gstin, addr, bank, extra_legal=None):
    legal = {"pan": pan, "gst_registered": True, "gstin": gstin, **(extra_legal or {})}
    return {
        "business": {"legal_name": legal_name, "display_name": display, "business_type": btype, "supplier_roles": roles, "description": desc,
                     "categories": cats, "year_established": 2011},
        "person": {**person, "relationship": "proprietor" if btype == "proprietorship" else "director", "is_authorised_signatory": True},
        "legal": legal,
        "addresses": {"registered": addr, "pickup_same_as": "registered", "return_same_as": "pickup",
                      "pickup_contact_name": person["full_name"], "pickup_contact_phone": person["mobile"]},
        "operations": {"handling_days": 2, "support_phone": person["mobile"], "support_email": person["email"], "support_hours": "Mon-Sat 10am-7pm",
                       "packaging_by": "vendor", "shipping_by": "vendor"},
        "bank": bank,
    }


def product(vkey, body, approve=True, reject_reason=None):
    p = ok(c.post("/api/vendor/products", headers=H(vkey), json=body), f"product {body['sku']}")
    if approve:
        ok(c.post(f"/api/admin/vendor-products/{p['id']}/decision", headers=H("admin"), json={"action": "approve"}), "approve product")
    elif reject_reason:
        ok(c.post(f"/api/admin/vendor-products/{p['id']}/decision", headers=H("admin"), json={"action": "reject", "reason": reject_reason}), "reject product")
    return p


def register_genie(key, name, mobile, email, sponsor, password, account_type="homegenie"):
    ok(c.post("/api/auth/register-request", json={"full_name": name, "mobile": mobile, "email": email, "password": password,
                                                   "confirm_password": password, "sponsor_id": sponsor or "", "city": "New Delhi",
                                                   "state": "Delhi", "pincode": "110001", "address": "Demo address",
                                                   "account_type": account_type}), f"register {key}")
    login_user(key, mobile, password)
    return run(lambda: db.users.find_one({"mobile": mobile}, {"_id": 0}))


# ------------------------------------------------------------------ the seed
def seed():
    async def fresh():
        await server.client.drop_database(os.environ["DB_NAME"])
        await server._init_db()
        await db_indexes.apply()
    run(fresh)
    for k in list(core.RATE_LIMITS):                       # many logins/registrations in one run; limits are tested elsewhere
        core.RATE_LIMITS[k] = (100000, 3600)

    # ---------------- admins (no API creates admins; seeded like the env admin)
    insert_admins()
    for key, role, user in (("super", "super_admin", "demo.superadmin"), ("admin", "admin", "demo.admin"), ("support", "support_admin", "demo.support"),
                            ("accounts", "accounts_admin", "demo.accounts")):
        login_admin(key, user, PW[role])
        account("Admin", f"Demo {role.replace('_', ' ').title()}", role, user, PW[role], "/admin-secure-login")

    # ---------------- money settings for the demo: release window 0 first (so some earnings are genuinely released)
    ok(c.put("/api/admin/settings", headers=H("super"), json={"return_window_days": 0, "return_window_reason": "Demo database only: release window 0 for the demo"}), "window 0")
    # D-05: payout and release eligibility also follow the customer return window (returns policy) - opened to 0 for phase A too
    ret_pol = run(__import__("returns_routes").get_returns_policy)
    ret_keep = {k: ret_pol.get(k) for k in ("enabled", "excluded_categories", "notes") if ret_pol.get(k) is not None}
    ok(c.put("/api/admin/returns/policy", headers=H("super"), json={**ret_keep, "window_days": 0,
                                                                     "reason": "Demo database only: release window 0 for the demo"}), "returns window 0 (phase A)")

    # ---------------- VENDOR 1: public "Apply to sell" -> applicant signs in -> admin converts -> onboarding -> approval
    v1_mobile, v1_email = "9820000101", "owner@kanchisilk.demo.homegenies.test"
    ok(c.post("/api/vendor-applications", json={"business_name": "Kanchi Silk House", "business_type": "private_limited",
                                                 "description": "Third-generation silk weavers from Kanchipuram supplying temple-border and bridal sarees.",
                                                 "categories": ["Sarees", "Fashion Products"], "contact_name": "Lakshmi Narayanan", "mobile": v1_mobile,
                                                 "email": v1_email, "city": "Chennai", "state": "Tamil Nadu", "website": "https://kanchisilk.demo.homegenies.test",
                                                 "consent": True, "password": PW["vendor"], "confirm_password": PW["vendor"]}), "v1 apply")
    app1 = run(lambda: db.vendor_applications.find_one({"mobile": v1_mobile}, {"_id": 0}))
    ok(c.post(f"/api/admin/vendor-applications/{app1['id']}/action", headers=H("admin"), json={"action": "review"}), "v1 review")
    v1 = ok(c.post(f"/api/admin/vendor-applications/{app1['id']}/action", headers=H("admin"), json={"action": "convert"}), "v1 convert")
    v1id = v1["vendor_id"]
    onboard_and_approve(v1id, sections_for(
        "Kanchi Silk House Private Limited", "Kanchi Silk House", "private_limited", ["manufacturer", "brand_owner"],
        "Handwoven Kanchipuram silk sarees, bridal collections and festive dupattas made in our own looms.", ["Sarees", "Fashion Products"],
        {"full_name": "Lakshmi Narayanan", "designation": "Managing Director", "mobile": v1_mobile, "email": v1_email},
        "AAACK1234F", "33AAACK1234F1Z9", {"line1": "12, Gandhi Road", "city": "Kanchipuram", "state": "Tamil Nadu", "pincode": "631501"},
        {"account_holder": "Kanchi Silk House Pvt Ltd", "bank_name": "Indian Bank", "account_number": "60123456789", "account_number_confirm": "60123456789",
         "ifsc": "IDIB000K001", "account_type": "current"}, {"cin": "U17110TN2011PTC081234"}),
        ["pan", "bank_proof", "address_proof", "identity", "gst", "business_registration"], 12.0)
    login_user("v1", v1_email, PW["vendor"])
    account("Vendor", "Vendor 1 Owner — Kanchi Silk House", "vendor owner", v1_email, PW["vendor"], "/vendor/login")

    # ---------------- VENDOR 2: admin-started onboarding -> approval -> owner invitation accepted
    v2_mobile, v2_email = "9820000201", "owner@gharessentials.demo.homegenies.test"
    v2 = ok(c.post("/api/admin/vendors/create", headers=H("admin"), json={"business_name": "Ghar Essentials", "full_name": "Rakesh Agarwal",
                                                                          "mobile": v2_mobile, "email": v2_email}), "v2 create")
    v2id = v2["vendor_id"]
    appr2 = onboard_and_approve(v2id, sections_for(
        "Ghar Essentials", "Ghar Essentials", "proprietorship", ["wholesaler", "distributor"],
        "Household cleaning, kitchen essentials and herbal personal-care products for everyday family needs.",
        ["Household Essentials", "Makeup, Beauty & Skincare"],
        {"full_name": "Rakesh Agarwal", "designation": "Proprietor", "mobile": v2_mobile, "email": v2_email},
        "ABCPA1234K", "07ABCPA1234K1Z5", {"line1": "88, Chandni Chowk", "city": "New Delhi", "state": "Delhi", "pincode": "110006"},
        {"account_holder": "Rakesh Agarwal", "bank_name": "HDFC Bank", "account_number": "50100987654321", "account_number_confirm": "50100987654321",
         "ifsc": "HDFC0000123", "account_type": "current"}), ["pan", "bank_proof", "address_proof", "identity", "gst"], 10.0)
    ok(c.post("/api/vendor/invitation/owner/accept", json={"token": appr2["invitation"]["token"], "password": PW["vendor"]}), "v2 accept invitation")
    login_user("v2", v2_email, PW["vendor"])
    account("Vendor", "Vendor 2 Owner — Ghar Essentials", "vendor owner", v2_email, PW["vendor"], "/vendor/login")

    # ---------------- VENDOR 3: approved, then SUSPENDED by admin (with a product)
    v3_mobile, v3_email = "9820000301", "owner@rangoli.demo.homegenies.test"
    ok(c.post("/api/vendor-applications", json={"business_name": "Rangoli Fashion Studio", "business_type": "proprietorship",
                                                 "description": "Block-printed kurtis and festive fashion from Jaipur.", "categories": ["Fashion Products"],
                                                 "contact_name": "Pooja Rathore", "mobile": v3_mobile, "email": v3_email, "city": "Jaipur",
                                                 "state": "Rajasthan", "website": "", "consent": True, "password": PW["vendor"],
                                                 "confirm_password": PW["vendor"]}), "v3 apply")
    app3 = run(lambda: db.vendor_applications.find_one({"mobile": v3_mobile}, {"_id": 0}))
    v3id = ok(c.post(f"/api/admin/vendor-applications/{app3['id']}/action", headers=H("admin"), json={"action": "convert"}), "v3 convert")["vendor_id"]
    onboard_and_approve(v3id, sections_for(
        "Rangoli Fashion Studio", "Rangoli Fashion Studio", "proprietorship", ["manufacturer"], "Block-printed kurtis and festive fashion from Jaipur.",
        ["Fashion Products"], {"full_name": "Pooja Rathore", "designation": "Proprietor", "mobile": v3_mobile, "email": v3_email},
        "BCDPR4321L", "08BCDPR4321L1Z2", {"line1": "21, Bapu Bazaar", "city": "Jaipur", "state": "Rajasthan", "pincode": "302003"},
        {"account_holder": "Pooja Rathore", "bank_name": "State Bank of India", "account_number": "30987654321", "account_number_confirm": "30987654321",
         "ifsc": "SBIN0000654", "account_type": "current"}), ["pan", "bank_proof", "address_proof", "identity", "gst"], 10.0)
    login_user("v3", v3_email, PW["vendor"])
    product("v3", {"sku": "RFS-KURTI-01", "name": "Block Print Cotton Kurti", "mrp": 1299, "selling_price": 999, "stock": 15, "category": "Fashion Products",
                   "description": "Hand block-printed cotton kurti.", "images": ["/brand/pillar-fashion.jpg"]})
    ok(c.post(f"/api/admin/vendors/{v3id}/decision", headers=H("admin"),
              json={"action": "suspend", "reason": "Demo: KYC document expired, awaiting renewal"}), "v3 suspend")
    account("Vendor", "Vendor 3 Owner — Rangoli (SUSPENDED)", "vendor owner", v3_email, PW["vendor"], "/vendor/login")

    # ---------------- VENDOR 4: applicant only (onboarding state; can sign in, cannot sell)
    v4_mobile, v4_email = "9820000401", "owner@banarasweaves.demo.homegenies.test"
    ok(c.post("/api/vendor-applications", json={"business_name": "Banaras Weaves Collective", "business_type": "partnership",
                                                 "description": "Cooperative of Varanasi weavers supplying Banarasi silk sarees.", "categories": ["Sarees"],
                                                 "contact_name": "Shabana Ansari", "mobile": v4_mobile, "email": v4_email, "city": "Varanasi",
                                                 "state": "Uttar Pradesh", "website": "", "consent": True, "password": PW["vendor"],
                                                 "confirm_password": PW["vendor"]}), "v4 apply")
    account("Vendor", "Vendor 4 — Banaras Weaves (APPLICATION / ONBOARDING)", "vendor applicant", v4_email, PW["vendor"], "/vendor/login")

    # ---------------- VENDOR 5: the isolated DEMO CATALOGUE vendor (work order Part 9). A clearly fictional demo supplier that owns the
    # 32 illustrative products below; no real business is implied. Onboarded through the same admin flow as vendor 2.
    v5_mobile, v5_email = "9820000501", "owner@catalogue.demo.homegenies.test"
    v5 = ok(c.post("/api/admin/vendors/create", headers=H("admin"), json={"business_name": "HOME GENIES Demo Catalogue (illustrative)",
                                                                          "full_name": "Demo Catalogue Owner", "mobile": v5_mobile, "email": v5_email}), "v5 create")
    v5id = v5["vendor_id"]
    appr5 = onboard_and_approve(v5id, sections_for(
        "HOME GENIES Demo Catalogue (illustrative)", "HOME GENIES Demo Catalogue", "proprietorship", ["wholesaler"],
        "Demo-only supplier holding the illustrative demo catalogue. Not a real business.",
        ["Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"],
        {"full_name": "Demo Catalogue Owner", "designation": "Proprietor", "mobile": v5_mobile, "email": v5_email},
        "ABCPD5555D", "07ABCPD5555D1Z1", {"line1": "1, Demo Street", "city": "New Delhi", "state": "Delhi", "pincode": "110001"},
        {"account_holder": "Demo Catalogue Owner", "bank_name": "Demo Bank", "account_number": "50100000000555", "account_number_confirm": "50100000000555",
         "ifsc": "HDFC0000555", "account_type": "current"}), ["pan", "bank_proof", "address_proof", "identity", "gst"], 10.0)
    ok(c.post("/api/vendor/invitation/owner/accept", json={"token": appr5["invitation"]["token"], "password": PW["vendor"]}), "v5 accept invitation")
    login_user("v5", v5_email, PW["vendor"])
    account("Vendor", f"Vendor 5 Owner — HOME GENIES Demo Catalogue ({len(DEMO_PRODUCTS)} illustrative products)", "vendor owner", v5_email, PW["vendor"], "/vendor/login")
    D = {}
    for row in DEMO_PRODUCTS:
        D[row[0]] = product("v5", product_body(row))
    REPORT["demo_catalogue"] = {"vendor_id": v5id, "products": len(D), "images": len({i for p in D.values() for i in p["images"]}),
                                "by_category": {cat: sum(1 for p in D.values() if p["category"] == cat) for cat in
                                                ("Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials")}}
    # an admin-curated "featured" section (two picks per category): the shop's Featured sort shows these first
    picks = ["banarasi-style-wedding-saree", "soft-silk-festive-saree", "festive-anarkali-kurti", "red-structured-handbag",
             "hydrating-moisturizer", "lavender-body-wash", "kitchen-storage-set", "decorative-table-lamp"]
    fs = ok(c.post("/api/admin/merch/sections", headers=H("admin"), json={
        "kind": "featured_products", "title": "Featured picks (demo)", "subtitle": "Chosen by the HOME GENIES team",
        "product_ids": [D[k]["id"] for k in picks], "limit": len(picks)}), "featured section")
    ok(c.post(f"/api/admin/merch/sections/{fs['id']}/status", headers=H("admin"), json={"action": "publish"}), "publish featured section")

    # ---------------- products
    P = {}
    P["kss"] = product("v1", {"sku": "KSH-KANJ-001", "name": "Kanjivaram Silk Saree — Temple Border", "mrp": 8999, "selling_price": 7499, "stock": 25,
                              "category": "Sarees", "description": "Pure mulberry silk with zari temple border. 6.3 m with blouse piece.",
                              "images": ["/brand/pillar-sarees.jpg"], "attributes": {"fabric": "Pure silk", "weave_style": "Kanjivaram", "length_m": 6.3}})
    P["ban"] = product("v1", {"sku": "KSH-BANG-002", "name": "Banarasi Georgette Saree", "mrp": 3999, "selling_price": 3299, "stock": 0,
                              "category": "Sarees", "description": "Lightweight georgette with Banarasi zari motifs.", "images": ["/brand/pillar-sarees.jpg"],
                              "variants": [{"sku": "KSH-BANG-002-MAR", "attributes": {"colour": "Maroon"}, "stock": 12},
                                           {"sku": "KSH-BANG-002-NAV", "attributes": {"colour": "Navy"}, "stock": 6}]})
    P["cot"] = product("v1", {"sku": "KSH-COTN-003", "name": "Cotton Handloom Saree — Daily Wear", "mrp": 1499, "selling_price": 1199, "stock": 40,
                              "category": "Sarees", "description": "Breathable handloom cotton for everyday wear.", "images": ["/brand/pillar-sarees.jpg"]})
    P["dup"] = product("v1", {"sku": "KSH-DUPT-004", "name": "Chanderi Silk Dupatta", "mrp": 999, "selling_price": 799, "stock": 4,
                              "category": "Fashion Products", "description": "Chanderi silk dupatta with gota border.", "images": ["/brand/pillar-fashion.jpg"]})
    P["kur"] = product("v1", {"sku": "KSH-KURT-005", "name": "Embroidered Kurti Set", "mrp": 2299, "selling_price": 1899, "stock": 0,
                              "category": "Fashion Products", "description": "Kurti with palazzo and dupatta.", "images": ["/brand/pillar-fashion.jpg"],
                              "variants": [{"sku": "KSH-KURT-005-S", "attributes": {"size": "S"}, "stock": 5},
                                           {"sku": "KSH-KURT-005-M", "attributes": {"size": "M"}, "stock": 0},
                                           {"sku": "KSH-KURT-005-L", "attributes": {"size": "L"}, "stock": 4}]})
    P["org"] = product("v1", {"sku": "KSH-ORGZ-006", "name": "Organza Party Wear Saree", "mrp": 4599, "selling_price": 3899, "stock": 0,
                              "category": "Sarees", "description": "Sheer organza with sequin work (currently out of stock).", "images": ["/brand/pillar-sarees.jpg"]})
    # Phase 5 demo: Rs 2,625 including 5 % GST = exactly Rs 2,500 excluding GST, so the 30 % benefit is exactly Rs 750 and the
    # 10 % sharing commission exactly Rs 250 (the threshold is on the value EXCLUDING GST)
    P["mys"] = product("v1", {"sku": "KSH-MYSR-009", "name": "Mysore Silk Saree — Classic Zari Border", "mrp": 3199, "selling_price": 2625,
                              "gst_percent": 5, "stock": 30, "category": "Sarees",
                              "description": "Pure Mysore crepe silk with a classic gold zari border. 6.3 m with blouse piece.",
                              "images": ["/brand/pillar-sarees.jpg"], "attributes": {"fabric": "Pure silk", "weave_style": "Mysore crepe", "length_m": 6.3}})
    product("v1", {"sku": "KSH-PAIT-007", "name": "Paithani Silk Saree (awaiting review)", "mrp": 12999, "selling_price": 10999, "stock": 6,
                   "category": "Sarees", "description": "Peacock-motif Paithani — submitted, waiting for admin review.", "images": ["/brand/pillar-sarees.jpg"]}, approve=False)
    product("v1", {"sku": "KSH-MISC-008", "name": "Silk Saree Cover Bag", "mrp": 499, "selling_price": 399, "stock": 20,
                   "category": "Fashion Products", "description": "Rejected demo product.", "images": []}, approve=False,
            reject_reason="Please add clear product photos and dimensions")
    P["flr"] = product("v2", {"sku": "GE-FLOOR-101", "name": "Herbal Floor Cleaner 1L", "mrp": 249, "selling_price": 199, "stock": 120,
                              "category": "Household Essentials", "description": "Neem and pine oil floor cleaner.", "images": ["/brand/pillar-household.jpg"]})
    P["kit"] = product("v2", {"sku": "GE-KITCH-102", "name": "Kitchen Essentials Combo", "mrp": 1299, "selling_price": 999, "stock": 30,
                              "category": "Household Essentials", "description": "Steel scrubbers, dish bar, microfibre cloths and jar set.",
                              "images": ["/brand/pillar-household.jpg"]})
    P["ubt"] = product("v2", {"sku": "GE-UBTAN-103", "name": "Ubtan Face Pack 100g", "mrp": 399, "selling_price": 329, "stock": 60,
                              "category": "Makeup, Beauty & Skincare", "description": "Turmeric and sandalwood face pack.", "images": ["/brand/pillar-beauty.jpg"]})
    P["lip"] = product("v2", {"sku": "GE-LIPS-104", "name": "Matte Lipstick", "mrp": 499, "selling_price": 399, "stock": 0,
                              "category": "Makeup, Beauty & Skincare", "description": "Long-wear matte lipstick.", "images": ["/brand/pillar-beauty.jpg"],
                              "variants": [{"sku": "GE-LIPS-104-ROSE", "attributes": {"shade": "Rose"}, "stock": 20},
                                           {"sku": "GE-LIPS-104-RED", "attributes": {"shade": "Classic Red"}, "stock": 18},
                                           {"sku": "GE-LIPS-104-NUDE", "attributes": {"shade": "Nude"}, "stock": 3}]})
    P["cop"] = product("v2", {"sku": "GE-COPPR-105", "name": "Copper Water Bottle 1L", "mrp": 899, "selling_price": 749, "stock": 3,
                              "category": "Household Essentials", "description": "Pure copper bottle (low stock).", "images": ["/brand/pillar-household.jpg"]})

    # ---------------- staff for vendor 1 (owner invites; each accepts with their own password)
    for i, (role, name) in enumerate((("store_manager", "Arjun Store Manager"), ("product_manager", "Divya Product Manager"),
                                      ("order_manager", "Karan Order Manager"), ("inventory_staff", "Meena Inventory Staff"),
                                      ("finance_viewer", "Suresh Finance Viewer"))):
        mobile = f"98300001{i:02d}"
        inv = ok(c.post("/api/vendor/staff/invitations", headers=H("v1"), json={"mobile": mobile, "full_name": name, "role": role}), f"invite {role}")
        ok(c.post("/api/vendor/staff/accept", json={"token": inv["token"], "mobile": mobile, "full_name": name, "password": PW["staff"]}), f"accept {role}")
        account("Vendor", f"Vendor 1 Staff — {name}", role, mobile, PW["staff"], "/vendor/login")

    # ---------------- HomeGenies (owner decisions 2026-12-15): register (application) -> admin suitability assessment and approval ->
    # FIRST qualifying personal purchase (>= Rs 2,500 excluding GST), which earns the 30 % benefit once and unlocks sharing. The
    # inviter / team structure is retired, so nobody registers "under" anybody and no invitation is recorded.
    g = {}
    g["meera"] = register_genie("meera", "Meera Iyer", "9840000101", "meera@demo.homegenies.test", "", PW["genie"])
    addr_g = {"full_name": "Meera Iyer", "mobile": "9840000101", "line1": "Flat 3B, Lodhi Colony", "city": "New Delhi", "state": "Delhi", "pincode": "110003"}

    def approve_hg(key):
        ok(c.post(f"/api/admin/activations/{g[key]['id']}/approve", headers=H("admin"),
                  json={"assessment_note": "Demo assessment: identity and suitability reviewed (illustrative)."}), f"approve {key}")

    def activate(key, addr, items):
        approve_hg(key)                                       # approval first, no purchase needed
        o = order(key, addr, items)                           # then the qualifying purchase (30 % benefit, once)
        pay(key, o["id"], f"DEMOUPI{o['order_number']}")
        return o

    act = {"meera": activate("meera", addr_g, [{"product_id": P["kss"]["id"], "quantity": 1}])}
    g["anita"] = register_genie("anita", "Anita Verma", "9840000102", "anita@demo.homegenies.test", "", PW["genie"])
    act["anita"] = activate("anita", {**addr_g, "full_name": "Anita Verma", "mobile": "9840000102"}, [{"product_id": P["kit"]["id"], "quantity": 3}])
    g["priya"] = register_genie("priya", "Priya Sharma", "9840000103", "priya@demo.homegenies.test", "", PW["genie"])
    act["priya"] = activate("priya", {**addr_g, "full_name": "Priya Sharma", "mobile": "9840000103"},
                            [{"product_id": P["ban"]["id"], "quantity": 1, "variant_sku": "KSH-BANG-002-MAR"}])
    g["neha"] = register_genie("neha", "Neha Gupta", "9840000104", "neha@demo.homegenies.test", "", PW["genie"])
    for key, label in (("priya", "Home Genie 1 — Priya Sharma (ACTIVE, main)"), ("neha", "Home Genie 2 — Neha Gupta (NEW, not yet activated)"),
                       ("anita", "Home Genie 3 — Anita Verma (EARNINGS / WALLET demo)"), ("meera", "Home Genie 4 — Meera Iyer (ACTIVE)")):
        account("Home Genies", label, "distributor (HomeGenie)", g[key]["mobile"], PW["genie"], "/login")
    # the activation orders are delivered by the vendors
    fulfil("v1", act["meera"]["id"], ["accepted", "packed", "dispatched", "delivered"])
    fulfil("v2", act["anita"]["id"], ["accepted", "packed", "dispatched", "delivered"])
    fulfil("v1", act["priya"]["id"], ["accepted", "packed", "dispatched", "delivered"])

    # ---------------- customers (shoppers; RED accounts that are not HomeGenies)
    for key, name, mobile in (("rohit", "Rohit Mehra", "9810000101"), ("kavita", "Kavita Joshi", "9810000102"), ("imran", "Imran Khan", "9810000103")):
        register_genie(key, name, mobile, f"{key}@demo.homegenies.test", "", PW["customer"])
        account("Customer / Shop", f"Customer — {name}", "customer (buyer)", mobile, PW["customer"], "/login")
    pr, an = g["priya"]["distributor_id"], g["anita"]["distributor_id"]

    # ---------------- PHASE A (release window 0): sales through HomeGenie links, delivered -> commissions released by the job
    a1 = order("rohit", ADDR["Rohit"], [{"product_id": P["cot"]["id"], "quantity": 2}], seller=pr)
    pay("rohit", a1["id"], f"DEMOUPI{a1['order_number']}")
    fulfil("v1", a1["id"], ["accepted", "packed", "dispatched", "delivered"])
    a2 = order("kavita", ADDR["Kavita"], [{"product_id": P["kit"]["id"], "quantity": 2}, {"product_id": P["flr"]["id"], "quantity": 3}], seller=an)
    pay("kavita", a2["id"], f"DEMOUPI{a2['order_number']}")
    fulfil("v2", a2["id"], ["accepted", "packed", "dispatched", "delivered"])
    a3 = order("imran", ADDR["Imran"], [{"product_id": P["kss"]["id"], "quantity": 1}], seller=pr)
    pay("imran", a3["id"], f"DEMOUPI{a3['order_number']}")
    fulfil("v1", a3["id"], ["accepted", "packed", "dispatched", "delivered"])
    # ---------------- DEMO SCENARIOS (work order Part 9) in the demo catalogue, still in the release-window-0 phase
    # 5: Priya (already qualified) buys for herself again -> no second 30 % benefit and nobody's 10 % (benefit = first purchase only)
    s5 = order("priya", {**addr_g, "full_name": "Priya Sharma", "mobile": "9840000103"}, [{"product_id": D["electric-kettle"]["id"], "quantity": 1}])
    pay("priya", s5["id"], f"DEMOUPI{s5['order_number']}")
    fulfil("v5", s5["id"], ["accepted", "packed", "dispatched", "delivered"])
    # 6: Priya creates her link for a demo product;  7: a new shopper opens it;  8: buys through it;  9: Priya earns 10 %
    link = ok(c.post("/api/homegenie/links", headers=H("priya"), json={"product_id": D["everyday-cotton-saree"]["id"]}), "priya link")["link"]
    register_genie("asha", "Asha Nair", "9810000104", "asha@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Asha Nair (bought through Priya's link)", "customer (buyer)", "9810000104", PW["customer"], "/login")
    seen = ok(c.post(f"/api/marketing/visit/{link['code']}", headers=H("asha"), json={"visitor": "demo-asha"}), "asha opens the link")
    s8 = ok(c.post("/api/orders", headers=H("asha"), json={"items": [{"product_id": D["everyday-cotton-saree"]["id"], "quantity": 2}],
                                                            "address": {**ADDR["Rohit"], "full_name": "Asha Nair", "mobile": "9810000104"},
                                                            "payment_method": "online", "attribution_token": seen["referral"]["token"]}), "asha order")
    pay("asha", s8["id"], f"DEMOUPI{s8['order_number']}")
    fulfil("v5", s8["id"], ["accepted", "packed", "dispatched", "delivered"])
    # 1: a regular shopper browses and buys from the demo catalogue (no HomeGenie link)
    register_genie("sunita", "Sunita Rao", "9810000105", "sunita@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Sunita Rao (regular shopper)", "customer (buyer)", "9810000105", PW["customer"], "/login")
    s1 = order("sunita", {**ADDR["Kavita"], "full_name": "Sunita Rao", "mobile": "9810000105"},
               [{"product_id": D["gentle-face-cleanser"]["id"], "quantity": 1}, {"product_id": D["kitchen-storage-set"]["id"], "quantity": 1}])
    pay("sunita", s1["id"], f"DEMOUPI{s1['order_number']}")
    fulfil("v5", s1["id"], ["accepted", "packed", "dispatched", "delivered"])
    # ---------------- PHASE 5 FINANCIAL DEMO, part 1 (release window 0 -> these earnings are RELEASED by the job below)
    # P5-1: Sneha is approved, then makes her first qualifying purchase: 1 x Rs 2,625 saree = Rs 2,500 excl. GST -> 30 % = Rs 750
    g["sneha"] = register_genie("sneha", "Sneha Kapoor", "9840000107", "sneha@demo.homegenies.test", "", PW["genie"])
    addr_s = {"full_name": "Sneha Kapoor", "mobile": "9840000107", "line1": "D-402, Prestige Shantiniketan", "city": "Bengaluru",
              "state": "Karnataka", "pincode": "560048"}
    act["sneha"] = activate("sneha", addr_s, [{"product_id": P["mys"]["id"], "quantity": 1}])
    fulfil("v1", act["sneha"]["id"], ["accepted", "packed", "dispatched", "delivered"])
    # P5-2: a customer buys the same saree through Sneha's link -> 10 % of Rs 2,500 excl. GST = Rs 250
    link_s = ok(c.post("/api/homegenie/links", headers=H("sneha"), json={"product_id": P["mys"]["id"]}), "sneha link")["link"]
    register_genie("vikram", "Vikram Singh", "9810000109", "vikram@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Vikram Singh (bought through Sneha's link: Rs 250 released)", "customer (buyer)", "9810000109",
            PW["customer"], "/login")
    addr_v = {"full_name": "Vikram Singh", "mobile": "9810000109", "line1": "17, Koramangala 5th Block", "city": "Bengaluru",
              "state": "Karnataka", "pincode": "560095"}
    seen_v = ok(c.post(f"/api/marketing/visit/{link_s['code']}", headers=H("vikram"), json={"visitor": "demo-vikram"}), "vikram opens sneha's link")
    p52 = ok(c.post("/api/orders", headers=H("vikram"), json={"items": [{"product_id": P["mys"]["id"], "quantity": 1}], "address": addr_v,
                                                              "payment_method": "online", "attribution_token": seen_v["referral"]["token"]}), "vikram order")
    pay("vikram", p52["id"], f"DEMOUPI{p52['order_number']}")
    fulfil("v1", p52["id"], ["accepted", "packed", "dispatched", "delivered"])
    # P5-3: Kavya qualifies the same way (Rs 750 released); she is put under compliance review later in the seed
    g["kavya"] = register_genie("kavya", "Kavya Reddy", "9840000108", "kavya@demo.homegenies.test", "", PW["genie"])
    addr_k = {"full_name": "Kavya Reddy", "mobile": "9840000108", "line1": "8-2-293, Road No. 12, Banjara Hills", "city": "Hyderabad",
              "state": "Telangana", "pincode": "500034"}
    act["kavya"] = activate("kavya", addr_k, [{"product_id": P["mys"]["id"], "quantity": 1}])
    fulfil("v1", act["kavya"]["id"], ["accepted", "packed", "dispatched", "delivered"])
    release_commissions("phaseA")
    ok(c.put("/api/admin/settings", headers=H("super"), json={"return_window_days": 7, "return_window_reason": "Demo database only: restore the 7-day window"}), "window back to 7")
    ok(c.put("/api/admin/returns/policy", headers=H("super"), json={**ret_keep, "window_days": int(ret_pol.get("window_days") or 7),
                                                                     "reason": "Demo database only: restore the return window"}), "returns window back (phase B)")

    # ---------------- PHASE B (normal 7-day window): pending earnings and every operational state
    b1 = order("rohit", ADDR["Rohit"], [{"product_id": P["ban"]["id"], "quantity": 1, "variant_sku": "KSH-BANG-002-NAV"},
                                          {"product_id": P["ubt"]["id"], "quantity": 2}, {"product_id": P["lip"]["id"], "quantity": 1, "variant_sku": "GE-LIPS-104-ROSE"}],
               seller=pr)                                                                    # MULTI-VENDOR order
    pay("rohit", b1["id"], f"DEMOUPI{b1['order_number']}")
    fulfil("v1", b1["id"], ["accepted", "packed", "dispatched"])                              # V1 part in transit
    fulfil("v2", b1["id"], ["accepted"])                                                      # V2 part accepted
    b2 = order("imran", ADDR["Imran"], [{"product_id": P["dup"]["id"], "quantity": 1}], seller=pr)
    pay("imran", b2["id"], f"DEMOUPI{b2['order_number']}")                                     # V1: NEW, awaiting acceptance
    b3 = order("kavita", ADDR["Kavita"], [{"product_id": P["kur"]["id"], "quantity": 1, "variant_sku": "KSH-KURT-005-L"}], seller=pr)
    pay("kavita", b3["id"], f"DEMOUPI{b3['order_number']}")
    fulfil("v1", b3["id"], ["accepted", "packed"])                                            # V1: packed
    b4 = order("rohit", ADDR["Rohit"], [{"product_id": P["kss"]["id"], "quantity": 1}], seller=pr)
    pay("rohit", b4["id"], f"DEMOUPI{b4['order_number']}")
    fulfil("v1", b4["id"], ["accepted", "packed", "dispatched", "delivered"])                # V1: delivered -> return requested
    ret = ok(c.post(f"/api/orders/{b4['id']}/returns", headers=H("rohit"),
                    json={"kind": "return", "items": [{"product_id": P["kss"]["id"], "quantity": 1}], "reason": "Colour differs from the photo (demo)"}),
             "return request")
    ret = ret["cases"][0]                                     # one return case per vendor in the order
    ok(c.post(f"/api/vendor/returns/{ret['id']}/action", headers=H("v1"), json={"action": "approve", "note": "Return approved, please ship it back"}),
       "vendor approves return")
    b5 = order("imran", ADDR["Imran"], [{"product_id": P["cot"]["id"], "quantity": 1}])
    pay("imran", b5["id"], f"DEMOUPI{b5['order_number']}")
    fulfil("v1", b5["id"], ["rejected"])                                                      # vendor rejection -> refund case for finance
    b6 = order("kavita", ADDR["Kavita"], [{"product_id": P["flr"]["id"], "quantity": 2}, {"product_id": P["ubt"]["id"], "quantity": 1}], seller=pr, cod=True)
    fulfil("v2", b6["id"], ["accepted", "packed", "dispatched", "delivered"])                # COD delivered...
    cod_total = run(lambda: db.orders.find_one({"id": b6["id"]}, {"_id": 0, "total": 1}))["total"]
    ok(c.post(f"/api/orders/{b6['id']}/cod-collected", headers=H("admin"),
              json={"amount_collected": cod_total, "evidence_type": "courier_confirmation", "evidence_reference": f"DEMO-COD-{b6['order_number']}",
                    "note": "Courier remittance confirmed (demo)"}), "cod collected")
    b7 = order("kavita", ADDR["Kavita"], [{"product_id": P["cop"]["id"], "quantity": 1}], seller=an, cod=True)
    fulfil("v2", b7["id"], ["accepted"])                                                      # COD accepted, not yet delivered
    b8 = order("neha", {**ADDR["Rohit"], "full_name": "Neha Gupta", "mobile": "9840000104"}, [{"product_id": P["ubt"]["id"], "quantity": 1}])
    pay("neha", b8["id"], f"DEMOUPI{b8['order_number']}")                                      # new HomeGenie's own small purchase
    order("imran", ADDR["Imran"], [{"product_id": P["kss"]["id"], "quantity": 1}], seller=pr)  # awaiting payment (online, unpaid)
    # ---------------- PHASE 5 FINANCIAL DEMO, part 2 (7-day window -> these earnings stay PENDING)
    # P5-4: a second customer buys through Sneha's link, delivered inside the return window -> Rs 250 PENDING
    register_genie("pallavi", "Pallavi Deshmukh", "9810000110", "pallavi@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Pallavi Deshmukh (bought through Sneha's link: Rs 250 pending)", "customer (buyer)", "9810000110",
            PW["customer"], "/login")
    seen_pl = ok(c.post(f"/api/marketing/visit/{link_s['code']}", headers=H("pallavi"), json={"visitor": "demo-pallavi"}), "pallavi opens sneha's link")
    p54 = ok(c.post("/api/orders", headers=H("pallavi"), json={
        "items": [{"product_id": P["mys"]["id"], "quantity": 1}], "payment_method": "online", "attribution_token": seen_pl["referral"]["token"],
        "address": {"full_name": "Pallavi Deshmukh", "mobile": "9810000110", "line1": "Flat 12, Shivaji Nagar", "city": "Pune",
                    "state": "Maharashtra", "pincode": "411005"}}), "pallavi order")
    pay("pallavi", p54["id"], f"DEMOUPI{p54['order_number']}")
    fulfil("v1", p54["id"], ["accepted", "packed", "dispatched", "delivered"])
    # P5-5: Nisha qualifies with the Rs 2,625 saree, delivered inside the window -> her Rs 750 benefit is PROVISIONAL / pending
    g["nisha"] = register_genie("nisha", "Nisha Bansal", "9840000109", "nisha@demo.homegenies.test", "", PW["genie"])
    act["nisha"] = activate("nisha", {"full_name": "Nisha Bansal", "mobile": "9840000109", "line1": "House 221, Sector 15", "city": "Chandigarh",
                                      "state": "Chandigarh", "pincode": "160015"}, [{"product_id": P["mys"]["id"], "quantity": 1}])
    fulfil("v1", act["nisha"]["id"], ["accepted", "packed", "dispatched", "delivered"])
    # P5-6: Ritu's qualifying purchase is paid, the vendor cannot supply it and finance refunds it -> 30 % reversed in full and a
    #       PURCHASE-RELATED SUSPENSION stays on (no replacement purchase yet): links work, withdrawals are paused
    g["ritu"] = register_genie("ritu", "Ritu Malhotra", "9840000110", "ritu@demo.homegenies.test", "", PW["genie"])
    act["ritu"] = activate("ritu", {"full_name": "Ritu Malhotra", "mobile": "9840000110", "line1": "B-9, Civil Lines", "city": "Jaipur",
                                    "state": "Rajasthan", "pincode": "302006"}, [{"product_id": P["mys"]["id"], "quantity": 1}])
    fulfil("v1", act["ritu"]["id"], ["rejected"])
    case_r = run(lambda: db.refund_cases.find_one({"order_id": act["ritu"]["id"]}, {"_id": 0}))
    ok(c.post(f"/api/admin/refund-cases/{case_r['id']}/action", headers=H("accounts"), json={"action": "initiate", "method": "manual"}),
       "ritu refund initiate")
    ok(c.post(f"/api/admin/refund-cases/{case_r['id']}/action", headers=H("super"), json={
        "action": "confirm", "reference": f"DEMOREF{act['ritu']['order_number']}", "confirmation_type": "manual_reconciliation",
        "note": "Demo only: simulated refund, no money moved"}), "ritu refund confirm")
    # P5-7: Swati is approved but her only purchase (Rs 1,199 incl. GST) is below Rs 2,500 excl. GST -> approved, NOT qualified
    g["swati"] = register_genie("swati", "Swati Joshi", "9840000111", "swati@demo.homegenies.test", "", PW["genie"])
    approve_hg("swati")
    sw = order("swati", {"full_name": "Swati Joshi", "mobile": "9840000111", "line1": "14, Ashok Nagar", "city": "Indore",
                         "state": "Madhya Pradesh", "pincode": "452001"}, [{"product_id": P["cot"]["id"], "quantity": 1}])
    pay("swati", sw["id"], f"DEMOUPI{sw['order_number']}")
    for key, label in (("sneha", "Home Genie 7 — Sneha Kapoor (PHASE 5 FINANCE DEMO: Rs 750 benefit + Rs 250 commissions, withdrawals)"),
                       ("kavya", "Home Genie 8 — Kavya Reddy (COMPLIANCE SUSPENDED: withdrawals and rewards blocked)"),
                       ("nisha", "Home Genie 9 — Nisha Bansal (qualified, Rs 750 benefit PENDING in the return window)"),
                       ("ritu", "Home Genie 10 — Ritu Malhotra (PURCHASE SUSPENDED: qualifying purchase refunded)"),
                       ("swati", "Home Genie 11 — Swati Joshi (approved, NOT yet qualified: purchase below Rs 2,500 excl. GST)")):
        account("Home Genies", label, "distributor (HomeGenie)", g[key]["mobile"], PW["genie"], "/login")

    # ---------------- wallets: KYC, withdrawals (approver != payer)
    for key, pan_, acct in (("meera", "AAAPI1111A", "11112222333301"), ("anita", "AAAPV2222B", "11112222333302"), ("priya", "AAAPS3333C", "11112222333303"),
                            ("sneha", "AAAPK4444D", "11112222333304"), ("kavya", "AAAPR5555E", "11112222333305"),
                            ("nisha", "AAAPB6666F", "11112222333306"), ("ritu", "AAAPM7777G", "11112222333307")):
        ok(c.post("/api/kyc", headers=H(key), json={"pan": pan_, "aadhaar": "123412341234", "account_holder_name": g[key]["full_name"],
                                                      "bank_account": acct, "ifsc": "SBIN0000001", "bank_name": "State Bank of India"}), f"kyc {key}")
        ok(c.put(f"/api/admin/kyc/{g[key]['id']}", headers=H("admin"), json={"action": "verify"}), f"verify kyc {key}")
    wal = {k: ok(c.get("/api/wallet", headers=H(k)), f"wallet {k}") for k in ("meera", "anita", "priya")}
    if wal["anita"].get("available_balance", 0) >= 50:
        w = ok(c.post("/api/withdrawals", headers=H("anita"), json={"amount": 50}), "anita withdrawal")
        ok(c.put(f"/api/admin/withdrawals/{w['id']}", headers=H("accounts"), json={"action": "approve", "note": "Demo approval"}), "approve withdrawal")
        ok(c.put(f"/api/admin/withdrawals/{w['id']}", headers=H("super"), json={"action": "mark_paid", "note": "Demo payout",
                                                                                "payout_reference": f"DEMOUTR{w['id'][:8].upper()}"}), "pay withdrawal")
    if wal["priya"].get("available_balance", 0) >= 100:
        ok(c.post("/api/withdrawals", headers=H("priya"), json={"amount": 100}), "priya withdrawal (left requested)")
    else:
        REPORT["notes"].append(f"Priya's available balance {wal['priya'].get('available_balance')} < 100: no withdrawal request created")
    # P5-8: Sneha's withdrawals (Rs 750 benefit + Rs 250 commission released = Rs 1,000 available). No minimum amount. Approver != payer.
    def wd(amount):
        return ok(c.post("/api/withdrawals", headers=H("sneha"), json={"amount": amount}), f"sneha withdrawal {amount}")

    def review(w, action, who, **extra):
        return ok(c.put(f"/api/admin/withdrawals/{w['id']}", headers=H(who), json={"action": action, **extra}), f"withdrawal {action}")
    w_fail = wd(400)                                                   # requested -> approved -> paid -> the bank returned it
    review(w_fail, "approve", "accounts", note="KYC and bank account verified (demo)")
    review(w_fail, "mark_paid", "super", note="NEFT sent (demo)", payout_reference=f"DEMOUTR{w_fail['id'][:8].upper()}")
    review(w_fail, "mark_failed", "accounts", note="Bank returned the transfer: beneficiary account closed (demo)")
    w_rej = wd(200)                                                    # rejected with the written reason she sees
    review(w_rej, "reject", "accounts", note="Bank account name on the request does not match the verified KYC name (demo)")
    w_paid = wd(300)                                                   # paid and final
    review(w_paid, "approve", "accounts", note="KYC and bank account verified (demo)")
    review(w_paid, "mark_paid", "super", note="NEFT sent (demo)", payout_reference=f"DEMOUTR{w_paid['id'][:8].upper()}")
    w_appr = wd(150)                                                   # approved, waiting for a second finance user to pay it
    review(w_appr, "approve", "accounts", note="KYC and bank account verified (demo)")
    REPORT["phase5_withdrawals"] = {"failed_payout": w_fail["request_number"], "rejected": w_rej["request_number"],
                                    "paid": w_paid["request_number"], "approved_awaiting_payout": w_appr["request_number"]}

    # ---------------- vendor finance: settlement policy, one PAID settlement (V2) and one REQUESTED settlement (V1)
    ok(c.put("/api/admin/finance/policy", headers=H("accounts"), json={"active": True, "require_dual_approval": True, "min_settlement": 0,
                                                                       "cod_overdue_days": 7, "notes": "Demo settlement policy"}), "settlement policy")
    # Decision 3 / D-05: vendor money is payable only after the customer return window. In the DEMO database the super admin
    # opens the window to 0 (with a reason) just for this step, so one settlement can be shown paid, then restores it.
    pol = run(__import__("returns_routes").get_returns_policy)
    keep = {k: pol.get(k) for k in ("enabled", "excluded_categories", "notes") if pol.get(k) is not None}
    ok(c.put("/api/admin/returns/policy", headers=H("super"), json={**keep, "window_days": 0,
                                                                     "reason": "Demo database only: show a paid settlement"}), "returns window 0")
    s2 = ok(c.post("/api/admin/finance/settlements", headers=H("accounts"), json={"vendor_id": v2id, "amount": 500, "note": "Demo settlement"}), "v2 settlement")
    ok(c.post(f"/api/admin/finance/settlements/{s2['id']}/action", headers=H("super"), json={"action": "approve", "note": "Demo approval"}), "approve settlement")
    ok(c.post(f"/api/admin/finance/settlements/{s2['id']}/action", headers=H("accounts"), json={"action": "mark_paid", "reference": f"DEMONEFT{s2['number']}"}),
       "pay settlement")
    ok(c.post("/api/admin/finance/settlements", headers=H("accounts"), json={"vendor_id": v1id, "amount": 1000, "note": "Demo settlement awaiting approval"}),
       "v1 settlement")
    ok(c.put("/api/admin/returns/policy", headers=H("super"), json={**keep, "window_days": int(pol.get("window_days") or 7),
                                                                     "reason": "Demo database only: restore the return window"}), "returns window back")

    # ---------------- PHASE 5 FINANCIAL DEMO, part 3: manual money needs evidence and a SUPER ADMIN checker (maker != checker)
    def approve(appr, who, note):
        return ok(c.post(f"/api/admin/finance/approvals/{appr['approval']['id']}/approve", headers=H(who), json={"note": note}), "approve")
    mc1 = ok(c.post("/api/admin/wallet/credit", headers=H("accounts"), json={
        "distributor_id": g["sneha"]["distributor_id"], "amount": 100, "request_id": f"{BATCH}-mc1",
        "reason": "Goodwill credit: customer order delivered 6 days late (demo)", "evidence": "Support ticket DEMO-TKT-1042"}), "manual credit 1")
    approve(mc1, "super", "Checked the ticket and the delivery delay (demo)")
    mc2 = ok(c.post("/api/admin/wallet/credit", headers=H("accounts"), json={
        "distributor_id": g["nisha"]["distributor_id"], "amount": 75, "request_id": f"{BATCH}-mc2",
        "reason": "Goodwill credit: damaged packaging on delivery (demo)", "evidence": "Support ticket DEMO-TKT-1057 with photo"}), "manual credit 2")
    va1 = ok(c.post(f"/api/admin/finance/vendors/{v1id}/adjustments", headers=H("accounts"), json={
        "amount": 250, "reason": "Reimbursement: return pickup courier charge paid by the vendor (demo)", "idempotency_key": f"{BATCH}-va1",
        "evidence": "Courier invoice DEMO-INV-5531"}), "vendor adjustment 1")
    approve(va1, "super", "Courier invoice checked (demo)")
    va2 = ok(c.post(f"/api/admin/finance/vendors/{v2id}/adjustments", headers=H("accounts"), json={
        "amount": -120, "reason": "Recovery: one floor cleaner short-shipped on a delivered order (demo)", "idempotency_key": f"{BATCH}-va2",
        "evidence": "Customer complaint DEMO-TKT-1063 and packing photo"}), "vendor adjustment 2")
    REPORT["phase5_approvals"] = {"credit_approved": mc1["approval"]["id"], "credit_pending": mc2["approval"]["id"],
                                  "vendor_adjustment_approved": va1["approval"]["id"], "vendor_adjustment_pending": va2["approval"]["id"]}

    # ---------------- support ticket (vendor 1) with an admin reply
    t = ok(c.post("/api/vendor/support/tickets", headers=H("v1"), json={"category": "settlement", "subject": "When will my first settlement be paid?",
                                                                         "body": "Hello team, please confirm the settlement schedule for this month."}), "ticket")
    ok(c.post(f"/api/admin/support/tickets/{t['id']}/reply", headers=H("support"), json={"body": "Settlements are processed monthly after approval (demo reply)."}),
       "ticket reply")

    # ---------------- DEMO SCENARIOS continued
    # 3 + 4: a new HomeGenie applies; before approval her Rs 2,500+ purchase earns nothing; she waits for the admin's assessment
    g["kiran"] = register_genie("kiran", "Kiran Desai", "9840000105", "kiran@demo.homegenies.test", "", PW["genie"])
    s3 = order("kiran", {**addr_g, "full_name": "Kiran Desai", "mobile": "9840000105"}, [{"product_id": D["soft-silk-festive-saree"]["id"], "quantity": 1}])
    pay("kiran", s3["id"], f"DEMOUPI{s3['order_number']}")
    account("Home Genies", "Home Genie 5 — Kiran Desai (application waiting: assess and approve her in Admin > Activations)", "distributor (HomeGenie)",
            "9840000105", PW["genie"], "/login")
    # 10 + 11: an admin creates a promotion, a second admin approves it, it is published, and HomeGenie sharing is enabled with a reason
    from datetime import timedelta
    start, end = datetime.now(timezone.utc) - timedelta(hours=1), datetime.now(timezone.utc) + timedelta(days=30)
    cp = ok(c.post("/api/admin/marketing/campaigns", headers=H("admin"), json={
        "name": "Festive sarees (demo)", "summary": "Illustrative demo promotion", "starts_at": start.isoformat(), "ends_at": end.isoformat(),
        "audience": "all", "categories": ["Sarees"], "product_ids": [], "min_order_paise": 0,
        "banner": {"title": "Festive sarees", "subtitle": "Demo promotion", "image_desktop": "/demo/products/soft-silk-festive-saree.webp",
                   "alt": "Illustration of a festive silk saree (demo image)", "link": "/app/products?category=Sarees"},
        "message": None, "coupon": None,
        "terms": {"refund_rule": "Refunds follow the normal return policy", "cancellation_rule": "Cancelling an order follows the normal rules"}}), "campaign")
    ok(c.post(f"/api/admin/marketing/campaigns/{cp['id']}/action", headers=H("admin"), json={"action": "submit"}), "campaign submit")
    ok(c.post(f"/api/admin/marketing/campaigns/{cp['id']}/action", headers=H("super"), json={"action": "approve"}), "campaign approve")
    cp = ok(c.post(f"/api/admin/marketing/campaigns/{cp['id']}/action", headers=H("admin"), json={"action": "publish"}), "campaign publish")
    ok(c.post(f"/api/admin/marketing/campaigns/{cp['id']}/sharing", headers=H("admin"),
              json={"enabled": True, "reason": "Demo: let HomeGenies share the festive sarees", "version": cp["version"]}), "campaign sharing")
    # 12: Priya sees it in her promotions (sharing itself happens on her device; nothing is recorded until someone opens the link)
    REPORT["demo_promotions_for_priya"] = len(ok(c.get("/api/homegenie/promotions", headers=H("priya")), "priya promotions")["items"])
    # 14: reward catalogue: two planned placeholders and one demo-only reward; redemption is opened IN THE DEMO DATABASE ONLY
    rw = {}
    for item in DEMO_REWARDS:
        body = {**item, "status": "draft" if item["status"] == "available" else item["status"]}
        rw[item["name"]] = ok(c.post("/api/admin/rewards/items", headers=H("admin"), json=body), "reward item")
        if item["status"] == "available":                     # a finance admin who did not create it makes it redeemable
            it = rw[item["name"]]
            ok(c.put(f"/api/admin/rewards/items/{it['id']}", headers=H("accounts"), json={**item, "version": it["version"]}), "reward available")
    ok(c.post("/api/admin/rewards/redemption-switch", headers=H("super"), json={"enabled": True, "reason": "Demo database only: try the reward flow"}),
       "rewards on (demo)")
    demo_reward = next(v for k, v in rw.items() if k.startswith("Demo reward"))
    if ok(c.get("/api/rewards/catalogue", headers=H("priya")), "catalogue")["points_available"] >= 100:
        ok(c.post("/api/rewards/redeem", headers=H("priya"), json={"item_id": demo_reward["id"], "idempotency_key": f"demo-{BATCH}-priya"}),
           "priya reward request")
    else:
        REPORT["notes"].append("Priya has fewer than 100 available points: no demo reward request created")
    # Vendor promotion proposal from the demo vendor, sent for review (Admin > Vendor promotions decides)
    vp = ok(c.post("/api/vendor/promotions", headers=H("v5"), json={
        "title": "Household week (demo)", "description": "Illustrative vendor-funded proposal", "scope": "category", "category": "Household Essentials",
        "product_ids": [], "discount": {"kind": "percent", "percent": 10, "max_discount_paise": 20000}, "vendor_funding_pct": 100,
        "funding_note": "Demo: the vendor funds the whole discount", "starts_at": start.isoformat(), "ends_at": end.isoformat()}), "vendor proposal")
    ok(c.post(f"/api/vendor/promotions/{vp['id']}/submit", headers=H("v5"), json={"version": vp["version"]}), "vendor proposal submit")
    # ---------------- PHASE 5 FINANCIAL DEMO, part 4: compliance suspension (an Admin, with reason and evidence)
    ok(c.post(f"/api/admin/homegenies/{g['kavya']['id']}/compliance-suspension", headers=H("admin"), json={
        "reason": "Several orders from one address under different customer names: possible self-ordering (demo review)",
        "evidence": ["Order address report DEMO-RPT-221", "Fraud review ticket DEMO-FR-014"]}), "kavya compliance suspension")
    k_wd = c.post("/api/withdrawals", headers=H("kavya"), json={"amount": 100})
    k_rd = c.post("/api/rewards/redeem", headers=H("kavya"), json={"item_id": demo_reward["id"], "idempotency_key": f"demo-{BATCH}-kavya"})
    k_link = c.post("/api/homegenie/links", headers=H("kavya"), json={"product_id": P["mys"]["id"]})
    REPORT["phase5_compliance"] = {"withdrawal_http": k_wd.status_code, "redemption_http": k_rd.status_code,
                                   "link_still_works_http": k_link.status_code}
    if k_wd.status_code != 403 or k_rd.status_code != 403 or k_link.status_code != 200:
        raise SystemExit(f"FAILED: compliance suspension effects: {REPORT['phase5_compliance']} {k_wd.text[:200]} {k_rd.text[:200]}")
    # ---------------- DEMO SCENARIOS 15-20 (work order 2026-12-11 Part 10). Simulated (manual UPI demo reference) payments only.
    from hg_admin import state_of
    C = lambda q: run(lambda: db.commissions.find(q, {"_id": 0}).to_list(50))             # noqa: E731
    checks = {}
    # 15: a simulated payment produced Priya's 10 % on Asha's order and the release job FINALISED it (phase A, window 0)
    checks["15_finalised"] = [state_of(x) for x in C({"order_id": s8["id"]})]
    # 16: a purchase through Anita's link is paid, then the vendor cannot supply it and finance refunds it (maker != checker):
    #     Anita's pending 10 % is REVERSED in full
    link_a = ok(c.post("/api/homegenie/links", headers=H("anita"), json={"product_id": D["home-cleaning-kit"]["id"]}), "anita link")["link"]
    register_genie("deepa", "Deepa Menon", "9810000106", "deepa@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Deepa Menon (refunded, then bought again: Anita stays her HomeGenie)", "customer (buyer)",
            "9810000106", PW["customer"], "/login")
    addr_d = {**ADDR["Kavita"], "full_name": "Deepa Menon", "mobile": "9810000106"}
    seen_a = ok(c.post(f"/api/marketing/visit/{link_a['code']}", headers=H("deepa"), json={"visitor": "demo-deepa"}), "deepa opens anita's link")
    s16 = ok(c.post("/api/orders", headers=H("deepa"), json={"items": [{"product_id": D["home-cleaning-kit"]["id"], "quantity": 1}],
                                                             "address": addr_d, "payment_method": "online",
                                                             "attribution_token": seen_a["referral"]["token"]}), "deepa order")
    pay("deepa", s16["id"], f"DEMOUPI{s16['order_number']}")
    fulfil("v5", s16["id"], ["rejected"])
    case = run(lambda: db.refund_cases.find_one({"order_id": s16["id"]}, {"_id": 0}))
    ok(c.post(f"/api/admin/refund-cases/{case['id']}/action", headers=H("accounts"), json={"action": "initiate", "method": "manual"}),
       "refund initiate")
    ok(c.post(f"/api/admin/refund-cases/{case['id']}/action", headers=H("super"), json={
        "action": "confirm", "reference": f"DEMOREF{s16['order_number']}", "confirmation_type": "manual_reconciliation",
        "note": "Demo only: simulated refund, no money moved"}), "refund confirm")
    checks["16_reversed"] = [state_of(x) for x in C({"order_id": s16["id"]})]
    # 17: Deepa then opens PRIYA's link and buys: the first paid purchase already locked Anita as her HomeGenie, and the refund
    #     does not undo that, so Anita (not Priya) earns the 10 % on this order
    seen_p = ok(c.post(f"/api/marketing/visit/{link['code']}", headers=H("deepa"), json={"visitor": "demo-deepa-2"}), "deepa opens priya's link")
    s17 = ok(c.post("/api/orders", headers=H("deepa"), json={"items": [{"product_id": D["everyday-cotton-saree"]["id"], "quantity": 1}],
                                                             "address": addr_d, "payment_method": "online",
                                                             "attribution_token": seen_p["referral"]["token"]}), "deepa second order")
    pay("deepa", s17["id"], f"DEMOUPI{s17['order_number']}")
    checks["17_locked_winner"] = {"winner": run(lambda: db.referral_winners.find_one({"_id": s16["user_id"]}, {"_id": 0, "hg_user_id": 1}))["hg_user_id"]
                                  == g["anita"]["id"], "earner": [x["user_id"] == g["anita"]["id"] for x in C({"order_id": s17["id"]})]}
    # 18: a link from a HomeGenie who is not active (Neha: registered, never approved) gives no referral, and a purchase earns nothing
    register_genie("farah", "Farah Siddiqui", "9810000107", "farah@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Farah Siddiqui (opened an inactive HomeGenie's link)", "customer (buyer)", "9810000107",
            PW["customer"], "/login")
    rv = ok(c.post("/api/marketing/ref-visit", headers=H("farah"), json={"ref": g["neha"]["distributor_id"]}), "farah opens neha's link")
    s18 = order("farah", {**ADDR["Imran"], "full_name": "Farah Siddiqui", "mobile": "9810000107"},
                [{"product_id": D["aloe-vera-face-gel"]["id"], "quantity": 2}], seller=g["neha"]["distributor_id"])
    pay("farah", s18["id"], f"DEMOUPI{s18['order_number']}")
    checks["18_inactive_hg"] = {"referral_issued": rv.get("referral") is not None, "commissions": len(C({"order_id": s18["id"]})),
                                "winner": run(lambda: db.referral_winners.count_documents({"_id": s18["user_id"]}))}
    # 19: the same payment confirmation arrives again: it is refused / ignored and no second commission appears
    before = len(C({"order_id": s8["id"]}))
    total8 = run(lambda: db.orders.find_one({"id": s8["id"]}, {"_id": 0, "total": 1}))["total"]
    dup = c.put(f"/api/admin/payments/upi-confirm/{s8['id']}", headers=H("accounts"), json={"reference": f"DEMOUPI{s8['order_number']}",
                                                                                            "amount": total8})
    checks["19_duplicate_payment"] = {"http": dup.status_code, "commissions_before": before, "commissions_after": len(C({"order_id": s8["id"]}))}
    # 20: opening a link without buying, and an order left unpaid, earn nothing
    register_genie("ravi", "Ravi Kulkarni", "9810000108", "ravi@demo.homegenies.test", "", PW["customer"], account_type="customer")
    account("Customer / Shop", "Customer — Ravi Kulkarni (opened Priya's link, did not pay)", "customer (buyer)", "9810000108", PW["customer"], "/login")
    seen_r = ok(c.post(f"/api/marketing/visit/{link['code']}", headers=H("ravi"), json={"visitor": "demo-ravi"}), "ravi opens priya's link")
    s20 = ok(c.post("/api/orders", headers=H("ravi"), json={"items": [{"product_id": D["linen-office-saree"]["id"], "quantity": 1}],
                                                            "address": {**ADDR["Rohit"], "full_name": "Ravi Kulkarni", "mobile": "9810000108"},
                                                            "payment_method": "online", "attribution_token": seen_r["referral"]["token"]}),
             "ravi unpaid order")
    checks["20_click_and_unpaid"] = {"commissions": len(C({"order_id": s20["id"]})),
                                     "winner": run(lambda: db.referral_winners.count_documents({"_id": s20["user_id"]}))}
    # 21 (owner decisions 2026-12-15): Lata is approved, her qualifying purchase is paid (30 % pending), the vendor cannot supply it
    #     and finance refunds it inside the return window -> the benefit is reversed in full and withdrawals are paused (purchase-
    #     related suspension); a replacement qualifying purchase is paid -> the suspension clears, with NO second 30 % benefit
    g["lata"] = register_genie("lata", "Lata Pillai", "9840000106", "lata@demo.homegenies.test", "", PW["genie"])
    approve_hg("lata")
    addr_l = {**addr_g, "full_name": "Lata Pillai", "mobile": "9840000106"}
    q1 = order("lata", addr_l, [{"product_id": D["soft-silk-festive-saree"]["id"], "quantity": 1}])
    pay("lata", q1["id"], f"DEMOUPI{q1['order_number']}")
    fulfil("v5", q1["id"], ["rejected"])
    case_l = run(lambda: db.refund_cases.find_one({"order_id": q1["id"]}, {"_id": 0}))
    ok(c.post(f"/api/admin/refund-cases/{case_l['id']}/action", headers=H("accounts"), json={"action": "initiate", "method": "manual"}),
       "lata refund initiate")
    ok(c.post(f"/api/admin/refund-cases/{case_l['id']}/action", headers=H("super"), json={
        "action": "confirm", "reference": f"DEMOREF{q1['order_number']}", "confirmation_type": "manual_reconciliation",
        "note": "Demo only: simulated refund, no money moved"}), "lata refund confirm")
    lata_mid = run(lambda: db.users.find_one({"id": g["lata"]["id"]}, {"_id": 0}))
    blocked = c.post("/api/withdrawals", headers=H("lata"), json={"amount": 1})
    q2 = order("lata", addr_l, [{"product_id": D["soft-silk-festive-saree"]["id"], "quantity": 1}])
    pay("lata", q2["id"], f"DEMOUPI{q2['order_number']}")
    lata_end = run(lambda: db.users.find_one({"id": g["lata"]["id"]}, {"_id": 0}))
    checks["21_refunded_qualifying_purchase"] = {
        "benefit": [state_of(x) for x in C({"order_id": q1["id"]})], "suspended": bool((lata_mid.get("hg_suspensions") or {}).get("purchase")),
        "withdrawal_http": blocked.status_code, "replacement_commissions": len(C({"order_id": q2["id"]})),
        "cleared": not (lata_end.get("hg_suspensions") or {}).get("purchase"), "qualification": (lata_end.get("hg_qualification") or {}).get("kind")}
    account("Home Genies", "Home Genie 6 — Lata Pillai (qualifying purchase refunded, then replaced)", "distributor (HomeGenie)",
            "9840000106", PW["genie"], "/login")
    REPORT["scenario_checks"] = checks
    REPORT["demo_scenarios"] = {
        "1_regular_shopper": "Sunita Rao bought demo products without a link", "2_not_yet_qualified": "Neha Gupta (small purchase only)",
        "3_application": "Kiran Desai applied (her purchase before approval earns nothing)",
        "4_admin_approval": "Admin > Activations: assess and approve Kiran; Meera, Anita, Priya and Lata were approved first, then made "
                            "their first Rs 2,500+ (excl. GST) purchase, which earned the 30% once",
        "5_later_own_purchase": "Priya bought the demo kettle after qualifying: no second 30% benefit", "6_product_link": f"Priya's link /s/{link['code']}",
        "7_customer_opens_link": "Asha Nair opened Priya's link", "8_purchase_through_link": "Asha bought 2 cotton sarees through it",
        "9_referral_earning": "Priya's 10% referral commission (Share & Earn)", "10_promotion_published": "Festive sarees (demo)",
        "11_sharing_enabled": "HomeGenie sharing enabled with a reason", "12_hg_shares": "Priya > Share products > Promotions",
        "13_milestones_points": "Priya's home page: points and milestones", "14_rewards": "Rewards: planned placeholders + one demo reward request",
        "15_simulated_payment_finalised": "Asha's order: simulated UPI payment, Priya's 10% finalised by the release job",
        "16_refund_reversal": "Deepa's order via Anita's link: vendor could not supply, refund confirmed by a second finance admin, 10% reversed",
        "17_attribution_after_refund": "Deepa then bought via Priya's link: Anita stays her HomeGenie and earns the 10%",
        "18_inactive_hg_no_commission": "Farah opened inactive Neha's link: no referral, no commission",
        "19_duplicate_payment_event": "A repeated payment confirmation for Asha's order created no second commission",
        "20_click_or_unpaid_no_commission": "Ravi opened Priya's link and left the order unpaid: nothing earned",
        "21_qualifying_purchase_refunded": "Lata's qualifying purchase was refunded: 30% reversed, withdrawals paused; her paid "
                                           "replacement purchase cleared the pause without a second 30%"}

    # ---------------- PHASE 5: post everything to the central journal (the release job does this) and require a clean reconciliation
    release_commissions("final")
    import journal
    run(journal.sync)
    rec = run(journal.reconcile)
    if not rec["ok"]:
        raise SystemExit(f"FAILED: the demo books do not reconcile: {rec['issues'][:5]}")
    sw_ = ok(c.get("/api/wallet", headers=H("sneha")), "sneha wallet")
    REPORT["phase5_books"] = {"journal_entries": rec["entries"], "balanced": rec["balanced"], "reconciled": rec["ok"],
                              "held_for_customer_refunds": [(r["order_number"], r["balance_paise"]) for r in rec["clearing_explained"]],
                              "sneha_wallet": {k: sw_.get(k) for k in ("available_balance", "pending_balance", "total_earned", "total_withdrawn")}}

    # ---------------- tag everything as this demo batch
    async def tag():
        n = {}
        for coll in await db.list_collection_names():
            if coll.startswith("system."):
                continue
            r = await db[coll].update_many({}, {"$set": {"is_demo": True, "demo_batch_id": BATCH}})
            n[coll] = r.modified_count
        await db.demo_batches.update_one({"id": BATCH}, {"$set": {"id": BATCH, "created_at": now_iso(), "collections": n, "is_demo": True,
                                                                  "demo_batch_id": BATCH}}, upsert=True)
        return n
    tagged = run(tag)
    REPORT["tagged_collections"] = tagged
    REPORT["vendors"] = {"v1": v1id, "v2": v2id, "v3": v3id}
    REPORT["genies"] = {k: v["distributor_id"] for k, v in g.items()}


def cleanup(apply_):
    async def go():
        out = {}
        for coll in await db.list_collection_names():
            if coll.startswith("system."):
                continue
            q = {"demo_batch_id": BATCH, "is_demo": True}
            out[coll] = await db[coll].count_documents(q)
            if apply_ and out[coll]:
                await db[coll].delete_many(q)
        return out
    res = run(go)
    print(json.dumps({"batch": BATCH, "apply": apply_, "documents": {k: v for k, v in res.items() if v}}, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    with TestClient(server.app) as client:
        c = client
        if cmd == "seed":
            seed()
            out = os.environ["DEMO_REPORT"]                       # outside the repository: it contains the demo passwords
            with open(out, "w") as f:
                json.dump(REPORT, f, indent=1)
            os.chmod(out, 0o600)
            print(f"demo batch {BATCH} seeded; report: {out}")
        elif cmd == "cleanup":
            cleanup("--apply" in sys.argv)
        else:
            raise SystemExit(__doc__)
