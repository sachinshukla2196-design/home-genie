"""Programme 03-C (P03-A03 / P03B-R04): COD cash resolution integrity and cancelled-order protection.

Every money-changing COD step is checked against the PERSISTED database: the collection claim (`cod_collected`), the hold of a
mismatch / manual exception, the independent resolution of a hold (`resolve_cod_discrepancy`), and their interaction with
cancellation (customer, admin) and with a vendor rejecting its part. Races are injected for real: a cancellation, a vendor
rejection or a collection is executed by the production code BETWEEN the request's read and its write. Crashes are raised at
real transition points and recovered by the production paths (a repeated request, the completion repair sweep).

In-process, THROWAWAY database (isolated test MongoDB only). No gateway, courier or notification provider exists for COD.
Run in its own process: `pytest tests/test_p03c_cod_integrity.py -n 0`.
"""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03c_test"), "JWT_SECRET": "p03c-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
from homegenie_sharing import issue_token  # noqa: E402  (OD-P08-01: orders carry a signed referral token)
import db_indexes  # noqa: E402
import shop_routes  # noqa: E402
import finance_routes  # noqa: E402
import admin_routes  # noqa: E402
import vendor_routes  # noqa: E402
import commission  # noqa: E402
import order_completion  # noqa: E402
import reconciliation  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

ADDR = {"full_name": "Meera Iyer", "mobile": "9000055555", "line1": "5 Road", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
_REF = {"n": 0}


class Crash(Exception):
    pass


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
            await db_indexes.apply()
            for key, role, did in (("cust", "customer", "CU3C0001"), ("hg", "distributor", "HG3C0001"), ("adm", "admin", "P3CADM"),
                                   ("adm2", "admin", "P3CADM2"), ("sup", "super_admin", "P3CSUP"), ("fin", "accounts_admin", "P3CFIN"),
                                   ("fin2", "accounts_admin", "P3CFIN2"), ("va", "vendor", "P3CVA"), ("vb", "vendor", "P3CVB")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000550{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                if u.get("role") == "distributor" and u.get("status") == "green":   # an established HG (qualifying purchase done)
                    u["hg_qualification"] = {"order_id": "pre-existing", "status": "confirmed", "kind": "first", "benefit": True}
                await db.users.insert_one(dict(u))
                S[key] = u
            for vk, uk, code in (("vA", "va", "P3CA"), ("vB", "vb", "P3CB")):
                S[vk] = {"id": new_id(), "user_id": S[uk]["id"], "vendor_code": code, "business_name": "Vendor " + code, "status": "approved",
                         "categories": ["Sarees"], "created_at": now_iso(), "updated_at": now_iso()}
                await db.vendors.insert_one(dict(S[vk]))
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


@pytest.fixture(autouse=True)
def _no_fault():
    yield
    shop_routes._cod_fault = lambda point, **ctx: None
    finance_routes._cod_fault = lambda point, **ctx: None


# ---------------------------------------------------------------------------------------------------------------- helpers
def _product(c, vk, price):
    pid = "p3c-" + new_id()[:8]
    _run(c, lambda: db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Item " + vk, "images": [], "mrp": price + 300,
                                            "selling_price": price, "gst_percent": 5, "stock": 50, "category": "Sarees", "options": [],
                                            "vendor_id": S[vk]["id"], "vendor_name": "Vendor " + vk, "is_active": True,
                                            "approval_status": "approved", "created_at": now_iso()}))
    return pid


def _cod_order(c, two=True):
    items = [{"product_id": _product(c, "vA", 1200.0), "quantity": 1}]
    if two:
        items.append({"product_id": _product(c, "vB", 800.0), "quantity": 1})
    r = c.post("/api/orders", json={"items": items, "address": ADDR, "payment_method": "cod", "attribution_token": issue_token(ref="HG3C0001")}, headers=_hdr("cust"))
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["payment_status"] == "cod_pending"
    return o


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _ref():
    _REF["n"] += 1
    return f"AWB-P3C-{_REF['n']:05d}"


def _body(paise, etype="courier_confirmation", ref=None):
    return {"amount_collected": paise / 100, "evidence_type": etype, "evidence_reference": ref or _ref()}


def _collect(c, o, who="adm", paise=None, **kw):
    g = _get(c, o["id"]) if paise is None else None
    from cod_rules import expected_cod_paise
    return c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr(who),
                  json=_body(expected_cod_paise(g) if paise is None else paise, **kw))


def _resolve(c, o, who="fin", resolution="confirm_full", paise=None):
    d = (_get(c, o["id"]).get("cod_discrepancy") or {})
    amt = d.get("expected_paise") if paise is None else paise
    return c.post(f"/api/admin/finance/cod-discrepancies/{o['id']}/resolve", headers=_hdr(who),
                  json={"resolution": resolution, "reason": "Checked against the courier remittance", "collected_amount": amt / 100,
                        "evidence_type": "courier_confirmation", "evidence_reference": _ref()})


def _admin_cancel(c, o, who="sup"):
    return c.put(f"/api/admin/orders/{o['id']}/status", headers=_hdr(who), json={"status": "cancelled", "reason": "Customer asked"})


def _vendor(c, o, uk, status, note="Item is out of stock"):
    return c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr(uk), json={"status": status, "note": note})


def _sales(c, oid):
    return _run(c, lambda: db.vendor_ledger.find({"order_id": oid, "type": {"$in": ["SALE_COLLECTED", "SALE_REVERSAL"]}},
                                                 {"_id": 0}).to_list(None))


def _sale_count(c, oid):
    return len([e for e in _sales(c, oid) if e["type"] == "SALE_COLLECTED"])


def _net_sales(c, oid):
    return sum(e["amount_paise"] for e in _sales(c, oid))


def _plans(c, oid):
    return _run(c, lambda: db.commission_plans.count_documents({"_id": oid}))


def _audits(c, oid, action):
    return _run(c, lambda: db.audit_logs.count_documents({"entity_id": oid, "action": action}))


def _cases(c, oid):
    return _run(c, lambda: db.refund_cases.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _cod(c):
    return _run(c, lambda: reconciliation.cod())


def _fingerprint(c):
    """Whole database, minus documents MongoDB's TTL monitor may delete meanwhile (P03E-FLAKY-02: tests/fingerprint_util.py)."""
    from fingerprint_util import db_fingerprint
    return c.portal.call(lambda: db_fingerprint(db))


def _after_first_read(monkeypatch, oid, action, match=None):
    """Run `action` (real production code) right after the handler's first read of this order - the stale-read window."""
    cls = type(db.orders)
    original = cls.find_one
    state = {"done": False, "result": None}
    match = match or (lambda a, k: a and a[0] == {"id": oid} and len(a) > 1 and a[1] == {"_id": 0})

    async def patched(self, *a, **k):
        doc = await original(self, *a, **k)
        if self.name == "orders" and not state["done"] and match(a, k):
            state["done"] = True
            try:
                state["result"] = await action()
            except Exception as e:          # an action refused by the production code is recorded, never swallowed silently
                state["result"] = e
        return doc
    monkeypatch.setattr(cls, "find_one", patched)
    return state, (lambda: monkeypatch.setattr(cls, "find_one", original))


def _crash_at(monkeypatch, module, point):
    def fault(p, **ctx):
        if p == point:
            raise Crash(p)
    monkeypatch.setattr(module, "_cod_fault", fault, raising=False)


def _repair(c):
    return _run(c, lambda: order_completion.repair_incomplete_completions())


def _assert_collected_once(c, o, vendors=2):
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["status"] != "cancelled"
    assert _sale_count(c, o["id"]) == vendors and _plans(c, o["id"]) == 1 and not g.get("completion_due")
    assert g["cod_collected_paise"] == g["cod_collection"]["collected_paise"] == g["cod_expected_paise"]
    return g


# ======================================================================== reconciliation: clean state first (fresh database)
def test_recon_cod_clean_state_has_no_false_positive_and_is_read_only(c):
    """Legitimate COD histories of every kind leave the `cod` domain clean; running it writes nothing."""
    full = _cod_order(c)
    assert _collect(c, full).status_code == 200
    short = _cod_order(c)
    exp = _get(c, short["id"])["total_paise"]
    assert _collect(c, short, paise=exp - 10000).json()["discrepancy"] is True
    assert _resolve(c, short, resolution="accept_short", paise=exp - 10000).status_code == 200
    unpaid_cancel = _cod_order(c)
    assert _admin_cancel(c, unpaid_cancel).status_code == 200
    paid_cancel = _cod_order(c)
    assert _collect(c, paid_cancel).status_code == 200
    assert _admin_cancel(c, paid_cancel).status_code == 200
    held = _cod_order(c)
    _collect(c, held, etype="manual_exception")                                 # an open hold on an active order is not an error
    before = _fingerprint(c)
    d = _cod(c)
    full_report = _run(c, lambda: reconciliation.run())
    assert _fingerprint(c) == before                                            # strictly read-only (whole database)
    assert d["status"] == "ok", d["issues"]
    assert all(v == 0 for k, v in d["checks"].items() if k in d["attention_checks"])
    assert "cod" in full_report["domains"] and full_report["domains"]["cod"]["status"] == "ok"
    assert full_report["domains"]["liabilities"]["checks"]["cancelled_money_without_obligation"] == 0


# ======================================================================== COD resolution
def test_01_valid_collection_records_once_with_ledger_commission_and_audit(c):
    o = _cod_order(c)
    r = _collect(c, o)
    assert r.status_code == 200 and r.json()["ok"] is True and not r.json().get("already")
    g = _assert_collected_once(c, o)
    assert g["cod_collection"]["type"] == "courier_confirmation" and isinstance(g["cod_collected_paise"], int)
    assert _net_sales(c, o["id"]) > 0 and _audits(c, o["id"], "cod_collected") == 1


def test_02_collection_on_a_cancelled_order_is_refused_and_audited(c):
    o = _cod_order(c)
    assert _admin_cancel(c, o).status_code == 200
    r = _collect(c, o)
    assert r.status_code in (400, 409) and "cancel" in r.json()["detail"].lower()
    g = _get(c, o["id"])
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_pending" and "cod_collection" not in g
    assert _sale_count(c, o["id"]) == 0 and _plans(c, o["id"]) == 0 and _audits(c, o["id"], "cod_collected") == 0
    assert _audits(c, o["id"], "cod_collection_refused") == 1                      # the rejected attempt is on record


def test_03_duplicate_collection_is_idempotent(c):
    o = _cod_order(c)
    assert _collect(c, o).status_code == 200
    r2 = _collect(c, o)
    assert r2.status_code == 200 and r2.json().get("already") is True
    _assert_collected_once(c, o)
    assert _audits(c, o["id"], "cod_collected") == 1


def test_04_retry_after_a_lost_response_changes_nothing(c):
    o = _cod_order(c)
    assert _collect(c, o).status_code == 200                                    # the answer is "lost"; the admin presses again
    snap = (_get(c, o["id"]), _sales(c, o["id"]), _plans(c, o["id"]))
    for _ in range(3):
        assert _collect(c, o).json().get("already") is True
    assert (_get(c, o["id"]), _sales(c, o["id"]), _plans(c, o["id"])) == snap


def test_05_concurrent_duplicate_collections_claim_once(c):
    o = _cod_order(c)
    from cod_rules import expected_cod_paise
    body = _body(expected_cod_paise(_get(c, o["id"])))
    with ThreadPoolExecutor(4) as ex:
        rs = list(ex.map(lambda who: c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr(who), json=body),
                         ["adm", "adm2", "sup", "adm"]))
    assert all(r.status_code == 200 for r in rs), [r.text for r in rs]
    assert sum(1 for r in rs if not r.json().get("already")) == 1
    _assert_collected_once(c, o)
    assert _audits(c, o["id"], "cod_collected") == 1
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": o["id"], "action": "cod_collected"}, {"_id": 0}))
    assert not rec["new_value"].get("recovered") and "commissions" in rec["new_value"]   # the real record, not a "recovered" one


def _valid_end_state(c, o):
    g = _get(c, o["id"])
    if g["status"] == "cancelled":
        if g["payment_status"] == "cod_pending":                                  # cancelled before any collection
            assert "cod_collection" not in g and _sale_count(c, o["id"]) == 0 and _plans(c, o["id"]) == 0
            return "cancelled_uncollected"
        # collected first, then validly cancelled: the existing rule records exactly one refund obligation, sales reversed
        assert g["payment_status"] == "paid"
        cs = [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]
        assert len(cs) == 1 and cs[0]["amount_paise"] == g["cod_collected_paise"] and _net_sales(c, o["id"]) == 0
        return "collected_then_cancelled"
    _assert_collected_once(c, o)
    return "collected_active"


def test_06_concurrent_collection_and_cancellation_end_in_a_valid_state(c):
    seen = set()
    for _ in range(6):
        o = _cod_order(c)
        from cod_rules import expected_cod_paise
        body = _body(expected_cod_paise(_get(c, o["id"])))
        with ThreadPoolExecutor(2) as ex:
            f1 = ex.submit(lambda: c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm"), json=body))
            f2 = ex.submit(lambda: _admin_cancel(c, o))
            r1, r2 = f1.result(), f2.result()
        assert r1.status_code in (200, 400, 409) and r2.status_code in (200, 409), (r1.text, r2.text)
        seen.add(_valid_end_state(c, o))
        g = _get(c, o["id"])
        assert not (g["status"] == "delivered" and g.get("cancelled_at"))       # never "revived" by the collection
    assert seen                                                                  # each run checked; outcomes depend on timing


def test_07_cancellation_landing_between_read_and_write_blocks_the_collection(c, monkeypatch):
    """The stale read: the collection request saw an uncancelled order; the write must re-check (old code: paid + cancelled)."""
    o = _cod_order(c)
    from cod_rules import expected_cod_paise
    body = _body(expected_cod_paise(_get(c, o["id"])))
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: admin_routes.update_order_status(
        o["id"], admin_routes.OrderStatusBody(status="cancelled", reason="race"), None, S["sup"]))
    r = c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm"), json=body)
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]   # the cancellation really landed in the window
    g = _get(c, o["id"])
    assert r.status_code == 409, r.text
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_pending" and "cod_collection" not in g
    assert _sale_count(c, o["id"]) == 0 and _plans(c, o["id"]) == 0
    assert _audits(c, o["id"], "cod_collection_refused") == 1
    assert _cod(c)["checks"]["cod_resolved_after_cancellation"] == 0


def test_08_collection_landing_before_the_cancellation_write_wins_and_cancel_refuses(c, monkeypatch):
    o = _cod_order(c)
    from cod_rules import expected_cod_paise
    body = _body(expected_cod_paise(_get(c, o["id"])))
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: shop_routes.cod_collected(o["id"], None, S["adm"], body))
    r = _admin_cancel(c, o)
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]
    assert r.status_code == 409                                                  # the cancel was decided on a stale payment state
    _assert_collected_once(c, o)
    assert _cases(c, o["id"]) == []
    # a fresh cancellation now sees the collection and records the refund obligation by the existing rule (G1)
    assert _admin_cancel(c, o).status_code == 200
    assert _valid_end_state(c, o) == "collected_then_cancelled"


def test_09_stale_amount_a_vendor_rejection_between_read_and_write_is_not_collected(c, monkeypatch):
    """The amount to collect excludes goods a vendor did not supply (C-8). A rejection landing after the read must not let the
    stale (larger) amount be recorded as collected for goods that will never be delivered (old code: collected, no refund owed)."""
    o = _cod_order(c)
    from cod_rules import expected_cod_paise
    stale_expected = expected_cod_paise(_get(c, o["id"]))
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: vendor_routes.vendor_update_fulfilment(
        o["id"], vendor_routes.FulfilIn(status="rejected", note="Out of stock now"), None, {**S["vb"], "_vendor": S["vB"]}))
    r = c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm"), json=_body(stale_expected))
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]
    assert r.status_code == 409, r.text
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and "cod_collection" not in g and _sale_count(c, o["id"]) == 0
    # the admin refreshes: the new amount (vendor A's goods + fee) is collected once
    fresh = expected_cod_paise(g)
    assert fresh < stale_expected
    assert _collect(c, o, paise=fresh).status_code == 200
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["cod_collected_paise"] == fresh and _sale_count(c, o["id"]) == 1


def test_10_worker_retry_the_completion_repair_finishes_once(c, monkeypatch):
    o = _cod_order(c)
    _crash_at(monkeypatch, shop_routes, "cod_after_claim")
    assert _collect(c, o).status_code == 500
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["completion_due"] is True and _sale_count(c, o["id"]) == 0
    _crash_at(monkeypatch, shop_routes, "never")
    _repair(c)
    _assert_collected_once(c, o)


def test_11_crash_before_the_financial_write_changes_nothing_and_retry_succeeds(c, monkeypatch):
    o = _cod_order(c)
    _crash_at(monkeypatch, shop_routes, "cod_before_claim")
    assert _collect(c, o).status_code == 500
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and "cod_collection" not in g and _sale_count(c, o["id"]) == 0
    _crash_at(monkeypatch, shop_routes, "never")
    assert _collect(c, o).status_code == 200
    _assert_collected_once(c, o)


def test_12_crash_after_the_financial_write_is_finished_by_a_retry(c, monkeypatch):
    o = _cod_order(c)
    _crash_at(monkeypatch, shop_routes, "cod_after_claim")
    assert _collect(c, o).status_code == 500
    assert _get(c, o["id"])["completion_due"] is True                            # durable marker written with the claim
    _crash_at(monkeypatch, shop_routes, "never")
    r = _collect(c, o)
    assert r.status_code == 200 and r.json().get("already") is True
    _assert_collected_once(c, o)


def test_13_crash_after_the_ledger_update_never_duplicates_the_sale(c, monkeypatch):
    o = _cod_order(c)
    real = commission.distribute_sale_commissions
    calls = {"n": 0}

    async def boom(*a, **k):
        calls["n"] += 1
        raise Crash("after_ledger")
    monkeypatch.setattr(commission, "distribute_sale_commissions", boom)
    assert _collect(c, o).status_code == 500
    assert calls["n"] == 1 and _sale_count(c, o["id"]) == 2 and _get(c, o["id"])["completion_due"] is True
    monkeypatch.setattr(commission, "distribute_sale_commissions", real)
    _repair(c)
    _repair(c)
    _assert_collected_once(c, o)


def test_14_crash_before_the_audit_keeps_the_durable_collection_record(c, monkeypatch):
    o = _cod_order(c)
    _crash_at(monkeypatch, shop_routes, "cod_before_audit")
    assert _collect(c, o).status_code == 500
    g = _assert_collected_once(c, o)
    assert g["cod_collection"]["recorded_by"] == S["adm"]["id"] and g["cod_collection"]["recorded_at"]   # who / when / evidence
    assert _audits(c, o["id"], "cod_collected") == 0
    _crash_at(monkeypatch, shop_routes, "never")
    assert _cod(c)["checks"]["cod_collection_audit_missing"] >= 1                 # reported (informational)
    r = _collect(c, o)                  # a retry right away: the first request may still be running - it writes nothing
    assert r.json().get("already") is True and _audits(c, o["id"], "cod_collected") == 0
    _age_collection(c, o)               # past the lease: the original request certainly ended
    assert _collect(c, o).json().get("already") is True
    assert _audits(c, o["id"], "cod_collected") == 1                              # the missing record, recovered once
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": o["id"], "action": "cod_collected"}, {"_id": 0}))
    assert rec["user_id"] == S["adm"]["id"] and rec["new_value"]["recovered"] is True
    _collect(c, o)
    assert _audits(c, o["id"], "cod_collected") == 1


def _age_collection(c, o):
    old = "2000-01-01T00:00:00+00:00"
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"cod_collection.recorded_at": old}}))
    _run(c, lambda: db.orders.update_one({"id": o["id"], "cod_collection_audited": {"$exists": True}},
                                         {"$set": {"cod_collection_audited.at": old}}))


def test_14b_crash_between_the_audit_marker_and_the_audit_record_is_recovered_once(c, monkeypatch):
    o = _cod_order(c, two=False)
    _crash_at(monkeypatch, shop_routes, "cod_audit_after_marker")
    assert _collect(c, o).status_code == 500
    assert _get(c, o["id"])["cod_collection_audited"]["state"] == "pending" and _audits(c, o["id"], "cod_collected") == 0
    _crash_at(monkeypatch, shop_routes, "never")
    _collect(c, o)
    assert _audits(c, o["id"], "cod_collected") == 0                              # a pending marker within its lease is respected
    _age_collection(c, o)
    _collect(c, o)
    _collect(c, o)
    assert _audits(c, o["id"], "cod_collected") == 1 and _get(c, o["id"])["cod_collection_audited"]["state"] == "done"


def test_15_16_17_partial_processing_repair_repeated_and_concurrent(c, monkeypatch):
    os_ = [_cod_order(c) for _ in range(3)]
    _crash_at(monkeypatch, shop_routes, "cod_after_claim")
    for o in os_:
        assert _collect(c, o).status_code == 500
    _crash_at(monkeypatch, shop_routes, "never")
    assert _run(c, lambda: reconciliation.commissions())["checks"].get("completion_due", 0) >= 3      # detected

    async def two_workers():
        return await asyncio.gather(order_completion.repair_incomplete_completions(), order_completion.repair_incomplete_completions())
    _run(c, two_workers)
    _repair(c)
    for o in os_:
        _assert_collected_once(c, o)


def test_18_partial_collection_is_held_and_resolved_short_once(c):
    o = _cod_order(c)
    exp = _get(c, o["id"])["total_paise"]
    r = _collect(c, o, paise=exp - 25000)
    assert r.json()["discrepancy"] is True
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_discrepancy" and _sale_count(c, o["id"]) == 0 and _plans(c, o["id"]) == 0
    assert _resolve(c, o, resolution="accept_short", paise=exp - 25000).status_code == 200
    assert _resolve(c, o, who="fin2", resolution="accept_short", paise=exp - 25000).status_code in (404, 409)   # once
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["cod_collected_paise"] == exp - 25000 and g["cod_short_collected"] is True
    assert 0 < _net_sales(c, o["id"]) < exp and _audits(c, o["id"], "cod_discrepancy_resolved") == 1


@pytest.mark.parametrize("amount", [0, -5, "abc", None, 10 ** 12])
def test_19_invalid_amount_is_refused_without_any_change(c, amount):
    o = _cod_order(c, two=False)
    r = c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm"),
               json={"amount_collected": amount, "evidence_type": "courier_confirmation", "evidence_reference": _ref()})
    assert r.status_code == 422
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and "cod_collection" not in g and "cod_discrepancy" not in g


def test_20_amount_mismatch_is_held_never_paid(c):
    o = _cod_order(c, two=False)
    exp = _get(c, o["id"])["total_paise"]
    r = _collect(c, o, paise=exp + 100)
    assert r.json()["discrepancy"] is True
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_discrepancy" and g["cod_discrepancy"]["reason"] == "amount_mismatch"
    assert _sale_count(c, o["id"]) == 0 and _plans(c, o["id"]) == 0


def test_21_invalid_order_payment_association_is_refused(c):
    r = c.post(f"/api/orders/{new_id()}/cod-collected", headers=_hdr("adm"), json=_body(1000))
    assert r.status_code == 404
    pid = _product(c, "vA", 500.0)
    online = c.post("/api/orders", json={"items": [{"product_id": pid, "quantity": 1}], "address": ADDR, "payment_method": "online"},
                    headers=_hdr("cust")).json()
    assert c.post(f"/api/orders/{online['id']}/cod-collected", headers=_hdr("adm"), json=_body(online["total_paise"])).status_code == 400
    assert _get(c, online["id"])["payment_status"] == "pending"
    o = _cod_order(c, two=False)                                                 # no open hold: nothing to resolve
    assert c.post(f"/api/admin/finance/cod-discrepancies/{o['id']}/resolve", headers=_hdr("fin"),
                  json={"resolution": "confirm_full", "reason": "Checked against remittance", "collected_amount": 10,
                        "evidence_type": "courier_confirmation", "evidence_reference": _ref()}).status_code == 404
    assert c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("fin"), json=_body(1000)).status_code == 403   # role unchanged


# ======================================================================== discrepancy resolution vs cancellation (P03-A03)
def test_resolution_of_a_hold_on_a_cancelled_order_is_refused(c):
    """P03-A03 as found: an admin may cancel a held order; the resolution then marked the cancelled order paid."""
    o = _cod_order(c)
    exp = _get(c, o["id"])["total_paise"]
    assert _collect(c, o, paise=exp - 5000).json()["discrepancy"] is True
    assert _admin_cancel(c, o).status_code == 200
    r = _resolve(c, o, paise=exp)
    assert r.status_code == 409 and "cancel" in r.json()["detail"].lower(), r.text
    g = _get(c, o["id"])
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_discrepancy" and g["cod_discrepancy"]["status"] == "open"
    assert "cod_collection" not in g and _sale_count(c, o["id"]) == 0 and _plans(c, o["id"]) == 0
    assert _audits(c, o["id"], "cod_discrepancy_resolution_refused") == 1
    d = _cod(c)                                                                  # the cash reported on it is surfaced for a person
    assert d["checks"]["cancelled_order_with_open_cod_discrepancy"] >= 1
    assert any(i["order_id"] == o["id"] and i["reason"] == "cancelled_order_with_open_cod_discrepancy" for i in d["issues"])


def test_resolution_racing_a_cancellation_is_refused_at_the_write(c, monkeypatch):
    o = _cod_order(c)
    exp = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=exp - 5000)
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: admin_routes.update_order_status(
        o["id"], admin_routes.OrderStatusBody(status="cancelled", reason="race"), None, S["sup"]))
    r = _resolve(c, o, paise=exp)
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]
    assert r.status_code == 409, r.text
    g = _get(c, o["id"])
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_discrepancy" and _sale_count(c, o["id"]) == 0
    assert _cod(c)["checks"]["cod_resolved_after_cancellation"] == 0


def test_hold_racing_a_cancellation_is_not_recorded_on_the_cancelled_order(c, monkeypatch):
    o = _cod_order(c)
    exp = _get(c, o["id"])["total_paise"]
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: admin_routes.update_order_status(
        o["id"], admin_routes.OrderStatusBody(status="cancelled", reason="race"), None, S["sup"]))
    r = _collect(c, o, paise=exp - 5000)
    undo()
    assert st["done"] and r.status_code == 409, r.text
    g = _get(c, o["id"])
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_pending" and "cod_discrepancy" not in g


def test_crash_after_resolution_claim_is_finished_once(c, monkeypatch):
    o = _cod_order(c)
    exp = _get(c, o["id"])["total_paise"]
    _collect(c, o, etype="manual_exception")
    _crash_at(monkeypatch, finance_routes, "cod_resolve_after_claim")
    assert _resolve(c, o, paise=exp).status_code == 500
    assert _get(c, o["id"])["completion_due"] is True and _sale_count(c, o["id"]) == 0
    _crash_at(monkeypatch, finance_routes, "never")
    assert _resolve(c, o, who="fin2", paise=exp).status_code in (404, 409)       # never resolved twice
    _repair(c)
    _assert_collected_once(c, o)
    assert _audits(c, o["id"], "cod_discrepancy_resolved") == 0                   # the crash came before the audit; record on the order
    assert _get(c, o["id"])["cod_discrepancy"]["resolved_by"] == S["fin"]["id"]


# ======================================================================== cancellation interaction
def test_c1_cancelled_order_has_no_collection_and_its_stock_is_back(c):
    o = _cod_order(c, two=False)
    pid = o["items"][0]["product_id"]
    assert c.post(f"/api/orders/{o['id']}/cancel", headers=_hdr("cust"), json={"reason": "Changed my mind"}).status_code == 200
    g = _get(c, o["id"])
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_pending" and not g.get("refund_due_cancel")
    assert _cases(c, o["id"]) == [] and _sale_count(c, o["id"]) == 0
    assert _run(c, lambda: db.products.find_one({"id": pid}, {"_id": 0, "stock": 1}))["stock"] == 50


def test_c2_validly_collected_order_cancelled_follows_the_existing_refund_rule(c):
    o = _cod_order(c)
    assert _collect(c, o).status_code == 200
    assert _admin_cancel(c, o).status_code == 200
    assert _valid_end_state(c, o) == "collected_then_cancelled"
    g = _get(c, o["id"])
    assert g["cod_collection"] and g["payment_status"] == "paid"                 # the valid collection is never erased


def test_c3_c4_cancellation_retry_and_duplicate(c):
    o = _cod_order(c)
    assert _collect(c, o).status_code == 200
    assert _admin_cancel(c, o).status_code == 200
    assert _admin_cancel(c, o).status_code in (200, 409)                         # same status: no second transition
    assert len(_cases(c, o["id"])) == 1
    u = _cod_order(c, two=False)
    assert c.post(f"/api/orders/{u['id']}/cancel", headers=_hdr("cust"), json={"reason": "Changed my mind"}).status_code == 200
    assert c.post(f"/api/orders/{u['id']}/cancel", headers=_hdr("cust"), json={"reason": "Changed my mind"}).status_code == 400


def test_c5_concurrent_cancellations_one_obligation(c):
    o = _cod_order(c)
    assert _collect(c, o).status_code == 200
    with ThreadPoolExecutor(3) as ex:
        rs = list(ex.map(lambda who: _admin_cancel(c, o, who), ["sup", "adm", "adm2"]))
    assert sum(1 for r in rs if r.status_code == 200) >= 1
    assert len([x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]) == 1
    assert _valid_end_state(c, o) == "collected_then_cancelled"


def test_c6_late_cod_events_on_a_cancelled_order_are_refused(c):
    o = _cod_order(c)
    assert _admin_cancel(c, o).status_code == 200
    from cod_rules import expected_cod_paise
    for body in (_body(expected_cod_paise(_get(c, o["id"]))), _body(1000), _body(1000, etype="manual_exception")):
        assert c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm"), json=body).status_code in (400, 409)
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and "cod_collection" not in g and "cod_discrepancy" not in g


def test_c7_vendor_rejection_decided_on_a_stale_payment_state_is_refused(c, monkeypatch):
    """A collection landing between the vendor's read (cash still due) and its rejection write: the rejection's refund decision
    was made for an unpaid order. Old code: paid order, rejected group, no refund owed. Now the write misses and the vendor retries."""
    o = _cod_order(c)
    from cod_rules import expected_cod_paise
    body = _body(expected_cod_paise(_get(c, o["id"])))
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: shop_routes.cod_collected(o["id"], None, S["adm"], body),
                                 match=lambda a, k: a and isinstance(a[0], dict) and a[0].get("id") == o["id"]
                                 and "fulfilments.vendor_id" in a[0])
    r = _vendor(c, o, "vb", "rejected")
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]
    assert r.status_code == 409, r.text
    g = _get(c, o["id"])
    fb = next(f for f in g["fulfilments"] if f["vendor_id"] == S["vB"]["id"])
    assert g["payment_status"] == "paid" and fb["status"] == "new"
    r = _vendor(c, o, "vb", "rejected")                                          # the vendor retries on the fresh state
    assert r.status_code == 200, r.text
    vcases = [x for x in _cases(c, o["id"]) if x["source_key"].startswith("vreject:")]
    assert len(vcases) == 1 and vcases[0]["amount_paise"] > 0                     # the customer's money for B's goods is owed
    assert _run(c, lambda: reconciliation.liabilities())["checks"]["cancelled_money_without_obligation"] == 0
    assert not [i for i in _cod(c)["issues"] if i["order_id"] == o["id"]]       # B's goods are owed back: nothing to flag


# ======================================================================== reconciliation detection (injected inconsistencies)
def _inject(c, fn):
    _run(c, fn)


def test_recon_detects_resolution_after_cancellation(c):
    o = _cod_order(c)
    assert _admin_cancel(c, o).status_code == 200
    later = "2999-01-01T00:00:00+00:00"
    _inject(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {
        "payment_status": "paid", "cod_collected_at": later, "cod_collected_paise": o["total_paise"], "cod_expected_paise": o["total_paise"],
        "cod_collection": {"type": "courier_confirmation", "reference": _ref(), "collected_paise": o["total_paise"],
                           "expected_paise": o["total_paise"]}}}))
    d = _cod(c)
    hit = [i for i in d["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_resolved_after_cancellation"]
    assert d["status"] == "attention" and hit and hit[0]["severity"] == "critical" and hit[0]["amount_paise"] == o["total_paise"]
    for k in ("severity", "order_id", "collection_ref", "vendor_ids", "amount_paise", "currency", "detected_state", "reason",
              "detected_at", "remediation"):
        assert k in hit[0]
    _inject(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "cod_pending"},
                                                              "$unset": {"cod_collected_at": "", "cod_collection": "",
                                                                         "cod_collected_paise": "", "cod_expected_paise": ""}}))


def test_recon_detects_paid_cod_without_collection_record_and_mismatched_amounts(c):
    a, b, x = _cod_order(c), _cod_order(c), _cod_order(c)
    _inject(c, lambda: db.orders.update_one({"id": a["id"]}, {"$set": {"payment_status": "paid"}}))
    assert _collect(c, b).status_code == 200
    _inject(c, lambda: db.orders.update_one({"id": b["id"]}, {"$set": {"cod_collected_paise": b["total_paise"] - 1}}))
    assert _collect(c, x).status_code == 200
    _inject(c, lambda: db.orders.update_one({"id": x["id"]}, {"$set": {"cod_collection.collected_paise": x["total_paise"] * 2,
                                                                       "cod_collected_paise": x["total_paise"] * 2}}))
    d = _cod(c)
    reasons = {(i["order_id"], i["reason"]) for i in d["issues"]}
    assert d["checks"]["cod_paid_without_collection_record"] >= 1                # counted (informational: legacy orders have none)
    assert "cod_paid_without_collection_record" not in d["attention_checks"]
    assert (b["id"], "cod_collection_record_inconsistent") in reasons
    assert (x["id"], "cod_collected_more_than_order_total") in reasons
    for o in (a, b, x):
        _inject(c, lambda o=o: db.orders.delete_one({"id": o["id"]}))
    _inject(c, lambda: db.vendor_ledger.delete_many({"order_id": {"$in": [b["id"], x["id"]]}}))


def test_recon_detects_discrepancy_state_mismatch_and_sales_without_collection(c):
    a = _cod_order(c)
    exp = _get(c, a["id"])["total_paise"]
    _collect(c, a, paise=exp - 100)
    _inject(c, lambda: db.orders.update_one({"id": a["id"]}, {"$set": {"payment_status": "paid"}}))      # hold never closed
    b = _cod_order(c)
    _inject(c, lambda: db.vendor_ledger.insert_one({"id": new_id(), "vendor_id": S["vA"]["id"], "type": "SALE_COLLECTED",
                                                    "amount_paise": 50000, "source_key": f"sale:{b['id']}:{S['vA']['id']}", "order_id": b["id"],
                                                    "created_at": now_iso()}))
    d = _cod(c)
    reasons = {(i["order_id"], i["reason"]) for i in d["issues"]}
    assert (a["id"], "cod_discrepancy_state_mismatch") in reasons
    assert (b["id"], "cod_sale_recorded_without_collection") in reasons
    hit = next(i for i in d["issues"] if i["order_id"] == b["id"])
    assert hit["severity"] == "critical" and S["vA"]["id"] in hit["vendor_ids"]
    _inject(c, lambda: db.orders.delete_many({"id": {"$in": [a["id"], b["id"]]}}))
    _inject(c, lambda: db.vendor_ledger.delete_many({"order_id": b["id"]}))


def test_recon_detects_sales_beyond_the_collected_cash(c):
    o = _cod_order(c)
    exp = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=exp - 40000)
    assert _resolve(c, o, resolution="accept_short", paise=exp - 40000).status_code == 200
    _inject(c, lambda: db.vendor_ledger.insert_one({"id": new_id(), "vendor_id": S["vB"]["id"], "type": "SALE_COLLECTED",
                                                    "amount_paise": exp, "source_key": f"sale-extra:{o['id']}", "order_id": o["id"],
                                                    "created_at": now_iso()}))
    d = _cod(c)
    assert any(i["order_id"] == o["id"] and i["reason"] == "cod_sales_exceed_collected_cash" for i in d["issues"])
    _inject(c, lambda: db.vendor_ledger.delete_one({"source_key": f"sale-extra:{o['id']}"}))


def test_recon_detects_duplicate_evidence_and_duplicate_collection_audit(c):
    a, b = _cod_order(c, two=False), _cod_order(c, two=False)
    shared = _ref()
    assert _collect(c, a, ref=shared).status_code == 200
    assert _collect(c, b, ref=shared).status_code == 200
    _inject(c, lambda: db.audit_logs.insert_one({"id": new_id(), "user_id": S["adm"]["id"], "action": "cod_collected", "entity": "order",
                                                 "entity_id": a["id"], "created_at": now_iso()}))
    d = _cod(c)
    reasons = {i["reason"] for i in d["issues"]}
    assert "cod_evidence_reference_on_more_than_one_order" in reasons
    assert any(i["order_id"] == a["id"] and i["reason"] == "cod_collection_recorded_more_than_once" for i in d["issues"])


def test_recon_cod_is_read_only_even_with_issues(c):
    before = _fingerprint(c)
    _cod(c)
    _run(c, lambda: reconciliation.run())
    assert _fingerprint(c) == before


def test_recon_detects_cash_collected_for_goods_a_vendor_did_not_supply(c):
    """The old stale-amount outcome (test_09 on the old code): full cash recorded, vendor B's group rejected, nothing owed back."""
    o = _cod_order(c)
    assert _collect(c, o).status_code == 200
    _inject(c, lambda: db.orders.update_one({"id": o["id"], "fulfilments.vendor_id": S["vB"]["id"]},
                                            {"$set": {"fulfilments.$.status": "rejected"}}))
    from cod_rules import expected_cod_paise
    g = _get(c, o["id"])
    d = _cod(c)
    hit = [i for i in d["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_collected_for_unsupplied_goods"]
    assert hit and hit[0]["amount_paise"] == g["cod_expected_paise"] - expected_cod_paise(g) > 0
    assert hit[0]["remediation"] == "open_refund_obligation" and S["vB"]["id"] in hit[0]["vendor_ids"]
    _inject(c, lambda: db.orders.delete_one({"id": o["id"]}))
    _inject(c, lambda: db.vendor_ledger.delete_many({"order_id": o["id"]}))


def test_write_guard_pins_state_cancellation_and_vendor_split():
    from cod_rules import write_guard
    o = {"id": "o1", "fulfilments": [{"vendor_id": "A", "status": "new"}, {"vendor_id": "B", "status": "rejected"}]}
    g = write_guard(o, "cod_pending")
    assert g["id"] == "o1" and g["payment_status"] == "cod_pending" and g["status"] == {"$nin": ["cancelled", "refunded"]}
    assert g["$and"][0]["fulfilments"]["$elemMatch"] == {"vendor_id": "A", "status": {"$nin": ["rejected", "cancelled", "returned_to_origin"]}}
    assert g["$and"][1]["fulfilments"]["$elemMatch"] == {"vendor_id": "B", "status": {"$in": ["rejected", "cancelled", "returned_to_origin"]}}
    assert "$and" not in write_guard({"id": "o2", "fulfilments": []}, "cod_discrepancy")


def test_retry_on_an_order_collected_before_the_audit_marker_never_duplicates_its_audit(c):
    o = _cod_order(c, two=False)
    assert _collect(c, o).status_code == 200
    _inject(c, lambda: db.orders.update_one({"id": o["id"]}, {"$unset": {"cod_collection_audited": ""}}))   # as a legacy order
    assert _collect(c, o).json().get("already") is True
    assert _audits(c, o["id"], "cod_collected") == 1


# ======================================================================== review fixes (P03C-R01 ... R11)
def test_r01_r02_vendor_rejection_during_a_hold_is_resolved_against_the_amount_due_now(c):
    """Review P03C-R01 (High): resolving against the hold-time amount recorded cash for goods never delivered, with no refund owed.
    P03C-R02: the commission base must exclude those goods, as on a direct collection."""
    o = _cod_order(c)
    hold_expected = _get(c, o["id"])["total_paise"]
    _collect(c, o, etype="manual_exception")                                     # held at the full amount
    assert _vendor(c, o, "vb", "rejected").status_code == 200                     # B does not supply, while the order is held
    from cod_rules import expected_cod_paise, unsupplied_goods_paise
    g = _get(c, o["id"])
    now_due = expected_cod_paise(g)
    assert now_due < hold_expected and g["cod_discrepancy"]["expected_paise"] == hold_expected
    assert _cod(c)["checks"]["cod_hold_amount_changed"] >= 1                     # surfaced while held
    r = _resolve(c, o, paise=hold_expected)                                      # the stale amount is refused
    assert r.status_code == 422 and "due now" in r.json()["detail"], r.text
    assert _get(c, o["id"])["payment_status"] == "cod_discrepancy"
    assert _resolve(c, o, paise=now_due).status_code == 200
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["cod_expected_paise"] == g["cod_collected_paise"] == now_due
    assert g["commission_base_paise"] == g["subtotal_paise"] - unsupplied_goods_paise(g)[1]
    assert _sale_count(c, o["id"]) == 1 and not [i for i in _cod(c)["issues"] if i["order_id"] == o["id"]]


def test_r05_a_vendor_part_cancelled_before_collection_is_not_a_false_alarm(c):
    o = _cod_order(c)
    assert _vendor(c, o, "va", "accepted", note="").status_code == 200
    assert _vendor(c, o, "va", "cancelled").status_code == 200                    # A cancels its part (T1)
    assert _collect(c, o).status_code == 200                                     # cash for B (T2)
    assert _admin_cancel(c, o).status_code == 200                                # the order is cancelled; refund case (T3)
    assert _get(c, o["id"]).get("cancelled_at")
    assert not [i for i in _cod(c)["issues"] if i["order_id"] == o["id"]]


def test_r04_a_held_order_set_to_refunded_is_surfaced_and_cannot_be_resolved(c):
    o = _cod_order(c, two=False)
    exp = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=exp - 500)
    r = c.put(f"/api/admin/orders/{o['id']}/status", headers=_hdr("sup"), json={"status": "refunded", "reason": "test"})
    assert r.status_code == 409, r.text                                           # fixed in Programme 03-D (was 200)
    assert _get(c, o["id"])["status"] != "refunded"
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "refunded"}}))    # a legacy record in that state
    assert _resolve(c, o, paise=exp - 500, resolution="accept_short").status_code == 409
    d = _cod(c)
    assert any(i["order_id"] == o["id"] and i["reason"] == "cancelled_order_with_open_cod_discrepancy"
               and i["detected_state"]["status"] == "refunded" for i in d["issues"])


def test_r11_a_report_that_lost_to_a_full_confirmation_is_kept_on_record(c, monkeypatch):
    o = _cod_order(c, two=False)
    exp = _get(c, o["id"])["total_paise"]
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: shop_routes.cod_collected(o["id"], None, S["adm"], _body(exp)))
    r = c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm2"), json=_body(exp - 700))
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]
    assert r.status_code == 200 and r.json().get("already") is True
    _assert_collected_once(c, o, vendors=1)
    assert _audits(c, o["id"], "cod_report_after_collection") == 1
