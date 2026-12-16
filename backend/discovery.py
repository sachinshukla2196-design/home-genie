"""Product discovery (Batch 13, Phase 11): server-side search, filters, sorting, paging, suggestions, facets, related products and
"recently viewed" look-ups. Every query starts from the shop rule (approved, active, not archived — shop_routes.SHOP_VISIBLE) and
returns the shop projection (P_SHOP), so nothing that is not for sale, and no internal field, can leak through search.

Text search uses the `products_text` index ($text, weighted: name > brand / keywords > sub-category > short description); filters
use the `products_shop_category_price` index. No external search service is used.

Shop page (owner work order 2026-12-11): when the word search finds nothing (a partial word, a SKU, a colour, a category name or a
phrase from the full description), the same query falls back to an escaped case-insensitive "contains" match over name, description,
category, sub-category, SKU (product and variant), brand, keywords and the filterable attributes. `sort=featured` puts products the
admin has placed in a LIVE "Featured products" merchandising section first (in that order), then in-stock, then newest - no invented
popularity. `GET /catalog/tree` gives the sidebar: the four pillars with their sub-categories and live product counts.
"""
import re
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from core import db

router = APIRouter(prefix="/api", tags=["discovery"])
SORTS = {"relevance": None, "featured": None, "newest": [("created_at", -1)], "price_asc": [("selling_price", 1)],
         "price_desc": [("selling_price", -1)], "name": [("name", 1)]}
# Attributes a shopper can filter on (product attributes, and the same keys on variants)
FACET_KEYS = ("colour", "fabric", "pattern", "material", "occasion", "gender", "fit", "size", "skin_type", "hair_type", "product_type")
CONTAINS_FIELDS = ("name", "name_hi", "description", "short_description", "category", "subcategory", "sku", "variants.sku", "brand",
                   "keywords") + tuple(f"attributes.{k}" for k in FACET_KEYS) + tuple(f"variants.attributes.{k}" for k in ("colour", "size", "shade"))
MAX_PAGE = 48


def _base() -> dict:
    from shop_routes import SHOP_VISIBLE
    return dict(SHOP_VISIBLE)


def _attr_filters(request: Request) -> list:
    """`attr.<key>=value` query parameters (repeatable, any-of) -> attribute filters on keys the catalogue knows. A value matches
    the product's own attribute or any of its variants' (e.g. a size that exists as a variant)."""
    from catalogue import ATTRIBUTE_SPECS, VARIANT_ATTRIBUTES
    known = {k for spec in ATTRIBUTE_SPECS.values() for k in spec} | set(VARIANT_ATTRIBUTES)
    out = {}
    for k, v in request.query_params.multi_items():
        if not k.startswith("attr."):
            continue
        key = k[5:]
        if key not in known:
            raise HTTPException(status_code=400, detail=f"Unknown filter '{key}'.")
        out.setdefault(key, []).append(v[:60])
    return [{"$or": [{f"attributes.{k}": {"$in": v}}, {f"variants.attributes.{k}": {"$in": v}}]} for k, v in out.items()]


def _contains(text: str) -> dict:
    from pagination import text_filter
    tf = text_filter(text)
    return {"$or": [{f: tf} for f in CONTAINS_FIELDS]}


async def _featured_ids() -> list:
    """Product ids of LIVE 'featured_products' merchandising sections, in section and pick order."""
    from merchandising import _live_filter
    from datetime import datetime, timezone
    rows = await db.merch_sections.find({**_live_filter(datetime.now(timezone.utc).isoformat()), "kind": "featured_products"},
                                        {"_id": 0, "product_ids": 1}).sort([("position", 1), ("created_at", 1)]).to_list(30)
    out = []
    for r in rows:
        out += [i for i in (r.get("product_ids") or []) if i not in out]
    return out


@router.get("/catalog/search")
async def search(request: Request, q: Optional[str] = None, category: Optional[str] = None, subcategory: Optional[str] = None,
                 brand: Optional[List[str]] = Query(default=None), min_price: Optional[float] = None, max_price: Optional[float] = None,
                 in_stock: bool = False, sort: str = "relevance", page: int = 1, page_size: int = 24):
    from shop_routes import P_SHOP
    from pagination import page_meta
    if sort not in SORTS:
        raise HTTPException(status_code=400, detail="sort must be relevance, featured, newest, price_asc, price_desc or name.")
    page, page_size = max(int(page or 1), 1), min(max(int(page_size or 24), 1), MAX_PAGE)
    flt = _base()
    if category:
        flt["category"] = category
    if subcategory:
        flt["subcategory"] = subcategory
    if brand:
        flt["brand"] = {"$in": [b[:60] for b in brand][:20]}
    price = {}
    if min_price is not None:
        price["$gte"] = min_price
    if max_price is not None:
        price["$lte"] = max_price
    if price:
        flt["selling_price"] = price
    if in_stock:
        flt["stock"] = {"$gt": 0}
    attrs = _attr_filters(request)
    if attrs:
        flt["$and"] = attrs
    text = (q or "").strip()[:80]
    proj = dict(P_SHOP)
    match = None
    if text:
        sku_q = None
        sku_like = bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]{1,39}", text)) and any(ch.isdigit() for ch in text)
        if sku_like:
            rx = {"$regex": f"^{re.escape(text)}$", "$options": "i"}
            sku_q = {"$or": [{"sku": rx}, {"variants.sku": rx}]}           # an exact SKU wins over word matches on its parts
        total = await db.products.count_documents({**flt, **sku_q}) if sku_q else 0
        # A code with a separator and a digit (e.g. DEMO-HOU-007) is never word-searched: the text index would split it into
        # "demo", "hou", "007" and list unrelated products when that SKU is not on sale (owner work order 2026-12-15). It goes to
        # the escaped "contains" match instead, so a partial code such as DEMO-HOU still lists that range.
        code_like = sku_like and any(ch in "-._" for ch in text)
        if total:
            match = "sku"
            flt.update(sku_q)
        elif not code_like and (total := await db.products.count_documents({**flt, "$text": {"$search": text}})):
            match = "words"
            flt["$text"] = {"$search": text}
            proj = {**proj, "score": {"$meta": "textScore"}}
        else:                                   # partial word, SKU, colour, category or description phrase
            match = "contains"
            flt["$and"] = flt.get("$and", []) + [_contains(text)]
            total = await db.products.count_documents(flt)
    else:
        total = await db.products.count_documents(flt)
    skip = (page - 1) * page_size
    if sort == "featured":
        ids = await _featured_ids()
        pipe = [{"$match": flt}, {"$addFields": {"_feat": {"$indexOfArray": [ids, "$id"]}}},
                {"$addFields": {"_feat": {"$cond": [{"$lt": ["$_feat", 0]}, 10 ** 6, "$_feat"]}, "_in": {"$cond": [{"$gt": ["$stock", 0]}, 0, 1]}}},
                {"$sort": {"_feat": 1, "_in": 1, "created_at": -1, "id": 1}}, {"$skip": skip}, {"$limit": page_size},
                {"$project": {k: v for k, v in proj.items() if k != "score"}}]
        items = [{k: v for k, v in it.items() if k not in ("_feat", "_in")} for it in await db.products.aggregate(pipe).to_list(page_size)]
    else:
        order = SORTS[sort] or ([("score", {"$meta": "textScore"})] if match == "words" else [("created_at", -1)])
        cur = db.products.find(flt, proj).sort(order + [("id", 1)]).skip(skip).limit(page_size)
        items = await cur.to_list(page_size)
    for it in items:
        it.pop("score", None)
    return {"items": items, **page_meta(total, page, page_size), "sort": sort, "match": match}


@router.get("/catalog/tree")
async def tree():
    """The shop sidebar: every pillar with its sub-categories and the number of products on sale in each (zero counts included
    for pillars, so the four always show)."""
    from catalogue import PILLARS
    rows = await db.products.aggregate([{"$match": _base()},
                                        {"$group": {"_id": {"c": "$category", "s": "$subcategory"}, "n": {"$sum": 1}}}]).to_list(500)
    out = {c: {"category": c, "count": 0, "subcategories": []} for c in PILLARS}
    for r in rows:
        c, sub = r["_id"].get("c"), r["_id"].get("s")
        if c not in out:
            continue
        out[c]["count"] += r["n"]
        if sub:
            out[c]["subcategories"].append({"name": sub, "count": r["n"]})
    for v in out.values():
        v["subcategories"].sort(key=lambda x: x["name"])
    return {"categories": list(out.values()), "total": sum(v["count"] for v in out.values())}


@router.get("/catalog/facets")
async def facets(category: Optional[str] = None):
    """Brands, price range, sub-categories and attribute values that actually exist among products on sale."""
    match = _base()
    if category:
        match["category"] = category
    rows = await db.products.aggregate([
        {"$match": match},
        {"$group": {"_id": None, "min": {"$min": "$selling_price"}, "max": {"$max": "$selling_price"},
                    "brands": {"$addToSet": "$brand"}, "subs": {"$addToSet": "$subcategory"}, "n": {"$sum": 1}}}]).to_list(1)
    attrs = {}
    from catalogue_templates import TEMPLATES
    keys = ([f["key"] for g in (TEMPLATES.get(category) or {}).get("groups", []) for f in g["fields"] if f["type"] in ("select", "text", "multi")
             and f["key"] in FACET_KEYS] if category else list(FACET_KEYS))     # the whole shop: the shared keys (colour, size, ...)
    for k in keys:
        vals = await db.products.distinct(f"attributes.{k}", match) + await db.products.distinct(f"variants.attributes.{k}", match)
        vals = sorted({v for v in vals if isinstance(v, str) and v.strip()})[:30]
        if vals:
            attrs[k] = vals
    r = rows[0] if rows else {"min": None, "max": None, "brands": [], "subs": [], "n": 0}
    return {"count": r["n"], "price": {"min": r["min"], "max": r["max"]},
            "brands": sorted(b for b in r["brands"] if b)[:50], "subcategories": sorted(s for s in r["subs"] if s), "attributes": attrs}


@router.get("/catalog/suggest")
async def suggest(q: str = ""):
    """Up to 8 product names plus matching brands and categories for the search box (prefix-friendly, escaped)."""
    from pagination import text_filter
    text = (q or "").strip()[:60]
    if len(text) < 2:
        return {"products": [], "brands": [], "categories": []}
    tf = text_filter(text)
    base = _base()
    prods = await db.products.find({**base, "$or": [{"name": tf}, {"brand": tf}, {"keywords": tf}]}, {"_id": 0, "id": 1, "name": 1, "images": 1,
                                                                                                    "selling_price": 1}).limit(8).to_list(8)
    brands = sorted({b for b in await db.products.distinct("brand", {**base, "brand": tf}) if b})[:5]
    from catalogue import PILLARS
    cats = [c for c in PILLARS if text.lower() in c.lower()]
    return {"products": [{"id": p["id"], "name": p["name"], "image": (p.get("images") or [None])[0], "price": p.get("selling_price")} for p in prods],
            "brands": brands, "categories": cats}


@router.get("/catalog/products/{product_id}/related")
async def related(product_id: str, limit: int = 8):
    """Products on sale from the same sub-category (then category), in stock first, excluding the product itself."""
    from shop_routes import P_SHOP
    limit = min(max(limit, 1), 12)
    p = await db.products.find_one({"id": product_id}, {"_id": 0, "category": 1, "subcategory": 1})
    if not p:
        raise HTTPException(status_code=404, detail="Product not found.")
    out, seen = [], {product_id}
    for flt in ([{"subcategory": p.get("subcategory")}] if p.get("subcategory") else []) + [{"category": p.get("category")}]:
        rows = await db.products.find({**_base(), **flt, "id": {"$nin": list(seen)}}, P_SHOP).sort([("stock", -1), ("created_at", -1)]) \
            .limit(limit - len(out)).to_list(limit)
        for r in rows:
            seen.add(r["id"])
            out.append(r)
        if len(out) >= limit:
            break
    return {"items": out}


@router.get("/catalog/products")
async def by_ids(ids: str = ""):
    """Products on sale by id, in the order given (e.g. a shopper's recently viewed list kept in their own browser). Max 20."""
    from shop_routes import P_SHOP
    wanted = [x for x in (ids or "").split(",") if x.strip()][:20]
    rows = {r["id"]: r for r in await db.products.find({**_base(), "id": {"$in": wanted}}, P_SHOP).to_list(20)}
    return {"items": [rows[i] for i in wanted if i in rows]}
