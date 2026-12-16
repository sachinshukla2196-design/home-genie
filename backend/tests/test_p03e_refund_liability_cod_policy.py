"""Programme 03-E: refund liability reservations (E1), owner-approved COD policies P03C-OD-01 option C (E2: actual-cash outcome
of a hold on a cancelled order) and P03C-OD-02 option A (E3: excess cash owed back), and their reconciliation.

(Harness copied from Programme 03-D:) COD refund-state integrity (P03C-R04), the open-hold / cancellation interaction (P03C-OD-01, current behaviour
only - no policy is assumed), excess COD cash (P03C-OD-02, detection and refusal only), and the reconciliation checks for them.

Everything is checked against the PERSISTED database. Races are injected for real (production code executed between a request's
read and its write); crashes are raised at real points and recovered by the production paths. In-process, THROWAWAY database on
the isolated test MongoDB only; no courier, gateway, refund provider or notification provider is called.
Run in its own process: `pytest tests/test_p03d_cod_refund_integrity.py -n 0`.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03e_test"), "JWT_SECRET": "p03e-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
from homegenie_sharing import issue_token  # noqa: E402  (OD-P08-01: orders carry a signed referral token)
import db_indexes  # noqa: E402
import shop_routes  # noqa: E402
import finance_routes  # noqa: E402
import returns_routes  # noqa: E402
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
            for key, role, did in (("cust", "customer", "CU3E0001"), ("hg", "distributor", "HG3E0001"), ("adm", "admin", "P3EADM"),
                                   ("adm2", "admin", "P3EADM2"), ("sup", "super_admin", "P3ESUP"), ("fin", "accounts_admin", "P3EFIN"),
                                   ("fin2", "accounts_admin", "P3EFIN2"), ("va", "vendor", "P3EVA"), ("vb", "vendor", "P3EVB")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000670{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                if u.get("role") == "distributor" and u.get("status") == "green":   # an established HG (qualifying purchase done)
                    u["hg_qualification"] = {"order_id": "pre-existing", "status": "confirmed", "kind": "first", "benefit": True}
                await db.users.insert_one(dict(u))
                S[key] = u
            for vk, uk, code in (("vA", "va", "P3EA"), ("vB", "vb", "P3EB")):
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
    pid = "p3e-" + new_id()[:8]
    _run(c, lambda: db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Item " + vk, "images": [], "mrp": price + 300,
                                            "selling_price": price, "gst_percent": 5, "stock": 50, "category": "Sarees", "options": [],
                                            "vendor_id": S[vk]["id"], "vendor_name": "Vendor " + vk, "is_active": True,
                                            "approval_status": "approved", "created_at": now_iso()}))
    return pid


def _order(c, two=True, method="cod"):
    items = [{"product_id": _product(c, "vA", 1200.0), "quantity": 1}]
    if two:
        items.append({"product_id": _product(c, "vB", 800.0), "quantity": 1})
    r = c.post("/api/orders", json={"items": items, "address": ADDR, "payment_method": method, "attribution_token": issue_token(ref="HG3E0001")}, headers=_hdr("cust"))
    assert r.status_code == 200, r.text
    return r.json()


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _ref():
    _REF["n"] += 1
    return f"AWB-P3E-{_REF['n']:05d}"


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


def _writeoff(c, case_id, maker="fin", checker="sup", note="Customer withdrew the refund request"):
    """Owner-approved P0-02: a close without refund is requested by one finance admin and applied by a different one."""
    r = _case_action(c, case_id, maker, "resolve", note=note)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    return c.post(f"/api/admin/finance/approvals/{r.json()['approval']['id']}/approve", headers=_hdr(checker), json={"note": ""})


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



def _holds(c, oid):
    return (_get(c, oid) or {}).get("refund_holds") or []


def _promised(c, oid):
    """refunded + every reservation - must never exceed what can be refunded (E1 invariant)."""
    from cod_rules import refundable_total_paise
    from money import paise_of
    g = _get(c, oid)
    return paise_of(g, "refunded_paise", "refunded_amount") + sum(h["amount_paise"] for h in _holds(c, oid)), \
        refundable_total_paise(g, paise_of(g, "total_paise", "total"))


def _paid(c, two=False):
    o = _order(c, two=two)
    assert _collect(c, o).status_code == 200
    return o


def _open(c, o, amount, key):
    g = _get(c, o["id"])
    return _run(c, lambda: returns_routes.open_refund_case(g, "goodwill", amount, "test", key))


def _sweep(c):
    return _run(c, lambda: returns_routes.ensure_cases_for_flagged_orders())


def _fault_at(monkeypatch, module, point):
    def f(p, **ctx):
        if p == point:
            raise Crash(p)
    monkeypatch.setattr(module, "_fault", f, raising=False)


# ======================================================================== E1 refund liability reservations
def test_e1_concurrent_openers_never_promise_more_than_is_refundable(c):
    import asyncio
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]

    async def many():
        return await asyncio.gather(*[returns_routes.open_refund_case(_g, "goodwill", total // 2, "race", f"race:{o['id']}:{i}")
                                      for i in range(6)], return_exceptions=True)
    _g = _get(c, o["id"])
    res = _run(c, many)
    created = [r[0] for r in res if isinstance(r, tuple) and r[0]]
    promised, cap = _promised(c, o["id"])
    assert promised <= cap and sum(x["amount_paise"] for x in created) <= cap
    assert sum(x["amount_paise"] for x in _cases(c, o["id"])) == promised       # every reservation has its case, nothing more
    assert len(created) == 2                                                    # two halves fit; the rest got nothing


def test_e1_concurrent_admin_refund_actions_over_http(c):
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]
    with ThreadPoolExecutor(5) as ex:
        rs = list(ex.map(lambda i: c.post(f"/api/admin/orders/{o['id']}/refund", headers=_hdr("fin"),
                                          json={"reference": f"UTR-E1-{i}", "reason": "x", "amount": total / 100 * 0.4}), range(5)))
    assert all(r.status_code in (200, 409) for r in rs), [r.text for r in rs]
    promised, cap = _promised(c, o["id"])
    assert promised <= cap and sum(x["amount_paise"] for x in _cases(c, o["id"])) <= cap


def test_e1_cancellation_and_vendor_rejection_racing_never_over_promise(c):
    for _ in range(3):
        o = _paid(c, two=True)
        with ThreadPoolExecutor(2) as ex:
            ex.submit(lambda: _status(c, o, "cancelled")); ex.submit(lambda: _vendor(c, o, "vb", "rejected"))
        _sweep(c)
        promised, cap = _promised(c, o["id"])
        assert promised <= cap
        assert sum(x["amount_paise"] for x in _cases(c, o["id"]) if x["status"] in ("awaiting_review", "initiated", "failed")) <= cap


def test_e1_same_key_is_idempotent_and_booking_turns_the_hold_into_refunded_money(c):
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]
    case, created = _open(c, o, 50000, f"partial:{o['id']}")
    again, created2 = _open(c, o, 50000, f"partial:{o['id']}")
    assert created and not created2 and again["id"] == case["id"] and len(_holds(c, o["id"])) == 1
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, case["id"], ref="UTR-E1-P1").status_code == 200
    g = _get(c, o["id"])
    assert g["refunded_paise"] == 50000 and _holds(c, o["id"]) == []             # moved, not double-counted
    rest, _ = _open(c, o, total, f"rest:{o['id']}")                            # partial refunds: only what is left
    assert rest["amount_paise"] == total - 50000
    assert _open(c, o, 1, f"more:{o['id']}")[0] is None                         # nothing left to promise


def test_e1_closing_or_lowering_a_case_releases_its_reservation(c):
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]
    a, _ = _open(c, o, total, f"low:{o['id']}")
    # owner-approved P03DC-OD-01: lowering is requested (reservation unchanged) and applies only when another finance admin approves
    assert _case_action(c, a["id"], "fin", "initiate", method="bank_transfer", amount=(total - 30000) / 100).status_code == 400   # no reason
    req = _case_action(c, a["id"], "fin", "initiate", method="bank_transfer", amount=(total - 30000) / 100,
                       note="Part of the order was kept by the customer")
    assert req.status_code == 200 and req.json()["status"] == "pending_approval"
    assert _holds(c, o["id"])[0]["amount_paise"] == total                      # not lowered yet → full reservation kept
    assert c.post(f"/api/admin/finance/approvals/{req.json()['approval']['id']}/approve", headers=_hdr("sup"), json={"note": ""}).status_code == 200
    assert _holds(c, o["id"])[0]["amount_paise"] == total - 30000              # lowered case → smaller reservation
    assert _case_action(c, a["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _writeoff(c, a["id"]).status_code == 200                              # P0-02: requested, then approved by another
    assert _holds(c, o["id"]) == []                                              # closed without refund → released
    b, _ = _open(c, o, total, f"again:{o['id']}")
    assert b["amount_paise"] == total


def test_e1_crash_after_the_reservation_before_the_case_is_recovered_by_the_sweep(c, monkeypatch):
    o = _paid(c)
    _fault_at(monkeypatch, returns_routes, "open_case_after_hold")
    assert _status(c, o, "cancelled").status_code == 500                        # dies after reserving, before the case
    g = _get(c, o["id"])
    assert g["refund_due_cancel"] is True and len(_holds(c, o["id"])) == 1 and _cases(c, o["id"]) == []
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **ctx: None)
    _sweep(c); _sweep(c)
    cs = [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]
    assert len(cs) == 1 and len(_holds(c, o["id"])) == 1 and _holds(c, o["id"])[0]["amount_paise"] == cs[0]["amount_paise"]
    assert not _get(c, o["id"]).get("refund_due_cancel")


def test_e1_orphan_reservation_is_dropped_after_its_grace_period(c):
    o = _paid(c)
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$push": {"refund_holds": {"key": "ghost:1", "amount_paise": 1000, "kind": "x", "at": OLD}},
                                                          "$inc": {"refund_hold_version": 1}}))
    assert _run(c, lambda: reconciliation.refunds())["checks"]["refund_holds_out_of_sync"] >= 1
    _sweep(c)
    assert _holds(c, o["id"]) == [] and _run(c, lambda: reconciliation.refunds())["checks"]["refund_holds_out_of_sync"] == 0


def test_e1_crash_before_the_hold_release_is_conservative_and_repaired(c, monkeypatch):
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]
    a, _ = _open(c, o, total, f"crash:{o['id']}")
    # P0-02: the close without refund now runs inside the approved write-off; the same crash point (case closed, reservation not
    # yet released) is injected there. The approval reports the interruption and stays finishable (never re-applied twice).
    _fault_at(monkeypatch, returns_routes, "writeoff_after_resolve")
    assert _writeoff(c, a["id"]).status_code == 503
    assert next(x for x in _cases(c, o["id"]) if x["id"] == a["id"])["status"] == "resolved"
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **ctx: None)
    assert len(_holds(c, o["id"])) == 1                                         # still reserved: never too little
    import asyncio

    async def two():
        return await asyncio.gather(returns_routes.ensure_cases_for_flagged_orders(), returns_routes.ensure_cases_for_flagged_orders())
    _run(c, two)
    keys = [h["key"] for h in _holds(c, o["id"])]
    assert f"crash:{o['id']}" not in keys
    promised, cap = _promised(c, o["id"])
    assert promised <= cap


def test_e1_legacy_open_cases_without_a_reservation_still_count(c):
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]
    _run(c, lambda: db.refund_cases.insert_one({"id": new_id(), "number": "RFD-LEG", "source_key": f"legacy:{o['id']}", "order_id": o["id"],
                                                "user_id": o["user_id"], "kind": "goodwill", "amount_paise": total - 10000, "currency": "INR",
                                                "status": "awaiting_review", "events": [], "created_at": now_iso()}))
    b, _ = _open(c, o, total, f"new:{o['id']}")
    assert b["amount_paise"] == 10000


# ======================================================================== E2 cancelled order with an open hold (option C)
def _held_cancelled(c, two=False, reported=None):
    o = _order(c, two=two)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=reported if reported is not None else total - 3000)
    assert _status(c, o, "cancelled").status_code == 200
    return o, total


def _close(c, o, rupees, who="fin", etype="courier_confirmation"):
    return c.post(f"/api/admin/finance/cod-discrepancies/{o['id']}/close-cancelled", headers=_hdr(who),
                  json={"cash_received": rupees, "evidence_type": etype, "evidence_reference": _ref(), "reason": "Checked with the courier"})


def test_e2_no_cash_received_closes_the_hold_with_a_zero_outcome(c):
    o, total = _held_cancelled(c)
    r = _close(c, o, 0, etype="manual_exception")
    assert r.status_code == 200 and r.json()["outcome"] == "not_collected", r.text
    g = _get(c, o["id"])
    assert g["status"] == "cancelled" and g["payment_status"] == "cod_pending" and g["cod_discrepancy"]["status"] == "closed_not_collected"
    assert g["cod_discrepancy"]["evidence"] and g["cod_discrepancy"]["outcome"]["cash_received_paise"] == 0   # hold + evidence kept
    assert _cases(c, o["id"]) == [] and _net_sale(c, o["id"]) == 0 and "cod_collection" not in g
    assert not _issues(_cod(c), o["id"]) and not _issues(_liab(c), o["id"])
    assert _audits(c, o["id"], "cod_hold_closed_on_cancelled_order") == 1


def test_e2_cash_received_is_recorded_and_owed_back_without_any_sale(c):
    o, total = _held_cancelled(c, two=True)
    r = _close(c, o, (total - 3000) / 100)
    assert r.status_code == 200 and r.json()["outcome"] == "cash_received", r.text
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["status"] == "cancelled" and g["cod_collected_paise"] == total - 3000
    assert g["cod_discrepancy"]["status"] == "closed_cash_received" and not g.get("refund_due_cancel")
    cs = [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]
    assert len(cs) == 1 and cs[0]["amount_paise"] == total - 3000                # all of it owed back, never more
    assert _net_sale(c, o["id"]) == 0 and _run(c, lambda: db.commission_plans.count_documents({"_id": o["id"]})) == 0
    assert not _issues(_cod(c), o["id"]) and not _issues(_liab(c), o["id"])
    assert _case_action(c, cs[0]["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, cs[0]["id"], ref="UTR-E2-1").status_code == 200
    assert _get(c, o["id"])["refunded_paise"] == total - 3000


def test_e2_evidence_roles_and_state_rules(c):
    o, total = _held_cancelled(c)
    assert _close(c, o, 10, etype="manual_exception").status_code == 422        # cash needs courier / provider evidence
    assert _close(c, o, 10, who="adm").status_code == 403                       # finance only (unchanged roles)
    rep = _run(c, lambda: db.orders.find_one({"id": o["id"]}))["cod_discrepancy"]["reported_by"]
    reporter = next(k for k, u in S.items() if isinstance(u, dict) and u.get("id") == rep)
    assert _close(c, o, 10, who=reporter).status_code in (403,)                 # maker ≠ checker (reporter is an admin: 403 anyway)
    active = _order(c)
    _collect(c, active, paise=_get(c, active["id"])["total_paise"] - 100)
    assert _close(c, active, 0, etype="manual_exception").status_code == 409    # not cancelled: ordinary review
    assert _close(c, o, 0, etype="manual_exception").status_code == 200
    assert _close(c, o, 0, etype="manual_exception").status_code == 404        # repeated: nothing open
    assert _resolve(c, o, total - 3000, resolution="accept_short").status_code in (404, 409)   # never an ordinary resolution


def test_e2_concurrent_closes_record_one_outcome(c):
    o, total = _held_cancelled(c)
    with ThreadPoolExecutor(3) as ex:
        rs = list(ex.map(lambda w: _close(c, o, (total - 3000) / 100, who=w), ["fin", "fin2", "sup"]))
    assert sum(1 for r in rs if r.status_code == 200) == 1, [r.text for r in rs]
    assert len([x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]) == 1


def test_e2_crash_after_recording_the_cash_is_finished_by_the_sweep(c, monkeypatch):
    o, total = _held_cancelled(c)

    def f(p, **ctx):
        if p == "cod_close_cancelled_after_claim":
            raise Crash(p)
    monkeypatch.setattr(finance_routes, "_cod_fault", f)
    assert _close(c, o, (total - 3000) / 100).status_code == 500
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid" and g["refund_due_cancel"] is True and _cases(c, o["id"]) == []   # obligation durable
    monkeypatch.setattr(finance_routes, "_cod_fault", lambda p, **ctx: None)
    _sweep(c); _sweep(c)
    assert len([x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]) == 1


# ======================================================================== E3 excess cash (option A)
def test_e3_cash_above_the_amount_due_after_a_rejection_is_owed_back_and_never_a_sale(c):
    o = _order(c, two=True)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, etype="manual_exception")                                    # courier took the full total; held
    assert _vendor(c, o, "vb", "rejected").status_code == 200                    # B never supplied
    due = expected_cod_paise(_get(c, o["id"]))
    assert _resolve(c, o, total).status_code == 422                             # confirm_full at the stale amount: refused
    r = _resolve(c, o, total, resolution="confirm_excess")
    assert r.status_code == 200 and r.json()["excess_paise"] == total - due, r.text
    g = _get(c, o["id"])
    assert g["cod_collected_paise"] == total and g["cod_expected_paise"] == due and g["cod_excess_paise"] == total - due
    assert not g.get("cod_excess_due") and not g.get("completion_due")
    ex = [x for x in _cases(c, o["id"]) if x["source_key"] == f"codexcess:{o['id']}"]
    assert len(ex) == 1 and ex[0]["amount_paise"] == total - due and ex[0]["kind"] == "cod_excess"
    a_sale = _net_sale(c, o["id"], S["vA"]["id"])
    from ledger import vendor_lines_paise
    assert a_sale == vendor_lines_paise(g, S["vA"]["id"])                       # eligible sales = goods supplied, not scaled up
    assert _net_sale(c, o["id"], S["vB"]["id"]) == 0                             # rejected goods: no sale
    plan = _run(c, lambda: db.commission_plans.find_one({"_id": o["id"]}, {"_id": 0}))
    assert plan and plan["base_paise"] == g["subtotal_paise"] - unsupplied_goods_paise(g)[1]   # commission on goods supplied only
    assert not _issues(_cod(c), o["id"]) and not _issues(_liab(c), o["id"])
    # the excess refund: two-person rule, no commission clawback, no vendor entry
    comm_before = _run(c, lambda: db.commissions.find({"order_id": o["id"]}, {"_id": 0}).to_list(None))
    ledger_before = _ledger(c, o["id"])
    assert _case_action(c, ex[0]["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, ex[0]["id"], ref="UTR-E3-X").status_code == 200
    g = _get(c, o["id"])
    assert g["refunded_paise"] == total - due and g["payment_status"] == "partially_refunded"
    assert _run(c, lambda: db.commissions.find({"order_id": o["id"]}, {"_id": 0}).to_list(None)) == comm_before
    assert _ledger(c, o["id"]) == ledger_before


def test_e3_cash_above_the_order_total_is_refundable_and_detected_until_owed(c):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    assert _collect(c, o, paise=total + 5000).json()["discrepancy"] is True
    assert "cod_hold_reports_excess_cash" in _issues(_cod(c), o["id"])
    assert _resolve(c, o, total + 5000, resolution="confirm_full").status_code == 422
    assert _resolve(c, o, total - 1, resolution="confirm_excess").status_code == 422      # not above the amount due
    assert _resolve(c, o, total + 5000, resolution="confirm_excess").status_code == 200
    g = _get(c, o["id"])
    assert g["cod_excess_paise"] == 5000 and [x["amount_paise"] for x in _cases(c, o["id"]) if x["kind"] == "cod_excess"] == [5000]
    assert not _issues(_cod(c), o["id"])
    assert _resolve(c, o, total + 5000, who="fin2", resolution="confirm_excess").status_code in (404, 409)   # once


def test_e3_crash_before_the_excess_case_is_recovered_once(c, monkeypatch):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total + 2000)

    def f(p, **ctx):
        if p == "cod_resolve_before_excess_case":
            raise Crash(p)
    monkeypatch.setattr(finance_routes, "_cod_fault", f)
    assert _resolve(c, o, total + 2000, resolution="confirm_excess").status_code == 500
    monkeypatch.setattr(finance_routes, "_cod_fault", lambda p, **ctx: None)
    g = _get(c, o["id"])
    assert g["cod_excess_due"] is True and g["cod_excess_paise"] == 2000 and not [x for x in _cases(c, o["id"]) if x["kind"] == "cod_excess"]
    _sweep(c); _sweep(c)
    assert [x["amount_paise"] for x in _cases(c, o["id"]) if x["kind"] == "cod_excess"] == [2000]
    assert not _get(c, o["id"]).get("cod_excess_due")


def test_e3_recon_detects_an_excess_with_no_refund_case(c):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total + 700)
    assert _resolve(c, o, total + 700, resolution="confirm_excess").status_code == 200
    _run(c, lambda: db.refund_cases.delete_many({"source_key": f"codexcess:{o['id']}"}))
    before = _fingerprint(c)
    d = _cod(c)
    assert _fingerprint(c) == before
    hit = [i for i in d["issues"] if i["order_id"] == o["id"] and i["reason"] == "cod_excess_without_refund_case"]
    assert hit and hit[0]["amount_paise"] == 700 and hit[0]["severity"] == "high"


# ======================================================================== E5 audit fixes (each reproduces a found defect)
def _ledger_repair(c):
    import ledger as L
    _run(c, lambda: L.reconcile_ledger())
    _run(c, lambda: L.reconcile_ledger())


def _deliver_group(c, o, uk):
    for st in ("accepted", "packed"):
        assert _vendor(c, o, uk, st, "").status_code == 200
    assert c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr(uk),
                  json={"status": "dispatched", "note": "", "carrier": "DTDC", "tracking_number": "TRK" + o["id"][:6]}).status_code == 200
    assert _vendor(c, o, uk, "delivered", "Handed over, OTP 1234").status_code == 200


def test_a1_ledger_repair_never_posts_vendor_shares_for_an_excess_refund(c):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total + 20000)
    assert _resolve(c, o, total + 20000, resolution="confirm_excess").status_code == 200
    ex = next(x for x in _cases(c, o["id"]) if x["kind"] == "cod_excess")
    assert _case_action(c, ex["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, ex["id"], ref="UTR-A1").status_code == 200
    before = _ledger(c, o["id"])
    _ledger_repair(c)
    _run(c, lambda: c.get("/api/cron/expire-pending-orders", headers={"Authorization": "Bearer cron-test-secret"}))
    assert _ledger(c, o["id"]) == before                                       # old code: a 20 % REFUND share per vendor
    assert _run(c, lambda: reconciliation.vendor_ledger())["status"] == "ok"
    assert not _issues(_liab(c), o["id"]) and not _issues(_cod(c), o["id"])    # an excess refund is not "above money in"


def test_a2_cash_recorded_on_a_cancelled_order_never_becomes_a_sale_or_commission(c):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _deliver_group(c, o, "va")                                                 # goods were delivered, then the order is cancelled
    _collect(c, o, paise=total - 40000)
    assert _status(c, o, "cancelled").status_code == 200
    assert _close(c, o, (total - 40000) / 100).status_code == 200
    _ledger_repair(c)
    assert _ledger(c, o["id"]) == []                                           # no SALE, no COMMISSION entry (old code: both)
    cs = next(x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}")
    assert cs["amount_paise"] == total - 40000
    assert _case_action(c, cs["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, cs["id"], ref="UTR-A2").status_code == 200
    _ledger_repair(c)
    assert _ledger(c, o["id"]) == []


def test_a3_cash_above_the_total_on_a_cancelled_order_is_all_owed_back(c):
    o, total = _held_cancelled(c)
    assert _close(c, o, (total + 20000) / 100).status_code == 200
    g = _get(c, o["id"])
    assert g["cod_collected_paise"] == total + 20000 and g["cod_excess_paise"] == 20000
    cs = [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]
    assert len(cs) == 1 and cs[0]["amount_paise"] == total + 20000             # old code: capped at the total (200 unowed)
    assert not _issues(_cod(c), o["id"]) and not _issues(_liab(c), o["id"])


def test_a4_the_admin_refund_action_never_consumes_the_excess_case(c):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total + 20000)
    assert _resolve(c, o, total + 20000, resolution="confirm_excess").status_code == 200
    r = c.post(f"/api/admin/orders/{o['id']}/refund", headers=_hdr("fin"), json={"reference": "UTR-A4", "reason": "damaged item", "amount": 150})
    assert r.status_code == 200, r.text
    ex = next(x for x in _cases(c, o["id"]) if x["kind"] == "cod_excess")
    assert ex["status"] == "awaiting_review" and ex["amount_paise"] == 20000    # untouched (old code: lowered to 150 and taken)
    assert [x["amount_paise"] for x in _cases(c, o["id"]) if x["kind"] == "admin_refund"] == [15000]


def test_a5_a_booked_but_unconfirmed_case_is_not_counted_twice(c):
    o = _paid(c)
    total = _get(c, o["id"])["total_paise"]
    a, _ = _open(c, o, 50000, f"inflight:{o['id']}")
    assert _case_action(c, a["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    ref = "UTR-A5"
    _run(c, lambda: db.refund_cases.update_one({"id": a["id"]}, {"$set": {"confirming_reference": ref}}))
    res = _run(c, lambda: shop_routes.reverse_order_financials(o["id"], S["fin2"], None, refund_amount=500.0, reference=ref,
                                                                 reason="x", case_id=a["id"], exact=True))
    assert res.get("refund_event") and _get(c, o["id"])["refunded_paise"] == 50000
    assert _run(c, lambda: db.refund_cases.find_one({"id": a["id"]}))["status"] == "initiated"   # crash before the case confirm
    b, _ = _open(c, o, total, f"after:{o['id']}")
    assert b["amount_paise"] == total - 50000                                  # old code: total - 100000 (counted twice)


# ======================================================================== pre-P03-F consolidation audit fixes
def test_f1_commission_is_credited_on_an_excess_cash_order(c):
    """Audit F1 (Medium, introduced in a3c6ded): the commission proof read a trimmed order without `cod_excess_paise`, so an
    excess-cash COD order froze its plan but never credited a commission. Commission is on the goods supplied (amount due)."""
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total + 3000)
    assert _resolve(c, o, total + 3000, resolution="confirm_excess").status_code == 200
    plan = _run(c, lambda: db.commission_plans.find_one({"_id": o["id"]}, {"_id": 0}))
    comms = _run(c, lambda: db.commissions.find({"order_id": o["id"]}, {"_id": 0}).to_list(None))
    assert plan and plan.get("completed_at") and comms, (plan, comms)
    assert plan["base_paise"] == _get(c, o["id"])["subtotal_paise"]          # goods only - the excess earns nothing
    audit = _run(c, lambda: order_completion.completion_audit())
    assert o["order_number"] not in str(audit.get("paid_without_plan", []))


def test_f3_no_collection_audit_is_invented_for_a_cancelled_order_outcome(c):
    o, total = _held_cancelled(c)
    assert _close(c, o, (total - 3000) / 100).status_code == 200
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"cod_collection.recorded_at": OLD}}))   # past the audit lease
    for _ in range(2):
        r = c.post(f"/api/orders/{o['id']}/cod-collected", headers=_hdr("adm"), json=_body(total - 3000))
        assert r.status_code in (200, 400, 409)
    assert _audits(c, o["id"], "cod_collected") == 0                           # old code: a "recovered" cod_collected record


def test_f4_a_dry_run_never_skips_records_before_a_live_checkpoint(c):
    o = _paid(c)
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "cancelled", "refund_due_cancel": True}}))
    _run(c, lambda: db.job_checkpoints.update_one({"_id": "refund_obligations_cancel"}, {"$set": {"last_key": "ffffffff"}}, upsert=True))
    before = _fingerprint(c)
    d = _run(c, lambda: reconciliation.refunds())
    assert _fingerprint(c) == before
    assert d["checks"]["obligations_without_case"] >= 1                         # old code: resumed after "ffffffff" and saw nothing
    _run(c, lambda: db.job_checkpoints.delete_one({"_id": "refund_obligations_cancel"}))
    _sweep(c)


def test_f7_a_legacy_fully_refunded_cancelled_collection_is_not_flagged(c):
    o = _paid(c)
    g = _get(c, o["id"])
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "cancelled", "payment_status": "refunded",
                                                                    "refunded_paise": g["cod_collected_paise"]}}))
    assert "cancelled_cod_collection_without_obligation" not in _issues(_cod(c), o["id"])
