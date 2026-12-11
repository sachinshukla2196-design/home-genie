"""HOME GENIES commission engine and HomeGenie Points lifecycle.

MODEL v2 - founder work order 2026-12-10 ("Commission Correction"), for every order placed from that change on
(`orders.commission_model == "v2"`):
  * Base            : product price BEFORE GST (order.subtotal; `commission_base_paise` when goods were never supplied) - the
                      base approved on 21 Jun 2026, unchanged.
  * Direct-purchase benefit 30% (HG_PURCHASE_BENEFIT): to the BUYER, when the buyer is an ACTIVE HomeGenie (distributor, green)
                      both when the order is placed (`hg_benefit_at_order`) and when the payment is confirmed. Never to anyone
                      else. The purchase that activates a member does not earn it (the member is not active yet).
  * Referral commission 10% (HG_LINK_COMMISSION): to the HomeGenie whose product link won the customer (homegenie_sharing:
                      the first PAID purchase through a valid link decides the winner, who keeps the customer for later
                      purchases). Never to the person who invited anyone. Never on a self-referral.
  * Inviters, sponsors, teams, downlines: 0 %. Nobody above anyone is looked up.
  * Both can apply to one order (an active HomeGenie buying through another HomeGenie's link): each rule is independent.
  * Credited as PENDING, released to AVAILABLE after delivery + the return window, reversed on refunds - the same mechanics,
    ledger, wallet and release job as before. 1 HomeGenie Point = Rs 1 (unchanged; points are withdrawable under the
    withdrawal rules).

MODEL v1 (history) - orders placed BEFORE that change keep the rule they were placed under: 30% to the HomeGenie whose link
produced the sale (COMMISSION_DIRECT), 10% to that HomeGenie's inviter (COMMISSION_REFERRAL), nothing on own purchases. Team 5%
(COMMISSION_TEAM) was retired on 2026-12-10: no new team commission is decided for ANY order; earlier team records are history,
still reversed on refunds, never released by the cron or by "release now" (OD-ALIGN-03).

Eligibility to be paid (both models): only an active HomeGenie (role distributor, status green). Recruitment never earns.
"""
import logging
from core import (db, now_iso, new_id, get_settings, add_wallet_transaction, wallet_apply,
                 create_notification, log_audit)
from datetime import datetime, timezone
from typing import Optional
from money import to_paise, paise_to_float, mul_pct, paise_of
from cod_rules import collection_is_proven
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger("homegenies")

DIRECT_PCT_KEY = "commission_direct_pct"
REFERRAL_PCT_KEY = "commission_referral_pct"
TEAM_PCT_KEY = "commission_team_pct"
RETURN_WINDOW_KEY = "return_window_days"

TXN_DIRECT = "COMMISSION_DIRECT"          # v1 history: 30 % to the link HomeGenie
TXN_REFERRAL = "COMMISSION_REFERRAL"      # v1 history: 10 % to that HomeGenie's inviter
TXN_PURCHASE_BENEFIT = "HG_PURCHASE_BENEFIT"    # v2: 30 % direct-purchase benefit to the buying (active) HomeGenie
TXN_LINK = "HG_LINK_COMMISSION"                 # v2: 10 % referral commission to the winning link HomeGenie
COMMISSION_MODEL_V2 = "v2"
ALL_COMMISSION_TYPES = ("COMMISSION_DIRECT", "COMMISSION_REFERRAL", "COMMISSION_TEAM", "HG_PURCHASE_BENEFIT", "HG_LINK_COMMISSION")
LINK_SALE_TYPES = ("HG_LINK_COMMISSION", "COMMISSION_DIRECT")    # what a HomeGenie earned on sales through their links (v2, v1)
TXN_TEAM = "COMMISSION_TEAM"          # legacy only: no new record of this type is created (team commission retired)
TEAM_COMMISSION_RETIRED_ON = "2026-12-10"
TEAM_RETIRED_DETAIL = ("Team commission was retired on 2026-12-10. Earlier team commission records are kept for the audit trail "
                       "and are not released while the owner decides what happens to them.")

# Hold period policy: the default (7 days) applies only when the stored value is ABSENT (None). An explicit 0 means
# zero days. Negative, fractional, boolean or non-numeric values are invalid: such a commission is never released
# automatically and is reported, instead of being guessed at.
RELEASE_DEFAULT_DAYS = 7


def release_days(value):
    """Hold period in whole days, or None when the stored value is invalid."""
    if value is None:
        return RELEASE_DEFAULT_DAYS
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value) if value >= 0 else None


def remaining_paise(c: dict) -> int:
    """The part of a commission still owed: credited amount minus everything reversed by refunds (exact paise)."""
    return paise_of(c, "amount_paise", "amount") - paise_of(c, "reversed_paise", "reversed_amount")


def snapshot_filter(c: dict) -> dict:
    """A filter that matches the commission exactly as it was read. A concurrent release or refund changes one of
    these fields, so a stale writer's update matches nothing and it must re-read the record."""
    f = {"status": c.get("status"), "released_at": c.get("released_at")}
    for key in ("reversed_paise", "reversed_amount"):
        f[key] = c[key] if key in c else {"$exists": False}
    return f


ELIGIBILITY_RULE = "distributor_green_v1"     # recorded on every plan frozen under this rule (Phase 3B.4)


def is_commission_eligible(u: dict) -> bool:
    """OWNER-APPROVED (Phase 3B.4): only an active HomeGenie earns NEW commission: role distributor AND status green.
    Vendors, vendor staff and every admin role earn nothing new, even when green, linked as sponsor or holding a share code."""
    return bool(u) and u.get("role") == "distributor" and u.get("status") == "green"


async def _green(user_id: str):
    """The pre-3B.4 chain test: any green account. Used only to find who occupies a position, never to pay."""
    if not user_id:
        return None
    u = await db.users.find_one({"id": user_id}, {"_id": 0})
    return u if u and u.get("status") == "green" else None


async def _approved(user_id: str):
    if not user_id:
        return None
    u = await db.users.find_one({"id": user_id}, {"_id": 0})
    return u if is_commission_eligible(u) else None


async def funding_snapshot(order: dict, commission_paise: int) -> dict:
    """What the platform actually earns on this order's merchandise, next to the commission it would pay. Detection only:
    nothing here changes, clips or delays a commission (whether to do that is an owner decision).

    platform revenue = company-owned lines (full line value; cost of goods is NOT modelled, so this is an upper bound)
                     + for each vendor, the platform commission of the approved agreement in force on the order date
                       (no approved agreement = zero, as ledger.post_commission charges nothing then).
    GST and the COD fee are excluded, as from the commission base."""
    from commercial_terms import effective_agreement, commission_for
    from ledger import vendor_lines_paise
    merch_p = paise_of(order, "subtotal_paise", "subtotal")
    on = (order.get("paid_at") or order.get("created_at") or "")[:10]
    vendor_lines_p = fee_p = 0
    missing = []
    for vid in sorted({li.get("vendor_id") for li in order.get("items", []) if li.get("vendor_id")}):
        line_p = vendor_lines_paise(order, vid)
        vendor_lines_p += line_p
        agreement = await effective_agreement(vid, on) if on else None
        if agreement:
            fee_p += commission_for(agreement, line_p)
        else:
            missing.append(vid)
    company_p = max(merch_p - vendor_lines_p, 0)
    platform_p = company_p + fee_p
    return {"merchandise_paise": merch_p, "company_lines_paise": company_p, "vendor_lines_paise": vendor_lines_p,
            "vendor_platform_fee_paise": fee_p, "platform_revenue_paise": platform_p, "commission_paise": commission_paise,
            "residual_paise": platform_p - commission_paise, "sufficient": commission_paise <= platform_p,
            "vendors_without_agreement": missing, "cost_of_goods": "not_modelled", "agreement_date": on}


async def purchase_benefit_owner(order: dict) -> Optional[dict]:
    """v2: the buyer, if they earn the 30 % direct-purchase benefit on this order - an ACTIVE HomeGenie when the order was placed
    (`hg_benefit_at_order`, decided by the server at order time) AND still one now. Otherwise None."""
    if order.get("commission_model") != COMMISSION_MODEL_V2 or order.get("hg_benefit_at_order") is not True:
        return None
    return await _approved(order.get("user_id"))


def _item(person: dict, pct: float, txn_type: str, label: str, seller: Optional[dict], base_p: int) -> Optional[dict]:
    amount_p = mul_pct(base_p, pct)          # exact, rounded half-up to the paisa
    if amount_p <= 0:
        return None
    return {"type": txn_type, "label": label, "user_id": person["id"], "distributor_id": person.get("distributor_id"),
            "percent": pct, "amount_paise": amount_p, "seller_user_id": (seller or {}).get("id"),
            "seller_distributor_id": (seller or {}).get("distributor_id")}


def product_lines(order: dict, amount_p: int, base_p: int) -> list:
    """Product-wise view of ONE commission amount (owner work order 2026-12-11: the 10 % is shown per product). The amount itself
    is decided on the order's pre-GST base exactly as before; it is split over the order's lines in proportion to each line's
    pre-GST value with the largest-remainder method, so the lines always add up to the amount to the paisa. Informational: no money
    moves per line. `base_adjusted` marks orders whose base excludes goods a vendor never supplied (COD rule C-8)."""
    lines = [(li, int(li.get("taxable_paise") or 0)) for li in order.get("items") or []]
    total = sum(v for _, v in lines)
    if total <= 0 or amount_p <= 0:
        return []
    shares = [amount_p * v // total for _, v in lines]
    rest = amount_p - sum(shares)
    order_idx = sorted(range(len(lines)), key=lambda i: (-(amount_p * lines[i][1] % total), i))
    for i in order_idx[:rest]:
        shares[i] += 1
    return [{"product_id": li.get("product_id"), "name": li.get("name"), "variant_sku": li.get("variant_sku") or None,
             "quantity": li.get("quantity"), "line_base_paise": v, "amount_paise": shares[i], "base_adjusted": total != base_p}
            for i, (li, v) in enumerate(lines)]


async def _v2_items(order: dict, seller_id: Optional[str], settings: dict, base_p: int):
    """MODEL v2: the buyer's own 30 % benefit and the winning link HomeGenie's 10 %. Nobody else is looked up."""
    items, note = [], None
    buyer_id = order.get("user_id")
    buyer = await purchase_benefit_owner(order)
    if buyer:
        it = _item(buyer, float(settings.get(DIRECT_PCT_KEY, 30.0)), TXN_PURCHASE_BENEFIT, "Direct-purchase benefit", None, base_p)
        if it:
            items.append(it)
    if seller_id and seller_id != buyer_id:
        seller = await _approved(seller_id)
        if seller:
            it = _item(seller, float(settings.get(REFERRAL_PCT_KEY, 10.0)), TXN_LINK, "Referral commission (product link)", seller, base_p)
            if it:
                items.append(it)
        else:
            note = "seller_not_approved"
    return items, note


async def _v1_items(order: dict, seller_id: str, settings: dict, base_p: int):
    """MODEL v1 (orders placed before 2026-12-10's change keep it): 30 % to the link HomeGenie, 10 % to that HomeGenie's inviter.
    Team commission (one more level up) was retired on 2026-12-10: nobody is looked up for it and TEAM_PCT_KEY is never read."""
    items, note = [], None
    seller = await _approved(seller_id)
    if not seller:
        return items, "seller_not_approved"
    # The referrer is found exactly as before Phase 3B.4 (through green accounts); eligibility to be PAID is then checked separately.
    referrer_link = await _green(seller.get("sponsor_user_id"))
    referrer = referrer_link if is_commission_eligible(referrer_link) else None
    buyer_id = order.get("user_id")
    for person, pct, txn_type, label in ((seller, float(settings.get(DIRECT_PCT_KEY, 30.0)), TXN_DIRECT, "Direct sales commission"),
                                         (referrer, float(settings.get(REFERRAL_PCT_KEY, 10.0)), TXN_REFERRAL, "Referral commission")):
        if not person or pct <= 0:
            continue
        if buyer_id and person["id"] == buyer_id:
            continue          # v1: nobody earns on their own purchase; the skipped amount stays unpaid and is not redirected
        it = _item(person, pct, txn_type, label, seller, base_p)
        if it:
            items.append(it)
    return items, note


async def _freeze_plan(order: dict, seller_id: Optional[str]):
    """Decide the recipients and exact amounts ONCE, with the rules of the order's model, and store them as the distribution plan.
    The plan is created with a single insert keyed by the order id, so only one attempt can create it. Retries use the
    stored plan, so a referral or approval changing later cannot alter what was decided. Returns an error code or None."""
    settings = await get_settings()
    window = release_days(settings.get(RETURN_WINDOW_KEY))
    if window is None:
        # an invalid return window is never guessed at: nothing is decided, so the order can be processed again later
        logger.error("return_window_days is invalid; commissions for order %s not credited", order.get("id"))
        return "invalid_return_window"
    base_p = paise_of(order, "subtotal_paise", "subtotal")
    if isinstance(order.get("commission_base_paise"), int) and 0 <= order["commission_base_paise"] < base_p:
        base_p = order["commission_base_paise"]      # audit C-8: goods a vendor never supplied on a COD order earn nothing
    sym = settings.get("currency_symbol", "Rs ")
    v2 = order.get("commission_model") == COMMISSION_MODEL_V2
    items, note = await (_v2_items if v2 else _v1_items)(order, seller_id, settings, base_p)
    if v2:
        for it in items:
            it["lines"] = product_lines(order, it["amount_paise"], base_p)
    funding = await funding_snapshot(order, sum(i["amount_paise"] for i in items))
    if not funding["sufficient"]:
        logger.warning("order %s: commission %s paise exceeds platform revenue %s paise (flagged, not changed)",
                       order.get("id"), funding["commission_paise"], funding["platform_revenue_paise"])
    doc = {"_id": order["id"], "order_id": order["id"], "order_number": order["order_number"], "items": items, "funding": funding,
           "eligibility_rule": ELIGIBILITY_RULE, "model": COMMISSION_MODEL_V2 if v2 else "v1",
           "base_paise": base_p, "base": paise_to_float(base_p), "currency_symbol": sym, "window": window,
           "created_at": now_iso(), "completed_at": None}
    try:
        await db.commission_plans.insert_one(doc)
    except DuplicateKeyError:
        return None                                    # another attempt froze the plan first; its plan is used
    if note:
        await db.orders.update_one({"id": order["id"]}, {"$set": {"commission_note": note}})
    return None


async def _apply_item(plan: dict, item: dict) -> bool:
    """One recipient's movement, in recoverable steps: commission record, ledger row, wallet move, applied marker.
    Returns True when this call moved the wallet."""
    key = f"dist:{plan['order_id']}:{item['type']}"
    existing = await db.commissions.find_one({"_id": key}, {"_id": 0, "distribution": 1})
    if existing and (existing.get("distribution") or {}).get("applied"):
        return False
    amount_p = int(item["amount_paise"])
    amount = paise_to_float(amount_p)
    pct = item["percent"]
    try:
        await _insert_commission({
            "_id": key, "id": key, "order_id": plan["order_id"], "order_number": plan["order_number"],
            "user_id": item["user_id"], "distributor_id": item.get("distributor_id"),
            "seller_user_id": item["seller_user_id"], "seller_distributor_id": item.get("seller_distributor_id"),
            "type": item["type"], "percent": pct, "base_amount": plan["base"], "base_paise": plan["base_paise"],
            "amount": amount, "amount_paise": amount_p, "status": "PENDING", "release_after_days": plan["window"],
            "created_at": plan["created_at"], "released_at": None, "lines": item.get("lines") or [],
            "distribution": {"op_key": key, "applied": False}})
    except DuplicateKeyError:
        pass                                           # the record exists from an earlier attempt
    from financial_ops import ensure_ledger, move_wallet_once
    sym = plan["currency_symbol"]
    await ensure_ledger({
        "id": new_id(), "user_id": item["user_id"], "type": item["type"], "direction": "credit",
        "amount": amount, "amount_paise": amount_p, "status": "PENDING", "reference": plan["order_id"], "op_key": key,
        "description": f"{item['label']} ({pct:g}% of {sym}{plan['base']:g}) - order {plan['order_number']}",
        "created_at": now_iso()})
    moved = await move_wallet_once(item["user_id"], {"pending_balance": amount_p}, key)
    await _mark_distribution_applied(key)
    if moved:
        await create_notification(
            item["user_id"], "commission", f"{item['label']} earned",
            f"{amount:g} points are pending on order {plan['order_number']}. "
            f"They become available {plan['window']} days after delivery of the return window.",
            f"{item['label']} अर्जित",
            f"ऑर्डर {plan['order_number']} पर {amount:g} पॉइंट्स लंबित हैं। "
            f"वापसी अवधि के {plan['window']} दिन बाद ये उपलब्ध हो जाएंगे।")
    return moved


async def _insert_commission(doc: dict) -> None:
    await db.commissions.insert_one(doc)


async def _mark_distribution_applied(key: str) -> None:
    await db.commissions.update_one({"_id": key, "distribution.op_key": key}, {"$set": {"distribution.applied": True}})


async def resume_distribution(order_id: str) -> dict:
    """Finish a frozen plan: every recipient not yet applied is applied, in the same order. Safe to call repeatedly and
    concurrently. The order flag is set only when every recipient is complete."""
    plan = await db.commission_plans.find_one({"_id": order_id}, {"_id": 0})
    if not plan:
        return {"credited": 0, "reason": "no_plan"}
    # pre-P03-F audit F1: `cod_excess_paise` is part of the COD proof since Programme 03-E (excess recorded as owed back)
    order = await db.orders.find_one({"id": order_id}, {"_id": 0, "payment_method": 1, "payment_status": 1, "cod_collection": 1,
                                                        "cod_excess_paise": 1})
    if (order or {}).get("payment_method") == "cod" and not collection_is_proven(order):
        # resume is reached from the release cron and the refund path too; neither may finish a distribution that the
        # COD proof rule would refuse. The incomplete plan stays visible to wallet_reconcile for operator review.
        return {"credited": 0, "reason": "cod_collection_not_proven"}
    newly = 0
    for item in plan["items"]:
        if await _apply_item(plan, item):
            newly += 1
    keys = [f"dist:{order_id}:{item['type']}" for item in plan["items"]]
    applied = await db.commissions.count_documents({"_id": {"$in": keys}, "distribution.applied": True}) if keys else 0
    complete = applied == len(plan["items"])
    if complete:
        if plan.get("completed_at") is None:
            await db.commission_plans.update_one({"_id": order_id, "completed_at": None}, {"$set": {"completed_at": now_iso()}})
        await db.orders.update_one({"id": order_id, "commissions_paid": {"$ne": True}},
                                   {"$set": {"commissions_paid": True, "commissions_paid_at": now_iso()}})
    result = {"credited": newly, "base": plan["base"], "complete": complete}
    if newly == 0 and complete:
        result["reason"] = "already_processed"
    return result


async def distribute_sale_commissions(order: dict, buyer: dict, request=None) -> dict:
    """Credit PENDING commissions for one paid order. Crash-safe and idempotent (see financial_ops and the plan above).

    v2 orders: before anything is decided, the customer's referral winner is settled (homegenie_sharing.settle_referral_winner:
    the first paid purchase through a valid link locks the winner; later orders follow it), then the plan pays the buyer's
    direct-purchase benefit and the winner's referral commission. v1 orders keep the rule they were placed under.

    The order flag is set only after every recipient is complete. An order flagged before this change (no plan) is never
    re-paid: it is reported by distribution_audit() instead."""
    v2 = order.get("commission_model") == COMMISSION_MODEL_V2
    seller_id = order.get("seller_user_id")
    if not v2 and (not seller_id or seller_id == buyer.get("id")):
        return {"credited": 0, "reason": "no_attributed_seller"}
    if order.get("payment_method") == "cod" and not collection_is_proven(order):
        # defence in depth: a manual exception, an unresolved hold, a short collection or a missing record never earns commission
        return {"credited": 0, "reason": "cod_collection_not_proven"}
    if await db.commission_plans.find_one({"_id": order["id"]}, {"_id": 1}) is None:
        current = await db.orders.find_one({"id": order["id"]}, {"_id": 0, "commissions_paid": 1})
        if (current or {}).get("commissions_paid"):
            return {"credited": 0, "reason": "already_processed"}      # historical flag without a plan: never re-paid
        if v2:
            from homegenie_sharing import settle_referral_winner
            seller_id = await settle_referral_winner(order, order.get("user_id") or buyer.get("id"))
            if not seller_id and await purchase_benefit_owner(order) is None:
                return {"credited": 0, "reason": "no_attributed_seller"}
        error = await _freeze_plan(order, seller_id)
        if error:
            return {"credited": 0, "reason": error}
    result = await resume_distribution(order["id"])
    if result.get("complete"):
        await log_audit(None, "commissions_credited", "order", order["id"],
                        new_value={"recipients": result["credited"]}, request=request)
    return result


RELEASE_BLOCK_TEXT = {
    "not_delivered": "The order has not been delivered yet, so this commission cannot be released.",
    "return_window_open": "The return window after delivery has not ended, so this commission cannot be released yet.",
    "open_return_or_refund": "A return or refund case is open on this order.",
    "cancelled": "The order is cancelled.", "refund_due": "The order has a refund to settle first.",
    "duplicate_payment_refund_due": "A duplicate payment on this order must be refunded first.",
}


async def release_due_points(now: datetime = None, dry_run: bool = False, max_seconds: float = None, batch: int = 500) -> dict:
    """Release commissions whose hold period has passed, for the UNREVERSED remainder only.

    Crash-safe (see financial_ops): first the releases recorded by an earlier, interrupted run are finished; then each
    eligible commission gets a release INTENT in one conditional update that matches the record exactly as read, and the
    intent is finished. A commission is held while its order has an unresolved return or refund case. A fully reversed
    commission is REVERSED and is never released. Repeated and concurrent runs cannot pay the same commission twice.

    Programme 01 (B-005): each of the three phases used to read at most 5,000 records and silently ignore the rest. Each is
    now a resumable keyset sweep over the WHOLE collection (sweeps.run_sweep: stable id order, checkpoint, per-record error
    isolation). `dry_run` decides without writing (it reports what would be released); `max_seconds` bounds one run and the
    next run continues from the checkpoint. The release rule itself is unchanged.
    """
    from financial_ops import finish_release
    from sweeps import run_sweep
    now = now or datetime.now(timezone.utc)
    n = {"finished": 0, "released": 0, "skipped": 0, "invalid": 0, "held": 0, "would_release": 0}
    sweeps = {}

    async def resume(plan, dry):
        if dry:
            return "eligible"
        await resume_distribution(plan["_id"])          # an interrupted distribution is completed before anything is released
        return "updated"
    sweeps["plans"] = await run_sweep("commission_plans_resume", "commission_plans", {"completed_at": None}, resume, key="_id",
                                      batch=batch, dry_run=dry_run, projection={"_id": 1})

    async def finish(c, dry):
        if dry:
            return "eligible"
        if await finish_release(c):
            n["finished"] += 1
            return "updated"
        return "skipped"
    sweeps["interrupted"] = await run_sweep("commission_release_finish", "commissions", {"release.applied": False}, finish,
                                            batch=batch, dry_run=dry_run, projection={"_id": 0})

    from eligibility import payout_block, return_window_days
    window = await return_window_days()

    async def release(c, dry):
        days = release_days(c.get("release_after_days"))
        if days is None:
            n["invalid"] += 1
            logger.error("commission %s has an invalid release_after_days; not released", c.get("id"))
            return "blocked"
        order = await db.orders.find_one({"id": c["order_id"]}, {"_id": 0})
        if order and order.get("payment_method") == "cod" and not collection_is_proven(order):
            n["skipped"] += 1        # same rule as distribution and manual release: unproven, short or legacy COD never releases
            return "skipped"
        # Decision 2: payable only after delivery + the return window (the longer of the policy window and this commission's
        # frozen hold), with no open return/refund case and no payment problem. Delivery, not payment, starts the clock.
        block = await payout_block(order, now, hold_days=days, window=window)
        if block == "open_return_or_refund":
            n["held"] += 1           # the remainder waits until the return or refund case is resolved
            return "blocked"
        if block:
            n["skipped"] += 1
            return "skipped"
        amount_p = remaining_paise(c)
        if amount_p <= 0:
            n["skipped"] += 1
            return "skipped"
        if dry:
            n["would_release"] += 1
            return "eligible"
        op = f"release:{c['id']}"
        intent = await db.commissions.update_one(
            {"id": c["id"], **snapshot_filter(c)},
            {"$set": {"status": "RELEASED", "released_at": now_iso(), "released_paise": amount_p,
                      "released_amount": paise_to_float(amount_p),
                      "release": {"op_key": op, "amount_paise": amount_p, "applied": False}}})
        if intent.modified_count != 1:
            return "skipped"         # a refund or another run changed this record first; it is re-read on the next run
        if await finish_release(await db.commissions.find_one({"id": c["id"]}, {"_id": 0})):
            n["released"] += 1
            return "updated"
        return "skipped"
    # Team commission is retired: a legacy COMMISSION_TEAM record is never released here (it stays PENDING / PARTIALLY_REVERSED,
    # refunds still reverse it) until the owner decides what happens to it (OD-ALIGN-03).
    sweeps["release"] = await run_sweep("commission_release", "commissions",
                                        {"status": {"$in": ["PENDING", "PARTIALLY_REVERSED"]}, "released_at": None,
                                         "manual_hold": {"$ne": True}, "distribution.applied": {"$ne": False},
                                         "type": {"$ne": TXN_TEAM}},
                                        release, batch=batch, dry_run=dry_run, max_seconds=max_seconds, projection={"_id": 0})
    legacy_team_held = await db.commissions.count_documents({"type": TXN_TEAM, "released_at": None,
                                                             "status": {"$in": ["PENDING", "PARTIALLY_REVERSED", "HELD"]}})
    logger.info("points release: %s released, %s finished, %s skipped, %s held, %s invalid, %s legacy team commission held",
                n["released"], n["finished"], n["skipped"], n["held"], n["invalid"], legacy_team_held)
    return {"released": n["released"], "legacy_team_held": legacy_team_held, "finished_interrupted": n["finished"], "skipped": n["skipped"], "held": n["held"],
            "invalid": n["invalid"], "would_release": n["would_release"], "dry_run": dry_run,
            "failed": sum(x["failed"] for x in sweeps.values()), "complete": all(x["complete"] for x in sweeps.values()),
            "sweeps": sweeps}


async def release_commission_now(commission_id: str, now: datetime = None) -> dict:
    """Administrative "release now": the same release as the points cron, applied to ONE commission, with the same conditions.

    It is not an override. It never releases inside the return window, for an order that is not paid, for COD whose full
    collection is unproven, while a return or refund case is open, for a distribution that is incomplete, or beyond what is
    still owed after clawbacks. The money moves only through the recorded release intent (finish_release): ledger row,
    one-time wallet move, applied marker. Repeats and races cannot move it twice. Returns {"ok": True, ...} or
    {"ok": False, "code": <http status>, "detail": <reason>}."""
    from financial_ops import finish_release
    now = now or datetime.now(timezone.utc)
    c = await db.commissions.find_one({"id": commission_id}, {"_id": 0})
    if not c:
        return {"ok": False, "code": 404, "detail": "Commission not found."}
    if (c.get("release") or {}).get("applied") is False:
        await finish_release(c)                              # finish an interrupted release; nothing new is decided
        c = await db.commissions.find_one({"id": commission_id}, {"_id": 0})
    if c.get("released_at") or c.get("status") == "RELEASED":
        return {"ok": True, "already": True, "status": c.get("status")}
    if c.get("type") == TXN_TEAM:
        return {"ok": False, "code": 409, "detail": TEAM_RETIRED_DETAIL}
    if c.get("status") not in ("PENDING", "PARTIALLY_REVERSED", "HELD"):
        return {"ok": False, "code": 409, "detail": f"A {c.get('status')} commission cannot be released."}
    if (c.get("distribution") or {}).get("applied") is False:
        return {"ok": False, "code": 409, "detail": "This commission's distribution is not complete."}
    days = release_days(c.get("release_after_days"))
    if days is None:
        return {"ok": False, "code": 409, "detail": "This commission has an invalid release period."}
    order = await db.orders.find_one({"id": c["order_id"]}, {"_id": 0})
    if order and order.get("payment_method") == "cod" and not collection_is_proven(order):
        return {"ok": False, "code": 409, "detail": "COD collection for this order is not proven."}
    from eligibility import payout_block
    block = await payout_block(order, now, hold_days=days)        # decision 2: delivery + return window, nothing unresolved
    if block:
        return {"ok": False, "code": 409, "detail": RELEASE_BLOCK_TEXT.get(block, f"This commission cannot be released yet ({block}).")}
    amount_p = remaining_paise(c)
    if amount_p <= 0:
        return {"ok": False, "code": 409, "detail": "Nothing remains to release on this commission."}
    intent = await db.commissions.update_one(
        {"id": c["id"], **snapshot_filter(c)},
        {"$set": {"status": "RELEASED", "released_at": now_iso(), "released_paise": amount_p, "released_amount": paise_to_float(amount_p),
                  "manual_hold": False, "release": {"op_key": f"release:{c['id']}", "amount_paise": amount_p, "applied": False}}})
    if intent.modified_count != 1:
        return {"ok": True, "already": True, "status": "RELEASED"}      # the cron or another admin changed it first
    await finish_release(await db.commissions.find_one({"id": c["id"]}, {"_id": 0}))
    return {"ok": True, "released_paise": amount_p, "status": "RELEASED"}
