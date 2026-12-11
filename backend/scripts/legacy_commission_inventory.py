"""READ-ONLY legacy-commission inventory (owner work order 2026-12-11, Part 3).

Prints a reconciliation of the retired rules (team, inviter, v1 direct) next to the current 30 % benefit and 10 % product-link
records, the actual payments (paid withdrawals), wallet totals and the invitation structure. It never writes anything.

    MONGO_URL=mongodb://127.0.0.1:27018 DB_NAME=<db> python scripts/legacy_commission_inventory.py [--json]

SAFETY: refuses any MongoDB that is not on this machine (127.0.0.1 / localhost). Running it on production is an owner step: use a
read-only database user and remove the guard deliberately in a reviewed change - never from here.
"""
import asyncio
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))


def _guard():
    url = os.environ.get("MONGO_URL", "")
    if not any(h in url for h in ("127.0.0.1", "localhost")):
        raise SystemExit("refusing: this inventory runs only against a MongoDB on this machine (127.0.0.1 / localhost)")
    if not os.environ.get("DB_NAME"):
        raise SystemExit("refusing: set DB_NAME")


def _rs(p):
    return f"Rs {p / 100:,.2f}"


def main():
    _guard()
    os.environ.setdefault("JWT_SECRET", "inventory-read-only-" + "x" * 40)
    from hg_admin import legacy_inventory
    inv = asyncio.run(legacy_inventory())
    if "--json" in sys.argv:
        print(json.dumps(inv, indent=2))
        return
    print(f"Legacy-commission inventory - database {os.environ['DB_NAME']} (read-only)\n")
    print(f"{'kind':26} {'records':>8} {'credited':>16} {'reversed':>14} {'released (net)':>16} {'pending (net)':>15} {'held (net)':>13}")
    for k, b in inv["commissions"].items():
        print(f"{k:26} {b['records']:>8} {_rs(b['amount_paise']):>16} {_rs(b['reversed_paise']):>14} {_rs(b['released_net_paise']):>16} "
              f"{_rs(b['pending_net_paise']):>15} {_rs(b['held_net_paise']):>13}")
    ap = inv["actual_payments"]
    print(f"\nActual payments: {ap['paid_withdrawals']} paid withdrawals, {_rs(ap['paid_withdrawals_paise'])}")
    w = inv["wallets_now"]
    print(f"Wallets now: available {_rs(w['available_paise'])}, pending {_rs(w['pending_paise'])}")
    s = inv["invitation_structure"]
    print(f"Invitation structure: {s['referral_relationships']} relationships, {s['accounts_with_inviter_link']} accounts with an inviter "
          f"link, {s['admin_referral_codes']} admin referral codes")
    p = inv["still_payable_from_retired_rules_paise"]
    print(f"Still payable from retired rules: inviter pending {_rs(p['legacy_inviter_pending'])}, v1 direct pending "
          f"{_rs(p['legacy_direct_v1_pending'])}, team held {_rs(p['legacy_team_held'])}")
    print("\n" + inv["deletion"])


if __name__ == "__main__":
    main()
