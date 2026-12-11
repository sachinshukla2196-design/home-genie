"""Admin oversight of HomeGenie earnings (owner work order 2026-12-11, final business model). READ-ONLY: nothing here credits,
releases, reverses, cancels or deletes money.

  GET /api/admin/homegenie/commissions      the 30 % direct-purchase benefit and 10 % product-link commission records (separate
                                            types and ledgers), with their real state and the product-wise lines; earlier-rule
                                            records only when asked for (`group=legacy`), always labelled as history
  GET /api/admin/homegenie/winners          referral winners: which HomeGenie won which customer, by which paid order
  GET /api/admin/homegenie/legacy-inventory the legacy-commission reconciliation (finance roles): what the retired inviter / team /
                                            v1 rules left behind, what was paid, what is still pending - for the owner's
                                            retention and liability decisions (OD-LEG-01, OD-LEG-02). Also runnable offline:
                                            `python scripts/legacy_commission_inventory.py` (read-only).

STATE of a commission record (from the ledger, never invented):
  pending   credited as pending points, not yet released (order not delivered, return window open, or a case open)
  on_hold   held by an admin or by the legacy-team freeze
  finalized released to the member's available points (the order passed delivery + the return window)
  reversed  fully reversed after a refund / cancellation (partly reversed records show reversed_paise > 0)
A commission is not "paid" by itself: released points become part of the member's balance, and money leaves only through an
approved withdrawal (wallet level, `withdrawn_paise`).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from core import db, require_admin

router = APIRouter(prefix="/api", tags=["homegenie-admin"])

READ_ROLES = ("super_admin", "admin", "accounts_admin")
FINANCE_ROLES = ("super_admin", "accounts_admin")
CURRENT = ("HG_PURCHASE_BENEFIT", "HG_LINK_COMMISSION")
LEGACY = ("COMMISSION_DIRECT", "COMMISSION_REFERRAL", "COMMISSION_TEAM")
LABEL = {"HG_PURCHASE_BENEFIT": "30% direct-purchase benefit", "HG_LINK_COMMISSION": "10% product-link commission",
         "COMMISSION_DIRECT": "Earlier rule: direct sale (v1)", "COMMISSION_REFERRAL": "Earlier rule: inviter referral (v1, retired)",
         "COMMISSION_TEAM": "Earlier rule: team (retired)"}


def _need(admin: dict, roles: tuple):
    if admin.get("role") not in roles:
        raise HTTPException(status_code=403, detail="You do not have access to HomeGenie earnings records.")


def state_of(c: dict) -> str:
    if c.get("status") == "REVERSED":
        return "reversed"
    if c.get("released_at"):
        return "finalized"
    if c.get("status") == "HELD" or c.get("type") == "COMMISSION_TEAM":
        return "on_hold"
    return "pending"


STATE_QUERY = {"reversed": {"status": "REVERSED"},
               "finalized": {"released_at": {"$nin": [None, ""]}, "status": {"$ne": "REVERSED"}},
               "on_hold": {"released_at": None, "status": {"$ne": "REVERSED"}, "$or": [{"status": "HELD"}, {"type": "COMMISSION_TEAM"}]},
               "pending": {"released_at": None, "status": {"$nin": ["REVERSED", "HELD"]}, "type": {"$ne": "COMMISSION_TEAM"}}}


@router.get("/admin/homegenie/commissions")
async def commissions(group: str = "current", type: Optional[str] = None, state: Optional[str] = None, hg: Optional[str] = None,
                      order: Optional[str] = None, page: int = 1, page_size: int = 25, admin: dict = Depends(require_admin)):
    _need(admin, READ_ROLES)
    from pagination import page_meta
    types = CURRENT if group != "legacy" else LEGACY
    if type:
        if type not in types:
            raise HTTPException(status_code=400, detail=f"type must be one of: {', '.join(types)}.")
        types = (type,)
    q = {"type": {"$in": list(types)}}
    if state:
        if state not in STATE_QUERY:
            raise HTTPException(status_code=400, detail="state must be pending, on_hold, finalized or reversed.")
        q = {"$and": [q, STATE_QUERY[state]]}
    if hg:
        q = {"$and": [q, {"distributor_id": hg.strip().upper()[:20]}]}
    if order:
        q = {"$and": [q, {"order_number": order.strip().upper()[:30]}]}
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    total = await db.commissions.count_documents(q)
    rows = await db.commissions.find(q, {"_id": 0, "distribution": 0}).sort([("created_at", -1), ("id", 1)]) \
        .skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    names = {u["id"]: u for u in await db.users.find({"id": {"$in": list({r.get("user_id") for r in rows})}},
                                                       {"_id": 0, "id": 1, "full_name": 1, "distributor_id": 1, "status": 1}).to_list(200)}
    out = []
    for r in rows:
        u = names.get(r.get("user_id")) or {}
        out.append({"id": r.get("id"), "type": r.get("type"), "label": LABEL.get(r.get("type"), r.get("type")), "state": state_of(r),
                    "legacy": r.get("type") in LEGACY, "homegenie": {"name": u.get("full_name"), "id": u.get("distributor_id"),
                                                                     "active_now": u.get("status") == "green"},
                    "order_id": r.get("order_id"), "order_number": r.get("order_number"), "percent": r.get("percent"),
                    "base_paise": r.get("base_paise"), "amount_paise": r.get("amount_paise"), "reversed_paise": r.get("reversed_paise") or 0,
                    "created_at": r.get("created_at"), "released_at": r.get("released_at"), "lines": r.get("lines") or []})
    totals = {}
    for t in types:
        agg = await db.commissions.aggregate([{"$match": {"type": t}}, {"$group": {"_id": None, "n": {"$sum": 1},
                                                                                     "amount": {"$sum": "$amount_paise"},
                                                                                     "reversed": {"$sum": {"$ifNull": ["$reversed_paise", 0]}}}}]).to_list(1)
        totals[t] = {"label": LABEL[t], "records": agg[0]["n"] if agg else 0, "amount_paise": agg[0]["amount"] if agg else 0,
                     "reversed_paise": agg[0]["reversed"] if agg else 0}
    return {"items": out, **page_meta(total, page, page_size), "group": "legacy" if group == "legacy" else "current", "totals": totals,
            "note": ("Earlier-rule records are history: no new ones are created, team records are never released, and none is a "
                     "current entitlement." if group == "legacy" else
                     "30% benefit and 10% product-link commission are separate records. A record is finalized when released to "
                     "the member's points; money leaves only through an approved withdrawal.")}


@router.get("/admin/homegenie/winners")
async def winners(hg: Optional[str] = None, page: int = 1, page_size: int = 25, admin: dict = Depends(require_admin)):
    _need(admin, READ_ROLES)
    from pagination import page_meta
    q = {}
    if hg:
        u = await db.users.find_one({"distributor_id": hg.strip().upper()[:20]}, {"_id": 0, "id": 1})
        q["hg_user_id"] = (u or {}).get("id") or "-"
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    total = await db.referral_winners.count_documents(q)
    rows = await db.referral_winners.find(q).sort([("won_at", -1)]).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    ids = {r.get("hg_user_id") for r in rows} | {r.get("_id") for r in rows}
    users = {u["id"]: u for u in await db.users.find({"id": {"$in": list(ids)}}, {"_id": 0, "id": 1, "full_name": 1, "distributor_id": 1,
                                                                                   "status": 1}).to_list(400)}
    out = []
    for r in rows:
        hgu, cu = users.get(r.get("hg_user_id")) or {}, users.get(r.get("_id")) or {}
        out.append({"customer": {"name": cu.get("full_name"), "id": cu.get("distributor_id")},
                    "homegenie": {"name": hgu.get("full_name"), "id": hgu.get("distributor_id"), "active_now": hgu.get("status") == "green"},
                    "won_at": r.get("won_at"), "order_number": r.get("order_number"), "link_code": r.get("link_code")})
    return {"items": out, **page_meta(total, page, page_size),
            "rule": "The first paid purchase through a valid link decides the winner; later purchases follow the winner; a refund "
                    "does not release it; an inactive winner earns nothing and the customer is never passed to someone else."}


async def legacy_inventory() -> dict:
    """Read-only reconciliation of everything the retired rules left behind, next to the current records. Integer paise."""
    def grp(t):
        return [{"$match": {"type": t}},
                {"$group": {"_id": {"released": {"$cond": [{"$ifNull": ["$released_at", False]}, True, False]}, "status": "$status"},
                            "n": {"$sum": 1}, "amount": {"$sum": "$amount_paise"}, "reversed": {"$sum": {"$ifNull": ["$reversed_paise", 0]}}}}]
    kinds = {"legacy_team": "COMMISSION_TEAM", "legacy_inviter": "COMMISSION_REFERRAL", "legacy_direct_v1": "COMMISSION_DIRECT",
             "current_30pct_benefit": "HG_PURCHASE_BENEFIT", "current_10pct_link": "HG_LINK_COMMISSION"}
    out = {}
    for k, t in kinds.items():
        rows = await db.commissions.aggregate(grp(t)).to_list(50)
        b = {"records": 0, "amount_paise": 0, "reversed_paise": 0, "released_net_paise": 0, "pending_net_paise": 0, "held_net_paise": 0,
             "fully_reversed_records": 0}
        for r in rows:
            net = r["amount"] - r["reversed"]
            b["records"] += r["n"]
            b["amount_paise"] += r["amount"]
            b["reversed_paise"] += r["reversed"]
            if r["_id"]["status"] == "REVERSED":
                b["fully_reversed_records"] += r["n"]
            elif r["_id"]["released"]:
                b["released_net_paise"] += net
            elif r["_id"]["status"] == "HELD" or t == "COMMISSION_TEAM":
                b["held_net_paise"] += net
            else:
                b["pending_net_paise"] += net
        b["type"] = t
        out[k] = b
    paid = await db.withdrawal_requests.aggregate([{"$match": {"status": "paid"}},
                                                   {"$group": {"_id": None, "n": {"$sum": 1}, "p": {"$sum": "$amount_paise"}}}]).to_list(1)
    wallets = await db.wallets.aggregate([{"$group": {"_id": None, "available": {"$sum": {"$ifNull": ["$available_balance_paise", 0]}},
                                                      "pending": {"$sum": {"$ifNull": ["$pending_balance_paise", 0]}}}}]).to_list(1)
    return {
        "commissions": out,
        "actual_payments": {"paid_withdrawals": paid[0]["n"] if paid else 0, "paid_withdrawals_paise": paid[0]["p"] if paid else 0,
                            "note": "Money leaves only through paid withdrawals; they are not split by the commission that funded them."},
        "wallets_now": {"available_paise": (wallets[0]["available"] if wallets else 0), "pending_paise": (wallets[0]["pending"] if wallets else 0)},
        "invitation_structure": {"referral_relationships": await db.referral_relationships.count_documents({}),
                                 "accounts_with_inviter_link": await db.users.count_documents({"sponsor_user_id": {"$nin": [None, ""]}}),
                                 "admin_referral_codes": await db.referral_codes.count_documents({}),
                                 "note": "No new links are recorded since 2026-12-11. Existing links drive nothing for v2 orders."},
        "still_payable_from_retired_rules_paise": {
            "legacy_inviter_pending": out["legacy_inviter"]["pending_net_paise"],
            "legacy_direct_v1_pending": out["legacy_direct_v1"]["pending_net_paise"],
            "legacy_team_held": out["legacy_team"]["held_net_paise"],
            "note": "Pending v1 records release on their normal schedule (OD-ATTR-04 interim); team records stay held (OD-ALIGN-03). "
                    "Nothing is deleted or cancelled without an owner decision (OD-LEG-01, OD-LEG-02)."},
        "deletion": "No record has been deleted. Permanent deletion needs a backed-up, separately approved migration (OD-LEG-02).",
    }


@router.get("/admin/homegenie/legacy-inventory")
async def legacy_inventory_route(admin: dict = Depends(require_admin)):
    _need(admin, FINANCE_ROLES)
    return await legacy_inventory()
