"""HOME GENIES — remove obsolete MLM / recruitment / legacy-commission RECORDS from a LOCAL development or test database.

Owner work order 2026-12-15 (Phase 4), with the owner's written authorisation for local beta/test databases only:
  "Remove only obsolete MLM, recruitment, downline and legacy commission logic and records. Preserve valid demo products,
   vendors, accounts, orders and test scenarios. Back up each local database separately. Never modify production data."

What is removed (and nothing else):
  * commissions of the retired rules: COMMISSION_TEAM (team / downline), COMMISSION_REFERRAL (inviter), COMMISSION_DIRECT (the
    v1 30 % link commission that the current model replaced);
  * the wallet ledger rows those commissions created (their credit, release and clawback rows, matched by op_key);
  * distribution plans made only of those commissions;
  * inviter relationships (referral_relationships) and the sponsor fields on accounts (sponsor_id, sponsor_user_id,
    sponsor_distributor_id).
Each affected wallet is then RECOMPUTED from its remaining ledger rows (wallet_reconcile.expected_aggregates). If any balance
would go below zero (e.g. points already withdrawn that came from a legacy commission), NOTHING is changed for that database and
the user is reported: paid withdrawals are transaction evidence and are never touched.

Kept: products, vendors, accounts, orders, current-model commissions (HG_PURCHASE_BENEFIT, HG_LINK_COMMISSION), referral winners,
withdrawals, audit logs (append-only: one entry is ADDED describing the run), notifications, every other collection.

Safety:
  * local only: mongodb:// (never +srv) to 127.0.0.1 / localhost / a local container name; the database name must be
    `homegenies_local` or end in `_test`;
  * a VERIFIED backup is required: --manifest from scripts/local_db_backup.sh for this database (verified_restore true, made in
    the last 24 h) and the live collection counts must still equal the counts in that manifest (nothing changed since);
  * dry run by default; --apply to change data. A run record is written to `legacy_cleanup_runs`.

    python scripts/legacy_mlm_cleanup.py --mongo-url mongodb://127.0.0.1:27018 --db homegenies_demo_test --manifest <file> [--apply]
"""
import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from pymongo import MongoClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from wallet_reconcile import expected_aggregates  # noqa: E402  (pure function, no database at import)

LEGACY_TYPES = ("COMMISSION_TEAM", "COMMISSION_REFERRAL", "COMMISSION_DIRECT")
SPONSOR_FIELDS = ("sponsor_id", "sponsor_user_id", "sponsor_distributor_id")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "hg-mongo", "hg-test-mongo"}
WALLET_FIELDS = ("available_balance", "pending_balance", "total_earned", "total_withdrawn")


def guard(url: str, name: str) -> None:
    u = urlparse(url)
    if u.scheme != "mongodb" or (u.hostname or "") not in LOCAL_HOSTS:
        sys.exit(f"refusing: {u.scheme}://{u.hostname} is not a local MongoDB (allowed hosts: {sorted(LOCAL_HOSTS)})")
    if not (name == "homegenies_local" or name.endswith("_test")):
        sys.exit(f"refusing: '{name}' is not a local development/test database (homegenies_local or *_test)")


def check_manifest(db, path: str) -> dict:
    if not path or not os.path.isfile(path):
        sys.exit("refusing: a backup manifest (--manifest) from scripts/local_db_backup.sh is required")
    m = json.load(open(path))
    if m.get("database") != db.name or m.get("verified_restore") is not True:
        sys.exit(f"refusing: the manifest is for '{m.get('database')}' or its restore was not verified")
    made = datetime.fromisoformat(m["created_at"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) - made > timedelta(hours=24):
        sys.exit("refusing: the backup is older than 24 hours; take a new one")
    if not os.path.isfile(m["archive"]) or os.path.getsize(m["archive"]) != m["bytes"]:
        sys.exit("refusing: the backup archive named in the manifest is missing or changed")
    live = {c: db[c].count_documents({}) for c in sorted(db.list_collection_names()) if not c.startswith("system.")}
    if live != m["counts"]:
        changed = sorted(c for c in set(live) | set(m["counts"]) if live.get(c) != m["counts"].get(c))
        sys.exit(f"refusing: the database changed since the backup ({', '.join(changed[:8])}); take a new backup first")
    return m


def plan(db, keep_users=()) -> dict:
    comms = list(db.commissions.find({"type": {"$in": list(LEGACY_TYPES)}, "user_id": {"$nin": list(keep_users)}},
                                     {"_id": 1, "id": 1, "user_id": 1, "type": 1, "status": 1, "amount_paise": 1, "order_id": 1}))
    ids = [c.get("id") or c["_id"] for c in comms]
    keys = set(ids) | {f"release:{i}" for i in ids}
    claw = re.compile(r"^clawback:.*:(" + "|".join(re.escape(i) for i in ids) + r")$") if ids else None
    rows = []
    for r in db.wallet_transactions.find({"$or": [{"op_key": {"$exists": True}}, {"type": {"$in": list(LEGACY_TYPES)}}]},
                                         {"_id": 1, "op_key": 1, "type": 1, "user_id": 1, "reference": 1}):
        k = r.get("op_key") or ""
        if r.get("user_id") in keep_users:
            continue
        if k in keys or (claw and claw.match(k)) or (not k and r.get("type") in LEGACY_TYPES):
            rows.append(r)
    plans = [p["_id"] for p in db.commission_plans.find({}, {"_id": 1, "items.type": 1, "items.user_id": 1})
             if p.get("items") and all(i.get("type") in LEGACY_TYPES and i.get("user_id") not in keep_users for i in p["items"])]
    users = sorted({c["user_id"] for c in comms if c.get("user_id")} | {r["user_id"] for r in rows if r.get("user_id")})
    row_ids = {r["_id"] for r in rows}
    wallets, negative = {}, []
    for uid in users:
        remaining = [r for r in db.wallet_transactions.find({"user_id": uid}) if r["_id"] not in row_ids]
        exp = expected_aggregates(remaining)
        wallets[uid] = exp
        if any(v < 0 for v in exp.values()):
            negative.append({"user_id": uid, **exp})
    sponsored = db.users.count_documents({"$or": [{f: {"$nin": [None, ""]}} for f in SPONSOR_FIELDS]})
    by_type = {}
    for c in comms:
        by_type.setdefault(c["type"], {"records": 0, "paise": 0})
        by_type[c["type"]]["records"] += 1
        by_type[c["type"]]["paise"] += int(c.get("amount_paise") or 0)
    kept = list(db.commissions.find({"type": {"$in": list(LEGACY_TYPES)}, "user_id": {"$in": list(keep_users)}},
                                    {"_id": 0, "id": 1, "user_id": 1, "type": 1, "status": 1, "amount_paise": 1}))
    return {"kept_for_withdrawals": kept, "commission_ids": ids, "commissions_by_type": by_type, "wallet_row_ids": list(row_ids), "plan_ids": plans,
            "relationships": db.referral_relationships.count_documents({}) if "referral_relationships" in db.list_collection_names() else 0,
            "relationships_collection": "referral_relationships" in db.list_collection_names(),
            "users_with_sponsor_fields": sponsored, "wallets": wallets, "negative_wallets": negative}


def apply(db, p: dict, manifest: dict) -> dict:
    keep_users = sorted({k["user_id"] for k in p["kept_for_withdrawals"]})
    now = datetime.now(timezone.utc).isoformat()
    out = {"commissions_deleted": db.commissions.delete_many({"$or": [{"id": {"$in": p["commission_ids"]}},
                                                                      {"_id": {"$in": p["commission_ids"]}}]}).deleted_count,
           "wallet_rows_deleted": db.wallet_transactions.delete_many({"_id": {"$in": p["wallet_row_ids"]}}).deleted_count,
           "plans_deleted": db.commission_plans.delete_many({"_id": {"$in": p["plan_ids"]}}).deleted_count}
    if p["relationships_collection"]:
        out["relationships_deleted"] = db.referral_relationships.delete_many({}).deleted_count
        db.referral_relationships.drop()
    out["users_unsponsored"] = db.users.update_many({"$or": [{f: {"$exists": True}} for f in SPONSOR_FIELDS]},
                                                    {"$unset": {f: "" for f in SPONSOR_FIELDS}}).modified_count
    n = 0
    for uid, exp in p["wallets"].items():
        sets = {}
        for f in WALLET_FIELDS:
            sets[f + "_paise"] = exp[f]
            sets[f] = round(exp[f] / 100, 2)
        n += db.wallets.update_one({"user_id": uid}, {"$set": {**sets, "updated_at": now}}).modified_count
    out["wallets_recomputed"] = n
    run = {"id": str(uuid.uuid4()), "at": now, "kind": "legacy_mlm_cleanup", "authorised_by": "owner work order 2026-12-15",
           "backup": {"archive": manifest["archive"], "sha256": manifest["sha256"]},
           "removed_by_type": p["commissions_by_type"], "kept_for_withdrawals": p["kept_for_withdrawals"], **out}
    db.legacy_cleanup_runs.insert_one(dict(run))
    db.audit_logs.insert_one({"id": str(uuid.uuid4()), "action": "legacy_mlm_records_removed", "entity_type": "database",
                              "entity_id": db.name, "user_id": None, "actor": "script:legacy_mlm_cleanup", "created_at": now,
                              "new_value": {k: v for k, v in run.items() if k not in ("id",)}})
    return run


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mongo-url", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--keep-funded-withdrawals", action="store_true",
                    help="keep the legacy records of users whose withdrawals (paid or requested) were funded by them; clean the rest")
    a = ap.parse_args()
    guard(a.mongo_url, a.db)
    db = MongoClient(a.mongo_url, serverSelectionTimeoutMS=5000)[a.db]
    manifest = check_manifest(db, a.manifest)
    p = plan(db)
    keep = []
    while a.keep_funded_withdrawals and p["negative_wallets"]:
        keep = sorted(set(keep) | {w["user_id"] for w in p["negative_wallets"]})
        p = plan(db, keep)
    summary = {"database": a.db, "legacy_commissions": p["commissions_by_type"], "wallet_rows": len(p["wallet_row_ids"]),
               "plans": len(p["plan_ids"]), "relationships": p["relationships"],
               "relationships_collection": p["relationships_collection"], "users_with_sponsor_fields": p["users_with_sponsor_fields"],
               "wallets_to_recompute": len(p["wallets"]), "negative_wallets": p["negative_wallets"],
               "kept_users": keep, "kept_legacy_records": p["kept_for_withdrawals"]}
    print(json.dumps(summary, indent=1))
    if p["negative_wallets"]:
        sys.exit("NOT APPLIED: some wallets would go below zero without the legacy records (see negative_wallets). Nothing changed.")
    if not a.apply:
        print("dry run: nothing changed (add --apply)")
        return
    print(json.dumps(apply(db, p, manifest), indent=1, default=str))


if __name__ == "__main__":
    main()
