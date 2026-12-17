"""HomeGenie reward catalogue and points redemption (founder work order 2026-12-10, Part 6).

WHAT IS DECIDED HERE AND WHAT IS NOT
- Nothing in this module invents a reward, a points price, a stock level or a promise. Admins enter every item and its points
  price; an item a member can redeem must be made AVAILABLE by a finance-authorised admin who did not last edit it.
- Redemption is OFF until a super admin switches it on (`rewards_redemption_enabled`, default False): the tax treatment of
  rewards given to members, delivery / ownership / registration obligations and the fulfilment process are open owner and
  tax-adviser decisions (OD-ALIGN-06). With it off the catalogue can still be browsed and nothing can be redeemed.
- Points are the existing HomeGenie Points (wallet available balance, 1 point = `point_value` rupees, default 1).

ITEM STATUS   draft (admins only) | planned (shown as illustrative, never redeemable) | available | unavailable (shown, paused)
REDEMPTION    reserving -> requested -> approved -> fulfilled          (points used when fulfilled)
                       \\-> not_reserved (not enough points / no stock: nothing moved)
              requested | approved -> rejected (admin) | cancelled (member, while requested)   (points and stock returned)

MONEY SAFETY (same pattern as withdrawal_intents.py; no multi-document transactions)
- The redemption is written FIRST (its id is derived from the member's idempotency key, so a retried request is the same one).
- Stock is claimed at most once per redemption: the item update matches only while the redemption id is not in `stock_ops` and
  stock is left, and pushes the id in the same update; returning stock pushes into `stock_returned` the same way.
- Points: the wallet update matches only while `reward_hold:<id>` is absent from wallet.applied_ops and the available balance
  covers the price, and pushes it in the same update (available -> pending). Fulfil (`reward_used:<id>`: pending -> used) and
  return (`reward_returned:<id>`: pending -> available) are exclusive the same way. Every move has one ledger row
  (type REWARD_REDEMPTION, HELD / PAID / REJECTED, unique op_key), which wallet_reconcile treats exactly like a withdrawal.
- Two concurrent redemptions can never spend the same points twice: the balance condition is inside the atomic update.
"""
import hashlib
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from core import (db, get_current_user, get_or_create_wallet, get_settings, log_audit, new_id, now_iso, paise_to_float,
                  require_admin, create_notification)

logger = logging.getLogger("homegenies")
router = APIRouter(prefix="/api", tags=["rewards"])

ITEM_STATUSES = ("draft", "planned", "available", "unavailable")
SHOWN = ("planned", "available", "unavailable")
EDIT_ROLES = ("super_admin", "admin")
FINANCE_ROLES = ("super_admin", "accounts_admin")          # may make an item redeemable, approve, fulfil, reject
SWITCH_ROLES = ("super_admin",)
OFF_NOTE = ("Reward redemption is not open yet. The catalogue shows what is planned; the tax treatment and the delivery "
            "process for rewards still need the owner's decision.")
RESERVING, NOT_RESERVED, REQUESTED, APPROVED, FULFILLED, REJECTED, CANCELLED = (
    "reserving", "not_reserved", "requested", "approved", "fulfilled", "rejected", "cancelled")
OPEN_STATES = (REQUESTED, APPROVED)


def hold_op(rid: str) -> str:
    return f"reward_hold:{rid}"


def used_op(rid: str) -> str:
    return f"reward_used:{rid}"


def returned_op(rid: str) -> str:
    return f"reward_returned:{rid}"


def void_op(rid: str) -> str:
    return f"reward_void:{rid}"


async def _point_paise() -> int:
    s = await get_settings()
    return int(round(float(s.get("point_value", 1.0)) * 100))


async def redemption_enabled() -> bool:
    return bool((await get_settings()).get("rewards_redemption_enabled", False))


def _member_view(it: dict) -> dict:
    return {k: it.get(k) for k in ("id", "name", "name_hi", "description", "image", "image_alt", "points_required", "status",
                                   "category", "fulfilment_note", "is_demo")} | {"in_stock": (it.get("stock_left") or 0) > 0}


# ------------------------------------------------------------------------------------------------------------ members
@router.get("/rewards/catalogue")
async def catalogue(user: dict = Depends(get_current_user)):
    """Reward items members can see (planned, available, unavailable) with the member's points. Customers see nothing to redeem."""
    from commission import is_commission_eligible
    items = await db.reward_items.find({"status": {"$in": list(SHOWN)}}, {"_id": 0}).sort([("points_required", 1), ("name", 1)]).to_list(200)
    w = await get_or_create_wallet(user["id"]) if user.get("role") == "distributor" else None
    pp = await _point_paise()
    from hg_programme import compliance_suspended, money_out_block, purchase_suspended
    enabled = await redemption_enabled()
    # Phase 5 demo finding: say up front that redemption is paused (instead of offering the button and refusing afterwards)
    paused = bool(money_out_block(user))
    return {"items": [_member_view(i) for i in items], "redemption_enabled": enabled, "note": None if enabled else OFF_NOTE,
            "can_redeem": enabled and is_commission_eligible(user) and not paused,
            "paused": {"compliance": compliance_suspended(user), "purchase": purchase_suspended(user)} if paused else None,
            "points_available": (w["available_balance_paise"] // pp) if w else 0, "point_value_paise": pp,
            "rules": "Every redemption is reviewed by our team. Your points are set aside when you ask and used only when the "
                     "reward is handed over; if it is not approved, they come back to you. Items marked 'Planned' are shown "
                     "to explain the programme and cannot be redeemed yet."}


class RedeemIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=8, max_length=64)


def _rid(user_id: str, key: str) -> str:
    return "rw_" + hashlib.sha256(f"{user_id}|{key}".encode()).hexdigest()[:24]


@router.post("/rewards/redeem")
async def redeem(body: RedeemIn, request: Request, user: dict = Depends(get_current_user)):
    """Ask for a reward. Server-side checks: redemption is open, the member is an active HomeGenie, the item is available and in
    stock, the points cover the price. Retrying with the same idempotency key returns the same redemption."""
    from commission import is_commission_eligible
    if not await redemption_enabled():
        raise HTTPException(status_code=409, detail=OFF_NOTE)
    if not is_commission_eligible(user):
        raise HTTPException(status_code=403, detail="Rewards can be redeemed by active HomeGenies only.")
    from hg_programme import money_out_block
    blocked = money_out_block(user)
    if blocked:                         # Phase 5: points are earnings; a suspended HG cannot spend them either (held, still visible)
        raise HTTPException(status_code=403, detail=blocked)
    rid = _rid(user["id"], body.idempotency_key)
    existing = await db.reward_redemptions.find_one({"id": rid}, {"_id": 0})
    if existing:
        if existing["item_id"] != body.item_id:
            raise HTTPException(status_code=409, detail="This request key was already used for another reward.")
        if existing["status"] == RESERVING:
            await settle(existing, user, request)
        return await _redemption_view(rid)
    item = await db.reward_items.find_one({"id": body.item_id}, {"_id": 0})
    if not item or item.get("status") != "available":
        raise HTTPException(status_code=409, detail="This reward cannot be redeemed right now.")
    cost_paise = int(item["points_required"]) * await _point_paise()
    w = await get_or_create_wallet(user["id"])
    if w["available_balance_paise"] < cost_paise:
        raise HTTPException(status_code=409, detail=f"You need {item['points_required']} available points for this reward.")
    doc = {"id": rid, "user_id": user["id"], "distributor_id": user.get("distributor_id"), "item_id": item["id"],
           "item_name": item["name"], "item_version": item.get("version", 1), "points": int(item["points_required"]),
           "amount_paise": cost_paise, "status": RESERVING, "is_demo": bool(item.get("is_demo")),
           "history": [{"status": RESERVING, "at": now_iso(), "by": user["id"]}], "created_at": now_iso(), "updated_at": now_iso()}
    try:
        await db.reward_redemptions.insert_one(dict(doc))
    except Exception:                                   # a concurrent retry with the same key inserted it first
        pass
    doc = await db.reward_redemptions.find_one({"id": rid}, {"_id": 0})
    await settle(doc, user, request)
    view = await _redemption_view(rid)
    if view["status"] == NOT_RESERVED:
        raise HTTPException(status_code=409, detail=view.get("closed_reason_text") or "This reward could not be reserved.")
    return view


async def _claim_stock(rd: dict) -> bool:
    if await db.reward_items.find_one({"id": rd["item_id"], "stock_ops": rd["id"]}, {"_id": 1}):
        return True
    res = await db.reward_items.update_one({"id": rd["item_id"], "status": "available", "stock_left": {"$gte": 1},
                                            "stock_ops": {"$ne": rd["id"]}},
                                           {"$inc": {"stock_left": -1}, "$push": {"stock_ops": rd["id"]}})
    return res.modified_count == 1


async def _return_stock(rd: dict) -> None:
    await db.reward_items.update_one({"id": rd["item_id"], "stock_ops": rd["id"], "stock_returned": {"$ne": rd["id"]}},
                                     {"$inc": {"stock_left": 1}, "$push": {"stock_returned": rd["id"]}})


async def _wallet_move(user_id: str, op: str, exclusive: list, flt: dict, inc_paise: dict) -> bool:
    """One keyed wallet move: applied only if `op` and the ops it excludes are absent and `flt` holds. True if it is applied
    (now or before)."""
    from money_guard import ensure as _guard
    await _guard("wallet")
    await get_or_create_wallet(user_id)
    inc = {}
    for k, v in inc_paise.items():
        inc[k + "_paise"] = v
        inc[k] = paise_to_float(v)
    res = await db.wallets.update_one({"user_id": user_id, "applied_ops": {"$nin": [op] + exclusive}, **flt},
                                      {"$inc": inc, "$push": {"applied_ops": op}, "$set": {"updated_at": now_iso()}})
    if res.modified_count == 1:
        return True
    w = await db.wallets.find_one({"user_id": user_id}, {"_id": 0, "applied_ops": 1}) or {}
    return op in (w.get("applied_ops") or [])


async def _ledger(rd: dict, op: str, status: str, direction: str, text: str, by: str) -> None:
    from financial_ops import ensure_ledger
    await ensure_ledger({"id": new_id(), "user_id": rd["user_id"], "type": "REWARD_REDEMPTION", "status": status,
                         "direction": direction, "amount": paise_to_float(rd["amount_paise"]), "amount_paise": rd["amount_paise"],
                         "reference": rd["id"], "op_key": op, "created_by": by, "created_at": now_iso(),
                         "description": f"{text}: {rd['item_name']} ({rd['points']} points)"})


async def _set_status(rid: str, frm: tuple, to: str, by: str, extra: Optional[dict] = None) -> bool:
    now = now_iso()
    res = await db.reward_redemptions.update_one({"id": rid, "status": {"$in": list(frm)}},
                                                 {"$set": {"status": to, "updated_at": now, **(extra or {})},
                                                  "$push": {"history": {"status": to, "at": now, "by": by,
                                                                        **({"reason": extra.get("reason")} if extra and extra.get("reason") else {})}}})
    return res.modified_count == 1


async def settle(rd: dict, actor: Optional[dict] = None, request=None) -> str:
    """Drive a redemption from `reserving` to `requested` (stock and points set aside) or `not_reserved` (nothing kept). Safe to
    repeat and to run concurrently; a crash at any step is finished by the next call."""
    if rd.get("status") != RESERVING:
        return rd.get("status")
    by = (actor or {}).get("id", "system")
    ops = set((await db.wallets.find_one({"user_id": rd["user_id"]}, {"_id": 0, "applied_ops": 1}) or {}).get("applied_ops") or [])
    held = hold_op(rd["id"]) in ops
    if not held and void_op(rd["id"]) not in ops:
        if not await _claim_stock(rd):
            await _wallet_move(rd["user_id"], void_op(rd["id"]), [hold_op(rd["id"])], {}, {})
            await _set_status(rd["id"], (RESERVING,), NOT_RESERVED, by, {"closed_reason": "out_of_stock"})
            return NOT_RESERVED
        held = await _wallet_move(rd["user_id"], hold_op(rd["id"]), [void_op(rd["id"])],
                                  {"available_balance_paise": {"$gte": rd["amount_paise"]}},
                                  {"available_balance": -rd["amount_paise"], "pending_balance": rd["amount_paise"]})
        if not held:
            await _wallet_move(rd["user_id"], void_op(rd["id"]), [hold_op(rd["id"])], {}, {})
            ops = set((await db.wallets.find_one({"user_id": rd["user_id"]}, {"_id": 0, "applied_ops": 1}) or {}).get("applied_ops") or [])
            held = hold_op(rd["id"]) in ops
    if not held:
        await _return_stock(rd)
        await _set_status(rd["id"], (RESERVING,), NOT_RESERVED, by, {"closed_reason": "insufficient_points"})
        return NOT_RESERVED
    await _ledger(rd, hold_op(rd["id"]), "HELD", "debit", "Reward requested (points set aside)", by)
    if await _set_status(rd["id"], (RESERVING,), REQUESTED, by, {"requested_at": now_iso()}):
        await log_audit(actor, "reward_redemption_requested", "reward_redemption", rd["id"],
                        new_value={"item_id": rd["item_id"], "points": rd["points"], "amount_paise": rd["amount_paise"]}, request=request)
        await create_notification(rd["user_id"], "reward", "Reward requested",
                                  f"Your request for {rd['item_name']} is waiting for review. {rd['points']} points are set aside.",
                                  "रिवॉर्ड अनुरोध", f"{rd['item_name']} के लिए आपका अनुरोध समीक्षा में है। {rd['points']} पॉइंट्स अलग रखे गए हैं।")
    return REQUESTED


REASON_TEXT = {"out_of_stock": "This reward is out of stock.", "insufficient_points": "You do not have enough available points."}


async def _redemption_view(rid: str) -> dict:
    rd = await db.reward_redemptions.find_one({"id": rid}, {"_id": 0}) or {}
    if rd.get("closed_reason"):
        rd["closed_reason_text"] = REASON_TEXT.get(rd["closed_reason"], rd["closed_reason"])
    return rd


@router.get("/rewards/redemptions")
async def my_redemptions(user: dict = Depends(get_current_user)):
    rows = await db.reward_redemptions.find({"user_id": user["id"]}, {"_id": 0}).sort([("created_at", -1)]).to_list(100)
    for r in rows:
        if r["status"] == RESERVING:                    # finish a request a crash interrupted
            r["status"] = await settle(r, user)
        if r.get("closed_reason"):
            r["closed_reason_text"] = REASON_TEXT.get(r["closed_reason"], r["closed_reason"])
    return {"items": rows}


async def _give_back(rd: dict, to: str, by: dict, reason: str, request=None) -> dict:
    """requested / approved -> rejected | cancelled: points back to available, stock back, at most once."""
    if rd["status"] not in OPEN_STATES and rd["status"] != to:
        raise HTTPException(status_code=409, detail="This redemption is already finished.")
    ok = await _wallet_move(rd["user_id"], returned_op(rd["id"]), [used_op(rd["id"])],
                            {"pending_balance_paise": {"$gte": rd["amount_paise"]}},
                            {"pending_balance": -rd["amount_paise"], "available_balance": rd["amount_paise"]})
    if not ok:
        raise HTTPException(status_code=409, detail="The points for this redemption are no longer set aside; finance must review it.")
    await _ledger(rd, returned_op(rd["id"]), "REJECTED", "credit", "Reward not given - points returned", by["id"])
    await _return_stock(rd)
    if await _set_status(rd["id"], OPEN_STATES, to, by["id"], {"reason": reason, f"{to}_at": now_iso(), f"{to}_by": by["id"]}):
        await log_audit(by, f"reward_redemption_{to}", "reward_redemption", rd["id"], new_value={"reason": reason}, request=request)
        await create_notification(rd["user_id"], "reward", f"Reward request {to}",
                                  f"Your request for {rd['item_name']} was {to}. {rd['points']} points are available again.",
                                  "रिवॉर्ड अनुरोध", f"{rd['item_name']} के लिए आपका अनुरोध {to} हुआ। {rd['points']} पॉइंट्स फिर उपलब्ध हैं।")
    return await _redemption_view(rd["id"])


POINT_KIND = {"HG_PURCHASE_BENEFIT": "purchase_benefit", "HG_LINK_COMMISSION": "referral",
              "COMMISSION_DIRECT": "earlier_rules", "COMMISSION_REFERRAL": "earlier_rules", "COMMISSION_TEAM": "earlier_rules"}


@router.get("/points/summary")
async def points_summary(user: dict = Depends(get_current_user)):
    """Part 6 points dashboard: the member's HomeGenie Points, in points (never as money), from the same records as the wallet
    and the commission statement. Nothing here converts points to cash or adds an expiry; withdrawal and redemption keep their
    own rules. Customers have no points."""
    from money import paise_of
    if user.get("role") != "distributor":
        raise HTTPException(status_code=403, detail="Points are part of the HomeGenie programme.")
    pp = await _point_paise()
    pts = lambda paise: int(paise) // pp                                    # noqa: E731  (whole points, as the catalogue shows)
    w = await get_or_create_wallet(user["id"])
    earned = {k: {"pending": 0, "released": 0, "reversed": 0} for k in ("purchase_benefit", "referral", "earlier_rules")}
    legacy_team_held = 0
    async for c in db.commissions.find({"user_id": user["id"]}, {"_id": 0}):
        kind = POINT_KIND.get(c.get("type"))
        if not kind:
            continue
        amt, rev = paise_of(c, "amount_paise", "amount"), paise_of(c, "reversed_paise", "reversed_amount")
        net = 0 if c.get("status") == "REVERSED" else max(amt - rev, 0)
        if c.get("type") == "COMMISSION_TEAM" and not c.get("released_at"):
            legacy_team_held += net                                      # retired team record still held: history, not pending
            continue
        earned[kind]["reversed"] += rev                                  # as the commission statement counts it
        earned[kind]["released" if c.get("released_at") else "pending"] += net
    totals = {k: sum(v[k] for v in earned.values()) for k in ("pending", "released", "reversed")}
    redeemed = set_aside = 0
    async for r in db.reward_redemptions.find({"user_id": user["id"], "status": {"$in": [REQUESTED, APPROVED, FULFILLED]}},
                                              {"_id": 0, "status": 1, "amount_paise": 1}):
        if r["status"] == FULFILLED:
            redeemed += int(r.get("amount_paise") or 0)
        else:
            set_aside += int(r.get("amount_paise") or 0)
    wd_open = wd_paid = 0
    async for r in db.withdrawal_requests.find({"user_id": user["id"], "status": {"$in": ["pending", "under_review", "approved", "paid"]}},
                                               {"_id": 0, "amount_paise": 1, "status": 1}):
        if r["status"] == "paid":
            wd_paid += int(r.get("amount_paise") or 0)
        else:
            wd_open += int(r.get("amount_paise") or 0)
    history = []
    async for t in db.wallet_transactions.find({"user_id": user["id"]}, {"_id": 0}).sort("created_at", -1).limit(200):
        history.append({"id": t.get("id"), "type": t.get("type"), "status": t.get("status"), "direction": t.get("direction"),
                        "points": pts(paise_of(t, "amount_paise", "amount")), "description": t.get("description"),
                        "order_number": t.get("order_number"), "created_at": t.get("created_at")})
    return {
        "available": pts(w["available_balance_paise"]),
        "pending": pts(totals["pending"]),
        "released": pts(totals["released"]),
        "reversed": pts(totals["reversed"]),
        "redeemed": pts(redeemed),
        "set_aside_for_rewards": pts(set_aside),
        "set_aside_for_withdrawals": pts(wd_open),
        "withdrawn": pts(wd_paid),                                       # paid withdrawals only (rewards are counted as redeemed)
        "by_kind": {k: {x: pts(v) for x, v in d.items()} for k, d in earned.items()},
        "legacy_team_held": pts(legacy_team_held),                       # not pending, not available: retired (OD-ALIGN-03)
        "history": history,
        "notes": ["Pending points become available after delivery and the return window.",
                  "Reversed points were taken back because an order was cancelled or refunded.",
                  "Points set aside belong to an open withdrawal or reward request; they come back if it is not completed."],
    }


class CancelIn(BaseModel):
    reason: str = Field(default="Cancelled by the member", max_length=300)


@router.post("/rewards/redemptions/{rid}/cancel")
async def cancel(rid: str, body: CancelIn, request: Request, user: dict = Depends(get_current_user)):
    rd = await db.reward_redemptions.find_one({"id": rid, "user_id": user["id"]}, {"_id": 0})
    if not rd:
        raise HTTPException(status_code=404, detail="Redemption not found.")
    if rd["status"] not in (REQUESTED, CANCELLED):
        raise HTTPException(status_code=409, detail="Only a request that has not been approved yet can be cancelled.")
    return await _give_back(rd, CANCELLED, user, (body.reason or "").strip()[:300] or "Cancelled by the member", request)


# -------------------------------------------------------------------------------------------------------------- admin
class ItemIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    name_hi: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=1000)
    image: str = Field(default="", max_length=500)
    image_alt: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=60)
    points_required: int = Field(gt=0, le=100_000_000)
    stock: int = Field(ge=0, le=1_000_000)
    fulfilment_note: str = Field(min_length=10, max_length=600)    # what the member is told about how the reward is handed over
    status: str = "draft"
    version: Optional[int] = None

    @field_validator("status")
    @classmethod
    def _st(cls, v: str) -> str:
        if v not in ITEM_STATUSES:
            raise ValueError("status must be draft, planned, available or unavailable")
        return v

    @field_validator("image")
    @classmethod
    def _img(cls, v: str) -> str:
        if not v:
            return v
        from validators import safe_image_refs
        return safe_image_refs([v], 1)[0]


def _need(admin: dict, roles: tuple, what: str) -> None:
    if admin.get("role") not in roles:
        raise HTTPException(status_code=403, detail=f"Your role cannot {what}.")


async def _check_available(admin: dict, item: dict, target: str) -> None:
    """Making an item redeemable is a financial promise: a finance-authorised admin who did not last edit it."""
    if target == "available" and item.get("status") != "available":
        _need(admin, FINANCE_ROLES, "make a reward redeemable")
        if item.get("updated_by") == admin["id"]:
            raise HTTPException(status_code=403, detail="A different admin must make a reward redeemable than the one who last edited it.")


@router.get("/admin/rewards/items")
async def admin_items(admin: dict = Depends(require_admin)):
    rows = await db.reward_items.find({}, {"_id": 0, "stock_ops": 0, "stock_returned": 0}).sort([("created_at", -1)]).to_list(500)
    return {"items": rows, "redemption_enabled": await redemption_enabled(), "statuses": ITEM_STATUSES}


@router.post("/admin/rewards/items")
async def admin_create(body: ItemIn, request: Request, admin: dict = Depends(require_admin)):
    _need(admin, EDIT_ROLES, "create rewards")
    if body.status == "available":
        raise HTTPException(status_code=409, detail="Create the reward first; a different finance admin then makes it redeemable.")
    now = now_iso()
    doc = {**body.model_dump(exclude={"version"}), "id": new_id(), "stock_left": body.stock, "stock_ops": [], "stock_returned": [],
           "version": 1, "created_by": admin["id"], "updated_by": admin["id"], "created_at": now, "updated_at": now,
           "history": [{"action": "created", "status": body.status, "by": admin["id"], "at": now}]}
    await db.reward_items.insert_one(dict(doc))
    await log_audit(admin, "reward_item_created", "reward_item", doc["id"],
                    new_value={"name": doc["name"], "points_required": doc["points_required"], "status": doc["status"]}, request=request)
    doc.pop("_id", None)
    return doc


@router.put("/admin/rewards/items/{iid}")
async def admin_update(iid: str, body: ItemIn, request: Request, admin: dict = Depends(require_admin)):
    """Edit an item (version-checked). Changing the points price, stock or text of a redeemable item takes it back to
    'unavailable' until it is made redeemable again; open redemptions keep the price they were requested at."""
    _need(admin, EDIT_ROLES + FINANCE_ROLES, "edit rewards")
    item = await db.reward_items.find_one({"id": iid}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Reward not found.")
    if body.version != item["version"]:
        raise HTTPException(status_code=409, detail="This reward was changed by someone else. Reload and try again.")
    target = body.status
    changed = {k: v for k, v in body.model_dump(exclude={"version", "status"}).items() if item.get(k) != v}
    if changed and item.get("status") == "available":
        target = "unavailable" if target == "available" else target
    if target != item.get("status"):
        await _check_available(admin, {**item, "updated_by": admin["id"] if changed else item.get("updated_by")}, target)
    sets = {**changed, "status": target, "updated_at": now_iso(), "updated_by": admin["id"] if changed else item.get("updated_by")}
    if "stock" in changed:
        sets["stock_left"] = max(0, item.get("stock_left", 0) + changed["stock"] - item.get("stock", 0))
    res = await db.reward_items.update_one({"id": iid, "version": item["version"]},
                                           {"$set": sets, "$inc": {"version": 1},
                                            "$push": {"history": {"action": "edited", "fields": sorted(changed), "status": target,
                                                                  "by": admin["id"], "at": now_iso()}}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="This reward was changed by someone else. Reload and try again.")
    await log_audit(admin, "reward_item_updated", "reward_item", iid, old_value={"status": item.get("status")},
                    new_value={"fields": sorted(changed), "status": target}, request=request)
    return await db.reward_items.find_one({"id": iid}, {"_id": 0, "stock_ops": 0, "stock_returned": 0})


class SwitchIn(BaseModel):
    enabled: bool
    reason: str = Field(min_length=10, max_length=300)


@router.post("/admin/rewards/redemption-switch")
async def admin_switch(body: SwitchIn, request: Request, admin: dict = Depends(require_admin)):
    """Open or close redemption for everyone (super admin only, with a reason, audited). Closing it does not touch open requests."""
    _need(admin, SWITCH_ROLES, "open or close reward redemption")
    old = await redemption_enabled()
    await get_settings()                                # makes sure the settings document exists
    await db.business_settings.update_one({"id": "business_settings"},
                                          {"$set": {"rewards_redemption_enabled": body.enabled, "updated_at": now_iso()}})
    await log_audit(admin, "rewards_redemption_switch", "settings", "business_settings", old_value={"enabled": old},
                    new_value={"enabled": body.enabled, "reason": body.reason.strip()}, request=request)
    return {"redemption_enabled": body.enabled}


@router.get("/admin/rewards/redemptions")
async def admin_redemptions(status: Optional[str] = None, admin: dict = Depends(require_admin)):
    q = {"status": status} if status else {}
    rows = await db.reward_redemptions.find(q, {"_id": 0}).sort([("created_at", -1)]).to_list(300)
    return {"items": rows}


class ActionIn(BaseModel):
    action: str
    reason: str = Field(default="", max_length=300)
    fulfilment_reference: str = Field(default="", max_length=80)


@router.post("/admin/rewards/redemptions/{rid}/action")
async def admin_action(rid: str, body: ActionIn, request: Request, admin: dict = Depends(require_admin)):
    """approve (requested -> approved) | fulfil (approved -> fulfilled: points used; needs a reference and a different finance
    admin than the approver) | reject (requested / approved -> rejected: points and stock returned; needs a reason)."""
    _need(admin, FINANCE_ROLES, "act on reward redemptions")
    rd = await db.reward_redemptions.find_one({"id": rid}, {"_id": 0})
    if not rd:
        raise HTTPException(status_code=404, detail="Redemption not found.")
    reason = (body.reason or "").strip()
    if body.action == "approve":
        if rd["status"] == APPROVED:
            return rd
        if not await _set_status(rid, (REQUESTED,), APPROVED, admin["id"], {"approved_by": admin["id"], "approved_at": now_iso()}):
            raise HTTPException(status_code=409, detail="Only a requested redemption can be approved.")
        await log_audit(admin, "reward_redemption_approved", "reward_redemption", rid, request=request)
        await create_notification(rd["user_id"], "reward", "Reward approved", f"Your request for {rd['item_name']} is approved.",
                                  "रिवॉर्ड स्वीकृत", f"{rd['item_name']} के लिए आपका अनुरोध स्वीकृत हुआ।")
        return await _redemption_view(rid)
    if body.action == "reject":
        if len(reason) < 10:
            raise HTTPException(status_code=400, detail="Give a reason (at least 10 characters).")
        return await _give_back(rd, REJECTED, admin, reason, request)
    if body.action == "fulfil":
        if rd["status"] == FULFILLED:
            return rd
        if rd["status"] != APPROVED:
            raise HTTPException(status_code=409, detail="A redemption must be approved before it is marked handed over.")
        if rd.get("approved_by") == admin["id"]:
            raise HTTPException(status_code=403, detail="The admin who approved this redemption cannot also mark it handed over.")
        ref = (body.fulfilment_reference or "").strip()
        if len(ref) < 3:
            raise HTTPException(status_code=400, detail="Give a hand-over reference (delivery or receipt number).")
        ok = await _wallet_move(rd["user_id"], used_op(rid), [returned_op(rid)], {"pending_balance_paise": {"$gte": rd["amount_paise"]}},
                                {"pending_balance": -rd["amount_paise"], "total_withdrawn": rd["amount_paise"]})
        if not ok:
            raise HTTPException(status_code=409, detail="The points for this redemption are no longer set aside; finance must review it.")
        await _ledger(rd, used_op(rid), "PAID", "debit", f"Reward handed over (ref {ref})", admin["id"])
        if await _set_status(rid, (APPROVED,), FULFILLED, admin["id"], {"fulfilled_by": admin["id"], "fulfilled_at": now_iso(),
                                                                       "fulfilment_reference": ref}):
            await log_audit(admin, "reward_redemption_fulfilled", "reward_redemption", rid, new_value={"reference": ref}, request=request)
            await create_notification(rd["user_id"], "reward", "Reward handed over",
                                      f"{rd['item_name']} is marked as handed over (ref {ref}). {rd['points']} points were used.",
                                      "रिवॉर्ड सौंपा गया", f"{rd['item_name']} सौंपा गया (संदर्भ {ref})। {rd['points']} पॉइंट्स उपयोग हुए।")
        return await _redemption_view(rid)
    raise HTTPException(status_code=400, detail="Unknown action.")
