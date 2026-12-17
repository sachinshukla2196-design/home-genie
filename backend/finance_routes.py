"""Vendor finance: ledger, settlements, statements and COD reconciliation.

VENDORS can only READ their own ledger / settlements / COD records. They cannot create, approve or mark anything paid.
ADMINS (finance roles) manage policy, adjustments and settlements. Settlements stay disabled until an admin explicitly
activates the settlement policy; nothing here invents a commission, fee, deduction or schedule.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

import ledger as L
from core import db, now_iso, new_id, require_admin, log_audit, create_notification, next_sequence
from money import to_paise, paise_to_float, paise_of
from cod_rules import refuse_own_sale, parse_resolution, check_resolution_amount, write_guard, CLOSED_ORDER_STATUSES
from pagination import clamp_page, page_meta
from vendor_routes import require_approved_vendor

router = APIRouter(prefix="/api", tags=["finance"])

FINANCE_ROLES = {"super_admin", "accounts_admin"}
POLICY_ID = "settlement_policy"
DEFAULT_POLICY = {"id": POLICY_ID, "active": False, "version": 0, "require_dual_approval": False, "min_settlement_paise": 0,
                  "cod_overdue_days": 7, "notes": "", "updated_by": None, "updated_at": None}


async def require_finance(admin: dict = Depends(require_admin)) -> dict:
    if admin.get("role") not in FINANCE_ROLES:
        raise HTTPException(status_code=403, detail="Finance access required.")
    return admin


async def get_policy() -> dict:
    p = await db.finance_policy.find_one({"id": POLICY_ID}, {"_id": 0})
    return p or dict(DEFAULT_POLICY)


def _money_view(d: dict) -> dict:
    """Add rupee floats next to every *_paise field (display only)."""
    out = dict(d)
    for k, v in d.items():
        if k.endswith("_paise") and isinstance(v, int):
            out[k[:-6]] = paise_to_float(v)
    return out


# ================================================================== vendor (read-only)
@router.get("/vendor/finance/summary")
async def vendor_finance_summary(user: dict = Depends(require_approved_vendor)):
    vid = user["_vendor"]["id"]
    policy = await get_policy()
    return {"balances": _money_view(await L.balances(vid)),
            "policy": {"active": policy["active"], "version": policy["version"],
                       "message": None if policy["active"] else "Settlements start after HOME GENIES approves the settlement policy. "
                                                                 "Your sales and refunds are already recorded below."},
            "cod": await _cod_summary(vid, policy)}


@router.get("/vendor/finance/ledger")
async def vendor_ledger(type: Optional[str] = None, page: int = 1, page_size: int = 25, user: dict = Depends(require_approved_vendor)):
    if type and type not in L.TYPES:
        raise HTTPException(status_code=400, detail="Unknown entry type.")
    page, page_size = clamp_page(page, page_size)
    q = {"vendor_id": user["_vendor"]["id"], **({"type": type} if type else {})}
    total = await db.vendor_ledger.count_documents(q)
    rows = await db.vendor_ledger.find(q, {"_id": 0}).sort("posted_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    # Phase 5 demo finding: commission rows carry only the order id, so the vendor saw an internal id fragment. Show the order
    # number (read only; the ledger rows themselves are never changed).
    missing = list({r["order_id"] for r in rows if r.get("order_id") and not (r.get("meta") or {}).get("order_number")})
    numbers = {o["id"]: o.get("order_number") async for o in db.orders.find({"id": {"$in": missing}}, {"_id": 0, "id": 1, "order_number": 1})} \
        if missing else {}
    for r in rows:
        if r.get("order_id") in numbers and numbers[r["order_id"]]:
            r["meta"] = {**(r.get("meta") or {}), "order_number": numbers[r["order_id"]]}
    return {"items": [_money_view(r) for r in rows], **page_meta(total, page, page_size)}


@router.get("/vendor/finance/settlements")
async def vendor_settlements(page: int = 1, page_size: int = 25, user: dict = Depends(require_approved_vendor)):
    page, page_size = clamp_page(page, page_size)
    q = {"vendor_id": user["_vendor"]["id"]}
    total = await db.settlements.count_documents(q)
    rows = await db.settlements.find(q, {"_id": 0}).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    return {"items": [_vendor_settlement_view(r) for r in rows], **page_meta(total, page, page_size)}



def _vendor_settlement_view(s: dict) -> dict:
    """What a vendor may see of a payout: amounts, dates, status and reference. Not which admin created, approved or paid it."""
    v = _money_view(s)
    for k in ("created_by", "approved_by", "paid_by", "snapshot", "snapshot_digest"):     # P03: the snapshot is finance evidence
        v.pop(k, None)
    v["events"] = [{"status": e.get("status"), "at": e.get("at"), "note": e.get("note", "")} for e in (s.get("events") or [])]
    return v


STATEMENT_MAX_ROWS = 20000     # W4: a longer statement is refused (choose dates) instead of being silently cut at this row


@router.get("/vendor/finance/statement.csv")
async def vendor_statement(request: Request, date_from: Optional[str] = None, date_to: Optional[str] = None,
                           user: dict = Depends(require_approved_vendor)):
    """The vendor's own ledger as a CSV statement (exact amounts, one row per entry). Always this vendor only (the query is keyed by
    the vendor of the signed-in account); staff need `finance.export`. W4: audited, size-checked, every cell formula-safe."""
    from exports import audit_export, check_size, csv_response, csv_text, date_bounds, new_export_id
    eid, vid = new_export_id(), user["_vendor"]["id"]
    ctx = {"date_from": date_from, "date_to": date_to, "scope": f"vendor:{vid}"}
    dr = date_bounds(date_from, date_to)
    q = {"vendor_id": vid, **({"posted_at": dr} if dr else {})}
    await check_size(user, request, "vendor_statement", eid, await db.vendor_ledger.count_documents(q), STATEMENT_MAX_ROWS, **ctx)
    rows = await db.vendor_ledger.find(q, {"_id": 0}).sort("posted_at", 1).to_list(STATEMENT_MAX_ROWS)
    text = csv_text(["posted_at", "entry_id", "type", "order_id", "amount_inr", "amount_paise", "reason", "reverses"],
                    ([r["posted_at"], r["id"], r["type"], r.get("order_id") or "", f"{paise_to_float(r['amount_paise']):.2f}",
                      r["amount_paise"], r.get("reason", ""), r.get("reverses") or ""] for r in rows))
    await audit_export(user, request, "vendor_statement", eid, rows=len(rows), **ctx)
    return csv_response(text, "vendor-statement.csv", eid)


def _csv_safe(v: str) -> str:
    """Neutralise spreadsheet formula injection in exported text (W4: delegates to the single rule, exports.csv_cell)."""
    from exports import csv_cell
    return str(csv_cell(v or ""))


# ================================================================== COD reconciliation (vendor view)
def _days_since(iso: Optional[str]) -> int:
    try:
        return max((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).days, 0)
    except Exception:
        return 0


def _cod_state(o: dict, f: dict, overdue_days: int) -> dict:
    ps = o.get("payment_status")
    delivered_at = next((e["at"] for e in reversed(f.get("events", [])) if e.get("status") == "delivered"), None)
    if ps == "cod_discrepancy":
        state = "discrepancy"
    elif ps in ("paid", "partially_refunded", "refunded"):
        state = "collected"
    elif f.get("status") == "delivered":
        state = "delivered_awaiting_cash"
    elif f.get("status") in ("rejected", "cancelled", "returned_to_origin"):
        state = "not_applicable"
    else:
        state = "awaiting_delivery"
    waiting = _days_since(delivered_at) if state == "delivered_awaiting_cash" else 0
    return {"state": state, "days_waiting": waiting, "overdue": state == "delivered_awaiting_cash" and waiting >= overdue_days}


async def _cod_summary(vid: str, policy: dict) -> dict:
    orders = await db.orders.find({"payment_method": "cod", "fulfilments.vendor_id": vid, "needs_refund": {"$ne": True}},
                                  {"_id": 0}).sort("created_at", -1).to_list(2000)
    out = {"awaiting_delivery_paise": 0, "delivered_awaiting_cash_paise": 0, "overdue_paise": 0, "discrepancy_paise": 0,
           "collected_paise": 0, "overdue_days": policy.get("cod_overdue_days", 7)}
    for o in orders:
        f = next((x for x in o["fulfilments"] if x["vendor_id"] == vid), None)
        if not f:
            continue
        st = _cod_state(o, f, policy.get("cod_overdue_days", 7))
        amt = L.vendor_lines_paise(o, vid)
        key = {"awaiting_delivery": "awaiting_delivery_paise", "delivered_awaiting_cash": "delivered_awaiting_cash_paise",
               "discrepancy": "discrepancy_paise", "collected": "collected_paise"}.get(st["state"])
        if key:
            out[key] += amt
        if st["overdue"]:
            out["overdue_paise"] += amt
    return _money_view(out)


@router.get("/vendor/finance/cod")
async def vendor_cod(state: Optional[str] = None, page: int = 1, page_size: int = 25, user: dict = Depends(require_approved_vendor)):
    vid = user["_vendor"]["id"]
    policy = await get_policy()
    page, page_size = clamp_page(page, page_size)
    orders = await db.orders.find({"payment_method": "cod", "fulfilments.vendor_id": vid, "needs_refund": {"$ne": True}},
                                  {"_id": 0}).sort("created_at", -1).to_list(2000)
    rows = []
    for o in orders:
        f = next((x for x in o["fulfilments"] if x["vendor_id"] == vid), None)
        if not f:
            continue
        st = _cod_state(o, f, policy.get("cod_overdue_days", 7))
        if state and st["state"] != state:
            continue
        rows.append({"order_id": o["id"], "order_number": o.get("order_number"), "created_at": o.get("created_at"),
                     "amount_paise": L.vendor_lines_paise(o, vid), "amount": paise_to_float(L.vendor_lines_paise(o, vid)),
                     "fulfilment_status": f.get("status"), "payment_status": o.get("payment_status"),
                     "cod_discrepancy": o.get("cod_discrepancy"), **st})
    total = len(rows)
    return {"items": rows[(page - 1) * page_size: page * page_size], **page_meta(total, page, page_size), "summary": await _cod_summary(vid, policy)}


# ================================================================== admin: policy
class PolicyIn(BaseModel):
    active: bool
    require_dual_approval: bool = False
    min_settlement: float = Field(default=0, ge=0)
    cod_overdue_days: int = Field(default=7, ge=1, le=90)
    notes: str = Field(default="", max_length=500)


@router.get("/admin/finance/policy")
async def admin_get_policy(admin: dict = Depends(require_admin)):
    return await get_policy()


@router.put("/admin/finance/policy")
async def admin_set_policy(body: PolicyIn, request: Request, admin: dict = Depends(require_finance)):
    """Activating the policy is an explicit finance decision; it stays OFF by default."""
    old = await get_policy()
    new = {**old, "id": POLICY_ID, "active": body.active, "require_dual_approval": body.require_dual_approval,
           "min_settlement_paise": to_paise(body.min_settlement), "cod_overdue_days": body.cod_overdue_days, "notes": body.notes,
           "version": old.get("version", 0) + 1, "updated_by": admin["id"], "updated_at": now_iso()}
    await db.finance_policy.update_one({"id": POLICY_ID}, {"$set": new}, upsert=True)
    await log_audit(admin, "finance_policy_changed", "finance_policy", POLICY_ID,
                    old_value={k: old.get(k) for k in ("active", "version", "require_dual_approval", "min_settlement_paise")},
                    new_value={k: new[k] for k in ("active", "version", "require_dual_approval", "min_settlement_paise")}, request=request)
    return new


# ================================================================== admin: ledger, adjustments
@router.get("/admin/finance/vendors")
async def admin_vendor_balances(page: int = 1, page_size: int = 25, admin: dict = Depends(require_finance)):
    # Phase 5 need-to-know (instruction section 12): vendor balances, ledgers and settlements are finance data
    page, page_size = clamp_page(page, page_size)
    total = await db.vendors.count_documents({"status": {"$in": ["approved", "suspended"]}})
    vs = await db.vendors.find({"status": {"$in": ["approved", "suspended"]}}, {"_id": 0, "id": 1, "business_name": 1, "vendor_code": 1, "status": 1}) \
        .sort("business_name", 1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    return {"items": [{**v, "balances": _money_view(await L.balances(v["id"]))} for v in vs], **page_meta(total, page, page_size)}


@router.get("/admin/finance/vendors/{vendor_id}/ledger")
async def admin_vendor_ledger(vendor_id: str, page: int = 1, page_size: int = 25, admin: dict = Depends(require_finance)):
    # Phase 5 need-to-know (instruction section 12): vendor balances, ledgers and settlements are finance data
    page, page_size = clamp_page(page, page_size)
    q = {"vendor_id": vendor_id}
    total = await db.vendor_ledger.count_documents(q)
    rows = await db.vendor_ledger.find(q, {"_id": 0}).sort("posted_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    return {"items": [_money_view(r) for r in rows], "balances": _money_view(await L.balances(vendor_id)), **page_meta(total, page, page_size)}


class AdjustmentIn(BaseModel):
    amount: float                                   # rupees, signed, non-zero
    reason: str = Field(min_length=5, max_length=300)
    idempotency_key: Optional[str] = Field(default=None, max_length=80)
    reverses: Optional[str] = None                  # ledger entry id this corrects, if any
    evidence: Optional[str] = Field(default=None, max_length=500)   # Phase 5: supporting evidence, mandatory on request


@router.post("/admin/finance/vendors/{vendor_id}/adjustments")
async def admin_adjustment(vendor_id: str, body: AdjustmentIn, request: Request, admin: dict = Depends(require_finance)):
    """Decision 4 (maker-checker): an adjustment is only REQUESTED here; a different finance admin approves it."""
    if not await db.vendors.find_one({"id": vendor_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="Vendor not found.")
    if to_paise(body.amount) == 0:
        raise HTTPException(status_code=400, detail="Adjustment amount cannot be zero.")
    if len((body.evidence or "").strip()) < 3:
        raise HTTPException(status_code=422, detail="Add the supporting evidence (document, ticket or order reference, 3-500 characters).")
    if body.reverses and not await db.vendor_ledger.find_one({"id": body.reverses, "vendor_id": vendor_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="The entry to reverse was not found for this vendor.")
    from financial_approvals import submit
    key = body.idempotency_key or new_id()
    payload = {**body.model_dump(), "idempotency_key": key, "vendor_id": vendor_id}
    return await submit("vendor_adjustment", f"{vendor_id}:{key}", payload, admin, body.reason, request,
                        summary={"vendor_id": vendor_id, "amount": body.amount}, evidence=body.evidence.strip())


async def apply_vendor_adjustment(vendor_id: str, body: AdjustmentIn, request: Optional[Request], admin: dict):
    if not await db.vendors.find_one({"id": vendor_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="Vendor not found.")
    p = to_paise(body.amount)
    if p == 0:
        raise HTTPException(status_code=400, detail="Adjustment amount cannot be zero.")
    if body.reverses and not await db.vendor_ledger.find_one({"id": body.reverses, "vendor_id": vendor_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="The entry to reverse was not found for this vendor.")
    key = f"adj:{vendor_id}:{body.idempotency_key or new_id()}"
    entry, created = await L.post_entry(vendor_id, L.ADJUSTMENT, p, key, actor=admin["id"], reason=body.reason.strip(), reverses=body.reverses)
    if created:
        await log_audit(admin, "vendor_ledger_adjustment", "vendor", vendor_id, new_value={"entry": entry["id"], "amount_paise": p, "reason": body.reason}, request=request)
        v = await db.vendors.find_one({"id": vendor_id}, {"_id": 0, "user_id": 1})
        await create_notification(v["user_id"], "vendor", "Ledger adjustment", f"A ledger adjustment was recorded: {body.reason.strip()}")
    return {"entry": _money_view(entry), "created": created}


# ================================================================== admin: settlements
PAY_LEASE_SECONDS = 120      # Programme 03-F: a settlement payment lease left by a crashed request expires after this
SETTLE_FLOW = {"requested": {"approved", "rejected"}, "approved": {"paid", "rejected", "failed"},
               "paid": set(), "rejected": set(), "failed": set()}


class SettlementIn(BaseModel):
    vendor_id: str
    amount: Optional[float] = None                  # rupees; omitted = everything currently available
    note: str = Field(default="", max_length=300)


async def _settle_view(s: dict) -> dict:
    return _money_view(s)


@router.post("/admin/finance/settlements")
async def create_settlement(body: SettlementIn, request: Request, admin: dict = Depends(require_finance)):
    policy = await get_policy()
    if not policy["active"]:
        raise HTTPException(status_code=409, detail="Settlement policy is not approved yet. Activate it in Finance policy first.")
    from vendor_lifecycle import SELLING
    v = await db.vendors.find_one({"id": body.vendor_id, "status": {"$in": list(SELLING)}}, {"_id": 0})
    if not v:
        raise HTTPException(status_code=404, detail="Approved vendor not found.")
    bal = await L.balances(body.vendor_id)
    amt = to_paise(body.amount) if body.amount is not None else bal["available_for_settlement_paise"]
    if amt <= 0 or amt > bal["available_for_settlement_paise"]:
        raise HTTPException(status_code=400, detail="Amount must be between 0.01 and the available balance.")
    if amt < policy.get("min_settlement_paise", 0):
        raise HTTPException(status_code=400, detail="Amount is below the minimum settlement.")
    from money_guard import ensure as _money_guard          # Programme 01 (B-004): fail closed without the unique indexes
    await _money_guard("settlements", "ledger")
    import settlement_snapshot as SS
    snap = await SS.build(v, bal, amt, admin["id"])         # P03 (B-023): immutable evidence of the basis and the payee bank details
    num = await next_sequence("settlement", "STL", 6)
    now = now_iso()
    s = {"id": new_id(), "number": num, "vendor_id": body.vendor_id, "vendor_name": v["business_name"], "amount_paise": amt,
         "currency": "INR", "status": "requested", "policy_version": policy["version"], "note": body.note.strip(),
         "created_by": admin["id"], "approved_by": None, "paid_by": None, "reference": "",
         "snapshot": snap, "snapshot_digest": SS.digest(snap),
         "events": [{"status": "requested", "at": now, "by": admin["id"], "note": body.note.strip()}], "created_at": now, "updated_at": now}
    try:
        await db.settlements.insert_one(dict(s))
    except DuplicateKeyError:     # one open settlement per vendor at a time (unique partial index)
        raise HTTPException(status_code=409, detail="This vendor already has an open settlement. Finish or reject it first.")
    await log_audit(admin, "settlement_created", "settlement", s["id"], new_value={"vendor_id": body.vendor_id, "amount_paise": amt,
                    "snapshot_digest": s["snapshot_digest"], "orders_count": snap["orders_count"]}, request=request)
    s.pop("_id", None)
    return _admin_settlement_view(s, full=True)


class SettlementAction(BaseModel):
    action: str                                     # approve | reject | mark_paid | fail
    reference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=300)


@router.post("/admin/finance/settlements/{sid}/action")
async def settlement_action(sid: str, body: SettlementAction, request: Request, admin: dict = Depends(require_finance)):
    s = await db.settlements.find_one({"id": sid}, {"_id": 0})
    if not s:
        raise HTTPException(status_code=404, detail="Settlement not found.")
    target = {"approve": "approved", "reject": "rejected", "mark_paid": "paid", "fail": "failed"}.get(body.action)
    if not target or target not in SETTLE_FLOW.get(s["status"], set()):
        raise HTTPException(status_code=400, detail=f"Cannot {body.action} a settlement that is '{s['status']}'.")
    # Decision 4 (maker-checker): always two people, whatever the policy flag says; the flag can no longer switch it off.
    if target == "approved" and s["created_by"] == admin["id"]:
        raise HTTPException(status_code=403, detail="A different finance admin must approve this settlement.")
    if target in ("rejected", "failed") and len(body.note.strip()) < 5:
        raise HTTPException(status_code=400, detail="A reason is required.")
    if target == "paid":
        if len(body.reference.strip()) < 3:
            raise HTTPException(status_code=400, detail="The payment reference (UTR / transfer id) is required.")
        if s.get("approved_by") == admin["id"]:
            raise HTTPException(status_code=403, detail="A different finance admin must mark this settlement paid.")
        bal = await L.balances(s["vendor_id"])
        # Decision 3: what can be paid is the ELIGIBLE money (delivered, past the return window, nothing unresolved), counting
        # the open settlements themselves. A refund, a new return case or a payment problem since the request blocks payment.
        payable_now = bal["available_for_settlement_paise"] + bal["settlement_in_progress_paise"]
        if s["amount_paise"] > min(bal["pending_settlement_paise"], payable_now):
            await _settlement_pay_refused(s, admin, request, bal, "balance_changed_before_payment")
            raise HTTPException(status_code=409, detail="The vendor's balance changed since this settlement was requested. Reject it and create a new one.")
        # Programme 03 (B-023): the snapshot is evidence, not authority. A settlement whose evidence was altered, or whose payee bank
        # details changed after it was requested, is not paid; it is rejected and requested again against the current details.
        import settlement_snapshot as SS
        if SS.verify(s) is False:
            raise HTTPException(status_code=409, detail="This settlement's recorded evidence does not verify. It cannot be paid; escalate to the super admin.")
        if s.get("snapshot") is not None:
            v_now = await db.vendors.find_one({"id": s["vendor_id"]}, {"_id": 0}) or {"id": s["vendor_id"]}
            changed = SS.bank_changed(s["snapshot"].get("bank"), await SS.bank_fingerprint(v_now))
            if changed:
                raise HTTPException(status_code=409, detail="The vendor's bank details changed since this settlement was requested. "
                                                            "Reject it and create a new one against the current details.")
    now = now_iso()
    sets = {"status": target, "updated_at": now}
    if target == "approved":
        sets["approved_by"] = admin["id"]
    if target == "paid":
        sets.update({"paid_by": admin["id"], "reference": body.reference.strip(), "paid_at": now})
    # Programme 03-F (settlement balance pin, P03E-R09; corrected after the 03-F audit): a payment first takes a short lease
    # (`paying`) while the settlement stays `approved` - it is still the vendor's one open settlement (unique index), still counted
    # as in progress, and invisible to the posting sweep (which handles `paid` only). The balance is checked again under the lease;
    # only then does the settlement become `paid` (conditional on the same lease) and its ledger entry get posted. A refusal just
    # releases the lease: nothing was marked paid, so nothing has to be undone. Every other transition waits for a live lease; a
    # lease left by a crashed request expires after PAY_LEASE_SECONDS.
    stale = (datetime.now(timezone.utc) - timedelta(seconds=PAY_LEASE_SECONDS)).isoformat()
    free = {"$or": [{"paying": {"$exists": False}}, {"paying.at": {"$lt": stale}}]}
    flt = {"id": sid, "status": s["status"], **free}
    if target == "paid":
        lease = await db.settlements.update_one(flt, {"$set": {"paying": {"by": admin["id"], "reference": body.reference.strip(), "at": now}}})
        if lease.modified_count != 1:
            raise HTTPException(status_code=409, detail="This settlement was just updated. Refresh and try again.")
        _settle_fault("settle_after_paid_claim", settlement_id=sid)
        bal2 = await L.balances(s["vendor_id"])
        payable2 = bal2["available_for_settlement_paise"] + bal2["settlement_in_progress_paise"]
        if s["amount_paise"] > min(bal2["pending_settlement_paise"], payable2):
            await db.settlements.update_one({"id": sid, "paying.by": admin["id"], "paying.at": now}, {"$unset": {"paying": ""}})
            await _settlement_pay_refused(s, admin, request, bal2, "balance_changed_during_payment")
            raise HTTPException(status_code=409, detail="The vendor's balance changed while this settlement was being marked paid. "
                                                        "Nothing was recorded; review the vendor ledger and reject or re-request it.")
        flt = {"id": sid, "status": s["status"], "paying.by": admin["id"], "paying.at": now}
    claim = await db.settlements.update_one(flt,      # atomic: one winner per transition
                                            {"$set": sets, "$unset": {"paying": ""},
                                             "$push": {"events": {"status": target, "at": now, "by": admin["id"], "note": (body.note or body.reference).strip()}}})
    if claim.modified_count != 1:
        raise HTTPException(status_code=409, detail="This settlement was just updated. Refresh and try again.")
    if target == "paid":
        await _post_settlement_paid(sid)
    await log_audit(admin, f"settlement_{body.action}", "settlement", sid, old_value={"status": s["status"]}, new_value={"status": target, "reference": body.reference}, request=request)
    v = await db.vendors.find_one({"id": s["vendor_id"]}, {"_id": 0, "user_id": 1})
    await create_notification(v["user_id"], "vendor", f"Settlement {s['number']} {target}", f"Your settlement {s['number']} is now {target}.")
    return _admin_settlement_view(await db.settlements.find_one({"id": sid}, {"_id": 0}), full=True)


def _settle_fault(point: str, **ctx):
    """Crash / race injection hook for tests (no-op in the application)."""
    return None


async def _settlement_pay_refused(s: dict, admin: dict, request, bal: dict, reason: str) -> None:
    """Programme 03-F: a refused settlement payment is visible to finance (audit), with the amounts it was checked against."""
    await log_audit(admin, "settlement_pay_refused", "settlement", s["id"],
                    new_value={"reason": reason, "amount_paise": s["amount_paise"], "pending_settlement_paise": bal.get("pending_settlement_paise"),
                               "available_for_settlement_paise": bal.get("available_for_settlement_paise")}, request=request)


def _admin_settlement_view(s: dict, full: bool = False, finance: bool = True) -> dict:
    """Admin view of a settlement. Lists carry a snapshot summary (totals, counts, masked bank details, whether it verifies); the
    detail view carries the whole snapshot. Bank details are only ever the masked form stored in the snapshot."""
    import settlement_snapshot as SS
    v = _money_view({k: val for k, val in s.items() if k not in ("snapshot", "snapshot_digest")})
    v["snapshot_summary"] = SS.summary(s)
    if not finance:                       # non-finance admins may list settlements but never see payee bank details
        v["snapshot_summary"].pop("bank", None)
    if full and s.get("snapshot") is not None:
        v["snapshot"] = s["snapshot"]
        v["snapshot_digest"] = s.get("snapshot_digest")
    return v


async def _post_settlement_paid(sid: str):
    s = await db.settlements.find_one({"id": sid}, {"_id": 0})
    if s and s["status"] == "paid":
        await L.post_entry(s["vendor_id"], L.SETTLEMENT_PAID, -s["amount_paise"], f"settle:{sid}", actor=s.get("paid_by") or "system",
                           reason=f"Settlement {s['number']} paid", meta={"settlement": sid, "reference": s.get("reference")})


async def reconcile_settlements(dry_run: bool = False, max_seconds: Optional[float] = None) -> int:
    """Repair: a settlement marked paid always has its ledger entry (covers a crash between the two writes).
    Programme 01 (B-005): resumable keyset sweep with per-record error isolation; posting is keyed (`settle:<id>`)."""
    from sweeps import run_sweep

    async def fix(s, dry):
        if await db.vendor_ledger.find_one({"source_key": f"settle:{s['id']}"}, {"_id": 1}):
            return "skipped"
        if dry:
            return "eligible"
        await _post_settlement_paid(s["id"])
        return "updated"
    res = await run_sweep("settlements_reconcile", "settlements", {"status": "paid"}, fix, dry_run=dry_run, max_seconds=max_seconds,
                          projection={"_id": 0, "id": 1})
    return res["updated"] + res["eligible"]


@router.get("/admin/finance/settlements")
async def admin_settlements(status: Optional[str] = None, page: int = 1, page_size: int = 25, admin: dict = Depends(require_finance)):
    # Phase 5 need-to-know (instruction section 12): vendor balances, ledgers and settlements are finance data
    page, page_size = clamp_page(page, page_size)
    q = {"status": status} if status in SETTLE_FLOW else {}
    total = await db.settlements.count_documents(q)
    rows = await db.settlements.find(q, {"_id": 0}).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    fin = admin.get("role") in FINANCE_ROLES
    return {"items": [_admin_settlement_view(r, finance=fin) for r in rows], **page_meta(total, page, page_size)}


@router.get("/admin/finance/settlements/{sid}")
async def admin_settlement_detail(sid: str, admin: dict = Depends(require_finance)):
    """Programme 03 (B-023): one settlement with its full snapshot (order basis, masked payee bank details) and verification."""
    s = await db.settlements.find_one({"id": sid}, {"_id": 0})
    if not s:
        raise HTTPException(status_code=404, detail="Settlement not found.")
    return _admin_settlement_view(s, full=True)


@router.post("/admin/finance/reconcile")
async def admin_reconcile(request: Request, dry_run: bool = False, admin: dict = Depends(require_finance)):
    """Rebuild any missing ledger entries from the order records (safe to run repeatedly). Programme 01 (B-005): a bounded,
    resumable run; `dry_run=true` reports what would be posted and writes nothing. Every applied run is audited."""
    r = await L.reconcile_ledger(dry_run=dry_run, max_seconds=20)
    r["settlements"] = await reconcile_settlements(dry_run=dry_run, max_seconds=10)
    if not dry_run:
        await log_audit(admin, "ledger_reconcile_run", "finance", "ledger",
                        new_value={k: r[k] for k in ("sales", "reversals", "refunds", "settlements")}, request=request)
    return r


# ================================================================== admin: COD discrepancies
def _cod_fault(point: str, **ctx):
    """Crash-injection hook for tests (no-op in the application)."""
    return None


async def _recover_finance_audit(order: Optional[dict], admin: dict, request, action: str, statuses) -> None:
    """Programme 03-F (P03F-R07): a crash after a hold was resolved / closed but before its audit record leaves the outcome on the
    order only. When the SAME reviewer retries, the action is refused as usual, and the missing record is written once from the
    order's own fields, marked recovered. Nothing else changes."""
    d = (order or {}).get("cod_discrepancy") or {}
    statuses = (statuses,) if isinstance(statuses, str) else tuple(statuses)
    who = d.get("resolved_by") or (d.get("outcome") or {}).get("reviewer")
    if not order or d.get("status") not in statuses or who != admin["id"]:
        return
    if await db.audit_logs.find_one({"entity_id": order["id"], "action": action}, {"_id": 1}):
        return
    await log_audit(admin, action, "order", order["id"],
                    new_value={"recovered": True, "status": d.get("status"), "resolution": d.get("resolution"),
                               "outcome": d.get("outcome"), "collected_paise": order.get("cod_collected_paise")}, request=request)


async def _resolution_refused(admin: dict, order: dict, request) -> None:
    """Programme 03-C: a refused resolution of a hold on a cancelled order is on record (ids and states only)."""
    await log_audit(admin, "cod_discrepancy_resolution_refused", "order", order["id"],
                    new_value={"reason": "order_closed", "status": order.get("status"), "payment_status": order.get("payment_status")},
                    request=request)


@router.post("/admin/finance/cod-discrepancies/{order_id}/resolve")
async def resolve_cod_discrepancy(order_id: str, request: Request, admin: dict = Depends(require_finance), body: Any = Body(default=None)):
    """Close a held COD order after independent review. Rules live in `cod_rules`.
    The role gate (`require_finance`) has already run. Then: the order must be an open discrepancy, the reviewer must not be
    the reporter or the attributed HomeGenie, and only then is the body validated (reason, collected amount, courier or
    provider evidence type and reference; a note alone is not evidence). All of that happens before any write.
    confirm_full : the reviewer records that the full total was collected; commission is distributed once, as for any paid order.
    accept_short : a lower amount was collected; the order is closed, the vendor sale is recorded pro rata, and commission stays
                   held (`short_collection_held`) because the owner has not set a policy for short collections."""
    from shop_routes import _cod_delivery_fields
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or o.get("payment_status") != "cod_discrepancy":
        await _recover_finance_audit(o, admin, request, "cod_discrepancy_resolved", "resolved")
        raise HTTPException(status_code=404, detail="No open COD discrepancy on this order.")
    if o.get("status") in CLOSED_ORDER_STATUSES:
        # Programme 03-C (P03-A03): a cancelled order is never newly resolved as a COD collection. What happens to cash reported
        # on a cancelled held order is an open owner decision (P03C-OD-01); reconciliation reports it for a person meanwhile.
        await _resolution_refused(admin, o, request)
        raise HTTPException(status_code=409, detail="This order was cancelled, so its COD hold cannot be closed as a collection. "
                                                    "Finance must review the cash reported on it.")
    d = o["cod_discrepancy"]
    if d.get("reported_by") == admin["id"]:
        # maker and checker must differ: whoever reported the mismatch or exception cannot also close it
        raise HTTPException(status_code=403, detail="A different finance admin must resolve this COD discrepancy.")
    refuse_own_sale(admin, o)
    r = parse_resolution(body)
    # Programme 03-C (review P03C-R01 / R02): the cash due is what it is NOW, by the existing C-8 rule (goods a vendor did not
    # supply are not collected) - not the amount computed when the hold was reported. A vendor may reject its part while the order
    # is held; resolving against the hold-time amount would record cash for goods that are never delivered, with no refund owed.
    from cod_rules import expected_cod_paise, unsupplied_goods_paise
    expected_p = expected_cod_paise(o)
    collected_p = to_paise(r.collected_amount)
    if expected_p != d["expected_paise"] and collected_p > expected_p and r.resolution != "confirm_excess":
        raise HTTPException(status_code=422, detail=f"A seller did not supply part of this order after the hold was reported: "
                                                    f"{paise_to_float(expected_p)} is due now, not {paise_to_float(d['expected_paise'])}. "
                                                    "Cash above the amount due cannot be recorded as a collection.")
    check_resolution_amount(r.resolution, collected_p, expected_p)
    unsupplied_base = unsupplied_goods_paise(o)[1]
    # Programme 03-E (owner-approved P03C-OD-02, option A): the verified cash is recorded as received; the sale basis is the
    # amount legitimately due (eligible sales = min(cash, due)); the rest is owed back to the customer as its own refund case
    # (`codexcess:<order>`, marker written in the same update). Never vendor revenue, commission, settlement or platform revenue.
    excess_p = collected_p - expected_p if r.resolution == "confirm_excess" else 0
    now = now_iso()
    collection = {"type": r.evidence_type, "reference": r.evidence_reference, "note": r.reason, "recorded_by": admin["id"],
                  "recorded_at": now, "verified_by_system": False,       # recorded at review; no courier or provider integration verifies it
                  "expected_paise": expected_p, "collected_paise": collected_p}
    _cod_fault("cod_resolve_before_claim", order_id=order_id)
    claim = await db.orders.update_one(
        write_guard(o, "cod_discrepancy"),        # Programme 03-C: still held, not cancelled, same vendor split - at the write
        {"$set": {"payment_status": "paid", **_cod_delivery_fields(o), "cod_collected_paise": collected_p, "cod_expected_paise": expected_p, "cod_collected_by": admin["id"],
                  "cod_collected_role": "admin", "cod_collected_at": now, "paid_at": now, "updated_at": now,
                  "cod_collection": collection,
                  "cod_discrepancy.status": "resolved", "cod_discrepancy.resolution": r.resolution,
                  "cod_discrepancy.resolved_by": admin["id"], "cod_discrepancy.resolved_at": now, "cod_discrepancy.note": r.reason,
                  "cod_discrepancy.resolution_evidence": {"type": r.evidence_type, "reference": r.evidence_reference,
                                                          "collected_paise": collected_p, "reviewer": admin["id"], "reviewed_at": now,
                                                          "expected_paise": expected_p},
                  # same commission base rule as a direct collection (C-8): goods no vendor supplied earn no commission
                  **({"commission_base_paise": paise_of(o, "subtotal_paise", "subtotal") - unsupplied_base} if unsupplied_base else {}),
                  **({"commission_note": "short_collection_held", "cod_short_collected": True,
                      "cod_shortfall_paise": expected_p - collected_p} if r.resolution == "accept_short" else {}),
                  **({"cod_excess_paise": excess_p, "cod_excess_due": True} if excess_p > 0 else {}),
                  "completion_due": True}})          # Programme 01 (B-003): durable marker, written with the claim
    if claim.modified_count != 1:
        cur = await db.orders.find_one({"id": order_id}, {"_id": 0}) or {}
        if cur.get("payment_status") == "cod_discrepancy" and cur.get("status") in CLOSED_ORDER_STATUSES:
            await _resolution_refused(admin, cur, request)
            raise HTTPException(status_code=409, detail="This order was cancelled just now, so its COD hold cannot be closed as a "
                                                        "collection. Finance must review the cash reported on it.")
        if cur.get("payment_status") == "cod_discrepancy":
            raise HTTPException(status_code=409, detail="This order changed just now (a seller's part of it changed). Refresh and review again.")
        await _recover_finance_audit(cur, admin, request, "cod_discrepancy_resolved", "resolved")
        raise HTTPException(status_code=409, detail="This discrepancy was just resolved.")
    _cod_fault("cod_resolve_after_claim", order_id=order_id)
    # Invoice, vendor sales (scaled to a short collection) and the commission plan through the ONE shared completion step.
    # The commission step itself refuses unless collection_is_proven(order) - a short collection never earns commission.
    from order_completion import complete_paid_order
    done = await complete_paid_order(order_id, request, source="cod_discrepancy_resolution", notify=False)
    if excess_p > 0:
        _cod_fault("cod_resolve_before_excess_case", order_id=order_id)
        from returns_routes import settle_cod_excess
        await settle_cod_excess(order_id)           # one customer refund case for the excess; re-run by the sweep after a crash
    commissions = done.get("commissions") if r.resolution in ("confirm_full", "confirm_excess") else None
    await log_audit(admin, "cod_discrepancy_resolved", "order", order_id, old_value=d,
                    new_value={"resolution": r.resolution, "reason": r.reason, "collected_paise": collected_p, "due_paise": expected_p,
                               **({"excess_paise": excess_p} if excess_p else {}),
                               "evidence_type": r.evidence_type, "evidence_reference": r.evidence_reference}, request=request)
    return {"ok": True, "resolution": r.resolution, "commissions": commissions, **({"excess_paise": excess_p} if excess_p else {})}


@router.post("/admin/finance/cod-discrepancies/{order_id}/close-cancelled")
async def close_cancelled_cod_hold(order_id: str, request: Request, admin: dict = Depends(require_finance), body: Any = Body(default=None)):
    """Programme 03-E (owner-approved P03C-OD-01, option C). A COD order was cancelled while its cash collection was HELD for
    review. Its hold cannot be resolved as an ordinary collection (a cancelled order is never a sale); finance records the ACTUAL
    cash outcome instead, with evidence, by a reviewer who is not the reporter:
      - 0 (no cash received): the hold is closed `closed_not_collected`; payment state back to cash-due on a cancelled order
        (nothing collected, nothing owed);
      - X > 0 (verified cash received): X is recorded as collected on the cancelled order and, in the SAME update, the existing
        cancellation refund obligation is marked (`refund_due_cancel`) - legitimate amount due on a cancelled order is 0, so all
        of X is owed back (G1 case `cancel:<order>`, reserved and capped at X). No sale, vendor payable, commission or
        settlement eligibility can arise: the order is cancelled and is never completed.
    The hold record and its evidence are kept; the outcome is added to it. One conditional write; a repeat is refused (409)."""
    from cod_rules import parse_cancelled_hold_close
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or o.get("payment_status") != "cod_discrepancy" or (o.get("cod_discrepancy") or {}).get("status") != "open":
        await _recover_finance_audit(o, admin, request, "cod_hold_closed_on_cancelled_order", ("closed_cash_received", "closed_not_collected"))
        raise HTTPException(status_code=404, detail="No open COD hold on this order.")
    if o.get("status") != "cancelled":
        raise HTTPException(status_code=409, detail="This order is not cancelled: resolve its COD hold with the usual review.")
    d = o["cod_discrepancy"]
    if d.get("reported_by") == admin["id"]:
        raise HTTPException(status_code=403, detail="A different finance admin must close this COD hold.")
    refuse_own_sale(admin, o)
    r = parse_cancelled_hold_close(body)
    cash_p = to_paise(r.cash_received)
    now = now_iso()
    outcome = {"cash_received_paise": cash_p, "evidence_type": r.evidence_type, "evidence_reference": r.evidence_reference,
               "reason": r.reason, "reviewer": admin["id"], "reviewed_at": now, "verified_by_system": False}
    flt = {"id": order_id, "status": "cancelled", "payment_status": "cod_discrepancy", "cod_discrepancy.status": "open"}
    if cash_p == 0:
        sets = {"payment_status": "cod_pending", "updated_at": now, "cod_discrepancy.status": "closed_not_collected",
                "cod_discrepancy.outcome": outcome}
    else:
        sets = {"payment_status": "paid", "updated_at": now, "paid_at": now, "cod_collected_paise": cash_p, "cod_expected_paise": cash_p,
                "cod_collected_by": admin["id"], "cod_collected_role": "admin", "cod_collected_at": now,
                "cod_collection": {"type": r.evidence_type, "reference": r.evidence_reference, "note": r.reason, "recorded_by": admin["id"],
                                   "recorded_at": now, "verified_by_system": False, "expected_paise": cash_p, "collected_paise": cash_p,
                                   "context": "cancelled_order_outcome"},
                "cod_discrepancy.status": "closed_cash_received", "cod_discrepancy.outcome": outcome,
                "refund_due_cancel": True}           # all of it is owed back: the obligation is written with the record
        total_p = paise_of(o, "total_paise", "total")
        if cash_p > total_p:
            # E5 audit #3: cash above the order total is the customer's too; recorded as excess so the refund ceiling (and the
            # one cancellation case) covers ALL of it - never capped at the total
            sets["cod_excess_paise"] = cash_p - total_p
    _cod_fault("cod_close_cancelled_before_claim", order_id=order_id)
    claim = await db.orders.update_one(flt, {"$set": sets})
    if claim.modified_count != 1:
        await _recover_finance_audit(await db.orders.find_one({"id": order_id}, {"_id": 0}), admin, request,
                                     "cod_hold_closed_on_cancelled_order", ("closed_cash_received", "closed_not_collected"))
        raise HTTPException(status_code=409, detail="This COD hold was just closed or changed. Refresh and try again.")
    _cod_fault("cod_close_cancelled_after_claim", order_id=order_id)
    case = None
    if cash_p > 0:
        from returns_routes import settle_paid_cancellation
        case = await settle_paid_cancellation(order_id, reason="Cash collected on a cancelled COD order")   # sweep re-runs it
    await log_audit(admin, "cod_hold_closed_on_cancelled_order", "order", order_id, old_value=d,
                    new_value={"outcome": "cash_received" if cash_p else "not_collected", "cash_received_paise": cash_p,
                               "evidence_type": r.evidence_type, "evidence_reference": r.evidence_reference,
                               "refund_case": (case or {}).get("number")}, request=request)
    return {"ok": True, "outcome": "cash_received" if cash_p else "not_collected", "cash_received_paise": cash_p,
            "refund_case": (case or {}).get("number")}


@router.get("/admin/finance/system-integrity")
async def system_integrity(admin: dict = Depends(require_finance)):
    """Programme 01 (B-004 / B-003 / B-005): read-only operational status. Whether each money area is protected by its unique
    indexes (money writes are refused while one is not), how many paid orders still await their post-payment completion, and
    where each resumable repair job stands. Counts and index names only - no customer data."""
    from money_guard import readiness, required_indexes
    st = await readiness(force=True)
    jobs = await db.job_checkpoints.find({}, {"_id": 1, "last_key": 1, "updated_at": 1, "at": 1, "scanned": 1, "failed": 1}).to_list(50)
    return {"money_protection": {"ready": st["ready"], "areas": st["areas"], "required": required_indexes()},
            "completion": {"awaiting_completion": await db.orders.count_documents({"completion_due": True}),
                           "blocked_for_finance": await db.orders.count_documents({"completion_blocked": {"$exists": True}})},
            "jobs": [{"job": j["_id"], **{k: v for k, v in j.items() if k != "_id" and k != "last_key"},
                      "in_progress": "last_key" in j} for j in jobs]}


@router.get("/admin/finance/reconciliation")
async def financial_reconciliation(domain: Optional[str] = None, admin: dict = Depends(require_finance)):
    """Programme 03: the read-only reconciliation report across payments, wallets, withdrawals, settlements, the vendor ledger,
    refunds, commissions and stock (reconciliation.py). Ids, order numbers, operation keys and counts only. Writes nothing."""
    import reconciliation
    if domain and domain not in reconciliation.DOMAINS:
        raise HTTPException(status_code=400, detail=f"Unknown domain. One of: {', '.join(reconciliation.DOMAINS)}.")
    return await reconciliation.run([domain] if domain else None)


@router.get("/admin/finance/commission-funding")
async def commission_funding_report(only_insufficient: bool = True, page: int = 1, page_size: int = 25, admin: dict = Depends(require_finance)):
    """Read-only: commission plans whose commission exceeds the platform revenue recorded at freeze time (see
    commission.funding_snapshot). Plans frozen before the snapshot existed are counted as `unassessed`, never guessed."""
    page, page_size = clamp_page(page, page_size)
    q = {"funding.sufficient": False} if only_insufficient else {"funding": {"$exists": True}}
    total = await db.commission_plans.count_documents(q)
    rows = await db.commission_plans.find(q, {"_id": 0, "order_id": 1, "order_number": 1, "funding": 1, "created_at": 1}) \
        .sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    unassessed = await db.commission_plans.count_documents({"funding": {"$exists": False}})
    return {"items": rows, "unassessed_plans": unassessed, **page_meta(total, page, page_size)}


@router.get("/admin/finance/non-distributor-commissions")
async def non_distributor_commissions(page: int = 1, page_size: int = 50, admin: dict = Depends(require_finance)):
    """Read-only: commissions credited to accounts that are NOT currently distributors (vendors, vendor staff, admins, or a
    distributor later converted). They are honoured as frozen (Phase 3B.4, option 2a); this list is for review only.
    `created_before_enforcement` = the plan was frozen before the distributor-and-green rule was recorded on plans."""
    from commission import ELIGIBILITY_RULE
    page, page_size = clamp_page(page, page_size)
    others = await db.users.find({"role": {"$ne": "distributor"}}, {"_id": 0, "id": 1, "role": 1, "status": 1,
                                                                     "distributor_id": 1, "full_name": 1}).to_list(100000)
    by_id = {u["id"]: u for u in others}
    q = {"user_id": {"$in": list(by_id)}}
    total = await db.commissions.count_documents(q)
    rows = await db.commissions.find(q, {"_id": 0, "id": 1, "user_id": 1, "order_id": 1, "order_number": 1, "type": 1, "status": 1,
                                         "amount_paise": 1, "amount": 1, "reversed_paise": 1, "released_at": 1, "created_at": 1}) \
        .sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    plans = {pl["_id"]: pl.get("eligibility_rule") for pl in await db.commission_plans.find(
        {"_id": {"$in": list({r["order_id"] for r in rows})}}, {"_id": 1, "eligibility_rule": 1}).to_list(len(rows) or 1)}
    items = []
    for r in rows:
        u = by_id.get(r["user_id"], {})
        items.append({**r, "recipient_role": u.get("role"), "recipient_status": u.get("status"), "recipient_distributor_id": u.get("distributor_id"),
                      "recipient_name": u.get("full_name"), "frozen": True,
                      "created_before_enforcement": plans.get(r["order_id"]) != ELIGIBILITY_RULE})
    return {"items": items, **page_meta(total, page, page_size)}


@router.get("/admin/finance/negative-wallets")
async def negative_wallets(page: int = 1, page_size: int = 50, admin: dict = Depends(require_finance)):
    """Read-only: wallets whose available balance is below zero (a refund clawed back points that were already released).
    The deficit is netted automatically by future earnings; new withdrawals are refused and reserved ones cannot be paid
    while it lasts. Nothing here changes a balance."""
    page, page_size = clamp_page(page, page_size)
    q = {"available_balance_paise": {"$lt": 0}}
    total = await db.wallets.count_documents(q)
    rows = await db.wallets.find(q, {"_id": 0, "user_id": 1, "available_balance_paise": 1, "pending_balance_paise": 1,
                                     "total_earned_paise": 1, "total_withdrawn_paise": 1, "updated_at": 1}) \
        .sort("available_balance_paise", 1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    items = []
    for w in rows:
        u = await db.users.find_one({"id": w["user_id"]}, {"_id": 0, "distributor_id": 1, "full_name": 1, "role": 1, "status": 1}) or {}
        claws = await db.wallet_transactions.find({"user_id": w["user_id"], "type": "COMMISSION_CLAWBACK"},
                                                   {"_id": 0, "amount_paise": 1, "reference": 1, "status": 1, "created_at": 1}) \
            .sort("created_at", -1).limit(5).to_list(5)
        open_wd = await db.withdrawal_requests.find({"user_id": w["user_id"], "status": {"$in": ["pending", "under_review", "approved"]}},
                                                    {"_id": 0, "id": 1, "request_number": 1, "amount_paise": 1, "status": 1}).to_list(20)
        items.append({**w, **{"user": u}, "deficit_paise": -w["available_balance_paise"], "recent_clawbacks": claws,
                      "open_withdrawals": open_wd})
    return {"items": items, **page_meta(total, page, page_size)}


@router.get("/admin/finance/cod-discrepancies")
async def list_cod_discrepancies(page: int = 1, page_size: int = 25, admin: dict = Depends(require_admin)):
    page, page_size = clamp_page(page, page_size)
    q = {"payment_status": "cod_discrepancy"}
    total = await db.orders.count_documents(q)
    rows = await db.orders.find(q, {"_id": 0, "id": 1, "order_number": 1, "total": 1, "total_paise": 1, "cod_discrepancy": 1, "user_id": 1, "created_at": 1}) \
        .sort("created_at", 1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    return {"items": [_money_view(r) for r in rows], **page_meta(total, page, page_size)}


# ------------------------------------------------------------------------------------------------ Phase 5: central journal
# Instruction section 12: one double-entry journal; every report reconciles to it. Finance roles only (need-to-know).
@router.post("/admin/finance/journal/sync")
async def journal_sync(request: Request, admin: dict = Depends(require_finance)):
    import journal
    out = await journal.sync()
    await log_audit(admin, "journal_synced", "journal", "journal", new_value={k: out[k] for k in ("posted", "already")}, request=request)
    return out


@router.get("/admin/finance/journal/trial-balance")
async def journal_trial_balance(date_from: Optional[str] = None, date_to: Optional[str] = None, admin: dict = Depends(require_finance)):
    import journal
    for d in (date_from, date_to):
        if d and not _is_day(d):
            raise HTTPException(status_code=422, detail="Dates must be YYYY-MM-DD.")
    return await journal.trial_balance(date_from, date_to)


@router.get("/admin/finance/journal/reconcile")
async def journal_reconcile(admin: dict = Depends(require_finance)):
    import journal
    return await journal.reconcile()


@router.get("/admin/finance/journal/entries")
async def journal_entries(account: Optional[str] = None, source_id: Optional[str] = None, page: int = 1, page_size: int = 25,
                          admin: dict = Depends(require_finance)):
    page, page_size = clamp_page(page, page_size)
    q = {}
    if account:
        q["lines.account"] = account
    if source_id:
        q["$or"] = [{"source.order_id": source_id}, {"source.vendor_id": source_id}, {"source.user_id": source_id},
                    {"source.entry_id": source_id}, {"source.refund_event": source_id}]
    total = await db.journal_entries.count_documents(q)
    rows = await db.journal_entries.find(q, {"_id": 0}).sort("at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    return {"items": rows, **page_meta(total, page, page_size)}


def _is_day(s: str) -> bool:
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


# ------------------------------------------------------------------------------------------------ Phase 5: dashboard + statements
@router.get("/admin/finance/dashboard")
async def finance_dashboard(date_from: Optional[str] = None, date_to: Optional[str] = None, admin: dict = Depends(require_finance)):
    """Instruction section 12: the financial dashboard, computed from the central journal (it reconciles to it by construction),
    with the journal-vs-sources reconciliation result alongside."""
    import journal
    from exports import date_bounds
    date_bounds(date_from, date_to)                       # 400 for a bad date or a start after the end
    # Phase 5 browser check: a journal that lags its sources (records made since the last release-job run) was reported as
    # reconciliation issues. Post what is pending first (idempotent, append-only), so the figures and the check are current;
    # anything still reported after this is a real mismatch.
    synced = await journal.sync()
    out = await journal.summary(date_from, date_to)
    rec = await journal.reconcile()
    out["reconciliation"] = {"ok": rec["ok"], "issue_count": rec["issue_count"], "issues": rec["issues"][:20],
                             "clearing_paise": rec["unallocated_collections_paise"], "clearing_explained": rec["clearing_explained"][:50]}
    out["sync"] = {"posted": synced["posted"], "errors": len(synced["errors"])}
    return out


def _dashboard_rows(d: dict) -> list:
    from statement_files import rupees
    hg, v, ai, pr, pos = d["homegenie"], d["vendor"], d["admin_income"], d["profit"], d["position_at_end"]
    return [
        ["Collections - online", rupees(d["collections"]["online_paise"])], ["Collections - cash on delivery", rupees(d["collections"]["cod_paise"])],
        ["Collections - total", rupees(d["collections"]["total_paise"])], ["Customer refunds paid", rupees(d["refunds_paid_paise"])],
        ["Vendor payables at end of period", rupees(v["payable_at_end_paise"])], ["Vendor settlements paid", rupees(v["settlements_paid_paise"])],
        ["Vendor adjustments (net)", rupees(v["adjustments_net_paise"])],
        ["Admin income - vendor commission", rupees(ai["vendor_commission_paise"])], ["Admin income - COD fee", rupees(ai["cod_fee_paise"])],
        ["HomeGenie 10% sharing commission (net)", rupees(hg["link_commission_net_paise"])],
        ["HomeGenie 30% personal purchase benefit (net)", rupees(hg["purchase_benefit_net_paise"])],
        ["Legacy commission (net)", rupees(hg["legacy_commission_net_paise"])], ["Manual HomeGenie credits", rupees(hg["manual_credits_paise"])],
        ["HomeGenie earnings reversed", rupees(hg["reversed_paise"])], ["HomeGenie earnings released", rupees(hg["released_paise"])],
        ["HomeGenie pending at end", rupees(hg["pending_at_end_paise"])], ["HomeGenie held for open withdrawal and reward requests", rupees(hg["held_for_withdrawal_at_end_paise"])],
        ["HomeGenie available at end", rupees(hg["available_at_end_paise"])],
        ["HomeGenie withdrawals sent to the bank", rupees(hg["withdrawals_paid_paise"])],
        ["HomeGenie withdrawals returned by the bank (payout failed)", rupees(hg["withdrawals_failed_paise"])],
        ["HomeGenie withdrawals paid (net)", rupees(hg["withdrawals_paid_paise"] - hg["withdrawals_failed_paise"])],
        ["Collection-agent expenses", "not recorded yet (COD agent model pending)"],
        ["Revenue", rupees(pr["revenue_paise"])], ["Expenses", rupees(pr["expenses_paise"])], ["Profit / (loss)", rupees(pr["net_paise"])],
        ["Assets at end", rupees(pos["assets_paise"])], ["Liabilities at end", rupees(pos["liabilities_paise"])],
        ["Net financial position", rupees(pos["net_paise"])], ["Collections not yet allocated", rupees(pos["unallocated_collections_paise"])],
        *[[f"  held for customer refund - order {r.get('order_number') or r['order_id']}", rupees(r["balance_paise"])]
          for r in d["reconciliation"].get("clearing_explained", [])],
        ["Journal balanced", "yes" if d["balanced"] else "NO"],
        ["Reconciled to source records", "yes" if d["reconciliation"]["ok"] else f"NO - {d['reconciliation']['issue_count']} issue(s)"],
    ]


@router.get("/admin/finance/dashboard/export")
async def finance_dashboard_export(request: Request, format: str = "pdf", date_from: Optional[str] = None, date_to: Optional[str] = None,
                                   admin: dict = Depends(require_finance)):
    from exports import audit_export, new_export_id
    from statement_files import file_response
    if format not in ("pdf", "xlsx"):
        raise HTTPException(status_code=400, detail="format must be pdf or xlsx")
    d = await finance_dashboard(date_from, date_to, admin)
    eid = new_export_id()
    await audit_export(admin, request, "finance_dashboard", eid, rows=len(_dashboard_rows(d)), date_from=date_from, date_to=date_to)
    return file_response(format, "Home Genies - financial summary", [("Period", f"{date_from or 'start'} to {date_to or 'today'}"),
                                                                   ("Journal entries in period", d["entries"])],
                         ["Figure", "Amount (INR)"], _dashboard_rows(d), "financial-summary", eid)


@router.get("/vendor/finance/statement/export")
async def vendor_statement_file(request: Request, format: str = "pdf", date_from: Optional[str] = None, date_to: Optional[str] = None,
                                user: dict = Depends(require_approved_vendor)):
    """Instruction section 10: the vendor's settlement statement as PDF or Excel - this vendor only, date-filtered, with totals."""
    from exports import audit_export, check_size, date_bounds, new_export_id
    from statement_files import file_response, rupees
    if format not in ("pdf", "xlsx"):
        raise HTTPException(status_code=400, detail="format must be pdf or xlsx")
    eid, v = new_export_id(), user["_vendor"]
    ctx = {"date_from": date_from, "date_to": date_to, "scope": f"vendor:{v['id']}"}
    dr = date_bounds(date_from, date_to)
    q = {"vendor_id": v["id"], **({"posted_at": dr} if dr else {})}
    await check_size(user, request, "vendor_statement", eid, await db.vendor_ledger.count_documents(q), STATEMENT_MAX_ROWS, **ctx)
    rows = await db.vendor_ledger.find(q, {"_id": 0}).sort("posted_at", 1).to_list(STATEMENT_MAX_ROWS)
    labels = {"SALE_COLLECTED": "Sale", "SALE_REVERSAL": "Sale reversed", "REFUND": "Customer refund share", "COMMISSION": "Platform commission",
              "ADJUSTMENT": "Adjustment", "SETTLEMENT_PAID": "Settlement paid"}
    out = [[(r.get("posted_at") or "")[:10], labels.get(r["type"], r["type"]), r.get("order_number") or r.get("order_id") or "",
            r.get("reason", ""), rupees(r["amount_paise"])] for r in rows]
    total = sum(r["amount_paise"] for r in rows)
    await audit_export(user, request, "vendor_statement", eid, rows=len(rows), **ctx)
    return file_response(format, f"Settlement statement - {v.get('business_name', '')}",
                         [("Period", f"{date_from or 'start'} to {date_to or 'today'}"), ("Entries", len(rows))],
                         ["Date", "Entry", "Order", "Note", "Amount (INR)"], out, "vendor-statement", eid,
                         totals=["", "", "", "Net for the period", rupees(total)])
