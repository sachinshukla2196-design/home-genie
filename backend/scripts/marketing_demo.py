"""Programme 08 - demo catalogue items for the HomeGenie product-sharing panel (LOCAL TESTING ONLY).

    python scripts/marketing_demo.py seed             adds a few clearly labelled demo items
    python scripts/marketing_demo.py cleanup          removes them

SAFETY
- Runs ONLY against the isolated local test MongoDB (127.0.0.1:27018 / localhost:27018) and a database whose name ends in "_test".
  It refuses anything else, so it can never touch production.
- Demo items are written to their own collection `marketing_demo_products`, never to `products`: they cannot appear in the shop,
  be ordered, reserve stock, create a vendor settlement, a commission, a wallet entry or any customer-facing record.
- The panel lists them only when the API runs with MARKETING_DEMO_CATALOGUE=1 AND there is no real eligible product, and every
  item is labelled "Demo". Real vendor products replace them automatically (as soon as one is on sale, demo items are not shown).
"""
import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))


def guard() -> None:
    url, name = os.environ.get("MONGO_URL", ""), os.environ.get("DB_NAME", "")
    if "127.0.0.1:27018" not in url and "localhost:27018" not in url:
        raise SystemExit("refusing: demo items are written only to the isolated local test MongoDB (127.0.0.1:27018)")
    if not name.endswith("_test"):
        raise SystemExit("refusing: DB_NAME must be a dedicated *_test database")


ITEMS = [
    {"id": "demo-saree", "name": "Demo item - cotton saree (not for sale)", "category": "Sarees", "price": 0, "image": None},
    {"id": "demo-kurta", "name": "Demo item - kurta (not for sale)", "category": "Fashion Products", "price": 0, "image": None},
    {"id": "demo-cleaner", "name": "Demo item - floor cleaner (not for sale)", "category": "Household Essentials", "price": 0, "image": None},
]


async def main(cmd: str) -> None:
    from core import db
    if cmd == "seed":
        for it in ITEMS:
            await db.marketing_demo_products.update_one({"id": it["id"]}, {"$set": {**it, "demo": True}}, upsert=True)
        print(f"seeded {len(ITEMS)} demo items into marketing_demo_products")
    elif cmd == "cleanup":
        res = await db.marketing_demo_products.delete_many({"demo": True})
        print(f"removed {res.deleted_count} demo items")
    else:
        raise SystemExit("usage: marketing_demo.py seed|cleanup")


if __name__ == "__main__":
    guard()
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else ""))
