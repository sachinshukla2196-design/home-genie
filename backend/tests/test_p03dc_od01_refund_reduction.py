"""OWNER-APPROVED P03DC-OD-01 - who may lower a refund amount.

  * Only super_admin and accounts_admin may REQUEST a reduction, on every backend path that can ask for a lower amount: the
    refund-case action ("reduce", or "initiate" / "retry" below the case amount) and the admin order-refund action.
  * A meaningful reason is required on both paths.
  * A DIFFERENT finance administrator must approve it; the requester never can. Until then the case and its reservation keep the
    original amount and nothing is started.
  * The approval is bound to the case exactly as reviewed (status, amount, last update); a stale one is refused and changes nothing.
  * Duplicate requests return the waiting one; a conflicting one is refused; an interrupted approval finishes once.
  * The original amount is kept; the reduced part is a partial write-off shown in reconciliation.
  * The customer is told the amount actually refunded, never approval details.
  * Support and plain admins still start refunds at the full amount; P0-02 write-off controls are unchanged.

Checked against the PERSISTED database. In-process, THROWAWAY database on the isolated test MongoDB only; no gateway, refund
provider or notification provider is called. Run in its own process: `pytest tests/test_p03dc_od01_refund_reduction.py -n 0`.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03dc_od01_test"), "JWT_SECRET": "p03od1-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
from homegenie_sharing import issue_token  # noqa: E402  (OD-P08-01: orders carry a signed referral token)
import db_indexes  # noqa: E402
import shop_routes  # noqa: E402
import returns_routes  # noqa: E402
import reconciliation  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id  # noqa: E402

ADDR = {"full_name": "Kavya Nair", "mobile": "9000066666", "line1": "6 Road", "city": "Pune", "state": "MH", "pincode": "411001"}
S = {}
OLD = "2000-01-01T00:00:00+00:00"
WHY = "Customer agreed to a partial refund"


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
            for key, role, did in (("cust", "customer", "CURD0001"), ("hg", "distributor", "HGRD0001"), ("adm", "admin", "RDADM"),
                                   ("sup", "super_admin", "RDSUP"), ("fin", "accounts_admin", "RDFIN"),
                                   ("fin2", "accounts_admin", "RDFIN2"), ("support", "support_admin", "RDSUPP"), ("va", "vendor", "RDVA")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000810{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                await db.users.insert_one(dict(u))
                S[key] = u
            S["vA"] = {"id": new_id(), "user_id": S["va"]["id"], "vendor_code": "RDA", "business_name": "Vendor RDA", "status": "approved",
                       "categories": ["Sarees"], "created_at": now_iso(), "updated_at": now_iso()}
            await db.vendors.insert_one(dict(S["vA"]))
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


@pytest.fixture(autouse=True)
def _no_fault():
    yield
    returns_routes._fault = lambda point, **ctx: None


# ---------------------------------------------------------------------------------------------------------------- helpers
def _paid(c):
    pid = "prd-" + new_id()[:8]
    _run(c, lambda: db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Silk saree", "images": [], "mrp": 1500,
                                            "selling_price": 1200.0, "gst_percent": 5, "stock": 50, "category": "Sarees", "options": [],
                                            "vendor_id": S["vA"]["id"], "vendor_name": "Vendor RDA", "is_active": True,
                                            "approval_status": "approved", "created_at": now_iso()}))
    r = c.post("/api/orders", json={"items": [{"product_id": pid, "quantity": 1}], "address": ADDR, "payment_method": "online",
                                    "attribution_token": issue_token(ref="HGRD0001")}, headers=_hdr("cust"))
    assert r.status_code == 200, r.text
    o = r.json()
    sid = "cs_" + o["id"][:12]
    _run(c, lambda: db.payment_transactions.insert_one({"id": new_id(), "session_id": sid, "order_id": o["id"], "user_id": o["user_id"],
                                                        "amount": o["total"], "status": "initiated", "payment_status": "pending",
                                                        "created_at": now_iso()}))
    _run(c, lambda: shop_routes._process_paid_order(sid))
    g = _get(c, o["id"])
    assert g["payment_status"] == "paid"
    return g


def _get(c, oid):
    return _run(c, lambda: db.orders.find_one({"id": oid}, {"_id": 0}))


def _case(c, cid):
    return _run(c, lambda: db.refund_cases.find_one({"id": cid}, {"_id": 0}))


def _cases(c, oid):
    return _run(c, lambda: db.refund_cases.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _open(c, o, amount=None, key=None):
    amount = o["total_paise"] if amount is None else amount
    case, _ = _run(c, lambda: returns_routes.open_refund_case(o, "admin_refund", amount, "test case", key or f"rd:{new_id()}"))
    return case


def _act(c, cid, who, action, **kw):
    return c.post(f"/api/admin/refund-cases/{cid}/action", headers=_hdr(who), json={"action": action, **kw})


def _reduce(c, cid, rupees, who="fin", note=WHY):
    return _act(c, cid, who, "reduce", amount=rupees, note=note)


def _approve(c, aid, who):
    return c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr(who), json={"note": ""})


def _reject(c, aid, who, note="Not agreed: the customer is owed this"):
    return c.post(f"/api/admin/finance/approvals/{aid}/reject", headers=_hdr(who), json={"note": note})


def _approval(c, aid):
    return _run(c, lambda: db.financial_approvals.find_one({"_id": aid}))


def _approvals(c, cid, kind="refund_reduction"):
    return _run(c, lambda: db.financial_approvals.find({"kind": kind, "target": cid}).to_list(None))


def _holds(c, oid):
    return _get(c, oid).get("refund_holds") or []


def _hold_total(c, oid):
    return sum(h["amount_paise"] for h in _holds(c, oid))


def _audits(c, action, entity_id=None):
    q = {"action": action, **({"entity_id": entity_id} if entity_id else {})}
    return _run(c, lambda: db.audit_logs.find(q, {"_id": 0}).to_list(None))


def _confirm(c, cid, who, ref):
    return _act(c, cid, who, "confirm", reference=ref, confirmation_type="manual_reconciliation", note="Verified in the bank statement")


def _order_refund(c, oid, who, amount, ref, reason="", cancel=False):
    return c.post(f"/api/admin/orders/{oid}/refund", headers=_hdr(who),
                  json={"amount": amount, "reference": ref, "reason": reason, "cancel_order": cancel})


def _requested(c, cid, rupees, who="fin"):
    r = _reduce(c, cid, rupees, who)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    return r.json()["approval"]["id"]


# ======================================================================== roles
def test_only_finance_roles_may_request_a_reduction_on_every_backend_path(c):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    lower = (total - 10000) / 100
    for who in ("support", "adm"):
        assert _reduce(c, case["id"], lower, who).status_code == 403, who
        assert _act(c, case["id"], who, "initiate", method="upi", amount=lower, note=WHY).status_code == 403, who
        assert _order_refund(c, o["id"], who, lower, "UTR-RD-ROLE", WHY).status_code == 403, who      # money-admin path
    _run(c, lambda: db.refund_cases.update_one({"id": case["id"]}, {"$set": {"status": "failed"}}))
    for who in ("support", "adm"):
        assert _act(c, case["id"], who, "retry", method="upi", amount=lower, note=WHY).status_code == 403, who
    _run(c, lambda: db.refund_cases.update_one({"id": case["id"]}, {"$set": {"status": "awaiting_review"}}))
    got = _case(c, case["id"])
    assert got["amount_paise"] == total and "original_amount_paise" not in got and "amount_changes" not in got
    assert _hold_total(c, o["id"]) == total and _approvals(c, case["id"]) == []
    # both finance roles may request
    assert _reduce(c, case["id"], lower, "sup").json()["status"] == "pending_approval"
    other = _open(c, _paid(c))
    assert _reduce(c, other["id"], lower, "fin").json()["status"] == "pending_approval"


def test_support_and_plain_admin_still_start_refunds_at_the_full_amount(c):
    o = _paid(c)
    case = _open(c, o)
    assert _act(c, case["id"], "support", "initiate", method="upi").json()["status"] == "initiated"
    assert _confirm(c, case["id"], "fin", "UTR-RD-FULL-" + o["id"][:6]).status_code == 200
    assert _get(c, o["id"])["refunded_paise"] == o["total_paise"]
    o2 = _paid(c)
    case2 = _open(c, o2)
    assert _act(c, case2["id"], "adm", "initiate", method="upi", amount=o2["total_paise"] / 100).json()["status"] == "initiated"


# ======================================================================== reason
@pytest.mark.parametrize("bad", ["", "   ", "short", "xxxxxxxxxxxx", "..........  ..", "a b c d e f"])
def test_a_meaningful_reason_is_required_on_the_case_path(c, bad):
    o = _paid(c)
    case = _open(c, o)
    assert _reduce(c, case["id"], 100.0, note=bad).status_code == 400
    assert _act(c, case["id"], "fin", "initiate", method="upi", amount=100.0, note=bad).status_code == 400
    assert _approvals(c, case["id"]) == [] and _case(c, case["id"])["amount_paise"] == o["total_paise"]


def test_a_meaningful_reason_is_required_on_the_order_refund_path_before_anything_changes(c):
    o = _paid(c)
    case = _open(c, o)
    r = _order_refund(c, o["id"], "fin", 100.0, "UTR-RD-NOREASON", reason="")
    assert r.status_code == 400 and "reason" in r.json()["detail"]
    assert _case(c, case["id"])["status"] == "awaiting_review" and _approvals(c, case["id"]) == []
    # cancelling with a lower amount: refused BEFORE the order is cancelled
    o2 = _paid(c)
    r = _order_refund(c, o2["id"], "fin", 100.0, "UTR-RD-NOREASON2", reason="too short", cancel=True)
    assert r.status_code == 400 and _get(c, o2["id"])["status"] != "cancelled" and _cases(c, o2["id"]) == []


# ======================================================================== the two-person rule, reservation, audit
def test_a_reduction_applies_only_after_a_different_finance_admin_approves_it_and_is_fully_recorded(c):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    assert _hold_total(c, o["id"]) == total
    aid = _requested(c, case["id"], 400.0)
    # nothing changes until approval: amount, reservation, status
    got = _case(c, case["id"])
    assert got["amount_paise"] == total and got["status"] == "awaiting_review" and "amount_changes" not in got
    assert _hold_total(c, o["id"]) == total
    a = _approval(c, aid)
    assert a["status"] == "pending" and a["maker_id"] == S["fin"]["id"] and a["reason"] == WHY
    assert a["payload"]["amount_paise"] == total and a["payload"]["proposed_amount_paise"] == 40000
    assert a["summary"]["current_amount_paise"] == total and a["summary"]["proposed_amount_paise"] == 40000      # shown to the approver
    assert a["summary"]["reduced_by"] == (total - 40000) / 100
    listed = c.get("/api/admin/refund-cases", params={"state": "open", "page_size": 100}, headers=_hdr("support")).json()["items"]
    row = next(x for x in listed if x["id"] == case["id"])
    assert row["pending_reduction"]["proposed_amount_paise"] == 40000 and row["amount_paise"] == total
    req_audit = _audits(c, "refund_case_reduction_requested", case["id"])
    assert len(req_audit) == 1 and req_audit[0]["new_value"]["reason"] == WHY and req_audit[0]["user_id"] == S["fin"]["id"]
    # the requester can never approve it (any finance role check is in the backend)
    r = _approve(c, aid, "fin")
    assert r.status_code == 403 and "different finance administrator" in r.json()["detail"]
    assert _approve(c, aid, "support").status_code == 403                      # not a finance role
    assert _case(c, case["id"])["amount_paise"] == total
    # a different finance admin approves: lowered, reservation shrunk with it
    r = _approve(c, aid, "fin2")
    assert r.status_code == 200 and r.json()["result"]["outcome"] == "reduced", r.text
    got = _case(c, case["id"])
    assert got["amount_paise"] == 40000 and got["original_amount_paise"] == total and got["status"] == "awaiting_review"
    assert _hold_total(c, o["id"]) == 40000
    ch = got["amount_changes"]
    assert len(ch) == 1
    ch = ch[0]
    assert (ch["from"], ch["to"], ch["requested_by"], ch["approved_by"], ch["reason"], ch["approval_id"]) == \
        (total, 40000, S["fin"]["id"], S["fin2"]["id"], WHY, aid)
    assert ch["requested_at"] == a["created_at"] and ch["approved_at"] >= ch["requested_at"]
    au = _audits(c, "refund_case_reduce", case["id"])
    assert len(au) == 1 and au[0]["user_id"] == S["fin2"]["id"]
    nv = au[0]["new_value"]
    assert au[0]["old_value"]["amount_paise"] == total and nv["amount_paise"] == 40000 and nv["original_amount_paise"] == total
    assert (nv["reason"], nv["requested_by"], nv["approved_by"], nv["approval_id"]) == (WHY, S["fin"]["id"], S["fin2"]["id"], aid)
    assert nv["requested_at"] and nv["approved_at"] and nv["reduced_by_paise"] == total - 40000
    assert _approval(c, aid)["status"] == "approved"
    assert _approve(c, aid, "sup").status_code == 409                           # applied once


def test_the_customer_is_told_the_amount_actually_refunded_without_approval_details(c):
    o = _paid(c)
    case = _open(c, o)
    assert _approve(c, _requested(c, case["id"], 250.0), "sup").status_code == 200
    assert _act(c, case["id"], "support", "initiate", method="upi").status_code == 200
    ref = "UTR-RD-NOTE-" + o["id"][:6]
    assert _confirm(c, case["id"], "fin2", ref).status_code == 200
    assert _get(c, o["id"])["refunded_paise"] == 25000
    notes = _run(c, lambda: db.notifications.find({"user_id": o["user_id"], "title": "Refund processed"}, {"_id": 0}).to_list(None))
    msg = [n["message"] for n in notes if o["order_number"] in n["message"]]
    assert len(msg) == 1 and "₹250.00" in msg[0]
    for word in ("approv", "reduc", "lower", "finance", WHY, S["fin"]["id"], S["sup"]["id"]):
        assert word.lower() not in msg[0].lower(), word


# ======================================================================== stale approvals
def test_an_approval_is_refused_when_the_case_was_started_in_between(c):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    aid = _requested(c, case["id"], 300.0)
    assert _act(c, case["id"], "support", "initiate", method="upi").status_code == 200          # started at the full amount
    r = _approve(c, aid, "fin2")
    assert r.status_code == 409 and "Nothing was changed" in r.json()["detail"]
    assert _approval(c, aid)["status"] == "failed"
    got = _case(c, case["id"])
    assert got["amount_paise"] == total and got["status"] == "initiated" and "amount_changes" not in got
    assert _hold_total(c, o["id"]) == total and _audits(c, "refund_case_reduce", case["id"]) == []


def test_an_approval_is_refused_when_the_amount_or_the_case_changed_in_between(c):
    # the amount changed by another path (simulated: P03E-R06 capping a COD case to the cash collected also writes the case)
    o = _paid(c)
    case = _open(c, o)
    aid = _requested(c, case["id"], 300.0)
    _run(c, lambda: db.refund_cases.update_one({"id": case["id"]}, {"$set": {"amount_paise": o["total_paise"] - 5000,
                                                                              "updated_at": now_iso()}}))
    assert _approve(c, aid, "fin2").status_code == 409
    assert _case(c, case["id"])["amount_paise"] == o["total_paise"] - 5000 and _approval(c, aid)["status"] == "failed"
    # same status and amount, but the case moved on (failed -> retried -> failed again): still refused
    o2 = _paid(c)
    case2 = _open(c, o2)
    assert _act(c, case2["id"], "support", "initiate", method="upi").status_code == 200
    assert _act(c, case2["id"], "fin", "fail", note="Bank rejected the transfer").status_code == 200
    aid2 = _requested(c, case2["id"], 300.0)
    assert _act(c, case2["id"], "support", "retry", method="upi").status_code == 200
    assert _act(c, case2["id"], "fin", "fail", note="Bank rejected it again").status_code == 200
    assert _case(c, case2["id"])["status"] == "failed"
    assert _approve(c, aid2, "fin2").status_code == 409 and _case(c, case2["id"])["amount_paise"] == o2["total_paise"]
    # after a refused (failed) request a fresh one can be made and approved
    aid3 = _requested(c, case2["id"], 300.0)
    assert aid3 != aid2 and _approve(c, aid3, "fin2").status_code == 200
    assert _case(c, case2["id"])["amount_paise"] == 30000


# ======================================================================== duplicates, conflicts, bounds
def test_duplicate_requests_are_idempotent_and_conflicting_ones_are_refused(c):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    aid = _requested(c, case["id"], 500.0)
    again = _reduce(c, case["id"], 500.0)                                        # a double click / retry
    assert again.status_code == 200 and again.json()["approval"]["id"] == aid and again.json().get("already")
    assert _reduce(c, case["id"], 500.0, "sup").json()["approval"]["id"] == aid   # a colleague asking the same: the same request
    assert _act(c, case["id"], "fin", "initiate", method="upi", amount=500.0, note=WHY).json()["approval"]["id"] == aid
    r = _reduce(c, case["id"], 450.0)                                             # a different amount while one waits
    assert r.status_code == 409 and "already waiting" in r.json()["detail"]
    assert len(_approvals(c, case["id"])) == 1 and len(_audits(c, "refund_case_reduction_requested", case["id"])) == 1
    # after a rejection a new (numbered) request may be made
    assert _reject(c, aid, "fin2").status_code == 200
    aid2 = _requested(c, case["id"], 450.0)
    assert aid2 != aid and aid2.endswith(":1") and _case(c, case["id"])["amount_paise"] == total


def test_concurrent_conflicting_requests_record_exactly_one(c):
    o = _paid(c)
    case = _open(c, o)
    amounts = [300.0, 350.0, 400.0, 450.0]
    codes = list(ThreadPoolExecutor(max_workers=4).map(lambda a: _reduce(c, case["id"], a).status_code, amounts))
    assert codes.count(200) >= 1 and all(x in (200, 409) for x in codes)
    waiting = [a for a in _approvals(c, case["id"]) if a["status"] in ("pending", "approving")]
    assert len(waiting) == 1 and len(_approvals(c, case["id"])) == 1


def test_a_request_racing_past_the_waiting_check_cannot_open_a_second_one(c, monkeypatch):
    """Deterministic form of the race above: the second request's "is one waiting?" read happens BEFORE the first is stored
    (simulated by hiding the waiting request from that one read). It must still not open a second request."""
    import financial_approvals
    o = _paid(c)
    case = _open(c, o)
    first = _requested(c, case["id"], 300.0)
    real = financial_approvals.db

    class Coll:
        def __init__(self, col):
            self.col, self.hid = col, 0

        def __getattr__(self, k):
            return getattr(self.col, k)

        async def find_one(self, q, *a, **k):
            if isinstance(q, dict) and q.get("target") == case["id"] and q.get("kind") == "refund_reduction" and "status" in q:
                self.hid += 1
                return None                                   # every "is one waiting?" read ran before the first was stored
            return await self.col.find_one(q, *a, **k)

    coll = Coll(real.financial_approvals)

    class Db:
        def __getattr__(self, k):
            return coll if k == "financial_approvals" else getattr(real, k)
    monkeypatch.setattr(financial_approvals, "db", Db())
    monkeypatch.setattr(returns_routes, "db", Db())
    r = _act(c, case["id"], "sup", "reduce", amount=350.0, note=WHY)
    monkeypatch.setattr(financial_approvals, "db", real)
    monkeypatch.setattr(returns_routes, "db", real)
    assert coll.hid == 2 and r.status_code == 409, r.text                  # both waiting checks were blind
    assert [a["_id"] for a in _approvals(c, case["id"])] == [first]


def test_bounds_states_and_a_pending_write_off_are_refused(c):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    assert _reduce(c, case["id"], total / 100).status_code == 400                # not lower
    assert _reduce(c, case["id"], total / 100 + 1).status_code == 400            # never raised
    assert _reduce(c, case["id"], 0).status_code == 400                          # use Close without refund for zero
    assert _act(c, case["id"], "fin", "reduce", note=WHY).status_code == 400     # no amount
    # a write-off waiting for approval: no conflicting reduction
    wo = _act(c, case["id"], "fin", "resolve", note="Customer withdrew the refund request")
    assert wo.json()["status"] == "pending_approval"
    assert _reduce(c, case["id"], 100.0).status_code == 409
    assert _reject(c, wo.json()["approval"]["id"], "fin2").status_code == 200
    # never while a refund is in flight, nor after it was paid
    assert _act(c, case["id"], "support", "initiate", method="upi").status_code == 200
    assert _reduce(c, case["id"], 100.0).status_code == 409
    assert _confirm(c, case["id"], "fin2", "UTR-RD-BOUNDS-" + o["id"][:6]).status_code == 200
    assert _reduce(c, case["id"], 100.0).status_code == 409
    assert _approvals(c, case["id"]) == []


def test_initiate_case_as_never_lowers_an_amount(c):
    o = _paid(c)
    case = _open(c, o)
    with pytest.raises(Exception) as e:
        _run(c, lambda: returns_routes.initiate_case_as(case, S["fin"], case["amount_paise"] - 100, "t", "UTR-RD-DIRECT"))
    assert getattr(e.value, "status_code", None) == 409
    assert _case(c, case["id"])["status"] == "awaiting_review" and _case(c, case["id"])["amount_paise"] == case["amount_paise"]


# ======================================================================== crash safety / retries
def test_an_interrupted_approval_is_finished_once_and_the_reservation_is_never_too_small(c, monkeypatch):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    aid = _requested(c, case["id"], 600.0)

    def boom(p, **k):
        if p == "reduction_after_case":
            raise Crash(p)
    monkeypatch.setattr(returns_routes, "_fault", boom)
    assert _approve(c, aid, "fin2").status_code == 503
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: None)
    assert _case(c, case["id"])["amount_paise"] == 60000 and _approval(c, aid)["status"] == "approving"
    assert _hold_total(c, o["id"]) == total                                      # not shrunk yet: conservative, never too small
    assert _reject(c, aid, "sup").status_code == 409                             # a started reduction can only be finished
    assert _approve(c, aid, "sup").status_code == 409                            # a fresh claim is not taken over
    _run(c, lambda: db.financial_approvals.update_one({"_id": aid}, {"$set": {"decided_at": OLD}}))
    assert _approve(c, aid, "fin").status_code == 403                            # still never the requester
    r = _approve(c, aid, "sup")
    assert r.status_code == 200, r.text
    got = _case(c, case["id"])
    assert got["amount_paise"] == 60000 and len(got["amount_changes"]) == 1 and got["amount_changes"][0]["approved_by"] == S["fin2"]["id"]
    assert _hold_total(c, o["id"]) == 60000 and len(_audits(c, "refund_case_reduce", case["id"])) == 1
    assert _approval(c, aid)["status"] == "approved"


def test_the_sweep_repairs_the_reservation_after_a_crash_without_the_approval(c, monkeypatch):
    o = _paid(c)
    case = _open(c, o)
    aid = _requested(c, case["id"], 700.0)
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: (_ for _ in ()).throw(Crash(p)) if p == "reduction_after_case" else None)
    assert _approve(c, aid, "fin2").status_code == 503
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: None)
    assert _hold_total(c, o["id"]) == o["total_paise"]
    _run(c, lambda: returns_routes.ensure_cases_for_flagged_orders())            # the production repair sweep
    assert _hold_total(c, o["id"]) == 70000


# ======================================================================== the admin order-refund path
def test_the_order_refund_action_turns_a_lower_amount_into_a_reduction_request(c):
    o = _paid(c)
    total = o["total_paise"]
    r = c.put(f"/api/admin/orders/{o['id']}/status", headers=_hdr("sup"), json={"status": "cancelled", "reason": "Customer asked"})
    assert r.status_code == 200
    case = next(x for x in _cases(c, o["id"]) if x["kind"] == "cancellation")
    assert case["amount_paise"] == total
    ref = "UTR-RD-ORD-" + o["id"][:6]
    r = _order_refund(c, o["id"], "fin", 800.0, ref, reason="Customer kept the blouse piece")
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    aid = r.json()["approval"]["id"]
    got = _case(c, case["id"])
    assert got["status"] == "awaiting_review" and got["amount_paise"] == total and _hold_total(c, o["id"]) == total
    au = _audits(c, "refund_reduction_requested_from_order", o["id"])
    assert len(au) == 1 and au[0]["new_value"]["proposed_amount_paise"] == 80000 and au[0]["new_value"]["approval_id"] == aid
    assert _approval(c, aid)["reason"] == "Customer kept the blouse piece"
    assert _order_refund(c, o["id"], "fin", 800.0, ref, reason="Customer kept the blouse piece").json()["approval"]["id"] == aid   # retry
    assert _approve(c, aid, "fin").status_code == 403
    assert _approve(c, aid, "fin2").status_code == 200
    assert _case(c, case["id"])["amount_paise"] == 80000 and _hold_total(c, o["id"]) == 80000
    # recorded again at the approved amount: now started (no new request), the audit shows the original amount
    r = _order_refund(c, o["id"], "fin", 800.0, ref, reason="Customer kept the blouse piece")
    assert r.status_code == 200 and r.json()["status"] == "pending_confirmation", r.text
    assert _case(c, case["id"])["status"] == "initiated" and _case(c, case["id"])["amount_paise"] == 80000
    rec = _audits(c, "refund_recorded_for_confirmation", o["id"])[-1]["new_value"]
    assert rec["amount_paise"] == 80000 and rec["original_amount_paise"] == total
    assert _confirm(c, case["id"], "fin2", ref).status_code == 200
    assert _get(c, o["id"])["refunded_paise"] == 80000


def test_the_order_refund_action_with_cancel_and_a_reason_requests_the_reduction_after_cancelling(c):
    o = _paid(c)
    r = _order_refund(c, o["id"], "sup", 900.0, "UTR-RD-ORDC-" + o["id"][:6], reason="Customer agreed to keep one item", cancel=True)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    case = next(x for x in _cases(c, o["id"]) if x["kind"] == "cancellation")
    assert _get(c, o["id"])["status"] == "cancelled" and case["amount_paise"] == o["total_paise"] and case["status"] == "awaiting_review"
    assert _approval(c, r.json()["approval"]["id"])["maker_id"] == S["sup"]["id"]


# ======================================================================== reconciliation and P0-02 interplay
def test_reconciliation_shows_the_reduced_part_as_a_partial_write_off(c):
    before = _run(c, lambda: reconciliation.refunds())
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    aid = _requested(c, case["id"], 1000.0)
    mid = _run(c, lambda: reconciliation.refunds())["checks"]
    assert mid["reduction_requests_pending"] == before["checks"]["reduction_requests_pending"] + 1
    assert _approve(c, aid, "fin2").status_code == 200
    rep = _run(c, lambda: reconciliation.refunds())
    ch = rep["checks"]
    assert ch["partial_writeoff_cases"] == before["checks"]["partial_writeoff_cases"] + 1
    assert ch["partial_writeoff_paise"] == before["checks"]["partial_writeoff_paise"] + (total - 100000)
    assert ch["reductions_without_approval"] == before["checks"]["reductions_without_approval"]
    row = next(i for i in rep["issues"] if i.get("liability_id") == case["number"])
    assert (row["reason"], row["severity"], row["amount_paise"], row["original_amount_paise"], row["current_amount_paise"]) == \
        ("refund_partially_written_off", "low", total - 100000, total, 100000)
    assert aid in row["approval_ids"] and row["remediation"] == "none_approved_partial_writeoff"
    assert "reductions_without_approval" in rep["attention_checks"] and "partial_writeoff_cases" not in rep["attention_checks"]
    # a case lowered WITHOUT a second approval (data from before the policy) needs attention
    o2 = _paid(c)
    legacy = _open(c, o2)
    _run(c, lambda: db.refund_cases.update_one({"id": legacy["id"]}, {"$set": {"amount_paise": 100, "original_amount_paise": o2["total_paise"]},
                                                                      "$push": {"amount_changes": {"from": o2["total_paise"], "to": 100,
                                                                                                   "by": S["support"]["id"], "at": now_iso()}}}))
    rep = _run(c, lambda: reconciliation.refunds())
    assert rep["checks"]["reductions_without_approval"] == before["checks"]["reductions_without_approval"] + 1 and rep["status"] == "attention"
    row = next(i for i in rep["issues"] if i.get("liability_id") == legacy["number"])
    assert row["reason"] == "refund_reduced_without_approval" and row["severity"] == "medium"


def test_p0_02_write_off_controls_are_unchanged_for_a_reduced_case(c):
    o = _paid(c)
    total = o["total_paise"]
    case = _open(c, o)
    assert _approve(c, _requested(c, case["id"], 200.0), "fin2").status_code == 200
    wo = _act(c, case["id"], "fin", "resolve", note="Customer withdrew the refund request")
    assert wo.json()["status"] == "pending_approval"
    aid = wo.json()["approval"]["id"]
    assert _approval(c, aid)["summary"]["original_amount"] == total / 100       # the approver sees the original
    assert _approve(c, aid, "fin").status_code == 403
    assert _approve(c, aid, "fin2").status_code == 200
    got = _case(c, case["id"])
    assert got["status"] == "resolved" and got["writeoff"]["original_amount_paise"] == total and _holds(c, o["id"]) == []
    # a reduction approved after a write-off was requested makes that write-off stale (it is not applied)
    o2 = _paid(c)
    case2 = _open(c, o2)
    red = _requested(c, case2["id"], 300.0)
    wo2 = _act(c, case2["id"], "fin", "resolve", note="Customer withdrew the refund request")
    assert wo2.json()["status"] == "pending_approval"
    assert _approve(c, red, "fin2").status_code == 200
    assert _approve(c, wo2.json()["approval"]["id"], "sup").status_code == 409
    assert _case(c, case2["id"])["status"] == "awaiting_review" and _case(c, case2["id"])["amount_paise"] == 30000
