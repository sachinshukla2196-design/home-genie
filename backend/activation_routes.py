"""Admin review and approval of HomeGenie applications (RED -> GREEN) - owner decisions 2026-12-15.

An HG is APPROVED after application and an admin suitability assessment: no purchase is needed to be approved. The admin records
the assessment (a mandatory note) and approves. Approval is one atomic conditional update, so repeated requests and two admins
racing cannot approve twice. Approving creates no commission and replays none.

After approval the HG makes a QUALIFYING PURCHASE (hg_programme): the first personal purchase of at least Rs 2,500 product value
excluding GST. Its payment confirmation makes the HG qualified to share links and earn the 10 %, and earns the 30 % personal
purchase benefit on that purchase only.
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, ValidationError, field_validator

from activation_rules import ACTIVATION_MIN_PAISE  # noqa: F401  (same Rs 2,500 figure; kept for importers)
from hg_programme import QUALIFYING_MIN_PAISE
from core import db, get_current_user, log_audit, now_iso, new_id, create_notification
from money import paise_to_float

router = APIRouter(prefix="/api/admin/activations", tags=["activation"])
APPROVER_ROLES = ("admin", "super_admin")          # same authority as confirming COD collection
_ORDER_FIELDS = {"_id": 0, "id": 1, "order_number": 1, "user_id": 1, "subtotal": 1, "subtotal_paise": 1, "total": 1, "total_paise": 1,
                 "payment_method": 1, "payment_status": 1, "status": 1, "paid_at": 1, "cod_collection": 1, "payment_reference": 1,
                 "refunded_paise": 1, "refunded_amount": 1, "needs_refund": 1, "created_at": 1}


async def require_approver(user: dict = Depends(get_current_user)):
    if user.get("role") not in APPROVER_ROLES:
        raise HTTPException(status_code=403, detail="Only an admin can approve HomeGenie activation.")
    return user


class ApproveIn(BaseModel):
    assessment_note: str            # the admin's suitability assessment, recorded with the approval (mandatory)

    @field_validator("assessment_note")
    @classmethod
    def _note(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) < 10:
            raise ValueError("write the suitability assessment (at least 10 characters)")
        if len(v) > 1000:
            raise ValueError("the assessment must be at most 1000 characters")
        return v


@router.get("")
async def list_candidates(admin: dict = Depends(require_approver), limit: int = 100):
    """HomeGenie applications waiting for the admin's assessment (RED distributors), oldest first. Read-only."""
    limit = max(1, min(int(limit), 200))
    users = await db.users.find({"role": "distributor", "status": {"$ne": "green"}, "account_status": {"$nin": ["deleted", "blocked"]}},
                                {"_id": 0, "id": 1, "distributor_id": 1, "full_name": 1, "status": 1, "created_at": 1, "city": 1,
                                 "state": 1}).sort("created_at", 1).to_list(limit)
    return {"items": [{"user": u} for u in users], "qualifying_min_paise": QUALIFYING_MIN_PAISE,
            "min_subtotal": paise_to_float(QUALIFYING_MIN_PAISE)}


@router.post("/{user_id}/approve")
async def approve_activation(user_id: str, request: Request, admin: dict = Depends(require_approver), body: Any = Body(default=None)):
    """RED -> GREEN after the admin's suitability assessment. Authority first, then the body, then the account is re-read."""
    try:
        data = ApproveIn(**(body if isinstance(body, dict) else {}))
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=[{"loc": [str(x) for x in err["loc"]], "msg": err["msg"]} for err in e.errors()])
    if user_id == admin["id"]:
        raise HTTPException(status_code=403, detail="You cannot approve your own application.")
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not user or user.get("role") != "distributor":
        raise HTTPException(status_code=404, detail="HomeGenie not found.")
    if user.get("status") == "green":
        return {"ok": True, "already": True, "status": "green"}
    now = now_iso()
    approval = {"assessment_note": data.assessment_note, "approved_by": admin["id"], "approved_at": now, "rule": "assessment_v2"}
    claim = await db.users.update_one(
        {"id": user_id, "role": "distributor", "status": {"$ne": "green"}, "hg_approval": {"$exists": False},
         "activation": {"$exists": False}},
        {"$set": {"status": "green", "approved_at": now, "updated_at": now, "hg_approval": approval}})
    if claim.modified_count != 1:
        return {"ok": True, "already": True, "status": "green"}      # a concurrent approval won; nothing further happens
    await db.activation_history.insert_one({"id": new_id(), "user_id": user_id, "event": "approved", **approval})
    await log_audit(admin, "homegenie_approved", "user", user_id, old_value={"status": user.get("status")},
                    new_value={"status": "green", "assessment_note": data.assessment_note}, request=request)
    await create_notification(user_id, "account", "HomeGenie application approved",
                              "You are now an approved HomeGenie. Your first personal purchase of at least Rs 2,500 (excluding GST) "
                              "unlocks product sharing and earns the 30% personal purchase benefit.",
                              "होमजीनी आवेदन स्वीकृत",
                              "अब आप स्वीकृत होमजीनी हैं। कम से कम ₹2,500 (GST के बिना) की आपकी पहली व्यक्तिगत खरीद से उत्पाद शेयरिंग खुलेगी "
                              "और उस पर 30% व्यक्तिगत खरीद लाभ मिलेगा।")
    return {"ok": True, "status": "green", "approval": approval}


# ------------------------------------------------------------------------------------------------ the member's own view
# Product-alignment work order (2026-12-10): explain the activation rule BEFORE the qualifying purchase and show the member's
# real position. Read-only: nothing here changes a status, and no client request can activate anyone (only the admin approval
# above does). The rule shown is the owner-approved one in activation_rules: ONE order of at least Rs 2,500 before GST, paid
# (or, for cash on delivery, fully collected), not cancelled or refunded, then reviewed and approved by an admin.
me_router = APIRouter(prefix="/api/me/homegenie-activation", tags=["activation"])

RULE_TEXT = ("Apply as a HomeGenie and our team assesses your application. Once you are approved, your first personal purchase "
             "with a product value of at least Rs 2,500 excluding GST (at our selling price) is your qualifying purchase: when it is "
             "paid it unlocks product sharing and the 10% sharing commission, and it earns a 30% personal purchase benefit on that "
             "purchase only. The benefit stays pending until the return window closes. Purchases made through another HomeGenie's "
             "link do not count.")


@me_router.get("")
async def my_activation(user: dict = Depends(get_current_user)):
    from hg_programme import status_view
    base = {"min_subtotal_paise": QUALIFYING_MIN_PAISE, "rule": RULE_TEXT}
    if user.get("role") != "distributor":
        why = ("Customer accounts shop without the HomeGenie programme." if user.get("role") == "customer"
               else "HomeGenie activation applies only to HomeGenie accounts.")
        return {**base, "applies": False, "state": "not_applicable", "note": why}
    v = status_view(user)
    notes = {"awaiting_approval": "Your application is waiting for our team's assessment.",
             "approved_awaiting_qualifying_purchase": "You are approved. Your first personal purchase of at least Rs 2,500 excluding "
                                                      "GST is your qualifying purchase.",
             "qualified": "Your qualifying purchase is done: you can share products and earn the 10% sharing commission.",
             "purchase_suspended": "Your qualifying purchase was refunded, so withdrawals are paused. A new qualifying purchase restores them."}
    note = notes.get(v["state"], "")
    if v.get("compliance_suspended"):
        note = (note + " " if note else "") + ("Your account is under a compliance review: links and your shop keep working and "
                                               "earnings stay recorded, but withdrawals and reward redemptions are paused.")
    return {**base, "applies": True, **v, "note": note}


class CheckItem(BaseModel):
    product_id: str
    quantity: int
    variant_sku: str = ""

    @field_validator("quantity")
    @classmethod
    def _q(cls, v: int) -> int:
        if not 1 <= v <= 100:
            raise ValueError("quantity must be between 1 and 100")
        return v


class CheckIn(BaseModel):
    items: list[CheckItem]

    @field_validator("items")
    @classmethod
    def _n(cls, v):
        if not 1 <= len(v) <= 50:
            raise ValueError("send between 1 and 50 items")
        return v


@me_router.post("/check")
async def check_cart(body: CheckIn, user: dict = Depends(get_current_user)):
    """How far THIS cart is from the activation minimum, with the same GST arithmetic as the order itself (shop_routes). An
    estimate for the member only: prices can change before ordering, and nothing is reserved, recorded or promised."""
    from core import get_settings
    from money import to_paise
    from shop_routes import SHOP_VISIBLE, _line_gst_rate, _taxable_part
    platform_rate = (await get_settings()).get("gst_percent", 5.0)
    ids = list({i.product_id for i in body.items})
    products = {p["id"]: p for p in await db.products.find({**SHOP_VISIBLE, "id": {"$in": ids}},
                                                          {"_id": 0, "id": 1, "selling_price": 1, "variants": 1, "gst_percent": 1})
                .to_list(len(ids))}
    subtotal_p, unpriced = 0, 0
    for it in body.items:
        p = products.get(it.product_id)
        if not p:
            unpriced += 1
            continue
        sell = p["selling_price"]
        if p.get("variants"):
            var = next((x for x in p["variants"] if x.get("sku") == (it.variant_sku or "").strip().upper()), None)
            if not var:
                unpriced += 1
                continue
            sell = var.get("price") or sell
        subtotal_p += _taxable_part(to_paise(sell) * it.quantity, _line_gst_rate(p, platform_rate))
    from hg_programme import personal_qualifying_at_order
    applies = personal_qualifying_at_order(user, QUALIFYING_MIN_PAISE, None)      # an approved HG who still needs a qualifying purchase
    meets = subtotal_p >= QUALIFYING_MIN_PAISE
    return {"applies": applies, "subtotal_before_gst_paise": subtotal_p, "min_subtotal_paise": QUALIFYING_MIN_PAISE,
            "meets_minimum": meets, "short_by_paise": max(QUALIFYING_MIN_PAISE - subtotal_p, 0), "unpriced_items": unpriced,
            "note": ("This order is large enough to be your qualifying purchase once it is paid (not through another HomeGenie's link)."
                     if meets else "Your qualifying purchase needs a product value of at least Rs 2,500 excluding GST in one order.")}


# ------------------------------------------------------------------------------------------------ compliance suspension (Phase 5)
# Instruction section 8: an admin may suspend an HG for suspected fraud or a policy violation. Links, the public shop, customer orders,
# sales and Bronze accumulation continue; commissions are held (no withdrawal, no redemption). Only an admin reactivates, after review.
compliance_router = APIRouter(prefix="/api/admin/homegenies", tags=["activation"])


class SuspendIn(BaseModel):
    reason: str
    evidence: list[str] = []

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = (v or "").strip()
        if not 10 <= len(v) <= 1000:
            raise ValueError("write the reason for the suspension (10-1000 characters)")
        return v

    @field_validator("evidence")
    @classmethod
    def _evidence(cls, v: list) -> list:
        items = [str(x).strip()[:500] for x in (v or []) if str(x).strip()]
        if not items:
            raise ValueError("add at least one piece of supporting evidence (order number, document reference or finding)")
        return items[:20]


class ReactivateIn(BaseModel):
    resolution: str

    @field_validator("resolution")
    @classmethod
    def _resolution(cls, v: str) -> str:
        v = (v or "").strip()
        if not 10 <= len(v) <= 1000:
            raise ValueError("write the review outcome and resolution (10-1000 characters)")
        return v


@compliance_router.post("/{user_id}/compliance-suspension")
async def suspend_hg(user_id: str, body: SuspendIn, request: Request, admin: dict = Depends(require_approver)):
    from hg_programme import suspend_for_compliance
    target = await db.users.find_one({"id": user_id}, {"_id": 0, "role": 1, "hg_suspensions": 1})
    if not target or target.get("role") != "distributor":
        raise HTTPException(status_code=404, detail="HomeGenie not found.")
    out = await suspend_for_compliance(user_id, admin, body.reason, body.evidence, request=request)
    if not out["ok"]:
        raise HTTPException(status_code=409, detail="This HomeGenie is already under a compliance suspension.")
    return {"ok": True, "suspended_since": out["suspension"]["since"]}


@compliance_router.post("/{user_id}/compliance-reactivation")
async def reactivate_hg(user_id: str, body: ReactivateIn, request: Request, admin: dict = Depends(require_approver)):
    from hg_programme import reactivate_after_compliance
    out = await reactivate_after_compliance(user_id, admin, body.resolution, request=request)
    if not out["ok"]:
        raise HTTPException(status_code=409, detail="This HomeGenie is not under a compliance suspension.")
    return {"ok": True, "purchase_suspension_remains": out["purchase_suspension_remains"]}


@compliance_router.get("/{user_id}/suspension-history")
async def suspension_history(user_id: str, admin: dict = Depends(require_approver)):
    rows = await db.hg_suspension_history.find({"user_id": user_id}, {"_id": 0}).sort("at", 1).to_list(500)
    u = await db.users.find_one({"id": user_id}, {"_id": 0, "hg_suspensions": 1}) or {}
    return {"current": u.get("hg_suspensions") or {}, "history": rows}
