"""Customer cancellation, returns & replacements, and the staged refund workflow.

POLICY (configurable, admin-owned): the return window (7 days is only a PROVISIONAL default) and excluded categories live in
`returns_policy`; nothing here hard-codes a legal rule.

RULES KEPT FROM THE APPROVED DESIGN
- A confirmed cancellation before dispatch restores eligible stock once (via the stock engine's durable intents).
- Shipped / delivered goods are never restocked by a cancellation. Returned goods go back into stock ONLY after the vendor has
  physically received and inspected them, only the resellable quantity, exactly once, and never for damaged goods.
- A vendor cannot arbitrarily reject an eligible claim: they may approve it or CONTEST it, and an admin makes the final call.
- A refund is recorded in the books only after an authorised confirmation: provider-verified, or a documented manual
  reconciliation (reference + note). Refund cases move awaiting_review -> initiated -> confirmed (or failed) -> resolved.
"""
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from pymongo.errors import DuplicateKeyError

import ledger as L
from core import (db, now_iso, new_id, get_current_user, require_admin, log_audit, create_notification, next_sequence,
                  return_window_change_entry)
from money import to_paise, paise_to_float, paise_of, mul_ratio
from pagination import clamp_page, page_meta
from stock import PRE_DISPATCH, intent, run_intents, restock_returned_lines, reserve_replacement
from validators import safe_image_refs
from vendor_routes import require_vendor_obligations

router = APIRouter(prefix="/api", tags=["returns"])

POLICY_ID = "returns_policy"
DEFAULT_POLICY = {"id": POLICY_ID, "enabled": True, "window_days": 7, "excluded_categories": [], "version": 0,
                  "provisional": True, "notes": "7 days is a provisional default pending legal/commercial approval.",
                  "updated_by": None, "updated_at": None}
POLICY_ROLES = {"super_admin", "admin"}
FINANCE_ROLES = {"super_admin", "accounts_admin"}
ACTIVE_RETURN_STATES = {"requested", "contested", "approved", "in_transit", "received", "inspected", "replacement_due"}


async def get_returns_policy() -> dict:
    return await db.returns_policy.find_one({"id": POLICY_ID}, {"_id": 0}) or dict(DEFAULT_POLICY)


def _view(d: dict) -> dict:
    out = dict(d)
    for k, v in d.items():
        if k.endswith("_paise") and isinstance(v, int):
            out[k[:-6]] = paise_to_float(v)
    return out


def _delivered_at(f: dict) -> Optional[str]:
    return next((e["at"] for e in reversed(f.get("events", [])) if e.get("status") == "delivered"), None)


async def _notify_vendor(vendor_id: str, title: str, msg: str, meta: dict = None):
    v = await db.vendors.find_one({"id": vendor_id}, {"_id": 0, "user_id": 1})
    if v:
        await create_notification(v["user_id"], "vendor", title, msg, meta=meta)


async def _notify_admins(title: str, msg: str, meta: dict = None, roles=("super_admin", "accounts_admin")):
    for a in await db.users.find({"role": {"$in": list(roles)}}, {"_id": 0, "id": 1}).to_list(30):
        await create_notification(a["id"], "order", title, msg, meta=meta)


# ================================================================== policy (admin)
class PolicyIn(BaseModel):
    enabled: bool = True
    # D-05: omitted = keep the current window (so editing the other policy fields never touches it by accident)
    window_days: Optional[int] = Field(default=None, ge=0, le=90)
    excluded_categories: List[str] = []
    notes: str = Field(default="", max_length=500)
    reason: str = Field(default="", max_length=300)      # D-05: required when the window changes


@router.get("/returns/policy")
async def public_policy(user: dict = Depends(get_current_user)):
    p = await get_returns_policy()
    return {k: p[k] for k in ("enabled", "window_days", "excluded_categories", "provisional", "notes")}


@router.put("/admin/returns/policy")
async def set_policy(body: PolicyIn, request: Request, admin: dict = Depends(require_admin)):
    if admin.get("role") not in POLICY_ROLES:
        raise HTTPException(status_code=403, detail="Only a super admin can change the returns policy.")
    stored = await db.returns_policy.find_one({"id": POLICY_ID}, {"_id": 0})
    old = stored or dict(DEFAULT_POLICY)
    fields = body.model_dump(exclude={"reason"})
    if fields["window_days"] is None:
        fields["window_days"] = old.get("window_days")
    entry = None
    if fields["window_days"] != old.get("window_days"):
        # OWNER-APPROVED D-05: only the authorised role, with a reason; the history entry is written in the SAME update as the new
        # window (so the record cannot be lost to a crash before the audit log), then audited.
        entry = return_window_change_entry(admin, "returns_policy.window_days", old.get("window_days"), fields["window_days"], body.reason)
    new = {**old, **fields, "provisional": False, "version": old.get("version", 0) + 1, "updated_by": admin["id"], "updated_at": now_iso()}
    new.pop("window_history", None)
    update = {"$set": new, **({"$push": {"window_history": entry}} if entry else {})}
    if stored:
        # compare-and-set on the version: two concurrent edits never silently overwrite each other
        ver = {"version": stored["version"]} if "version" in stored else {"version": {"$exists": False}}
        r = await db.returns_policy.update_one({"id": POLICY_ID, **ver}, update)
        if r.matched_count != 1:
            raise HTTPException(status_code=409, detail="The returns policy was just changed by someone else. Refresh and try again.")
    else:
        await db.returns_policy.update_one({"id": POLICY_ID}, update, upsert=True)
    await log_audit(admin, "returns_policy_changed", "returns_policy", POLICY_ID, old_value={k: old.get(k) for k in ("enabled", "window_days")},
                    new_value={**{k: new[k] for k in ("enabled", "window_days", "excluded_categories")},
                               **({"reason": entry["reason"]} if entry else {})}, request=request)
    if entry:
        await log_audit(admin, "return_window_changed", "returns_policy", POLICY_ID, old_value={"window_days": entry["old"]},
                        new_value={"window_days": entry["new"], "reason": entry["reason"], "setting": entry["setting"]}, request=request)
    return await get_returns_policy()


def _fault(point: str, **ctx):
    """Crash-injection hook for tests (no-op in the application)."""
    return None


# ================================================================== refund cases
# ---------------------------------------------------------------- Programme 03-E (E1): authoritative refund reservations
# Every refund case reserves its amount on the ORDER document before it exists: `refund_holds` = [{key (the case source key),
# amount_paise, kind, at}], guarded by `refund_hold_version` (compare-and-set). Invariant, enforced in that one conditional update:
#     refunded_paise + sum(refund_holds) + new reservation  <=  refundable total (COD: the cash actually collected)
# A booking turns a hold into refunded money in the same single-document update (shop_routes._reserve_refund). Closing a case
# without a refund, or lowering its amount, releases / shrinks the hold AFTER the case changed (a crash in between leaves the
# reservation too large, never too small); `sync_refund_holds` repairs that, and drops a hold whose case was never created
# (the obligation markers that caused it re-open the case through the existing sweeps).
HOLD_ORPHAN_SECONDS = 120


def _holds_sum(o: dict) -> int:
    return sum(int(h.get("amount_paise") or 0) for h in (o or {}).get("refund_holds") or [])


async def reserve_refund_hold(order_id: str, key: str, amount_paise: int, kind: str) -> int:
    """Reserve up to `amount_paise` of the order's refundable money for the case `key`. Returns the amount reserved (0 when
    nothing is left). Idempotent per key; concurrency-safe (one winner per version; losers re-read and get what is left)."""
    from cod_rules import refundable_total_paise
    for _ in range(8):
        o = await db.orders.find_one({"id": order_id}, {"_id": 0, "id": 1, "total_paise": 1, "total": 1, "payment_method": 1,
                                                        "cod_collected_paise": 1, "cod_excess_paise": 1, "refunded_paise": 1,
                                                        "refunded_amount": 1, "refund_holds": 1, "refund_hold_version": 1,
                                                        "refund_event_ids": 1, "payment_status": 1})
        if not o:
            return 0
        held = next((h for h in o.get("refund_holds") or [] if h.get("key") == key), None)
        if held:
            return int(held["amount_paise"])
        ver = o.get("refund_hold_version")
        ver_flt = {"refund_hold_version": ver} if ver is not None else {"refund_hold_version": {"$exists": False}}
        # Programme 03-F (audit finding 2): "is the money in" and "how much is refundable" come from this ONE read, and the write is
        # pinned to it - recording COD cash does not move `refund_hold_version`, so without the pin a reservation computed before
        # the cash was recorded could be written after it (e.g. the order total against a smaller amount collected).
        ver_flt.update({"payment_status": o.get("payment_status"), "cod_collected_paise": o.get("cod_collected_paise")})
        if o.get("payment_method") == "cod" and o.get("payment_status") not in MONEY_IN_STATES:
            # Programme 03-F (owner-approved P03E-R06, COD only): before the COD cash is actually confirmed the case
            # is tracked but reserves NOTHING; the requested amount is kept and reserved, up to the cash actually collected, only
            # when the cash is recorded (`sync_refund_holds`). Expected COD cash is never treated as refundable money.
            res = await db.orders.update_one(
                {"id": order_id, "refund_holds.key": {"$ne": key}, **ver_flt},
                {"$push": {"refund_holds": {"key": key, "amount_paise": 0, "requested_paise": int(amount_paise), "kind": kind,
                                            "awaiting_cash": True, "at": now_iso()}},
                 "$inc": {"refund_hold_version": 1}})
            if res.modified_count == 1:
                return 0
            continue
        keys = {h.get("key") for h in o.get("refund_holds") or []}
        booked = set(o.get("refund_event_ids") or [])
        legacy = sum(c["amount_paise"] for c in await db.refund_cases.find(
            {"order_id": order_id, "status": {"$in": OPEN_CASE_STATES}},
            {"_id": 0, "amount_paise": 1, "source_key": 1, "confirming_reference": 1}).to_list(200)
            if c.get("source_key") not in keys                 # open cases from before reservations existed still count ...
            and c.get("source_key") != key                     # ... except the case this reservation is FOR (03-F audit #4) ...
            and f"{order_id}:refund:{c.get('confirming_reference')}" not in booked)   # ... unless already booked (E5 audit #5)
        room = refundable_total_paise(o, paise_of(o, "total_paise", "total")) - paise_of(o, "refunded_paise", "refunded_amount") \
            - _holds_sum(o) - legacy
        amt = min(int(amount_paise), room)
        if amt <= 0:
            return 0
        res = await db.orders.update_one(
            {"id": order_id, "refund_holds.key": {"$ne": key}, **ver_flt},
            {"$push": {"refund_holds": {"key": key, "amount_paise": amt, "kind": kind, "at": now_iso()}},
             "$inc": {"refund_hold_version": 1}})
        if res.modified_count == 1:
            return amt
    raise HTTPException(status_code=409, detail="Refunds on this order are changing right now. Please try again.")


MONEY_IN_STATES = ("paid", "partially_refunded", "refunded")


async def _activate_awaiting_hold(order_id: str, h: dict) -> int:
    """P03E-R06: the order's money is now in - reserve the waiting case's request, up to what is actually left (compare-and-set),
    then lower the case to what was reserved (never raised). Idempotent: only a hold still marked awaiting_cash is activated."""
    from cod_rules import refundable_total_paise
    for _ in range(8):
        o = await db.orders.find_one({"id": order_id}, {"_id": 0})
        cur = next((x for x in o.get("refund_holds") or [] if x.get("key") == h["key"]), None)
        if not cur or not cur.get("awaiting_cash"):
            return 0
        keys = {x.get("key") for x in o.get("refund_holds") or []}
        booked = set(o.get("refund_event_ids") or [])
        legacy = sum(c["amount_paise"] for c in await db.refund_cases.find(
            {"order_id": order_id, "status": {"$in": OPEN_CASE_STATES}},
            {"_id": 0, "amount_paise": 1, "source_key": 1, "confirming_reference": 1}).to_list(200)
            if c.get("source_key") not in keys and f"{order_id}:refund:{c.get('confirming_reference')}" not in booked)
        room = refundable_total_paise(o, paise_of(o, "total_paise", "total")) - paise_of(o, "refunded_paise", "refunded_amount") \
            - _holds_sum(o) - legacy
        amt = max(0, min(int(cur.get("requested_paise") or 0), room))
        ver = o.get("refund_hold_version")
        res = await db.orders.update_one(
            {"id": order_id, "refund_hold_version": ver, "refund_holds": {"$elemMatch": {"key": h["key"], "awaiting_cash": True}}},
            {"$set": {"refund_holds.$.amount_paise": amt, "refund_holds.$.awaiting_cash": False, "refund_holds.$.activated_at": now_iso()},
             "$inc": {"refund_hold_version": 1}})
        if res.modified_count != 1:
            continue
        _fault("activate_after_hold", order_id=order_id, key=h["key"])
        case = await db.refund_cases.find_one({"source_key": h["key"]}, {"_id": 0, "id": 1, "amount_paise": 1, "status": 1})
        if case and case["status"] in OPEN_CASE_STATES:
            now = now_iso()
            lowered = int(case["amount_paise"]) > amt
            await db.refund_cases.update_one(
                {"id": case["id"], "amount_paise": case["amount_paise"], "status": {"$in": OPEN_CASE_STATES}},
                {"$set": {"amount_paise": min(amt, int(case["amount_paise"])), "updated_at": now}, "$unset": {"awaiting_cash": ""},
                 "$push": {"events": {"status": case["status"], "at": now, "by": "system",
                                      "note": f"Cash recorded: {min(amt, int(case['amount_paise']))} paise reserved"
                                              + (f" of {case['amount_paise']} requested" if lowered else "")}}})
        return 1
    raise HTTPException(status_code=409, detail="Refunds on this order are changing right now. Please try again.")


async def sync_refund_holds(order_id: str, dry_run: bool = False) -> int:
    """Bring the order's reservations in line with its cases (idempotent; only ever releases or shrinks): an open case keeps a
    hold of exactly its amount; a confirmed / resolved case keeps none; a hold whose case was never created is dropped after
    HOLD_ORPHAN_SECONDS. Returns how many holds changed."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0, "refund_holds": 1, "payment_status": 1})
    changed = 0
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=HOLD_ORPHAN_SECONDS)).isoformat()
    money_in = (o or {}).get("payment_status") in MONEY_IN_STATES
    for h in (o or {}).get("refund_holds") or []:
        c = await db.refund_cases.find_one({"source_key": h["key"]}, {"_id": 0, "status": 1, "amount_paise": 1})
        if h.get("awaiting_cash") and money_in and c is not None and c["status"] in OPEN_CASE_STATES:
            changed += 1 if dry_run else await _activate_awaiting_hold(order_id, h)    # P03E-R06: cash is now in
            continue
        if h.get("awaiting_cash") and ((c is not None and c["status"] in OPEN_CASE_STATES) or (c is None and (h.get("at") or "") >= cutoff)):
            continue                                       # still waiting for the cash: reserves nothing, nothing to sync
        # (an awaiting hold whose case closed, or was never created, is released below like any other - 03-F audit #7)
        if h.get("activated_at") and c is not None and c["status"] in OPEN_CASE_STATES and \
                (await db.refund_cases.find_one({"source_key": h["key"], "awaiting_cash": True}, {"_id": 1})):
            # P03E-R06 crash repair: the hold was activated but the case was not yet lowered / un-flagged
            if dry_run:
                changed += 1
                continue
            r = await db.refund_cases.update_one({"source_key": h["key"], "awaiting_cash": True, "status": {"$in": OPEN_CASE_STATES},
                                                  "amount_paise": c["amount_paise"]},          # pinned to what was read (03-F audit #5)
                                                 {"$set": {"amount_paise": min(int(c["amount_paise"]), int(h["amount_paise"])), "updated_at": now_iso()},
                                                  "$unset": {"awaiting_cash": ""}})
            changed += r.modified_count
            continue
        if c is None and (h.get("at") or "") >= cutoff:
            continue                                       # its opener may still be creating the case
        if dry_run:                                        # count only: would this hold be released / shrunk?
            changed += 1 if (c is None or c["status"] not in OPEN_CASE_STATES or int(c["amount_paise"]) < int(h["amount_paise"])) else 0
            continue
        if c is None or c["status"] not in OPEN_CASE_STATES:
            r = await db.orders.update_one({"id": order_id, "refund_holds.key": h["key"]},
                                           {"$pull": {"refund_holds": {"key": h["key"]}}, "$inc": {"refund_hold_version": 1}})
        elif int(c["amount_paise"]) < int(h["amount_paise"]):
            r = await db.orders.update_one({"id": order_id, "refund_holds": {"$elemMatch": {"key": h["key"], "amount_paise": h["amount_paise"]}}},
                                           {"$set": {"refund_holds.$.amount_paise": int(c["amount_paise"])}, "$inc": {"refund_hold_version": 1}})
        else:
            continue
        changed += r.modified_count
    return changed


async def open_refund_case(order: dict, kind: str, amount_paise: int, reason: str, source_key: str, *, return_case_id: str = None,
                           vendor_id: str = None, extra: dict = None):
    """Open (once per source_key) a refund case in `awaiting_review`. Returns (case, created); (None, False) when nothing is left
    to promise (Programme 03-E: the amount is first reserved on the order - see `reserve_refund_hold`)."""
    from money_guard import ensure as _money_guard          # Programme 01 (B-004): fail closed without the unique indexes
    await _money_guard("refunds")
    existing = await db.refund_cases.find_one({"source_key": source_key}, {"_id": 0})
    if existing:
        return existing, False
    await sync_refund_holds(order["id"])
    requested = int(amount_paise)
    amount_paise = await reserve_refund_hold(order["id"], source_key, amount_paise, kind)
    hold = next((h for h in (await db.orders.find_one({"id": order["id"]}, {"_id": 0, "refund_holds": 1}) or {}).get("refund_holds") or []
                 if h.get("key") == source_key), None)
    awaiting = bool(hold and hold.get("awaiting_cash"))
    if awaiting:
        amount_paise = int(hold.get("requested_paise") or requested)     # P03E-R06: tracked at the request, ₹0 reserved
    if amount_paise <= 0:
        return None, False
    _fault("open_case_after_hold", order_id=order["id"], key=source_key)
    now = now_iso()
    case = {"id": new_id(), "number": await next_sequence("refund", "RFD", 6), "source_key": source_key, "order_id": order["id"],
            "order_number": order.get("order_number"), "user_id": order["user_id"], "kind": kind, "amount_paise": amount_paise,
            "currency": "INR", "status": "awaiting_review", "reason": reason, "return_case_id": return_case_id, "vendor_id": vendor_id,
            "method": "", "reference": "", "events": [{"status": "awaiting_review", "at": now, "by": "system", "note": reason}],
            "created_at": now, "updated_at": now, **(extra or {})}
    if awaiting:
        case["awaiting_cash"] = True                       # P03E-R06: nothing reserved until the cash is recorded
    try:
        await db.refund_cases.insert_one(dict(case))
    except DuplicateKeyError:
        return await db.refund_cases.find_one({"source_key": source_key}, {"_id": 0}), False
    if not awaiting:
        # Programme 03-F (P03E-R07): an opener that stalled after reserving may have had its hold dropped as orphaned before the
        # case existed. Re-check now that the case exists (idempotent per key); if less could be re-reserved, lower the case.
        held = await reserve_refund_hold(order["id"], source_key, amount_paise, kind)
        if held < amount_paise:
            await db.refund_cases.update_one({"id": case["id"], "amount_paise": amount_paise, "status": "awaiting_review"},
                                             {"$set": {"amount_paise": held, "updated_at": now_iso()},
                                              "$push": {"events": {"status": "awaiting_review", "at": now_iso(), "by": "system",
                                                                   "note": f"Reservation re-checked: {held} paise available"}}})
            case["amount_paise"] = held
    await _notify_admins("Refund to review", f"Order {order.get('order_number')}: refund case {case['number']} ({kind}) is waiting for review.",
                         meta={"refund_case": case["id"], "order_id": order["id"]})
    return case, True


async def initiate_case_as(case: dict, admin: dict, amount_paise: int, note: str, proposed_reference: str = "") -> dict:
    """Move an `awaiting_review` case to `initiated` on behalf of `admin` (the maker). A different finance admin confirms it.
    Used by the admin "Refund" action (Batch 12, audit C-4) so that action follows the same two-person rule."""
    now = now_iso()
    stored = await db.refund_cases.find_one({"id": case["id"]}, {"_id": 0, "amount_paise": 1}) or {}
    was = int(stored.get("amount_paise") or amount_paise)
    if amount_paise != was:
        # OWNER-APPROVED P03DC-OD-01: a refund is only ever started at the amount the case owes. Lowering it is a reduction
        # request (`request_reduction`) that a different finance administrator must approve first.
        raise HTTPException(status_code=409, detail="The refund amount changed. Refresh and try again; a lower amount needs an "
                                                    "approved reduction.")
    res = await db.refund_cases.update_one(
        {"id": case["id"], "status": "awaiting_review", "amount_paise": was},
        {"$set": {"status": "initiated", "method": "manual", "initiated_by": admin["id"],
                  "proposed_reference": proposed_reference, "updated_at": now},
         "$addToSet": {"initiators": admin["id"]},
         "$push": {"events": {"status": "initiated", "at": now, "by": admin["id"], "note": note or proposed_reference}}})
    if res.modified_count != 1:
        fresh = await db.refund_cases.find_one({"id": case["id"]}, {"_id": 0})
        if not fresh or fresh.get("status") != "initiated":
            raise HTTPException(status_code=409, detail="This refund is already being handled. Open it from Operations, Refunds.")
        return fresh
    return await db.refund_cases.find_one({"id": case["id"]}, {"_id": 0})


async def refundable_paise(order: dict) -> int:
    from cod_rules import refundable_total_paise     # a COD order accepted short can only be refunded what was collected
    return refundable_total_paise(order, paise_of(order, "total_paise", "total")) - paise_of(order, "refunded_paise", "refunded_amount")


OPEN_CASE_STATES = ["awaiting_review", "initiated", "failed"]
PAID_STATES = ("paid", "partially_refunded")


async def _open_case_total(order_id: str) -> int:
    """Refund already promised by cases that are still open (not yet paid out or closed)."""
    return sum(c["amount_paise"] for c in await db.refund_cases.find({"order_id": order_id, "status": {"$in": OPEN_CASE_STATES}},
                                                                    {"_id": 0, "amount_paise": 1}).to_list(100))


async def _uncovered_amount(o: dict, key: str, kind: str, intended: Optional[int], reason: str, vendor_id: str = None) -> int:
    """The G1 / P03B-R03 / G2 rule (unchanged): an obligation opens only for what other OPEN cases do not already promise.
    OWNER-APPROVED P03B-OD-02: the part those cases cover is now RECORDED on the order (`refund_coverage`, once per obligation
    key, before the obligation's own case is opened or its marker cleared), naming the covering cases. If one of them is later
    closed without a refund, `reopen_covered_obligations` re-opens that part. `intended` None = everything still refundable."""
    refundable = await refundable_paise(o)
    covering = await db.refund_cases.find({"order_id": o["id"], "status": {"$in": OPEN_CASE_STATES}},
                                          {"_id": 0, "id": 1, "amount_paise": 1}).to_list(100)
    want = refundable if intended is None else int(intended)
    amount = min(want, refundable - sum(c["amount_paise"] for c in covering))
    covered = min(want, refundable) - max(0, amount)
    if covered > 0 and covering:
        await db.orders.update_one(
            {"id": o["id"], "refund_coverage.key": {"$ne": key}},
            {"$push": {"refund_coverage": {"key": key, "kind": kind, "reason": reason, "vendor_id": vendor_id, "covered_paise": covered,
                                           "covering": [c["id"] for c in covering],
                                           # what each case promised WHEN it covered this (a later lowering cannot shrink a re-open)
                                           "covering_amounts": {c["id"]: int(c["amount_paise"]) for c in covering},
                                           "claims": [], "processed": [], "done": False, "at": now_iso()}}})
    return amount


def _value_with_tax(order: dict, value: int) -> int:
    """What the customer paid for goods worth `value` at line price. GST-inclusive orders (Decision 1): the line price already
    contains the tax. Older GST-exclusive orders: the line value plus its proportional share of the order's GST."""
    if order.get("prices_include_gst"):
        return value
    sub = paise_of(order, "subtotal_paise", "subtotal") or 1
    return value + mul_ratio(paise_of(order, "gst_paise", "gst_amount"), value, sub)


def _lines_refund_paise(order: dict, vendor_id: str) -> int:
    """One vendor's lines plus their share of the order's GST: the same basis as a return refund (_suggested_refund)."""
    value = sum(paise_of(li, "total_paise", "total") for li in order.get("items", []) if li.get("vendor_id") == vendor_id)
    return _value_with_tax(order, value)


async def settle_paid_cancellation(order_id: str, reason: str = "A paid order was cancelled"):
    """G1 (owner-approved): a PAID order that was cancelled gets ONE refund case (`cancel:<order>`, the same key the customer
    cancellation uses) for what is still refundable and not already promised by another open case, and the sales of the
    vendors whose fulfilment was cancelled are reversed once. No money moves: finance confirms the case as usual.
    Idempotent and re-run by the repair sweep from the `refund_due_cancel` marker written with the cancellation."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or o.get("status") != "cancelled" or o.get("needs_refund") or o.get("payment_status") not in PAID_STATES:
        return None
    # Programme 03-B: finish any restock intent written with the cancellation first (idempotent, exactly once per line), so the
    # vendor groups are in their final state before the sale reversals below - when the repair sweep runs this after a crash,
    # the cancellation's own restock step may not have run yet.
    if o.get("restock_intents"):
        await run_intents(order_id)
        o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    customer = o.get("cancel_reason") == "customer_cancelled"
    for f in o.get("fulfilments", []):
        # a customer may cancel only while every group is untouched, and every such group's sale is taken back (as before
        # Programme 03-B) - also on an older order whose restock step leaves the group status unchanged (review P03B-R05)
        if f.get("status") in ("cancelled", "rejected") or (customer and f.get("status") in PRE_DISPATCH):
            await L.post_sale_reversal(o, f["vendor_id"])
    _fault("settle_cancel_before_case", order_id=order_id)
    existing = await db.refund_cases.find_one({"source_key": f"cancel:{order_id}"}, {"_id": 0})
    case = existing
    if not existing:
        amount = await _uncovered_amount(o, f"cancel:{order_id}", "cancellation", None, reason)
        if amount > 0:
            case, _ = await open_refund_case(o, "cancellation", amount, reason, f"cancel:{order_id}")
    _fault("settle_cancel_before_marker_clear", order_id=order_id)
    await db.orders.update_one({"id": order_id}, {"$unset": {"refund_due_cancel": ""}})
    return case


async def settle_cod_excess(order_id: str):
    """Programme 03-E (owner-approved P03C-OD-02, option A): COD cash recorded above the amount legitimately due is owed back to
    the customer: ONE refund case (`codexcess:<order>`, kind `cod_excess`) for `cod_excess_paise`, reserved like every case.
    The marker `cod_excess_due` is written with the resolution; this clears it once the case exists (idempotent; the
    obligation sweep re-runs it after a crash). No money moves: finance confirms the case with the usual two-person rule."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or not o.get("cod_excess_due"):
        return None
    excess = int(o.get("cod_excess_paise") or 0)
    case = await db.refund_cases.find_one({"source_key": f"codexcess:{order_id}"}, {"_id": 0})
    if case is None and excess > 0 and o.get("payment_status") in PAID_STATES:
        case, _ = await open_refund_case(o, "cod_excess", excess, "Cash collected above the amount due (returned to the customer)",
                                         f"codexcess:{order_id}")
    _fault("settle_excess_before_marker_clear", order_id=order_id)
    await db.orders.update_one({"id": order_id, "cod_excess_due": True}, {"$unset": {"cod_excess_due": ""}})
    return case


async def settle_vendor_rejection(order_id: str, vendor_id: str):
    """G2 (owner-approved): a vendor rejected or cancelled its part of a PAID order. ONE refund case for that vendor's lines
    plus their GST share (`vreject:<order>:<vendor>`), capped by what is still refundable and not already promised; the
    vendor's sale is reversed once (by the fulfilment route). Unaffected vendors' lines are untouched. When every vendor
    group has been rejected or cancelled, the order itself becomes cancelled. Idempotent; re-run from `refund_due`."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or o.get("needs_refund") or o.get("payment_status") not in PAID_STATES:
        return None
    case = None
    # Programme 01 (B-001): goods returned to origin are the same obligation (the customer never received them) with their
    # own case kind and key, so reports can tell a courier return from a vendor refusal.
    grp = next((f for f in o.get("fulfilments", []) if f.get("vendor_id") == vendor_id), {})
    rto = grp.get("status") == "returned_to_origin"
    key = f"{'rto' if rto else 'vreject'}:{order_id}:{vendor_id}"
    already = await db.refund_cases.find_one({"source_key": key}, {"_id": 0})
    if already:
        case = already
    else:
        why = "The goods were returned to the seller undelivered" if rto else "The vendor could not fulfil a paid order"
        amount = await _uncovered_amount(o, key, "returned_to_origin" if rto else "vendor_rejection", _lines_refund_paise(o, vendor_id),
                                         why, vendor_id=vendor_id)
        if amount > 0:
            if rto:
                case, _ = await open_refund_case(o, "returned_to_origin", amount, "The goods were returned to the seller undelivered",
                                                 key, vendor_id=vendor_id)
            else:
                case, _ = await open_refund_case(o, "vendor_rejection", amount, "The vendor could not fulfil a paid order",
                                                 key, vendor_id=vendor_id)
    states = [f.get("status") for f in o.get("fulfilments", [])]
    if states and all(st in ("rejected", "cancelled") for st in states):
        await db.orders.update_one({"id": order_id, "status": {"$nin": ["cancelled", "delivered", "refunded"]}},
                                   {"$set": {"status": "cancelled", "cancel_reason": "vendor_rejected", "cancelled_at": now_iso(), "updated_at": now_iso()}})
    await db.orders.update_one({"id": order_id, "fulfilments.vendor_id": vendor_id}, {"$unset": {"fulfilments.$.refund_due": ""}})
    return case


async def ensure_cases_for_flagged_orders(limit: int = 200, dry_run: bool = False, max_seconds: Optional[float] = None) -> dict:
    """Every refund obligation has its case (created once, lazily; also run by the cron):
    late payments flagged `needs_refund`, paid orders cancelled by an admin (`refund_due_cancel`), and vendor groups of paid
    orders that ended without supplying - rejected, cancelled or returned to origin (`fulfilments.refund_due`). The markers are
    written atomically with the state change, so a crash between the change and the case creation is repaired here.

    Programme 01 (B-005): each kind used to stop after `limit` orders; each is now a resumable keyset sweep over all of them
    (`limit` is the page size). Cases are opened under their unique source key, so a repeat never opens a second one."""
    from sweeps import run_sweep
    out = {}

    async def late(o, dry):
        if await db.refund_cases.find_one({"source_key": f"late:{o['id']}"}, {"_id": 1}):
            return "skipped"
        if await db.refund_cases.find_one({"order_id": o["id"], "reopen.obligation_key": f"late:{o['id']}"}, {"_id": 1}):
            # P03B-OD-02: the late obligation was re-opened as its own case; writing THAT off (two people) is final (review #3)
            return "skipped"
        # Programme 03-B (review P03B-R03): what another open case already promises is not promised twice (same rule as the
        # cancellation case); if that case is later closed without paying, the next run opens the remainder.
        if dry:
            # (a dry run writes nothing - not even the coverage record)
            return "eligible" if await refundable_paise(o) - await _open_case_total(o["id"]) > 0 else "skipped"
        why = o.get("needs_refund_reason") or "paid_after_cancellation"
        amount = await _uncovered_amount(o, f"late:{o['id']}", "late_payment", None, why)
        if amount <= 0:
            return "skipped"
        await open_refund_case(o, "late_payment", amount, o.get("needs_refund_reason") or "paid_after_cancellation", f"late:{o['id']}")
        return "updated"
    out["late_payment"] = await run_sweep("refund_obligations_late", "orders",
                                          {"needs_refund": True, "payment_status": {"$in": ["paid", "partially_refunded"]}},
                                          late, batch=limit, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0})

    async def not_supplied(o, dry):
        due = [f for f in o.get("fulfilments", []) if f.get("refund_due")]
        if not due:
            return "skipped"
        if dry:
            return "eligible"
        for f in due:
            # Programme 01 (B-001): a crash between the transition and the sale reversal is repaired here too (idempotent).
            await L.post_sale_reversal(o, f["vendor_id"])
            await settle_vendor_rejection(o["id"], f["vendor_id"])
        return "updated"
    out["not_supplied"] = await run_sweep("refund_obligations_not_supplied", "orders", {"fulfilments.refund_due": True}, not_supplied,
                                          batch=limit, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0, "id": 1, "fulfilments": 1})

    async def cancelled(o, dry):
        if dry:
            return "eligible"
        await settle_paid_cancellation(o["id"])
        return "updated"
    out["paid_cancellation"] = await run_sweep("refund_obligations_cancel", "orders", {"refund_due_cancel": True}, cancelled,
                                               batch=limit, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0, "id": 1})

    async def cod_excess(o, dry):
        if dry:
            return "eligible"
        await settle_cod_excess(o["id"])
        return "updated"
    out["cod_excess"] = await run_sweep("refund_obligations_cod_excess", "orders", {"cod_excess_due": True}, cod_excess,
                                        batch=limit, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0, "id": 1})

    async def reopen(o, dry):
        # OWNER-APPROVED P03B-OD-02: an obligation another case covered is re-opened once that case is closed without a refund
        # (the write-off approval does it at once; this repairs an interrupted one and any race with the coverage record)
        return ("eligible" if dry else "updated") if await reopen_covered_obligations(o["id"], dry_run=dry) else "skipped"
    out["reopen_covered"] = await run_sweep("refund_obligations_reopen", "orders", {"refund_coverage.done": False},
                                            reopen, batch=limit, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0, "id": 1})

    async def holds(o, dry):
        # Programme 03-E (E1): reservations left too large by an interrupted case change are released / shrunk (never grown)
        if dry:
            return "eligible" if await sync_refund_holds(o["id"], dry_run=True) else "skipped"
        return "updated" if await sync_refund_holds(o["id"]) else "skipped"
    out["refund_holds"] = await run_sweep("refund_holds_sync", "orders", {"refund_holds.0": {"$exists": True}}, holds,
                                          batch=limit, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0, "id": 1})
    return out


async def confirm_open_cases_for_order(order_id: str, refund: dict, admin_id: str):
    """The legacy one-step Refund action (reference mandatory) also closes any open case it satisfies."""
    async for c in db.refund_cases.find({"order_id": order_id, "status": {"$in": ["awaiting_review", "initiated"]}}, {"_id": 0}):
        if refund["amount_paise"] >= c["amount_paise"] or refund.get("closes_order"):
            await db.refund_cases.update_one(
                {"id": c["id"], "status": c["status"]},
                {"$set": {"status": "confirmed", "confirmation_type": "manual_reconciliation", "reference": refund.get("reference", ""),
                          "refund_event": refund["id"], "confirmed_by": admin_id, "updated_at": now_iso()},
                 "$push": {"events": {"status": "confirmed", "at": now_iso(), "by": admin_id, "note": "Recorded via the Refund action"}}})
            if c.get("return_case_id"):
                await _return_refunded(c["return_case_id"])


async def _return_refunded(return_case_id: str):
    await db.return_cases.update_one({"id": return_case_id, "status": {"$in": ["inspected", "refund_pending"]}},
                                     {"$set": {"status": "refunded", "updated_at": now_iso()},
                                      "$push": {"events": {"status": "refunded", "at": now_iso(), "by": "system", "note": "Refund confirmed"}}})


# ---------------------------------------------------------------- OWNER-APPROVED P03B-OD-02: re-opening a covered obligation
# When a case that covered (part of) another obligation is closed WITHOUT a refund, that part is owed again: ONE new case per
# (obligation, closed case) - source key `reopen:<obligation key>:<closed case id>` (unique), of the obligation's own kind - for
#     min(coverage not yet re-opened, the closed case's amount not yet re-opened elsewhere, refundable - open cases).
# Duplicates are impossible three ways: the unique key; the amount cap above; and the order's reservation invariant
# (refunded + reservations <= refundable, enforced by compare-and-set in `reserve_refund_hold`), which every case passes.
# A case that is the obligation's OWN case being written off (two-person, P0-02) is a deliberate decision and re-opens nothing.
REOPEN_PREFIX = "reopen:"


async def _reopen_one(order_id: str, entry_key: str, closed: dict) -> int:
    """Open the re-opened case for one (obligation, closed case). Returns 1 when one was created. Idempotent and concurrency-safe:
    the amount is first CLAIMED on the order's coverage record (compare-and-set on `refund_coverage_version`, so two re-opens of
    the same obligation - e.g. two covering cases written off at once - can never both take the same covered amount), then the
    case is opened for exactly the claim; a crash in between is finished from the claim by the next run."""
    key = f"{REOPEN_PREFIX}{entry_key}:{closed['id']}"
    if await db.refund_cases.find_one({"source_key": key}, {"_id": 1}):
        return 0
    for _ in range(8):
        o = await db.orders.find_one({"id": order_id}, {"_id": 0})
        entry = next((e for e in (o or {}).get("refund_coverage") or [] if e.get("key") == entry_key), None)
        if not o or entry is None:
            return 0
        claim = next((c for c in entry.get("claims") or [] if c.get("key") == key), None)
        if claim:
            break
        if o.get("payment_status") not in PAID_STATES:
            return 0
        await sync_refund_holds(order_id)            # the closed case's reservation is released first (idempotent)
        by_entry = sum(int(c["amount_paise"]) for c in entry.get("claims") or [])
        by_case = sum(int(c["amount_paise"]) for e in o.get("refund_coverage") or [] for c in e.get("claims") or []
                      if c.get("closed_case_id") == closed["id"])
        covered_by_it = int((entry.get("covering_amounts") or {}).get(closed["id"], closed.get("original_amount_paise")
                                                                       or closed.get("amount_paise") or 0))
        amount = min(int(entry["covered_paise"]) - by_entry, covered_by_it - by_case,
                     await refundable_paise(o) - await _open_case_total(order_id))
        if amount <= 0:
            return 0
        ver = o.get("refund_coverage_version")
        r = await db.orders.update_one(
            {"id": order_id, "refund_coverage.key": entry_key,
             "refund_coverage_version": ver if ver is not None else {"$exists": False}},
            {"$push": {"refund_coverage.$.claims": {"key": key, "closed_case_id": closed["id"], "amount_paise": amount, "at": now_iso()}},
             "$inc": {"refund_coverage_version": 1}})
        if r.modified_count == 1:
            claim = {"key": key, "amount_paise": amount}
            break
    else:
        raise RuntimeError(f"re-open claim for {key} kept conflicting; retried by the sweep")
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    reason = (f"Re-opened: refund case {closed.get('number')} that covered this {entry['kind'].replace('_', ' ')} refund "
              f"was closed without a refund")
    info = {"obligation_key": entry_key, "closed_case_id": closed["id"], "closed_case_number": closed.get("number"),
            "covered_paise": int(entry["covered_paise"]), "at": now_iso()}
    _fault("reopen_before_case", order_id=order_id, key=key)
    case, created = await open_refund_case(o, entry["kind"], int(claim["amount_paise"]), reason, key, vendor_id=entry.get("vendor_id"),
                                           extra={"reopen": info})
    if case is None:
        # money that is owed again but could not be reserved now: left unprocessed, retried by the sweep and reported
        raise RuntimeError(f"re-opened refund for {entry_key} could not be reserved yet")
    if created:
        await log_audit(None, "refund_obligation_reopened", "refund_case", case["id"],
                        new_value={"order_id": order_id, "amount_paise": case["amount_paise"], **info})
        await _notify_admins("Refund owed again",
                             f"Order {o.get('order_number')}: refund case {closed.get('number')} was closed without a refund, so the "
                             f"{entry['kind'].replace('_', ' ')} refund it covered is owed again - new case {case['number']}.",
                             meta={"refund_case": case["id"], "order_id": order_id})
    return 1 if created else 0


async def reopen_covered_obligations(order_id: str, dry_run: bool = False) -> int:
    """For each recorded coverage on the order: every covering case that is now closed is processed once - closed WITHOUT a
    refund re-opens its part (`_reopen_one`); paid (confirmed / closed as refunded) covered it for real. An entry is done when
    all its covering cases are processed. Returns how many re-opened cases were created (dry run: how many are due).
    Safe to run any number of times, concurrently, and after a crash at any point."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0, "refund_coverage": 1})
    n = 0
    for entry in (o or {}).get("refund_coverage") or []:
        if entry.get("done"):
            continue
        waiting = False
        for cid in entry.get("covering") or []:
            if cid in (entry.get("processed") or []):
                continue
            c = await db.refund_cases.find_one({"id": cid}, {"_id": 0})
            if c is not None and c["status"] in OPEN_CASE_STATES:
                waiting = True
                continue
            if c is not None and c["status"] == "resolved" and c.get("outcome") == "no_refund":
                if dry_run:
                    if not await db.refund_cases.find_one({"source_key": f"{REOPEN_PREFIX}{entry['key']}:{cid}"}, {"_id": 1}):
                        n += 1
                    continue
                n += await _reopen_one(order_id, entry["key"], c)
            if not dry_run:
                await db.orders.update_one({"id": order_id, "refund_coverage.key": entry["key"]},
                                           {"$addToSet": {"refund_coverage.$.processed": cid}})
        if not waiting and not dry_run:
            await db.orders.update_one({"id": order_id, "refund_coverage.key": entry["key"]}, {"$set": {"refund_coverage.$.done": True}})
    return n


# ---------------------------------------------------------------- OWNER-APPROVED P0-02: a write-off needs two people
async def _refuse_if_booked(case: dict):
    """A confirmation was started; if its refund was recorded it must be finished, not abandoned."""
    if case["status"] == "initiated" and case.get("confirming_reference"):
        if await db.order_refunds.find_one({"id": f"{case['order_id']}:refund:{case['confirming_reference']}",
                                            "status": {"$ne": "rejected"}}, {"_id": 1}):     # a rejected booking booked nothing
            raise HTTPException(status_code=409, detail=f"A refund was already recorded with reference {case['confirming_reference']}. "
                                                        "Finish the confirmation with that reference.")


async def request_writeoff(case: dict, admin: dict, note: str, request: Request) -> dict:
    """Closing a refund case WITHOUT a refund removes what the customer is owed, so it is only REQUESTED here (the maker). A
    different finance administrator approves it in Operations, Approvals; only then is the case closed (`execute_writeoff`)."""
    from financial_approvals import submit_for_target
    await _refuse_if_booked(case)
    summary = {"case": case.get("number"), "order": case.get("order_number") or case["order_id"], "kind": case.get("kind"),
               "amount": paise_to_float(case["amount_paise"]), "case_status": case["status"]}
    if case.get("original_amount_paise") and int(case["original_amount_paise"]) > int(case["amount_paise"]):
        summary["original_amount"] = paise_to_float(case["original_amount_paise"])         # lowered earlier: shown to the approver
    payload = {"case_id": case["id"], "note": note, "status": case["status"], "amount_paise": case["amount_paise"],
               "confirming_reference": case.get("confirming_reference")}
    out = await submit_for_target("refund_writeoff", case["id"], payload, admin, note, request, summary)
    if not out.get("already"):
        await log_audit(admin, "refund_case_writeoff_requested", "refund_case", case["id"],
                        old_value={"status": case["status"]}, new_value={"approval_id": out["approval"]["id"], "note": note,
                                                                         "amount_paise": case["amount_paise"]}, request=request)
    return {**out, "case_id": case["id"]}


async def execute_writeoff(a: dict, checker: dict, request: Optional[Request]) -> dict:
    """The approved write-off (the approval framework has already refused the maker as checker). Compare-and-set on the case's
    state and amount; idempotent (an interrupted approval that is finished again applies once). Then the reservation is released
    and any obligation this case covered is re-opened (P03B-OD-02; the sweep repeats both after a crash)."""
    cid = a["payload"]["case_id"]
    applied = False
    for _ in range(4):
        case = await db.refund_cases.find_one({"id": cid}, {"_id": 0})
        if not case:
            raise HTTPException(status_code=404, detail="Refund case not found.")
        if (case.get("writeoff") or {}).get("approval_id") == a["id"]:
            break                                          # already applied by this approval (finishing an interrupted one)
        p = a["payload"]
        if case["status"] not in OPEN_CASE_STATES or ("status" in p and (case["status"] != p["status"]
                                                                          or case["amount_paise"] != p["amount_paise"]
                                                                          or case.get("confirming_reference") != p.get("confirming_reference"))):
            # review #2: the approver approved the case as the maker saw it; a case that moved on (started, paid, lowered,
            # confirmed) is never written off on that approval - request it again if still right
            raise HTTPException(status_code=409, detail=f"Refund case {case.get('number')} changed after the write-off was requested "
                                                        f"(now '{case['status']}'), so it is not written off. Nothing was changed.")
        await _refuse_if_booked(case)
        now = now_iso()
        wo = {"approval_id": a["id"], "requested_by": a["maker_id"], "approved_by": checker["id"], "reason": a.get("reason"),
              "requested_at": a.get("created_at"), "approved_at": now, "amount_paise": case["amount_paise"], "from_status": case["status"],
              **({"original_amount_paise": case["original_amount_paise"]} if case.get("original_amount_paise") else {})}
        update = {"$set": {"status": "resolved", "outcome": "no_refund", "resolved_by": checker["id"], "writeoff": wo, "updated_at": now},
                  "$push": {"events": {"status": "resolved", "at": now, "by": checker["id"],
                                       "note": f"Closed without refund (requested by {a['maker_id']}, approved by {checker['id']}): "
                                               f"{a.get('reason')}"}}}
        if case.get("confirming_reference"):
            update["$unset"] = {"confirming_reference": "", "confirming_by": "", "confirming_at": ""}
        cref = case.get("confirming_reference")
        r = await db.refund_cases.update_one({"id": cid, "status": case["status"], "amount_paise": case["amount_paise"],
                                              "confirming_reference": cref if cref else {"$exists": False},
                                              "writeoff": {"$exists": False}}, update)
        if r.modified_count == 1:
            applied = True
            break
    else:
        raise HTTPException(status_code=503, detail="The refund case kept changing while it was being closed.")
    _fault("writeoff_after_resolve", case_id=cid)
    await sync_refund_holds(case["order_id"])
    if applied or not await db.audit_logs.find_one({"entity_id": cid, "action": "refund_case_resolve"}, {"_id": 1}):
        await log_audit(checker, "refund_case_resolve", "refund_case", cid,
                        old_value={"status": case["status"] if applied else (case.get("writeoff") or {}).get("from_status")},
                        new_value={"status": "resolved", "outcome": "no_refund", "approval_id": a["id"], "requested_by": a["maker_id"],
                                   "amount_paise": case["amount_paise"], **({} if applied else {"recovered": True})}, request=request)
    reopened = 0
    try:
        reopened = await reopen_covered_obligations(case["order_id"])
    except Exception:                                      # the write-off stands; the obligation sweep finishes the re-opening
        import logging
        logging.getLogger("homegenies").exception("re-opening obligations after write-off of case %s deferred to the sweep", cid)
    return {"case_id": cid, "outcome": "no_refund", "reopened": reopened,
            "message": "Case closed without refund." + (" A refund it covered is owed again (new case opened)." if reopened else "")}


# ---------------------------------------------------------------- OWNER-APPROVED P03DC-OD-01: a reduction needs two people
REDUCTION_ROLES = ("super_admin", "accounts_admin")      # the finance roles; support / plain admin may only start at the full amount
REDUCIBLE_STATES = ("awaiting_review", "failed")          # never while a refund is in flight (initiated) or after it was paid
REDUCTION_REASON_MIN = 10


def rupees_text(paise: int) -> str:
    """Integer paise -> "₹1,234.56" with integer arithmetic only."""
    p = int(paise or 0)
    return f"{'-' if p < 0 else ''}₹{abs(p) // 100:,}.{abs(p) % 100:02d}"


def reduction_reason(text: str) -> str:
    """A meaningful reason: at least 10 characters including two real words of 3+ letters (not "x" * 10, ".........." or
    "a b c d e f")."""
    r = " ".join((text or "").split())
    words = [w for w in r.split(" ") if sum(ch.isalpha() for ch in w) >= 3]
    if len(r) < REDUCTION_REASON_MIN or len(words) < 2:
        raise HTTPException(status_code=400, detail="Give a clear reason for lowering this refund (at least 10 characters, in words).")
    return r


async def request_reduction(case: dict, admin: dict, proposed_paise: int, reason: str, request: Optional[Request]) -> dict:
    """The MAKER step of a refund reduction, shared by every backend path that can ask for a lower amount (the refund-case
    action and the admin order-refund action). Only a finance administrator may ask; a reason is required. Nothing changes on
    the case or its reservation: a request is recorded, bound to the case exactly as read (status, amount, last update), and a
    DIFFERENT finance administrator approves it in Operations, Approvals (`execute_reduction`)."""
    from financial_approvals import submit_for_target
    if admin.get("role") not in REDUCTION_ROLES:
        raise HTTPException(status_code=403, detail="Only a finance administrator can lower a refund amount. Start the refund at the "
                                                    "full amount, or ask finance to request a reduction.")
    why = reduction_reason(reason)
    case = await db.refund_cases.find_one({"id": case["id"]}, {"_id": 0}) or case      # bind to the stored case, not a caller's copy
    if case["status"] not in REDUCIBLE_STATES:
        raise HTTPException(status_code=409, detail=f"A refund can only be lowered while it is awaiting review or failed (this one is "
                                                    f"'{case['status']}').")
    current = int(case["amount_paise"])
    proposed = int(proposed_paise)
    if proposed <= 0 or proposed >= current:
        raise HTTPException(status_code=400, detail=f"The reduced amount must be between ₹0.01 and less than {rupees_text(current)}. "
                                                    "To close a case without any refund, use Close without refund.")
    waiting = await db.financial_approvals.find_one({"kind": "refund_reduction", "target": case["id"],
                                                     "status": {"$in": ["pending", "approving"]}}, {"_id": 0})
    if waiting and int((waiting.get("payload") or {}).get("proposed_amount_paise", -1)) != proposed:
        raise HTTPException(status_code=409, detail=f"A reduction of this refund to "
                                                    f"{rupees_text(waiting['payload']['proposed_amount_paise'])} is already waiting "
                                                    "for approval. Approve or reject it first.")
    if await db.financial_approvals.find_one({"kind": "refund_writeoff", "target": case["id"], "status": {"$in": ["pending", "approving"]}},
                                             {"_id": 1}):
        raise HTTPException(status_code=409, detail="Closing this case without a refund is waiting for approval. Approve or reject "
                                                    "that first.")
    original = int(case.get("original_amount_paise") or current)
    payload = {"case_id": case["id"], "order_id": case["order_id"], "status": case["status"], "amount_paise": current,
               "updated_at": case.get("updated_at"), "proposed_amount_paise": proposed, "original_amount_paise": original}
    summary = {"case": case.get("number"), "order": case.get("order_number") or case["order_id"], "kind": case.get("kind"),
               "case_status": case["status"], "owed_now": paise_to_float(current), "lower_to": paise_to_float(proposed),
               "reduced_by": paise_to_float(current - proposed),
               "current_amount_paise": current, "proposed_amount_paise": proposed,
               **({"original_amount": paise_to_float(original), "original_amount_paise": original} if original > current else {})}
    out = await submit_for_target("refund_reduction", case["id"], payload, admin, why, request, summary)
    if not out.get("already"):
        await log_audit(admin, "refund_case_reduction_requested", "refund_case", case["id"],
                        old_value={"status": case["status"], "amount_paise": current},
                        new_value={"approval_id": out["approval"]["id"], "proposed_amount_paise": proposed, "original_amount_paise": original,
                                   "reason": why}, request=request)
    msg = ("Reduction requested. A different finance administrator must approve it; until then the refund stays at "
           f"{rupees_text(current)} and nothing was started.")
    return {**out, "case_id": case["id"], "message": out.get("message") if out.get("already") else msg}


async def execute_reduction(a: dict, checker: dict, request: Optional[Request]) -> dict:
    """The approved reduction (the approval framework has already refused the maker as checker). The case is lowered only if it
    is still exactly as reviewed (status, amount, last update) - otherwise the approval is refused and nothing changes. The case
    update and its history entry are one single-document write, keyed on the approval id (an interrupted approval finished again
    applies once); the reservation then shrinks to the new amount (`sync_refund_holds`, repeated by the sweep after a crash, so
    it is never smaller than the case)."""
    p = a["payload"]
    cid = p["case_id"]
    case = await db.refund_cases.find_one({"id": cid}, {"_id": 0})
    if not case:
        raise HTTPException(status_code=404, detail="Refund case not found.")
    done = next((ch for ch in case.get("amount_changes") or [] if ch.get("approval_id") == a["id"]), None)
    applied = False
    if not done:
        if (case["status"] != p["status"] or int(case["amount_paise"]) != int(p["amount_paise"])
                or case.get("updated_at") != p.get("updated_at") or case["status"] not in REDUCIBLE_STATES):
            raise HTTPException(status_code=409, detail=f"Refund case {case.get('number')} changed after the reduction was requested "
                                                        f"(now '{case['status']}', {rupees_text(case['amount_paise'])}), so it was not "
                                                        "lowered. Nothing was changed; request it again if still right.")
        now = now_iso()
        done = {"from": int(p["amount_paise"]), "to": int(p["proposed_amount_paise"]), "by": a["maker_id"], "requested_by": a["maker_id"],
                "approved_by": checker["id"], "reason": a.get("reason"), "requested_at": a.get("created_at"), "approved_at": now,
                "approval_id": a["id"], "case_status": case["status"]}
        original = int(case.get("original_amount_paise") or p["amount_paise"])
        r = await db.refund_cases.update_one(
            {"id": cid, "status": p["status"], "amount_paise": p["amount_paise"], "updated_at": p.get("updated_at"),
             "amount_changes.approval_id": {"$ne": a["id"]}},
            {"$set": {"amount_paise": int(p["proposed_amount_paise"]), "original_amount_paise": original, "updated_at": now},
             "$push": {"amount_changes": done}})
        if r.modified_count != 1:
            fresh = await db.refund_cases.find_one({"id": cid}, {"_id": 0}) or {}
            done = next((ch for ch in fresh.get("amount_changes") or [] if ch.get("approval_id") == a["id"]), None)
            if not done:
                raise HTTPException(status_code=409, detail=f"Refund case {case.get('number')} changed while the reduction was being "
                                                            "approved, so it was not lowered. Nothing was changed.")
        else:
            applied = True
    _fault("reduction_after_case", case_id=cid)
    await sync_refund_holds(case["order_id"])     # the reservation follows the approved amount (never before the approval)
    if applied or not await db.audit_logs.find_one({"entity_id": cid, "action": "refund_case_reduce", "new_value.approval_id": a["id"]},
                                                   {"_id": 1}):
        await log_audit(checker, "refund_case_reduce", "refund_case", cid,
                        old_value={"status": done["case_status"], "amount_paise": done["from"]},
                        new_value={"amount_paise": done["to"], "original_amount_paise": int(p.get("original_amount_paise") or done["from"]),
                                   "reduced_by_paise": done["from"] - done["to"], "reason": done["reason"],
                                   "requested_by": done["requested_by"], "requested_at": done["requested_at"],
                                   "approved_by": done["approved_by"], "approved_at": done["approved_at"], "approval_id": a["id"],
                                   **({} if applied else {"recovered": True})}, request=request)
    return {"case_id": cid, "outcome": "reduced",
            "message": f"Refund lowered from {rupees_text(done['from'])} to {rupees_text(done['to'])}. It can now be started at the new amount."}


@router.get("/admin/refund-cases")
async def list_refund_cases(state: Optional[str] = None, page: int = 1, page_size: int = 25, admin: dict = Depends(require_admin)):
    page, page_size = clamp_page(page, page_size)
    await ensure_cases_for_flagged_orders(max_seconds=3)        # B-005: bounded here; the cron finishes any remainder
    groups = {"open": ["awaiting_review", "initiated", "failed"], "closed": ["confirmed", "resolved"]}
    if state and state not in groups and state not in ("awaiting_review", "initiated", "confirmed", "failed", "resolved"):
        raise HTTPException(status_code=400, detail="Unknown state.")
    q = {"status": {"$in": groups[state]}} if state in groups else ({"status": state} if state else {})
    total = await db.refund_cases.count_documents(q)
    rows = await db.refund_cases.find(q, {"_id": 0}).sort("created_at", 1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    counts = {s: await db.refund_cases.count_documents({"status": s}) for s in ("awaiting_review", "initiated", "confirmed", "failed", "resolved")}
    # P03DC-OD-01: a reduction waiting for approval is shown on its case (the case itself still owes the full amount)
    waiting = {a["target"]: a async for a in db.financial_approvals.find(
        {"kind": "refund_reduction", "status": {"$in": ["pending", "approving"]}, "target": {"$in": [r["id"] for r in rows]}},
        {"_id": 0, "id": 1, "target": 1, "payload.proposed_amount_paise": 1, "maker_id": 1, "created_at": 1})}
    items = []
    for r in rows:
        v = _view(r)
        if r["id"] in waiting:
            w = waiting[r["id"]]
            v["pending_reduction"] = {"approval_id": w["id"], "proposed_amount_paise": w["payload"]["proposed_amount_paise"],
                                      "requested_by": w.get("maker_id"), "requested_at": w.get("created_at")}
        items.append(v)
    return {"items": items, "counts": counts, **page_meta(total, page, page_size)}


class RefundAction(BaseModel):
    action: str                         # initiate | confirm | fail | retry | resolve | reduce
    method: str = Field(default="", max_length=40)
    reference: str = Field(default="", max_length=120)
    confirmation_type: str = ""         # provider | manual_reconciliation
    note: str = Field(default="", max_length=300)
    amount: Optional[float] = None      # rupees; "reduce" (or initiate / retry below the case amount) requests a reduction


REFUND_FLOW = {"awaiting_review": {"initiated", "resolved"}, "initiated": {"confirmed", "failed", "resolved"}, "failed": {"initiated", "resolved"},
               "confirmed": {"resolved"}, "resolved": set()}


async def verify_provider_refund(order: dict, reference: str):
    """Hook for payment-provider verification. Returns (verified, detail). No provider refund API is wired up yet, so this
    never claims verification it cannot perform."""
    return False, "Provider refund verification is not configured; use manual reconciliation with a reference and note."


BOOKING_FAILURE_TEXT = {
    "exceeds_refundable": "The order no longer has this much left to refund (another refund was booked). Mark this case failed and "
                          "initiate it again with the correct amount.",
    "nothing_refundable": "Nothing is left to refund on this order. Close the case with a note instead.",
    "order_not_refundable": "This order is not in a refundable payment state.",
    "zero_amount": "A refund of zero cannot be confirmed. Close the case with a note instead.",
    "booking_rejected": "The refund could not be booked against the order. Nothing was recorded; check the amount and try again."}


async def _release_claim(case_id: str, ref: str):
    await db.refund_cases.update_one({"id": case_id, "confirming_reference": ref},
                                     {"$unset": {"confirming_reference": "", "confirming_by": "", "confirming_at": ""}})


async def _booking_failed(case: dict, admin: dict, ref: str, why: str, request: Request):
    """Programme 01 (B-002): nothing was booked. Release the confirmation claim (so the case can be corrected or retried, even
    with the same reference), record why on the case, audit it, and refuse the confirmation. The case stays open."""
    now = now_iso()
    await db.refund_cases.update_one(
        {"id": case["id"], "confirming_reference": ref},
        {"$unset": {"confirming_reference": "", "confirming_by": "", "confirming_at": ""},
         "$set": {"last_booking_error": {"reason": why, "reference": ref, "at": now, "by": admin["id"]}, "updated_at": now},
         "$push": {"events": {"status": "booking_rejected", "at": now, "by": admin["id"], "note": f"{why} (ref {ref})"}}})
    await log_audit(admin, "refund_case_booking_rejected", "refund_case", case["id"],
                    new_value={"reason": why, "reference": ref, "amount_paise": case["amount_paise"], "order_id": case["order_id"]},
                    request=request)
    raise HTTPException(status_code=409, detail=BOOKING_FAILURE_TEXT.get(why, BOOKING_FAILURE_TEXT["booking_rejected"]))


@router.post("/admin/refund-cases/{case_id}/action")
async def refund_case_action(case_id: str, body: RefundAction, request: Request, admin: dict = Depends(require_admin)):
    case = await db.refund_cases.find_one({"id": case_id}, {"_id": 0})
    if not case:
        raise HTTPException(status_code=404, detail="Refund case not found.")
    if body.action == "reduce":
        # OWNER-APPROVED P03DC-OD-01: request a lower amount (approved by a different finance administrator before it applies)
        if body.amount is None:
            raise HTTPException(status_code=400, detail="Give the reduced refund amount.")
        return await request_reduction(case, admin, to_paise(body.amount), body.note, request)
    target = {"initiate": "initiated", "retry": "initiated", "confirm": "confirmed", "fail": "failed", "resolve": "resolved"}.get(body.action)
    if not target or target not in REFUND_FLOW[case["status"]]:
        raise HTTPException(status_code=400, detail=f"Cannot {body.action} a refund case that is '{case['status']}'.")
    note = body.note.strip()
    now = now_iso()
    sets = {"status": target, "updated_at": now}
    if target == "initiated":
        order = await db.orders.find_one({"id": case["order_id"]}, {"_id": 0})
        if (order or {}).get("payment_status") not in PAID_STATES:
            # Programme 03-D (review F1): a refund case can exist before the order's money is recorded (e.g. a return on a COD
            # order whose cash is not confirmed yet) - recording the obligation is unchanged. STARTING the refund (the maker step
            # that leads to paying the customer) waits until the money is recorded, so cash the platform does not hold is never
            # paid out. (Confirmation was already impossible: the booking needs money in.)
            raise HTTPException(status_code=409, detail="This order's payment is not recorded yet (for cash on delivery: the cash "
                                                        "collection is not confirmed), so this refund cannot be started yet.")
        room = await refundable_paise(order)
        amt = to_paise(body.amount) if body.amount is not None else case["amount_paise"]
        if amt <= 0 or amt > case["amount_paise"]:
            raise HTTPException(status_code=400, detail="Amount must be between 0.01 and the case amount.")
        if amt < case["amount_paise"]:
            # OWNER-APPROVED P03DC-OD-01: asking for a lower amount is a REDUCTION REQUEST (finance roles only, reason required,
            # approved by a different finance administrator). Nothing is started and the case keeps its amount until approval.
            return await request_reduction(case, admin, amt, note, request)
        if amt > room:
            raise HTTPException(status_code=400, detail="Amount must be between 0.01 and the original case amount / refundable balance.")
        # Batch 12 (audit L1): the FIRST initiator stays the initiator through fail -> retry, and everyone who initiated is
        # recorded, so a retry by a colleague cannot launder the maker-checker rule.
        sets.update({"method": (body.method or "manual").strip(), "initiated_by": case.get("initiated_by") or admin["id"]})
    elif target == "failed":
        if len(note) < 5:
            raise HTTPException(status_code=400, detail="A reason is required.")
    elif target == "resolved":
        if admin.get("role") not in FINANCE_ROLES:      # closing a refund decision is a finance decision (owner-approved G3)
            raise HTTPException(status_code=403, detail="Finance access required to close a refund case.")
        if len(note) < 5:
            raise HTTPException(status_code=400, detail="A closing note is required.")
        if case["status"] != "confirmed":
            # OWNER-APPROVED P0-02: closing WITHOUT a refund (a write-off) is requested here and applied only after a
            # different finance administrator approves it. Closing a confirmed (paid) case stays a single step.
            return await request_writeoff(case, admin, note, request)
        sets.update({"resolved_by": admin["id"], "outcome": "refunded"})
    elif target == "confirmed":
        if admin["id"] in ({case.get("initiated_by")} | set(case.get("initiators") or [])):
            # Decision 4 (maker-checker): the admin who initiated the refund cannot also confirm that the money went out.
            raise HTTPException(status_code=403, detail="A different finance admin must confirm a refund you initiated.")
        if admin.get("role") not in FINANCE_ROLES:
            raise HTTPException(status_code=403, detail="Finance access required to confirm a refund.")
        ref = body.reference.strip()
        if len(ref) < 3:
            raise HTTPException(status_code=400, detail="The refund reference (UTR / provider refund id) is required.")
        if body.confirmation_type == "provider":
            order = await db.orders.find_one({"id": case["order_id"]}, {"_id": 0})
            ok, detail = await verify_provider_refund(order, ref)
            if not ok:
                raise HTTPException(status_code=409, detail=detail)
        elif body.confirmation_type == "manual_reconciliation":
            if len(note) < 10:
                raise HTTPException(status_code=400, detail="Manual reconciliation needs a note (10+ characters) explaining how the payment return was verified.")
        else:
            raise HTTPException(status_code=400, detail="confirmation_type must be 'provider' or 'manual_reconciliation'.")
        from money_guard import ensure as _money_guard     # B-004: refuse before claiming, so nothing is left half-done
        await _money_guard("refunds", "ledger", "wallet")
        # D1: claim the case for ONE reference before any money moves. Only the claimant runs the refund engine; a retry
        # with the same reference continues an interrupted confirmation; any other reference is refused.
        claimed = await db.refund_cases.update_one(
            {"id": case_id, "status": "initiated", "$or": [{"confirming_reference": {"$exists": False}}, {"confirming_reference": ref}]},
            {"$set": {"confirming_reference": ref, "confirming_by": admin["id"], "confirming_at": now}})
        if claimed.matched_count != 1:
            current = await db.refund_cases.find_one({"id": case_id}, {"_id": 0}) or {}
            raise HTTPException(status_code=409, detail="This refund case is already being confirmed with another reference."
                                if current.get("confirming_reference") else "This refund case was just updated. Refresh and try again.")
        import shop_routes
        event_id = f"{case['order_id']}:refund:{ref}"
        if case["amount_paise"] <= 0:          # Programme 01 (B-002): a zero case is never a refund; close it with "resolve"
            await _booking_failed(case, admin, ref, "zero_amount", request)
        res = await shop_routes.reverse_order_financials(case["order_id"], admin, request, refund_amount=paise_to_float(case["amount_paise"]),
                                                         reference=ref, reason=f"{case['number']}: {note or case['kind']}",
                                                         case_id=case["id"], vendor_id=case.get("vendor_id"), exact=True)
        if res.get("duplicate") and not await db.order_refunds.find_one({"id": event_id, "case_id": case["id"]}, {"_id": 1}):
            await _release_claim(case_id, ref)
            raise HTTPException(status_code=409, detail="This reference was already used for a different refund on this order.")
        if res.get("conflict"):
            raise HTTPException(status_code=409, detail="The order was just updated. Try again.")
        # Programme 01 (B-002): the case is confirmed ONLY on a completed refund booking for THIS case of exactly its amount.
        # A rejected or zero booking never counts: the case stays open (initiated), so every payout on the order stays held.
        ev = await db.order_refunds.find_one({"id": event_id}, {"_id": 0})
        if res.get("rejected") or not ev or ev.get("status") == "rejected":
            await _booking_failed(case, admin, ref, res.get("why") or "booking_rejected", request)
        if ev.get("status") != "completed" or ev.get("case_id") not in (case["id"], None):
            raise HTTPException(status_code=409, detail="The refund booking has not finished yet. Confirm again with the same reference.")
        if int(ev.get("amount_paise") or 0) <= 0:
            await _booking_failed(case, admin, ref, "zero_amount", request)
        if int(ev["amount_paise"]) != case["amount_paise"]:
            # Only possible for a booking made before Programme 01 (the engine used to lower the amount silently). The booked
            # amount is the truth; the difference is recorded so finance can see it.
            sets["booking_shortfall_paise"] = case["amount_paise"] - int(ev["amount_paise"])
        sets.update({"reference": ref, "confirmation_type": body.confirmation_type, "confirmed_by": admin["id"],
                     "refund_event": event_id, "amount_refunded_paise": int(ev["amount_paise"])})
    if target in ("failed", "resolved") and case["status"] == "initiated" and case.get("confirming_reference"):
        # a confirmation was started; if its refund was recorded it must be finished, not abandoned
        if await db.order_refunds.find_one({"id": f"{case['order_id']}:refund:{case['confirming_reference']}",
                                            "status": {"$ne": "rejected"}}, {"_id": 1}):     # a rejected booking booked nothing
            raise HTTPException(status_code=409, detail=f"A refund was already recorded with reference {case['confirming_reference']}. "
                                                        "Finish the confirmation with that reference.")
        unset_claim = True
    else:
        unset_claim = False
    update = {"$set": sets, "$push": {"events": {"status": target, "at": now, "by": admin["id"], "note": note or body.reference}}}
    if target == "initiated":
        update["$addToSet"] = {"initiators": admin["id"]}
    if unset_claim:
        update["$unset"] = {"confirming_reference": "", "confirming_by": "", "confirming_at": ""}
    claim = await db.refund_cases.update_one({"id": case_id, "status": case["status"]}, update)
    if claim.modified_count != 1:
        raise HTTPException(status_code=409, detail="This refund case was just updated. Refresh and try again.")
    _fault("case_action_before_hold_sync", case_id=case_id)
    await sync_refund_holds(case["order_id"])     # Programme 03-E: a lowered / closed / booked case releases its reservation
    if target == "confirmed":
        if case.get("return_case_id"):
            await _return_refunded(case["return_case_id"])
        # P03DC-OD-01: the customer is told the amount actually refunded (the booked amount) - never internal approval details
        await create_notification(case["user_id"], "order", "Refund processed",
                                  f"Your refund of {rupees_text(sets.get('amount_refunded_paise', case['amount_paise']))} for order "
                                  f"{case['order_number']} was confirmed (ref {body.reference.strip()}).", meta={"order_id": case["order_id"]})
    elif target == "failed":
        await create_notification(case["user_id"], "order", "Refund delayed", f"We could not complete the refund for order {case['order_number']} yet. We will retry.")
    await log_audit(admin, f"refund_case_{body.action}", "refund_case", case_id,
                    old_value={"status": case["status"]}, new_value={"status": target}, request=request)
    return _view(await db.refund_cases.find_one({"id": case_id}, {"_id": 0}))


# ================================================================== customer cancellation
class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


@router.post("/orders/{order_id}/cancel")
async def customer_cancel(order_id: str, body: CancelIn, request: Request, user: dict = Depends(get_current_user)):
    """Customer cancels their own order. Untouched orders (every vendor group still 'new') are cancelled at once; if a vendor
    already accepted/packed it, a cancellation REQUEST is raised for the vendor/admin to confirm. Dispatched goods cannot be
    cancelled (use a return after delivery)."""
    order = await db.orders.find_one({"id": order_id, "user_id": user["id"]}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.get("status") == "cancelled":
        raise HTTPException(status_code=400, detail="This order is already cancelled.")
    if order.get("payment_status") in ("refunded", "partially_refunded", "cod_discrepancy") or order.get("needs_refund"):
        raise HTTPException(status_code=409, detail="Please contact support about this order.")
    fs = [f.get("status") for f in order.get("fulfilments", [])]
    if any(s not in PRE_DISPATCH for s in fs) or (not order.get("fulfilments") and order.get("status") in ("shipped", "delivered")) \
            or order.get("status") in ("shipped", "delivered"):
        raise HTTPException(status_code=409, detail="This order has already been dispatched. You can request a return after it is delivered.")
    now = now_iso()
    if all(s == "new" for s in fs):
        # Programme 03-B (P03-A01): the refund obligation becomes durable IN the cancellation itself. The claim is conditional on
        # the payment state this request read (a payment landing in between makes it miss: 409, retry), and for a paid order it
        # writes the `refund_due_cancel` marker in the same update - the marker the obligation sweep turns into the refund case
        # if anything below is interrupted. Settling (restock, sale reversals, the one `cancel:<order>` case) is idempotent.
        paid = order.get("payment_status") in PAID_STATES
        sets = {"status": "cancelled", "cancel_reason": "customer_cancelled", "cancel_note": body.reason.strip(), "cancelled_at": now,
                "cancelled_by": user["id"], "updated_at": now}
        if paid:
            sets["refund_due_cancel"] = True
        res = await db.orders.update_one(
            {"id": order_id, "status": {"$ne": "cancelled"}, "payment_status": order.get("payment_status"),
             "fulfilments": {"$not": {"$elemMatch": {"status": {"$nin": ["new"]}}}}},
            {"$set": sets,
             "$unset": {"cancel_requested": ""},
             "$push": {"restock_intents": intent("confirmed_cancel", user["id"], prev_status=order.get("status", ""))}})
        if res.modified_count != 1:
            raise HTTPException(status_code=409, detail="The order changed just now. Please refresh and try again.")
        _fault("customer_cancel_after_claim", order_id=order_id)
        await run_intents(order_id)
        case = await settle_paid_cancellation(order_id, reason="Customer cancelled a paid order") if paid else None
        fresh = await db.orders.find_one({"id": order_id}, {"_id": 0})
        for f in fresh.get("fulfilments", []):
            await _notify_vendor(f["vendor_id"], "Order cancelled by customer", f"Order {fresh.get('order_number')} was cancelled before you accepted it.", {"order_id": order_id})
        await log_audit(user, "order_cancelled_by_customer", "order", order_id, new_value={"reason": body.reason}, request=request)
        return {"order_id": order_id, "outcome": "cancelled", "refund_case": case["number"] if case else None}
    flag = await db.orders.update_one({"id": order_id, "cancel_requested": {"$exists": False}},
                                      {"$set": {"cancel_requested": {"at": now, "by": user["id"], "reason": body.reason.strip()}, "updated_at": now}})
    if flag.modified_count == 1:
        for f in order.get("fulfilments", []):
            await _notify_vendor(f["vendor_id"], "Cancellation requested", f"The customer asked to cancel order {order.get('order_number')}. "
                                 "If you have not dispatched it, please cancel your part with a reason.", {"order_id": order_id})
        await _notify_admins("Cancellation requested", f"Customer asked to cancel order {order.get('order_number')}.", {"order_id": order_id}, roles=("super_admin", "admin"))
        await log_audit(user, "order_cancel_requested", "order", order_id, new_value={"reason": body.reason}, request=request)
    return {"order_id": order_id, "outcome": "requested", "refund_case": None}


# ================================================================== returns & replacements
class ReturnItemIn(BaseModel):
    product_id: str
    variant_sku: Optional[str] = None
    quantity: int = Field(ge=1, le=50)


class ReturnIn(BaseModel):
    kind: str = "return"                # return | replacement
    items: List[ReturnItemIn] = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=5, max_length=300)
    photos: List[str] = []

    @field_validator("photos")
    @classmethod
    def _photos(cls, v):
        return safe_image_refs(v, 5)


def _suggested_refund(order: dict, lines: list) -> int:
    """Value of the returned lines plus their share of the order's tax. Delivery/COD fees are not refunded. Admin can lower it."""
    return sum(_value_with_tax(order, ln["price_paise"] * ln["quantity"]) for ln in lines)


@router.post("/orders/{order_id}/returns")
async def request_return(order_id: str, body: ReturnIn, request: Request, user: dict = Depends(get_current_user)):
    if body.kind not in ("return", "replacement"):
        raise HTTPException(status_code=400, detail="kind must be 'return' or 'replacement'.")
    policy = await get_returns_policy()
    if not policy["enabled"]:
        raise HTTPException(status_code=400, detail="Returns are not available right now.")
    order = await db.orders.find_one({"id": order_id, "user_id": user["id"]}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.get("needs_refund") or order.get("status") == "cancelled":
        raise HTTPException(status_code=400, detail="This order cannot be returned.")
    now = datetime.now(timezone.utc)
    by_vendor = {}
    for it in body.items:
        idx = next((i for i, li in enumerate(order.get("items", [])) if li["product_id"] == it.product_id
                    and (not it.variant_sku or li.get("variant_sku") == it.variant_sku)), None)
        if idx is None:
            raise HTTPException(status_code=400, detail="That product is not part of this order.")
        li = order["items"][idx]
        vid = li.get("vendor_id")
        if not vid:
            raise HTTPException(status_code=400, detail="Please contact support to return this item.")
        f = next((x for x in order["fulfilments"] if x["vendor_id"] == vid), None)
        if not f or f.get("status") != "delivered":
            raise HTTPException(status_code=400, detail="Only delivered items can be returned.")
        d = _delivered_at(f)
        try:
            age_days = (now - datetime.fromisoformat(d)).total_seconds() / 86400
        except Exception:
            raise HTTPException(status_code=400, detail="Delivery date is missing; please contact support.")
        if age_days > policy["window_days"]:
            raise HTTPException(status_code=400, detail=f"The return window ({policy['window_days']} days after delivery) has closed.")
        prod = await db.products.find_one({"id": li["product_id"]}, {"_id": 0, "returnable": 1, "category": 1})
        if prod and (prod.get("returnable") is False or prod.get("category") in policy.get("excluded_categories", [])):
            raise HTTPException(status_code=400, detail=f"'{li['name']}' is not eligible for return.")
        by_vendor.setdefault(vid, []).append({"order_line": idx, "product_id": li["product_id"], "variant_sku": li.get("variant_sku"), "name": li["name"],
                                              "sku": li.get("sku"), "quantity": it.quantity, "price_paise": paise_of(li, "price_paise", "price")})
    await _ensure_return_counters(order_id)
    await _claim_return_quantities(order, [ln for lines in by_vendor.values() for ln in lines])
    cases = []
    for vid, lines in by_vendor.items():
        vname = next(f.get("vendor_name") for f in order["fulfilments"] if f["vendor_id"] == vid)
        ts = now_iso()
        rc = {"id": new_id(), "number": await next_sequence("return", "RTN", 6), "order_id": order_id, "order_number": order.get("order_number"),
              "user_id": user["id"], "vendor_id": vid, "vendor_name": vname, "kind": body.kind, "status": "requested", "lines": lines,
              "reason": body.reason.strip(), "photos": body.photos, "policy_version": policy.get("version", 0),
              "suggested_refund_paise": _suggested_refund(order, lines) if body.kind == "return" else 0, "quantity_claimed": True,
              "events": [{"status": "requested", "at": ts, "by": user["id"], "note": body.reason.strip()}], "created_at": ts, "updated_at": ts}
        await db.return_cases.insert_one(dict(rc))
        await _notify_vendor(vid, "Return requested", f"{body.kind.title()} requested for order {order.get('order_number')}: {body.reason.strip()}", {"return_case": rc["id"]})
        await log_audit(user, "return_requested", "return_case", rc["id"], new_value={"order": order_id, "kind": body.kind}, request=request)
        rc.pop("_id", None)
        cases.append(_view(rc))
    return {"cases": cases}


COUNTED_RETURN_STATES = list(ACTIVE_RETURN_STATES) + ["refunded", "closed"]


async def _ensure_return_counters(order_id: str):
    """Orders whose return quantities predate the counter get it once, computed from their still-counted return cases."""
    if await db.orders.find_one({"id": order_id, "return_claims_init": True}, {"_id": 1}):
        return
    counts = {}
    async for rc in db.return_cases.find({"order_id": order_id, "status": {"$in": COUNTED_RETURN_STATES}}, {"_id": 0, "lines": 1}):
        for x in rc["lines"]:
            counts[str(x["order_line"])] = counts.get(str(x["order_line"]), 0) + x["quantity"]
    await db.orders.update_one({"id": order_id, "return_claims_init": {"$ne": True}}, {"$set": {"return_claims_init": True, "return_claimed": counts}})


async def _claim_return_quantities(order: dict, lines: list) -> list:
    """D2: claim the requested quantity of every line ATOMICALLY against what was ordered (one conditional $inc per line), so
    concurrent requests can never claim more units than were bought. All or nothing: an over-claim undoes the claims this
    request already made. Returns [(order_line, quantity)] claimed."""
    done = []
    for ln in lines:
        idx, q = ln["order_line"], ln["quantity"]
        ordered = order["items"][idx]["quantity"]
        key = f"return_claimed.{idx}"
        res = await db.orders.update_one(
            {"id": order["id"], "return_claims_init": True,
             "$expr": {"$lte": [{"$add": [{"$ifNull": [f"${key}", 0]}, q]}, ordered]}},
            {"$inc": {key: q}})
        if res.modified_count != 1:
            for d_idx, d_q in done:
                await db.orders.update_one({"id": order["id"]}, {"$inc": {f"return_claimed.{d_idx}": -d_q}})
            fresh = await db.orders.find_one({"id": order["id"]}, {"_id": 0, "return_claimed": 1}) or {}
            left = ordered - int((fresh.get("return_claimed") or {}).get(str(idx), 0))
            raise HTTPException(status_code=400, detail=f"You can return at most {max(left, 0)} of '{order['items'][idx]['name']}'.")
        done.append((idx, q))
    return done


async def _release_return_claim(rc: dict):
    """A withdrawn or rejected return gives its claimed units back, exactly once (marker first, then the counter; a crash in
    between only keeps units reserved, never over-releases). Cases from before the counter are covered by its initialisation."""
    marked = await db.return_cases.update_one({"id": rc["id"], "claim_released": {"$ne": True}}, {"$set": {"claim_released": True}})
    if marked.modified_count != 1:
        return
    inc = {}
    for x in rc["lines"]:
        inc[f"return_claimed.{x['order_line']}"] = inc.get(f"return_claimed.{x['order_line']}", 0) - x["quantity"]
    await db.orders.update_one({"id": rc["order_id"], "return_claims_init": True}, {"$inc": inc})


@router.get("/returns")
async def my_returns(user: dict = Depends(get_current_user)):
    return [_view(r) for r in await db.return_cases.find({"user_id": user["id"]}, {"_id": 0}).sort("created_at", -1).to_list(200)]


async def _own_return(user: dict, rid: str) -> dict:
    rc = await db.return_cases.find_one({"id": rid, "user_id": user["id"]}, {"_id": 0})
    if not rc:
        raise HTTPException(status_code=404, detail="Return not found.")
    return rc


class ShipBackIn(BaseModel):
    carrier: str = Field(default="", max_length=60)
    tracking_number: str = Field(default="", max_length=80)


async def _transition(rid: str, frm: set, to: str, actor: str, note: str = "", extra: dict = None) -> dict:
    """Atomic return-case state change: exactly one caller wins each transition."""
    now = now_iso()
    res = await db.return_cases.find_one_and_update(
        {"id": rid, "status": {"$in": list(frm)}},
        {"$set": {"status": to, "updated_at": now, **(extra or {})}, "$push": {"events": {"status": to, "at": now, "by": actor, "note": note}}},
        projection={"_id": 0}, return_document=True)
    if not res:
        raise HTTPException(status_code=409, detail="This return was just updated or is not in a state that allows that. Refresh and try again.")
    return res


@router.post("/returns/{rid}/ship")
async def customer_ship_back(rid: str, body: ShipBackIn, user: dict = Depends(get_current_user)):
    await _own_return(user, rid)
    rc = await _transition(rid, {"approved"}, "in_transit", user["id"], "Customer sent the goods back",
                           {"return_shipment": {"carrier": body.carrier.strip(), "tracking_number": body.tracking_number.strip(), "at": now_iso()}})
    await _notify_vendor(rc["vendor_id"], "Return on its way", f"Return {rc['number']} was sent back to you.", {"return_case": rid})
    return _view(rc)


@router.post("/returns/{rid}/cancel")
async def customer_cancel_return(rid: str, user: dict = Depends(get_current_user)):
    await _own_return(user, rid)
    out = await _transition(rid, {"requested", "contested", "approved"}, "cancelled", user["id"], "Customer withdrew the request")
    await _release_return_claim(out)
    return _view(out)


# ----------------------------------------------------------- vendor side
@router.get("/vendor/returns")
async def vendor_returns(status: Optional[str] = None, page: int = 1, page_size: int = 25, user: dict = Depends(require_vendor_obligations)):
    page, page_size = clamp_page(page, page_size)
    q = {"vendor_id": user["_vendor"]["id"], **({"status": status} if status else {})}
    total = await db.return_cases.count_documents(q)
    rows = await db.return_cases.find(q, {"_id": 0}).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    counts = {}
    async for r in db.return_cases.aggregate([{"$match": {"vendor_id": user["_vendor"]["id"]}}, {"$group": {"_id": "$status", "n": {"$sum": 1}}}]):
        counts[r["_id"]] = r["n"]
    return {"items": [_view(r) for r in rows], "counts": counts, **page_meta(total, page, page_size)}


async def _vendor_return(user: dict, rid: str) -> dict:
    rc = await db.return_cases.find_one({"id": rid, "vendor_id": user["_vendor"]["id"]}, {"_id": 0})
    if not rc:
        raise HTTPException(status_code=404, detail="Return not found.")
    return rc


@router.get("/vendor/returns/{rid}")
async def vendor_return_detail(rid: str, user: dict = Depends(require_vendor_obligations)):
    rc = await _vendor_return(user, rid)
    o = await db.orders.find_one({"id": rc["order_id"]}, {"_id": 0, "address": 1})
    a = (o or {}).get("address") or {}
    return {**_view(rc), "ship_from": {k: a.get(k, "") for k in ("full_name", "city", "state", "pincode")}}


class VendorReturnAction(BaseModel):
    action: str                         # approve | contest | receive | replacement_dispatched
    note: str = Field(default="", max_length=300)
    carrier: str = Field(default="", max_length=60)
    tracking_number: str = Field(default="", max_length=80)


@router.post("/vendor/returns/{rid}/action")
async def vendor_return_action(rid: str, body: VendorReturnAction, request: Request, user: dict = Depends(require_vendor_obligations)):
    rc = await _vendor_return(user, rid)
    note = body.note.strip()
    if body.action == "approve":
        out = await _transition(rid, {"requested"}, "approved", user["id"], note or "Approved by vendor")
        await create_notification(rc["user_id"], "order", "Return approved", f"Your return {rc['number']} was approved. Please send the goods back.", meta={"return_case": rid})
    elif body.action == "contest":
        if len(note) < 5:
            raise HTTPException(status_code=400, detail="Please explain why you are contesting (at least 5 characters). An admin will decide.")
        out = await _transition(rid, {"requested"}, "contested", user["id"], note)
        await _notify_admins("Return contested", f"Vendor contested return {rc['number']}: {note}", {"return_case": rid}, roles=("super_admin", "admin"))
    elif body.action == "receive":
        out = await _transition(rid, {"approved", "in_transit"}, "received", user["id"], note or "Goods physically received")
    elif body.action == "replacement_dispatched":
        if rc["kind"] != "replacement":
            raise HTTPException(status_code=400, detail="This is not a replacement request.")
        if not (body.carrier.strip() and body.tracking_number.strip()):
            raise HTTPException(status_code=400, detail="Carrier and tracking number are required.")
        if rc["status"] != "replacement_due":
            raise HTTPException(status_code=409, detail="The replacement is not due yet (inspect the returned goods first).")
        lines = [{"product_id": x["product_id"], "variant_sku": x.get("variant_sku"), "quantity": x["quantity"]} for x in rc["lines"]]
        if not await reserve_replacement(rid, rc["order_id"], lines, user["id"]):
            raise HTTPException(status_code=409, detail="Not enough stock to send the replacement.")
        out = await _transition(rid, {"replacement_due"}, "closed", user["id"], f"Replacement dispatched via {body.carrier.strip()} {body.tracking_number.strip()}",
                                {"replacement_shipment": {"carrier": body.carrier.strip(), "tracking_number": body.tracking_number.strip(), "at": now_iso()}})
        await create_notification(rc["user_id"], "order", "Replacement dispatched", f"Your replacement for {rc['number']} is on its way ({body.carrier.strip()} {body.tracking_number.strip()}).")
    else:
        raise HTTPException(status_code=400, detail="Unknown action.")
    await log_audit(user, f"return_{body.action}", "return_case", rid, new_value={"status": out["status"]}, request=request)
    return _view(out)


class LineInspection(BaseModel):
    index: int = Field(ge=0)
    outcome: str                        # resellable | damaged
    note: str = Field(default="", max_length=200)


class InspectionIn(BaseModel):
    lines: List[LineInspection] = Field(min_length=1)
    note: str = Field(min_length=5, max_length=300)


@router.post("/vendor/returns/{rid}/inspection")
async def vendor_return_inspection(rid: str, body: InspectionIn, request: Request, user: dict = Depends(require_vendor_obligations)):
    """Goods are restocked only after the vendor confirms receipt AND records an inspection, only the resellable lines, once."""
    rc = await _vendor_return(user, rid)
    decided = {l.index: l for l in body.lines}
    if sorted(decided) != list(range(len(rc["lines"]))) or any(l.outcome not in ("resellable", "damaged") for l in body.lines):
        raise HTTPException(status_code=400, detail="Inspect every returned line and choose 'resellable' or 'damaged' for each.")
    result = [{"index": i, "outcome": decided[i].outcome, "note": decided[i].note.strip()} for i in range(len(rc["lines"]))]
    out = await _transition(rid, {"received"}, "inspected", user["id"], body.note.strip(),
                            {"inspection": {"lines": result, "note": body.note.strip(), "by": user["id"], "at": now_iso()}})
    await _complete_inspection(out, user["id"])
    await log_audit(user, "return_inspected", "return_case", rid, new_value={"outcomes": [r["outcome"] for r in result]}, request=request)
    return _view(await db.return_cases.find_one({"id": rid}, {"_id": 0}))


async def _complete_inspection(rc: dict, actor_id: str):
    """Idempotent follow-up of an inspected return: restock resellable lines once; open the refund case / replacement."""
    insp = rc.get("inspection") or {}
    good = [{"product_id": rc["lines"][r["index"]]["product_id"], "variant_sku": rc["lines"][r["index"]].get("variant_sku"),
             "quantity": rc["lines"][r["index"]]["quantity"]} for r in insp.get("lines", []) if r["outcome"] == "resellable"]
    if good:
        await restock_returned_lines(rc["id"], rc["order_id"], good, actor_id)
    if rc["kind"] == "return":
        order = await db.orders.find_one({"id": rc["order_id"]}, {"_id": 0})
        amount = min(rc.get("suggested_refund_paise", 0), await refundable_paise(order))
        if amount > 0:
            case, _ = await open_refund_case(order, "return", amount, f"Return {rc['number']} inspected", f"return:{rc['id']}",
                                             return_case_id=rc["id"], vendor_id=rc["vendor_id"])
            if case is not None:   # Programme 03-E: None = other open cases already promise everything refundable
                await db.return_cases.update_one({"id": rc["id"], "status": "inspected"}, {"$set": {"status": "refund_pending", "updated_at": now_iso()},
                                                 "$push": {"events": {"status": "refund_pending", "at": now_iso(), "by": "system", "note": "Refund case opened"}}})
    else:
        await db.return_cases.update_one({"id": rc["id"], "status": "inspected"}, {"$set": {"status": "replacement_due", "updated_at": now_iso()},
                                         "$push": {"events": {"status": "replacement_due", "at": now_iso(), "by": "system", "note": "Replacement due"}}})
    await create_notification(rc["user_id"], "order", "Return inspected", f"Your return {rc['number']} was inspected.", meta={"return_case": rc["id"]})


async def historical_rto_report(limit: int = 500) -> dict:
    """Programme 01 (B-001), REPORT ONLY - never writes. Paid orders with a vendor group returned to origin that has no refund
    case and no pending refund marker: these were returned before Programme 01, when a return to origin had no money effect.
    The customer may be owed the group's value and the vendor's sale was not reversed. Finance decides each one (open a case /
    record why none is owed); nothing here changes them."""
    out = []
    q = {"payment_status": {"$in": list(PAID_STATES)}, "fulfilments.status": "returned_to_origin"}
    async for o in db.orders.find(q, {"_id": 0, "id": 1, "order_number": 1, "fulfilments": 1, "items": 1, "prices_include_gst": 1,
                                      "subtotal_paise": 1, "gst_paise": 1, "subtotal": 1, "gst_amount": 1}).sort("id", 1):
        for f in o.get("fulfilments", []):
            if f.get("status") != "returned_to_origin" or f.get("refund_due"):
                continue
            vid = f["vendor_id"]
            if await db.refund_cases.find_one({"order_id": o["id"], "source_key": {"$in": [f"rto:{o['id']}:{vid}", f"vreject:{o['id']}:{vid}"]}}, {"_id": 1}):
                continue
            sale = await db.vendor_ledger.find_one({"source_key": f"sale:{o['id']}:{vid}"}, {"_id": 0, "amount_paise": 1})
            reversed_ = await db.vendor_ledger.find_one({"source_key": f"salerev:{o['id']}:{vid}"}, {"_id": 1})
            if len(out) < limit:
                out.append({"order": o.get("order_number") or o["id"], "vendor_id": vid, "group_value_paise": _lines_refund_paise(o, vid),
                            "vendor_sale_paise": (sale or {}).get("amount_paise"), "sale_reversed": bool(reversed_)})
    return {"count": len(out), "orders": out}


async def reconcile_returns(limit: int = 100, dry_run: bool = False, max_seconds: Optional[float] = None) -> int:
    """Repair sweep: finish inspections whose restock / refund case / replacement step was interrupted. Idempotent.
    Programme 01 (B-005): every interrupted inspection is reached (resumable keyset sweep; `limit` is the page size)."""
    from sweeps import run_sweep

    async def finish(rc, dry):
        if dry:
            return "eligible"
        await _complete_inspection(rc, (rc.get("inspection") or {}).get("by", "system"))
        return "updated"
    res = await run_sweep("returns_reconcile", "return_cases", {"status": "inspected"}, finish, batch=limit, dry_run=dry_run,
                          max_seconds=max_seconds, projection={"_id": 0})
    return res["updated"] + res["eligible"]


# ----------------------------------------------------------- admin side
@router.get("/admin/returns")
async def admin_returns(status: Optional[str] = None, page: int = 1, page_size: int = 25, admin: dict = Depends(require_admin)):
    page, page_size = clamp_page(page, page_size)
    q = {"status": status} if status else {}
    total = await db.return_cases.count_documents(q)
    rows = await db.return_cases.find(q, {"_id": 0}).sort("created_at", 1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    return {"items": [_view(r) for r in rows], **page_meta(total, page, page_size)}


class AdminReturnDecision(BaseModel):
    decision: str                       # approve | reject
    note: str = Field(min_length=5, max_length=300)


@router.post("/admin/returns/{rid}/decision")
async def admin_return_decision(rid: str, body: AdminReturnDecision, request: Request, admin: dict = Depends(require_admin)):
    rc = await db.return_cases.find_one({"id": rid}, {"_id": 0})
    if not rc:
        raise HTTPException(status_code=404, detail="Return not found.")
    if body.decision == "approve":
        out = await _transition(rid, {"requested", "contested"}, "approved", admin["id"], body.note.strip())
        await create_notification(rc["user_id"], "order", "Return approved", f"Your return {rc['number']} was approved. Please send the goods back.")
        await _notify_vendor(rc["vendor_id"], "Return approved by admin", f"Return {rc['number']} was approved by HOME GENIES.")
    elif body.decision == "reject":
        out = await _transition(rid, {"requested", "contested"}, "rejected", admin["id"], body.note.strip())
        await _release_return_claim(out)
        await create_notification(rc["user_id"], "order", "Return declined", f"Your return {rc['number']} was declined: {body.note.strip()}")
    else:
        raise HTTPException(status_code=400, detail="decision must be approve or reject.")
    await log_audit(admin, f"return_admin_{body.decision}", "return_case", rid, new_value={"status": out["status"]}, request=request)
    return _view(out)
