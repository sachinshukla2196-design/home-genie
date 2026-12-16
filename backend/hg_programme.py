"""HomeGenie programme rules (owner decisions of 2026-12-15). One place for who is an HG, what qualifies, and what suspends.

LIFECYCLE
  1. Application -> admin suitability assessment -> explicit admin APPROVAL (role distributor, status green). No purchase needed
     to be approved (activation_routes).
  2. QUALIFYING PURCHASE: the approved HG's first personal purchase whose product value EXCLUDING GST, at the approved selling price
     and BEFORE the 30 % benefit, is at least Rs 2,500 (QUALIFYING_MIN_PAISE). "Personal" = not placed through another HG's
     recently opened link: an HG buying through another HG's link is a customer for that order (that HG may earn the 10 %).
  3. 30 % PERSONAL PURCHASE BENEFIT: on that first qualifying purchase ONLY, 30 % of the same ex-GST value. Never on later purchases.
     Provisional (pending) until the return window closes; reversed in full if the purchase is refunded.
  4. QUALIFIED = approved + a qualifying purchase whose payment is confirmed. Only a qualified HG can share product links and earn
     the 10 % sharing commission (is_commission_eligible in commission.py).
  5. PURCHASE-RELATED SUSPENSION: the qualifying purchase is refunded (returned or cancelled after payment) while its return window
     is still open -> the benefit is not credited (reversed) and the HG is suspended from WITHDRAWING. Links keep working, customer
     sales and provisional commissions keep being recorded and stay visible. A replacement qualifying purchase (same rule, at least
     Rs 2,500 ex-GST, personal) clears the suspension automatically once its payment is confirmed; it earns NO second 30 %.
  6. COMPLIANCE SUSPENSION (instruction section 8): an admin suspends an HG for suspected fraud or a policy violation, with a written
     reason and evidence. The public shop, links, customer orders, sales and Bronze accumulation all continue; commissions stay
     recorded but are held: no withdrawal and no reward redemption. Only an admin reactivates, after review, with a written
     resolution. It is independent of the purchase-related suspension: when both apply, BOTH must be cleared before money can leave.
  Never both the 30 % and the 10 % on one order.

HGs activated under the earlier purchase-first rule (`activation.order_id`) already made a qualifying purchase before approval: they
count as QUALIFIED and receive no further 30 % benefit.

Suspension history is append-only (`hg_suspension_history`): every suspension and clearance is a new record, never edited.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from core import db, now_iso, new_id, create_notification, log_audit
from money import paise_of

QUALIFYING_MIN_PAISE = 250_000          # Rs 2,500.00 of product value excluding GST
BENEFIT_PCT_DEFAULT = 30.0
PURCHASE_SUSPENSION = "purchase"
COMPLIANCE_SUSPENSION = "compliance"


# ------------------------------------------------------------------------------------------------ pure rules
def qualifying_value_paise(order: dict) -> int:
    """Product value excluding GST at the approved selling price, before the 30 % benefit: the order's pre-GST merchandise subtotal
    (sum of each line's taxable value). Customer offers cannot reduce it: coupons are refused at checkout (OD-P08-02)."""
    return paise_of(order, "subtotal_paise", "subtotal")


def benefit_base_paise(order: dict) -> int:
    """The 30 % is calculated on the selling price excluding GST - the same ex-GST product value."""
    return qualifying_value_paise(order)


def meets_threshold(value_paise: int) -> bool:
    return int(value_paise) >= QUALIFYING_MIN_PAISE


def is_approved(u: Optional[dict]) -> bool:
    """Admin-approved HomeGenie (role distributor, status green)."""
    return bool(u) and u.get("role") == "distributor" and u.get("status") == "green"


def is_qualified(u: Optional[dict]) -> bool:
    """Approved AND has made a qualifying purchase (this rule) or was activated on a qualifying purchase (earlier rule)."""
    return is_approved(u) and bool(u.get("hg_qualification") or (u.get("activation") or {}).get("order_id"))


def purchase_suspended(u: Optional[dict]) -> bool:
    return bool(((u or {}).get("hg_suspensions") or {}).get(PURCHASE_SUSPENSION))


def compliance_suspended(u: Optional[dict]) -> bool:
    return bool(((u or {}).get("hg_suspensions") or {}).get(COMPLIANCE_SUSPENSION))


def money_out_block(u: Optional[dict]) -> Optional[str]:
    """Why this HG may not take money out (withdraw or redeem points) now, or None. Both suspension types are checked: when both
    apply, both must be cleared."""
    reasons = []
    if purchase_suspended(u):
        reasons.append("your qualifying purchase was refunded (a new qualifying purchase of at least Rs 2,500 excluding GST "
                       "restores this once it is paid)")
    if compliance_suspended(u):
        reasons.append("your account is under a compliance review (only our team can lift this after the review)")
    if not reasons:
        return None
    return "Withdrawals and reward redemptions are paused because " + " and ".join(reasons) + \
        ". Your earnings stay recorded and visible."


def placed_through_other_hg_link(marketing: Optional[dict]) -> bool:
    """The order was placed through a product link another HG shared and the buyer opened (provisional attribution basis)."""
    return (marketing or {}).get("basis") == "candidate"


def personal_qualifying_at_order(user: dict, value_paise: int, marketing: Optional[dict]) -> bool:
    """Decided by the server when the order is placed: could this order be the HG's qualifying purchase (first, or a replacement
    after a returned one)? Re-checked atomically when the payment is confirmed (claim_qualification)."""
    if not is_approved(user) or not meets_threshold(value_paise) or placed_through_other_hg_link(marketing):
        return False
    q = user.get("hg_qualification")
    if q:
        return q.get("status") == "returned"                     # only a replacement for a returned qualifying purchase
    return not (user.get("activation") or {}).get("order_id")   # earlier-rule HGs are already qualified


def window_closed(order: dict, window_days: int, now: Optional[datetime] = None) -> bool:
    from eligibility import delivered_at
    d = delivered_at(order)
    return bool(d) and (now or datetime.now(timezone.utc)) >= d + timedelta(days=int(window_days))


# ------------------------------------------------------------------------------------------------ database steps
async def claim_qualification(order: dict) -> Optional[dict]:
    """At payment confirmation of an order flagged `hg_personal_qualifying`: make it the HG's qualifying purchase, atomically.
    Returns {"kind": "first"|"replacement", "benefit": bool} or None (another order already qualified, or the HG is no longer
    approved). Idempotent: a retry for the same order returns the same answer."""
    uid = order.get("user_id")
    if not order.get("hg_personal_qualifying") or not uid or not meets_threshold(qualifying_value_paise(order)):
        return None
    u = await db.users.find_one({"id": uid}, {"_id": 0, "hg_qualification": 1, "activation": 1, "status": 1, "role": 1})
    q = (u or {}).get("hg_qualification") or {}
    if q.get("order_id") == order["id"]:
        return {"kind": q.get("kind", "first"), "benefit": bool(q.get("benefit"))}          # retry of an earlier claim
    now = now_iso()
    rec = {"order_id": order["id"], "order_number": order.get("order_number"), "value_paise": qualifying_value_paise(order),
           "status": "provisional", "qualified_at": now}
    first = await db.users.update_one(
        {"id": uid, "role": "distributor", "status": "green", "hg_qualification": {"$exists": False},
         "activation.order_id": {"$exists": False}},
        {"$set": {"hg_qualification": {**rec, "kind": "first", "benefit": True}, "updated_at": now}})
    if first.modified_count == 1:
        await _history(uid, "qualified", order, {"benefit": True})
        await log_audit(None, "homegenie_qualified", "user", uid, new_value={"order_id": order["id"], "benefit": True})
        return {"kind": "first", "benefit": True}
    repl = await db.users.update_one(
        {"id": uid, "role": "distributor", "status": "green", "hg_qualification.status": "returned"},
        {"$set": {"hg_qualification": {**rec, "kind": "replacement", "benefit": False, "replaces": q}, "updated_at": now},
         "$unset": {f"hg_suspensions.{PURCHASE_SUSPENSION}": ""}})
    if repl.modified_count == 1:
        await _history(uid, "suspension_cleared", order, {"suspension": PURCHASE_SUSPENSION, "reason": "replacement_qualifying_purchase",
                                                          "replaces_order_id": q.get("order_id")})
        await log_audit(None, "homegenie_purchase_suspension_cleared", "user", uid, new_value={"order_id": order["id"]})
        await create_notification(uid, "account", "Sharing earnings restored",
                                  "Your replacement qualifying purchase is confirmed. Withdrawals are open again.",
                                  "शेयरिंग कमाई बहाल", "आपकी बदले में की गई योग्य खरीद की पुष्टि हो गई है। निकासी फिर से खुल गई है।")
        return {"kind": "replacement", "benefit": False}
    return None


async def on_order_refunded(order: dict, window_days: Optional[int]) -> Optional[str]:
    """After a refund event on a paid order: if it is the HG's PROVISIONAL qualifying purchase and its return window has not closed,
    the qualification is marked returned and a purchase-related suspension starts (append-only history). Idempotent."""
    uid = order.get("user_id")
    if not uid:
        return None
    u = await db.users.find_one({"id": uid, "hg_qualification.order_id": order["id"]}, {"_id": 0, "hg_qualification": 1})
    if not u or u["hg_qualification"].get("status") != "provisional":
        return None
    if window_days is not None and window_closed(order, window_days):
        return None                                   # refunded after the return window closed: the qualification stands
    now = now_iso()
    res = await db.users.update_one(
        {"id": uid, "hg_qualification.order_id": order["id"], "hg_qualification.status": "provisional"},
        {"$set": {"hg_qualification.status": "returned", "hg_qualification.returned_at": now,
                  f"hg_suspensions.{PURCHASE_SUSPENSION}": {"since": now, "order_id": order["id"],
                                                             "reason": "qualifying_purchase_refunded"}, "updated_at": now}})
    if res.modified_count != 1:
        return None
    await _history(uid, "suspended", order, {"suspension": PURCHASE_SUSPENSION, "reason": "qualifying_purchase_refunded"})
    await log_audit(None, "homegenie_purchase_suspended", "user", uid, new_value={"order_id": order["id"]})
    await create_notification(uid, "account", "Withdrawals paused",
                              "Your qualifying purchase was refunded within the return window, so the 30% benefit was not credited and "
                              "withdrawals are paused. Your links keep working and sales are still recorded. A new qualifying purchase "
                              "of at least Rs 2,500 (excluding GST) restores withdrawals once it is paid.",
                              "निकासी रोकी गई",
                              "आपकी योग्य खरीद वापसी अवधि में रिफंड हुई, इसलिए 30% लाभ नहीं दिया गया और निकासी रोकी गई है। आपके लिंक काम करते "
                              "रहेंगे और बिक्री दर्ज होती रहेगी। कम से कम ₹2,500 (GST के बिना) की नई योग्य खरीद का भुगतान होने पर निकासी फिर खुल जाएगी।")
    return "suspended"


async def confirm_due_qualifications(limit: int = 500, now: Optional[datetime] = None) -> dict:
    """Release-job step: a PROVISIONAL qualifying purchase becomes CONFIRMED once its order passes the same payout test as its
    commission (eligibility.payout_block: paid, delivered, return window closed, no open return/refund case, nothing due).
    Atomic per user (status must still be provisional for the same order), so a refund racing it either wins (returned) or loses
    (confirmed: a later refund no longer suspends). Idempotent; returns counts."""
    from eligibility import payout_block
    out = {"checked": 0, "confirmed": 0, "held": 0}
    async for u in db.users.find({"hg_qualification.status": "provisional"}, {"_id": 0, "id": 1, "hg_qualification": 1}).limit(int(limit)):
        out["checked"] += 1
        oid = u["hg_qualification"].get("order_id")
        order = await db.orders.find_one({"id": oid}, {"_id": 0})
        if await payout_block(order, now=now) is not None:
            out["held"] += 1
            continue
        ts = now_iso()
        res = await db.users.update_one({"id": u["id"], "hg_qualification.order_id": oid, "hg_qualification.status": "provisional"},
                                        {"$set": {"hg_qualification.status": "confirmed", "hg_qualification.confirmed_at": ts,
                                                  "updated_at": ts}})
        if res.modified_count == 1:
            out["confirmed"] += 1
            await _history(u["id"], "qualification_confirmed", order, {})
            await log_audit(None, "homegenie_qualification_confirmed", "user", u["id"], new_value={"order_id": oid})
    return out


async def _history(uid: str, event: str, order: dict, extra: dict) -> None:
    await db.hg_suspension_history.insert_one({"id": new_id(), "user_id": uid, "event": event, "order_id": order.get("id"),
                                               "order_number": order.get("order_number"), "actor": "system", "at": now_iso(), **extra})


def status_view(u: dict) -> dict:
    """The member's programme position (no money figures)."""
    q = u.get("hg_qualification") or {}
    legacy = (u.get("activation") or {}).get("order_id")
    if not is_approved(u):
        state = "awaiting_approval" if u.get("role") == "distributor" else "not_applicable"
    elif purchase_suspended(u):
        state = "purchase_suspended"
    elif q or legacy:
        state = "qualified"
    else:
        state = "approved_awaiting_qualifying_purchase"
    return {"state": state, "qualifying_min_paise": QUALIFYING_MIN_PAISE, "can_share": is_qualified(u),
            "can_withdraw": is_approved(u) and money_out_block(u) is None,
            "compliance_suspended": compliance_suspended(u),
            "compliance_since": ((u.get("hg_suspensions") or {}).get(COMPLIANCE_SUSPENSION) or {}).get("since"),
            "qualification": {k: q.get(k) for k in ("order_number", "value_paise", "status", "kind", "benefit", "qualified_at", "returned_at", "confirmed_at")} if q
            else ({"kind": "earlier_rule", "order_number": (u.get("activation") or {}).get("order_number")} if legacy else None),
            "suspension": ((u.get("hg_suspensions") or {}).get(PURCHASE_SUSPENSION))}


# ------------------------------------------------------------------------------------------------ compliance suspension (admin)
async def suspend_for_compliance(user_id: str, admin: dict, reason: str, evidence: list, request=None) -> dict:
    """Admin suspends an approved HG for suspected fraud / policy violation. Atomic: a second suspend while one is open is refused
    (409 by the caller). Sharing, the shop and sales continue; money out is blocked (money_out_block)."""
    now = now_iso()
    rec = {"since": now, "reason": reason, "evidence": evidence, "by": admin["id"], "by_role": admin.get("role")}
    res = await db.users.update_one(
        {"id": user_id, "role": "distributor", f"hg_suspensions.{COMPLIANCE_SUSPENSION}": {"$exists": False}},
        {"$set": {f"hg_suspensions.{COMPLIANCE_SUSPENSION}": rec, "updated_at": now}})
    if res.modified_count != 1:
        return {"ok": False}
    await db.hg_suspension_history.insert_one({"id": new_id(), "user_id": user_id, "event": "compliance_suspended",
                                               "type": COMPLIANCE_SUSPENSION, "reason": reason, "evidence": evidence,
                                               "actor": admin["id"], "actor_role": admin.get("role"), "at": now})
    await log_audit(admin, "homegenie_compliance_suspended", "user", user_id, new_value={"reason": reason, "evidence": evidence},
                    request=request)
    await create_notification(user_id, "account", "Account under review",
                              "Your HomeGenie account is under a compliance review. Your links and shop keep working and your earnings "
                              "stay recorded, but withdrawals and reward redemptions are paused until the review is complete.",
                              "खाता समीक्षा में", "आपका होमजिनी खाता अनुपालन समीक्षा में है। आपके लिंक और शॉप चलते रहेंगे और कमाई दर्ज "
                              "रहेगी, पर समीक्षा पूरी होने तक निकासी और रिवॉर्ड रिडेम्पशन रुके रहेंगे।")
    return {"ok": True, "suspension": rec}


async def reactivate_after_compliance(user_id: str, admin: dict, resolution: str, request=None) -> dict:
    """Only an admin lifts a compliance suspension, with a written resolution. The purchase-related suspension (if any) is untouched:
    it is cleared only by a replacement qualifying purchase."""
    u = await db.users.find_one({"id": user_id}, {"_id": 0, "hg_suspensions": 1})
    rec = ((u or {}).get("hg_suspensions") or {}).get(COMPLIANCE_SUSPENSION)
    if not rec:
        return {"ok": False}
    res = await db.users.update_one({"id": user_id, f"hg_suspensions.{COMPLIANCE_SUSPENSION}.since": rec["since"]},
                                    {"$unset": {f"hg_suspensions.{COMPLIANCE_SUSPENSION}": ""}, "$set": {"updated_at": now_iso()}})
    if res.modified_count != 1:
        return {"ok": False}
    now = now_iso()
    await db.hg_suspension_history.insert_one({"id": new_id(), "user_id": user_id, "event": "compliance_reactivated",
                                               "type": COMPLIANCE_SUSPENSION, "resolution": resolution, "suspended_since": rec["since"],
                                               "actor": admin["id"], "actor_role": admin.get("role"), "at": now})
    await log_audit(admin, "homegenie_compliance_reactivated", "user", user_id, old_value={"since": rec["since"]},
                    new_value={"resolution": resolution}, request=request)
    still = purchase_suspended(await db.users.find_one({"id": user_id}, {"_id": 0, "hg_suspensions": 1}))
    await create_notification(user_id, "account", "Review complete",
                              "Your compliance review is complete." + (" Withdrawals stay paused until your replacement qualifying "
                                                                       "purchase is paid." if still else " Withdrawals are available again."),
                              "समीक्षा पूरी", "आपकी अनुपालन समीक्षा पूरी हो गई है।")
    return {"ok": True, "purchase_suspension_remains": still}
