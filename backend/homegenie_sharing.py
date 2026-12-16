"""Programme 08 (Workstream B) - HomeGenie product sharing and earnings: eligible catalogue, one tracked link per HomeGenie and
product, first-party visit tracking, sale attribution and the earnings view.

PRODUCT-SALE ATTRIBUTION ONLY. Links point at products; registration (invitation) links are a separate thing (Referral page) and
never earn. Commission is computed ONLY by the existing engine (`commission.py`): v2 pays the 10 % referral commission to the
winning link HomeGenie (and the 30 % direct-purchase benefit to an active HomeGenie on their own purchases), PENDING when the order
is paid, released after the return window, reversed on refunds, only to active HomeGenies. Nothing here credits, reverses or pays.

ATTRIBUTION RULE "purchase winner" (founder work order 2026-12-10; it replaces OD-P08-01 "first valid link opened wins"):
  * A valid referral is a tracked product link (/s/<code>) or a legacy ?ref=HG... link of a HomeGenie who is active (distributor,
    green) and who is not the customer. Opening one is recorded: the server signs the click time into a token, and once the
    customer is signed in the opening is saved on the account (`attribution_candidates`, works on any device).
  * Each opening counts for ATTRIBUTION_WINDOW (15 days) from ITS OWN click; a later link never resets an earlier one.
  * Opening a link alone awards nothing. The customer's FIRST PAID purchase made through a valid link decides the WINNER
    (`referral_winners`, one per customer, unique by construction). Before that, a purchase is "made through" the most recently
    opened link that still counts (its 15 days, link not revoked, HomeGenie active, not the buyer).
  * After the first paid purchase, the winner keeps the customer: later purchases count for the winner whatever links are
    opened (no end date is set - see OD-ATTR-02). If the winner stops being active, those orders earn nothing for anyone.
  * Failed, unpaid or cancelled orders never decide a winner (the lock happens when the payment is confirmed, inside the
    commission decision). Two purchases paid at the same time cannot both win.
  * Self-referral is refused at every step; tokens are HMAC-signed (forged or edited tokens are ignored).

When was the link opened? The browser cannot be trusted with time, so the server issues a SIGNED REFERRAL TOKEN when a valid link
is opened (`/marketing/visit/{code}`, `/marketing/ref-visit`): the code (or legacy ref) and the server's own clock, HMAC-signed with
a key derived from JWT_SECRET. The browser keeps the most recent token (frontend/src/lib/sellerRef.js) and presents it at sign-in
(`/attribution/claim`) and with each order. A bare code without a token attributes nothing (its click time is unknown).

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

# The rule in force (founder work order 2026-12-10, "purchase winner"; replaced OD-P08-01). Changing it is an owner decision and a reviewed code change; there is no runtime toggle.
ATTRIBUTION_WINDOW = timedelta(days=15)
ATTRIBUTION_MODEL = "purchase_winner"
DECISION_ID = "FOUNDER-2026-12-10-ATTRIBUTION"
DECISION = ("Founder work order 2026-12-10 (replaces OD-P08-01): every link opened counts for 15 days from its own opening; the "
            "first PAID purchase through a valid HomeGenie link decides the winning HomeGenie, who keeps the customer for later "
            "purchases")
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
    pct = float(settings.get("commission_referral_pct", 10.0))     # v2: a sale through your link earns the 10 % referral commission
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
            "can_share": _eligible(user), "referral_pct": pct, "direct_pct": pct,
            "earning_note": f"Estimate: {pct:g}% sharing commission on the whole order's product value excluding GST and delivery, "
                            "credited as pending only when a customer pays for an order that counts for you (each link counts for "
                            f"{ATTRIBUTION_WINDOW.days} days from when it is opened; the most recently opened link before the customer's "
                            "first paid purchase wins and keeps the customer), released after delivery and the return window, and "
                            "reversed in full if the order is refunded, fully or partly. Your own purchases never earn it."}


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
        raise HTTPException(status_code=403, detail="Product sharing opens after your application is approved and your qualifying "
                                                    "purchase (at least Rs 2,500 excluding GST) is paid. You can still browse the products.")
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
    """Referral (link-sale) commission per order from the commission engine's own records (the only source of earnings):
    HG_LINK_COMMISSION (v2) and COMMISSION_DIRECT (v1 history, when a link sale paid the HomeGenie 30 %)."""
    from commission import LINK_SALE_TYPES
    from money import paise_of
    out = {}
    if not order_ids:
        return out
    async for c in db.commissions.find({"order_id": {"$in": order_ids}, "user_id": uid, "type": {"$in": list(LINK_SALE_TYPES)}}, {"_id": 0}):
        credited = paise_of(c, "amount_paise", "amount")
        rev = paise_of(c, "reversed_paise", "reversed_amount")
        m = out.setdefault(c["order_id"], {"pending_paise": 0, "released_paise": 0, "reversed_paise": 0})
        m["reversed_paise"] += rev
        if c.get("released_at") or c.get("status") == "RELEASED":
            m["released_paise"] += credited - rev
        elif c.get("status") in ("PENDING", "PARTIALLY_REVERSED", "HELD"):
            m["pending_paise"] += credited - rev
    return out


def _bucket_add(bucket: dict, c: dict) -> None:
    from money import paise_of
    credited, rev = paise_of(c, "amount_paise", "amount"), paise_of(c, "reversed_paise", "reversed_amount")
    bucket["orders"] += 1
    bucket["reversed_paise"] += rev
    if c.get("type") == "COMMISSION_TEAM" and not c.get("released_at"):
        bucket["held_paise"] += credited - rev                      # retired team commission: kept, not released
    elif c.get("released_at") or c.get("status") == "RELEASED":
        bucket["released_paise"] += credited - rev
    else:
        bucket["pending_paise"] += credited - rev


@router.get("/homegenie/earnings")
async def earnings(user: dict = Depends(get_current_user)):
    """A HomeGenie's earnings from the commission engine, by KIND (never mixed): the 30 % direct-purchase benefit on their own
    purchases, the 10 % referral commission on sales through their links, and records under the earlier rules (history).
    Amounts only: no customer name, mobile or e-mail."""
    if user.get("role") != "distributor":
        raise HTTPException(status_code=403, detail="The product-sharing panel is for HomeGenies.")
    from commission import TXN_PURCHASE_BENEFIT, TXN_LINK, TXN_DIRECT
    blank = lambda: {"pending_paise": 0, "released_paise": 0, "reversed_paise": 0, "held_paise": 0, "orders": 0}  # noqa: E731
    benefit, referral, via_link, earlier = blank(), blank(), blank(), blank()
    rows = await db.commissions.find({"user_id": user["id"]}, {"_id": 0}).to_list(5000)
    link_orders = {c["order_id"] for c in rows if c.get("type") in (TXN_LINK, TXN_DIRECT)}
    linked = set(await db.orders.distinct("id", {"id": {"$in": list(link_orders)}, "marketing.link_code": {"$exists": True}})) \
        if link_orders else set()
    for c in rows:
        t = c.get("type")
        if t == TXN_PURCHASE_BENEFIT:
            _bucket_add(benefit, c)
        elif t == TXN_LINK:
            _bucket_add(referral, c)
            if c.get("order_id") in linked:
                _bucket_add(via_link, c)
        else:
            _bucket_add(earlier, c)
    from rewards import _point_paise
    return {"purchase_benefit": benefit, "referral": referral, "via_tracked_links": via_link, "earlier_rules": earlier,
            "all_direct": referral,      # kept for older app versions: now the referral (link-sale) commission
            "point_value_paise": await _point_paise(),    # amounts are paise; points = paise // point_value_paise
            "explanation": "Pending: the order is paid; it becomes available after delivery and the return window, and can still "
                           "change. Released: added to your available points. Reversed: taken back because the "
                           "order was refunded or cancelled. Held: an earlier team commission, kept for the record and not "
                           "released. Clicks, visits, registrations and invitations never earn."}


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
async def _check_token(customer_id: str, token: Optional[str], now: datetime) -> dict:
    """Check a referral token presented by a customer. {"status": ok | invalid | expired | revoked | self, ...}. Each link opened
    counts for ATTRIBUTION_WINDOW from ITS OWN click time; a later link never moves an earlier one. Whether the HomeGenie is STILL
    active is checked again at order time and at payment, so an inactive HomeGenie's link never earns and never passes to anyone."""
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
    return {"status": "ok", "owner": owner, "link": lk, "at": t["at"], "source": "link" if lk else "legacy_ref"}


def _candidate_id(customer_id: str, got: dict) -> str:
    which = (got["link"] or {}).get("code") or "ref:" + got["owner"].get("distributor_id", "")
    return hashlib.sha256(f"{customer_id}|{which}|{int(got['at'].timestamp())}".encode()).hexdigest()[:32]


async def _save_candidate(customer: dict, got: dict, via: str, now: datetime) -> bool:
    """Record, on the customer's account, a valid link they opened (server-side, so it also counts on other devices once they
    sign in). One record per link opening (the same token gives the same record). Never decides a winner by itself.
    Returns True when a new record was written."""
    from money_guard import ensure as _guard
    await _guard("attribution")
    owner, lk = got["owner"], got["link"] or {}
    cid = _candidate_id(customer["id"], got)
    doc = {"id": cid, "customer_id": customer["id"], "hg_user_id": owner["id"], "hg_distributor_id": owner.get("distributor_id"),
           "link_code": lk.get("code"), "product_id": lk.get("product_id"), "source": got["source"], "via": via,
           "opened_at": _ts(got["at"]), "expires_at": _ts(got["at"] + ATTRIBUTION_WINDOW), "window_days": ATTRIBUTION_WINDOW.days,
           "order_ids": [], "rule": ATTRIBUTION_MODEL, "created_at": _ts(now)}
    try:
        res = await db.attribution_candidates.update_one({"_id": cid}, {"$setOnInsert": doc}, upsert=True)
    except DuplicateKeyError:
        return False                                   # a concurrent request saved the same opening
    if res.upserted_id is None:
        return False
    await log_audit(customer, "attribution_candidate_recorded", "attribution_candidate", cid,
                    new_value={"hg_user_id": owner["id"], "via": via, "source": got["source"], "opened_at": doc["opened_at"],
                               "expires_at": doc["expires_at"]})
    return True


async def referral_winner(customer_id: str) -> Optional[dict]:
    return await db.referral_winners.find_one({"_id": customer_id}, {"_id": 0}) if customer_id else None


async def _legacy_candidates(customer_id: str, now: datetime) -> list:
    """A first-valid attribution saved under OD-P08-01 (before this rule) still counts as a link opened, with its ORIGINAL time."""
    rec = await db.customer_attributions.find_one({"customer_id": customer_id, "status": "active", "holds_until": {"$gt": _ts(now)}},
                                                  {"_id": 0})
    if not rec:
        return []
    return [{"id": rec["id"], "customer_id": customer_id, "hg_user_id": rec["hg_user_id"], "hg_distributor_id": rec.get("hg_distributor_id"),
             "link_code": rec.get("link_code"), "product_id": rec.get("product_id"), "source": rec.get("source"),
             "opened_at": rec["first_valid_at"], "expires_at": rec["holds_until"], "legacy": True}]


async def _usable_owner(c: dict, buyer_id: str, now: datetime) -> Optional[dict]:
    """The candidate's HomeGenie if the link still counts now: inside its own window, link not revoked, HomeGenie active, not the buyer."""
    if c["expires_at"] <= _ts(now) or c["hg_user_id"] == buyer_id:
        return None
    if c.get("link_code"):
        lk = await db.hg_links.find_one({"code": c["link_code"]}, {"_id": 0, "status": 1})
        if not lk or lk["status"] != "active":
            return None
    owner = await db.users.find_one({"id": c["hg_user_id"]}, {"_id": 0})
    return owner if _eligible(owner) else None


async def resolve_order_attribution(buyer: dict, attribution_token: Optional[str]) -> dict:
    """Decide the HomeGenie for a NEW order. Returns {seller_user_id, seller_distributor_id, marketing, bind}.

    * The customer already has a winner (an earlier paid purchase through a link): the order follows the winner, while the winner
      is an active HomeGenie (otherwise nobody earns on it - it never passes to anyone else). Later links change nothing.
    * No winner yet: the token sent with the order is recorded as a link opened, then the MOST RECENTLY opened link that still
      counts (its own 15 days, link not revoked, HomeGenie active, not the buyer) is the link this purchase is made through.
      This is provisional: the winner is locked only when a purchase is PAID (settle_referral_winner)."""
    now = _now_dt()
    win = await referral_winner(buyer["id"])
    if win:
        owner = await db.users.find_one({"id": win["hg_user_id"]}, {"_id": 0})
        ok = bool(owner) and _eligible(owner) and owner["id"] != buyer["id"]
        snap = {"attribution_model": ATTRIBUTION_MODEL, "basis": "winner", "link_owner_user_id": win["hg_user_id"],
                "winner_since": win["won_at"], **({} if ok else {"not_earning": "homegenie_not_active"})}
        return {"seller_user_id": owner["id"] if ok else None, "seller_distributor_id": owner.get("distributor_id") if ok else None,
                "marketing": snap, "bind": None}
    if attribution_token:
        got = await _check_token(buyer["id"], attribution_token, now)
        if got["status"] == "ok":
            await _save_candidate(buyer, got, "order", now)
    cands = await db.attribution_candidates.find({"customer_id": buyer["id"], "expires_at": {"$gt": _ts(now)}}, {"_id": 0}) \
        .sort([("opened_at", -1), ("created_at", -1)]).to_list(50)
    # most recent first; two links opened in the same second (tokens carry whole seconds) are ordered by when they were recorded
    cands = sorted(cands + await _legacy_candidates(buyer["id"], now), key=lambda c: (c["opened_at"], c.get("created_at") or ""),
                   reverse=True)
    for c in cands:
        owner = await _usable_owner(c, buyer["id"], now)
        if owner:
            snap = {"attribution_model": ATTRIBUTION_MODEL, "basis": "candidate", "candidate_id": c["id"], "source": c.get("source"),
                    "link_owner_user_id": owner["id"], "opened_at": c["opened_at"], "window_ends_at": c["expires_at"],
                    **({"link_code": c["link_code"], "product_id": c.get("product_id")} if c.get("link_code") else {})}
            return {"seller_user_id": owner["id"], "seller_distributor_id": owner.get("distributor_id"), "marketing": snap,
                    "bind": {"id": c["id"], "legacy": bool(c.get("legacy"))}}
    return {"seller_user_id": None, "seller_distributor_id": None, "marketing": None, "bind": None}


async def bind_order_attribution(order: dict, bind: Optional[dict]) -> None:
    """After the order is saved: list it on the link opening it was placed through (audit trail). Idempotent ($addToSet)."""
    if bind:
        coll = db.customer_attributions if bind.get("legacy") else db.attribution_candidates
        await coll.update_one({"id": bind["id"]}, {"$addToSet": {"order_ids": order["id"]}})


async def settle_referral_winner(order: dict, buyer_id: str) -> Optional[str]:
    """Called once per PAID v2 order, before its commission is decided: who earns the 10 % referral commission.

    * The customer already has a winner -> the winner (also when this order was placed through another link: a later link never
      replaces the winner after the first qualifying purchase).
    * No winner -> if this order was placed through a link whose HomeGenie is active now, THIS purchase locks that HomeGenie as
      the customer's winner (one record per customer, `referral_winners._id` = customer id, so two purchases paid at the same time
      cannot both win: the second one follows whoever won).
    The order's `seller_user_id` is brought in line with the result (until its commission is decided). Returns the user id or None."""
    from money_guard import ensure as _guard
    await _guard("attribution")
    now = _now_dt()
    m = order.get("marketing") or {}
    win = await referral_winner(buyer_id)
    if not win:
        cand = order.get("seller_user_id") if m.get("basis") == "candidate" else None
        owner = await db.users.find_one({"id": cand}, {"_id": 0}) if cand and cand != buyer_id else None
        if owner and _eligible(owner):
            doc = {"_id": buyer_id, "customer_id": buyer_id, "hg_user_id": owner["id"], "hg_distributor_id": owner.get("distributor_id"),
                   "order_id": order["id"], "order_number": order.get("order_number"), "link_code": m.get("link_code"),
                   "candidate_id": m.get("candidate_id"), "opened_at": m.get("opened_at"), "won_at": _ts(now), "rule": ATTRIBUTION_MODEL}
            try:
                await db.referral_winners.insert_one(dict(doc))
                await log_audit(None, "referral_winner_locked", "referral_winner", buyer_id,
                                new_value={"hg_user_id": owner["id"], "order_id": order["id"], "link_code": m.get("link_code")})
            except DuplicateKeyError:
                pass                                   # another purchase was paid first: it won
            win = await referral_winner(buyer_id)
    seller = win["hg_user_id"] if win and win["hg_user_id"] != buyer_id else None
    if seller and not _eligible(await db.users.find_one({"id": seller}, {"_id": 0})):
        seller = None                                  # the winner is not active now: nobody earns on this order (never passed on)
    if win and seller != order.get("seller_user_id"):
        owner = await db.users.find_one({"id": seller}, {"_id": 0, "distributor_id": 1}) if seller else None
        await db.orders.update_one({"id": order["id"], "commissions_paid": {"$ne": True}},
                                   {"$set": {"seller_user_id": seller, "seller_distributor_id": (owner or {}).get("distributor_id"),
                                             "marketing.settled": {"basis": "winner", "hg_user_id": seller, "at": _ts(now),
                                                                   "placed_through": order.get("seller_user_id")}}})
    elif win:
        await db.orders.update_one({"id": order["id"], "commissions_paid": {"$ne": True}},
                                   {"$set": {"marketing.settled": {"basis": "winner", "hg_user_id": seller, "at": _ts(now)}}})
    if not win:
        return order.get("seller_user_id") if m.get("basis") == "candidate" else None    # an inactive HomeGenie: noted, earns nothing
    return seller


class ClaimIn(BaseModel):
    attribution_token: Optional[str] = Field(default=None, max_length=512)


@router.post("/attribution/claim")
async def claim(body: ClaimIn, user: dict = Depends(get_current_user)):
    """Called by the app after sign-in (and when a signed-in customer opens a link) with the referral token this browser holds.
    Records the link opening on the account (so it counts on any device for its own 15 days). It never decides a winner: that
    happens at the first paid purchase through a link. Answers with a status only (no HomeGenie identity): recorded |
    already_recorded | has_winner | none | invalid | expired | revoked | self. Retrying is safe."""
    await rate_limit("hg_claim_user", user["id"])
    now = _now_dt()
    if await referral_winner(user["id"]):
        return {"status": "has_winner"}
    if not body.attribution_token:
        return {"status": "none"}
    got = await _check_token(user["id"], body.attribution_token, now)
    if got["status"] != "ok":
        return {"status": got["status"]}
    new = await _save_candidate(user, got, "login", now)
    return {"status": "recorded" if new else "already_recorded", "counts_until": _ts(got["at"] + ATTRIBUTION_WINDOW)}


def public_policy() -> dict:
    days = ATTRIBUTION_WINDOW.days
    return {"model": ATTRIBUTION_MODEL, "window_days": days, "decision": DECISION_ID,
            "text": (f"Each HomeGenie link a customer opens counts for {days} days from that moment. The customer's FIRST paid "
                     "purchase made through a valid HomeGenie link decides which HomeGenie wins that customer: that purchase and "
                     "their later purchases count for the winning HomeGenie, and a link from another HomeGenie never replaces the "
                     "winner. Before that first purchase, the most recently opened link that still counts is the one a purchase "
                     "is made through. You earn the 10% referral commission only on paid orders, under the usual rules, and only "
                     "while your account is active; orders while it is not active earn nothing for anyone. Opening a link, "
                     "registering or inviting someone never earns. Your own purchases count for your own direct-purchase "
                     "benefit, never as a referral.")}


# ----------------------------------------------------------------------------------------------------------------- admin
@router.get("/admin/marketing/attribution")
async def admin_attribution(admin: dict = Depends(require_admin)):
    """Read-only: the rule in force and oversight counts. Changing the rule needs an owner decision and a reviewed code change."""
    return {"policy": {"model": ATTRIBUTION_MODEL, "window_days": ATTRIBUTION_WINDOW.days, "decision": DECISION},
            "public": public_policy(), "links": await db.hg_links.count_documents({}),
            "active_links": await db.hg_links.count_documents({"status": "active"}),
            "open_link_openings": await db.attribution_candidates.count_documents({"expires_at": {"$gt": _ts(_now_dt())}}),
            "customers_with_winner": await db.referral_winners.count_documents({}),
            "attributed_orders": await db.orders.count_documents({"marketing.attribution_model": ATTRIBUTION_MODEL,
                                                                  "seller_user_id": {"$ne": None}}),
            "change_note": "The attribution rule was set by the founder (work order 2026-12-10, replacing OD-P08-01). Changing it "
                           "needs a new owner decision and a reviewed code change; there is no setting for it."}


@router.get("/admin/marketing/attribution/customers/{customer_id}")
async def admin_customer_attribution(customer_id: str, admin: dict = Depends(require_admin)):
    """Read-only, for support and disputes: the customer's winner (if any), the link openings recorded on the account (newest
    first) and any earlier OD-P08-01 record."""
    now = _ts(_now_dt())
    openings = await db.attribution_candidates.find({"customer_id": customer_id}, {"_id": 0}).sort([("opened_at", -1)]).to_list(50)
    for r in openings:
        r["counts_now"] = r["expires_at"] > now
    earlier = await db.customer_attributions.find({"customer_id": customer_id}, {"_id": 0}).sort([("first_valid_at", -1)]).to_list(20)
    return {"customer_id": customer_id, "winner": await referral_winner(customer_id), "link_openings": openings,
            "earlier_first_valid_records": earlier, "window_days": ATTRIBUTION_WINDOW.days}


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
