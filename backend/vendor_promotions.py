"""Vendor-proposed promotions (founder work order 2026-12-10, Part 7): a vendor proposes a scheme for its own products or one of
its categories, with its funding terms; HOME GENIES reviews it; an approved scheme becomes a Marketing Studio campaign draft.

    draft -> submitted -> approved | rejected | changes_requested (-> edited -> submitted again)
    draft | submitted | changes_requested -> withdrawn (by the vendor)

RULES
- Only the vendor OWNER proposes (staff accounts are refused by vendor_staff.authorize_staff: this area is not mapped for staff),
  and only for products the vendor itself sells (approved, its own vendor id) or for one of the HOME GENIES pillars it sells in.
- The vendor states its funding share of the discount (percent of the discount the vendor pays). The terms are frozen when the
  proposal is submitted (a hash of the terms is recorded); approval is bound to that exact version. Nobody at HOME GENIES can
  change an approved proposal's financial terms: a change needs a new proposal from the vendor.
- Approval needs a finance-authorised admin (super_admin / accounts_admin), with a reason; rejection and "changes requested"
  need a reason. Everything is audited and kept in the proposal's history.
- An approved proposal can be turned into ONE Marketing Studio campaign DRAFT (banner pointing at the products / category), which
  then follows the normal campaign approval and publishing (maker-checker). The campaign carries the approved funding snapshot.
- THE DISCOUNT IS NOT APPLIED AT CHECKOUT. Discount redemption is disabled until OD-P08-02 (a) funding, (c) vendor settlement and
  (d) GST are decided and verified. The campaign draft therefore shows products without promising a price reduction.
"""
import hashlib
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from core import db, log_audit, new_id, now_iso, require_admin
from vendor_routes import require_approved_vendor

router = APIRouter(prefix="/api", tags=["vendor-promotions"])

DECIDE_ROLES = ("super_admin", "accounts_admin")          # approve (a funding agreement)
REVIEW_ROLES = ("super_admin", "accounts_admin", "admin")  # reject / request changes / create the campaign draft
EDITABLE = ("draft", "changes_requested")
CHECKOUT_NOTE = ("The discount in this proposal is not applied at checkout yet: discount redemption stays off until the owner and "
                 "the tax adviser decide funding, vendor settlement and GST (OD-P08-02). An approved proposal can be shown as a "
                 "featured-products campaign without a price promise.")


class DiscountIn(BaseModel):
    kind: str
    percent: Optional[float] = Field(default=None, gt=0, le=90)
    flat_paise: Optional[int] = Field(default=None, gt=0, le=10_000_000)
    max_discount_paise: Optional[int] = Field(default=None, gt=0, le=10_000_000)

    @field_validator("kind")
    @classmethod
    def _k(cls, v):
        if v not in ("percent", "flat"):
            raise ValueError("kind must be percent or flat")
        return v


class ProposalIn(BaseModel):
    title: str = Field(min_length=3, max_length=80)
    description: str = Field(default="", max_length=600)
    scope: str
    product_ids: List[str] = Field(default=[], max_length=50)
    category: str = ""
    discount: DiscountIn
    vendor_funding_pct: float = Field(ge=0, le=100)        # share of the DISCOUNT the vendor pays
    funding_note: str = Field(default="", max_length=400)
    starts_at: str
    ends_at: str
    version: Optional[int] = None

    @field_validator("scope")
    @classmethod
    def _s(cls, v):
        if v not in ("products", "category"):
            raise ValueError("scope must be products or category")
        return v

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _d(cls, v):
        from marketing_studio import _iso
        out = _iso(v)
        if not out:
            raise ValueError("Start and end dates are required.")
        return out


def _terms(p: dict) -> dict:
    return {k: p.get(k) for k in ("scope", "product_ids", "category", "discount", "vendor_funding_pct", "funding_note", "starts_at", "ends_at")}


def _hash(terms: dict) -> str:
    return hashlib.sha256(json.dumps(terms, sort_keys=True, default=str).encode()).hexdigest()


async def _check(body: ProposalIn, vendor: dict) -> None:
    if body.ends_at <= body.starts_at:
        raise HTTPException(status_code=400, detail="The end must be after the start.")
    d = body.discount
    if d.kind == "percent" and not d.percent:
        raise HTTPException(status_code=400, detail="Give the discount percentage.")
    if d.kind == "flat" and not d.flat_paise:
        raise HTTPException(status_code=400, detail="Give the discount amount.")
    if body.scope == "products":
        ids = list(dict.fromkeys(x.strip() for x in body.product_ids if x and x.strip()))
        if not ids:
            raise HTTPException(status_code=400, detail="Choose at least one of your products.")
        mine = await db.products.count_documents({"id": {"$in": ids}, "vendor_id": vendor["id"], "approval_status": "approved"})
        if mine != len(ids):
            raise HTTPException(status_code=400, detail="A promotion can include only your own approved products.")
    else:
        from catalogue import PILLARS
        if body.category not in PILLARS:
            raise HTTPException(status_code=400, detail="Choose one of the HOME GENIES categories.")
        if body.category not in (vendor.get("categories") or []):
            raise HTTPException(status_code=400, detail="You can propose a category promotion only for a category you sell in.")


def _hist(action: str, by: str, **extra) -> dict:
    return {"action": action, "by": by, "at": now_iso(), **{k: v for k, v in extra.items() if v}}


# ------------------------------------------------------------------------------------------------------------- vendor
@router.get("/vendor/promotions")
async def my_proposals(user: dict = Depends(require_approved_vendor)):
    v = user["_vendor"]
    rows = await db.vendor_promotion_proposals.find({"vendor_id": v["id"]}, {"_id": 0}).sort([("created_at", -1)]).to_list(200)
    return {"items": rows, "checkout_note": CHECKOUT_NOTE}


@router.post("/vendor/promotions")
async def propose(body: ProposalIn, request: Request, user: dict = Depends(require_approved_vendor)):
    v = user["_vendor"]
    await _check(body, v)
    now = now_iso()
    doc = {"id": new_id(), "vendor_id": v["id"], "vendor_name": v.get("business_name"), "title": body.title.strip(),
           "description": body.description.strip(), **_terms(body.model_dump()), "status": "draft", "version": 1,
           "created_by": user["id"], "created_at": now, "updated_at": now, "history": [_hist("created", user["id"])]}
    doc["product_ids"] = list(dict.fromkeys(x.strip() for x in body.product_ids if x and x.strip())) if body.scope == "products" else []
    await db.vendor_promotion_proposals.insert_one(dict(doc))
    await log_audit(user, "vendor_promotion_created", "vendor_promotion", doc["id"], new_value={"title": doc["title"]}, request=request)
    doc.pop("_id", None)
    return doc


async def _mine(pid: str, v: dict) -> dict:
    p = await db.vendor_promotion_proposals.find_one({"id": pid, "vendor_id": v["id"]}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return p


@router.put("/vendor/promotions/{pid}")
async def edit(pid: str, body: ProposalIn, request: Request, user: dict = Depends(require_approved_vendor)):
    v = user["_vendor"]
    p = await _mine(pid, v)
    if p["status"] not in EDITABLE:
        raise HTTPException(status_code=409, detail="Only a draft or a proposal sent back for changes can be edited.")
    if body.version != p["version"]:
        raise HTTPException(status_code=409, detail="This proposal was changed elsewhere. Reload and try again.")
    await _check(body, v)
    sets = {"title": body.title.strip(), "description": body.description.strip(), **_terms(body.model_dump()), "updated_at": now_iso()}
    sets["product_ids"] = list(dict.fromkeys(x.strip() for x in body.product_ids if x and x.strip())) if body.scope == "products" else []
    res = await db.vendor_promotion_proposals.update_one({"id": pid, "version": p["version"], "status": {"$in": list(EDITABLE)}},
                                                         {"$set": sets, "$inc": {"version": 1}, "$push": {"history": _hist("edited", user["id"])}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="This proposal was changed elsewhere. Reload and try again.")
    await log_audit(user, "vendor_promotion_edited", "vendor_promotion", pid, request=request)
    return await _mine(pid, v)


class StepIn(BaseModel):
    version: int
    reason: str = Field(default="", max_length=400)


@router.post("/vendor/promotions/{pid}/submit")
async def submit(pid: str, body: StepIn, request: Request, user: dict = Depends(require_approved_vendor)):
    """Send for review. The terms are frozen: the review is bound to this exact version and its terms hash."""
    v = user["_vendor"]
    p = await _mine(pid, v)
    if p["status"] not in EDITABLE or body.version != p["version"]:
        raise HTTPException(status_code=409, detail="Only the latest draft can be sent for review.")
    h = _hash(_terms(p))
    res = await db.vendor_promotion_proposals.update_one(
        {"id": pid, "version": p["version"], "status": {"$in": list(EDITABLE)}},
        {"$set": {"status": "submitted", "submitted_at": now_iso(), "submitted_version": p["version"], "terms_hash": h,
                  "updated_at": now_iso()}, "$push": {"history": _hist("submitted", user["id"], version=p["version"])}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="Only the latest draft can be sent for review.")
    await log_audit(user, "vendor_promotion_submitted", "vendor_promotion", pid, new_value={"terms_hash": h}, request=request)
    return await _mine(pid, v)


@router.post("/vendor/promotions/{pid}/withdraw")
async def withdraw(pid: str, body: StepIn, request: Request, user: dict = Depends(require_approved_vendor)):
    v = user["_vendor"]
    await _mine(pid, v)                                   # 404 unless the proposal is this vendor's
    res = await db.vendor_promotion_proposals.update_one(
        {"id": pid, "status": {"$in": ["draft", "submitted", "changes_requested"]}},
        {"$set": {"status": "withdrawn", "updated_at": now_iso()}, "$push": {"history": _hist("withdrawn", user["id"], reason=body.reason)}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="An approved or closed proposal cannot be withdrawn here; contact HOME GENIES.")
    await log_audit(user, "vendor_promotion_withdrawn", "vendor_promotion", pid, request=request)
    return await _mine(pid, v)


# -------------------------------------------------------------------------------------------------------------- admin
@router.get("/admin/vendor-promotions")
async def admin_list(status: Optional[str] = None, admin: dict = Depends(require_admin)):
    q = {"status": status} if status else {"status": {"$ne": "draft"}}          # vendors' unsent drafts stay private
    rows = await db.vendor_promotion_proposals.find(q, {"_id": 0}).sort([("updated_at", -1)]).to_list(300)
    return {"items": rows, "checkout_note": CHECKOUT_NOTE}


class DecisionIn(BaseModel):
    action: str
    version: int
    reason: str = Field(default="", max_length=400)


@router.post("/admin/vendor-promotions/{pid}/decision")
async def decide(pid: str, body: DecisionIn, request: Request, admin: dict = Depends(require_admin)):
    """approve (finance roles) | reject | request_changes. Bound to the submitted version and its terms hash."""
    p = await db.vendor_promotion_proposals.find_one({"id": pid}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    roles = DECIDE_ROLES if body.action == "approve" else REVIEW_ROLES
    if admin.get("role") not in roles:
        raise HTTPException(status_code=403, detail="Your role cannot make this decision.")
    if body.action not in ("approve", "reject", "request_changes"):
        raise HTTPException(status_code=400, detail="Unknown action.")
    reason = (body.reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(status_code=400, detail="Give a reason (at least 10 characters).")
    if p["status"] != "submitted" or body.version != p["version"] or p.get("terms_hash") != _hash(_terms(p)):
        raise HTTPException(status_code=409, detail="Only the submitted version, unchanged, can be decided. Reload and try again.")
    target = {"approve": "approved", "reject": "rejected", "request_changes": "changes_requested"}[body.action]
    sets = {"status": target, "updated_at": now_iso(), "decided_by": admin["id"], "decided_at": now_iso(), "decision_reason": reason}
    if target == "approved":
        sets["approved_terms"] = _terms(p)
        sets["approved_terms_hash"] = p["terms_hash"]
    res = await db.vendor_promotion_proposals.update_one({"id": pid, "version": p["version"], "status": "submitted"},
                                                         {"$set": sets, "$push": {"history": _hist(target, admin["id"], reason=reason)}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="This proposal was decided by someone else. Reload and try again.")
    await log_audit(admin, f"vendor_promotion_{target}", "vendor_promotion", pid,
                    new_value={"reason": reason, "terms_hash": p["terms_hash"]}, request=request)
    from core import create_notification
    owner = await db.vendors.find_one({"id": p["vendor_id"]}, {"_id": 0, "user_id": 1})
    if owner:
        await create_notification(owner["user_id"], "promotion", f"Promotion proposal {target.replace('_', ' ')}",
                                  f"Your proposal \"{p['title']}\" was {target.replace('_', ' ')}: {reason}",
                                  meta={"vendor_promotion_id": pid})
    return await db.vendor_promotion_proposals.find_one({"id": pid}, {"_id": 0})


@router.post("/admin/vendor-promotions/{pid}/campaign")
async def to_campaign(pid: str, request: Request, admin: dict = Depends(require_admin)):
    """Turn an APPROVED proposal into one Marketing Studio campaign draft (featured products, no price promise). Idempotent."""
    if admin.get("role") not in REVIEW_ROLES:
        raise HTTPException(status_code=403, detail="Your role cannot create campaigns.")
    p = await db.vendor_promotion_proposals.find_one({"id": pid}, {"_id": 0})
    if not p or p["status"] != "approved":
        raise HTTPException(status_code=409, detail="Only an approved proposal can become a campaign.")
    if p.get("campaign_id"):
        return {"campaign_id": p["campaign_id"], "already": True}
    t = p["approved_terms"]
    link = "/app/products?category=" + t["category"] if t["scope"] == "category" else "/app/products"
    now = now_iso()
    cid = new_id()
    c = {"id": cid, "name": p["title"][:80], "summary": (p.get("description") or "")[:300], "starts_at": t["starts_at"], "ends_at": t["ends_at"],
         "audience": "all", "categories": [t["category"]] if t["scope"] == "category" else [], "product_ids": t["product_ids"],
         "min_order_paise": 0, "banner": {"title": p["title"][:60], "subtitle": f"From {p.get('vendor_name') or 'our partner'}",
                                          "image_desktop": "/brand/hero.jpg", "image_mobile": None, "alt": p["title"][:120], "link": link},
         "message": None, "coupon": None,
         "terms": {"refund_rule": "Refunds follow the normal return policy.", "cancellation_rule": "Cancelling an order follows the normal rules."},
         "vendor_promotion": {"proposal_id": pid, "vendor_id": p["vendor_id"], "vendor_name": p.get("vendor_name"),
                              "approved_terms": t, "approved_terms_hash": p["approved_terms_hash"], "discount_applied_at_checkout": False},
         "status": "draft", "version": 1, "created_by": admin["id"], "updated_by": admin["id"], "submitted_by": None, "approved_by": None,
         "approved_version": None, "created_at": now, "updated_at": now,
         "history": [{"at": now, "by": admin["id"], "action": "created_from_vendor_proposal", "version": 1}]}
    res = await db.vendor_promotion_proposals.update_one({"id": pid, "status": "approved", "campaign_id": {"$exists": False}},
                                                         {"$set": {"campaign_id": cid, "updated_at": now},
                                                          "$push": {"history": _hist("campaign_created", admin["id"], campaign_id=cid)}})
    if res.modified_count != 1:
        cur = await db.vendor_promotion_proposals.find_one({"id": pid}, {"_id": 0, "campaign_id": 1}) or {}
        return {"campaign_id": cur.get("campaign_id"), "already": True}
    await db.marketing_campaigns.insert_one(dict(c))
    await log_audit(admin, "marketing_campaign_created", "marketing_campaign", cid, new_value={"from_vendor_proposal": pid}, request=request)
    return {"campaign_id": cid, "already": False}
