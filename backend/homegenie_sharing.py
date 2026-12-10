"""Programme 08 (Workstream B) - HomeGenie product sharing and earnings: eligible catalogue, one tracked link per HomeGenie and
product, first-party visit tracking, sale attribution and the earnings view.

PRODUCT-SALE ATTRIBUTION ONLY. Links point at products; registration (sponsor) links are a separate thing (Referral page) and never
earn. Commission is computed ONLY by the existing engine (`commission.py`, owner-approved 30 / 10 / 5 on the pre-GST value, PENDING
when the order is paid, released after the return window, reversed on refunds, never on own purchases, only to green
distributors). Nothing in this module credits, reverses or pays money.

ATTRIBUTION RULE (owner decision OD-P08-01, approved 2026-12-08; it replaces the former "last valid link, 30 days, one order"):
  * The FIRST valid HomeGenie referral wins. A valid referral is a tracked product link (/s/<code>) or a legacy ?ref=HG... link of
    a HomeGenie who is active (distributor, green) when the customer opens it, and who is not the customer.
  * It holds for exactly ATTRIBUTION_WINDOW (15 days) from the moment the customer opened the link. Orders PLACED inside that
    window are attributed to that HomeGenie and earn only through the existing commission engine; orders placed later are not
    attributed by it. The customer can always browse, register and buy; the window governs commission eligibility only.
  * A later link from anyone never replaces it while it holds, and opening a link again does not extend it.
  * On sign-in (or at the first order) it is saved to the customer's account (`customer_attributions`, one ACTIVE record per
    customer, unique index), so it also works in later sessions and on other devices. Saving it NEVER moves the window: the
    record keeps the original click time.
  * If the HomeGenie becomes inactive or ineligible, the attribution does not pass to anyone else: orders in the window earn
    nothing. Self-referral never creates a record. After the window ends, the customer is unattributed until they open a valid
    link again (a link opened DURING the earlier window does not count later: it was a "later link").

When was the link opened? The browser cannot be trusted with time, so the server issues a SIGNED REFERRAL TOKEN when a valid link
is opened (`/marketing/visit/{code}`, `/marketing/ref-visit`): the code (or legacy ref) and the server's own clock, HMAC-signed
with a key derived from JWT_SECRET. The browser keeps the first token (frontend/src/lib/sellerRef.js) and presents it at sign-in
(`/attribution/claim`) and at order time. A bare code without a token (old clients, hand-made requests) attributes nothing,
because its click time is unknown and guessing it could pay commission outside the window. Rotating JWT_SECRET invalidates tokens
that were not yet saved to an account (those customers must open a link again); saved attributions are unaffected.

PRIVACY. Visits store no IP address, account, device id or user agent: a random browser id is hashed with the day (approximate
unique visitors per day). The HomeGenie sees counts, order states and money only - never a customer's name, mobile or e-mail.

DEMO. Optional demo catalogue items live in their OWN collection (`marketing_demo_products`), never in `products`, so they can
never be ordered, settled or earn commission. They are listed only when `MARKETING_DEMO_CATALOGUE=1` AND there is no real eligible
product; links for them are previews that resolve to nothing. Seed/cleanup: `scripts/marketing_demo.py` (isolated test DB only).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from core import RATE_LIMITS, client_ip, db, get_current_user, get_settings, log_audit, new_id, now_iso, rate_limit, require_admin

router = APIRouter(prefix="/api", tags=["homegenie-sharing"])

# The rule in force (OD-P08-01). Changing it is an owner decision and a reviewed code change; there is no runtime toggle.
ATTRIBUTION_WINDOW = timedelta(days=15)
ATTRIBUTION_MODEL = "first_valid"
DECISION = "OD-P08-01 (owner, 2026-12-08): the first valid HomeGenie link wins for 15 days from when it was opened"
TOKEN_VERSION = 1
CLOCK_SKEW = timedelta(minutes=5)          # a token "from the future" beyond this is refused

CODE_ALPHABET = string.ascii_letters + string.digits
CODE_LEN = 10
RATE_LIMITS.setdefault("hg_visit_ip", (600, 3600))
RATE_LIMITS.setdefault("hg_link_user", (120, 3600))
RATE_LIMITS.setdefault("hg_claim_user", (60, 3600))
BOT_MARKS = ("bot", "crawler", "spider", "preview", "facebookexternalhit", "whatsapp", "slurp", "headlesschrome")


def _ts(dt: datetime) -> str:
    """Fixed-width UTC timestamp (always with microseconds), so stored values compare correctly as strings."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _token_key() -> bytes:
    from core import JWT_SECRET
    return hashlib.sha256(f"hg-referral-token-v{TOKEN_VERSION}|{JWT_SECRET}".encode()).digest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def issue_token(*, code: Optional[str] = None, ref: Optional[str] = None, at: Optional[datetime] = None) -> str:
    """A signed referral token: which link was opened and WHEN (server clock, whole seconds). Exactly one of code / ref."""
    if bool(code) == bool(ref):
        raise ValueError("a referral token names exactly one link")
    at = at or _now_dt()
    body = {"v": TOKEN_VERSION, "t": int(at.timestamp()), **({"c": code} if code else {"r": ref})}
    raw = _b64(json.dumps(body, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(_token_key(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{raw}.{sig}"


def read_token(token: Optional[str]) -> Optional[dict]:
    """{"code" | "ref", "at"} for an authentic, well-formed token, else None. Never raises on bad input."""
    try:
        raw, sig = (token or "").strip().split(".")
        good = hmac.new(_token_key(), raw.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, good):
            return None
        body = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        t = body.get("t")
        if body.get("v") != TOKEN_VERSION or not isinstance(t, int) or isinstance(t, bool):
            return None
        at = datetime.fromtimestamp(t, tz=timezone.utc)
        if is_code(body.get("c")) and "r" not in body:
            return {"code": body["c"], "at": at}
        if is_ref(body.get("r")) and "c" not in body:
            return {"ref": body["r"], "at": at}
    except Exception:
        return None
    return None


def is_ref(v: Optional[str]) -> bool:
    """A legacy share code (a member id; the browser only sends HG + digits). Looked up by exact match, never as a pattern."""
    return isinstance(v, str) and 3 <= len(v) <= 16 and v.isascii() and v.isalnum() and v == v.upper()


def is_code(v: Optional[str]) -> bool:
    return isinstance(v, str) and len(v) == CODE_LEN and all(ch in CODE_ALPHABET for ch in v)


def _eligible(u: Optional[dict]) -> bool:
    from commission import is_commission_eligible
    return is_commission_eligible(u)


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------------------------------- catalogue
def _earning_estimate(p: dict, gst_default, direct_pct: float) -> int:
    from shop_routes import _line_gst_rate, _taxable_part
    from money import to_paise, mul_pct
    return mul_pct(_taxable_part(to_paise(p["selling_price"]), _line_gst_rate(p, gst_default)), direct_pct)


@router.get("/homegenie/catalogue")
async def catalogue(q: Optional[str] = None, category: Optional[str] = None, page: int = 1, user: dict = Depends(get_current_user)):
    """Products a HomeGenie can share: exactly the products customers can buy now (approved, listed, not archived)."""
    if user.get("role") != "distributor":
        raise HTTPException(status_code=403, detail="The product-sharing panel is for HomeGenies.")
    from shop_routes import SHOP_VISIBLE
    import re as _re
    flt = dict(SHOP_VISIBLE)
    if category:
        flt["category"] = category
    if q and q.strip():
        flt["name"] = {"$regex": _re.escape(q.strip()[:60]), "$options": "i"}
    page = max(1, min(int(page or 1), 500))
    size = 24
    total = await db.products.count_documents(flt)
    rows = await db.products.find(flt, {"_id": 0, "id": 1, "name": 1, "images": 1, "selling_price": 1, "mrp": 1, "category": 1,
                                        "stock": 1, "gst_percent": 1, "vendor_name": 1}).sort([("name", 1), ("id", 1)]).skip(
        (page - 1) * size).limit(size).to_list(size)
    settings = await get_settings()
    pct = float(settings.get("commission_direct_pct", 30.0))
    mine = {lk["product_id"]: lk for lk in await db.hg_links.find(
        {"owner_user_id": user["id"], "product_id": {"$in": [r["id"] for r in rows]}}, {"_id": 0}).to_list(size)}
    items = [{"id": p["id"], "name": p["name"], "image": (p.get("images") or [None])[0], "price": p["selling_price"],
              "mrp": p.get("mrp"), "category": p.get("category"), "in_stock": (p.get("stock") or 0) > 0,
              "earning_estimate_paise": _earning_estimate(p, settings.get("gst_percent", 5.0), pct),
              "link": _link_view(mine[p["id"]]) if p["id"] in mine else None, "demo": False} for p in rows]
    demo = []
    if total == 0 and not q and not category and os.environ.get("MARKETING_DEMO_CATALOGUE") == "1":
        demo = [{**{k: d.get(k) for k in ("id", "name", "image", "price", "category")}, "mrp": None, "in_stock": False,
                 "earning_estimate_paise": None, "link": None, "demo": True}
                for d in await db.marketing_demo_products.find({}, {"_id": 0}).to_list(12)]
    return {"items": items or demo, "total": total, "page": page, "size": size, "demo": bool(demo and not items),
            "can_share": _eligible(user), "direct_pct": pct,
            "earning_note": f"Estimate: {pct:g}% of the price before GST, credited as pending only when a customer pays for an order "
                            f"placed within {ATTRIBUTION_WINDOW.days} days of first opening your link, released after the return "
                            "window, and reversed if the order is refunded. Your own purchases never earn."}


# ----------------------------------------------------------------------------------------------------------------- links
def _link_view(lk: dict) -> dict:
    return {"code": lk["code"], "path": f"/s/{lk['code']}", "product_id": lk["product_id"], "status": lk["status"],
            "created_at": lk["created_at"]}


class LinkIn(BaseModel):
    product_id: str = Field(min_length=1, max_length=64)


@router.post("/homegenie/links")
async def create_link(body: LinkIn, request: Request, user: dict = Depends(get_current_user)):
    """The HomeGenie's tracked link for one product: created once, then the same link is returned (idempotent; a unique index on
    (owner, product) means concurrent requests still produce one link)."""
    if user.get("role") != "distributor":
        raise HTTPException(status_code=403, detail="The product-sharing panel is for HomeGenies.")
    if not _eligible(user):
        raise HTTPException(status_code=403, detail="Your HomeGenie account must be active before your links can earn. "
                                                    "You can still browse the products.")
    await rate_limit("hg_link_user", user["id"])
    from money_guard import ensure as _guard
    await _guard("attribution")
    if body.product_id.startswith("demo-"):
        return {"demo": True, "link": None, "message": "This is a demo product: its link is a preview only and does not work."}
    from shop_routes import SHOP_VISIBLE
    p = await db.products.find_one({**SHOP_VISIBLE, "id": body.product_id}, {"_id": 0, "id": 1, "name": 1})
    if not p:
        raise HTTPException(status_code=404, detail="This product is not on sale, so it cannot be shared.")
    existing = await db.hg_links.find_one({"owner_user_id": user["id"], "product_id": p["id"]}, {"_id": 0})
    if existing:
        return {"link": _link_view(existing), "created": False}
    for _ in range(5):
        lk = {"id": new_id(), "code": "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN)), "owner_user_id": user["id"],
              "owner_distributor_id": user.get("distributor_id"), "product_id": p["id"], "status": "active", "created_at": now_iso()}
        try:
            await db.hg_links.insert_one(dict(lk))
        except DuplicateKeyError:
            existing = await db.hg_links.find_one({"owner_user_id": user["id"], "product_id": p["id"]}, {"_id": 0})
            if existing:                                  # a concurrent request created it: the same link for everyone
                return {"link": _link_view(existing), "created": False}
            continue                                      # code collision (about 1 in 10^17): draw another code
        await log_audit(user, "hg_link_created", "hg_link", lk["id"], new_value={"product_id": p["id"]}, request=request)
        return {"link": _link_view(lk), "created": True}
    raise HTTPException(status_code=503, detail="Could not create a link right now. Please try again.")


@router.get("/homegenie/links")
async def my_links(user: dict = Depends(get_current_user)):
    """The HomeGenie's links with first-party counts. No customer identity is ever included."""
    if user.get("role") != "distributor":
        raise HTTPException(status_code=403, detail="The product-sharing panel is for HomeGenies.")
    links = await db.hg_links.find({"owner_user_id": user["id"]}, {"_id": 0}).sort([("created_at", -1)]).to_list(500)
    codes = [lk["code"] for lk in links]
    from shop_routes import SHOP_VISIBLE
    visible = set(await db.products.distinct("id", {**SHOP_VISIBLE, "id": {"$in": [lk["product_id"] for lk in links]}}))
    names = {p["id"]: p for p in await db.products.find({"id": {"$in": [lk["product_id"] for lk in links]}},
                                                         {"_id": 0, "id": 1, "name": 1, "images": 1, "selling_price": 1}).to_list(500)}
    visits = {r["_id"]: r["n"] for r in await db.hg_link_visits.aggregate([
        {"$match": {"code": {"$in": codes}}}, {"$group": {"_id": "$code", "n": {"$sum": 1}}}]).to_list(500)}
    orders = {}
    async for o in db.orders.find({"marketing.link_code": {"$in": codes}, "seller_user_id": user["id"]},
                                  {"_id": 0, "id": 1, "marketing.link_code": 1, "payment_status": 1, "payment_method": 1, "status": 1}):
        bucket = orders.setdefault(o["marketing"]["link_code"], {"placed": 0, "paid": 0, "cancelled_or_refunded": 0, "ids": []})
        bucket["placed"] += 1                       # every order placed through the link
        state = _order_bucket(o)
        if state != "placed":
            bucket[state] += 1                      # of which: paid / cancelled or refunded
        bucket["ids"].append(o["id"])
    comm = await _commission_by_order([oid for b in orders.values() for oid in b["ids"]], user["id"])
    out = []
    for lk in links:
        b = orders.get(lk["code"], {"placed": 0, "paid": 0, "cancelled_or_refunded": 0, "ids": []})
        money = {"pending_paise": 0, "released_paise": 0, "reversed_paise": 0}
        for oid in b["ids"]:
            for k, v in comm.get(oid, {}).items():
                money[k] += v
        p = names.get(lk["product_id"], {})
        out.append({**_link_view(lk), "product_name": p.get("name"), "image": (p.get("images") or [None])[0],
                    "price": p.get("selling_price"), "product_available": lk["product_id"] in visible and lk["status"] == "active",
                    "visits_approx": visits.get(lk["code"], 0), "orders_placed": b["placed"], "orders_paid": b["paid"],
                    "orders_cancelled_or_refunded": b["cancelled_or_refunded"], **money})
    return {"links": out, "policy": public_policy()}


def _order_bucket(o: dict) -> str:
    if o.get("status") == "cancelled" or o.get("payment_status") in ("refunded",):
        return "cancelled_or_refunded"
    if o.get("payment_status") in ("paid", "partially_refunded") or (o.get("payment_method") == "cod" and o.get("status") == "delivered"):
        return "paid"
    return "placed"


async def _commission_by_order(order_ids: list, uid: str) -> dict:
    """Direct commission per order from the commission engine's own records (the only source of earnings)."""
    from commission import TXN_DIRECT
    from money import paise_of
    out = {}
    if not order_ids:
        return out
    async for c in db.commissions.find({"order_id": {"$in": order_ids}, "user_id": uid, "type": TXN_DIRECT}, {"_id": 0}):
        credited = paise_of(c, "amount_paise", "amount")
        rev = paise_of(c, "reversed_paise", "reversed_amount")
        m = out.setdefault(c["order_id"], {"pending_paise": 0, "released_paise": 0, "reversed_paise": 0})
        m["reversed_paise"] += rev
        if c.get("released_at") or c.get("status") == "RELEASED":
            m["released_paise"] += credited - rev
        elif c.get("status") in ("PENDING", "PARTIALLY_REVERSED", "HELD"):
            m["pending_paise"] += credited - rev
    return out


@router.get("/homegenie/earnings")
async def earnings(user: dict = Depends(get_current_user)):
    """Direct-sale commission totals from the commission engine, split by how the sale was attributed."""
    if user.get("role") != "distributor":
        raise HTTPException(status_code=403, detail="The product-sharing panel is for HomeGenies.")
    from commission import TXN_DIRECT
    from money import paise_of
    tot = {"pending_paise": 0, "released_paise": 0, "reversed_paise": 0, "orders": 0}
    via_link = dict(tot)
    order_ids = []
    async for c in db.commissions.find({"user_id": user["id"], "type": TXN_DIRECT}, {"_id": 0}):
        order_ids.append(c.get("order_id"))
    linked = set()
    if order_ids:
        linked = set(await db.orders.distinct("id", {"id": {"$in": order_ids}, "marketing.link_code": {"$exists": True}}))
    async for c in db.commissions.find({"user_id": user["id"], "type": TXN_DIRECT}, {"_id": 0}):
        credited, rev = paise_of(c, "amount_paise", "amount"), paise_of(c, "reversed_paise", "reversed_amount")
        released = bool(c.get("released_at") or c.get("status") == "RELEASED")
        for bucket in (tot, via_link) if c.get("order_id") in linked else (tot,):
            bucket["orders"] += 1
            bucket["reversed_paise"] += rev
            bucket["released_paise" if released else "pending_paise"] += credited - rev
    return {"all_direct": tot, "via_tracked_links": via_link,
            "explanation": "Pending: the customer has paid; it becomes available after delivery and the return window. Released: "
                           "added to your wallet. Reversed: taken back because the order was refunded or cancelled. Clicks and "
                           "visits never earn; registrations never earn."}


# ---------------------------------------------------------------------------------------------------------- public visit
class VisitIn(BaseModel):
    visitor: str = Field(default="", max_length=64)


def _bearer_user_id(request: Request) -> Optional[str]:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        from core import _decode
        return _decode(auth[7:]).get("sub")
    except Exception:
        return None


def _referral(**link) -> dict:
    """A fresh signed referral token for a valid link opened now, with its window end (for the browser to forget it)."""
    at = datetime.fromtimestamp(int(_now_dt().timestamp()), tz=timezone.utc)
    end = at + ATTRIBUTION_WINDOW
    return {"token": issue_token(at=at, **link), "expires_at": _ts(end), "expires_ms": int(end.timestamp() * 1000)}


@router.post("/marketing/visit/{code}")
async def visit(code: str, body: VisitIn, request: Request):
    """Resolve a shared link and count the visit. Public. A revoked link, an unknown code or a product that is no longer on sale
    returns valid=false (the browser then stores nothing). The owner's own visits are not counted and are reported as `self`.
    A valid link of an ACTIVE HomeGenie also returns a signed referral token (`referral`) that records when it was opened."""
    await rate_limit("hg_visit_ip", client_ip(request))
    if not is_code(code):
        return {"valid": False, "reason": "unknown"}
    lk = await db.hg_links.find_one({"code": code}, {"_id": 0})
    if not lk:
        return {"valid": False, "reason": "unknown"}
    if lk["status"] != "active":
        return {"valid": False, "reason": "revoked"}
    from shop_routes import SHOP_VISIBLE
    if not await db.products.find_one({**SHOP_VISIBLE, "id": lk["product_id"]}, {"_id": 1}):
        return {"valid": False, "reason": "product_unavailable", "product_id": None}
    uid = _bearer_user_id(request)
    if uid and uid == lk["owner_user_id"]:
        return {"valid": True, "self": True, "product_id": lk["product_id"], "code": code, "referral": None}
    ua = (request.headers.get("user-agent") or "").lower()
    if not any(b in ua for b in BOT_MARKS):
        from homegenie_metrics import ist_day
        day = ist_day(now_iso())
        raw = body.visitor or f"{client_ip(request)}|{ua[:40]}"
        h = hashlib.sha256(f"{os.environ.get('JWT_SECRET', '')}|v|{day}|{raw}".encode()).hexdigest()[:32]
        await db.hg_link_visits.update_one({"_id": f"{code}:{day}:{h}"},
                                           {"$setOnInsert": {"code": code, "owner_user_id": lk["owner_user_id"],
                                                             "product_id": lk["product_id"], "ist_day": day, "at": _now_dt()}},
                                           upsert=True)
    owner = await db.users.find_one({"id": lk["owner_user_id"]}, {"_id": 0})
    referral = _referral(code=code) if owner and _eligible(owner) else None      # an inactive HomeGenie's link is not a valid referral
    return {"valid": True, "self": False, "product_id": lk["product_id"], "code": code, "referral": referral}


class RefVisitIn(BaseModel):
    ref: str = Field(min_length=1, max_length=16)


@router.post("/marketing/ref-visit")
async def ref_visit(body: RefVisitIn, request: Request):
    """A legacy share link (?ref=HG...) was opened. Public. Returns a signed referral token when the code belongs to an ACTIVE
    HomeGenie who is not the signed-in visitor; nothing is stored and no visit is counted (legacy links have no product)."""
    await rate_limit("hg_visit_ip", client_ip(request))
    ref = body.ref.strip().upper()
    if not is_ref(ref):
        return {"valid": False, "reason": "unknown"}
    seller = await db.users.find_one({"distributor_id": ref, "role": "distributor"}, {"_id": 0})
    if not seller:
        return {"valid": False, "reason": "unknown"}
    if _bearer_user_id(request) == seller["id"]:
        return {"valid": True, "self": True, "referral": None}
    return {"valid": True, "self": False, "referral": _referral(ref=ref) if _eligible(seller) else None}


# --------------------------------------------------------------------------------------------------------- attribution
async def _token_referrer(customer_id: str, token: Optional[str], now: datetime) -> dict:
    """Check a referral token presented by a customer who has NO active attribution. {"status": ok | invalid | expired | revoked
    | self | superseded, ...}. Eligibility (an active HomeGenie) was checked when the token was issued; whether the HomeGenie is
    STILL active is checked per order, so an attribution to a HomeGenie who later stops being active never passes to anyone."""
    t = read_token(token)
    if not t or t["at"] > now + CLOCK_SKEW:
        return {"status": "invalid"}
    if t["at"] + ATTRIBUTION_WINDOW <= now:
        return {"status": "expired"}
    lk = None
    if "code" in t:
        lk = await db.hg_links.find_one({"code": t["code"]}, {"_id": 0})
        if not lk:
            return {"status": "invalid"}
        if lk["status"] != "active":
            return {"status": "revoked"}
        owner = await db.users.find_one({"id": lk["owner_user_id"]}, {"_id": 0})
    else:
        owner = await db.users.find_one({"distributor_id": t["ref"], "role": "distributor"}, {"_id": 0})
    if not owner:
        return {"status": "invalid"}
    if owner["id"] == customer_id:
        return {"status": "self"}
    # A link opened while an earlier attribution still held was a "later link": it does not count after that window ends. Only
    # ENDED windows are checked here; an active one (also one a concurrent request has just saved) is handled by the caller.
    last = await db.customer_attributions.find_one({"customer_id": customer_id, "status": {"$ne": "active"}}, {"_id": 0, "holds_until": 1},
                                                   sort=[("holds_until", -1)])
    if last and _ts(t["at"]) < last["holds_until"]:
        return {"status": "superseded"}
    return {"status": "ok", "owner": owner, "link": lk, "at": t["at"], "source": "link" if lk else "legacy_ref"}


async def _active_record(customer_id: str, now: datetime) -> Optional[dict]:
    """The customer's attribution if it still holds at `now` (an ended window is marked expired on the way)."""
    rec = await db.customer_attributions.find_one({"customer_id": customer_id, "status": "active"}, {"_id": 0})
    if rec and rec["holds_until"] <= _ts(now):
        await db.customer_attributions.update_one({"id": rec["id"], "status": "active"},
                                                  {"$set": {"status": "expired", "ended_at": _ts(now)}})
        return None
    return rec


async def _open_record(customer: dict, got: dict, via: str, now: datetime) -> Optional[dict]:
    """Save the customer's single active attribution, or return the one that already holds (first valid wins, also when two
    requests race: the unique index admits one). The window is fixed by the CLICK time in the token, never by `now`."""
    from money_guard import ensure as _guard
    await _guard("attribution")                       # one active record per customer relies on its unique index
    owner, lk = got["owner"], got["link"] or {}
    rec = {"id": new_id(), "customer_id": customer["id"], "hg_user_id": owner["id"], "hg_distributor_id": owner.get("distributor_id"),
           "link_code": lk.get("code"), "product_id": lk.get("product_id"), "source": got["source"], "via": via, "status": "active",
           "first_valid_at": _ts(got["at"]), "holds_until": _ts(got["at"] + ATTRIBUTION_WINDOW), "order_ids": [],
           "window_days": ATTRIBUTION_WINDOW.days, "decision": "OD-P08-01", "created_at": _ts(now)}
    try:
        await db.customer_attributions.insert_one(dict(rec))
    except DuplicateKeyError:
        return await _active_record(customer["id"], now)
    await log_audit(customer, "customer_attribution_recorded", "customer_attribution", rec["id"],
                    new_value={"hg_user_id": owner["id"], "via": via, "source": got["source"], "first_valid_at": rec["first_valid_at"],
                               "holds_until": rec["holds_until"]})
    return rec


async def resolve_order_attribution(buyer: dict, attribution_token: Optional[str]) -> dict:
    """Decide the HomeGenie for a new order (OD-P08-01). Returns {seller_user_id, seller_distributor_id, marketing, bind}.

    The customer's saved attribution decides if it still holds; otherwise a valid referral token presented with the order
    starts one (first valid wins). The order is attributed only if it is placed before the window ends AND the HomeGenie is
    active now and is not the buyer; otherwise nobody earns on it (the attribution never passes to someone else)."""
    now = _now_dt()
    rec = await _active_record(buyer["id"], now)
    if rec is None and attribution_token:
        got = await _token_referrer(buyer["id"], attribution_token, now)
        if got["status"] == "ok":
            rec = await _open_record(buyer, got, "order", now)
    if rec is None:
        return {"seller_user_id": None, "seller_distributor_id": None, "marketing": None, "bind": None}
    owner = await db.users.find_one({"id": rec["hg_user_id"]}, {"_id": 0})
    ok = bool(owner) and _eligible(owner) and owner["id"] != buyer["id"] and _ts(now) < rec["holds_until"]
    snap = {"attribution_model": ATTRIBUTION_MODEL, "attribution_id": rec["id"], "source": rec["source"],
            "link_owner_user_id": rec["hg_user_id"], "first_valid_at": rec["first_valid_at"], "holds_until": rec["holds_until"],
            **({"link_code": rec["link_code"], "product_id": rec["product_id"]} if rec.get("link_code") else {}),
            **({} if ok else {"not_earning": "homegenie_not_active"})}
    return {"seller_user_id": owner["id"] if ok else None, "seller_distributor_id": owner.get("distributor_id") if ok else None,
            "marketing": snap, "bind": {"id": rec["id"]}}


async def bind_order_attribution(order: dict, bind: Optional[dict]) -> None:
    """After the order is saved: list it on the attribution it fell under (audit trail). Idempotent ($addToSet)."""
    if bind:
        await db.customer_attributions.update_one({"id": bind["id"]}, {"$addToSet": {"order_ids": order["id"]}})


class ClaimIn(BaseModel):
    attribution_token: Optional[str] = Field(default=None, max_length=512)


@router.post("/attribution/claim")
async def claim(body: ClaimIn, user: dict = Depends(get_current_user)):
    """Called by the app after sign-in (and when a signed-in customer opens a link) with the referral token this browser holds.
    Saves the first valid referral to the account. Never replaces an attribution that still holds, never moves its window.
    Answers with a status only (no HomeGenie identity): recorded | kept_existing | none | invalid | expired | revoked | self |
    superseded. Retrying is safe: the same token gives the same single record."""
    await rate_limit("hg_claim_user", user["id"])
    now = _now_dt()
    rec = await _active_record(user["id"], now)
    if rec:
        return {"status": "kept_existing", "holds_until": rec["holds_until"]}
    if not body.attribution_token:
        return {"status": "none"}
    got = await _token_referrer(user["id"], body.attribution_token, now)
    if got["status"] != "ok":
        return {"status": got["status"]}
    rec = await _open_record(user, got, "login", now)
    if rec is None:
        return {"status": "none"}
    mine = rec["hg_user_id"] == got["owner"]["id"] and rec["first_valid_at"] == _ts(got["at"])
    return {"status": "recorded" if mine else "kept_existing", "holds_until": rec["holds_until"]}


def public_policy() -> dict:
    days = ATTRIBUTION_WINDOW.days
    return {"model": ATTRIBUTION_MODEL, "window_days": days, "decision": "OD-P08-01",
            "text": (f"The first HomeGenie link a customer opens counts for {days} days from that moment. Orders they place in "
                     f"those {days} days count for that HomeGenie, for any product, and on any phone or computer once they sign "
                     "in. A link from another HomeGenie opened later does not replace it, and opening a link again does not "
                     f"extend it. After {days} days their orders no longer count for you. Commission is earned only on paid "
                     "orders, under the usual rules, and only while your account is active; orders placed while it is not "
                     "active earn nothing for anyone. Your own purchases never count.")}


# ----------------------------------------------------------------------------------------------------------------- admin
@router.get("/admin/marketing/attribution")
async def admin_attribution(admin: dict = Depends(require_admin)):
    """Read-only: the rule in force and oversight counts. Changing the rule needs an owner decision and a reviewed code change."""
    return {"policy": {"model": ATTRIBUTION_MODEL, "window_days": ATTRIBUTION_WINDOW.days, "decision": DECISION},
            "public": public_policy(), "links": await db.hg_links.count_documents({}),
            "active_links": await db.hg_links.count_documents({"status": "active"}),
            "active_attributions": await db.customer_attributions.count_documents({"status": "active", "holds_until": {"$gt": _ts(_now_dt())}}),
            "attributed_orders": await db.orders.count_documents({"marketing.attribution_id": {"$exists": True}, "seller_user_id": {"$ne": None}}),
            "change_note": "The attribution rule was set by the owner (OD-P08-01). Changing it needs a new owner decision and a "
                           "reviewed code change; there is no setting for it."}


@router.get("/admin/marketing/attribution/customers/{customer_id}")
async def admin_customer_attribution(customer_id: str, admin: dict = Depends(require_admin)):
    """Read-only, for support and disputes: a customer's attribution history (newest first) and the rule that applied."""
    rows = await db.customer_attributions.find({"customer_id": customer_id}, {"_id": 0}).sort([("first_valid_at", -1)]).to_list(20)
    now = _ts(_now_dt())
    for r in rows:
        r["holds_now"] = r["status"] == "active" and r["holds_until"] > now
    return {"customer_id": customer_id, "attributions": rows, "window_days": ATTRIBUTION_WINDOW.days}


@router.get("/admin/marketing/links")
async def admin_links(owner: Optional[str] = None, status: Optional[str] = None, admin: dict = Depends(require_admin)):
    q = {}
    if owner:
        q["owner_distributor_id"] = owner.strip().upper()
    if status in ("active", "revoked"):
        q["status"] = status
    rows = await db.hg_links.find(q, {"_id": 0}).sort([("created_at", -1)]).to_list(200)
    return {"links": rows}


class RevokeIn(BaseModel):
    reason: str


@router.post("/admin/marketing/links/{code}/revoke")
async def revoke_link(code: str, body: RevokeIn, request: Request, admin: dict = Depends(require_admin)):
    """Stop a link from attributing NEW visits and orders (e.g. misuse). Orders already placed keep their attribution."""
    if admin.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="Your role cannot revoke links.")
    from marketing_studio import _reason
    reason = _reason(body.reason)
    res = await db.hg_links.update_one({"code": code, "status": "active"},
                                       {"$set": {"status": "revoked", "revoked_at": now_iso(), "revoked_by": admin["id"], "revoke_reason": reason}})
    if res.modified_count != 1:
        raise HTTPException(status_code=404, detail="No active link with this code.")
    await log_audit(admin, "hg_link_revoked", "hg_link", code, new_value={"reason": reason}, request=request)
    return {"ok": True}
