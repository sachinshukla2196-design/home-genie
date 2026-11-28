"""V6-02 (vendor profile city linked to state, backend side) and V6-03 (vendor staff permission checklist).

V6-02: the city stays free text (chosen from the state's list or typed as "Other"); it persists, whitespace is collapsed, the
text-safety rule applies on every save path, and legacy records (two-letter state codes, free-text cities) load and save as before.
V6-03: a ready-made role pre-selects its defaults; the owner may add permissions and remove defaults. The server validates the
set at save time (known permissions only, nothing beyond the granter's rights, no staff self-escalation, tampering refused) and
the stored resolved set is what every staff request is checked against. Legacy roles and members behave exactly as before.

In-process, THROWAWAY database (dropped at the end); needs MONGO_URL in the environment (isolated test MongoDB only).
Run alone: `pytest tests/test_v6_02_03_vendor_city_staff.py -n 0`.
"""
import os

import pytest
from fastapi import HTTPException

os.environ.update({"VERCEL": "1", "DB_NAME": "homegenies_v6_02_03_test",
                   "JWT_SECRET": "v6-city-staff-" + "k" * 40, "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app",
                   "CRON_SECRET": "cron-test-secret"})
os.environ.pop("WEBHOOK_CRON_SECRET", None)
os.environ.pop("ADMIN_EMAIL", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import db_indexes  # noqa: E402
import core  # noqa: E402
import vendor_staff as VS  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

PW = "Vendor-Pass-123"
STAFF_PW = "Staff-Pass-456"
S = {}
CONTACT = {"business_name": "Ignored For Approved", "contact_person": "Owner Person", "phone": "9876500010",
           "address": "12 Market Road", "city": "Lucknow", "state": "Uttar Pradesh", "pincode": "226001", "submit": False}


def _hdr(uid):
    return {"Authorization": f"Bearer {create_token(uid)}"}


def _vendor(c, vid):
    return c.portal.call(lambda: db.vendors.find_one({"id": vid}, {"_id": 0}))


def _member(c, mid):
    return c.portal.call(lambda: db.vendor_members.find_one({"id": mid}, {"_id": 0}))


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app) as client:
        core.RATE_LIMITS["staff_accept"] = (1000, 3600)
        core.RATE_LIMITS["login_ip"] = (1000, 600)

        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            await db_indexes.apply()

            async def user(mobile, role, did):
                u = {"id": new_id(), "distributor_id": did, "full_name": did, "mobile": mobile, "email": None,
                     "password_hash": hash_password(PW), "role": role, "status": "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                await db.users.insert_one(dict(u))
                return u

            async def vendor(u, code, status, state="", city=""):
                v = {"id": new_id(), "user_id": u["id"], "vendor_code": code, "business_name": code, "status": status,
                     "state": state, "city": city, "categories": ["Sarees"], "bank_account": "111122223333",
                     "bank_account_name": code, "ifsc": "SBIN0000001", "created_at": now_iso(), "updated_at": now_iso()}
                await db.vendors.insert_one(dict(v))
                return v

            S["ua"] = await user("9100062001", "vendor", "V6A")
            S["va"] = await vendor(S["ua"], "VS000061", "approved", "UP", "Old Free-Text Town")    # legacy code + free text
            S["ub"] = await user("9100062002", "vendor", "V6B")
            S["vb"] = await vendor(S["ub"], "VS000062", "approved", "Karnataka", "Bengaluru")
            S["ud"] = await user("9100062003", "vendor", "V6D")
            S["vd"] = await vendor(S["ud"], "VS000063", "draft")
            S["adm"] = await user("9100062004", "super_admin", "V6ADM")
            S["cust"] = await user("9100062005", "distributor", "V6CUS")
            await db.products.insert_one({"id": new_id(), "vendor_id": S["va"]["id"], "name": "A Saree", "sku": "V6-1", "status": "draft",
                                          "stock": 5, "low_stock_threshold": 5, "is_active": True, "approval_status": "approved",
                                          "archived": False, "category": "Sarees", "created_at": now_iso(), "updated_at": now_iso()})
        client.portal.call(seed)
        yield client
        client.portal.call(lambda: server.client.drop_database(os.environ["DB_NAME"]))


# ====================================================================== V6-02: city / state persistence
def test_listed_city_and_state_persist_and_reload(c):
    r = c.put("/api/vendor/me", headers=_hdr(S["ub"]["id"]), json={**CONTACT, "state": "Uttar Pradesh", "city": "  Lucknow  "})
    assert r.status_code == 200, r.text
    v = _vendor(c, S["vb"]["id"])
    assert v["state"] == "Uttar Pradesh" and v["city"] == "Lucknow"               # whitespace collapsed, listed spelling kept
    me = c.get("/api/vendor/me", headers=_hdr(S["ub"]["id"])).json()["vendor"]
    assert me["state"] == "Uttar Pradesh" and me["city"] == "Lucknow"


def test_other_typed_city_is_saved_exactly_and_not_matched_against_any_list(c):
    r = c.put("/api/vendor/me", headers=_hdr(S["ub"]["id"]), json={**CONTACT, "state": "Uttar Pradesh", "city": "Chhota   Gaon Khurd"})
    assert r.status_code == 200, r.text
    assert _vendor(c, S["vb"]["id"])["city"] == "Chhota Gaon Khurd"


def test_legacy_code_and_free_text_city_load_and_save_unchanged(c):
    me = c.get("/api/vendor/me", headers=_hdr(S["ua"]["id"])).json()["vendor"]
    assert me["state"] == "UP" and me["city"] == "Old Free-Text Town"
    r = c.put("/api/vendor/me", headers=_hdr(S["ua"]["id"]), json={**CONTACT, "state": "UP", "city": "Old Free-Text Town"})
    assert r.status_code == 200, r.text
    v = _vendor(c, S["va"]["id"])
    assert v["state"] == "UP" and v["city"] == "Old Free-Text Town" and v["business_name"] == "VS000061"   # legal name untouched


def test_state_is_still_validated_and_city_is_text_safe_on_every_save_path(c):
    assert c.put("/api/vendor/me", headers=_hdr(S["ub"]["id"]), json={**CONTACT, "state": "Atlantis"}).status_code == 400
    assert c.put("/api/vendor/me", headers=_hdr(S["ub"]["id"]), json={**CONTACT, "city": "<script>x</script>"}).status_code == 400
    draft = {**CONTACT, "business_name": "Draft Store", "categories": ["Sarees"]}
    assert c.put("/api/vendor/me", headers=_hdr(S["ud"]["id"]), json={**draft, "city": "Bad<City"}).status_code == 400   # draft path too
    assert _vendor(c, S["vd"]["id"])["city"] == ""
    r = c.put("/api/vendor/me", headers=_hdr(S["ud"]["id"]), json={**draft, "state": "up", "city": " Noida "})
    assert r.status_code == 200, r.text
    v = _vendor(c, S["vd"]["id"])
    assert v["state"] == "UP" and v["city"] == "Noida"
    r = c.put("/api/vendor/me", headers=_hdr(S["ud"]["id"]), json={**draft, "state": "", "city": ""})    # drafts may stay blank
    assert r.status_code == 200 and _vendor(c, S["vd"]["id"])["city"] == ""


def test_the_frontend_city_dataset_covers_every_state_and_uttar_pradesh():
    import json
    from vendor_onboarding import INDIAN_STATES
    path = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src", "data", "indiaCities.json")
    data = json.load(open(path, encoding="utf-8"))
    assert "geonames" in data["_meta"]["source"].lower() and "CC BY 4.0" in data["_meta"]["license"]
    assert set(data["states"]) == set(INDIAN_STATES)
    assert all(data["states"][s] for s in INDIAN_STATES)
    up = set(data["states"]["Uttar Pradesh"])
    assert {"Lucknow", "Kanpur", "Noida", "Agra", "Varanasi", "Prayagraj", "Meerut", "Gorakhpur", "Bareilly", "Ghaziabad",
            "Aligarh"} <= up
    assert "Lucknow" not in data["states"]["Karnataka"] and "Bengaluru" in data["states"]["Karnataka"]
    assert not any(ch in city for cities in data["states"].values() for city in cities for ch in "<>")


# ====================================================================== V6-03 helpers
def _invite(c, mobile, role, extra=None, removed=None, perms=None, who="ua"):
    body = {"mobile": mobile, "full_name": "Team Member", "role": role}
    if extra is not None:
        body["extra_permissions"] = extra
    if removed is not None:
        body["removed_permissions"] = removed
    if perms is not None:
        body["permissions"] = perms
    return c.post("/api/vendor/staff/invitations", headers=_hdr(S[who]["id"]), json=body)


def _joined(c, mobile, role, extra=None, removed=None, perms=None):
    r = _invite(c, mobile, role, extra, removed, perms)
    assert r.status_code == 200, r.text
    ok = c.post("/api/vendor/staff/accept", json={"token": r.json()["token"], "mobile": mobile, "full_name": "Team Member", "password": STAFF_PW})
    assert ok.status_code == 200, ok.text
    login = c.post("/api/auth/login", json={"email": mobile, "password": STAFF_PW})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}, r.json()["id"]


def _view(c, mid, who="ua"):
    rows = c.get("/api/vendor/staff", headers=_hdr(S[who]["id"])).json()["staff"]
    return next(r for r in rows if r["id"] == mid)


# ====================================================================== V6-03: role defaults
def test_every_existing_role_grants_exactly_what_it_did():
    for role in VS.PRESETS:
        out = VS.resolve_access(role, granter={"role": "vendor"})
        assert out == {"permissions": sorted(VS.PRESETS[role]), "extra_permissions": [], "removed_permissions": []}
        assert VS.resolve_access(role)["permissions"] == VS.permissions_for(role)
    assert VS.resolve_access("custom", ["orders.pack", "orders.read"])["permissions"] == ["orders.pack", "orders.read"]


def test_role_defaults_are_preselected_and_stored_in_the_original_shape(c):
    h, mid = _joined(c, "9100062101", "order_manager")
    m = _member(c, mid)
    assert m["permissions"] == sorted(VS.PRESETS["order_manager"]) and m["extra_permissions"] == [] and m["removed_permissions"] == []
    v = _view(c, mid)
    assert v["role_defaults"] == sorted(VS.role_defaults("order_manager")) == v["effective_permissions"]
    assert v["extra_permissions"] == [] and v["removed_permissions"] == []
    body = c.get("/api/vendor/staff", headers=_hdr(S["ua"]["id"])).json()
    assert body["adjustments_supported"] is True and set(body["grantable"]) == set(VS.PERMISSION_INFO)
    assert c.get("/api/vendor/orders", headers=h).status_code == 200


# ====================================================================== V6-03: added and removed permissions are enforced
def test_an_added_permission_is_saved_and_allows_the_action(c):
    plain, _ = _joined(c, "9100062201", "warehouse_staff")
    h, mid = _joined(c, "9100062202", "warehouse_staff", extra=["products.read"])
    assert c.get("/api/vendor/products", headers=plain).status_code == 403          # WITHOUT the permission: refused
    assert c.get("/api/vendor/products", headers=h).status_code == 200              # WITH the added permission: allowed
    v = _view(c, mid)
    assert v["extra_permissions"] == ["products.read"] and v["removed_permissions"] == []
    assert "products.read" in v["effective_permissions"] and "products.read" not in v["role_defaults"]
    me = c.get("/api/vendor/me", headers=h).json()["access"]
    assert "products.read" in me["permissions"] and me["role"] == "warehouse_staff"


def test_a_removed_default_is_saved_and_refuses_the_action(c):
    plain, _ = _joined(c, "9100062301", "store_manager")
    h, mid = _joined(c, "9100062302", "store_manager", removed=["reports.read"])
    assert c.get("/api/vendor/dashboard", headers=plain).status_code == 200
    assert c.get("/api/vendor/dashboard", headers=h).status_code == 403
    assert c.get("/api/vendor/orders", headers=h).status_code == 200                # the rest of the role still works
    v = _view(c, mid)
    assert v["removed_permissions"] == ["reports.read"] and "reports.read" not in v["effective_permissions"]


def test_removing_one_step_of_a_legacy_coarse_permission_really_removes_it(c):
    # order_manager stores the coarse "orders.fulfil" (accept + pack + dispatch). Removing dispatch must not be re-granted by it.
    h, mid = _joined(c, "9100062401", "order_manager", removed=["orders.dispatch"])
    m = _member(c, mid)
    assert "orders.fulfil" not in m["permissions"] and "orders.dispatch" not in VS.effective_permissions(m["permissions"])
    assert {"orders.accept", "orders.pack"} <= VS.effective_permissions(m["permissions"])
    staff = {"_member": m}
    assert VS.member_can(staff, "orders.pack") and not VS.member_can(staff, "orders.dispatch")
    with pytest.raises(HTTPException) as e:
        VS.require_member_permission(staff, "orders.dispatch")
    assert e.value.status_code == 403
    assert "orders.dispatch" not in c.get("/api/vendor/me", headers=h).json()["access"]["permissions"]


def test_save_and_reload_then_reset_to_defaults(c):
    h, mid = _joined(c, "9100062501", "finance_viewer")
    assert c.get("/api/vendor/finance/statement.csv", headers=h).status_code == 403
    r = c.put(f"/api/vendor/staff/{mid}", headers=_hdr(S["ua"]["id"]),
              json={"role": "finance_viewer", "extra_permissions": ["finance.export"], "removed_permissions": ["reports.read"]})
    assert r.status_code == 200, r.text
    assert r.json()["extra_permissions"] == ["finance.export"] and r.json()["removed_permissions"] == ["reports.read"]
    v = _view(c, mid)                                                               # reload from the server
    assert v["extra_permissions"] == ["finance.export"] and v["removed_permissions"] == ["reports.read"]
    assert sorted(v["effective_permissions"]) == ["finance.export", "finance.read"]
    assert c.get("/api/vendor/finance/statement.csv", headers=h).status_code != 403    # the next request uses the new set
    assert c.get("/api/vendor/dashboard", headers=h).status_code == 403
    audit = c.portal.call(lambda: db.audit_logs.find_one({"action": "vendor_staff_role_changed", "entity_id": mid}, {"_id": 0}))
    assert audit["new_value"]["extra_permissions"] == ["finance.export"] and audit["new_value"]["removed_permissions"] == ["reports.read"]
    # a role-only save resets the adjustments (the whole access is set by each save)
    assert c.put(f"/api/vendor/staff/{mid}", headers=_hdr(S["ua"]["id"]), json={"role": "finance_viewer"}).status_code == 200
    m = _member(c, mid)
    assert m["permissions"] == sorted(VS.PRESETS["finance_viewer"]) and m["extra_permissions"] == [] and m["removed_permissions"] == []
    assert c.get("/api/vendor/finance/statement.csv", headers=h).status_code == 403
    assert c.get("/api/vendor/dashboard", headers=h).status_code == 200


def test_an_extra_that_the_role_already_grants_is_not_recorded_as_an_addition(c):
    r = _invite(c, "9100062601", "warehouse_staff", extra=["orders.pack"])
    assert r.status_code == 200, r.text
    m = _member(c, r.json()["id"])
    assert m["extra_permissions"] == [] and m["permissions"] == sorted(VS.PRESETS["warehouse_staff"])


# ====================================================================== V6-03: tampering is refused (and nothing is stored)
@pytest.fixture(scope="module")
def target(c):
    r = _invite(c, "9100062699", "warehouse_staff")
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.mark.parametrize("body,code", [
    ({"role": "warehouse_staff", "extra_permissions": ["settlements.pay"]}, 400),          # unknown permission
    ({"role": "warehouse_staff", "extra_permissions": ["team.manage"]}, 400),              # owner-only areas are not grantable
    ({"role": "warehouse_staff", "extra_permissions": ["bank.edit"]}, 400),
    ({"role": "warehouse_staff", "extra_permissions": ["orders.fulfil"]}, 400),            # legacy coarse names cannot be added
    ({"role": "warehouse_staff", "removed_permissions": ["finance.read"]}, 400),           # not a default of the role
    ({"role": "warehouse_staff", "extra_permissions": ["finance.read"], "removed_permissions": ["finance.read"]}, 400),
    ({"role": "warehouse_staff", "permissions": ["finance.read"]}, 400),                   # a preset's set cannot be replaced
    ({"role": "custom", "permissions": ["orders.read"], "extra_permissions": ["finance.read"]}, 400),
    ({"role": "custom", "permissions": ["orders.read", "payouts.request"]}, 400),
    ({"role": "packing_staff", "removed_permissions": ["orders.read", "orders.pack"]}, 400),   # nothing left
    ({"role": "owner"}, 400),                                                              # no such role
    ({"role": "warehouse_staff", "extra_permissions": ["orders.read"] * 41}, 422),         # bounded request size
])
def test_tampered_assignments_are_refused(c, target, body, code):
    S["n"] = S.get("n", 0) + 1
    mobile = f"91000627{S['n']:02d}"
    r = _invite(c, mobile, body["role"], body.get("extra_permissions"), body.get("removed_permissions"), body.get("permissions"))
    assert r.status_code == code, r.text
    assert c.portal.call(lambda: db.vendor_members.find_one({"mobile": mobile})) is None
    before = _member(c, target)
    assert c.put(f"/api/vendor/staff/{target}", headers=_hdr(S["ua"]["id"]), json=body).status_code == code
    after = _member(c, target)
    assert (after["role"], after["permissions"], after["extra_permissions"]) == (before["role"], before["permissions"], before["extra_permissions"])


def test_staff_cannot_escalate_themselves_or_anyone(c):
    h, mid = _joined(c, "9100062801", "store_manager")
    before = _member(c, mid)
    assert c.put(f"/api/vendor/staff/{mid}", headers=h, json={"role": "store_manager", "extra_permissions": ["finance.read"]}).status_code == 403
    assert c.put(f"/api/vendor/staff/{mid}", headers=h, json={"role": "custom", "permissions": list(VS.PERMISSION_INFO)}).status_code == 403
    assert c.post("/api/vendor/staff/invitations", headers=h, json={"mobile": "9100062802", "full_name": "Sock Puppet", "role": "finance_viewer",
                                                                  "extra_permissions": ["finance.export"]}).status_code == 403
    assert _member(c, mid)["permissions"] == before["permissions"]
    assert c.get("/api/vendor/finance/summary", headers=h).status_code == 403
    # other roles and other vendors cannot change this member either
    for who in ("adm", "cust"):
        assert c.put(f"/api/vendor/staff/{mid}", headers=_hdr(S[who]["id"]), json={"role": "finance_viewer"}).status_code == 403
    assert c.put(f"/api/vendor/staff/{mid}", headers=_hdr(S["ub"]["id"]), json={"role": "finance_viewer"}).status_code == 404
    assert _member(c, mid)["role"] == "store_manager"


def test_nobody_grants_beyond_their_own_rights():
    owner = {"role": "vendor"}
    staff = {"role": "vendor_staff", "_member": {"permissions": list(VS.PRESETS["warehouse_staff"])}}
    assert VS.resolve_access("warehouse_staff", extra=["finance.read"], granter=owner)["permissions"]
    with pytest.raises(HTTPException) as e:
        VS.resolve_access("warehouse_staff", extra=["finance.read"], granter=staff)        # beyond the granter's own access
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        VS.resolve_access("finance_viewer", granter=staff)                                 # a whole role beyond it too
    assert e.value.status_code == 403
    assert VS.resolve_access("packing_staff", granter=staff)["permissions"] == sorted(VS.PRESETS["packing_staff"])
    for other in ({"role": "super_admin"}, {"role": "distributor"}):
        with pytest.raises(HTTPException) as e:
            VS.resolve_access("reports_viewer", granter=other)
        assert e.value.status_code == 403


# ====================================================================== V6-03: legacy members behave exactly as before
def test_legacy_members_without_adjustment_fields_are_unchanged(c):
    async def seed():
        out = {}
        for key, role, perms in (("lo", "order_manager", ["orders.read", "orders.fulfil", "returns.read"]),
                                 ("lp", "product_manager", ["products.read", "products.write", "inventory.read"]),
                                 ("ld", "store_manager", ["orders.read"])):        # a legacy member whose set drifted from the role
            u = {"id": new_id(), "distributor_id": "V6" + key.upper(), "full_name": key, "mobile": f"910006290{len(out)}", "email": None,
                 "password_hash": hash_password(STAFF_PW), "role": "vendor_staff", "status": "green", "account_status": "active",
                 "created_at": now_iso(), "updated_at": now_iso()}
            await db.users.insert_one(dict(u))
            mid = new_id()
            await db.vendor_members.insert_one({"id": mid, "vendor_id": S["va"]["id"], "user_id": u["id"], "mobile": u["mobile"],
                                                "full_name": key, "role": role, "permissions": perms, "status": "active",
                                                "created_at": now_iso(), "updated_at": now_iso()})
            out[key] = (u, mid)
        return out
    L = c.portal.call(seed)
    hlo, hlp, hld = (_hdr(L[k][0]["id"]) for k in ("lo", "lp", "ld"))
    assert c.get("/api/vendor/orders", headers=hlo).status_code == 200
    assert {"orders.accept", "orders.pack", "orders.dispatch"} <= set(c.get("/api/vendor/me", headers=hlo).json()["access"]["permissions"])
    assert c.get("/api/vendor/products", headers=hlp).status_code == 200
    assert c.get("/api/vendor/finance/summary", headers=hlp).status_code == 403
    vo, vp = _view(c, L["lo"][1]), _view(c, L["lp"][1])
    assert vo["extra_permissions"] == vo["removed_permissions"] == [] and vp["extra_permissions"] == vp["removed_permissions"] == []
    vd = _view(c, L["ld"][1])                                   # the screen tells the truth about a drifted legacy member
    assert vd["effective_permissions"] == ["orders.read"] and "reports.read" in vd["removed_permissions"]
    assert c.get("/api/vendor/dashboard", headers=hld).status_code == 403      # enforcement is the stored set, unchanged
    m = _member(c, L["lo"][1])
    assert "extra_permissions" not in m and m["permissions"] == ["orders.read", "orders.fulfil", "returns.read"]   # never rewritten
