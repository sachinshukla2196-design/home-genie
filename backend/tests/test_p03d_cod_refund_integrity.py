"""Programme 03-D: COD refund-state integrity (P03C-R04), the open-hold / cancellation interaction (P03C-OD-01, current behaviour
only - no policy is assumed), excess COD cash (P03C-OD-02, detection and refusal only), and the reconciliation checks for them.

Everything is checked against the PERSISTED database. Races are injected for real (production code executed between a request's
read and its write); crashes are raised at real points and recovered by the production paths. In-process, THROWAWAY database on
the isolated test MongoDB only; no courier, gateway, refund provider or notification provider is called.
Run in its own process: `pytest tests/test_p03d_cod_refund_integrity.py -n 0`.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03d_test"), "JWT_SECRET": "p03d-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
from homegenie_sharing import issue_token  # noqa: E402  (OD-P08-01: orders carry a signed referral token)
import db_indexes  # noqa: E402
import shop_routes  # noqa: E402
import finance_routes  # noqa: E402
import order_completion  # noqa: E402
import reconciliation  # noqa: E402
from cod_rules import expected_cod_paise, unsupplied_goods_paise  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

ADDR = {"full_name": "Kavya Nair", "mobile": "9000066666", "line1": "6 Road", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
_REF = {"n": 0}
OLD = "2000-01-01T00:00:00+00:00"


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
            for key, role, did in (("cust", "customer", "CU3D0001"), ("hg", "distributor", "HG3D0001"), ("adm", "admin", "P3DADM"),
                                   ("adm2", "admin", "P3DADM2"), ("sup", "super_admin", "P3DSUP"), ("fin", "accounts_admin", "P3DFIN"),
                                   ("fin2", "accounts_admin", "P3DFIN2"), ("va", "vendor", "P3DVA"), ("vb", "vendor", "P3DVB")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000660{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                if u.get("role") == "distributor" and u.get("status") == "green":   # an established HG (qualifying purchase done)
                    u["hg_qualification"] = {"order_id": "pre-existing", "status": "confirmed", "kind": "first", "benefit": True}
                await db.users.insert_one(dict(u))
                S[key] = u
            for vk, uk, code in (("vA", "va", "P3DA"), ("vB", "vb", "P3DB")):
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
    pid = "p3d-" + new_id()[:8]
    _run(c, lambda: db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Item " + vk, "images": [], "mrp": price + 300,
                                            "selling_price": price, "gst_percent": 5, "stock": 50, "category": "Sarees", "options": [],
                                            "vendor_id": S[vk]["id"], "vendor_name": "Vendor " + vk, "is_active": True,
                                            "approval_status": "approved", "created_at": now_iso()}))
    return pid


def _order(c, two=True, method="cod"):
    items = [{"product_id": _product(c, "vA", 1200.0), "quantity": 1}]
    if two:
        items.append({"product_id": _product(c, "vB", 800.0), "quantity": 1})
    r = c.post("/api/orders", json={"items": items, "address": ADDR, "payment_method": method, "attribution_token": issue_token(ref="HG3D0001")}, headers=_hdr("cust"))
    assert r.status_code == 200, r.text
    return r.json()


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _ref():
    _REF["n"] += 1
    return f"AWB-P3D-{_REF['n']:05d}"


def _body(paise, etype="courier_confirmation"):
    return {"amount_collected": paise / 100, "evidence_type": etype, "evidence_reference": _ref()}


def _collect(c, o, who="adm", paise=None, etype="courier_confirmation"):
    amt = expected_cod_paise(_get(c, o["id"])) if paise is None else paise
    return c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr(who), json=_body(amt, etype))


def _resolve(c, o, paise, who="fin", resolution="confirm_full"):
    return c.post(f"/api/admin/finance/cod-discrepancies/{o['id']}/resolve", headers=_hdr(who),
                  json={"resolution": resolution, "reason": "Checked against the courier remittance", "collected_amount": paise / 100,
                        "evidence_type": "courier_confirmation", "evidence_reference": _ref()})


def _status(c, o, status, who="sup"):
    return c.put(f"/api/admin/orders/{o['id']}/status", headers=_hdr(who), json={"status": status, "reason": "test"})


def _vendor(c, o, uk, status, note="Item is out of stock"):
    return c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr(uk), json={"status": status, "note": note})


def _case_action(c, case_id, who, action, **kw):
    return c.post(f"/api/admin/refund-cases/{case_id}/action", headers=_hdr(who), json={"action": action, **kw})


def _confirm(c, case_id, who="fin2", ref="UTR-P3D-0001"):
    return _case_action(c, case_id, who, "confirm", reference=ref, confirmation_type="manual_reconciliation",
                        note="Bank statement checked: cash returned to the customer")


def _cases(c, oid):
    return _run(c, lambda: db.refund_cases.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _refund_events(c, oid):
    return _run(c, lambda: db.order_refunds.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _ledger(c, oid, vendor=None):
    q = {"order_id": oid, **({"vendor_id": vendor} if vendor else {})}
    return _run(c, lambda: db.vendor_ledger.find(q, {"_id": 0}).to_list(None))


def _net_sale(c, oid, vendor=None):
    return sum(e["amount_paise"] for e in _ledger(c, oid, vendor) if e["type"] in ("SALE_COLLECTED", "SALE_REVERSAL"))


def _audits(c, oid, action):
    return _run(c, lambda: db.audit_logs.count_documents({"entity_id": oid, "action": action}))


def _liab(c):
    return _run(c, lambda: reconciliation.liabilities())


def _cod(c):
    return _run(c, lambda: reconciliation.cod())


def _issues(d, oid):
    return {i["reason"] for i in d["issues"] if oid in (i.get("order_id") or "")}


def _fingerprint(c):
    """Whole database, minus documents MongoDB's TTL monitor may delete meanwhile (P03E-FLAKY-02: tests/fingerprint_util.py)."""
    from fingerprint_util import db_fingerprint
    return c.portal.call(lambda: db_fingerprint(db))


def _after_first_read(monkeypatch, oid, action, match=None):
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
            except Exception as e:
                state["result"] = e
        return doc
    monkeypatch.setattr(cls, "find_one", patched)
    return state, (lambda: monkeypatch.setattr(cls, "find_one", original))


def _paid_then_cancelled(c, two=True):
    """A validly collected COD order, then cancelled: the existing rule (G1) records one cancel:<order> refund case."""
    o = _order(c, two=two)
    assert _collect(c, o).status_code == 200
    assert _status(c, o, "cancelled").status_code == 200
    case = next(x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}")
    return o, case


def _no_refund_trace(c, o):
    g = _get(c, o["id"])
    assert int(g.get("refunded_paise") or 0) == 0 and g.get("payment_status") not in ("refunded", "partially_refunded")
    assert _refund_events(c, o["id"]) == [] and _cases(c, o["id"]) == []
    return g


# ======================================================================== reconciliation clean state (fresh database, first)
def test_recon_clean_state_no_false_positive_and_read_only(c):
    o1, case = _paid_then_cancelled(c)
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, case["id"], ref="UTR-CLEAN-1").status_code == 200
    o2 = _order(c)
    assert _status(c, o2, "cancelled").status_code == 200                      # cancelled before any cash
    o3 = _order(c)
    assert _collect(c, o3).status_code == 200
    assert _vendor(c, o3, "vb", "rejected").status_code in (200, 409)          # after collection: vendor B's lines owed back (G2)
    before = _fingerprint(c)
    li, cd = _liab(c), _cod(c)
    _run(c, lambda: reconciliation.run())
    assert _fingerprint(c) == before
    assert li["status"] == "ok", li["issues"]
    assert cd["status"] == "ok", cd["issues"]


# ======================================================================== P03D-01 refund-state integrity
@pytest.mark.parametrize("state", ["cod_pending", "cod_discrepancy", "online_pending"])
def test_unpaid_order_cannot_be_marked_refunded(c, state):
    o = _order(c, method="online" if state == "online_pending" else "cod")
    if state == "cod_discrepancy":
        _collect(c, o, etype="manual_exception")
    before = _get(c, o["id"])
    r = _status(c, o, "refunded")
    assert r.status_code == 409 and "Nothing has been paid" in r.json()["detail"], r.text
    g = _no_refund_trace(c, o)
    assert g["status"] == before["status"] and g["payment_status"] == before["payment_status"]
    assert g.get("stock_reserved") == before.get("stock_reserved")             # no silent stock leak either
    assert _audits(c, o["id"], "order_status_changed") == 0


def test_unpaid_cancelled_cod_stays_distinguishable_from_refunded(c):
    o = _order(c)
    assert _status(c, o, "cancelled").status_code == 200
    assert _status(c, o, "refunded").status_code in (409,)
    g = _no_refund_trace(c, o)
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_pending"


def test_concurrent_refunded_requests_on_an_unpaid_order_all_refused(c):
    o = _order(c)
    with ThreadPoolExecutor(4) as ex:
        rs = list(ex.map(lambda who: _status(c, o, "refunded", who), ["sup", "adm", "adm2", "sup"]))
    assert all(r.status_code == 409 for r in rs)
    _no_refund_trace(c, o)


def test_collected_cod_follows_the_existing_refund_path_once(c):
    o, case = _paid_then_cancelled(c)
    g = _get(c, o["id"])
    assert case["amount_paise"] == g["cod_collected_paise"] and _status(c, o, "refunded").status_code == 400   # use Refund flow
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, case["id"], who="fin").status_code == 403                # maker-checker unchanged
    assert _confirm(c, case["id"]).status_code == 200
    g = _get(c, o["id"])
    assert g["payment_status"] == "refunded" and g["refunded_paise"] == g["cod_collected_paise"]
    assert _confirm(c, case["id"]).status_code in (200, 400, 409)              # retry with the same reference
    assert _confirm(c, case["id"], ref="UTR-OTHER-9").status_code in (400, 409)   # a second completion is refused
    g2 = _get(c, o["id"])
    assert g2["refunded_paise"] == g["refunded_paise"] and len([e for e in _refund_events(c, o["id"]) if e["status"] == "completed"]) == 1
    assert _get(c, o["id"])["status"] == "cancelled"                            # a cancelled order is never re-opened (unchanged)
    assert _liab(c)["checks"]["refund_exceeds_money_in"] == 0


def test_an_order_whose_cash_was_fully_returned_may_be_marked_refunded(c):
    """The legitimate route to the `refunded` status: the money went back through the existing refund flow first."""
    o = _order(c, two=False)
    assert _collect(c, o).status_code == 200
    assert _status(c, o, "refunded").status_code == 400                        # paid: use the Refund action (unchanged)
    r = c.post(f"/api/admin/orders/{o['id']}/refund", headers=_hdr("fin"), json={"reference": "UTR-FULL-1", "reason": "customer request"})
    assert r.status_code == 200, r.text
    case = next(x for x in _cases(c, o["id"]) if x["status"] == "initiated")
    assert _confirm(c, case["id"], ref="UTR-FULL-1").status_code == 200
    assert _get(c, o["id"])["payment_status"] == "refunded"
    assert _status(c, o, "refunded").status_code == 200
    assert "order_marked_refunded_without_refund" not in _issues(_liab(c), o["id"])


def test_concurrent_confirmations_complete_the_refund_once(c):
    o, case = _paid_then_cancelled(c, two=False)
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    with ThreadPoolExecutor(3) as ex:
        rs = list(ex.map(lambda ref: _confirm(c, case["id"], ref=ref), ["UTR-C-1", "UTR-C-2", "UTR-C-3"]))
    assert sum(1 for r in rs if r.status_code == 200) == 1, [r.text for r in rs]
    g = _get(c, o["id"])
    assert g["refunded_paise"] == g["cod_collected_paise"] and len([e for e in _refund_events(c, o["id"]) if e["status"] == "completed"]) == 1


def test_concurrent_refund_action_and_cancellation_never_promise_more_than_collected(c):
    o = _order(c)
    assert _collect(c, o).status_code == 200
    collected = _get(c, o["id"])["cod_collected_paise"]
    with ThreadPoolExecutor(2) as ex:
        f1 = ex.submit(lambda: c.post(f"/api/admin/orders/{o['id']}/refund", headers=_hdr("fin"),
                                      json={"reference": "UTR-RACE-1", "reason": "customer request"}))
        f2 = ex.submit(lambda: _status(c, o, "cancelled"))
        f1.result(), f2.result()
    live = [x for x in _cases(c, o["id"]) if x["status"] in ("awaiting_review", "initiated", "confirmed", "failed")]
    assert sum(x["amount_paise"] for x in live) <= collected
    assert _liab(c)["checks"]["liabilities_exceed_money_in"] == 0


def test_stale_read_refund_booking_is_refused_at_the_write(c, monkeypatch):
    """The refund engine read a paid order; if, at the write, the order no longer holds money in (here: forced back to cash-due),
    the reservation must not record a refund (old code: payment_status 'refunded' on an order with no cash)."""
    o, case = _paid_then_cancelled(c, two=False)
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200

    async def flip():
        await db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "cod_pending"}})
    st, undo = _after_first_read(monkeypatch, o["id"], flip, match=lambda a, k: a and a[0] == {"id": o["id"]} and len(a) == 1 and not k)
    r = _confirm(c, case["id"], ref="UTR-STALE-1")
    undo()
    assert st["done"] and r.status_code == 409, r.text
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and int(g.get("refunded_paise") or 0) == 0
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "paid"}}))
    assert _confirm(c, case["id"], ref="UTR-STALE-1").status_code == 200       # the same reference completes once state is valid
    assert _get(c, o["id"])["payment_status"] == "refunded"


def test_orphan_case_on_an_unpaid_order_can_never_complete_a_refund(c):
    o = _order(c, two=False)
    cid = new_id()
    _run(c, lambda: db.refund_cases.insert_one({"id": cid, "number": "RC-ORPHAN", "order_id": o["id"], "order_number": o["order_number"],
                                                "user_id": o["user_id"], "kind": "admin_refund", "amount_paise": o["total_paise"],
                                                "currency": "INR", "status": "initiated", "initiated_by": S["fin"]["id"],
                                                "initiators": [S["fin"]["id"]], "source_key": f"orphan:{o['id']}", "events": [],
                                                "created_at": now_iso(), "updated_at": now_iso()}))
    r = _confirm(c, cid, ref="UTR-ORPHAN-1")
    assert r.status_code in (400, 409, 422) or _run(c, lambda: db.refund_cases.find_one({"id": cid}))["status"] != "confirmed", r.text
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and int(g.get("refunded_paise") or 0) == 0
    assert not [e for e in _refund_events(c, o["id"]) if e["status"] == "completed"]
    assert "liability_without_money_in" in _issues(_liab(c), o["id"])
    _run(c, lambda: db.refund_cases.delete_one({"id": cid}))
    _run(c, lambda: db.order_refunds.delete_many({"order_id": o["id"]}))


def test_crash_during_refund_booking_never_completes_falsely_and_resumes_once(c, monkeypatch):
    o, case = _paid_then_cancelled(c, two=False)
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    real = shop_routes._reserve_refund

    async def boom(*a, **k):
        raise Crash("before_reservation")
    monkeypatch.setattr(shop_routes, "_reserve_refund", boom)
    assert _confirm(c, case["id"], ref="UTR-CRASH-1").status_code == 500
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and int(g.get("refunded_paise") or 0) == 0
    assert _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}))["status"] == "initiated"     # not confirmed
    assert [e["status"] for e in _refund_events(c, o["id"])] == ["processing"]                       # not completed
    monkeypatch.setattr(shop_routes, "_reserve_refund", real)
    assert _confirm(c, case["id"], ref="UTR-CRASH-1").status_code == 200
    assert _confirm(c, case["id"], ref="UTR-CRASH-1").status_code in (200, 400, 409)
    g = _get(c, o["id"])
    assert g["refunded_paise"] == g["cod_collected_paise"] and g["payment_status"] == "refunded"


# ======================================================================== P03D-02 open hold and cancellation (current behaviour)
def test_cancelling_a_held_order_records_the_reported_cash_and_points_to_the_decision(c):
    """CURRENT behaviour, pending owner decision P03C-OD-01: the cancellation is allowed (unchanged rule); nothing is recorded as
    collected; the reported cash is put on record (response + audit) and reconciliation surfaces it."""
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total - 3000)
    r = _status(c, o, "cancelled")
    assert r.status_code == 200, r.text
    hold = r.json()["cod_hold_open"]
    assert hold["reported_paise"] == total - 3000 and hold["decision"] == "P03C-OD-01"
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": o["id"], "action": "order_status_changed"}, {"_id": 0}))
    assert rec["new_value"]["cod_hold_open"]["reported_paise"] == total - 3000 and rec["old_value"]["payment_status"] == "cod_discrepancy"
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_discrepancy" and "cod_collection" not in g and _net_sale(c, o["id"]) == 0
    assert "cancelled_order_with_open_cod_discrepancy" in _issues(_cod(c), o["id"])
    for who in ("fin", "fin2", "fin"):                                          # repeated resolution attempts: each refused, recorded
        assert _resolve(c, o, total - 3000, who=who, resolution="accept_short").status_code == 409
    assert _audits(c, o["id"], "cod_discrepancy_resolution_refused") == 3
    assert _status(c, o, "cancelled").status_code == 200                       # repeated cancellation: no second transition
    assert _audits(c, o["id"], "order_status_changed") == 2 and len(_cases(c, o["id"])) == 0


def test_hold_resolved_before_cancellation_follows_the_refund_rule(c):
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total - 3000)
    assert _resolve(c, o, total - 3000, resolution="accept_short").status_code == 200
    r = _status(c, o, "cancelled")
    assert r.status_code == 200 and "cod_hold_open" not in r.json()
    cs = [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]
    assert len(cs) == 1 and cs[0]["amount_paise"] == total - 3000                # never more than the cash actually collected


def test_resolution_landing_inside_a_cancellation_wins_and_the_stale_cancel_is_refused(c, monkeypatch):
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total - 3000)
    body = {"resolution": "accept_short", "reason": "Checked against the courier remittance", "collected_amount": (total - 3000) / 100,
            "evidence_type": "courier_confirmation", "evidence_reference": _ref()}
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: finance_routes.resolve_cod_discrepancy(o["id"], None, S["fin"], body))
    r = _status(c, o, "cancelled")
    undo()
    assert st["done"] and not isinstance(st["result"], Exception), st["result"]
    assert r.status_code == 409
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["status"] != "cancelled" and g["cod_collected_paise"] == total - 3000


def test_cash_report_landing_inside_a_cancellation_is_refused_by_the_pinned_cancel(c, monkeypatch):
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    st, undo = _after_first_read(monkeypatch, o["id"], lambda: shop_routes.cod_collected(o["id"], None, S["adm"], _body(total - 3000)))
    r = _status(c, o, "cancelled")
    undo()
    assert st["done"] and r.status_code == 409
    g = _get(c, o["id"])
    assert g["status"] != "cancelled" and g["payment_status"] == "cod_discrepancy"


def test_concurrent_cancellation_and_resolution_end_in_a_valid_state(c):
    for _ in range(4):
        o = _order(c)
        total = _get(c, o["id"])["total_paise"]
        _collect(c, o, paise=total - 3000)
        with ThreadPoolExecutor(2) as ex:
            f1 = ex.submit(lambda: _resolve(c, o, total - 3000, resolution="accept_short"))
            f2 = ex.submit(lambda: _status(c, o, "cancelled"))
            f1.result(), f2.result()
        g = _get(c, o["id"])
        if g["payment_status"] == "paid":                                       # resolved first (and maybe validly cancelled after)
            if g["status"] == "cancelled":
                assert len([x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]) == 1
        else:                                                                   # cancelled first: the hold stays open, refused
            assert g["status"] == "cancelled" and g["payment_status"] == "cod_discrepancy" and "cod_collection" not in g


# ======================================================================== P03D-03 excess cash (detection and refusal only)
def test_vendor_rejection_during_a_hold_cash_above_the_amount_due_is_never_recorded(c):
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, etype="manual_exception")                                    # held at the full amount
    assert _vendor(c, o, "vb", "rejected").status_code == 200
    due = expected_cod_paise(_get(c, o["id"]))
    assert due < total
    reasons = _issues(_cod(c), o["id"])
    assert {"cod_hold_amount_changed"} <= reasons
    assert _resolve(c, o, total).status_code == 422                            # excess refused - not revenue, not a sale
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_discrepancy" and _net_sale(c, o["id"]) == 0
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"cod_discrepancy.collected_paise": total}}))   # cash reported in full
    d = _cod(c)
    hit = [i for i in d["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_hold_reports_excess_cash"]
    assert hit and hit[0]["amount_paise"] == total - due
    assert _resolve(c, o, due).status_code == 200                              # only the amount due can be recorded
    g = _get(c, o["id"])
    assert g["cod_collected_paise"] == due and g["commission_base_paise"] == g["subtotal_paise"] - unsupplied_goods_paise(g)[1]
    assert _net_sale(c, o["id"], S["vB"]["id"]) == 0 and _net_sale(c, o["id"], S["vA"]["id"]) > 0
    assert _resolve(c, o, due, who="fin2").status_code in (404, 409)           # retry: never twice
    assert not _issues(_cod(c), o["id"]) - {"cod_hold_reports_excess_cash"}


def test_cash_reported_above_the_amount_due_on_a_direct_collection_is_held_and_detected(c):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    assert _collect(c, o, paise=total + 5000).json()["discrepancy"] is True
    hit = [i for i in _cod(c)["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_hold_reports_excess_cash"]
    assert hit and hit[0]["amount_paise"] == 5000 and hit[0]["remediation"] == "finance_review_excess_cash"
    assert _resolve(c, o, total + 5000).status_code == 422                     # cannot be recorded as a collection
    assert _get(c, o["id"])["payment_status"] == "cod_discrepancy" and _net_sale(c, o["id"]) == 0


def test_rejection_after_collection_reverses_the_vendor_sale_and_owes_the_cash_back(c):
    o = _order(c)
    assert _collect(c, o).status_code == 200
    assert _net_sale(c, o["id"], S["vB"]["id"]) > 0
    assert _vendor(c, o, "vb", "rejected").status_code == 200
    assert _net_sale(c, o["id"], S["vB"]["id"]) == 0                           # not vendor revenue, not settlement-eligible
    vc = [x for x in _cases(c, o["id"]) if x["source_key"].startswith("vreject:")]
    assert len(vc) == 1 and vc[0]["amount_paise"] > 0                           # owed back to the customer (G2)
    g = _get(c, o["id"])
    assert g["cod_collection"] and _audits(c, o["id"], "cod_collected") == 1   # the collection stays on record
    assert not _issues(_cod(c), o["id"])


def test_crash_after_resolution_then_cancellation_never_posts_sales(c, monkeypatch):
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total - 3000)

    def fault(p, **ctx):
        if p == "cod_resolve_after_claim":
            raise Crash(p)
    monkeypatch.setattr(finance_routes, "_cod_fault", fault)
    assert _resolve(c, o, total - 3000, resolution="accept_short").status_code == 500
    monkeypatch.setattr(finance_routes, "_cod_fault", lambda p, **ctx: None)
    assert _get(c, o["id"])["completion_due"] is True
    assert _status(c, o, "cancelled").status_code == 200                       # cancelled before the repair ran
    _run(c, lambda: order_completion.repair_incomplete_completions())

    async def two():
        import asyncio
        return await asyncio.gather(order_completion.repair_incomplete_completions(), order_completion.repair_incomplete_completions())
    _run(c, two)
    g = _get(c, o["id"])
    assert not g.get("completion_due") and _net_sale(c, o["id"]) == 0
    cs = [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]
    assert len(cs) == 1 and cs[0]["amount_paise"] == total - 3000


# ======================================================================== reconciliation detection (injected legacy / corrupt states)
def test_recon_detects_refund_states_without_a_basis(c):
    a, b, x = _order(c, two=False), _order(c, two=False), _order(c, two=False)
    _run(c, lambda: db.orders.update_one({"id": a["id"]}, {"$set": {"status": "refunded"}}))                 # legacy status change
    _run(c, lambda: db.orders.update_one({"id": b["id"]}, {"$set": {"payment_status": "refunded", "refunded_paise": b["total_paise"]}}))
    assert _collect(c, x).status_code == 200
    _run(c, lambda: db.orders.update_one({"id": x["id"]}, {"$set": {"refunded_paise": x["total_paise"] + 100, "payment_status": "refunded"}}))
    li = _liab(c)
    hit = next(i for i in li["issues"] if i["order_id"] == a["id"])
    assert hit["reason"] == "order_marked_refunded_without_refund" and hit["detected_state"]["stock_still_reserved"] is True
    assert "refund_recorded_without_money_in" in _issues(li, b["id"])
    assert next(i for i in li["issues"] if i["order_id"] == b["id"] and i["reason"] == "refund_recorded_without_money_in")["severity"] == "critical"
    assert "refund_exceeds_money_in" in _issues(li, x["id"])
    for o in (a, b, x):
        _run(c, lambda o=o: db.orders.delete_one({"id": o["id"]}))
    _run(c, lambda: db.vendor_ledger.delete_many({"order_id": x["id"]}))
    _run(c, lambda: db.commission_plans.delete_many({"_id": x["id"]}))


def test_recon_detects_sale_and_commission_on_goods_not_supplied_and_a_stale_audit_marker(c):
    o = _order(c)
    assert _collect(c, o).status_code == 200
    # inject: B's group marked rejected WITHOUT the reversal / refund the real path records (corrupt or legacy record)
    _run(c, lambda: db.orders.update_one({"id": o["id"], "fulfilments.vendor_id": S["vB"]["id"]}, {"$set": {"fulfilments.$.status": "rejected"}}))
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"cod_collection_audited": {"state": "pending", "at": OLD}}}))
    d = _cod(c)
    reasons = _issues(d, o["id"])
    assert {"cod_sale_on_unsupplied_group", "cod_commission_on_unsupplied_goods", "cod_collected_for_unsupplied_goods"} <= reasons
    sale = next(i for i in d["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_sale_on_unsupplied_group")
    assert sale["vendor_ids"] == [S["vB"]["id"]] and sale["amount_paise"] > 0
    assert d["checks"]["cod_audit_marker_stale"] >= 1                           # informational
    _run(c, lambda: db.orders.delete_one({"id": o["id"]}))
    _run(c, lambda: db.vendor_ledger.delete_many({"order_id": o["id"]}))
    _run(c, lambda: db.commission_plans.delete_many({"_id": o["id"]}))


def test_recon_several_defects_on_one_order_are_all_reported_and_read_only(c):
    o = _order(c)
    _status(c, o, "cancelled")
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "cod_discrepancy", "status": "refunded",
                                                                    "cod_discrepancy": {"status": "resolved", "expected_paise": 1,
                                                                                        "collected_paise": 999999}}}))
    before = _fingerprint(c)
    li, cd = _liab(c), _cod(c)
    assert _fingerprint(c) == before
    assert "order_marked_refunded_without_refund" in _issues(li, o["id"])
    assert {"cancelled_order_with_open_cod_discrepancy", "cod_discrepancy_state_mismatch"} <= _issues(cd, o["id"])
    ids = [(i["reason"], i["order_id"]) for i in cd["issues"] + li["issues"]]
    assert len(ids) == len(set(ids))                                            # each defect reported once (deterministic)
    _run(c, lambda: db.orders.delete_one({"id": o["id"]}))


# ======================================================================== independent-review fixes (P03D-F1 ... F9)
def _deliver(c, o, uk):
    for st, note in (("accepted", ""), ("packed", "")):
        assert _vendor(c, o, uk, st, note).status_code == 200
    assert c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr(uk),
                  json={"status": "dispatched", "note": "", "carrier": "DTDC", "tracking_number": "TRK" + o["id"][:6]}).status_code == 200
    assert _vendor(c, o, uk, "delivered", "Handed to customer, OTP 4411").status_code == 200


def _return_and_inspect(c, o, pid):
    r = c.post(f"/api/orders/{o['id']}/returns", headers=_hdr("cust"),
               json={"kind": "return", "items": [{"product_id": pid, "quantity": 1}], "reason": "Damaged on arrival", "photos": []})
    assert r.status_code == 200, r.text
    rid = r.json()["cases"][0]["id"]
    assert c.post(f"/api/vendor/returns/{rid}/action", headers=_hdr("va"), json={"action": "approve", "note": "Send it back"}).status_code == 200
    assert c.post(f"/api/returns/{rid}/ship", headers=_hdr("cust"), json={"carrier": "DTDC", "tracking_number": "RET" + rid[:5]}).status_code == 200
    assert c.post(f"/api/vendor/returns/{rid}/action", headers=_hdr("va"), json={"action": "receive", "note": "Received"}).status_code == 200
    assert c.post(f"/api/vendor/returns/{rid}/inspection", headers=_hdr("va"),
                  json={"lines": [{"index": 0, "outcome": "resellable"}], "note": "Unopened box"}).status_code == 200
    return rid


def test_f1_a_refund_for_a_cod_return_cannot_be_started_before_the_cash_is_recorded(c):
    """Review F1 (High): a return inspected on a COD order whose cash is not confirmed opens its refund case as before (the
    obligation is recorded - existing behaviour), but nobody can START that refund (the maker step that leads to paying the
    customer) until the cash collection is recorded; then it completes once, never above the cash collected."""
    o = _order(c, two=False)
    pid = o["items"][0]["product_id"]
    _deliver(c, o, "va")
    rid = _return_and_inspect(c, o, pid)
    case = next(x for x in _cases(c, o["id"]) if x["source_key"] == f"return:{rid}")
    assert case["status"] == "awaiting_review"                                 # the obligation is on record (unchanged)
    r = _case_action(c, case["id"], "fin", "initiate", method="bank_transfer")
    assert r.status_code == 409 and "not recorded yet" in r.json()["detail"], r.text
    assert _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))["status"] == "awaiting_review"
    # Programme 03-F, owner-approved P03E-R06 (this line used to expect a `liability_without_money_in` issue): the case is tracked
    # while waiting for the cash, reserves NOTHING, and is counted for finance as waiting - no longer reported as an orphan.
    case = _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))
    assert case.get("awaiting_cash") is True
    hold = next(h for h in _get(c, o["id"]).get("refund_holds") or [] if h["key"] == case["source_key"])
    assert hold["awaiting_cash"] is True and hold["amount_paise"] == 0
    liab = _liab(c)
    assert "liability_without_money_in" not in _issues(liab, o["id"]) and liab["checks"]["liabilities_awaiting_cash"] >= 1
    assert _collect(c, o).status_code == 200                                   # the courier's cash is now recorded
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, case["id"], ref="UTR-F1-1").status_code == 200
    g = _get(c, o["id"])
    assert 0 < g["refunded_paise"] <= g["cod_collected_paise"]
    assert "liability_without_money_in" not in _issues(_liab(c), o["id"])


def test_f2_a_group_returned_to_origin_gets_no_sale_when_the_rest_is_collected(c):
    """Review F2: a COD group dispatched → delivery failed → returned to origin, then cash collected for the rest: the old code
    posted a SALE (and vendor commission) for goods neither supplied nor paid for."""
    o = _order(c)
    for st, note in (("accepted", ""), ("packed", "")):
        assert _vendor(c, o, "vb", st, note).status_code == 200
    assert c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr("vb"),
                  json={"status": "dispatched", "note": "", "carrier": "DTDC", "tracking_number": "TRKB" + o["id"][:5]}).status_code == 200
    assert _vendor(c, o, "vb", "delivery_failed", "Customer not reachable").status_code == 200
    assert _vendor(c, o, "vb", "returned_to_origin", "Parcel came back to us").status_code == 200
    assert _collect(c, o).status_code == 200                                   # cash for vendor A's goods (+ fee) only
    assert _ledger(c, o["id"], S["vB"]["id"]) == []                            # no sale, no commission entry for B
    assert _net_sale(c, o["id"], S["vA"]["id"]) > 0
    assert "cod_sale_on_unsupplied_group" not in _issues(_cod(c), o["id"])


def test_f3_cash_reported_on_a_cancelled_order_keeps_its_amount_and_is_reconciled(c):
    o = _order(c)
    assert _status(c, o, "cancelled").status_code == 200
    total = _get(c, o["id"])["total_paise"]
    assert _collect(c, o, paise=total).status_code == 400
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": o["id"], "action": "cod_collection_refused"}, {"_id": 0}))
    assert rec["new_value"]["reported"]["collected_paise"] == total and rec["new_value"]["reported"]["evidence_reference"]
    hit = [i for i in _cod(c)["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_cash_reported_on_closed_order"]
    assert hit and hit[0]["amount_paise"] == total
    g = _get(c, o["id"])
    assert g["payment_status"] == "cod_pending" and "cod_collection" not in g   # still never recorded as collected


def test_f5_open_promises_above_the_cash_actually_collected_are_detected(c):
    o = _order(c)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total - 50000)
    assert _resolve(c, o, total - 50000, resolution="accept_short").status_code == 200
    assert _status(c, o, "cancelled").status_code == 200                       # G1 case for what was collected
    _run(c, lambda: db.refund_cases.insert_one({"id": new_id(), "number": "RC-EXTRA", "order_id": o["id"], "kind": "admin_refund",
                                                "amount_paise": 20000, "status": "awaiting_review", "source_key": f"extra:{o['id']}",
                                                "events": [], "created_at": now_iso()}))
    assert "liabilities_exceed_money_in" in _issues(_liab(c), o["id"])          # old check compared with the order total: missed
    _run(c, lambda: db.refund_cases.delete_one({"source_key": f"extra:{o['id']}"}))


def test_f6_the_refund_action_cancel_is_pinned_to_the_payment_state(c, monkeypatch):
    o = _order(c, two=False)
    assert _collect(c, o).status_code == 200

    async def flip():
        await db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "partially_refunded"}})
    st, undo = _after_first_read(monkeypatch, o["id"], flip)
    r = c.post(f"/api/admin/orders/{o['id']}/refund", headers=_hdr("fin"), json={"reference": "UTR-F6-1", "reason": "x", "cancel_order": True})
    undo()
    assert st["done"] and r.status_code == 409, r.text
    g = _get(c, o["id"])
    assert g["status"] != "cancelled" and not g.get("refund_due_cancel")
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "paid"}}))


def test_f9_no_false_positives_for_refund_before_reversal_and_legacy_cod_and_closed_cases(c):
    o = _order(c)
    assert _collect(c, o).status_code == 200
    vb = S["vB"]["id"]
    sale = next(e for e in _ledger(c, o["id"], vb) if e["type"] == "SALE_COLLECTED")
    # a refund share booked BEFORE B's group was rejected; the later reversal covers only the remainder - net 0 (legitimate)
    _run(c, lambda: db.vendor_ledger.insert_many([
        {"id": new_id(), "vendor_id": vb, "type": "REFUND", "amount_paise": -10000, "source_key": f"refund:f9:{o['id']}", "order_id": o["id"], "posted_at": now_iso()},
        {"id": new_id(), "vendor_id": vb, "type": "SALE_REVERSAL", "amount_paise": -(sale["amount_paise"] - 10000), "source_key": f"salerev:f9:{o['id']}",
         "order_id": o["id"], "posted_at": now_iso()}]))
    _run(c, lambda: db.orders.update_one({"id": o["id"], "fulfilments.vendor_id": vb}, {"$set": {"fulfilments.$.status": "rejected"}}))
    assert "cod_sale_on_unsupplied_group" not in _issues(_cod(c), o["id"])
    leg = _order(c, two=False)                                                  # legacy COD refund: paid_at only, no evidence record
    _run(c, lambda: db.orders.update_one({"id": leg["id"]}, {"$set": {"payment_status": "refunded", "paid_at": OLD, "refunded_paise": leg["total_paise"]}}))
    assert "refund_recorded_without_money_in" not in _issues(_liab(c), leg["id"])
    # a case closed WITHOUT a refund does not cover cash collected for goods not supplied
    _run(c, lambda: db.refund_cases.insert_one({"id": new_id(), "number": "RC-F9", "order_id": o["id"], "kind": "vendor_rejection",
                                                "amount_paise": 999999, "status": "resolved", "outcome": "no_refund",
                                                "source_key": f"f9:{o['id']}", "events": [], "created_at": now_iso()}))
    assert "cod_collected_for_unsupplied_goods" in _issues(_cod(c), o["id"])
    for x in (o, leg):
        _run(c, lambda x=x: db.orders.delete_one({"id": x["id"]}))
        _run(c, lambda x=x: db.vendor_ledger.delete_many({"order_id": x["id"]}))
        _run(c, lambda x=x: db.refund_cases.delete_many({"order_id": x["id"]}))
        _run(c, lambda x=x: db.commission_plans.delete_many({"_id": x["id"]}))
