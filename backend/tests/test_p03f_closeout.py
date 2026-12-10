"""Programme 03-F: close-out - owner-approved P03E-R06 (no refund money reserved before COD cash is collected), P03E-R07,
P03F-R05 visibility, P03F-R07, P03-A07, P03-A09. (Harness from Programme 03-E:) Programme 03-E: refund liability reservations (E1), owner-approved COD policies P03C-OD-01 option C (E2: actual-cash outcome
of a hold on a cancelled order) and P03C-OD-02 option A (E3: excess cash owed back), and their reconciliation.

(Harness copied from Programme 03-D:) COD refund-state integrity (P03C-R04), the open-hold / cancellation interaction (P03C-OD-01, current behaviour
only - no policy is assumed), excess COD cash (P03C-OD-02, detection and refusal only), and the reconciliation checks for them.

Everything is checked against the PERSISTED database. Races are injected for real (production code executed between a request's
read and its write); crashes are raised at real points and recovered by the production paths. In-process, THROWAWAY database on
the isolated test MongoDB only; no courier, gateway, refund provider or notification provider is called.
Run in its own process: `pytest tests/test_p03f_closeout.py -n 0`.
"""
import os

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03f_test"), "JWT_SECRET": "p03f-" + "k" * 40,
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
import financial_approvals  # noqa: E402
import reconciliation  # noqa: E402
from cod_rules import expected_cod_paise  # noqa: E402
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
            for key, role, did in (("cust", "customer", "CU3F0001"), ("hg", "distributor", "HG3F0001"), ("adm", "admin", "P3FADM"),
                                   ("adm2", "admin", "P3FADM2"), ("sup", "super_admin", "P3FSUP"), ("fin", "accounts_admin", "P3FFIN"),
                                   ("fin2", "accounts_admin", "P3FFIN2"), ("va", "vendor", "P3FVA"), ("vb", "vendor", "P3FVB")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000680{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                await db.users.insert_one(dict(u))
                S[key] = u
            for vk, uk, code in (("vA", "va", "P3FA"), ("vB", "vb", "P3FB")):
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
    pid = "p3f-" + new_id()[:8]
    _run(c, lambda: db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Item " + vk, "images": [], "mrp": price + 300,
                                            "selling_price": price, "gst_percent": 5, "stock": 50, "category": "Sarees", "options": [],
                                            "vendor_id": S[vk]["id"], "vendor_name": "Vendor " + vk, "is_active": True,
                                            "approval_status": "approved", "created_at": now_iso()}))
    return pid


def _order(c, two=True, method="cod"):
    items = [{"product_id": _product(c, "vA", 1200.0), "quantity": 1}]
    if two:
        items.append({"product_id": _product(c, "vB", 800.0), "quantity": 1})
    r = c.post("/api/orders", json={"items": items, "address": ADDR, "payment_method": method, "attribution_token": issue_token(ref="HG3F0001")}, headers=_hdr("cust"))
    assert r.status_code == 200, r.text
    return r.json()


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _ref():
    _REF["n"] += 1
    return f"AWB-P3F-{_REF['n']:05d}"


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


def _fault_at(monkeypatch, module, point):
    def f(p, **ctx):
        if p == point:
            raise Crash(p)
    monkeypatch.setattr(module, "_fault", f, raising=False)



def _holds(c, oid):
    return (_get(c, oid) or {}).get("refund_holds") or []


def _sweep(c):
    _run(c, lambda: returns_routes.ensure_cases_for_flagged_orders())
    _run(c, lambda: returns_routes.reconcile_returns())


def _deliver(c, o, uk):
    for st in ("accepted", "packed"):
        assert _vendor(c, o, uk, st, "").status_code == 200
    assert c.post(f"/api/vendor/orders/{o['id']}/fulfilment", headers=_hdr(uk),
                  json={"status": "dispatched", "note": "", "carrier": "DTDC", "tracking_number": "TRK" + o["id"][:6] + uk}).status_code == 200
    assert _vendor(c, o, uk, "delivered", "Handed over, OTP 1234").status_code == 200


def _return(c, o, pid, uk):
    r = c.post(f"/api/orders/{o['id']}/returns", headers=_hdr("cust"),
               json={"kind": "return", "items": [{"product_id": pid, "quantity": 1}], "reason": "Damaged on arrival", "photos": []})
    assert r.status_code == 200, r.text
    rid = r.json()["cases"][0]["id"]
    assert c.post(f"/api/vendor/returns/{rid}/action", headers=_hdr(uk), json={"action": "approve", "note": "Send it back"}).status_code == 200
    assert c.post(f"/api/returns/{rid}/ship", headers=_hdr("cust"), json={"carrier": "DTDC", "tracking_number": "RET" + rid[:5]}).status_code == 200
    assert c.post(f"/api/vendor/returns/{rid}/action", headers=_hdr(uk), json={"action": "receive", "note": "Received"}).status_code == 200
    assert c.post(f"/api/vendor/returns/{rid}/inspection", headers=_hdr(uk),
                  json={"lines": [{"index": 0, "outcome": "resellable"}], "note": "Unopened box"}).status_code == 200
    return next(x for x in _cases(c, o["id"]) if x["source_key"] == f"return:{rid}")


def _awaiting_return(c, two=False):
    """A COD order delivered (cash NOT yet confirmed) and returned: its refund case exists before the cash."""
    o = _order(c, two=two)
    g = _get(c, o["id"])
    _deliver(c, o, "va")
    case = _return(c, o, next(li["product_id"] for li in g["items"] if li["vendor_id"] == S["vA"]["id"]), "va")
    return o, case


# ======================================================================== P03E-R06 (owner-approved: wait for actual COD cash)
def test_r06_a_case_opened_before_cod_cash_is_tracked_but_reserves_nothing(c):
    o, case = _awaiting_return(c)
    assert case["awaiting_cash"] is True and case["amount_paise"] > 0                     # tracked at what is requested
    hs = _holds(c, o["id"])
    assert len(hs) == 1 and hs[0]["amount_paise"] == 0 and hs[0]["awaiting_cash"] is True  # ₹0 reserved
    assert hs[0]["requested_paise"] == case["amount_paise"]
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 409   # cannot be started (03-D)
    assert _ledger(c, o["id"]) == [] and _run(c, lambda: db.commission_plans.count_documents({"_id": o["id"]})) == 0
    li = _liab(c)
    assert "liability_without_money_in" not in _issues(li, o["id"]) and li["checks"]["liabilities_awaiting_cash"] >= 1


def test_r06_cash_never_collected_leaves_nothing_reserved(c):
    o, case = _awaiting_return(c)
    _sweep(c); _sweep(c)
    assert [h["amount_paise"] for h in _holds(c, o["id"])] == [0]
    assert _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}))["awaiting_cash"] is True


def test_r06_full_cash_reserves_the_request_and_the_refund_completes_within_it(c):
    o, case = _awaiting_return(c)
    assert _collect(c, o).status_code == 200                                              # cash confirmed: completion activates
    g = _get(c, o["id"])
    h = _holds(c, o["id"])[0]
    cs = _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))
    assert h["awaiting_cash"] is False and h["amount_paise"] == cs["amount_paise"] == case["amount_paise"] <= g["cod_collected_paise"]
    assert "awaiting_cash" not in cs
    assert _case_action(c, case["id"], "fin", "initiate", method="bank_transfer").status_code == 200
    assert _confirm(c, case["id"], ref="UTR-R06-FULL").status_code == 200
    g = _get(c, o["id"])
    assert g["refunded_paise"] == case["amount_paise"] and _holds(c, o["id"]) == []


def test_r06_partial_cash_reserves_only_what_was_actually_collected(c):
    o, case = _awaiting_return(c)
    total = _get(c, o["id"])["total_paise"]
    collected = case["amount_paise"] // 2                                                   # less than the request
    assert _collect(c, o, paise=collected).json()["discrepancy"] is True
    assert _resolve(c, o, collected, resolution="accept_short").status_code == 200
    assert collected < total
    h = _holds(c, o["id"])[0]
    cs = _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))
    assert h["amount_paise"] == cs["amount_paise"] == collected and "awaiting_cash" not in cs
    assert any("reserved of" in e.get("note", "") for e in cs["events"])                  # the lowering is on record
    assert not _issues(_liab(c), o["id"])


def test_r06_two_waiting_cases_never_reserve_more_than_the_cash_even_concurrently(c):
    import asyncio
    o = _order(c, two=True)
    g = _get(c, o["id"])
    _deliver(c, o, "va"); _deliver(c, o, "vb")
    ca = _return(c, o, next(li["product_id"] for li in g["items"] if li["vendor_id"] == S["vA"]["id"]), "va")
    cb = _return(c, o, next(li["product_id"] for li in g["items"] if li["vendor_id"] == S["vB"]["id"]), "vb")
    assert all(h["amount_paise"] == 0 for h in _holds(c, o["id"]))
    collected = max(ca["amount_paise"], cb["amount_paise"]) + 1000                          # below the two requests together
    _collect(c, o, paise=collected)
    assert _resolve(c, o, collected, resolution="accept_short").status_code == 200

    async def racing_syncs():
        return await asyncio.gather(*[returns_routes.sync_refund_holds(o["id"]) for _ in range(4)])
    _run(c, racing_syncs)
    _collect(c, o, paise=collected)                                                         # a duplicate confirmation: nothing more
    hs = _holds(c, o["id"])
    assert sum(h["amount_paise"] for h in hs) <= collected and all(not h.get("awaiting_cash") for h in hs)
    open_total = sum(x["amount_paise"] for x in _cases(c, o["id"]) if x["status"] in ("awaiting_review", "initiated", "failed"))
    assert open_total <= collected and not _issues(_liab(c), o["id"])


def test_r06_crash_between_activation_and_the_case_update_is_repaired(c, monkeypatch):
    o, case = _awaiting_return(c)

    def boom(p, **k):
        if p == "activate_after_hold":
            raise Crash(p)
    monkeypatch.setattr(returns_routes, "_fault", boom)
    _collect(c, o)                                                                          # completion crashes after activating
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: None)
    h = _holds(c, o["id"])[0]
    assert h["awaiting_cash"] is False and h["amount_paise"] > 0
    assert _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}))["awaiting_cash"] is True      # case not yet updated
    _sweep(c); _run(c, lambda: order_completion.repair_incomplete_completions())
    cs = _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))
    assert "awaiting_cash" not in cs and cs["amount_paise"] == _holds(c, o["id"])[0]["amount_paise"]


def test_r06_expected_cod_cash_never_reaches_any_ledger(c):
    o, case = _awaiting_return(c)
    assert _ledger(c, o["id"]) == []
    assert _run(c, lambda: db.commissions.count_documents({"order_id": o["id"]})) == 0
    assert int(_get(c, o["id"]).get("refunded_paise") or 0) == 0 and _get(c, o["id"])["payment_status"] == "cod_pending"


# ======================================================================== P03E-R07
def test_r07_a_reservation_dropped_before_the_case_existed_is_re_made(c, monkeypatch):
    o = _order(c, two=False)
    assert _collect(c, o).status_code == 200
    g = _get(c, o["id"])

    async def drop_my_hold(oid, key):
        await db.orders.update_one({"id": oid}, {"$pull": {"refund_holds": {"key": key}}, "$inc": {"refund_hold_version": 1}})
    state = {}

    def fault(p, **k):
        if p == "open_case_after_hold":
            state["key"] = k["key"]
    monkeypatch.setattr(returns_routes, "_fault", fault)
    orig_insert = type(db.refund_cases).insert_one

    async def insert_after_drop(self, doc, *a, **kw):
        if self.name == "refund_cases" and state.get("key") == doc.get("source_key") and not state.get("dropped"):
            state["dropped"] = True
            await drop_my_hold(o["id"], doc["source_key"])                                   # the "orphan" sweep took it meanwhile
        return await orig_insert(self, doc, *a, **kw)
    monkeypatch.setattr(type(db.refund_cases), "insert_one", insert_after_drop)
    case, created = _run(c, lambda: returns_routes.open_refund_case(g, "goodwill", 50000, "slow opener", f"slow:{o['id']}"))
    monkeypatch.setattr(type(db.refund_cases), "insert_one", orig_insert)
    assert state.get("dropped") and created
    hs = [h for h in _holds(c, o["id"]) if h["key"] == f"slow:{o['id']}"]
    assert len(hs) == 1 and hs[0]["amount_paise"] == case["amount_paise"] == 50000          # re-reserved after the insert


# ======================================================================== P03F-R05 / owner-approved P03B-OD-02
def _writeoff(c, case_id, maker="fin", checker="sup", note="Customer withdrew this refund request"):
    r = _case_action(c, case_id, maker, "resolve", note=note)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text            # P0-02: two people
    return c.post(f"/api/admin/finance/approvals/{r.json()['approval']['id']}/approve", headers=_hdr(checker), json={"note": ""})


def test_f_r05_a_covered_cancellation_is_owed_again_when_its_covering_case_closes_without_refund(c):
    # Programme 03-F made this visible only; owner decision P03B-OD-02 (approved) now re-opens it automatically
    o = _order(c, two=False)
    assert _collect(c, o).status_code == 200
    g = _get(c, o["id"])
    cover, _ = _run(c, lambda: returns_routes.open_refund_case(g, "admin_refund", g["cod_collected_paise"], "covers all", f"cover:{o['id']}"))
    assert _status(c, o, "cancelled").status_code == 200
    assert not [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]  # covered: no cancellation case
    assert _writeoff(c, cover["id"]).status_code == 200
    again = [x for x in _cases(c, o["id"]) if x["source_key"] == f"reopen:cancel:{o['id']}:{cover['id']}"]
    assert len(again) == 1 and again[0]["kind"] == "cancellation" and again[0]["amount_paise"] == g["cod_collected_paise"]
    assert "cancelled_order_with_captured_money_and_no_obligation" not in _issues(_liab(c), o["id"])


def test_f_r05_a_legacy_covered_cancellation_without_a_coverage_record_is_still_reported(c):
    # orders covered before P03B-OD-02 have no coverage record, so nothing can re-open them automatically: reconciliation keeps
    # reporting them to finance (the Programme 03-F check is unchanged)
    o = _order(c, two=False)
    assert _collect(c, o).status_code == 200
    g = _get(c, o["id"])
    cover, _ = _run(c, lambda: returns_routes.open_refund_case(g, "admin_refund", g["cod_collected_paise"], "covers all", f"cover:{o['id']}"))
    assert _status(c, o, "cancelled").status_code == 200
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$unset": {"refund_coverage": ""}}))   # as written before P03B-OD-02
    assert _writeoff(c, cover["id"]).status_code == 200
    assert not [x for x in _cases(c, o["id"]) if x["source_key"].startswith("reopen:")]
    assert "cancelled_order_with_captured_money_and_no_obligation" in _issues(_liab(c), o["id"])  # visible to finance


# ======================================================================== P03F-R07
def test_f_r07_a_lost_audit_record_is_recovered_once_when_the_reviewer_retries(c, monkeypatch):
    o = _order(c, two=False)
    total = _get(c, o["id"])["total_paise"]
    _collect(c, o, paise=total - 2000)

    def boom(p, **k):
        if p == "cod_resolve_after_claim":
            raise Crash(p)
    monkeypatch.setattr(finance_routes, "_cod_fault", boom)
    assert _resolve(c, o, total - 2000, resolution="accept_short").status_code == 500
    monkeypatch.setattr(finance_routes, "_cod_fault", lambda p, **k: None)
    assert _audits(c, o["id"], "cod_discrepancy_resolved") == 0
    assert _resolve(c, o, total - 2000, who="fin2", resolution="accept_short").status_code in (404, 409)   # another reviewer: no
    assert _audits(c, o["id"], "cod_discrepancy_resolved") == 0
    assert _resolve(c, o, total - 2000, resolution="accept_short").status_code in (404, 409)              # the reviewer retries
    assert _audits(c, o["id"], "cod_discrepancy_resolved") == 1
    _resolve(c, o, total - 2000, resolution="accept_short")
    assert _audits(c, o["id"], "cod_discrepancy_resolved") == 1
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": o["id"], "action": "cod_discrepancy_resolved"}, {"_id": 0}))
    assert rec["new_value"]["recovered"] is True and rec["user_id"] == S["fin"]["id"]


# ======================================================================== P03-A07
def test_a07_a_transient_refusal_leaves_the_approval_retryable(c, monkeypatch):
    from fastapi import HTTPException
    aid = new_id()
    _run(c, lambda: db.financial_approvals.insert_one({"_id": aid, "kind": "wallet_credit", "payload": {}, "maker_id": S["fin"]["id"],
                                                       "status": "pending", "summary": "test", "created_at": now_iso()}))
    calls = {"n": 0}

    async def flaky(a, checker, request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise HTTPException(status_code=503, detail="Protections not ready.")
        return {"message": "ok"}
    monkeypatch.setattr(financial_approvals, "_execute", flaky)
    r = c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr("fin2"), json={"note": "ok"})
    assert r.status_code == 503 and "still pending" in r.json()["detail"]
    a = _run(c, lambda: db.financial_approvals.find_one({"_id": aid}))
    assert a["status"] == "pending" and a["last_error"]["code"] == 503 and a["attempts"] == 1
    assert c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr("fin2"), json={"note": "ok"}).status_code == 200
    assert _run(c, lambda: db.financial_approvals.find_one({"_id": aid}))["status"] == "approved"
    bid = new_id()
    _run(c, lambda: db.financial_approvals.insert_one({"_id": bid, "kind": "wallet_credit", "payload": {}, "maker_id": S["fin"]["id"],
                                                       "status": "pending", "summary": "test", "created_at": now_iso()}))

    async def refused(a, checker, request):
        raise HTTPException(status_code=404, detail="Distributor not found.")
    monkeypatch.setattr(financial_approvals, "_execute", refused)
    assert c.post(f"/api/admin/finance/approvals/{bid}/approve", headers=_hdr("fin2"), json={"note": "ok"}).status_code == 404
    assert _run(c, lambda: db.financial_approvals.find_one({"_id": bid}))["status"] == "failed"   # a real refusal stays final


# ======================================================================== P03-A09
def test_a09_manual_payment_never_lands_on_a_cancelled_order_and_is_post_checked(c, monkeypatch):
    older = _order(c, two=False, method="online")
    newer = _order(c, two=False, method="online")
    _run(c, lambda: db.orders.update_one({"id": newer["id"]}, {"$set": {"status": "cancelled", "cancel_reason": "expired"}}))
    did = S["cust"]["distributor_id"]
    r = c.post("/api/admin/payments/manual", headers=_hdr("fin"),
               json={"distributor_id": did, "reference": "UTR-A09-1", "amount": older["total"]})
    assert r.status_code == 200, r.text
    assert _get(c, older["id"])["payment_status"] == "paid" and _get(c, newer["id"])["payment_status"] == "pending"
    third = _order(c, two=False, method="online")

    async def not_applied(*a, **k):
        return None
    monkeypatch.setattr(shop_routes, "_process_paid_order", not_applied)
    r = c.post("/api/admin/payments/manual", headers=_hdr("fin"),
               json={"distributor_id": did, "reference": "UTR-A09-2", "amount": third["total"]})
    assert r.status_code == 409 and "did not complete this order" in r.json()["detail"]
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": third["id"], "action": "admin_manual_payment"}, {"_id": 0}))
    assert rec["new_value"]["applied"] is False


# ======================================================================== Programme 03-F independent audit - each reproduces a finding
def test_audit2_a_reservation_computed_before_the_cash_was_recorded_is_never_written_after_it(c, monkeypatch):
    """Finding 2 (Medium): the reservation read the order before the COD cash was recorded (short), the cash landed, and the write
    still matched (recording cash does not move the reservation version): the order total was reserved against less cash."""
    o = _order(c, two=False)
    stale = _get(c, o["id"])                                              # cash not yet recorded
    total = stale["total_paise"]
    part = total - 10000
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"payment_status": "paid", "cod_collected_paise": part,
                                                                     "paid_at": now_iso()}}))           # the short cash lands
    Coll = type(db.orders)
    real = Coll.find_one
    state = {"served": 0}

    async def first_read_is_stale(self, flt=None, *a, **k):
        if self.name == "orders" and isinstance(flt, dict) and flt.get("id") == o["id"] and not state["served"]:
            state["served"] += 1
            return dict(stale)
        return await real(self, flt, *a, **k)
    monkeypatch.setattr(Coll, "find_one", first_read_is_stale)
    got = _run(c, lambda: returns_routes.reserve_refund_hold(o["id"], f"a2:{o['id']}", total, "goodwill"))
    monkeypatch.setattr(Coll, "find_one", real)
    assert state["served"] == 1
    assert got <= part and sum(h["amount_paise"] for h in _holds(c, o["id"])) <= part, (got, part)


def test_audit3_a_wallet_credit_interrupted_after_its_ledger_row_is_finished_once_and_never_rejected(c, monkeypatch):
    """Finding 3 (Medium, pre-existing; exposed by the P03-A07 revert): a retry found the ledger row and reported 'already
    applied' without moving the wallet; and the request could be put back to pending and rejected with the ledger row kept."""
    import financial_ops
    from fastapi import HTTPException
    cust = S["cust"]
    rid = "a3-" + new_id()
    aid = new_id()
    _run(c, lambda: db.financial_approvals.insert_one({"_id": aid, "kind": "wallet_credit", "maker_id": S["fin"]["id"], "status": "pending",
                                                       "summary": "credit", "label": "credit", "created_at": now_iso(),
                                                       "payload": {"distributor_id": cust["distributor_id"], "amount": 125.0,
                                                                   "reason": "Goodwill credit", "request_id": rid}}))
    w0 = (_run(c, lambda: db.wallets.find_one({"user_id": cust["id"]})) or {}).get("available_balance_paise", 0)
    real_move = financial_ops.move_wallet_once

    async def guard_not_ready(*a, **k):
        raise HTTPException(status_code=503, detail="Protections not ready.")
    monkeypatch.setattr(financial_ops, "move_wallet_once", guard_not_ready)
    r = c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr("fin2"), json={"note": "ok"})
    monkeypatch.setattr(financial_ops, "move_wallet_once", real_move)
    assert r.status_code == 503
    assert _run(c, lambda: db.wallet_transactions.find_one({"op_key": f"admin_credit:{rid}"}))          # the ledger row was written
    assert _run(c, lambda: db.financial_approvals.find_one({"_id": aid}))["status"] == "approving"     # partly applied: not pending
    assert c.post(f"/api/admin/finance/approvals/{aid}/reject", headers=_hdr("fin2"), json={"note": "Not needed"}).status_code == 409
    _run(c, lambda: db.financial_approvals.update_one({"_id": aid}, {"$set": {"decided_at": OLD}}))     # the claim went stale
    assert c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr("fin2"), json={"note": "ok"}).status_code == 200
    w1 = _run(c, lambda: db.wallets.find_one({"user_id": cust["id"]}))
    assert w1["available_balance_paise"] - w0 == 12500 and w1["applied_ops"].count(f"admin_credit:{rid}") == 1
    assert c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr("fin2"), json={"note": "ok"}).status_code == 409
    assert _run(c, lambda: db.wallets.find_one({"user_id": cust["id"]}))["available_balance_paise"] == w1["available_balance_paise"]


def test_audit4_the_reservation_re_check_does_not_count_the_case_against_itself(c, monkeypatch):
    """Finding 4 (Low): the P03E-R07 re-check counted the opener's own (hold-less) case as a legacy obligation and lowered it."""
    o = _order(c, two=False)
    assert _collect(c, o).status_code == 200
    g = _get(c, o["id"])
    total = g["cod_collected_paise"]
    other, _ = _run(c, lambda: returns_routes.open_refund_case(g, "goodwill", total // 4, "other", f"other:{o['id']}"))
    want = total // 2
    state = {}
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: state.__setitem__("key", k["key"]) if p == "open_case_after_hold" else None)
    orig_insert = type(db.refund_cases).insert_one

    async def insert_after_drop(self, doc, *a, **kw):
        if self.name == "refund_cases" and state.get("key") == doc.get("source_key") and not state.get("dropped"):
            state["dropped"] = True
            await db.orders.update_one({"id": o["id"]}, {"$pull": {"refund_holds": {"key": doc["source_key"]}}, "$inc": {"refund_hold_version": 1}})
        return await orig_insert(self, doc, *a, **kw)
    monkeypatch.setattr(type(db.refund_cases), "insert_one", insert_after_drop)
    g2 = _get(c, o["id"])
    case, created = _run(c, lambda: returns_routes.open_refund_case(g2, "goodwill", want, "slow", f"slow4:{o['id']}"))
    monkeypatch.setattr(type(db.refund_cases), "insert_one", orig_insert)
    assert state.get("dropped") and created and other
    assert case["amount_paise"] == want                                     # room was there: not lowered
    assert next(h for h in _holds(c, o["id"]) if h["key"] == f"slow4:{o['id']}")["amount_paise"] == want
    p, ceiling = _promised(c, o["id"])
    assert p <= ceiling


def test_audit5_the_activation_repair_never_raises_a_case_the_maker_lowered(c, monkeypatch):
    """Finding 5 (Low): the crash repair wrote min(case, hold) from a stale read of the case; a lower amount set meanwhile was
    raised back."""
    o, case = _awaiting_return(c, two=False)
    _fault_at(monkeypatch, returns_routes, "activate_after_hold")
    assert _collect(c, o).status_code == 500                                # completion crashes right after activating the hold
    monkeypatch.undo()
    assert _get(c, o["id"])["payment_status"] == "paid"                     # the cash itself was recorded
    h = next(x for x in _holds(c, o["id"]) if x["key"] == case["source_key"])
    assert h["awaiting_cash"] is False and h["amount_paise"] > 0
    stale_case = _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))
    assert stale_case.get("awaiting_cash") is True                          # the crash left the case un-updated
    lowered = h["amount_paise"] // 2
    _run(c, lambda: db.refund_cases.update_one({"id": case["id"]}, {"$set": {"amount_paise": lowered}}))   # the maker lowered it
    Coll = type(db.refund_cases)
    real = Coll.find_one
    state = {"served": 0}

    async def stale_amount(self, flt=None, *a, **k):
        if self.name == "refund_cases" and isinstance(flt, dict) and flt.get("source_key") == case["source_key"] and len(flt) == 1 \
                and not state["served"]:
            state["served"] += 1
            return {"status": stale_case["status"], "amount_paise": stale_case["amount_paise"]}
        return await real(self, flt, *a, **k)
    monkeypatch.setattr(Coll, "find_one", stale_amount)
    _run(c, lambda: returns_routes.sync_refund_holds(o["id"]))
    monkeypatch.setattr(Coll, "find_one", real)
    assert state["served"] == 1
    assert _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}))["amount_paise"] == lowered      # never raised
    _run(c, lambda: returns_routes.sync_refund_holds(o["id"]))                                          # a fresh read repairs it
    d = _run(c, lambda: db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}))
    assert d["amount_paise"] == lowered and not d.get("awaiting_cash")


def test_audit6_a_manual_payment_that_lands_on_an_order_cancelled_meanwhile_is_not_reported_as_applied(c, monkeypatch):
    o = _order(c, two=False, method="online")
    real = shop_routes._process_paid_order

    async def cancelled_meanwhile(sid, request=None, *a, **k):
        await db.orders.update_one({"id": o["id"]}, {"$set": {"status": "cancelled", "cancel_reason": "customer"}})
        return await real(sid, request, *a, **k)
    monkeypatch.setattr(shop_routes, "_process_paid_order", cancelled_meanwhile)
    r = c.post("/api/admin/payments/manual", headers=_hdr("fin"),
               json={"distributor_id": S["cust"]["distributor_id"], "reference": "UTR-A6-1", "amount": o["total"]})
    monkeypatch.setattr(shop_routes, "_process_paid_order", real)
    assert r.status_code == 409 and "owed back" in r.json()["detail"], r.text
    rec = _run(c, lambda: db.audit_logs.find_one({"entity_id": o["id"], "action": "admin_manual_payment"}, {"_id": 0}))
    assert rec["new_value"]["applied"] is False


def test_audit7_an_awaiting_hold_whose_case_closed_or_never_existed_is_released(c):
    o, case = _awaiting_return(c, two=False)
    assert any(h["key"] == case["source_key"] and h["awaiting_cash"] for h in _holds(c, o["id"]))
    _run(c, lambda: db.refund_cases.update_one({"id": case["id"]}, {"$set": {"status": "resolved"}}))
    ghost = f"ghost:{o['id']}"
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$push": {"refund_holds": {"key": ghost, "amount_paise": 0, "requested_paise": 100,
                                                                                       "awaiting_cash": True, "kind": "goodwill", "at": OLD}}}))
    fresh = f"fresh:{o['id']}"
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$push": {"refund_holds": {"key": fresh, "amount_paise": 0, "requested_paise": 100,
                                                                                       "awaiting_cash": True, "kind": "goodwill", "at": now_iso()}}}))
    _run(c, lambda: returns_routes.sync_refund_holds(o["id"]))
    keys = {h["key"] for h in _holds(c, o["id"])}
    assert case["source_key"] not in keys and ghost not in keys
    assert fresh in keys                                                     # its opener may still be creating the case


# ======================================================================== P03E-FLAKY-02 root cause: the shared read-only fingerprint
def test_flaky02_fingerprint_ignores_only_what_mongodb_may_expire_and_still_sees_every_other_write(c):
    from datetime import datetime, timedelta, timezone
    base = _fingerprint(c)
    soon = datetime.now(timezone.utc) - timedelta(seconds=5)                  # already expired: the TTL monitor may delete it any time
    _run(c, lambda: db.order_submissions.insert_one({"_id": "ff02-expired", "order_id": None, "expires_at": soon}))
    assert _fingerprint(c) == base                                            # not part of the comparison
    later = datetime.now(timezone.utc) + timedelta(days=1)
    _run(c, lambda: db.order_submissions.insert_one({"_id": "ff02-live", "order_id": None, "expires_at": later}))
    assert _fingerprint(c) != base                                            # a write to a TTL collection is still seen
    _run(c, lambda: db.order_submissions.delete_many({"_id": {"$in": ["ff02-expired", "ff02-live"]}}))
    assert _fingerprint(c) == base
    _run(c, lambda: db.orders.update_one({}, {"$set": {"ff02_touch": True}}))
    assert _fingerprint(c) != base                                            # and every ordinary write
    _run(c, lambda: db.orders.update_many({}, {"$unset": {"ff02_touch": ""}}))
    assert _fingerprint(c) == base
