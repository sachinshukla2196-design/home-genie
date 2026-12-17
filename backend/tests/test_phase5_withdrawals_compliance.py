"""Phase 5 (instruction sections 8 and 9) - HomeGenie withdrawals and compliance suspension.

  * Rejection reason is mandatory and visible to the HomeGenie (stored, shown in her list, sent in the notification).
  * A payout marked paid that the bank returns is marked FAILED: the amount returns to her available balance EXACTLY ONCE (retries,
    concurrent clicks), with a ledger row, and the wallet still reconciles to its ledger.
  * Maker-checker is unchanged: the approver cannot mark paid.
  * Compliance suspension: an admin (admin / super_admin only) suspends with a reason and evidence. Links keep working; withdrawals,
    finance approval/payment of an open request and reward redemption are refused. Only an admin reactivates, with a resolution.
    With BOTH suspension types, both must clear. History is append-only and the internal reason/evidence never reach the member.

Throwaway database on the isolated test MongoDB. Run on its own: `pytest tests/test_phase5_withdrawals_compliance.py -n 0`.
"""
import asyncio
import os

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME_P5W", "homegenies_p5_withdrawals_test"), "JWT_SECRET": "p5w-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import wallet_reconcile  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id, add_wallet_transaction  # noqa: E402

S = {}
QUALIFIED = {"order_id": "earlier", "status": "confirmed", "kind": "first", "benefit": True}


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
            import db_indexes
            await db_indexes.apply()
            people = [("sup", "super_admin", "green", None), ("adm", "admin", "green", None), ("fin1", "accounts_admin", "green", None),
                      ("fin2", "accounts_admin", "green", None), ("support", "support_admin", "green", None)]
            people += [(f"hg{i}", "distributor", "green", QUALIFIED) for i in range(1, 8)]
            for key, role, status, q in people:
                u = {"id": new_id(), "distributor_id": "P5W" + key.upper(), "full_name": f"{key} Person", "mobile": f"9300099{len(S):03d}",
                     "email": f"{key}@example.test", "password_hash": hash_password("Pass-1234x"), "role": role, "status": status,
                     "account_status": "active", "created_at": now_iso(), "updated_at": now_iso(), **({"hg_qualification": q} if q else {})}
                await db.users.insert_one(dict(u))
                S[key] = u
                if role == "distributor":
                    await db.kyc_records.insert_one({"id": new_id(), "user_id": u["id"], "status": "verified", "created_at": now_iso()})
                    await add_wallet_transaction(u["id"], "MANUAL_ADMIN_CREDIT", 1000.0, "CREDITED", reference="seed",
                                                 description="test funding")
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


def _wallet(c, key):
    return _run(c, lambda: db.wallets.find_one({"user_id": S[key]["id"]}, {"_id": 0}))


def _request(c, key, amount):
    r = c.post("/api/withdrawals", json={"amount": amount, "request_key": new_id()}, headers=_hdr(key))
    return r


def _review(c, who, wd_id, action, note="", ref=None):
    body = {"action": action, "note": note}
    if ref:
        body["payout_reference"] = ref
    return c.put(f"/api/admin/withdrawals/{wd_id}", json=body, headers=_hdr(who))


def _reconciles(c, key):
    out = _run(c, lambda: wallet_reconcile.reconcile(S[key]["id"]))
    return out["wallets_checked"] == 1 and out["discrepancies"] == []


def _notes(c, key):
    return _run(c, lambda: db.notifications.find({"user_id": S[key]["id"]}, {"_id": 0}).to_list(None))


# ====================================================================== rejection reason
def test_rejection_needs_a_reason_the_homegenie_sees_and_returns_the_amount_once(c):
    r = _request(c, "hg1", 250)
    assert r.status_code == 200, r.text
    wd = r.json()
    assert _wallet(c, "hg1")["available_balance_paise"] == 75_000
    for note in ("", "   ", "too short"):
        resp = _review(c, "fin1", wd["id"], "reject", note)
        assert resp.status_code == 422 and "reason" in resp.text.lower()
    assert _wallet(c, "hg1")["available_balance_paise"] == 75_000                 # nothing moved on a refused reject
    reason = "Bank account name does not match the KYC name"
    assert _review(c, "fin1", wd["id"], "reject", reason).json()["status"] == "rejected"
    assert _review(c, "fin2", wd["id"], "reject", reason).status_code in (200, 400)  # a second reject never returns money twice
    assert _wallet(c, "hg1")["available_balance_paise"] == 100_000
    mine = c.get("/api/withdrawals", headers=_hdr("hg1")).json()
    row = next(x for x in mine if x["id"] == wd["id"])
    assert row["status"] == "rejected" and row["rejection_reason"] == reason
    assert any(reason in n.get("message", "") for n in _notes(c, "hg1"))
    assert _reconciles(c, "hg1")


# ====================================================================== failed payout
def _paid(c, key, amount, ref):
    wd = _request(c, key, amount).json()
    assert _review(c, "fin1", wd["id"], "approve").status_code == 200
    assert _review(c, "fin1", wd["id"], "mark_paid", ref=ref).status_code == 403      # maker-checker: the approver cannot pay
    r = _review(c, "fin2", wd["id"], "mark_paid", ref=ref)
    assert r.status_code == 200 and r.json()["status"] == "paid", r.text
    return wd


def test_a_failed_payout_restores_the_amount_exactly_once_and_the_wallet_still_reconciles(c):
    wd = _paid(c, "hg2", 400, "UTR-P5-0001")
    w = _wallet(c, "hg2")
    assert (w["available_balance_paise"], w["total_withdrawn_paise"]) == (60_000, 40_000)
    assert _reconciles(c, "hg2")
    assert _review(c, "fin1", wd["id"], "mark_failed", "short").status_code == 422       # reason mandatory
    reason = "Bank returned the transfer: account closed"
    r = _review(c, "fin1", wd["id"], "mark_failed", reason)
    assert r.status_code == 200 and r.json()["status"] == "payout_failed", r.text
    again = _review(c, "fin2", wd["id"], "mark_failed", reason)
    assert again.status_code == 200 and again.json().get("already") is True
    w = _wallet(c, "hg2")
    assert (w["available_balance_paise"], w["total_withdrawn_paise"]) == (100_000, 0)
    rows = _run(c, lambda: db.wallet_transactions.find({"op_key": f"withdrawal_failed:{wd['id']}"}, {"_id": 0}).to_list(None))
    assert len(rows) == 1 and rows[0]["status"] == "FAILED" and rows[0]["amount_paise"] == 40_000
    assert _reconciles(c, "hg2")
    mine = next(x for x in c.get("/api/withdrawals", headers=_hdr("hg2")).json() if x["id"] == wd["id"])
    assert mine["status"] == "payout_failed" and mine["failure_reason"] == reason and mine["payout_reference"] == "UTR-P5-0001"
    # a failed payout cannot then be rejected or paid again
    assert _review(c, "fin1", wd["id"], "reject", "Trying to reject after failure").status_code == 400
    assert _review(c, "fin2", wd["id"], "mark_paid", ref="UTR-P5-0002").status_code in (400, 409)
    assert _wallet(c, "hg2")["available_balance_paise"] == 100_000
    # she can request again, and the money is withdrawable once more
    assert _request(c, "hg2", 1000).status_code == 200


def test_concurrent_failed_payout_clicks_restore_once(c):
    wd = _paid(c, "hg3", 300, "UTR-P5-0003")
    import admin_routes

    async def both():
        fin = await db.users.find_one({"id": S["fin1"]["id"]}, {"_id": 0})
        wr = await db.withdrawal_requests.find_one({"id": wd["id"]}, {"_id": 0})
        return await asyncio.gather(*[admin_routes._mark_payout_failed(dict(wr), "Bank returned the transfer twice", fin, None, "₹")
                                      for _ in range(4)], return_exceptions=True)
    _run(c, both)
    assert _wallet(c, "hg3")["available_balance_paise"] == 100_000
    assert _run(c, lambda: db.wallet_transactions.count_documents({"op_key": f"withdrawal_failed:{wd['id']}"})) == 1
    assert _reconciles(c, "hg3")


def test_only_a_paid_withdrawal_can_fail(c):
    wd = _request(c, "hg4", 100).json()
    assert _review(c, "fin1", wd["id"], "mark_failed", "Bank returned the transfer").status_code == 409
    assert _review(c, "fin1", wd["id"], "approve").status_code == 200
    assert _review(c, "fin1", wd["id"], "mark_failed", "Bank returned the transfer").status_code == 409


# ====================================================================== compliance suspension
def _suspend(c, who, key, reason="Suspected self-dealing on several orders", evidence=("ORD000123", "Finding F-7")):
    return c.post(f"/api/admin/homegenies/{S[key]['id']}/compliance-suspension", json={"reason": reason, "evidence": list(evidence)},
                  headers=_hdr(who))


def _reactivate(c, who, key, resolution="Reviewed: orders were genuine customer orders"):
    return c.post(f"/api/admin/homegenies/{S[key]['id']}/compliance-reactivation", json={"resolution": resolution}, headers=_hdr(who))


def test_only_admins_suspend_and_reason_and_evidence_are_mandatory(c):
    for who in ("fin1", "support", "hg5"):
        assert _suspend(c, who, "hg6").status_code == 403
    assert _suspend(c, "adm", "hg6", reason="short").status_code == 422
    assert _suspend(c, "adm", "hg6", evidence=()).status_code == 422
    assert _run(c, lambda: db.hg_suspension_history.count_documents({"user_id": S["hg6"]["id"]})) == 0


def test_compliance_suspension_holds_money_but_keeps_sharing_and_only_an_admin_reactivates(c):
    open_wd = _request(c, "hg5", 100).json()               # requested BEFORE the suspension
    assert _suspend(c, "adm", "hg5").status_code == 200
    assert _suspend(c, "sup", "hg5").status_code == 409     # already suspended
    # money out is blocked: new request, approving / paying the open one, reward redemption
    r = _request(c, "hg5", 50)
    assert r.status_code == 403 and "compliance review" in r.text
    assert _review(c, "fin1", open_wd["id"], "approve").status_code == 409
    _run(c, lambda: db.business_settings.update_one({"id": "business_settings"}, {"$set": {"rewards_redemption_enabled": True}}))
    red = c.post("/api/rewards/redeem", json={"item_id": "any", "idempotency_key": new_id()}, headers=_hdr("hg5"))
    assert red.status_code == 403 and "compliance review" in red.text, red.text     # refused for the suspension, before the item
    cat = c.get("/api/rewards/catalogue", headers=_hdr("hg5")).json()               # and the catalogue says so up front
    assert cat["can_redeem"] is False and cat["paused"] == {"compliance": True, "purchase": False}
    assert "reason" not in str(cat["paused"]) and "evidence" not in str(cat["paused"])
    # rejecting the open request is still allowed (it returns her money to available)
    assert _review(c, "fin1", open_wd["id"], "reject", "Held during the compliance review").json()["status"] == "rejected"
    # sharing continues: she is still a qualified HG, links still work
    st = c.get("/api/me/homegenie-activation", headers=_hdr("hg5")).json()
    assert st["can_share"] is True and st["can_withdraw"] is False and st["compliance_suspended"] is True
    # the member never sees the internal reason / evidence / acting admin
    me = c.get("/api/auth/me", headers=_hdr("hg5")).json()
    assert set(me["hg_suspensions"]["compliance"]) == {"since"}
    assert "self-dealing" not in str(me) and "self-dealing" not in str(st)
    # support admins do not see the evidence either; admins do
    sup_view = next(u for u in c.get("/api/admin/users", headers=_hdr("support")).json() if u["id"] == S["hg5"]["id"])
    assert set(sup_view["hg_suspensions"]["compliance"]) == {"since"}
    adm_view = next(u for u in c.get("/api/admin/users", headers=_hdr("adm")).json() if u["id"] == S["hg5"]["id"])
    assert adm_view["hg_suspensions"]["compliance"]["evidence"] == ["ORD000123", "Finding F-7"]
    # only an admin reactivates, with a resolution
    assert _reactivate(c, "fin1", "hg5").status_code == 403
    assert _reactivate(c, "adm", "hg5", resolution="ok").status_code == 422
    assert _reactivate(c, "sup", "hg5").json() == {"ok": True, "purchase_suspension_remains": False}
    assert _reactivate(c, "sup", "hg5").status_code == 409
    assert _request(c, "hg5", 50).status_code == 200
    hist = c.get(f"/api/admin/homegenies/{S['hg5']['id']}/suspension-history", headers=_hdr("adm")).json()["history"]
    assert [h["event"] for h in hist] == ["compliance_suspended", "compliance_reactivated"]
    assert hist[0]["reason"] and hist[0]["evidence"] and hist[0]["actor"] == S["adm"]["id"]
    assert hist[1]["resolution"].startswith("Reviewed") and hist[1]["actor"] == S["sup"]["id"]
    assert c.get(f"/api/admin/homegenies/{S['hg5']['id']}/suspension-history", headers=_hdr("support")).status_code == 403


def test_with_both_suspensions_both_must_clear(c):
    _run(c, lambda: db.users.update_one({"id": S["hg7"]["id"]},
                                        {"$set": {"hg_suspensions.purchase": {"since": now_iso(), "order_id": "o-returned"}}}))
    assert _suspend(c, "adm", "hg7").status_code == 200
    r = _request(c, "hg7", 10)
    assert r.status_code == 403 and "refunded" in r.text and "compliance review" in r.text
    assert _reactivate(c, "adm", "hg7").json()["purchase_suspension_remains"] is True
    r = _request(c, "hg7", 10)
    assert r.status_code == 403 and "refunded" in r.text and "compliance" not in r.text
    assert c.get("/api/me/homegenie-activation", headers=_hdr("hg7")).json()["state"] == "purchase_suspended"
