"""Admin review and approval of HomeGenie activation (RED -> GREEN).

Candidates are RED distributors with a qualifying purchase of their own (see activation_rules). Approval is an explicit admin
action. It is one atomic conditional update on the user record, so repeated requests and two admins racing cannot activate
twice. Approving creates no commission and replays none: commission eligibility is decided from the status at each order's
own commission event (the frozen plan), never from a later approval.
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, ValidationError, field_validator

from activation_rules import ACTIVATION_MIN_PAISE, disqualification, evidence_summary, is_qualifying, qualifying_subtotal_paise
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
    order_id: str
    note: str = ""

    @field_validator("order_id")
    @classmethod
    def _id(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("order_id is required")
        return v

    @field_validator("note")
    @classmethod
    def _note(cls, v: str) -> str:
        v = v.strip()
        if len(v) > 300:
            raise ValueError("note must be at most 300 characters")
        return v


def _view(order: dict) -> dict:
    return {"order_id": order["id"], "order_number": order.get("order_number"), "subtotal": paise_to_float(qualifying_subtotal_paise(order)),
            "total": order.get("total"), "payment_method": order.get("payment_method"), "payment_status": order.get("payment_status"),
            "paid_at": order.get("paid_at"), "evidence": evidence_summary(order)}


@router.get("")
async def list_candidates(admin: dict = Depends(require_approver), limit: int = 100):
    """RED distributors with at least one qualifying purchase, oldest first. Read-only."""
    limit = max(1, min(int(limit), 200))
    rows = await db.orders.find({"payment_status": "paid", "subtotal_paise": {"$gte": ACTIVATION_MIN_PAISE}}, _ORDER_FIELDS).sort("created_at", 1).to_list(2000)
    by_user: dict = {}
    for o in rows:
        if is_qualifying(o):
            by_user.setdefault(o["user_id"], []).append(o)
    items = []
    if by_user:
        users = await db.users.find({"id": {"$in": list(by_user)}, "role": "distributor", "status": {"$ne": "green"}},
                                    {"_id": 0, "id": 1, "distributor_id": 1, "full_name": 1, "status": 1, "created_at": 1}).to_list(len(by_user))
        for u in users[:limit]:
            items.append({"user": u, "min_subtotal": paise_to_float(ACTIVATION_MIN_PAISE), "qualifying_orders": [_view(o) for o in by_user[u["id"]]]})
    return {"items": items, "min_subtotal": paise_to_float(ACTIVATION_MIN_PAISE)}


@router.post("/{user_id}/approve")
async def approve_activation(user_id: str, request: Request, admin: dict = Depends(require_approver), body: Any = Body(default=None)):
    """RED -> GREEN on the named qualifying order. Authority first, then body, then everything is re-verified from the database."""
    try:
        data = ApproveIn(**(body if isinstance(body, dict) else {}))
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=[{"loc": [str(x) for x in err["loc"]], "msg": err["msg"]} for err in e.errors()])
    if user_id == admin["id"]:
        raise HTTPException(status_code=403, detail="You cannot approve your own activation.")
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not user or user.get("role") != "distributor":
        raise HTTPException(status_code=404, detail="HomeGenie not found.")
    if user.get("status") == "green":
        return {"ok": True, "already": True, "status": "green"}
    order = await db.orders.find_one({"id": data.order_id, "user_id": user_id}, _ORDER_FIELDS)
    if not order:
        raise HTTPException(status_code=404, detail="That order does not belong to this HomeGenie.")
    reason = disqualification(order)
    if reason:
        raise HTTPException(status_code=409, detail=f"This order does not qualify for activation ({reason}).")
    now = now_iso()
    activation = {"order_id": order["id"], "order_number": order.get("order_number"), "subtotal_paise": qualifying_subtotal_paise(order),
                  "payment_method": order.get("payment_method"), "evidence": evidence_summary(order),
                  "approved_by": admin["id"], "approved_at": now, "note": data.note}
    claim = await db.users.update_one(
        {"id": user_id, "role": "distributor", "status": {"$ne": "green"}, "activation": {"$exists": False}},
        {"$set": {"status": "green", "approved_at": now, "updated_at": now, "activation": activation}})
    if claim.modified_count != 1:
        return {"ok": True, "already": True, "status": "green"}      # a concurrent approval won; nothing further happens
    await db.activation_history.insert_one({"id": new_id(), "user_id": user_id, "event": "approved", **activation})
    await log_audit(admin, "homegenie_activated", "user", user_id, old_value={"status": user.get("status")},
                    new_value={"status": "green", "order_id": order["id"], "subtotal_paise": activation["subtotal_paise"]}, request=request)
    await create_notification(user_id, "account", "HomeGenie activated",
                              "Your HomeGenie selling role is now active.", "होमजीनी सक्रिय", "आपकी होमजीनी सेलिंग भूमिका अब सक्रिय है।")
    return {"ok": True, "status": "green", "activation": activation}


# ------------------------------------------------------------------------------------------------ the member's own view
# Product-alignment work order (2026-12-10): explain the activation rule BEFORE the qualifying purchase and show the member's
# real position. Read-only: nothing here changes a status, and no client request can activate anyone (only the admin approval
# above does). The rule shown is the owner-approved one in activation_rules: ONE order of at least Rs 2,500 before GST, paid
# (or, for cash on delivery, fully collected), not cancelled or refunded, then reviewed and approved by an admin.
me_router = APIRouter(prefix="/api/me/homegenie-activation", tags=["activation"])

RULE_TEXT = ("To become an active HomeGenie, place one order of at least Rs 2,500 before GST. GST and the cash-on-delivery fee do "
             "not count, and several smaller orders are not added together. When the order is paid (or its cash on delivery is "
             "fully collected) and it is not cancelled or refunded, our team reviews it and activates your account. Creating an "
             "account on its own does not make you an active HomeGenie.")
REASON_TEXT = {
    "subtotal_below_minimum": "This order is below Rs 2,500 before GST.",
    "order_cancelled_or_unfulfillable": "This order was cancelled, so it cannot count.",
    "order_refunded": "This order was refunded (fully or partly), so it cannot count.",
    "payment_not_confirmed": "Payment for this order is not confirmed yet.",
    "cod_collection_not_proven": "The cash-on-delivery payment for this order is not confirmed as fully collected yet.",
}
_WAITING = ("payment_not_confirmed", "cod_collection_not_proven")      # may still qualify later, without the member doing anything


@me_router.get("")
async def my_activation(user: dict = Depends(get_current_user)):
    base = {"min_subtotal_paise": ACTIVATION_MIN_PAISE, "rule": RULE_TEXT}
    if user.get("role") != "distributor":
        why = ("Customer accounts shop without the HomeGenie programme." if user.get("role") == "customer"
               else "HomeGenie activation applies only to HomeGenie accounts.")
        return {**base, "applies": False, "state": "not_applicable", "note": why}
    if user.get("status") == "green":
        act = user.get("activation") or {}
        return {**base, "applies": True, "state": "active", "activated_at": act.get("approved_at") or user.get("approved_at"),
                "activation_order_number": act.get("order_number"),
                "note": "Your HomeGenie account is active."}
    rows = await db.orders.find({"user_id": user["id"], "subtotal_paise": {"$gte": ACTIVATION_MIN_PAISE}}, _ORDER_FIELDS) \
        .sort("created_at", -1).to_list(50)
    orders = []
    for o in rows:
        reason = disqualification(o)
        orders.append({"order_number": o.get("order_number"), "subtotal_paise": qualifying_subtotal_paise(o),
                       "qualifies": reason == "", "waiting": reason in _WAITING, "reason": reason or "ok",
                       "explanation": "This order meets the rule and is waiting for our team's review." if not reason
                       else REASON_TEXT.get(reason, "This order cannot count.")})
    if any(o["qualifies"] for o in orders):
        state, note = "awaiting_review", "You have a qualifying order. Our team will review it and activate your account."
    elif any(o["waiting"] for o in orders):
        state, note = "order_in_progress", "Your order is large enough. It can count once its payment is confirmed."
    else:
        state, note = "no_qualifying_order", "You have no qualifying order yet."
    return {**base, "applies": True, "state": state, "orders": orders, "note": note}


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
    applies = user.get("role") == "distributor" and user.get("status") != "green"
    meets = subtotal_p >= ACTIVATION_MIN_PAISE
    return {"applies": applies, "subtotal_before_gst_paise": subtotal_p, "min_subtotal_paise": ACTIVATION_MIN_PAISE,
            "meets_minimum": meets, "short_by_paise": max(ACTIVATION_MIN_PAISE - subtotal_p, 0), "unpriced_items": unpriced,
            "note": ("This order is large enough to count once it is paid and not cancelled or refunded; our team then reviews it."
                     if meets else "One order needs at least Rs 2,500 before GST to count toward activation.")}
