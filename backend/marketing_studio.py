"""Programme 08 (Workstream A) - Admin Marketing Studio: campaigns, banners, promotional messages and coupon configuration.

OWNER-APPROVED marketing rules this module enforces (Programme 08 master prompt):
  * Banners, campaigns, coupons and promotional content are admin-controlled, with PREVIEW and APPROVAL before publication.
  * Promotional messages are separate from essential service notifications (`promo` inbox, never `notifications`) and reach only
    customers who OPTED IN (`users.marketing_consent.opt_in`); nothing is e-mailed, texted or pushed.
  * Every campaign has explicit eligibility (audience, optional categories / products, minimum order), start AND end dates, and
    written refund and cancellation rules; a coupon also has total and per-customer usage limits.
  * Reporting keeps views, clicks, redemptions and attributed orders apart and labels estimates and unavailable metrics.
  * Coupons never stack unless every coupon involved explicitly allows stacking. Eligibility and the final discount are shown
    (`/promotions/quote`) before checkout.
  * Manual actions (pause, end, reject) need permission and a reason and are audited; none bypasses a financial or customer rule.

Lifecycle (persisted `status`):
    draft --submit--> in_review --approve--> approved --publish--> published <--pause/resume--> paused
      ^                  |  reject (reason)       |  withdraw                |                       |
      +------------------+------------------------+               end (reason) from approved / published / paused -> ended
Displayed `state` adds the dates: a published campaign is `scheduled` before `starts_at`, `live` inside its window and
`expired` after `ends_at` (no job is needed; every read checks the clock). Only a draft can be edited; every edit bumps `version`.
The approval is bound to the version reviewed, and every transition is a compare-and-set on (status, version), so two admins
acting at once cannot both succeed.

Maker-checker: the approver can never be the creator, the submitter or the last editor. A campaign that carries a coupon must be
approved by a finance role (super_admin or accounts_admin), because a coupon is a financial promise.

COUPONS (owner decision OD-P08-02, 2026-12-08): coupons are created, configured, approved, published, paused and ended ONLY by
authorised admin roles (above); HomeGenies and customers can never create, edit, approve or extend one. A coupon targets the
campaign's products / categories / minimum order / audience, has validity dates (the campaign's), a total and a per-customer usage
limit, and can be SINGLE-USE (founder direction 2026-12-10: once PER CUSTOMER; the total limit is set separately). Coupons never
stack unless every coupon involved allows it. Using a coupon never creates, replaces or extends a HomeGenie referral attribution
(it is not a referral signal).

FOUNDER DIRECTIONS recorded 2026-12-10 (product-alignment work order), not yet usable because checkout stays disabled:
  * HomeGenie commission on a discounted order is calculated on the price BEFORE the discount (COMMISSION_BASE_WITH_COUPON).
  * Vendor-funded schemes (proposed by a vendor, approved by an admin) are separate from admin-created coupons; an admin may not
    change a vendor's approved scheme financially without authorisation. Who funds an admin coupon is not stated (open).
  * A refunded order may give its coupon use back if the coupon's validity and usage rules still allow it (restore_after_refund,
    prepared, not called); an exchange keeps the coupon used.
  * HomeGenies may share a promotion only after an admin has published it AND explicitly allowed sharing (`homegenie_sharing`).
    A campaign with a coupon is never offered for sharing while coupons cannot be used at checkout.

CHECKOUT IS DISABLED (`COUPON_CHECKOUT_ENABLED = False`, a code constant, no setting): who funds a discount, whether commission and
vendor settlement use the price before or after it, the GST treatment and how refunds of discounted orders are allocated are not
decided (owner + tax adviser; the founder has since chosen the commission base, see above, but vendor settlement / funding of
admin coupons, the GST treatment (tax-adviser verification) and partial refunds remain open). Until they are, an order that carries a coupon is REFUSED (shop_routes.create_order), the engine
only QUOTES, and the usage ledger below (hold -> redeemed | released | expired) is ready but no order path calls it. Redemption
metrics are reported as "not available".
"""
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from pymongo.errors import DuplicateKeyError

from core import (ADMIN_ROLES, RATE_LIMITS, client_ip, db, get_current_user, log_audit, new_id, now_iso, rate_limit, require_admin)
from money import mul_pct

router = APIRouter(prefix="/api", tags=["marketing-studio"])

AUTHOR_ROLES = ("super_admin", "admin")                 # create / edit / submit / publish / pause / resume / end
APPROVER_ROLES = ("super_admin", "admin")               # approve or reject a campaign WITHOUT a coupon
COUPON_APPROVER_ROLES = ("super_admin", "accounts_admin")   # approve or reject a campaign WITH a coupon (financial promise)
STATUSES = ("draft", "in_review", "approved", "published", "paused", "ended")
AUDIENCES = ("all", "new_customers", "returning_customers")
REASON_MIN = 10
COUPON_CHECKOUT_ENABLED = False         # OD-P08-02: blocked on the financial / tax treatment. Changing it is a reviewed code change.
COMMISSION_BASE_WITH_COUPON = "pre_discount"   # founder direction 2026-12-10 (OD-P08-02 b); applies once coupon checkout exists
SHARE_ROLES = ("super_admin", "admin")          # who may allow or stop HomeGenie sharing of a published campaign
CONSENT_NOTICE = "P08-marketing-v1"
RATE_LIMITS.setdefault("promo_event_ip", (600, 3600))
RATE_LIMITS.setdefault("promo_quote_user", (120, 3600))

# Interim claims filter (P20 groundwork). The approved claims policy text is owner decision OD-M8; until then these phrases are
# refused in customer-facing campaign text: earnings / recruitment promises and health-cure / guaranteed-result claims.
BANNED = (r"\bearn\s*(?:rs\.?|₹|inr)", r"passive income", r"join my team", r"\bguarantee(?:d|s)?\b", r"\bcures?\b", r"\b100\s*%\s*result",
          r"risk[- ]free income", r"get rich")
_BANNED_RE = re.compile("|".join(BANNED), re.IGNORECASE)
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{3,19}$")


def _iso(v: Optional[str]) -> Optional[str]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Dates must be ISO date-times, e.g. 2026-12-01T09:00:00+05:30.")
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()


def _plain(v: str) -> str:
    v = (v or "").strip()
    if any(ch in v for ch in "<>"):
        raise ValueError("Text cannot contain < or >.")
    return v


class BannerIn(BaseModel):
    title: str = Field(min_length=2, max_length=80)
    subtitle: str = Field(default="", max_length=160)
    image_desktop: str
    image_mobile: str = ""
    alt: str = Field(min_length=3, max_length=125)
    link: str = Field(default="", max_length=200)

    @field_validator("title", "subtitle", "alt")
    @classmethod
    def _t(cls, v):
        return _plain(v)

    @field_validator("link")
    @classmethod
    def _link(cls, v):
        v = (v or "").strip()
        if v and (not v.startswith("/") or v.startswith("//") or any(ch in v for ch in " <>\"'")):
            raise ValueError("The link must be a page of this shop, starting with / (for example /app/products?category=Sarees).")
        return v

    @field_validator("image_desktop", "image_mobile")
    @classmethod
    def _image(cls, v):
        from validators import safe_image_refs
        v = (v or "").strip()
        return safe_image_refs([v], 1)[0] if v else ""


class MessageIn(BaseModel):
    title: str = Field(min_length=2, max_length=60)
    body: str = Field(min_length=5, max_length=300)

    @field_validator("title", "body")
    @classmethod
    def _t(cls, v):
        return _plain(v)


class CouponIn(BaseModel):
    code: str
    kind: str                                   # percent | flat
    percent: Optional[float] = None             # percent coupons: 1-90
    flat_paise: Optional[int] = None            # flat coupons: amount off, in paise
    max_discount_paise: Optional[int] = None    # required for percent coupons (a cap is always explicit)
    total_limit: int = Field(ge=1, le=1_000_000)
    per_customer_limit: int = Field(ge=1, le=100)
    stackable: bool = False                     # coupons never stack unless the campaign explicitly allows it
    single_use: bool = False                    # once per customer (founder 2026-12-10): the per-customer limit must be 1

    @field_validator("code")
    @classmethod
    def _code(cls, v):
        v = (v or "").strip().upper()
        if not CODE_RE.match(v):
            raise ValueError("A coupon code is 4-20 letters, digits or hyphens, starting with a letter or digit.")
        return v

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if v not in ("percent", "flat"):
            raise ValueError("kind must be percent or flat.")
        return v


class TermsIn(BaseModel):
    refund_rule: str = Field(min_length=REASON_MIN, max_length=500)
    cancellation_rule: str = Field(min_length=REASON_MIN, max_length=500)

    @field_validator("refund_rule", "cancellation_rule")
    @classmethod
    def _t(cls, v):
        return _plain(v)


class CampaignIn(BaseModel):
    name: str = Field(min_length=3, max_length=80)
    summary: str = Field(default="", max_length=300)
    starts_at: str
    ends_at: str
    audience: str
    categories: List[str] = Field(default=[], max_length=4)
    product_ids: List[str] = Field(default=[], max_length=50)
    min_order_paise: int = Field(default=0, ge=0, le=100_000_000)
    banner: Optional[BannerIn] = None
    message: Optional[MessageIn] = None
    coupon: Optional[CouponIn] = None
    terms: TermsIn

    @field_validator("name", "summary")
    @classmethod
    def _t(cls, v):
        return _plain(v)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _dates(cls, v):
        out = _iso(v)
        if not out:
            raise ValueError("Start and end dates are required.")
        return out

    @field_validator("audience")
    @classmethod
    def _aud(cls, v):
        if v not in AUDIENCES:
            raise ValueError(f"audience must be one of {', '.join(AUDIENCES)}.")
        return v

    @field_validator("categories")
    @classmethod
    def _cats(cls, v):
        from catalogue import PILLARS
        if any(c not in PILLARS for c in v):
            raise ValueError("Categories must be HOME GENIES pillars.")
        return list(dict.fromkeys(v))

    @field_validator("product_ids")
    @classmethod
    def _pids(cls, v):
        return list(dict.fromkeys(x.strip() for x in v if x and x.strip()))


def check_campaign(body: CampaignIn) -> None:
    """Business checks beyond field shapes. Raises 400 with a message an admin can act on."""
    if body.ends_at <= body.starts_at:
        raise HTTPException(status_code=400, detail="The end must be after the start.")
    if not (body.banner or body.message or body.coupon):
        raise HTTPException(status_code=400, detail="Add a banner, a promotional message or a coupon.")
    cp = body.coupon
    if cp:
        if cp.kind == "percent":
            if cp.percent is None or not (1 <= cp.percent <= 90):
                raise HTTPException(status_code=400, detail="A percentage coupon needs a percentage between 1 and 90.")
            if not cp.max_discount_paise or cp.max_discount_paise <= 0:
                raise HTTPException(status_code=400, detail="A percentage coupon needs a maximum discount.")
            if cp.flat_paise:
                raise HTTPException(status_code=400, detail="A percentage coupon has no flat amount.")
        else:
            if not cp.flat_paise or cp.flat_paise <= 0:
                raise HTTPException(status_code=400, detail="A flat coupon needs the amount off.")
            if cp.percent:
                raise HTTPException(status_code=400, detail="A flat coupon has no percentage.")
            if body.min_order_paise and cp.flat_paise >= body.min_order_paise:
                raise HTTPException(status_code=400, detail="The amount off must be below the minimum order value.")
        if cp.per_customer_limit > cp.total_limit:
            raise HTTPException(status_code=400, detail="The per-customer limit cannot exceed the total limit.")
        if cp.single_use and cp.per_customer_limit != 1:
            raise HTTPException(status_code=400, detail="A single-use coupon can be used once by each customer: set the per-customer limit to 1.")
    texts = [body.name, body.summary]
    if body.banner:
        texts += [body.banner.title, body.banner.subtitle, body.banner.alt]
    if body.message:
        texts += [body.message.title, body.message.body]
    hit = next((m.group(0) for t in texts if t for m in [_BANNED_RE.search(t)] if m), None)
    if hit:
        raise HTTPException(status_code=400, detail=f'Campaign text cannot make earnings, recruitment or guaranteed-result claims ("{hit}").')


async def _validate_products(ids: List[str]) -> None:
    if not ids:
        return
    from shop_routes import SHOP_VISIBLE
    found = set(await db.products.distinct("id", {**SHOP_VISIBLE, "id": {"$in": ids}}))
    bad = [i for i in ids if i not in found]
    if bad:
        raise HTTPException(status_code=400, detail=f"Only approved products on sale can be in a campaign ({len(bad)} are not).")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def display_state(c: dict, now: Optional[str] = None) -> str:
    now = now or _now()
    if c["status"] != "published":
        return c["status"]
    if c["starts_at"] > now:
        return "scheduled"
    if c["ends_at"] <= now:
        return "expired"
    return "live"


def is_live(c: dict, now: Optional[str] = None) -> bool:
    return display_state(c, now) == "live"


def _view(c: dict, now: Optional[str] = None) -> dict:
    out = {k: v for k, v in c.items() if k not in ("_id", "history")}
    out["state"] = display_state(c, now)
    out["history"] = (c.get("history") or [])[-15:]
    out["needs_finance_approval"] = bool(c.get("coupon"))
    out["homegenie_sharing"] = bool(c.get("homegenie_sharing"))
    if c.get("vendor_promotion"):
        vp = c["vendor_promotion"]
        out["funding"] = {"status": "vendor_proposal_approved", "vendor_name": vp.get("vendor_name"),
                          "vendor_funding_pct": (vp.get("approved_terms") or {}).get("vendor_funding_pct"),
                          "commission_base": COMMISSION_BASE_WITH_COUPON, "discount_applied_at_checkout": False,
                          "note": "Approved vendor proposal: these terms cannot be changed here. The discount is NOT applied at "
                                  "checkout (OD-P08-02), so the banner must not promise a price reduction."}
    if c.get("coupon"):
        # nothing about funding is guessed: OD-P08-02 (a) is open, so the screen says so instead of naming a funder
        out["funding"] = {"status": "not_decided", "commission_base": COMMISSION_BASE_WITH_COUPON,
                          "note": "Who funds this discount is not decided yet (owner + tax adviser), so the coupon cannot be used at checkout."}
    return out


def _require(user: dict, roles, what: str) -> None:
    if user.get("role") not in roles:
        raise HTTPException(status_code=403, detail=f"Your role cannot {what}.")


def _reason(text: Optional[str]) -> str:
    t = (text or "").strip()
    words = [w for w in re.split(r"\s+", t) if sum(ch.isalpha() for ch in w) >= 3]
    if len(t) < REASON_MIN or len(words) < 2:
        raise HTTPException(status_code=400, detail="Give a reason of at least 10 characters (two or more real words).")
    return t[:500]


async def _get(cid: str) -> dict:
    c = await db.marketing_campaigns.find_one({"id": cid}, {"_id": 0})
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    return c


# ------------------------------------------------------------------------------------------------------------- admin: CRUD
@router.get("/admin/marketing/campaigns")
async def list_campaigns(status: Optional[str] = None, admin: dict = Depends(require_admin)):
    q = {"status": status} if status in STATUSES else {}
    rows = await db.marketing_campaigns.find(q, {"_id": 0}).sort([("created_at", -1)]).to_list(200)
    now = _now()
    return {"campaigns": [_view(c, now) for c in rows], "statuses": list(STATUSES), "audiences": list(AUDIENCES),
            "can_author": admin.get("role") in AUTHOR_ROLES, "role": admin.get("role"),
            "redemption_enabled": COUPON_CHECKOUT_ENABLED, "redemption_note": REDEMPTION_NOTE}


@router.get("/admin/marketing/campaigns/{cid}")
async def get_campaign(cid: str, admin: dict = Depends(require_admin)):
    return _view(await _get(cid))


@router.post("/admin/marketing/campaigns")
async def create_campaign(body: CampaignIn, request: Request, admin: dict = Depends(require_admin)):
    _require(admin, AUTHOR_ROLES, "create campaigns")
    from money_guard import ensure as _guard
    await _guard("marketing")
    check_campaign(body)
    await _validate_products(body.product_ids)
    if body.banner:
        from governance_routes import validate_platform_images
        await validate_platform_images([body.banner.image_desktop, body.banner.image_mobile], request)
    now = now_iso()
    c = {"id": new_id(), **body.model_dump(), "status": "draft", "version": 1, "created_by": admin["id"], "updated_by": admin["id"],
         "submitted_by": None, "approved_by": None, "approved_version": None, "created_at": now, "updated_at": now,
         "history": [{"at": now, "by": admin["id"], "action": "created", "version": 1}]}
    await db.marketing_campaigns.insert_one(dict(c))
    await log_audit(admin, "marketing_campaign_created", "marketing_campaign", c["id"], new_value={"name": body.name}, request=request)
    return _view(c)


@router.put("/admin/marketing/campaigns/{cid}")
async def update_campaign(cid: str, body: CampaignIn, request: Request, admin: dict = Depends(require_admin)):
    _require(admin, AUTHOR_ROLES, "edit campaigns")
    c = await _get(cid)
    if c["status"] != "draft":
        raise HTTPException(status_code=409, detail="Only a draft can be edited. Withdraw it to draft first (it will need approval again).")
    check_campaign(body)
    await _validate_products(body.product_ids)
    if body.banner:
        from governance_routes import validate_platform_images
        await validate_platform_images([body.banner.image_desktop, body.banner.image_mobile], request)
    now = now_iso()
    res = await db.marketing_campaigns.update_one(
        {"id": cid, "status": "draft", "version": c["version"]},
        {"$set": {**body.model_dump(), "updated_by": admin["id"], "updated_at": now}, "$inc": {"version": 1},
         "$push": {"history": {"at": now, "by": admin["id"], "action": "edited", "version": c["version"] + 1}}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="The campaign changed while you were editing. Reload and try again.")
    await log_audit(admin, "marketing_campaign_edited", "marketing_campaign", cid, new_value={"version": c["version"] + 1}, request=request)
    return _view(await _get(cid))


# -------------------------------------------------------------------------------------------------------- admin: lifecycle
class ActionIn(BaseModel):
    action: str
    reason: Optional[str] = None
    version: Optional[int] = None       # the version the admin is looking at; a stale action is refused


# action -> (allowed from-states, target, reason required)
TRANSITIONS = {
    "submit": (("draft",), "in_review", False),
    "approve": (("in_review",), "approved", False),
    "reject": (("in_review",), "draft", True),
    "withdraw": (("in_review", "approved"), "draft", False),
    "publish": (("approved",), "published", False),
    "pause": (("published",), "paused", True),
    "resume": (("paused",), "published", False),
    "end": (("approved", "published", "paused"), "ended", True),
}


@router.post("/admin/marketing/campaigns/{cid}/action")
async def campaign_action(cid: str, body: ActionIn, request: Request, admin: dict = Depends(require_admin)):
    spec = TRANSITIONS.get(body.action)
    if not spec:
        raise HTTPException(status_code=400, detail=f"action must be one of {', '.join(TRANSITIONS)}.")
    froms, target, needs_reason = spec
    c = await _get(cid)
    if body.version is not None and body.version != c["version"]:
        raise HTTPException(status_code=409, detail="This campaign has changed since you opened it. Reload and review it again.")
    if body.action in ("approve", "reject"):
        roles = COUPON_APPROVER_ROLES if c.get("coupon") else APPROVER_ROLES
        _require(admin, roles, "approve this campaign" + (" (it has a coupon: a finance role must approve it)" if c.get("coupon") else ""))
        if admin["id"] in {c.get("created_by"), c.get("submitted_by"), c.get("updated_by")}:
            raise HTTPException(status_code=403, detail="A different administrator must review a campaign you created, edited or submitted.")
    else:
        _require(admin, AUTHOR_ROLES, f"{body.action} campaigns")
    if c["status"] not in froms:
        raise HTTPException(status_code=409, detail=f"A {c['status'].replace('_', ' ')} campaign cannot be {body.action}ed here.")
    reason = _reason(body.reason) if needs_reason else (body.reason or "").strip()[:500] or None
    now = now_iso()
    sets = {"status": target, "updated_at": now, f"{body.action}_at": now}
    unset = {}
    if body.action in ("submit", "approve", "publish"):
        stored = CampaignIn(**{k: c[k] for k in CampaignIn.model_fields if k in c})
        check_campaign(stored)
        await _validate_products(stored.product_ids)
        if body.action != "submit" and c["ends_at"] <= _now():
            raise HTTPException(status_code=409, detail="The campaign's end date has passed. Withdraw it, change the dates and submit again.")
    if body.action == "submit":
        sets["submitted_by"] = admin["id"]
    if body.action == "approve":
        from money_guard import ensure as _guard
        await _guard("marketing")                          # the coupon-code lock relies on its unique index
        sets.update({"approved_by": admin["id"], "approved_version": c["version"]})
        if c.get("coupon"):
            sets["coupon_lock"] = c["coupon"]["code"]       # unique among approved / published / paused campaigns (db index)
    if body.action == "publish":
        if c.get("approved_version") != c["version"]:
            raise HTTPException(status_code=409, detail="This version was not approved. Submit it for approval again.")
        if c.get("banner"):
            from governance_routes import validate_platform_images
            await validate_platform_images([c["banner"]["image_desktop"], c["banner"].get("image_mobile")], request)
        sets["published_by"] = admin["id"]
    if target in ("draft", "ended"):
        unset["coupon_lock"] = ""
        sets["homegenie_sharing"] = False                  # sharing must be allowed again after any re-publication
        if target == "draft":
            sets.update({"approved_by": None, "approved_version": None, "submitted_by": None})
    entry = {"at": now, "by": admin["id"], "action": body.action, "version": c["version"], **({"reason": reason} if reason else {})}
    update = {"$set": sets, "$push": {"history": entry}}
    if unset:
        update["$unset"] = unset
    try:
        res = await db.marketing_campaigns.update_one({"id": cid, "status": c["status"], "version": c["version"]}, update)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail=f"Coupon code {c['coupon']['code']} is already used by another approved or running campaign.")
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="Another administrator changed this campaign at the same time. Reload and try again.")
    await log_audit(admin, f"marketing_campaign_{body.action}", "marketing_campaign", cid, old_value={"status": c["status"]},
                    new_value={"status": target, "version": c["version"], **({"reason": reason} if reason else {})}, request=request)
    return _view(await _get(cid))


# ---------------------------------------------------------------------------------------------------------- admin: preview
class QuoteItem(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=100)
    variant_sku: Optional[str] = None


class PreviewQuoteIn(BaseModel):
    items: List[QuoteItem] = Field(min_length=1, max_length=50)
    first_order: bool = True


@router.get("/admin/marketing/campaigns/{cid}/preview")
async def preview_campaign(cid: str, admin: dict = Depends(require_admin)):
    """Exactly what customers would see (banner, message, coupon terms), whatever the campaign's status and dates."""
    c = await _get(cid)
    return {"campaign": _view(c), "banner": c.get("banner"), "message": c.get("message"), "terms": c.get("terms"),
            "coupon_terms": coupon_terms(c), "eligibility_text": eligibility_text(c),
            "message_audience": "Only signed-in customers who opted in to offers see this message, in their Offers inbox. "
                                "Nothing is e-mailed, texted or pushed.",
            "state": display_state(c)}


@router.post("/admin/marketing/campaigns/{cid}/preview-quote")
async def preview_quote(cid: str, body: PreviewQuoteIn, admin: dict = Depends(require_admin)):
    """Try the coupon against a sample cart, as if the campaign were live (status and dates are ignored and said so)."""
    c = await _get(cid)
    if not c.get("coupon"):
        raise HTTPException(status_code=400, detail="This campaign has no coupon.")
    lines = await cart_lines(body.items)
    ctx = {"first_order": body.first_order, "used_total": {}, "used_by_customer": {}, "ignore_window": True}
    out = evaluate([c], lines, ctx)
    out["note"] = "Preview: the campaign's status and dates were ignored. " + REDEMPTION_NOTE
    return out


def coupon_terms(c: dict) -> Optional[str]:
    cp = c.get("coupon")
    if not cp:
        return None
    off = f"{cp['percent']:g}% off (up to ₹{cp['max_discount_paise'] / 100:,.2f})" if cp["kind"] == "percent" else f"₹{cp['flat_paise'] / 100:,.2f} off"
    limits = (f"Single use: each customer can use it once (up to {cp['total_limit']} uses in total)." if cp.get("single_use") else
              f"Limited to {cp['total_limit']} uses in total and {cp['per_customer_limit']} per customer.")
    return (f"{cp['code']}: {off}. {limits} "
            + ("Can be combined with other coupons that allow combining." if cp.get("stackable") else "Cannot be combined with other coupons."))


def eligibility_text(c: dict) -> str:
    who = {"all": "All customers", "new_customers": "Customers placing their first order",
           "returning_customers": "Customers who have ordered before"}[c["audience"]]
    parts = [who]
    if c.get("categories"):
        parts.append("on " + ", ".join(c["categories"]))
    if c.get("product_ids"):
        parts.append(f"on {len(c['product_ids'])} selected product(s)")
    if c.get("min_order_paise"):
        parts.append(f"with an order of at least ₹{c['min_order_paise'] / 100:,.2f}")
    from homegenie_metrics import IST
    fmt = lambda v: datetime.fromisoformat(v).astimezone(IST).strftime("%d %b %Y, %I:%M %p")      # noqa: E731
    return ", ".join(parts) + f". From {fmt(c['starts_at'])} to {fmt(c['ends_at'])} (India time)."


# ------------------------------------------------------------------------------------------------------------ coupon engine
REDEMPTION_NOTE = ("Coupons cannot be used at checkout yet: who funds a discount and how it affects commission, GST, vendor "
                   "settlement and refunds is waiting for the owner and the tax adviser (OD-P08-02).")
REASONS = {
    "not_found": "This code does not exist or is not running.",
    "not_active": "This offer is not running right now.",
    "audience": "This offer is for a different group of customers.",
    "no_eligible_items": "None of the items in the cart are included in this offer.",
    "below_minimum": "The order is below this offer's minimum value.",
    "limit_reached": "This offer has been fully used.",
    "customer_limit_reached": "You have already used this offer the maximum number of times.",
    "does_not_stack": "This coupon cannot be combined with the other coupon(s).",
    "duplicate": "This code was entered twice.",
}


async def cart_lines(items: List[QuoteItem]) -> list:
    """Price the cart exactly as order creation does (GST-inclusive shelf price, variant price), without reserving anything."""
    from shop_routes import SHOP_VISIBLE
    from money import to_paise
    ids = [it.product_id for it in items]
    products = {p["id"]: p for p in await db.products.find({**SHOP_VISIBLE, "id": {"$in": ids}}, {"_id": 0}).to_list(len(ids))}
    lines = []
    for it in items:
        p = products.get(it.product_id)
        if not p:
            raise HTTPException(status_code=400, detail="A product in the cart is unavailable.")
        sell = p["selling_price"]
        if p.get("variants") and it.variant_sku:
            var = next((x for x in p["variants"] if x["sku"] == it.variant_sku.strip().upper()), None)
            if var:
                sell = var.get("price") or sell
        lines.append({"product_id": p["id"], "name": p["name"], "category": p.get("category"), "quantity": it.quantity,
                      "line_paise": to_paise(sell) * it.quantity})
    return lines


def evaluate(campaigns: list, lines: list, ctx: dict) -> dict:
    """Pure coupon evaluation, applied in the order given.

    Each coupon's discount is computed on what is still payable for ITS eligible items (after earlier coupons), and spread over
    those items, so combined discounts can never exceed what the customer pays. A coupon is refused, with a reason, when the
    campaign is not live (unless ctx.ignore_window), the customer is outside the audience, no item is eligible, the cart is below
    the minimum, a usage limit is reached, or stacking is not allowed by every coupon involved."""
    remaining = [ln["line_paise"] for ln in lines]
    items_total = sum(remaining)
    accepted, results = [], []
    now = _now()
    seen = set()
    for c in campaigns:
        cp = c["coupon"]
        res = {"code": cp["code"], "campaign_id": c["id"], "eligible": False, "discount_paise": 0}
        reason = None
        if cp["code"] in seen:
            reason = "duplicate"
        seen.add(cp["code"])
        if not reason and not ctx.get("ignore_window") and not is_live(c, now):
            reason = "not_active"
        if not reason and c["audience"] == "new_customers" and not ctx.get("first_order"):
            reason = "audience"
        if not reason and c["audience"] == "returning_customers" and ctx.get("first_order"):
            reason = "audience"
        idx = [i for i, ln in enumerate(lines)
               if (not c.get("product_ids") or ln["product_id"] in c["product_ids"])
               and (not c.get("categories") or ln.get("category") in c["categories"])]
        base = sum(remaining[i] for i in idx)
        if not reason and (not idx or base <= 0):
            reason = "no_eligible_items"
        if not reason and items_total < (c.get("min_order_paise") or 0):
            reason = "below_minimum"
        if not reason and (ctx.get("used_total") or {}).get(c["id"], 0) >= cp["total_limit"]:
            reason = "limit_reached"
        if not reason and (ctx.get("used_by_customer") or {}).get(c["id"], 0) >= cp["per_customer_limit"]:
            reason = "customer_limit_reached"
        if not reason and accepted and (not cp.get("stackable") or not all(a["coupon"].get("stackable") for a in accepted)):
            reason = "does_not_stack"
        if reason:
            res.update({"reason": reason, "reason_text": REASONS[reason]})
            results.append(res)
            continue
        disc = min(mul_pct(base, cp["percent"]), cp["max_discount_paise"]) if cp["kind"] == "percent" else min(cp["flat_paise"], base)
        left = disc
        for n, i in enumerate(idx):                       # spread over the eligible items, the last takes the rounding remainder
            share = left if n == len(idx) - 1 else min(remaining[i], disc * remaining[i] // base)
            share = min(share, remaining[i])
            remaining[i] -= share
            left -= share
        applied = disc - left
        res.update({"eligible": True, "discount_paise": applied})
        accepted.append(c)
        results.append(res)
    discount = items_total - sum(remaining)
    return {"items_total_paise": items_total, "discount_paise": discount, "final_paise": items_total - discount,
            "coupons": results, "redemption_enabled": COUPON_CHECKOUT_ENABLED, "redemption_note": REDEMPTION_NOTE,
            "lines": [{**ln, "discount_paise": ln["line_paise"] - remaining[i], "final_paise": remaining[i]} for i, ln in enumerate(lines)]}


async def usage_counts(campaign_ids: list, customer_id: Optional[str]) -> tuple:
    """Uses counted against the limits: redeemed + currently held (expired holds are returned first)."""
    total, mine = {}, {}
    for cid in campaign_ids:
        await sweep_expired_holds(cid)
        u = await db.coupon_usage.find_one({"_id": cid}, {"used": 1}) or {}
        total[cid] = int(u.get("used") or 0)
        if customer_id:
            m = await db.coupon_usage.find_one({"_id": f"{cid}:customer:{customer_id}"}, {"used": 1}) or {}
            mine[cid] = int(m.get("used") or 0)
    return total, mine


# ---------------------------------------------------------------------------------------------------------- usage ledger
# READY, NOT CALLED by any order path while COUPON_CHECKOUT_ENABLED is False (OD-P08-02). Lifecycle of one (campaign, order):
#     held --confirm (order paid / completed)--> redeemed          (the only state that USES the coupon)
#     held --release (order cancelled / failed)--> released        (slot given back)
#     held --hold expires (abandoned checkout)--> expired          (slot given back by the next sweep)
# A hold keeps a slot for HOLD_MINUTES so concurrent checkouts cannot oversubscribe a limit, but viewing, quoting, entering a
# code or abandoning a checkout never consumes the coupon. Both limits are counters taken with a conditional increment (per
# customer first, then total) and every state change is a compare-and-set on the record, so each slot is given back exactly once.
# A REDEEMED coupon is given back only by restore_after_refund (founder direction 2026-12-10), never by release / sweep.
def _hold_minutes() -> int:
    from stock import PENDING_ONLINE_TTL_MINUTES, PAYMENT_IN_PROGRESS_GRACE_MINUTES
    return PENDING_ONLINE_TTL_MINUTES + PAYMENT_IN_PROGRESS_GRACE_MINUTES        # as long as an unpaid order can keep its stock


async def _take(key: str, limit: int) -> bool:
    await db.coupon_usage.update_one({"_id": key}, {"$setOnInsert": {"used": 0}}, upsert=True)
    got = await db.coupon_usage.update_one({"_id": key, "used": {"$lt": limit}}, {"$inc": {"used": 1}})
    return got.modified_count == 1


async def _give_back(key: str) -> None:
    await db.coupon_usage.update_one({"_id": key, "used": {"$gt": 0}}, {"$inc": {"used": -1}})


async def _take_both(campaign: dict, customer_id: str) -> Optional[str]:
    cp, cid = campaign["coupon"], campaign["id"]
    mine = f"{cid}:customer:{customer_id}"
    if not await _take(mine, cp["per_customer_limit"]):
        return "customer_limit_reached"
    if not await _take(cid, cp["total_limit"]):
        await _give_back(mine)
        return "limit_reached"
    return None


async def _return_both(campaign_id: str, customer_id: str) -> None:
    await _give_back(campaign_id)
    await _give_back(f"{campaign_id}:customer:{customer_id}")


async def sweep_expired_holds(campaign_id: str, now: Optional[datetime] = None, limit: int = 500) -> int:
    """Give back the slots of abandoned holds. Each record moves held -> expired once (compare-and-set), so a slot is never
    returned twice even when sweeps, confirmations and releases run at the same time."""
    now_s = (now or datetime.now(timezone.utc)).isoformat()
    n = 0
    async for r in db.coupon_redemptions.find({"campaign_id": campaign_id, "status": "held", "hold_expires_at": {"$lte": now_s}},
                                              {"_id": 1, "customer_id": 1}).limit(limit):
        res = await db.coupon_redemptions.update_one({"_id": r["_id"], "status": "held"},
                                                     {"$set": {"status": "expired", "ended_at": now_s}})
        if res.modified_count == 1:
            await _return_both(campaign_id, r["customer_id"])
            n += 1
    return n


async def hold_redemption(campaign: dict, customer_id: str, order_id: str, now: Optional[datetime] = None) -> str:
    """Keep one use of the coupon for this order while it is being paid. Idempotent per (campaign, order): a retry returns the
    same answer without taking a second slot. Returns held | redeemed | limit_reached | customer_limit_reached."""
    now = now or datetime.now(timezone.utc)
    cid = campaign["id"]
    key = f"{cid}:{order_id}"
    await sweep_expired_holds(cid, now)
    existing = await db.coupon_redemptions.find_one({"_id": key}, {"status": 1})
    if existing and existing["status"] in ("held", "redeemed"):
        return existing["status"]
    refused = await _take_both(campaign, customer_id)
    if refused:
        return refused
    sets = {"status": "held", "held_at": now.isoformat(), "hold_expires_at": (now + timedelta(minutes=_hold_minutes())).isoformat()}
    try:
        if existing:      # released or expired earlier: hold the same record again
            ok = await db.coupon_redemptions.update_one({"_id": key, "status": existing["status"]}, {"$set": sets})
            if ok.modified_count != 1:
                raise DuplicateKeyError("concurrent re-hold")
        else:
            await db.coupon_redemptions.insert_one({"_id": key, "campaign_id": cid, "customer_id": customer_id, "order_id": order_id,
                                                    **sets})
    except DuplicateKeyError:          # a concurrent retry of the same order recorded it: give our slots back
        await _return_both(cid, customer_id)
        again = await db.coupon_redemptions.find_one({"_id": key}, {"status": 1})
        return again["status"] if again and again["status"] in ("held", "redeemed") else "limit_reached"
    return "held"


async def confirm_redemption(campaign: dict, order_id: str, now: Optional[datetime] = None) -> str:
    """The order completed successfully: the held use becomes a redemption. Idempotent. If the hold had already lapsed (its slot
    was given back), a slot is taken again only if one is still free. Returns redeemed | not_held | limit_reached |
    customer_limit_reached."""
    now_s = (now or datetime.now(timezone.utc)).isoformat()
    key = f"{campaign['id']}:{order_id}"
    rec = await db.coupon_redemptions.find_one({"_id": key}, {"_id": 0})
    if not rec:
        return "not_held"
    if rec["status"] == "redeemed":
        return "redeemed"
    if rec["status"] == "held":
        res = await db.coupon_redemptions.update_one({"_id": key, "status": "held"}, {"$set": {"status": "redeemed", "redeemed_at": now_s}})
        if res.modified_count == 1:
            return "redeemed"
        return await confirm_redemption(campaign, order_id, now)          # a sweep / release won the race: decide again
    refused = await _take_both(campaign, rec["customer_id"])              # released / expired: only if a slot is still free
    if refused:
        return refused
    res = await db.coupon_redemptions.update_one({"_id": key, "status": rec["status"]},
                                                 {"$set": {"status": "redeemed", "redeemed_at": now_s, "late_confirm": True}})
    if res.modified_count != 1:
        await _return_both(campaign["id"], rec["customer_id"])
        return await confirm_redemption(campaign, order_id, now)
    return "redeemed"


async def release_redemption(campaign_id: str, order_id: str, why: str) -> bool:
    """The order did not complete (cancelled / payment failed): give the held use back exactly once. Idempotent. A REDEEMED use
    is never released here (OD-P08-02 decides what a refund does to a used coupon)."""
    key = f"{campaign_id}:{order_id}"
    res = await db.coupon_redemptions.update_one({"_id": key, "status": "held"},
                                                 {"$set": {"status": "released", "ended_at": now_iso(), "release_reason": why}})
    if res.modified_count != 1:
        return False
    rec = await db.coupon_redemptions.find_one({"_id": key}, {"customer_id": 1})
    await _return_both(campaign_id, rec["customer_id"])
    return True


async def restore_after_refund(campaign_id: str, order_id: str, why: str) -> bool:
    """Founder direction 2026-12-10 (OD-P08-02 e): when an order that USED a coupon is FULLY refunded or cancelled after completion,
    its use is given back, so the customer may use the coupon again while the coupon's own validity dates and limits allow it
    (every new use is checked again by hold_redemption). An exchange is not a refund and keeps the coupon used. What a PARTIAL
    refund does is not decided, so the caller must not call this for one. Idempotent: redeemed -> restored exactly once.
    PREPARED, NOT CALLED while COUPON_CHECKOUT_ENABLED is False."""
    key = f"{campaign_id}:{order_id}"
    res = await db.coupon_redemptions.update_one({"_id": key, "status": "redeemed"},
                                                 {"$set": {"status": "restored", "restored_at": now_iso(), "restore_reason": why}})
    if res.modified_count != 1:
        return False
    rec = await db.coupon_redemptions.find_one({"_id": key}, {"customer_id": 1})
    await _return_both(campaign_id, rec["customer_id"])
    return True


# ---------------------------------------------------------------------------------------------- HomeGenie sharing (admin)
class SharingIn(BaseModel):
    enabled: bool
    reason: Optional[str] = None
    version: Optional[int] = None


@router.post("/admin/marketing/campaigns/{cid}/sharing")
async def set_sharing(cid: str, body: SharingIn, request: Request, admin: dict = Depends(require_admin)):
    """Founder direction 2026-12-10: HomeGenies may share a promotion only after an admin has PUBLISHED it and explicitly allowed
    sharing. Allowing needs a reason and is audited; stopping is always possible. A coupon campaign cannot be opened for sharing
    while coupons cannot be used at checkout (it would advertise a discount nobody can get)."""
    _require(admin, SHARE_ROLES, "change HomeGenie sharing")
    c = await _get(cid)
    if body.version is not None and body.version != c["version"]:
        raise HTTPException(status_code=409, detail="This campaign has changed since you opened it. Reload and review it again.")
    reason = _reason(body.reason) if body.enabled else ((body.reason or "").strip()[:500] or None)
    if body.enabled:
        if c["status"] not in ("published", "paused"):
            raise HTTPException(status_code=409, detail="Publish the campaign before allowing HomeGenies to share it.")
        if c.get("coupon") and not COUPON_CHECKOUT_ENABLED:
            raise HTTPException(status_code=409, detail="This campaign has a coupon, and coupons cannot be used at checkout yet, so "
                                                        "HomeGenies cannot share it. " + REDEMPTION_NOTE)
    if bool(c.get("homegenie_sharing")) == body.enabled:
        return _view(c)
    now = now_iso()
    action = "allow_sharing" if body.enabled else "stop_sharing"
    entry = {"at": now, "by": admin["id"], "action": action, "version": c["version"], **({"reason": reason} if reason else {})}
    filt = {"id": cid, "status": c["status"], "version": c["version"]}
    if body.enabled:
        filt["status"] = {"$in": ["published", "paused"]}
    res = await db.marketing_campaigns.update_one(filt, {"$set": {"homegenie_sharing": body.enabled, "updated_at": now,
                                                                  "sharing_changed_by": admin["id"]}, "$push": {"history": entry}})
    if res.modified_count != 1:
        raise HTTPException(status_code=409, detail="Another administrator changed this campaign at the same time. Reload and try again.")
    await log_audit(admin, f"marketing_campaign_{action}", "marketing_campaign", cid, old_value={"homegenie_sharing": bool(c.get("homegenie_sharing"))},
                    new_value={"homegenie_sharing": body.enabled, **({"reason": reason} if reason else {})}, request=request)
    return _view(await _get(cid))


# ------------------------------------------------------------------------------------------ HomeGenie sharing (HomeGenies)
@router.get("/homegenie/promotions")
async def shareable_promotions(user: dict = Depends(get_current_user)):
    """Live promotions an admin has allowed HomeGenies to share. Only an ACTIVE HomeGenie gets any (the server decides). A coupon
    campaign is never listed while coupons cannot be used at checkout. Sharing a promotion link attributes exactly like any other
    HomeGenie link (the server checks it: homegenie_sharing.ref_visit); it changes no commission rule and promises no discount."""
    from commission import is_commission_eligible
    if not is_commission_eligible(user):
        return {"items": [], "can_share": False, "note": "Promotions can be shared once your HomeGenie account is active."}
    now = _now()
    rows = await db.marketing_campaigns.find({"status": "published", "homegenie_sharing": True, "starts_at": {"$lte": now},
                                              "ends_at": {"$gt": now}}, {"_id": 0}).sort("ends_at", 1).to_list(50)
    withheld = sum(1 for c in rows if c.get("coupon") and not COUPON_CHECKOUT_ENABLED)
    items = []
    for c in rows:
        if c.get("coupon") and not COUPON_CHECKOUT_ENABLED:
            continue
        b = c.get("banner") or {}
        items.append({"id": c["id"], "name": c["name"], "summary": c.get("summary") or "", "ends_at": c["ends_at"],
                      "title": b.get("title") or (c.get("message") or {}).get("title") or c["name"],
                      "subtitle": b.get("subtitle") or "", "image": b.get("image_mobile") or b.get("image_desktop") or "",
                      "path": b.get("link") or "/app/products", "eligibility": eligibility_text(c)})
    return {"items": items, "can_share": True, "coupons_withheld": withheld,
            "note": "Share these only with people who want to hear from you. A promotion link counts like your product links: "
                    "orders follow the same 15-day first-link rule and the usual commission rules."}


# ---------------------------------------------------------------------------------------------------------------- customers
class QuoteIn(BaseModel):
    items: List[QuoteItem] = Field(min_length=1, max_length=50)
    codes: List[str] = Field(min_length=1, max_length=5)


@router.post("/promotions/quote")
async def customer_quote(body: QuoteIn, user: dict = Depends(get_current_user)):
    """Eligibility and the final discount for the codes, BEFORE checkout. Nothing is held, used or applied, and the answer says
    the coupon cannot be used at checkout yet (`redemption_enabled` false, REDEMPTION_NOTE). A paused coupon is "not running"."""
    await rate_limit("promo_quote_user", user["id"])
    codes = [c.strip().upper() for c in body.codes if c and c.strip()]
    rows = {c["coupon"]["code"]: c for c in await db.marketing_campaigns.find(
        {"coupon.code": {"$in": codes}, "status": {"$in": ["published", "paused"]}}, {"_id": 0}).to_list(20)}
    lines = await cart_lines(body.items)
    first = await db.orders.count_documents({"user_id": user["id"], "status": {"$ne": "cancelled"}}) == 0
    found = [rows[c] for c in codes if c in rows]
    total, mine = await usage_counts([c["id"] for c in found], user["id"])
    out = evaluate(found, lines, {"first_order": first, "used_total": total, "used_by_customer": mine})
    by_code = {r["code"]: r for r in out["coupons"]}
    out["coupons"] = [by_code.get(c) or {"code": c, "eligible": False, "discount_paise": 0, "reason": "not_found",
                                          "reason_text": REASONS["not_found"]} for c in dict.fromkeys(codes)]
    for r in out["coupons"]:
        c = rows.get(r["code"])
        if c:
            r["terms"] = {"coupon": coupon_terms(c), "eligibility": eligibility_text(c), **c["terms"]}
    return out


@router.get("/promotions/live")
async def live_banners():
    """Banners of live campaigns, for the shop home. Public content only (no coupon codes, no limits, no internal fields)."""
    now = _now()
    rows = await db.marketing_campaigns.find({"status": "published", "starts_at": {"$lte": now}, "ends_at": {"$gt": now},
                                              "banner": {"$ne": None}}, {"_id": 0, "id": 1, "banner": 1, "ends_at": 1}).sort(
        [("starts_at", -1)]).to_list(5)
    return {"banners": [{"campaign_id": c["id"], **c["banner"]} for c in rows]}


@router.get("/promotions/for-product/{product_id}")
async def offers_for_product(product_id: str):
    """Published customer offers that apply to one product (owner work order 2026-12-11: a customer - including one who arrived
    through a HomeGenie link - sees the offers running on the website). Live campaigns that name this product, or its category,
    or that target the whole shop. Public content only. Campaigns carrying a COUPON are left out: coupon checkout is disabled
    (OD-P08-02), so no coupon may be presented as usable. No discount is applied by this endpoint or at checkout."""
    from shop_routes import SHOP_VISIBLE
    p = await db.products.find_one({"id": product_id, **SHOP_VISIBLE}, {"_id": 0, "id": 1, "category": 1})
    if not p:
        raise HTTPException(status_code=404, detail="Product not found.")
    now = _now()
    rows = await db.marketing_campaigns.find(
        {"status": "published", "starts_at": {"$lte": now}, "ends_at": {"$gt": now}, "coupon": None,
         "$or": [{"product_ids": p["id"]}, {"categories": p.get("category")},
                 {"$and": [{"product_ids": {"$in": [None, []]}}, {"categories": {"$in": [None, []]}}]}]},
        {"_id": 0, "id": 1, "name": 1, "summary": 1, "banner": 1, "ends_at": 1, "min_order_paise": 1, "audience": 1}
    ).sort([("starts_at", -1)]).to_list(5)
    return {"offers": [{"campaign_id": c["id"], "title": (c.get("banner") or {}).get("title") or c["name"],
                        "summary": c.get("summary") or (c.get("banner") or {}).get("subtitle") or "", "ends_at": c["ends_at"],
                        "min_order_paise": c.get("min_order_paise") or 0, "audience": c.get("audience")} for c in rows],
            "note": "Offers are informational. No discount is applied at checkout yet."}


class EventIn(BaseModel):
    kind: str            # view | click
    visitor: str = Field(min_length=8, max_length=64)


@router.post("/promotions/{cid}/event")
async def promo_event(cid: str, body: EventIn, request: Request):
    """First-party banner view / click, de-duplicated per browser per day. The browser's random visitor id is hashed with the
    day, so no IP address, account or device identifier is stored. Views are reported as estimates (counted by the browser)."""
    if body.kind not in ("view", "click"):
        raise HTTPException(status_code=400, detail="kind must be view or click.")
    await rate_limit("promo_event_ip", client_ip(request))
    ua = (request.headers.get("user-agent") or "").lower()
    if any(b in ua for b in ("bot", "crawler", "spider", "preview", "facebookexternalhit")):
        return {"recorded": False}
    c = await db.marketing_campaigns.find_one({"id": cid}, {"_id": 0, "status": 1, "starts_at": 1, "ends_at": 1})
    if not c or not is_live(c):
        return {"recorded": False}
    from homegenie_metrics import ist_day
    day = ist_day(now_iso())
    h = hashlib.sha256(f"{os.environ.get('JWT_SECRET', '')}|{day}|{body.visitor}".encode()).hexdigest()[:32]
    key = f"{cid}:{body.kind}:{day}:{h}"
    await db.campaign_events.update_one({"_id": key}, {"$setOnInsert": {"campaign_id": cid, "kind": body.kind, "ist_day": day,
                                                                       "at": datetime.now(timezone.utc)}}, upsert=True)
    return {"recorded": True}


async def campaign_ref_for_order(ref: Optional[str]) -> Optional[str]:
    """The campaign a customer last clicked in this browser, if it is live now. Reporting only: no money depends on it."""
    ref = (ref or "").strip()
    if not ref or len(ref) > 64:
        return None
    c = await db.marketing_campaigns.find_one({"id": ref}, {"_id": 0, "id": 1, "status": 1, "starts_at": 1, "ends_at": 1})
    return c["id"] if c and is_live(c) else None


@router.get("/admin/marketing/campaigns/{cid}/performance")
async def campaign_performance(cid: str, admin: dict = Depends(require_admin)):
    c = await _get(cid)
    views = await db.campaign_events.count_documents({"campaign_id": cid, "kind": "view"})
    clicks = await db.campaign_events.count_documents({"campaign_id": cid, "kind": "click"})
    placed = paid = 0
    value = 0
    async for o in db.orders.find({"marketing.campaign_id": cid}, {"_id": 0, "payment_status": 1, "status": 1, "items_total_paise": 1}):
        placed += 1
        if o.get("payment_status") in ("paid", "partially_refunded") and o.get("status") != "cancelled":
            paid += 1
            value += int(o.get("items_total_paise") or 0)
    return {"campaign_id": cid, "state": display_state(c), "metrics": [
        {"key": "views", "label": "Banner views", "value": views, "quality": "estimate",
         "note": "Counted by the customer's browser when the banner is shown, once per browser per day. Ad blockers, private "
                 "browsing and cleared storage make this an estimate."},
        {"key": "clicks", "label": "Banner clicks", "value": clicks, "quality": "measured",
         "note": "Recorded by HOME GENIES when the banner is tapped, once per browser per day."},
        {"key": "redemptions", "label": "Coupon redemptions", "value": None, "quality": "unavailable",
         "note": REDEMPTION_NOTE if c.get("coupon") else "This campaign has no coupon."},
        {"key": "attributed_orders", "label": "Attributed orders (placed)", "value": placed, "quality": "attributed",
         "note": "Orders placed in the same browser within 7 days of tapping the banner, while the campaign was live. "
                 "Attribution is not proof that the campaign caused the order."},
        {"key": "attributed_paid_orders", "label": "Attributed orders (paid, not cancelled)", "value": paid, "quality": "attributed",
         "note": "Of those, the orders that are paid and not cancelled."},
        {"key": "attributed_value_paise", "label": "Goods value of paid attributed orders", "value": value, "quality": "attributed",
         "note": "GST-inclusive goods value, without the COD fee. Refunds are not subtracted here."},
    ]}


# ------------------------------------------------------------------------------------------------------- marketing consent
class ConsentIn(BaseModel):
    opt_in: bool


@router.get("/me/marketing-consent")
async def get_consent(user: dict = Depends(get_current_user)):
    mc = user.get("marketing_consent") or {}
    return {"opt_in": bool(mc.get("opt_in")), "updated_at": mc.get("updated_at"), "notice_version": CONSENT_NOTICE,
            "notice": "Offers are shown only in your Offers inbox in this app. Order, payment, delivery and account messages are "
                      "always sent, whatever you choose here. You can change this at any time."}


@router.put("/me/marketing-consent")
async def set_consent(body: ConsentIn, request: Request, user: dict = Depends(get_current_user)):
    now = now_iso()
    rec = {"opt_in": body.opt_in, "updated_at": now, "notice_version": CONSENT_NOTICE, "source": "profile"}
    await db.users.update_one({"id": user["id"]}, {"$set": {"marketing_consent": rec}})
    await db.marketing_consents.insert_one({"id": new_id(), "subject_user_id": user["id"], "purpose": "in_app_offers",
                                            "granted": body.opt_in, "notice_version": CONSENT_NOTICE, "at": now, "source": "profile"})
    await log_audit(user, "marketing_consent_" + ("granted" if body.opt_in else "withdrawn"), "user", user["id"], request=request)
    return {"opt_in": body.opt_in, "updated_at": now}


@router.get("/promotions/inbox")
async def promo_inbox(user: dict = Depends(get_current_user)):
    """Promotional messages of live campaigns, ONLY for customers who opted in. Kept apart from service notifications."""
    if not (user.get("marketing_consent") or {}).get("opt_in"):
        return {"opted_in": False, "messages": []}
    now = _now()
    first = await db.orders.count_documents({"user_id": user["id"], "status": {"$ne": "cancelled"}}) == 0
    rows = await db.marketing_campaigns.find({"status": "published", "starts_at": {"$lte": now}, "ends_at": {"$gt": now},
                                              "message": {"$ne": None}}, {"_id": 0}).sort([("starts_at", -1)]).to_list(20)
    out = []
    for c in rows:
        if (c["audience"] == "new_customers" and not first) or (c["audience"] == "returning_customers" and first):
            continue
        out.append({"campaign_id": c["id"], **c["message"], "ends_at": c["ends_at"], "link": (c.get("banner") or {}).get("link") or "",
                    "terms": {**c["terms"], "eligibility": eligibility_text(c)}})
    return {"opted_in": True, "messages": out}


def roles_summary() -> dict:
    return {"author": list(AUTHOR_ROLES), "approve": list(APPROVER_ROLES), "approve_with_coupon": list(COUPON_APPROVER_ROLES),
            "read": sorted(ADMIN_ROLES)}
