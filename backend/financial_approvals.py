"""Decision 4 (2026-11-20): maker-checker for controlled financial exceptions.

A controlled action (a manual points credit to a member's wallet, a manual vendor-ledger adjustment) is first REQUESTED by one
finance administrator (the maker). Nothing moves until a DIFFERENT finance administrator (the checker) approves it; only
then is the original, idempotent operation executed. A request can be rejected with a reason. The same person can never
create and approve the same action — enforced here, in the backend, not in the screen.

Requests are keyed by their idempotency key, so a retried or double-clicked request never creates a second approval.
Approval is a compare-and-set (pending -> approving), so two checkers clicking together execute the action once.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from core import create_notification, db, log_audit, now_iso, require_admin

logger = logging.getLogger("homegenies")
STALE_APPROVING = timedelta(minutes=5)

router = APIRouter(prefix="/api/admin/finance/approvals", tags=["finance-approvals"])

FINANCE_ROLES = ("super_admin", "accounts_admin")
KINDS = {"wallet_credit": "Manual wallet credit", "vendor_adjustment": "Vendor ledger adjustment",
         # OWNER-APPROVED P0-02 (Programme 03 closeout): actions that reduce or remove a financial obligation need a second person
         "refund_writeoff": "Close refund case without refund (write-off)",
         # OWNER-APPROVED P03DC-OD-01: lowering what a customer is owed is a partial write-off and needs a second person too
         "refund_reduction": "Lower a refund amount (partial write-off)",
         "duplicate_refund": "Duplicate payment marked refunded"}


# Phase 5 (instruction section 12): "Manual financial adjustments require documented reason, supporting evidence and Super Admin
# approval." The checker of these kinds must be a Super Admin (the maker may be any finance admin, and is never the checker).
# Refund write-offs / reductions / duplicate refunds keep the owner's decisions P0-02 and P03DC-OD-01 (a second finance admin).
SUPER_ADMIN_CHECK_KINDS = ("wallet_credit", "vendor_adjustment")


def require_finance_admin(admin: dict = Depends(require_admin)) -> dict:
    if admin.get("role") not in FINANCE_ROLES:
        raise HTTPException(status_code=403, detail="Finance access required.")
    return admin


def _public(a: dict) -> dict:
    out = {k: a.get(k) for k in ("id", "kind", "label", "status", "summary", "reason", "evidence", "maker_id", "maker_role", "created_at",
                                 "checker_id", "decided_at", "decision_note", "result", "target")}
    out["checker_roles"] = ["super_admin"] if a.get("kind") in SUPER_ADMIN_CHECK_KINDS else list(FINANCE_ROLES)
    return out


async def submit(kind: str, key: str, payload: dict, maker: dict, reason: str, request: Optional[Request], summary: dict,
                 target: Optional[str] = None, evidence: Optional[str] = None) -> dict:
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail="Unknown controlled action.")
    aid = f"{kind}:{key}"
    existing = await db.financial_approvals.find_one({"_id": aid})
    if existing:
        if existing.get("payload") != payload:
            raise HTTPException(status_code=409, detail="This request key was already used for a different request.")
        return {"status": existing["status"], "approval": _public(existing), "already": True}
    doc = {"_id": aid, "id": aid, "kind": kind, "label": KINDS[kind], "status": "pending", "payload": payload, "summary": summary,
           "reason": (reason or "").strip(), "maker_id": maker["id"], "maker_role": maker.get("role"), "created_at": now_iso(),
           **({"target": target} if target else {}), **({"evidence": evidence.strip()} if evidence else {})}
    try:
        await db.financial_approvals.insert_one(doc)
    except Exception:                                     # a concurrent duplicate submission: report the stored one
        existing = await db.financial_approvals.find_one({"_id": aid})
        return {"status": existing["status"], "approval": _public(existing), "already": True}
    await log_audit(maker, "financial_action_requested", kind, aid, new_value={"summary": summary, "reason": doc["reason"]}, request=request)
    who = "A Super Admin" if kind in SUPER_ADMIN_CHECK_KINDS else "A different finance administrator"
    return {"status": "pending_approval", "approval": _public(doc),
            "message": f"Request recorded. {who} must approve it before anything moves."}


async def submit_for_target(kind: str, target: str, payload: dict, maker: dict, reason: str, request: Optional[Request],
                            summary: dict) -> dict:
    """P0-02: one open request per thing acted on (`target`, e.g. a refund case). A request still waiting is returned as it is
    (a double click or a second admin never makes a second one); after a rejected or failed one, a new request may be made -
    its key is numbered from the earlier requests for the same target, so the stored decisions are never overwritten."""
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail="Unknown controlled action.")
    waiting = await db.financial_approvals.find_one({"kind": kind, "target": target, "status": {"$in": ["pending", "approving"]}})
    if waiting:
        return {"status": "pending_approval", "approval": _public(waiting), "already": True,
                "message": "This is already waiting for a different finance administrator to approve it."}
    # P03DC-OD-01 review: numbered from the CLOSED requests only, so two requests racing past the check above get the SAME key and
    # the unique _id admits one (numbering from all requests let a racer that counted after the other's insert open a second one)
    n = await db.financial_approvals.count_documents({"kind": kind, "target": target, "status": {"$nin": ["pending", "approving"]}})
    out = await submit(kind, f"{target}:{n}", payload, maker, reason, request, summary, target=target)
    if out.get("already") and out["status"] in ("pending", "approving"):
        out = {**out, "status": "pending_approval",
               "message": "This is already waiting for a different finance administrator to approve it."}
    return out


async def _execute(a: dict, checker: dict, request: Optional[Request]) -> dict:
    p = a["payload"]
    if a["kind"] == "refund_writeoff":
        from returns_routes import execute_writeoff
        return await execute_writeoff(a, checker, request)
    if a["kind"] == "refund_reduction":
        from returns_routes import execute_reduction
        return await execute_reduction(a, checker, request)
    if a["kind"] == "duplicate_refund":
        from shop_routes import execute_duplicate_refund
        return await execute_duplicate_refund(a, checker, request)
    if a["kind"] == "wallet_credit":
        from admin_routes import WalletCreditBody, apply_wallet_credit
        return await apply_wallet_credit(WalletCreditBody(**p), request, checker)
    from finance_routes import AdjustmentIn, apply_vendor_adjustment
    body = AdjustmentIn(**{k: p[k] for k in ("amount", "reason", "idempotency_key", "reverses")})
    out = await apply_vendor_adjustment(p["vendor_id"], body, request, checker)
    return {"entry_id": out["entry"]["id"], "created": out["created"]}


TRANSIENT_STATUSES = (429, 503, 504)      # P03-A07: refusals that may succeed on a retry (a 409 here is a permanent key conflict)


async def _effect_started(a: dict) -> bool:
    """Has any part of this request's money effect been written (its keyed ledger row)? Such a request is never put back to
    `pending` (where it could be rejected): it stays `approving` and is finished by approving it again (03-F audit #3)."""
    p = a.get("payload") or {}
    if a["kind"] == "refund_writeoff":
        return bool(await db.refund_cases.find_one({"id": p.get("case_id"), "writeoff.approval_id": a["id"]}, {"_id": 1}))
    if a["kind"] == "refund_reduction":
        return bool(await db.refund_cases.find_one({"id": p.get("case_id"), "amount_changes.approval_id": a["id"]}, {"_id": 1}))
    if a["kind"] == "duplicate_refund":
        return bool(await db.orders.find_one({"id": p.get("order_id"), "duplicate_payments": {"$elemMatch": {
            "session_id": p.get("session_id"), "approval_id": a["id"]}}}, {"_id": 1}))
    if a["kind"] == "wallet_credit":
        return bool(p.get("request_id")) and bool(await db.wallet_transactions.find_one({"op_key": f"admin_credit:{p['request_id']}"}, {"_id": 1}))
    return bool(p.get("idempotency_key")) and bool(await db.vendor_ledger.find_one(
        {"source_key": f"adj:{p.get('vendor_id')}:{p['idempotency_key']}"}, {"_id": 1}))


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=300)


@router.get("")
async def list_approvals(status: str = "pending", admin: dict = Depends(require_finance_admin)):
    # "pending" also lists requests stuck in "approving" (an approval interrupted mid-way), so they can be finished (C-18).
    q = {"status": {"$in": ["pending", "approving"]}} if status == "pending" else {"status": status}
    rows = await db.financial_approvals.find(q, {"_id": 0, "payload": 0}).sort("created_at", -1).to_list(200)
    return [_public(r) for r in rows]


@router.post("/{approval_id}/approve")
async def approve(approval_id: str, body: DecisionIn, request: Request, admin: dict = Depends(require_finance_admin)):
    a = await db.financial_approvals.find_one({"_id": approval_id})
    if not a:
        raise HTTPException(status_code=404, detail="Request not found.")
    if a["maker_id"] == admin["id"]:
        raise HTTPException(status_code=403, detail="You requested this action, so a different finance administrator must approve it.")
    if a.get("kind") in SUPER_ADMIN_CHECK_KINDS and admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="A manual financial adjustment must be approved by a Super Admin.")
    # Batch 12 (audit C-18): an approval interrupted after its claim (crash, timeout) stayed "approving" for ever. Once the claim
    # is older than STALE_APPROVING, any finance admin other than the maker may take it over and finish it. A claim that is
    # still fresh is never taken (so concurrent clicks run the action once). Re-running an interrupted one is safe: both
    # executors are idempotent on the request's own key (request_id / idempotency_key).
    stale = (datetime.now(timezone.utc) - STALE_APPROVING).isoformat()
    claim = await db.financial_approvals.update_one(
        {"_id": approval_id, "$or": [{"status": "pending"}, {"status": "approving", "decided_at": {"$lt": stale}}]},
        {"$set": {"status": "approving", "checker_id": admin["id"], "decided_at": now_iso()}})
    if not claim.modified_count:
        raise HTTPException(status_code=409, detail=f"This request is already {a['status']}.")
    try:
        result = await _execute(a, admin, request)
    except HTTPException as e:
        if e.status_code in TRANSIENT_STATUSES and not await _effect_started(a):
            # Programme 03-F (P03-A07): a refusal caused by a passing state (protections not ready, rate limit, a timeout) is not a
            # decision against the request. It goes back to pending - with the error kept - so it can be approved again; both
            # executors are idempotent on the request's own key, so whatever already ran applies once. Only when nothing was written
            # yet; a partly applied request stays `approving` (below) so it can only be finished, never rejected.
            await db.financial_approvals.update_one({"_id": approval_id, "status": "approving", "checker_id": admin["id"]},
                                                    {"$set": {"status": "pending", "last_error": {"code": e.status_code, "detail": str(e.detail),
                                                                                                "at": now_iso()}},
                                                     "$inc": {"attempts": 1}})
            raise HTTPException(status_code=e.status_code, detail=f"{e.detail} The request is still pending; approve it again to retry.")
        if e.status_code in TRANSIENT_STATUSES:            # partly applied: keep `approving`; the stale takeover finishes it
            logger.warning("financial approval %s refused (%s) after its effect started; it stays 'approving'", approval_id, e.status_code)
            raise HTTPException(status_code=503, detail="The approval was interrupted after it started. Approve it again in a few minutes "
                                                        "to finish it; it will apply once.")
        if await _effect_started(a):
            # 03 decision close-out review #5: part of the effect is already written (e.g. the case is written off and the step after
            # it was refused): never `failed` - it stays `approving` and is finished by approving it again (applies once)
            logger.warning("financial approval %s refused (%s) after its effect started; it stays 'approving'", approval_id, e.status_code)
            raise HTTPException(status_code=503, detail="The approval was interrupted after it started. Approve it again in a few minutes "
                                                        "to finish it; it will apply once.")
        await db.financial_approvals.update_one({"_id": approval_id}, {"$set": {"status": "failed", "result": {"error": str(e.detail)}}})
        raise
    except Exception:
        logger.exception("financial approval %s interrupted; it stays 'approving' and can be retried", approval_id)
        raise HTTPException(status_code=503, detail="The approval was interrupted. Approve it again in a few minutes to finish it; it will apply once.")
    result = {k: v for k, v in (result or {}).items() if k in ("message", "already", "amount", "distributor_id", "entry_id", "created",
                                                                 "case_id", "outcome", "reopened")}
    await db.financial_approvals.update_one({"_id": approval_id}, {"$set": {"status": "approved", "decision_note": body.note.strip(),
                                                                            "result": result}})
    await log_audit(admin, "financial_action_approved", a["kind"], approval_id,
                    new_value={"maker_id": a["maker_id"], "summary": a["summary"], "note": body.note.strip()}, request=request)
    return {"status": "approved", "result": result}


@router.post("/{approval_id}/reject")
async def reject(approval_id: str, body: DecisionIn, request: Request, admin: dict = Depends(require_finance_admin)):
    if len(body.note.strip()) < 5:
        raise HTTPException(status_code=400, detail="Give a reason (at least 5 characters).")
    a = await db.financial_approvals.find_one({"_id": approval_id})
    if not a:
        raise HTTPException(status_code=404, detail="Request not found.")
    r = await db.financial_approvals.update_one({"_id": approval_id, "status": "pending"},
                                                {"$set": {"status": "rejected", "checker_id": admin["id"], "decided_at": now_iso(),
                                                          "decision_note": body.note.strip()}})
    if not r.modified_count:
        raise HTTPException(status_code=409, detail=f"This request is already {a['status']}.")
    await log_audit(admin, "financial_action_rejected", a["kind"], approval_id, new_value={"note": body.note.strip()}, request=request)
    if a["maker_id"] != admin["id"]:
        await create_notification(a["maker_id"], "finance", "Request rejected", f"{a['label']} was rejected: {body.note.strip()}")
    return {"status": "rejected"}
