"""Vendor portal (roadmap phase 5): onboarding, own products & stock, order fulfilment.

Every route is scoped server-side to the caller's own vendor record — a vendor can never read or
change another vendor's products, orders or customers by changing IDs (those return 404).
Admin-side approval of vendors and vendor products lives at the bottom (/api/admin/vendors...).
"""
from datetime import datetime, timezone
from typing import Dict, List, Optional

from pymongo.errors import DuplicateKeyError
from fastapi import APIRouter, HTTPException, Request, Depends
from pydantic import BaseModel, Field, field_validator, model_validator

import re
from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta
from money import paise_of
from pagination import clamp_page, page_meta, text_filter, date_range
from stock import release_stock, run_intents, intent
from validators import safe_image_refs
from vendor_history import missing_required_documents
from vendor_lifecycle import (move, ADMIN_ACTIONS, REASON_REQUIRED, SELLING, CONTACT_ONLY, SUPER_ADMIN_ACTIONS,
                              ONBOARDING, admin_actor)
from vendor_staff import authorize_staff, VENDOR_STAFF_ROLE
import catalogue as cat
from core import (db, now_iso, new_id, get_current_user, require_admin, require_vendor_admin, create_notification, log_audit,
                  create_token, clean_user, next_sequence, P_PUBLIC)

router = APIRouter(prefix="/api", tags=["vendor"])

PILLARS = ["Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"]

# Allowed fulfilment transitions (server-enforced state machine).
FLOW = {
    "new": {"accepted", "rejected"},
    "accepted": {"packed", "cancelled"},
    "packed": {"dispatched", "cancelled"},
    "dispatched": {"delivered", "delivery_failed"},
    "delivery_failed": {"dispatched", "returned_to_origin"},
    "delivered": set(), "rejected": set(), "cancelled": set(), "returned_to_origin": set(),
}
# Stock returns automatically only when the goods never left (reject / pre-dispatch cancel). Goods that come BACK
# (returned_to_origin) are restocked only after the vendor records receipt + inspection (see return-inspection).
RESTOCK_ON = {"rejected", "cancelled"}
# Programme 01 (B-001): every way a vendor group ends WITHOUT supplying the goods has the same money effect on a paid order:
# the refund obligation is recorded atomically with the transition (`refund_due`), the vendor's sale and platform commission
# for that group are reversed, and ONE refund case for that group's lines is opened. Returned-to-origin goods are restocked
# separately, only after the vendor's receipt inspection. No money is paid out here: the case follows the two-person refund flow.
NOT_SUPPLIED_MONEY = {"rejected", "cancelled", "returned_to_origin"}
LOW_STOCK = 5
STATUS_TEXT = {
    "accepted": "accepted by the seller", "packed": "packed", "dispatched": "dispatched",
    "delivered": "delivered", "delivery_failed": "could not be delivered", "rejected": "declined by the seller",
    "cancelled": "cancelled by the seller", "returned_to_origin": "returned to the seller",
}


def _mask(v: str, keep: int = 4) -> str:
    v = str(v or "")
    return ("*" * max(len(v) - keep, 0)) + v[-keep:] if v else ""


# Internal onboarding data (full bank number, reviewer ids, activation bookkeeping) never leaves through vendor/admin listings;
# admins read the registration through the onboarding endpoint, which masks the account number.
_INTERNAL = ("_id", "reviewed_by", "onboarding", "created_by", "submitted_for_approval_by", "approved_by", "owner_activation_claimed_at")


def _public_vendor(v: dict) -> dict:
    v = {k: val for k, val in v.items() if k not in _INTERNAL}
    v["bank_account"] = _mask(v.get("bank_account"))
    v["pan"] = _mask(v.get("pan"))
    return v


async def require_vendor_user(request: Request, user: dict = Depends(get_current_user)) -> dict:
    """Every vendor route passes here. The owner account passes; a staff account passes only through its membership rules."""
    if user.get("role") not in ("vendor", VENDOR_STAFF_ROLE):
        raise HTTPException(status_code=403, detail="Vendor access only.")
    if user.get("blocked"):
        raise HTTPException(status_code=403, detail="Your account has been blocked.")
    if user.get("role") == VENDOR_STAFF_ROLE:
        return await authorize_staff(user, request.method, request.url.path)
    return user


async def _vendor_of(user: dict) -> Optional[dict]:
    return await db.vendors.find_one({"user_id": user["id"]}, {"_id": 0})


async def require_vendor_obligations(user: dict = Depends(require_vendor_user)) -> dict:
    """ORD-03 / Batch 9: a SUSPENDED vendor keeps access to what it already owes customers — orders that were paid before the
    suspension and returns still open — so paid orders do not stall. Suspension already takes every product off sale, so no
    new order can arrive; product, catalogue and new-sale routes keep using require_approved_vendor."""
    v = user.get("_vendor") or await _vendor_of(user)
    if not v or v.get("status") not in (*SELLING, "suspended"):
        raise HTTPException(status_code=403, detail="Your vendor account is not approved yet.")
    return {**user, "_vendor": v}


async def require_approved_vendor(user: dict = Depends(require_vendor_user)) -> dict:
    v = user.get("_vendor") or await _vendor_of(user)
    if not v or v.get("status") not in SELLING:
        raise HTTPException(status_code=403, detail="Your vendor account is not approved yet.")
    return {**user, "_vendor": v}


# ------------------------------------------------------------------ public vendor sign-up
# RETIRED (owner decision, Vendor Pillar): there is no instant vendor account. The public route is "Apply to sell"
# (vendor_applications.py), which creates an application only: no user, no vendor, no session.
# ------------------------------------------------------------------ onboarding / profile
class VendorProfileIn(BaseModel):
    business_name: str = Field(min_length=2, max_length=120)
    contact_person: str = Field(min_length=2, max_length=80)
    phone: str = Field(min_length=10, max_length=15)
    support_email: str = ""
    address: str = Field(min_length=5, max_length=300)
    city: str = Field(default="", max_length=80)     # V6 review L4: server-side cap (the UI caps at 80 too)
    state: str = ""
    pincode: str = ""
    return_address: str = ""
    gstin: str = ""
    pan: str = ""
    bank_account_name: str = ""
    bank_account: str = ""
    ifsc: str = ""
    categories: List[str] = []
    agree_terms: bool = False
    submit: bool = False   # False = save draft, True = submit for review


@router.get("/vendor/me")
async def vendor_me(user: dict = Depends(require_vendor_user)):
    v = user.get("_vendor") or await _vendor_of(user)
    member = user.get("_member")
    from vendor_staff import effective_permissions          # Phase 5: the menu shows what the server will actually allow
    access = {"role": "owner", "permissions": None} if not member else {"role": member["role"],
                                                                     "permissions": sorted(effective_permissions(member.get("permissions", [])))}
    return {"vendor": _public_vendor(v) if v else None, "pillars": PILLARS, "access": access}


CONTACT_FIELDS = ("contact_person", "phone", "support_email", "address", "city", "state", "pincode", "return_address")
APPROVAL_FIELDS = {"business_name": "Ask HOME GENIES support to change the registered business name (with proof).",
                   "gstin": "Ask HOME GENIES support to change the GSTIN (with the new registration certificate).",
                   "pan": "Ask HOME GENIES support to change the PAN (with the PAN card).",
                   "categories": "Ask HOME GENIES support to add or remove a category.",
                   "bank_account_name": "Request a bank change from this page; finance reviews it before settlements use it.",
                   "bank_account": "Request a bank change from this page; finance reviews it before settlements use it.",
                   "ifsc": "Request a bank change from this page; finance reviews it before settlements use it."}


def _validate_contact(d: dict) -> None:
    """Server-side checks for the contact fields (Batch 14, VEN-05). Empty optional values are allowed."""
    import re as _re
    from vendor_onboarding import normalise_indian_state
    phone = re.sub(r"[\s-]", "", d.get("phone") or "")
    if not _re.fullmatch(r"(\+91)?[6-9]\d{9}", phone):
        raise HTTPException(status_code=400, detail="Enter a valid 10-digit mobile number for the business.")
    if d.get("pincode") and not _re.fullmatch(r"[1-9]\d{5}", d["pincode"].strip()):
        raise HTTPException(status_code=400, detail="Enter a valid 6-digit PIN code.")
    if d.get("state"):
        # Programme 01 (B-008): accept the canonical names (any letter case) and the two-letter codes older records hold;
        # anything else is rejected. The accepted form is written back (canonical name spelling, or the upper-case code).
        st = normalise_indian_state(d["state"])
        if not st:
            raise HTTPException(status_code=400, detail="Choose the state from the list.")
        d["state"] = st
    if d.get("support_email") and not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", d["support_email"].strip()):
        raise HTTPException(status_code=400, detail="Enter a valid support e-mail address, or leave it blank.")
    for k in ("contact_person", "address", "city", "return_address"):
        if any(ch in (d.get(k) or "") for ch in "<>"):
            raise HTTPException(status_code=400, detail="Address and name fields cannot contain < or >.")
    _clean_city(d)


def _clean_city(d: dict) -> None:
    """V6-02: the city is chosen from the state's list or typed ("Other"), so it stays free text: whitespace is collapsed (so a
    listed city and the same name typed by hand store identically), and the existing text-safety rule applies. Not matched
    against any list, so legacy free-text cities keep loading and saving."""
    if isinstance(d.get("city"), str):
        d["city"] = " ".join(d["city"].split())
        if any(ch in d["city"] for ch in "<>"):
            raise HTTPException(status_code=400, detail="Address and name fields cannot contain < or >.")


@router.get("/vendor/me/profile-overview")
async def vendor_profile_overview(user: dict = Depends(require_vendor_user)):
    """Batch 14 (VEN-05): one honest view of the business profile - what the vendor may edit now, what needs HOME GENIES approval
    and how to ask for it, documents and outstanding requirements, bank details (masked) and any change request. Owner only
    (staff have no rule for this path)."""
    import governance_routes as G
    v = await _vendor_of(user)
    if not v:
        return {"vendor": None, "mode": "new", "editable": list(VendorProfileIn.model_fields), "approval_required": {}}
    st = v.get("status")
    if st in CONTACT_ONLY:
        mode, editable = "contact_only", list(CONTACT_FIELDS)
    elif st in ONBOARDING or (v.get("onboarding_path") and st == "rejected"):
        mode, editable = "onboarding", []
    elif st in ("submitted", "under_review"):
        mode, editable = "in_review", []
    else:
        mode, editable = "full", list(VendorProfileIn.model_fields)
    docs = await db.vendor_documents.find({"vendor_id": v["id"], "deleted": {"$ne": True}}, {"_id": 0, "url": 0}).sort("created_at", -1).to_list(50)
    pol = await G.get_vendor_policy()
    have = {d["type"] for d in docs if d.get("status") != "rejected"}
    bank = await db.vendor_change_requests.find_one({"vendor_id": v["id"], "kind": "bank"}, {"_id": 0}, sort=[("created_at", -1)])
    hist = await db.vendor_status_history.find({"vendor_id": v["id"]}, {"_id": 0, "internal_note": 0, "actor": 0}).sort("at", -1).to_list(10)
    pv = _public_vendor(v)
    return {"vendor": pv, "status": st, "mode": mode, "editable": editable,
            "approval_required": {k: msg for k, msg in APPROVAL_FIELDS.items() if mode in ("contact_only", "in_review", "onboarding")},
            "review_note": v.get("rejection_reason") or None,
            "documents": [{k: d.get(k) for k in ("id", "type", "status", "note", "review_note", "expires_at", "created_at")} for d in docs],
            "requirements": {"required": pol["required_documents"], "missing": [r for r in pol["required_documents"] if r not in have]},
            "bank": {"account_name": pv.get("bank_account_name"), "account": pv.get("bank_account"), "ifsc": pv.get("ifsc"),
                     "latest_change": G._bank_view(bank) if bank else None},
            "verification": {"mobile": bool(user.get("mobile_verified")), "email": bool(user.get("email_verified"))},
            "history": hist}


@router.put("/vendor/me")
async def vendor_save(body: VendorProfileIn, request: Request, user: dict = Depends(require_vendor_user)):
    """Save or submit the business profile. The status is never read from the request: it only changes through vendor_lifecycle.move."""
    v = await _vendor_of(user)
    if v and (v.get("status") in ONBOARDING or (v.get("onboarding_path") and v.get("status") == "rejected")):
        raise HTTPException(status_code=409, detail="HOME GENIES is completing your registration with you. You will be able to edit your "
                                                    "profile here once it is approved.")
    if v and v.get("status") in ("submitted", "under_review"):
        raise HTTPException(status_code=409, detail="Your application is with the HOME GENIES team. You can edit it again if changes are requested.")
    if v and v.get("status") in CONTACT_ONLY:
        # Approved/active/suspended vendors may update contact details only; legal/bank changes go through admin.
        allowed = {k: getattr(body, k) for k in ("contact_person", "phone", "support_email", "address", "city",
                                                  "state", "pincode", "return_address")}
        if v.get("state") and not (allowed.get("state") or "").strip():
            raise HTTPException(status_code=400, detail="Choose the state from the list.")   # B-008: cannot blank a stored state
        _validate_contact(allowed)          # Batch 14 (VEN-05)
        await db.vendors.update_one({"user_id": user["id"]}, {"$set": {**allowed, "updated_at": now_iso()}})
        await log_audit(user, "vendor_profile_updated", "vendor", v["id"], new_value=allowed, request=request)
        return {"vendor": _public_vendor(await _vendor_of(user))}

    bad = [c for c in body.categories if c not in PILLARS]
    if bad:
        raise HTTPException(status_code=400, detail="Choose categories from the four HOME GENIES pillars only.")
    data = body.model_dump(exclude={"submit", "agree_terms"})
    if data.get("state", "").strip():                  # Programme 01 (B-008): drafts may leave it blank, but never free text
        from vendor_onboarding import normalise_indian_state
        st = normalise_indian_state(data["state"])
        if not st:
            raise HTTPException(status_code=400, detail="Choose the state from the list.")
        data["state"] = st
    _clean_city(data)                                  # V6-02
    # The client only ever sees masked bank/PAN values; a blank field means "keep what is stored".
    for k in ("bank_account", "pan"):
        if not data[k].strip() and v and v.get(k):
            data[k] = v[k]
    if body.submit:
        if not body.agree_terms:
            raise HTTPException(status_code=400, detail="Please accept the vendor terms to submit.")
        if not body.categories:
            raise HTTPException(status_code=400, detail="Select at least one product category.")
        if not (data["bank_account"] and body.ifsc and body.bank_account_name):
            raise HTTPException(status_code=400, detail="Bank details are required for settlements.")
        if v:
            missing = await missing_required_documents(v["id"])
            if missing:
                raise HTTPException(status_code=400, detail="Please upload the required document(s) first: " + ", ".join(missing) + ".")
    now = now_iso()
    doc = {**data, "updated_at": now}                  # profile fields only
    stamps = {}                                        # written only by the submit step
    if body.submit:
        import governance_routes as _g
        stamps = {"submitted_at": now, "terms_accepted_at": now, "terms_version": _g.TERMS_VERSION, "rejection_reason": ""}

    if v is None:
        # A new vendor record gets a system code from the vendor sequence, never from the user's own ID.
        v = {"id": new_id(), "user_id": user["id"], "vendor_code": await next_sequence("vendor", "VD", 6),
             "status": "draft", "categories": [], "created_at": now, **doc}
        await db.vendors.insert_one(dict(v))
        if body.submit:
            await move(v, "submitted", "vendor", user["id"], "Submitted for review", extra=stamps)
    elif v["status"] == "invited":                     # the first profile save turns an invitation into a draft
        await move(v, "draft", "vendor", user["id"], "Profile started", extra=doc)
        v = {**v, "status": "draft"}
        if body.submit:
            await move(v, "submitted", "vendor", user["id"], "Submitted for review", extra=stamps)
    elif body.submit:
        reason = "Resubmitted after changes" if v["status"] in ("rejected", "changes_requested") else "Submitted for review"
        await move(v, "submitted", "vendor", user["id"], reason, extra={**doc, **stamps})
    else:
        await db.vendors.update_one({"user_id": user["id"]}, {"$set": doc})
    await log_audit(user, "vendor_submitted" if body.submit else "vendor_draft_saved", "vendor", v["id"], request=request)
    return {"vendor": _public_vendor(await _vendor_of(user))}


# ------------------------------------------------------------------ products (own only)
class VendorProductIn(BaseModel):
    sku: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=140)
    name_hi: str = ""
    description: str = ""
    description_hi: str = ""
    short_description: str = Field(default="", max_length=200)
    images: List[str] = []
    mrp: float = Field(gt=0)
    selling_price: float = Field(gt=0)
    gst_percent: float = Field(default=5.0, ge=0, le=28)
    hsn_code: str = Field(default="", max_length=10)
    stock: int = Field(default=0, ge=0)
    low_stock_threshold: int = Field(default=5, ge=0, le=100000)
    category: str
    subcategory: str = Field(default="", max_length=60)
    brand: str = Field(default="", max_length=60)
    keywords: List[str] = Field(default=[], max_length=10)
    options: List[dict] = []
    attributes: dict = {}                 # validated per pillar (see catalogue.ATTRIBUTE_SPECS)
    package: dict = {}                    # weight / dimensions / handling / fragile
    variants: List[dict] = []             # each with its own SKU, optional price, own stock
    compliance_documents: List[dict] = []
    declarations: List[str] = Field(default=[], max_length=10)
    returnable: bool = True
    return_policy: str = ""
    # Batch 12 (Phase 4, product information): short selling points, the maker's model / product code, and a description of
    # each image (alternative text) keyed by the image reference.
    highlights: List[str] = Field(default=[], max_length=6)
    model_number: str = Field(default="", max_length=60)
    image_alt: Dict[str, str] = {}

    @field_validator("images")
    @classmethod
    def _safe_images(cls, v: List[str]) -> List[str]:
        return safe_image_refs(v, 8)

    @field_validator("highlights")
    @classmethod
    def _highlights(cls, v: List[str]) -> List[str]:
        out = [str(x).strip()[:120] for x in v if str(x).strip()]
        if any(ch in x for x in out for ch in "<>"):
            raise ValueError("Highlights cannot contain < or >.")
        return out

    @model_validator(mode="after")
    def _alt_text(self):
        self.image_alt = {u: str(t).strip()[:125] for u, t in (self.image_alt or {}).items() if u in self.images and str(t).strip()}
        return self


# Material changes send an approved product back to admin review and hide it until approved.
REVIEW_FIELDS = ("name", "name_hi", "description", "description_hi", "short_description", "images", "mrp", "selling_price",
                 "gst_percent", "hsn_code", "category", "subcategory", "brand", "options", "attributes", "compliance_documents",
                 "declarations", "returnable", "return_policy", "highlights", "model_number", "image_alt")
PRICE_FIELDS = ("mrp", "selling_price", "gst_percent", "hsn_code")


def _variant_identity(variants: list) -> list:
    """The reviewable part of variants (everything except live stock)."""
    return sorted(({k: v for k, v in x.items() if k != "stock"} for x in variants or []), key=lambda x: x["sku"])


def _clean_product_payload(body: VendorProductIn, existing_variants: Optional[list] = None, vendor_id: Optional[str] = None) -> dict:
    """Server-side validation of the catalogue fields. Raises HTTPException(400/422) with a readable message."""
    if body.category not in PILLARS:
        raise HTTPException(status_code=400, detail="Category must be one of the four HOME GENIES pillars.")
    if body.selling_price > body.mrp:
        raise HTTPException(status_code=400, detail="Selling price cannot be higher than MRP.")
    data = body.model_dump()
    try:
        data["attributes"] = cat.validate_attributes(body.category, body.attributes)
        data["package"] = cat.validate_package(body.package)
        data["variants"] = cat.validate_variants(body.variants, body.sku.strip(), existing_variants)
        data["compliance_documents"] = cat.validate_documents(body.compliance_documents)
        if vendor_id:
            import governance_routes as _g
            _g.validate_image_ownership(body.images, vendor_id)
        data["keywords"] = [k.strip()[:30] for k in body.keywords if k.strip()]
        data["declarations"] = [d.strip()[:200] for d in body.declarations if d.strip()]
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    for pk in ("price", "mrp"):
        pass
    if data["variants"]:
        data["stock"] = sum(v["stock"] for v in data["variants"])      # product stock is the sum of its variants
    return data


SORTS = {"updated": "updated_at", "created": "created_at", "name": "name", "price": "selling_price", "stock": "stock"}


@router.get("/vendor/products")
async def vendor_products(q: Optional[str] = None, approval: Optional[str] = None, stock: Optional[str] = None,
                          category: Optional[str] = None, archived: Optional[bool] = None, sort: Optional[str] = None,
                          order: Optional[str] = None, page: Optional[int] = None, page_size: Optional[int] = None,
                          user: dict = Depends(require_approved_vendor)):
    """Own products. No query parameters = the original plain list (up to 500, archived hidden). With `page` (or any filter) the
    reply is {items, total, page, page_size, pages, counts}. Filters: q (name / SKU / variant SKU), approval, stock (low|out),
    category (one of the four pillars), archived. Sorting: sort=updated|created|name|price|stock, order=asc|desc."""
    vid = user["_vendor"]["id"]
    base = {"vendor_id": vid}
    live = {**base, "archived": {"$ne": True}}
    if page is None and not (q or approval or stock or category or archived is not None or sort):
        return await db.products.find(live, P_PUBLIC).sort("created_at", -1).to_list(500)
    if approval and approval not in ("pending", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="approval must be pending, approved or rejected.")
    if stock and stock not in ("low", "out"):
        raise HTTPException(status_code=400, detail="stock must be low or out.")
    if category and category not in PILLARS:
        raise HTTPException(status_code=400, detail="category must be one of the four pillars.")
    if sort and sort not in SORTS:
        raise HTTPException(status_code=400, detail="sort must be one of: " + ", ".join(SORTS))
    if order and order not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="order must be asc or desc.")
    query = dict(live) if not archived else dict(base, archived=True)
    if approval:
        query["approval_status"] = approval
    if category:
        query["category"] = category
    if stock == "out":
        query["stock"] = {"$lte": 0}
    elif stock == "low":
        query["$expr"] = {"$and": [{"$gt": ["$stock", 0]}, {"$lte": ["$stock", {"$ifNull": ["$low_stock_threshold", LOW_STOCK]}]}]}
    tf = text_filter(q)
    if tf:
        query["$or"] = [{"name": tf}, {"sku": tf}, {"name_hi": tf}, {"variants.sku": tf}, {"brand": tf}]
    page, page_size = clamp_page(page, page_size)
    total = await db.products.count_documents(query)
    direction = 1 if order == "asc" else -1
    items = await db.products.find(query, P_PUBLIC).sort([(SORTS.get(sort or "created", "created_at"), direction), ("id", 1)]) \
        .skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    low_expr = {"$expr": {"$and": [{"$gt": ["$stock", 0]}, {"$lte": ["$stock", {"$ifNull": ["$low_stock_threshold", LOW_STOCK]}]}]}}
    counts = {"all": await db.products.count_documents(live),
              "pending": await db.products.count_documents({**live, "approval_status": "pending"}),
              "approved": await db.products.count_documents({**live, "approval_status": "approved"}),
              "rejected": await db.products.count_documents({**live, "approval_status": "rejected"}),
              "low": await db.products.count_documents({**live, **low_expr}),
              "out": await db.products.count_documents({**live, "stock": {"$lte": 0}}),
              "archived": await db.products.count_documents({**base, "archived": True})}
    return {"items": items, **page_meta(total, page, page_size), "counts": counts}


@router.get("/vendor/catalogue/spec")
async def catalogue_spec(user: dict = Depends(require_vendor_user)):
    """Single source of truth for the product form: pillars, per-pillar attribute fields, variant attributes, document types."""
    return {"pillars": cat.PILLARS,
            "attributes": {p: [{"key": k, "type": spec[0], "max": spec[1]} for k, spec in fields.items()] for p, fields in cat.ATTRIBUTE_SPECS.items()},
            "variant_attributes": sorted(cat.VARIANT_ATTRIBUTES), "document_types": sorted(cat.DOC_TYPES)}


async def create_vendor_product(v: dict, body: VendorProductIn, actor: dict, request: Request, extra: Optional[dict] = None) -> dict:
    """Create a vendor's product awaiting review (shared by the vendor route and the product studio, Batch 12)."""
    data = _clean_product_payload(body, None, v["id"])
    sku = body.sku.strip().upper()
    all_skus = [sku] + [x["sku"] for x in data["variants"]]
    if await db.products.find_one({"$or": [{"sku": {"$in": all_skus}}, {"variants.sku": {"$in": all_skus}}]}):
        raise HTTPException(status_code=400, detail="A product or variant with this SKU already exists.")
    p = {**data, "sku": sku, "id": new_id(), "vendor_id": v["id"], "vendor_name": v["business_name"],
         "is_active": False, "approval_status": "pending", "rejection_reason": "", "archived": False,
         "created_by": actor["id"], **(extra or {}), "created_at": now_iso(), "updated_at": now_iso()}
    try:
        await db.products.insert_one(dict(p))
    except DuplicateKeyError:   # two simultaneous submits of the same SKU: unique index decides
        raise HTTPException(status_code=400, detail="A product with this SKU already exists.")
    initial = [(x["sku"], x["stock"]) for x in data["variants"]] if data["variants"] else [(None, body.stock)]
    for vsku, qty in initial:
        if qty:
            await db.stock_movements.insert_one({"id": new_id(), "product_id": p["id"], "variant_sku": vsku, "delta": qty,
                                                 "reason": "initial_stock", "actor_id": actor["id"], "created_at": now_iso()})
    await log_audit(actor, "vendor_product_submitted", "product", p["id"], new_value={"sku": sku, **(extra or {})}, request=request)
    p.pop("_id", None)
    return p


@router.post("/vendor/products")
async def vendor_create_product(body: VendorProductIn, request: Request, user: dict = Depends(require_approved_vendor)):
    return await create_vendor_product(user["_vendor"], body, user, request)


async def _own_product(user: dict, product_id: str) -> dict:
    p = await db.products.find_one({"id": product_id, "vendor_id": user["_vendor"]["id"]}, P_PUBLIC)
    if not p:
        raise HTTPException(status_code=404, detail="Product not found.")
    return p


def changed_review_fields(p: dict, data: dict) -> list:
    """The material fields a change would alter (these need admin review)."""
    new = {k: v for k, v in data.items() if k not in ("sku", "stock")}
    return [k for k in REVIEW_FIELDS if p.get(k) != new.get(k)] + \
        (["variants"] if _variant_identity(p.get("variants")) != _variant_identity(data["variants"]) else [])


async def apply_product_update(product_id: str, vendor_id: str, body: VendorProductIn, actor: dict, request: Request,
                               review: bool = True, price_note: str = "") -> dict:
    """Apply a product change (shared by the vendor route, the product studio and revision approval, Batch 12).
    review=True : a material change sends the product back to review and hides it until approved (the original rule).
    review=False: an admin APPROVED this change (a revision): the product keeps its approved, listed state.
    A change of price / GST / HSN on an approved product is appended to `price_history`."""
    # CAT-03: the edit rewrites the variants array, whose stock numbers come from the read below. The write is therefore
    # conditional on every stock number still being what was read; a reservation or adjustment landing in between makes
    # it miss, and the edit is rebuilt from a fresh read (stock is never overwritten with a stale value).
    for _attempt in range(5):
        p = await db.products.find_one({"id": product_id, "vendor_id": vendor_id}, P_PUBLIC)
        if not p:
            raise HTTPException(status_code=404, detail="Product not found.")
        if p.get("archived"):
            raise HTTPException(status_code=409, detail="Restore this product from the archive before editing it.")
        data = _clean_product_payload(body, p.get("variants"), vendor_id)
        new_skus = [x["sku"] for x in data["variants"] if x["sku"] not in {y["sku"] for y in p.get("variants") or []}]
        if new_skus and await db.products.find_one({"id": {"$ne": product_id}, "$or": [{"sku": {"$in": new_skus}}, {"variants.sku": {"$in": new_skus}}]}):
            raise HTTPException(status_code=400, detail="A variant SKU already exists on another product.")
        new = {k: v for k, v in data.items() if k not in ("sku", "stock")}    # SKU is fixed; stock changes go through /stock
        if not data["variants"] and p.get("variants"):
            raise HTTPException(status_code=400, detail="A product that has variants cannot go back to a single stock number.")
        changed = changed_review_fields(p, data)
        upd = {**new, "updated_at": now_iso()}
        if data["variants"]:
            upd["stock"] = data["stock"]
        if changed and review:   # material change: back to review, hidden until approved
            upd.update({"approval_status": "pending", "is_active": False, "rejection_reason": ""})
        push = {}
        if p.get("approval_status") == "approved" and not review and any(p.get(k) != new.get(k) for k in PRICE_FIELDS):
            push = {"price_history": {"at": now_iso(), "by": actor["id"], "note": price_note,
                                      "from": {k: p.get(k) for k in PRICE_FIELDS}, "to": {k: new.get(k) for k in PRICE_FIELDS}}}
        guard = [{"stock": p.get("stock")}] + [{"variants": {"$elemMatch": {"sku": v["sku"], "stock": v.get("stock")}}}
                                                for v in (p.get("variants") or [])]
        res = await db.products.update_one({"id": product_id, "$and": guard}, {"$set": upd, **({"$push": push} if push else {})})
        if res.matched_count == 1:
            break
    else:
        raise HTTPException(status_code=409, detail="Stock for this product is changing right now. Please try again.")
    for x in data["variants"]:       # brand-new variants record their opening stock
        if x["sku"] in new_skus and x["stock"]:
            await db.stock_movements.insert_one({"id": new_id(), "product_id": product_id, "variant_sku": x["sku"], "delta": x["stock"],
                                                 "reason": "initial_stock", "actor_id": actor["id"], "created_at": now_iso()})
    await log_audit(actor, "vendor_product_updated" if review else "product_revision_applied", "product", product_id,
                    old_value={k: p.get(k) for k in changed if k in p}, new_value={"changed": changed}, request=request)
    return await db.products.find_one({"id": product_id}, P_PUBLIC)


@router.put("/vendor/products/{product_id}")
async def vendor_update_product(product_id: str, body: VendorProductIn, request: Request,
                                user: dict = Depends(require_approved_vendor)):
    pending = await db.products.find_one({"id": product_id, "vendor_id": user["_vendor"]["id"], "pending_revision.status": "pending"}, {"_id": 1})
    if pending:
        raise HTTPException(status_code=409, detail="A change to this product is waiting for review. Wait for the decision, or open it in the product studio.")
    await apply_product_update(product_id, user["_vendor"]["id"], body, user, request)
    return await _own_product(user, product_id)


class StockIn(BaseModel):
    delta: int
    reason: str = Field(min_length=3, max_length=120)
    variant_sku: Optional[str] = None


@router.post("/vendor/products/{product_id}/stock")
async def vendor_adjust_stock(product_id: str, body: StockIn, request: Request, user: dict = Depends(require_approved_vendor)):
    p = await _own_product(user, product_id)
    if body.delta == 0:
        raise HTTPException(status_code=400, detail="Enter a quantity to add or remove.")
    if p.get("variants"):
        if not body.variant_sku:
            raise HTTPException(status_code=400, detail="Choose which variant to adjust.")
        vs = body.variant_sku.strip().upper()
        flt = {"id": product_id, "variants": {"$elemMatch": {"sku": vs, "stock": {"$gte": -body.delta}}}}
        res = await db.products.update_one(flt, {"$inc": {"variants.$.stock": body.delta, "stock": body.delta}, "$set": {"updated_at": now_iso()}})
        before = next((x["stock"] for x in p["variants"] if x["sku"] == vs), None)
        if before is None:
            raise HTTPException(status_code=404, detail="Variant not found.")
    else:
        vs = None
        res = await db.products.update_one({"id": product_id, "stock": {"$gte": -body.delta}}, {"$inc": {"stock": body.delta}})
        before = p.get("stock") or 0
    if res.modified_count != 1:
        raise HTTPException(status_code=400, detail="Stock cannot go below zero.")
    await db.stock_movements.insert_one({"id": new_id(), "product_id": product_id, "variant_sku": vs, "delta": body.delta,
                                         "before": before, "after": before + body.delta, "reason": body.reason,
                                         "actor_id": user["id"], "created_at": now_iso()})
    await log_audit(user, "vendor_stock_adjusted", "product", product_id,
                    new_value={"delta": body.delta, "reason": body.reason, "variant": vs}, request=request)
    return await _own_product(user, product_id)


class ArchiveIn(BaseModel):
    archived: bool


@router.post("/vendor/products/{product_id}/archive")
async def vendor_archive(product_id: str, body: ArchiveIn, request: Request, user: dict = Depends(require_approved_vendor)):
    """Archiving hides a product from the shop and the default list; history is kept. Restoring leaves it paused."""
    p = await _own_product(user, product_id)
    if bool(p.get("archived")) == body.archived:
        return p
    await db.products.update_one({"id": product_id}, {"$set": {"archived": body.archived, "is_active": False, "updated_at": now_iso()}})
    await log_audit(user, "vendor_product_" + ("archived" if body.archived else "restored"), "product", product_id, request=request)
    return await _own_product(user, product_id)


# ---------------- CSV import / export (own catalogue only)
PRODUCT_EXPORT_MAX = 5000     # W4: a larger catalogue is refused with a clear message instead of being silently cut


@router.get("/vendor/products/export.csv")
async def vendor_export_products(request: Request, user: dict = Depends(require_approved_vendor)):
    """This vendor's own catalogue (staff need `products.read`). W4: size-checked, audited, every cell formula-safe, no-store."""
    from exports import audit_export, check_size, csv_response, new_export_id
    eid, vid = new_export_id(), user["_vendor"]["id"]
    q = {"vendor_id": vid}
    await check_size(user, request, "vendor_products", eid, await db.products.count_documents(q), PRODUCT_EXPORT_MAX, scope=f"vendor:{vid}")
    rows = await db.products.find(q, P_PUBLIC).sort("created_at", 1).to_list(PRODUCT_EXPORT_MAX)
    text = cat.products_to_csv(rows)
    await audit_export(user, request, "vendor_products", eid, rows=len(rows), scope=f"vendor:{vid}")
    return csv_response(text, "my-products.csv", eid)


@router.get("/vendor/products/import-template.csv")
async def vendor_import_template(mode: str = "products", user: dict = Depends(require_approved_vendor)):
    if mode not in ("products", "stock"):
        raise HTTPException(status_code=400, detail="mode must be products or stock.")
    # a fixed example file (no data), so no audit record; same no-store response as every export
    from exports import csv_response, new_export_id
    return csv_response(cat.template_csv(mode), f"import-{mode}.csv", new_export_id())


class ImportIn(BaseModel):
    mode: str = "products"                # products | stock
    csv: str = Field(max_length=1_000_000)
    commit: bool = False                  # False = validate only (preview)


@router.post("/vendor/products/import")
async def vendor_import(body: ImportIn, request: Request, user: dict = Depends(require_approved_vendor)):
    """All-or-nothing: every row is validated first. If ANY row is invalid nothing is written and a row-by-row error report is
    returned (never a silent skip). With commit=false the same report is returned as a preview."""
    if body.mode not in ("products", "stock"):
        raise HTTPException(status_code=400, detail="mode must be products or stock.")
    vid = user["_vendor"]["id"]
    try:
        rows = cat.parse_csv(body.csv, ["sku", "name"] if body.mode == "products" else ["sku", "delta", "reason"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    report, plans, seen = [], [], set()
    own = {p["sku"]: p async for p in db.products.find({"vendor_id": vid}, P_PUBLIC)}
    for r in rows:
        errs = []
        sku = r.get("sku", "").strip().upper()
        if not sku:
            errs.append("sku is required")
        elif sku in seen:
            errs.append("duplicate SKU in this file")
        seen.add(sku)
        existing = own.get(sku)
        try:
            if body.mode == "stock":
                if not existing:
                    errs.append("unknown SKU (stock import only changes your own existing products)")
                delta = int(r.get("delta", ""))
                if delta == 0:
                    errs.append("delta cannot be 0")
                if len(r.get("reason", "")) < 3:
                    errs.append("reason is required (3+ characters)")
                vsku = r.get("variant_sku", "").strip().upper() or None
                if existing and existing.get("variants") and not vsku:
                    errs.append("variant_sku is required for a product with variants")
                if existing and vsku:
                    cur = next((x["stock"] for x in existing.get("variants") or [] if x["sku"] == vsku), None)
                    if cur is None:
                        errs.append("unknown variant_sku")
                elif existing:
                    cur = existing.get("stock", 0)
                if existing and not errs and cur + delta < 0:
                    errs.append(f"stock would go below zero (current {cur})")
                if not errs:
                    plans.append(("stock", existing, delta, r["reason"], vsku))
            else:
                if existing and existing.get("variants"):
                    errs.append("products with variants are edited in the product form, not by CSV")
                payload = dict(sku=sku, name=r.get("name", ""), name_hi=r.get("name_hi", ""), description=r.get("description", ""),
                               category=r.get("category", ""), subcategory=r.get("subcategory", ""), brand=r.get("brand", ""),
                               mrp=float(r.get("mrp") or 0), selling_price=float(r.get("selling_price") or 0),
                               gst_percent=float(r.get("gst_percent") or 5), stock=int(r.get("stock") or 0),
                               low_stock_threshold=int(r.get("low_stock_threshold") or 5),
                               images=[x for x in r.get("images", "").split("|") if x.strip()],
                               package={"weight_g": float(r["weight_g"])} if r.get("weight_g") else {}, return_policy=r.get("return_policy", ""))
                m = VendorProductIn(**payload)
                data = _clean_product_payload(m, existing.get("variants") if existing else None)
                if not existing and await db.products.find_one({"$or": [{"sku": sku}, {"variants.sku": sku}]}):
                    errs.append("this SKU belongs to another seller")
                if existing and body.mode == "products":
                    data.pop("stock", None)                 # existing stock changes only through reasoned adjustments / stock mode
                if not errs:
                    plans.append(("upsert", existing, data, sku))
        except ValueError as e:
            errs.append(str(e).split("\n")[0][:160])
        except HTTPException as e:
            errs.append(str(e.detail))
        except Exception as e:     # pydantic validation etc.
            msg = getattr(e, "errors", lambda: [{"msg": str(e)}])()
            errs.append("; ".join(f"{'.'.join(map(str, x.get('loc', [])))}: {x.get('msg')}" for x in msg)[:200])
        report.append({"row": r["_row"], "sku": sku, "status": "error" if errs else "ok", "errors": errs})
    bad = sum(1 for x in report if x["status"] == "error")
    result = {"rows": len(report), "valid": len(report) - bad, "invalid": bad, "report": report, "committed": False}
    if bad:
        if body.commit:
            raise HTTPException(status_code=400, detail={"message": "Nothing was imported because some rows have errors.", **result})
        return result
    if not body.commit:
        return result
    for kind, existing, *rest in plans:
        if kind == "stock":
            delta, reason, vsku = rest
            inc = {"stock": delta, **({"variants.$.stock": delta} if vsku else {})}
            flt = {"id": existing["id"], "vendor_id": vid, **({"variants": {"$elemMatch": {"sku": vsku, "stock": {"$gte": -delta}}}} if vsku else {"stock": {"$gte": -delta}})}
            res = await db.products.update_one(flt, {"$inc": inc})
            if res.modified_count == 1:
                await db.stock_movements.insert_one({"id": new_id(), "product_id": existing["id"], "variant_sku": vsku, "delta": delta, "reason": reason,
                                                     "actor_id": user["id"], "created_at": now_iso(), "source": "csv"})
        else:
            data, sku = rest
            if existing:
                changed = any(existing.get(k) != data.get(k) for k in REVIEW_FIELDS)
                upd = {k: v for k, v in data.items() if k not in ("sku", "stock")}
                upd["updated_at"] = now_iso()
                if changed:
                    upd.update({"approval_status": "pending", "is_active": False, "rejection_reason": ""})
                await db.products.update_one({"id": existing["id"], "vendor_id": vid}, {"$set": upd})
            else:
                p = {**data, "sku": sku, "id": new_id(), "vendor_id": vid, "vendor_name": user["_vendor"]["business_name"], "is_active": False,
                     "approval_status": "pending", "rejection_reason": "", "archived": False, "created_at": now_iso(), "updated_at": now_iso()}
                await db.products.insert_one(dict(p))
                if p["stock"]:
                    await db.stock_movements.insert_one({"id": new_id(), "product_id": p["id"], "delta": p["stock"], "reason": "initial_stock",
                                                         "actor_id": user["id"], "created_at": now_iso(), "source": "csv"})
    await log_audit(user, "vendor_csv_import", "vendor", vid, new_value={"mode": body.mode, "rows": len(plans)}, request=request)
    return {**result, "committed": True}


@router.get("/vendor/products/{product_id}/stock-history")
async def vendor_stock_history(product_id: str, user: dict = Depends(require_approved_vendor)):
    await _own_product(user, product_id)
    return await db.stock_movements.find({"product_id": product_id}, {"_id": 0}).sort("created_at", -1).to_list(100)


class ListingIn(BaseModel):
    active: bool


@router.post("/vendor/products/{product_id}/listing")
async def vendor_toggle_listing(product_id: str, body: ListingIn, request: Request, user: dict = Depends(require_approved_vendor)):
    p = await _own_product(user, product_id)
    if body.active and p.get("approval_status") != "approved":
        raise HTTPException(status_code=400, detail="This product must be approved before it can be listed.")
    if body.active and p.get("archived"):
        raise HTTPException(status_code=409, detail="Restore this product from the archive before listing it.")
    if body.active and p.get("admin_takedown"):
        raise HTTPException(status_code=409, detail="HOME GENIES took this product down. Contact support to have it reviewed.")
    await db.products.update_one({"id": product_id}, {"$set": {"is_active": body.active, "updated_at": now_iso()}})
    await log_audit(user, "vendor_listing_" + ("resumed" if body.active else "paused"), "product", product_id, request=request)
    return await _own_product(user, product_id)


# ------------------------------------------------------------------ orders (own lines only)
def _dispatch_deadline(order: dict, lines: list, f: dict) -> dict:
    """Dispatch deadline = (payment time for prepaid, order time for COD) + the longest handling time among this vendor's lines."""
    base = order.get("paid_at") if order.get("payment_method") == "online" else order.get("created_at")
    days = max([int(li.get("handling_days", 3)) for li in lines] or [3])
    try:
        due = datetime.fromisoformat(base) + timedelta(days=days)
    except Exception:
        return {"dispatch_due_at": None, "dispatch_overdue": False}
    open_state = f.get("status") in ("new", "accepted", "packed")
    return {"dispatch_due_at": due.isoformat(), "dispatch_overdue": open_state and datetime.now(timezone.utc) > due}


def _vendor_view(order: dict, vendor_id: str) -> Optional[dict]:
    """Only this vendor's lines + what it needs to ship. No other vendor's items, payment refs or HomeGenie data."""
    f = next((x for x in order.get("fulfilments") or [] if x["vendor_id"] == vendor_id), None)
    if not f:
        return None
    lines = [li for li in order.get("items", []) if li.get("vendor_id") == vendor_id]
    a = order.get("address") or {}
    return {
        "id": order["id"], "order_number": order.get("order_number"), "created_at": order.get("created_at"),
        "payment_method": order.get("payment_method"), "payment_status": order.get("payment_status"),
        "paid_at": order.get("paid_at"), "order_status": order.get("status"),
        "items": lines, "items_total": round(sum(li.get("total", 0) for li in lines), 2),
        "items_total_paise": sum(paise_of(li, "total_paise", "total") for li in lines),
        "ship_to": {k: a.get(k, "") for k in ("full_name", "mobile", "line1", "city", "state", "pincode")},
        "fulfilment": f, "cancel_requested": order.get("cancel_requested"),
        **_dispatch_deadline(order, lines, f),
    }


# A vendor sees an order only once its payment is VERIFIED: paid online (gateway or a confirmed UPI/manual payment), or cash on
# delivery. A customer's UPI "claim" is only an unverified statement, so it stays hidden (FIN-02). Refunded orders stay visible
# for history and returns.
VENDOR_VISIBLE_PAYMENT = ("paid", "partially_refunded", "refunded", "cod_pending", "cod_discrepancy")
# Moving goods forward (accept/pack/dispatch/deliver) additionally needs money that is not fully refunded.
FULFILLABLE_PAYMENT = ("paid", "partially_refunded", "cod_pending")
FORWARD_STEPS = ("accepted", "packed", "dispatched", "delivered")
ORDER_CLOSED = ("cancelled", "refunded")


def _orders_base(vid: str) -> dict:
    """Orders this vendor may see: verified payment only, and not on hold for a refund (paid after expiry)."""
    return {"fulfilments.vendor_id": vid, "payment_status": {"$in": list(VENDOR_VISIBLE_PAYMENT)}, "needs_refund": {"$ne": True}}


def _orders_money_base(vid: str) -> dict:
    """For money AGGREGATES only (dashboard sales figures): also counts orders whose payment is not verified yet, so the
    vendor sees "awaiting confirmation" / "under review" totals. Never used to list, open or fulfil an order."""
    return {"fulfilments.vendor_id": vid, "payment_status": {"$nin": ["pending", "failed"]}, "needs_refund": {"$ne": True}}


@router.get("/vendor/orders")
async def vendor_orders(status: Optional[str] = None, q: Optional[str] = None, date_from: Optional[str] = None,
                        date_to: Optional[str] = None, page: Optional[int] = None, page_size: Optional[int] = None,
                        user: dict = Depends(require_vendor_obligations)):
    """Own order lines. No `page`/`q`/dates = the original plain list (up to 500, optional `status`). With `page` (or q /
    dates) the reply is {items, total, page, page_size, pages, counts} where counts is per fulfilment status for the same
    search/date window. Search matches order number, product name or SKU of THIS vendor's lines only."""
    vid = user["_vendor"]["id"]
    if status and status not in FLOW:
        raise HTTPException(status_code=400, detail="Unknown status.")
    base = _orders_base(vid)
    try:
        dr = date_range(date_from, date_to)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"{e} must be a date like 2026-10-23.")
    tf = text_filter(q)
    window = dict(base)
    if dr:
        window["created_at"] = dr
    if tf:
        window["$or"] = [{"order_number": tf}, {"items": {"$elemMatch": {"vendor_id": vid, "$or": [{"name": tf}, {"sku": tf}]}}}]
    query = dict(window)
    if status:
        query["fulfilments"] = {"$elemMatch": {"vendor_id": vid, "status": status}}
    if page is None and not (q or date_from or date_to):
        orders = await db.orders.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)
        return [v for v in (_vendor_view(o, vid) for o in orders) if v]
    page, page_size = clamp_page(page, page_size)
    total = await db.orders.count_documents(query)
    rows = await db.orders.find(query, {"_id": 0}).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    agg = await db.orders.aggregate([{"$match": window}, {"$unwind": "$fulfilments"}, {"$match": {"fulfilments.vendor_id": vid}},
                                     {"$group": {"_id": "$fulfilments.status", "n": {"$sum": 1}}}]).to_list(20)
    counts = {r["_id"]: r["n"] for r in agg}
    counts["all"] = sum(counts.values())
    return {"items": [v for v in (_vendor_view(o, vid) for o in rows) if v], **page_meta(total, page, page_size), "counts": counts}


@router.get("/vendor/orders/{order_id}")
async def vendor_order(order_id: str, user: dict = Depends(require_vendor_obligations), detail: bool = False):
    vid = user["_vendor"]["id"]
    o = await db.orders.find_one({"id": order_id, "fulfilments.vendor_id": vid, "needs_refund": {"$ne": True},
                                  "payment_status": {"$in": list(VENDOR_VISIBLE_PAYMENT)}}, {"_id": 0})
    view = _vendor_view(o, vid) if o else None
    if not view:
        raise HTTPException(status_code=404, detail="Order not found.")
    if not detail:
        return view
    # ---- full order-detail view: timeline, shipment, returns, this vendor's ledger entries (never other vendors' data)
    who = lambda by: "you" if by == user["id"] else ("system" if by in ("system", None) else "platform")
    tl = [{"at": o.get("created_at"), "type": "placed", "label": "Order placed", "by": "customer"}]
    if o.get("paid_at"):
        tl.append({"at": o["paid_at"], "type": "payment", "label": "Payment confirmed", "by": "system"})
    for e in view["fulfilment"].get("events", []):
        tl.append({"at": e.get("at"), "type": "fulfilment", "status": e.get("status"), "note": e.get("note", ""), "by": who(e.get("by"))})
    insp = view["fulfilment"].get("return_inspection")
    if insp:
        tl.append({"at": insp.get("at"), "type": "return_inspection", "label": f"Return inspected: {insp.get('outcome')}", "note": insp.get("note", ""), "by": "you"})
    returns = await db.return_cases.find({"order_id": order_id, "vendor_id": vid}, {"_id": 0}).sort("created_at", 1).to_list(20)
    for r in returns:
        tl.append({"at": r["created_at"], "type": "return", "label": f"{r['kind'].title()} {r['number']} requested", "by": "customer"})
    ledger_rows = await db.vendor_ledger.find({"vendor_id": vid, "order_id": order_id}, {"_id": 0}).sort("posted_at", 1).to_list(50)
    tl.sort(key=lambda x: x.get("at") or "")
    f = view["fulfilment"]
    exceptions = [e for e in f.get("events", []) if e.get("status") in ("delivery_failed", "returned_to_origin", "rejected", "cancelled")]
    return {**view, "timeline": tl, "returns": returns, "ledger": ledger_rows, "exceptions": exceptions,
            "shipment": {"carrier": f.get("carrier", ""), "tracking_number": f.get("tracking_number", ""), "tracking_url": f.get("tracking_url", ""),
                         "dispatched_at": next((e["at"] for e in f.get("events", []) if e.get("status") == "dispatched"), None)},
            "financial": {"items_total_paise": view["items_total_paise"], "payment_method": o.get("payment_method"), "payment_status": o.get("payment_status"),
                          "cod_discrepancy": o.get("cod_discrepancy")}}


async def sweep_dispatch_deadlines(limit: int = 500, max_seconds: float = None) -> int:
    """Once per fulfilment: tell the vendor an order has passed its dispatch deadline. Idempotent (flag on the fulfilment).
    Programme 01 (B-005): orders not yet overdue stay in the query, so a plain `.limit(500)` never reached the rest; this is
    now a resumable keyset sweep over all of them (`limit` is the page size)."""
    from sweeps import run_sweep
    n = 0
    q = {"payment_status": {"$nin": ["pending", "failed"]}, "needs_refund": {"$ne": True}, "status": {"$nin": ["cancelled"]},
         "fulfilments": {"$elemMatch": {"status": {"$in": ["new", "accepted", "packed"]}, "deadline_notified": {"$ne": True}}}}

    async def one(o, _dry):
        nonlocal n
        before = n
        n += await _notify_overdue(o)
        return "updated" if n > before else "skipped"
    await run_sweep("dispatch_deadlines", "orders", q, one, batch=limit, max_seconds=max_seconds, projection={"_id": 0})
    return n


async def _notify_overdue(o: dict) -> int:
    n = 0
    for f in o["fulfilments"]:
        if f.get("status") not in ("new", "accepted", "packed") or f.get("deadline_notified"):
            continue
        lines = [li for li in o.get("items", []) if li.get("vendor_id") == f["vendor_id"]]
        if not _dispatch_deadline(o, lines, f)["dispatch_overdue"]:
            continue
        claim = await db.orders.update_one({"id": o["id"], "fulfilments": {"$elemMatch": {"vendor_id": f["vendor_id"], "deadline_notified": {"$ne": True}}}},
                                           {"$set": {"fulfilments.$.deadline_notified": True}})
        if claim.modified_count == 1:
            v = await db.vendors.find_one({"id": f["vendor_id"]}, {"_id": 0, "user_id": 1})
            await create_notification(v["user_id"], "order", "Dispatch deadline passed", f"Order {o.get('order_number')} is past its dispatch deadline. Please dispatch it or tell the customer why.", meta={"order_id": o["id"]})
            n += 1
    return n


class FulfilIn(BaseModel):
    status: str
    note: str = ""
    carrier: str = ""
    tracking_number: str = ""
    tracking_url: str = ""


@router.post("/vendor/orders/{order_id}/fulfilment")
async def vendor_update_fulfilment(order_id: str, body: FulfilIn, request: Request, user: dict = Depends(require_vendor_obligations)):
    vid = user["_vendor"]["id"]
    o = await db.orders.find_one({"id": order_id, "fulfilments.vendor_id": vid, "needs_refund": {"$ne": True},
                                  "payment_status": {"$in": list(VENDOR_VISIBLE_PAYMENT)}}, {"_id": 0})
    if not o:
        raise HTTPException(status_code=404, detail="Order not found.")
    f = next(x for x in o["fulfilments"] if x["vendor_id"] == vid)
    cur, nxt = f["status"], body.status
    # Batch 12 (Phase 5): each fulfilment step needs its own staff permission (accept / pack / dispatch)
    from vendor_staff import FULFILMENT_PERMISSION, require_member_permission
    require_member_permission(user, FULFILMENT_PERMISSION.get(nxt, "orders.accept"))
    if nxt not in FLOW.get(cur, set()):
        raise HTTPException(status_code=400, detail=f"Cannot move this order from '{cur}' to '{nxt}'.")
    if nxt in FORWARD_STEPS and o.get("payment_status") not in FULFILLABLE_PAYMENT:
        raise HTTPException(status_code=409, detail="This order's payment is not verified (or it was refunded). Do not ship it.")
    if nxt in FORWARD_STEPS and o.get("status") in ORDER_CLOSED:
        # Batch 12 (audit C-5c): a cancelled order cannot be moved forward (and so cannot be revived to "delivered").
        raise HTTPException(status_code=409, detail="This order was cancelled. Do not ship it; contact HOME GENIES if the goods already left.")
    if nxt in ("rejected", "cancelled", "delivery_failed", "returned_to_origin") and len(body.note.strip()) < 5:
        raise HTTPException(status_code=400, detail="Please give a reason (at least 5 characters).")
    if nxt == "dispatched" and not (body.carrier.strip() and body.tracking_number.strip()):
        raise HTTPException(status_code=400, detail="Carrier and tracking number are required to dispatch.")
    if nxt == "delivered" and len(body.note.strip()) < 3:
        raise HTTPException(status_code=400, detail="Add delivery evidence (e.g. recipient name / OTP / courier proof).")

    event = {"status": nxt, "at": now_iso(), "by": user["id"], "note": body.note.strip()}
    sets = {"fulfilments.$.status": nxt, "updated_at": now_iso()}
    if nxt == "delivered":
        sets["fulfilments.$.delivered_at"] = event["at"]
    if nxt == "dispatched":
        sets.update({"fulfilments.$.carrier": body.carrier.strip(), "fulfilments.$.tracking_number": body.tracking_number.strip(),
                     "fulfilments.$.tracking_url": body.tracking_url.strip()})
    # Conditional on the current status, so double-clicks/races cannot apply a transition twice.
    push = {"fulfilments.$.events": event}
    if nxt in RESTOCK_ON:   # the restock decision is recorded atomically with the transition, so a crash cannot lose it
        push["restock_intents"] = intent("vendor_release", user["id"], vendor_id=vid, reason=f"order_{nxt}")
    if nxt in NOT_SUPPLIED_MONEY and o.get("payment_status") in ("paid", "partially_refunded"):
        sets["fulfilments.$.refund_due"] = True           # G2 / B-001: the customer must be refunded for this vendor's lines
    flt = {"id": order_id, "fulfilments": {"$elemMatch": {"vendor_id": vid, "status": cur}}}
    if nxt in FORWARD_STEPS:              # write-time check too: a refund or cancellation landing mid-request must win
        flt["payment_status"] = {"$in": list(FULFILLABLE_PAYMENT)}
        flt["status"] = {"$nin": list(ORDER_CLOSED)}
    if nxt in NOT_SUPPLIED_MONEY:
        # Programme 03-C: the refund decision above (`refund_due`) was made from the payment state READ. Pin it, so a payment or
        # COD collection landing between the read and this write makes it miss (409, retry) instead of recording a paid order's
        # rejected group with no refund owed.
        flt["payment_status"] = o.get("payment_status")
    res = await db.orders.update_one(flt, {"$set": sets, "$push": push})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="This order was just updated. Please refresh.")

    if nxt in RESTOCK_ON:   # exactly once per line; an interrupted run is replayed by recovery
        await run_intents(order_id)
    if nxt in NOT_SUPPLIED_MONEY:
        # Idempotent; a crash after the transition is repaired by returns_routes.ensure_cases_for_flagged_orders (refund_due).
        from ledger import post_sale_reversal       # a paid order the vendor did not supply: take the recorded sale back
        await post_sale_reversal(o, vid)
        from returns_routes import settle_vendor_rejection   # paid: one refund case for this vendor's lines (+ GST share)
        await settle_vendor_rejection(order_id, vid)

    # Roll the overall order status forward when every vendor group is finished and at least one delivered (a vendor that
    # rejected or cancelled its part no longer keeps the rest of the order "shipped" forever - audit C-7). Never on a closed
    # order (audit C-5c).
    from eligibility import NOT_SUPPLIED
    fresh = await db.orders.find_one({"id": order_id}, {"_id": 0, "fulfilments": 1})
    states = [x["status"] for x in fresh.get("fulfilments", [])]
    if states and all(s in ("delivered", *NOT_SUPPLIED) for s in states) and "delivered" in states:
        await db.orders.update_one({"id": order_id, "status": {"$nin": list(ORDER_CLOSED) + ["delivered"]}},
                                   {"$set": {"status": "delivered", "delivered_at": now_iso()}})
    elif nxt == "dispatched":
        await db.orders.update_one({"id": order_id, "status": {"$nin": ["delivered", "cancelled", "refunded"]}}, {"$set": {"status": "shipped"}})

    msg = f"Your order {o.get('order_number')} from {f.get('vendor_name') or 'the seller'} was {STATUS_TEXT.get(nxt, nxt)}."
    if nxt == "dispatched":
        msg += f" {body.carrier.strip()} tracking: {body.tracking_number.strip()}."
    await create_notification(o["user_id"], "order", "Order update", msg, meta={"order_id": order_id})
    await log_audit(user, f"fulfilment_{nxt}", "order", order_id, old_value={"status": cur}, new_value=event, request=request)
    return await vendor_order(order_id, user)


class InspectionIn(BaseModel):
    received: bool
    outcome: str                    # "resellable" -> goes back into stock; "damaged" -> does not
    note: str = Field(min_length=5, max_length=300)


@router.post("/vendor/orders/{order_id}/return-inspection")
async def vendor_return_inspection(order_id: str, body: InspectionIn, request: Request, user: dict = Depends(require_vendor_obligations)):
    """Goods that came back (returned_to_origin) are restocked ONLY after the vendor confirms receipt and inspection.
    One decision per order; resellable units are restocked atomically and at most once."""
    vid = user["_vendor"]["id"]
    if not body.received:
        raise HTTPException(status_code=400, detail="Confirm that you have physically received the goods.")
    if body.outcome not in ("resellable", "damaged"):
        raise HTTPException(status_code=400, detail="Outcome must be 'resellable' or 'damaged'.")
    rec = {"outcome": body.outcome, "note": body.note.strip(), "by": user["id"], "at": now_iso()}
    # Orders returned BEFORE this rule existed were restocked automatically at return time (movement reason
    # "order_returned_to_origin"); restocking them again would double-count, so only the decision is recorded.
    already = await db.stock_movements.find_one({"order_id": order_id, "reason": "order_returned_to_origin"}, {"_id": 1})
    upd = {"$set": {"fulfilments.$.return_inspection": rec, "updated_at": now_iso()}}
    if body.outcome == "resellable" and not already:   # decision + restock intent recorded in ONE atomic update
        upd["$push"] = {"restock_intents": intent("vendor_release", user["id"], vendor_id=vid, reason="return_inspected_resellable")}
    # Atomic one-shot claim: only a fulfilment that is returned_to_origin and not yet inspected can be decided.
    res = await db.orders.update_one(
        {"id": order_id, "needs_refund": {"$ne": True},
         "fulfilments": {"$elemMatch": {"vendor_id": vid, "status": "returned_to_origin", "return_inspection": {"$exists": False}}}}, upd)
    if res.modified_count != 1:
        if not await db.orders.find_one({"id": order_id, "fulfilments.vendor_id": vid}, {"_id": 1}):
            raise HTTPException(status_code=404, detail="Order not found.")
        raise HTTPException(status_code=400, detail="This order is not awaiting a return inspection (or it was already recorded).")
    restocked = await run_intents(order_id) if "$push" in upd else 0
    await log_audit(user, "return_inspected", "order", order_id, new_value={**rec, "restocked_lines": restocked}, request=request)
    return {"order": await vendor_order(order_id, user), "restocked_lines": restocked}


# ------------------------------------------------------------------ dashboard
def _money(values) -> float:
    """Exact (Decimal) sum of rupee amounts, rounded to paise."""
    return float(sum((Decimal(str(v or 0)) for v in values), Decimal("0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# ------------------------------------------------------------------ admin: vendor + product approval
class VendorAccountIn(BaseModel):
    business_name: str = Field(min_length=2, max_length=120)
    full_name: str = Field(min_length=2, max_length=80)
    mobile: str
    email: str = ""


@router.post("/admin/vendors/create")
async def admin_vendor_create(body: VendorAccountIn, request: Request, admin: dict = Depends(require_vendor_admin)):
    """Start a vendor registration directly (without a public application). It creates the vendor in `onboarding` and an owner
    account that cannot sign in (`pending_approval`). The admin completes onboarding; only a super admin approves; the owner
    invitation is issued at that approval (vendor_onboarding.py). Existing accounts are never reused or converted."""
    mobile = body.mobile.strip()
    email = (body.email or "").strip().lower()
    if not re.fullmatch(r"[6-9]\d{9}", mobile):
        raise HTTPException(status_code=400, detail="Enter a valid 10-digit Indian mobile number.")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=400, detail="Enter a valid email address, or leave it blank.")
    from vendor_onboarding import create_onboarding_vendor
    v = await create_onboarding_vendor(business_name=body.business_name, contact_name=body.full_name, mobile=mobile, email=email or None,
                                       admin=admin, request=request)
    return {"ok": True, "vendor_id": v["id"], "vendor_code": v["vendor_code"], "status": v["status"], "user_id": v["user_id"]}


@router.get("/admin/vendors")
async def admin_vendors(admin: dict = Depends(require_admin)):
    vs = await db.vendors.find({}, {"_id": 0}).sort("updated_at", -1).to_list(500)
    users = {u["id"]: u for u in await db.users.find({"id": {"$in": [v["user_id"] for v in vs]}},
                                                     {"_id": 0, "id": 1, "email": 1, "mobile": 1, "distributor_id": 1}).to_list(500)}
    out = []
    for v in vs:
        pv = _public_vendor(v)
        pv["account"] = users.get(v["user_id"], {})
        pv["product_count"] = await db.products.count_documents({"vendor_id": v["id"]})
        out.append(pv)
    return out


class VendorDecision(BaseModel):
    action: str          # start_review / request_documents / request_changes / approve / reject / suspend / reinstate / activate
    reason: str = ""     # shown to the vendor
    internal_note: str = Field(default="", max_length=500)   # admin-only, never returned to vendors


@router.post("/admin/vendors/{vendor_id}/decision")
async def admin_vendor_decision(vendor_id: str, body: VendorDecision, request: Request, admin: dict = Depends(require_vendor_admin)):
    v = await db.vendors.find_one({"id": vendor_id}, {"_id": 0})
    if not v:
        raise HTTPException(status_code=404, detail="Vendor not found.")
    target = ADMIN_ACTIONS.get(body.action)
    if not target:
        raise HTTPException(status_code=400, detail="Unknown action.")
    if body.action in SUPER_ADMIN_ACTIONS and admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only a super admin can make this final vendor decision.")
    if v.get("status") in ONBOARDING:
        raise HTTPException(status_code=409, detail="This vendor is in onboarding. Use the onboarding and final review screens.")
    reason = body.reason.strip()
    if body.action in REASON_REQUIRED and len(reason) < 5:
        raise HTTPException(status_code=400, detail="A reason is required.")
    extra = {"reviewed_by": admin["id"], "reviewed_at": now_iso()}
    if target == "rejected":
        extra["rejection_reason"] = reason
    await move(v, target, admin_actor(admin), admin["id"], reason, body.internal_note.strip(), extra=extra)
    if target == "suspended":   # hide all listings; history stays intact
        await db.products.update_many({"vendor_id": vendor_id}, {"$set": {"is_active": False}})
    await create_notification(v["user_id"], "vendor", "Vendor account update",
                              f"Your vendor account is now {target}." + (f" Reason: {reason}" if reason else ""))
    await log_audit(admin, f"vendor_{body.action}", "vendor", vendor_id, old_value={"status": v["status"]},
                    new_value={"status": target, "reason": body.reason}, request=request)
    return _public_vendor(await db.vendors.find_one({"id": vendor_id}, {"_id": 0}))


@router.get("/admin/vendor-products")
async def admin_vendor_products(status: str = "pending", admin: dict = Depends(require_admin)):
    q = {"vendor_id": {"$ne": None}}
    if status != "all":
        q["approval_status"] = status
    return await db.products.find(q, P_PUBLIC).sort("updated_at", -1).to_list(500)


class ProductDecision(BaseModel):
    action: str          # approve / reject
    reason: str = ""


@router.post("/admin/vendor-products/{product_id}/decision")
async def admin_product_decision(product_id: str, body: ProductDecision, request: Request, admin: dict = Depends(require_vendor_admin)):
    p = await db.products.find_one({"id": product_id, "vendor_id": {"$ne": None}}, P_PUBLIC)
    if not p:
        raise HTTPException(status_code=404, detail="Product not found.")
    if p.get("approval_status") != "pending":
        raise HTTPException(status_code=400, detail="Only products awaiting review can be decided.")
    if body.action == "approve" and p.get("created_on_behalf_by") == admin["id"]:
        # Batch 12: an admin who prepared a product on a vendor's behalf does not also approve it
        raise HTTPException(status_code=403, detail="You prepared this product for the vendor, so a different admin must approve it.")
    if body.action == "approve":
        v = await db.vendors.find_one({"id": p["vendor_id"]}, {"_id": 0, "status": 1, "user_id": 1})
        cur = await db.products.find_one({"id": product_id}, {"_id": 0, "archived": 1, "admin_takedown": 1})
        listable = (v or {}).get("status") in SELLING and not (cur or {}).get("archived") and not (cur or {}).get("admin_takedown")
        sets = {"approval_status": "approved", "is_active": listable, "rejection_reason": ""}
    elif body.action == "reject":
        if len(body.reason.strip()) < 5:
            raise HTTPException(status_code=400, detail="A reason is required.")
        sets = {"approval_status": "rejected", "is_active": False, "rejection_reason": body.reason.strip()}
    else:
        raise HTTPException(status_code=400, detail="Unknown action.")
    sets.update({"reviewed_by": admin["id"], "reviewed_at": now_iso(), "updated_at": now_iso()})
    upd = {"$set": sets}
    if body.action == "approve":      # the price the product goes live with starts its price history
        upd["$push"] = {"price_history": {"at": now_iso(), "by": admin["id"], "note": "approved",
                                          "from": None, "to": {k: p.get(k) for k in PRICE_FIELDS}}}
    await db.products.update_one({"id": product_id, "approval_status": "pending"}, upd)
    v = await db.vendors.find_one({"id": p["vendor_id"]}, {"_id": 0, "user_id": 1})
    if v:
        await create_notification(v["user_id"], "vendor", "Product review",
                                  f"{p['name']} was {sets['approval_status']}." + (f" Reason: {body.reason.strip()}" if body.action == "reject" else ""))
    await log_audit(admin, f"product_{sets['approval_status']}", "product", product_id, new_value={"reason": body.reason}, request=request)
    return await db.products.find_one({"id": product_id}, P_PUBLIC)


class VendorInvite(BaseModel):
    identifier: str = Field(min_length=3)   # email, mobile or HomeGenie ID of an existing account


@router.post("/admin/vendors/invite")
async def admin_vendor_invite(body: VendorInvite, request: Request, admin: dict = Depends(require_vendor_admin)):
    """RETIRED (owner decision): an existing customer, HomeGenie or admin account is NEVER converted into a vendor. Its role,
    HomeGenie status, commission eligibility, wallet and password stay exactly as they are. A vendor owner is a separate
    account created through Vendor applications / onboarding with the business's own contact number."""
    await log_audit(admin, "vendor_conversion_refused", "user", "", new_value={"identifier_given": bool(body.identifier.strip())}, request=request)
    raise HTTPException(status_code=410, detail="Existing accounts can no longer be converted into vendors. Create the vendor through "
                                                "Vendor applications or onboarding, using the business's own mobile number.")
