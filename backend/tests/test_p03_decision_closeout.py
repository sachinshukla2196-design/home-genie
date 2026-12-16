"""Programme 03 decision close-out - the three owner decisions approved for Programme 03:

  D-05        only the authorised admin role (super admin) may change the return window - with a reason, kept as an audit record
              (on the setting itself, written with the change, and in the audit log). Both return-window settings are covered:
              the returns policy (`returns_policy.window_days`) and the commission hold (`business_settings.return_window_days`).
  P0-02       actions that reduce or remove a financial obligation need maker-checker approval: closing a refund case WITHOUT a
              refund (write-off) and marking a duplicate captured payment refunded. The requester can never approve it.
  P03B-OD-02  when a case that covered a refund obligation closes without a refund, the covered part is re-opened automatically
              (once), shown to finance, and never promised or refunded twice.

Everything is checked against the PERSISTED database; crashes are raised at real points and recovered by the production paths.
In-process, THROWAWAY database on the isolated test MongoDB only; no gateway, refund provider or notification provider is called.
Run in its own process: `pytest tests/test_p03_decision_closeout.py -n 0`.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03dc_test"), "JWT_SECRET": "p03dc-" + "k" * 40,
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
            for key, role, did in (("cust", "customer", "CUDC0001"), ("hg", "distributor", "HGDC0001"), ("adm", "admin", "DCADM"),
                                   ("sup", "super_admin", "DCSUP"), ("sup2", "super_admin", "DCSUP2"), ("fin", "accounts_admin", "DCFIN"),
                                   ("fin2", "accounts_admin", "DCFIN2"), ("support", "support_admin", "DCSUPP"),
                                   ("va", "vendor", "DCVA"), ("vb", "vendor", "DCVB")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000690{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                await db.users.insert_one(dict(u))
                S[key] = u
            for vk, uk, code in (("vA", "va", "DCA"), ("vB", "vb", "DCB")):
                S[vk] = {"id": new_id(), "user_id": S[uk]["id"], "vendor_code": code, "business_name": "Vendor " + code, "status": "approved",
                         "categories": ["Sarees"], "created_at": now_iso(), "updated_at": now_iso()}
                await db.vendors.insert_one(dict(S[vk]))
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


@pytest.fixture(autouse=True)
def _no_fault():
    yield
    returns_routes._fault = lambda point, **ctx: None


# ---------------------------------------------------------------------------------------------------------------- helpers
def _product(c, vk, price):
    pid = "pdc-" + new_id()[:8]
    _run(c, lambda: db.products.insert_one({"id": pid, "sku": pid.upper(), "name": "Item " + vk, "images": [], "mrp": price + 300,
                                            "selling_price": price, "gst_percent": 5, "stock": 50, "category": "Sarees", "options": [],
                                            "vendor_id": S[vk]["id"], "vendor_name": "Vendor " + vk, "is_active": True,
                                            "approval_status": "approved", "created_at": now_iso()}))
    return pid


def _paid(c, two=False):
    """An online order whose payment was captured (the production paid-order path)."""
    items = [{"product_id": _product(c, "vA", 1200.0), "quantity": 1}]
    if two:
        items.append({"product_id": _product(c, "vB", 800.0), "quantity": 1})
    r = c.post("/api/orders", json={"items": items, "address": ADDR, "payment_method": "online", "attribution_token": issue_token(ref="HGDC0001")}, headers=_hdr("cust"))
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


def _cases(c, oid):
    return _run(c, lambda: db.refund_cases.find({"order_id": oid}, {"_id": 0}).to_list(None))


def _case(c, cid):
    return _run(c, lambda: db.refund_cases.find_one({"id": cid}, {"_id": 0}))


def _open(c, o, amount, key, kind="admin_refund"):
    case, _ = _run(c, lambda: returns_routes.open_refund_case(o, kind, amount, "test case", key))
    return case


def _act(c, cid, who, action, **kw):
    return c.post(f"/api/admin/refund-cases/{cid}/action", headers=_hdr(who), json={"action": action, **kw})


def _approve(c, aid, who):
    return c.post(f"/api/admin/finance/approvals/{aid}/approve", headers=_hdr(who), json={"note": ""})


def _reject(c, aid, who, note="Not agreed: the customer is owed this"):
    return c.post(f"/api/admin/finance/approvals/{aid}/reject", headers=_hdr(who), json={"note": note})


def _request_writeoff(c, cid, who="fin", note="Customer withdrew this refund request"):
    r = _act(c, cid, who, "resolve", note=note)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text
    return r.json()["approval"]["id"]


def _writeoff(c, cid, maker="fin", checker="fin2"):
    return _approve(c, _request_writeoff(c, cid, maker), checker)


def _approval(c, aid):
    return _run(c, lambda: db.financial_approvals.find_one({"_id": aid}))


def _holds(c, oid):
    return _get(c, oid).get("refund_holds") or []


def _audits(c, action, entity_id=None):
    q = {"action": action, **({"entity_id": entity_id} if entity_id else {})}
    return _run(c, lambda: db.audit_logs.find(q, {"_id": 0}).to_list(None))


def _cancel(c, o):
    r = c.put(f"/api/admin/orders/{o['id']}/status", headers=_hdr("sup"), json={"status": "cancelled", "reason": "test"})
    assert r.status_code == 200, r.text


def _sweep(c):
    return _run(c, lambda: returns_routes.ensure_cases_for_flagged_orders())


def _refunds_recon(c):
    return _run(c, lambda: reconciliation.refunds())["checks"]


def _promised(c, oid):
    """(refunded + every live case, what can ever be refunded) - the no-double-promise invariant."""
    g = _get(c, oid)
    live = sum(x["amount_paise"] for x in _cases(c, oid) if x["status"] in returns_routes.OPEN_CASE_STATES)
    cap = _run(c, lambda: returns_routes.refundable_paise(g)) + int(g.get("refunded_paise") or 0)
    return int(g.get("refunded_paise") or 0) + live, cap


def _reopened(c, oid):
    return [x for x in _cases(c, oid) if x["source_key"].startswith("reopen:")]


# ======================================================================== D-05: who may change the return window
def _policy(c, who, **kw):
    return c.put("/api/admin/returns/policy", headers=_hdr(who), json=kw)


def _stored_policy(c):
    return _run(c, lambda: db.returns_policy.find_one({"id": "returns_policy"}, {"_id": 0})) or {}


def test_d05_only_a_super_admin_changes_the_returns_policy_window_and_only_with_a_reason(c):
    start = _stored_policy(c).get("window_days", 7)
    for who in ("adm", "fin", "support"):
        assert _policy(c, who, window_days=start + 5, reason="Owner asked for a longer window").status_code == 403, who
    assert _policy(c, "sup", window_days=start + 5).status_code == 400                               # no reason
    assert _policy(c, "sup", window_days=start + 5, reason="abc").status_code == 400                 # too short
    assert _stored_policy(c).get("window_days", 7) == start and not _stored_policy(c).get("window_history")
    r = _policy(c, "sup", window_days=start + 5, reason="Owner approved a longer window")
    assert r.status_code == 200 and r.json()["window_days"] == start + 5
    p = _stored_policy(c)
    h = p["window_history"]
    assert len(h) == 1 and h[0]["old"] == start and h[0]["new"] == start + 5 and h[0]["by"] == S["sup"]["id"]
    assert h[0]["reason"] == "Owner approved a longer window" and h[0]["setting"] == "returns_policy.window_days"
    a = [x for x in _audits(c, "return_window_changed") if x["entity"] == "returns_policy"]
    assert len(a) == 1 and a[0]["user_id"] == S["sup"]["id"] and a[0]["new_value"]["reason"] == "Owner approved a longer window"
    assert a[0]["old_value"] == {"window_days": start} and a[0]["new_value"]["window_days"] == start + 5
    # an admin still manages the rest of the policy; the window is untouched (omitted, or sent unchanged without a reason)
    assert _policy(c, "adm", excluded_categories=["Sarees"]).status_code == 200
    assert _policy(c, "adm", window_days=start + 5, excluded_categories=[]).status_code == 200
    p2 = _stored_policy(c)
    assert p2["window_days"] == start + 5 and len(p2["window_history"]) == 1 and p2["excluded_categories"] == []
    # put it back (also audited, with its own reason)
    assert _policy(c, "sup", window_days=start, reason="Back to the provisional default").status_code == 200
    assert len(_stored_policy(c)["window_history"]) == 2


def test_d05_a_concurrent_policy_change_is_refused_not_overwritten(c, monkeypatch):
    before = _stored_policy(c)
    cls = type(db.returns_policy)
    original = cls.find_one
    state = {"done": False}

    async def patched(self, *a, **k):
        doc = await original(self, *a, **k)
        if self.name == "returns_policy" and not state["done"]:
            state["done"] = True              # another super admin saves between this request's read and its write
            await db.returns_policy.update_one({"id": "returns_policy"}, {"$inc": {"version": 1}})
        return doc
    monkeypatch.setattr(cls, "find_one", patched)
    r = _policy(c, "sup", window_days=before["window_days"] + 3, reason="Concurrent change attempt")
    monkeypatch.setattr(cls, "find_one", original)
    assert r.status_code == 409
    after = _stored_policy(c)
    assert after["window_days"] == before["window_days"] and len(after.get("window_history") or []) == len(before.get("window_history") or [])


def _settings(c, who, **kw):
    return c.put("/api/admin/settings", headers=_hdr(who), json=kw)


def _stored_settings(c):
    return _run(c, lambda: db.business_settings.find_one({"id": "business_settings"}, {"_id": 0}))


def test_d05_only_a_super_admin_changes_the_commission_return_window_and_only_with_a_reason(c):
    s0 = c.get("/api/admin/settings", headers=_hdr("sup")).json()
    w = s0["return_window_days"]
    for who in ("fin", "adm", "support"):                     # accounts_admin keeps other money settings, but not this one
        assert _settings(c, who, return_window_days=w + 2, return_window_reason="Owner asked for it").status_code == 403, who
    assert _settings(c, "sup", return_window_days=w + 2).status_code == 400
    assert _stored_settings(c)["return_window_days"] == w and not _stored_settings(c).get("return_window_history")
    # Phase 5 (instruction section 11) supersedes "accounts_admin keeps other money settings": only a super admin changes them
    assert _settings(c, "fin", return_window_days=w, cod_fee=11.0).status_code == 403
    assert _settings(c, "sup", return_window_days=w, cod_fee=11.0).status_code == 200        # unchanged window: no reason needed
    r = _settings(c, "sup", return_window_days=w + 2, return_window_reason="Owner approved a longer hold")
    assert r.status_code == 200 and r.json()["return_window_days"] == w + 2
    st = _stored_settings(c)
    assert "return_window_reason" not in st                      # the reason is not a setting
    h = st["return_window_history"]
    assert len(h) == 1 and (h[0]["old"], h[0]["new"], h[0]["by"]) == (w, w + 2, S["sup"]["id"])
    assert h[0]["reason"] == "Owner approved a longer hold" and h[0]["setting"] == "business_settings.return_window_days"
    a = [x for x in _audits(c, "return_window_changed") if x["entity"] == "business_settings"]
    assert len(a) == 1 and a[0]["new_value"]["reason"] == "Owner approved a longer hold"
    su = _audits(c, "settings_updated")
    assert any(x["user_id"] == S["sup"]["id"] and (x.get("new_value") or {}).get("return_window_reason") == "Owner approved a longer hold" for x in su)
    assert _settings(c, "sup", return_window_days=w, return_window_reason="Back to the previous hold").status_code == 200


# ======================================================================== P0-02: a write-off needs two people
def test_p002_closing_without_refund_is_only_requested_until_a_different_finance_admin_approves(c):
    o = _paid(c)
    case = _open(c, o, 50000, f"wo:{o['id']}")
    holds = _holds(c, o["id"])
    assert _act(c, case["id"], "adm", "resolve", note="Customer withdrew this request").status_code == 403    # finance only
    aid = _request_writeoff(c, case["id"], "fin")
    a = _approval(c, aid)
    assert a["kind"] == "refund_writeoff" and a["status"] == "pending" and a["maker_id"] == S["fin"]["id"] and a["target"] == case["id"]
    assert a["summary"]["amount"] == 500.0 and a["reason"] == "Customer withdrew this refund request"
    assert _case(c, case["id"])["status"] == "awaiting_review" and _holds(c, o["id"]) == holds                     # nothing moved
    assert len(_audits(c, "refund_case_writeoff_requested", case["id"])) == 1
    # a repeat request returns the one already waiting (no second approval)
    again = _act(c, case["id"], "fin2", "resolve", note="Another admin also asks")
    assert again.json()["already"] and again.json()["approval"]["id"] == aid
    assert _run(c, lambda: db.financial_approvals.count_documents({"target": case["id"]})) == 1
    # the requester can never approve it; non-finance roles cannot approve at all
    assert _approve(c, aid, "fin").status_code == 403
    assert _approve(c, aid, "adm").status_code == 403 and _approve(c, aid, "support").status_code == 403
    assert _case(c, case["id"])["status"] == "awaiting_review" and _approval(c, aid)["status"] == "pending"
    r = _approve(c, aid, "fin2")
    assert r.status_code == 200 and r.json()["result"]["outcome"] == "no_refund"
    got = _case(c, case["id"])
    assert got["status"] == "resolved" and got["outcome"] == "no_refund" and got["resolved_by"] == S["fin2"]["id"]
    assert got["writeoff"]["requested_by"] == S["fin"]["id"] and got["writeoff"]["approved_by"] == S["fin2"]["id"]
    assert got["writeoff"]["approval_id"] == aid and got["writeoff"]["amount_paise"] == 50000
    assert _holds(c, o["id"]) == []                                                                                # released
    res = _audits(c, "refund_case_resolve", case["id"])
    assert len(res) == 1 and res[0]["user_id"] == S["fin2"]["id"] and res[0]["new_value"]["requested_by"] == S["fin"]["id"]
    assert _approve(c, aid, "sup").status_code == 409                                                              # applied once


def test_p002_a_rejected_write_off_changes_nothing_and_can_be_requested_again(c):
    o = _paid(c)
    case = _open(c, o, 40000, f"wo-rej:{o['id']}")
    aid = _request_writeoff(c, case["id"])
    assert _reject(c, aid, "fin2").status_code == 200
    assert _case(c, case["id"])["status"] == "awaiting_review" and len(_holds(c, o["id"])) == 1
    aid2 = _request_writeoff(c, case["id"], "fin2", note="New information: the customer cancelled the request")
    assert aid2 != aid and _approval(c, aid)["status"] == "rejected"              # the earlier decision is kept as it was
    assert _approve(c, aid2, "fin2").status_code == 403
    assert _approve(c, aid2, "sup").status_code == 200 and _case(c, case["id"])["outcome"] == "no_refund"


def test_p002_two_checkers_approving_at_once_close_the_case_once(c):
    o = _paid(c)
    case = _open(c, o, 30000, f"wo-race:{o['id']}")
    aid = _request_writeoff(c, case["id"])
    with ThreadPoolExecutor(max_workers=3) as ex:
        codes = sorted(ex.map(lambda w: _approve(c, aid, w).status_code, ["fin2", "sup", "sup2"]))
    assert codes.count(200) == 1 and all(x == 409 for x in codes if x != 200), codes
    got = _case(c, case["id"])
    assert got["status"] == "resolved" and [e["status"] for e in got["events"]].count("resolved") == 1
    assert len(_audits(c, "refund_case_resolve", case["id"])) == 1


def test_p002_a_case_that_moved_on_is_not_written_off_by_a_stale_request(c):
    o = _paid(c)
    case = _open(c, o, 25000, f"wo-moved:{o['id']}")
    aid = _request_writeoff(c, case["id"])
    assert _act(c, case["id"], "adm", "initiate", method="upi").status_code == 200
    assert _act(c, case["id"], "fin2", "confirm", reference="UTR-DC-MOVED", confirmation_type="manual_reconciliation",
                note="Bank statement checked: refund sent").status_code == 200
    r = _approve(c, aid, "sup")
    assert r.status_code == 409 and _approval(c, aid)["status"] == "failed"
    got = _case(c, case["id"])
    assert got["status"] == "confirmed" and "writeoff" not in got and _get(c, o["id"])["refunded_paise"] == 25000


def test_p002_a_write_off_interrupted_after_closing_is_finished_once(c, monkeypatch):
    o = _paid(c)
    case = _open(c, o, 35000, f"wo-crash:{o['id']}")
    aid = _request_writeoff(c, case["id"])

    def boom(p, **k):
        if p == "writeoff_after_resolve":
            raise Crash(p)
    monkeypatch.setattr(returns_routes, "_fault", boom)
    assert _approve(c, aid, "fin2").status_code == 503
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: None)
    assert _approval(c, aid)["status"] == "approving" and _case(c, case["id"])["status"] == "resolved"
    assert len(_holds(c, o["id"])) == 1                                     # not yet released: conservative, never too little
    assert _reject(c, aid, "sup").status_code == 409                        # a started write-off can only be finished
    _run(c, lambda: db.financial_approvals.update_one({"_id": aid}, {"$set": {"decided_at": OLD}}))    # the claim is stale
    assert _approve(c, aid, "fin").status_code == 403                       # still never the requester
    assert _approve(c, aid, "sup").status_code == 200
    got = _case(c, case["id"])
    assert [e["status"] for e in got["events"]].count("resolved") == 1 and _holds(c, o["id"]) == []
    assert len(_audits(c, "refund_case_resolve", case["id"])) == 1 and _approval(c, aid)["status"] == "approved"


def test_p002_closing_a_paid_case_stays_a_single_finance_step(c):
    o = _paid(c)
    case = _open(c, o, 20000, f"paid-close:{o['id']}")
    assert _act(c, case["id"], "adm", "initiate", method="upi").status_code == 200
    assert _act(c, case["id"], "fin", "confirm", reference="UTR-DC-PAID", confirmation_type="manual_reconciliation",
                note="Bank statement checked: refund sent").status_code == 200
    r = _act(c, case["id"], "fin", "resolve", note="Customer acknowledged the refund")
    assert r.status_code == 200 and r.json()["status"] == "resolved" and r.json()["outcome"] == "refunded"
    assert _run(c, lambda: db.financial_approvals.count_documents({"target": case["id"]})) == 0


def test_p002_a_duplicate_payment_refund_needs_two_people_and_a_rejected_request_can_be_redone(c):
    o = _paid(c)
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"duplicate_payments": [
        {"session_id": "cs_dupdc", "amount": 100.0, "status": "refund_due", "at": now_iso()}]}}))
    body = {"session_id": "cs_dupdc", "reference": "RFND-GW-DC01", "note": "Refunded in the gateway dashboard"}
    url = f"/api/admin/payments/duplicates/{o['id']}/refunded"
    assert c.post(url, json=body, headers=_hdr("adm")).status_code == 403
    r = c.post(url, json=body, headers=_hdr("fin"))
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"
    aid = r.json()["approval"]["id"]
    assert _reject(c, aid, "fin2", note="Gateway shows no such refund").status_code == 200
    assert _get(c, o["id"])["duplicate_payments"][0]["status"] == "refund_due"
    r2 = c.post(url, json={**body, "reference": "RFND-GW-DC02"}, headers=_hdr("fin"))
    aid2 = r2.json()["approval"]["id"]
    assert aid2 != aid and _approve(c, aid2, "fin").status_code == 403
    assert _approve(c, aid2, "fin2").status_code == 200
    d = _get(c, o["id"])["duplicate_payments"][0]
    assert (d["status"], d["refund_reference"], d["refunded_by"], d["approved_by"]) == ("refunded", "RFND-GW-DC02", S["fin"]["id"], S["fin2"]["id"])
    a = [x for x in _audits(c, "duplicate_payment_refunded") if x["entity_id"] == o["id"]]
    assert len(a) == 1 and a[0]["user_id"] == S["fin2"]["id"] and a[0]["new_value"]["requested_by"] == S["fin"]["id"]


# ======================================================================== P03B-OD-02: a covered obligation is owed again
def test_od02_a_fully_covered_cancellation_is_reopened_once_when_its_cover_is_written_off(c):
    o = _paid(c)
    total = o["total_paise"]
    cover = _open(c, o, total, f"cover:{o['id']}")
    _cancel(c, o)
    assert not [x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}"]        # G1: covered, no case (unchanged)
    cov = _get(c, o["id"])["refund_coverage"]
    assert len(cov) == 1 and cov[0]["key"] == f"cancel:{o['id']}" and cov[0]["covered_paise"] == total and cov[0]["covering"] == [cover["id"]]
    r = _writeoff(c, cover["id"])
    assert r.status_code == 200 and r.json()["result"]["reopened"] == 1
    again = _reopened(c, o["id"])
    assert len(again) == 1
    x = again[0]
    assert x["source_key"] == f"reopen:cancel:{o['id']}:{cover['id']}" and x["kind"] == "cancellation" and x["status"] == "awaiting_review"
    assert x["amount_paise"] == total and x["reopen"]["closed_case_id"] == cover["id"] and x["reopen"]["closed_case_number"] == cover["number"]
    assert [h["amount_paise"] for h in _holds(c, o["id"]) if h["key"] == x["source_key"]] == [total]   # reserved like any case
    assert len(_audits(c, "refund_obligation_reopened", x["id"])) == 1
    assert _run(c, lambda: db.notifications.count_documents({"title": "Refund owed again", "meta.refund_case": x["id"]})) >= 1
    listed = c.get("/api/admin/refund-cases", params={"state": "open"}, headers=_hdr("fin")).json()["items"]
    assert next(i for i in listed if i["id"] == x["id"])["reopen"]["closed_case_number"] == cover["number"]   # shown in Refunds
    assert _get(c, o["id"])["refund_coverage"][0]["done"] is True
    # never twice: repeated / concurrent re-runs and sweeps add nothing
    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(lambda _: _run(c, lambda: returns_routes.reopen_covered_obligations(o["id"])), range(3)))
    _sweep(c), _sweep(c)
    assert len(_reopened(c, o["id"])) == 1
    promised, cap = _promised(c, o["id"])
    assert promised == cap == total
    assert _refunds_recon(c)["obligations_to_reopen"] == 0
    # the re-opened case is paid through the normal two-person refund path - exactly once
    assert _act(c, x["id"], "fin", "initiate", method="upi").status_code == 200
    assert _act(c, x["id"], "fin2", "confirm", reference="UTR-DC-REOPEN", confirmation_type="manual_reconciliation",
                note="Bank statement checked: refund sent").status_code == 200
    assert _get(c, o["id"])["refunded_paise"] == total and _run(c, lambda: db.order_refunds.count_documents({"order_id": o["id"]})) == 1


def test_od02_a_partly_covered_cancellation_reopens_only_the_covered_part(c):
    o = _paid(c)
    total = o["total_paise"]
    cover = _open(c, o, 60000, f"cover-part:{o['id']}")
    _cancel(c, o)
    own = next(x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}")
    assert own["amount_paise"] == total - 60000
    assert _writeoff(c, cover["id"]).status_code == 200
    again = _reopened(c, o["id"])
    assert len(again) == 1 and again[0]["amount_paise"] == 60000
    promised, cap = _promised(c, o["id"])
    assert promised == cap == total                                         # everything owed again, nothing twice


def test_od02_a_cover_that_was_paid_reopens_nothing(c):
    o = _paid(c)
    cover = _open(c, o, 50000, f"cover-paid:{o['id']}")
    _cancel(c, o)
    assert _act(c, cover["id"], "adm", "initiate", method="upi").status_code == 200
    assert _act(c, cover["id"], "fin", "confirm", reference="UTR-DC-COVERPAID", confirmation_type="manual_reconciliation",
                note="Bank statement checked: refund sent").status_code == 200
    _sweep(c)
    assert _reopened(c, o["id"]) == [] and _get(c, o["id"])["refund_coverage"][0]["done"] is True


def test_od02_writing_off_the_obligations_own_case_reopens_nothing(c):
    o = _paid(c)
    _cancel(c, o)
    own = next(x for x in _cases(c, o["id"]) if x["source_key"] == f"cancel:{o['id']}")
    assert not _get(c, o["id"]).get("refund_coverage")                      # nothing covered it
    assert _writeoff(c, own["id"]).status_code == 200                       # a deliberate two-person decision
    _sweep(c)
    assert _reopened(c, o["id"]) == []


def test_od02_a_vendor_rejection_reopens_only_that_vendors_covered_lines(c):
    o = _paid(c, two=True)
    total = o["total_paise"]
    lines_a = returns_routes._lines_refund_paise(o, S["vA"]["id"])
    cover = _open(c, o, total - 30000, f"cover-g2:{o['id']}")              # leaves 300.00 unpromised (< vendor A's lines)
    _run(c, lambda: returns_routes.settle_vendor_rejection(o["id"], S["vA"]["id"]))
    own = next(x for x in _cases(c, o["id"]) if x["source_key"] == f"vreject:{o['id']}:{S['vA']['id']}")
    assert own["amount_paise"] == 30000
    cov = next(e for e in _get(c, o["id"])["refund_coverage"] if e["key"] == own["source_key"])
    assert cov["covered_paise"] == lines_a - 30000 and cov["vendor_id"] == S["vA"]["id"]
    assert _writeoff(c, cover["id"]).status_code == 200
    again = _reopened(c, o["id"])
    assert len(again) == 1 and again[0]["amount_paise"] == lines_a - 30000          # only vendor A's lines, not the whole cover
    assert again[0]["kind"] == "vendor_rejection" and again[0]["vendor_id"] == S["vA"]["id"]


def test_od02_an_interrupted_reopen_is_reported_and_finished_by_the_sweep_once(c, monkeypatch):
    o = _paid(c)
    total = o["total_paise"]
    cover = _open(c, o, total, f"cover-crash:{o['id']}")
    _cancel(c, o)

    def boom(p, **k):
        if p == "reopen_before_case":
            raise Crash(p)
    monkeypatch.setattr(returns_routes, "_fault", boom)
    r = _writeoff(c, cover["id"])
    assert r.status_code == 200 and r.json()["result"]["reopened"] == 0      # the write-off stands; the re-open is deferred
    assert _reopened(c, o["id"]) == [] and _case(c, cover["id"])["outcome"] == "no_refund"
    # reconciliation is a dry run: it reports the money owed again and writes nothing
    from fingerprint_util import db_fingerprint
    before = _run(c, lambda: db_fingerprint(db))
    assert _refunds_recon(c)["obligations_to_reopen"] >= 1
    assert _run(c, lambda: db_fingerprint(db)) == before
    with pytest.raises(Crash):
        _run(c, lambda: returns_routes.reopen_covered_obligations(o["id"]))
    monkeypatch.setattr(returns_routes, "_fault", lambda p, **k: None)
    _sweep(c), _sweep(c)
    again = _reopened(c, o["id"])
    assert len(again) == 1 and again[0]["amount_paise"] == total
    assert _refunds_recon(c)["obligations_to_reopen"] == 0
    promised, cap = _promised(c, o["id"])
    assert promised == cap == total


def test_od02_a_cover_closed_before_the_coverage_was_recorded_is_still_reopened(c):
    # race: the covering case is written off between the obligation's read of the open cases and its coverage record - the
    # record then names an already-closed case; the sweep (and the next write-off) re-open it from the record
    o = _paid(c)
    total = o["total_paise"]
    cover = _open(c, o, total, f"cover-race:{o['id']}")
    _cancel(c, o)
    assert _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"refund_coverage.0.processed": [], "refund_coverage.0.done": False}}))
    _run(c, lambda: db.refund_cases.update_one({"id": cover["id"]}, {"$set": {"status": "resolved", "outcome": "no_refund"}}))
    _sweep(c)
    again = _reopened(c, o["id"])
    assert len(again) == 1 and again[0]["amount_paise"] == total


# ======================================================================== independent review of this batch (findings 1-7)
def test_review1_a_lowered_case_shows_its_reduction_and_a_write_off_reopens_what_it_covered(c):
    o = _paid(c)
    total = o["total_paise"]
    cover = _open(c, o, total, f"cover-low:{o['id']}")
    _cancel(c, o)
    # owner-approved P03DC-OD-01: support can no longer lower; a finance admin requests the reduction to 1 paisa and a different
    # one approves it. It is kept, audited with both amounts and both people, and shown
    assert _act(c, cover["id"], "support", "initiate", method="upi", amount=0.01).status_code == 403
    r = _act(c, cover["id"], "fin", "reduce", amount=0.01, note="Customer agreed to keep the goods")
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"
    assert _approve(c, r.json()["approval"]["id"], "fin2").status_code == 200
    got = _case(c, cover["id"])
    assert got["amount_paise"] == 1 and got["original_amount_paise"] == total
    ch = got["amount_changes"][0]
    assert ch["from"] == total and ch["to"] == 1 and ch["requested_by"] == S["fin"]["id"] and ch["approved_by"] == S["fin2"]["id"]
    a = _audits(c, "refund_case_reduce", cover["id"])
    assert a[-1]["old_value"]["amount_paise"] == total and a[-1]["new_value"]["amount_paise"] == 1
    assert _act(c, cover["id"], "support", "initiate", method="upi").status_code == 200       # started at the approved amount
    assert _act(c, cover["id"], "fin", "fail", note="Customer bank rejected it").status_code == 200
    aid = _request_writeoff(c, cover["id"])
    assert _approval(c, aid)["summary"]["original_amount"] == total / 100            # the approver sees what was cut
    assert _approve(c, aid, "fin2").status_code == 200
    again = _reopened(c, o["id"])
    assert len(again) == 1 and again[0]["amount_paise"] == total                     # the whole covered amount, not 1 paisa


def test_review2_a_write_off_requested_before_the_refund_was_started_is_not_applied_after(c):
    o = _paid(c)
    case = _open(c, o, 25000, f"wo-started:{o['id']}")
    aid = _request_writeoff(c, case["id"])
    assert _act(c, case["id"], "adm", "initiate", method="bank_transfer").status_code == 200      # paid out, not yet confirmed
    assert _approve(c, aid, "fin2").status_code == 409 and _approval(c, aid)["status"] == "failed"
    assert _case(c, case["id"])["status"] == "initiated"
    assert _act(c, case["id"], "fin2", "confirm", reference="UTR-DC-STARTED", confirmation_type="manual_reconciliation",
                note="Bank statement checked: refund sent").status_code == 200                 # can still be booked
    # a confirmation claimed after the request also stops it
    case2 = _open(c, o, 10000, f"wo-claim:{o['id']}")
    assert _act(c, case2["id"], "adm", "initiate", method="upi").status_code == 200
    aid2 = _request_writeoff(c, case2["id"])
    _run(c, lambda: db.refund_cases.update_one({"id": case2["id"]}, {"$set": {"confirming_reference": "UTR-IN-FLIGHT",
                                                                              "confirming_by": S["fin2"]["id"], "confirming_at": now_iso()}}))
    assert _approve(c, aid2, "sup").status_code == 409
    assert _case(c, case2["id"])["status"] == "initiated" and _case(c, case2["id"])["confirming_reference"] == "UTR-IN-FLIGHT"


def test_review3_a_written_off_reopened_late_payment_obligation_stays_written_off(c):
    o = _paid(c)
    total = o["total_paise"]
    cover = _open(c, o, total, f"cover-late:{o['id']}")
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"status": "cancelled", "needs_refund": True,
                                                                    "needs_refund_reason": "paid_after_cancellation"}}))
    _sweep(c)
    assert not [x for x in _cases(c, o["id"]) if x["source_key"] == f"late:{o['id']}"]      # covered (unchanged rule)
    assert _writeoff(c, cover["id"]).status_code == 200
    again = _reopened(c, o["id"])
    assert len(again) == 1 and again[0]["kind"] == "late_payment" and again[0]["amount_paise"] == total
    assert _writeoff(c, again[0]["id"], maker="fin2", checker="sup").status_code == 200    # a deliberate two-person decision
    _sweep(c), _sweep(c)
    live = [x for x in _cases(c, o["id"]) if x["status"] in returns_routes.OPEN_CASE_STATES]
    assert live == [] and not [x for x in _cases(c, o["id"]) if x["source_key"] == f"late:{o['id']}"]


def test_review4_concurrent_reopens_of_one_obligation_never_exceed_what_was_covered(c):
    o = _paid(c, two=True)
    total = o["total_paise"]
    lines_a = returns_routes._lines_refund_paise(o, S["vA"]["id"])
    a = _open(c, o, total // 2, f"cov-a:{o['id']}")
    b = _open(c, o, total - total // 2, f"cov-b:{o['id']}")
    _run(c, lambda: returns_routes.settle_vendor_rejection(o["id"], S["vA"]["id"]))
    entry = next(e for e in _get(c, o["id"])["refund_coverage"] if e["key"].startswith("vreject:"))
    assert entry["covered_paise"] == lines_a and sorted(entry["covering"]) == sorted([a["id"], b["id"]])
    # both covering cases end without a refund at the same moment; several re-open runs race
    _run(c, lambda: db.refund_cases.update_many({"id": {"$in": [a["id"], b["id"]]}}, {"$set": {"status": "resolved", "outcome": "no_refund"}}))
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda _: _run(c, lambda: returns_routes.reopen_covered_obligations(o["id"])), range(4)))
    _sweep(c)
    again = _reopened(c, o["id"])
    assert sum(x["amount_paise"] for x in again) == lines_a, [(x["source_key"], x["amount_paise"]) for x in again]


def test_review5_an_approval_whose_write_off_was_applied_is_never_marked_failed(c, monkeypatch):
    from fastapi import HTTPException
    o = _paid(c)
    case = _open(c, o, 15000, f"wo-409:{o['id']}")
    aid = _request_writeoff(c, case["id"])
    real = returns_routes.sync_refund_holds
    state = {"n": 0}

    async def refuse_once(order_id, dry_run=False):
        if not dry_run and state["n"] == 0 and (await db.refund_cases.find_one({"id": case["id"]}))["status"] == "resolved":
            state["n"] += 1
            raise HTTPException(status_code=409, detail="Refunds on this order are changing right now. Please try again.")
        return await real(order_id, dry_run=dry_run)
    monkeypatch.setattr(returns_routes, "sync_refund_holds", refuse_once)
    assert _approve(c, aid, "fin2").status_code == 503
    monkeypatch.setattr(returns_routes, "sync_refund_holds", real)
    assert _approval(c, aid)["status"] == "approving" and _case(c, case["id"])["status"] == "resolved"
    _run(c, lambda: db.financial_approvals.update_one({"_id": aid}, {"$set": {"decided_at": OLD}}))
    assert _approve(c, aid, "sup").status_code == 200 and _approval(c, aid)["status"] == "approved" and _holds(c, o["id"]) == []


def test_review6_a_duplicate_refund_interrupted_before_its_audit_record_is_audited_once(c, monkeypatch):
    o = _paid(c)
    _run(c, lambda: db.orders.update_one({"id": o["id"]}, {"$set": {"duplicate_payments": [
        {"session_id": "cs_dupaud", "amount": 50.0, "status": "refund_due", "at": now_iso()}]}}))
    r = c.post(f"/api/admin/payments/duplicates/{o['id']}/refunded", json={"session_id": "cs_dupaud", "reference": "RFND-GW-AUD1"},
               headers=_hdr("fin"))
    aid = r.json()["approval"]["id"]
    real = shop_routes.log_audit

    async def crash(*a, **k):
        if a[1] == "duplicate_payment_refunded":
            raise Crash("before audit")
        return await real(*a, **k)
    monkeypatch.setattr(shop_routes, "log_audit", crash)
    assert _approve(c, aid, "fin2").status_code == 503
    monkeypatch.setattr(shop_routes, "log_audit", real)
    assert _get(c, o["id"])["duplicate_payments"][0]["status"] == "refunded"
    _run(c, lambda: db.financial_approvals.update_one({"_id": aid}, {"$set": {"decided_at": OLD}}))
    assert _approve(c, aid, "sup").status_code == 200
    assert len([x for x in _audits(c, "duplicate_payment_refunded") if x["entity_id"] == o["id"]]) == 1


def test_review7_saving_other_settings_never_rewrites_the_return_window(c, monkeypatch):
    import admin_routes
    w = _stored_settings(c)["return_window_days"]
    stale = dict(_stored_settings(c))
    assert _settings(c, "sup", return_window_days=w + 4, return_window_reason="Owner approved a longer hold").status_code == 200
    real = admin_routes.get_settings

    async def stale_read():
        return dict(stale)                   # the finance admin's request read the settings before the super admin's change
    monkeypatch.setattr(admin_routes, "get_settings", stale_read)
    # Phase 5: a finance admin can no longer change cod_fee; she saves a non-money setting with the stale window in the form
    assert _settings(c, "fin", return_window_days=w, company_phone="0201234567").status_code == 200
    monkeypatch.setattr(admin_routes, "get_settings", real)
    st = _stored_settings(c)
    assert st["return_window_days"] == w + 4 and st["company_phone"] == "0201234567"
    assert _settings(c, "sup", return_window_days=w, return_window_reason="Back to the previous hold").status_code == 200
