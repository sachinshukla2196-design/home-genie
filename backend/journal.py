"""Phase 5 (instruction section 12) - the central double-entry journal.

ONE journal (`journal_entries`) for the whole business. Every entry:
  * has lines on named accounts (ACCOUNTS), each line exactly one of debit / credit, integer paise > 0;
  * BALANCES: total debits == total credits. An unbalanced entry is refused at write time (UnbalancedEntry) and nothing is stored;
  * references its SOURCE (order, refund event, vendor-ledger row, wallet-ledger row, settlement, withdrawal...);
  * is APPEND-ONLY: this module has no update or delete. The entry id is its business key, so posting the same source twice
    stores it once (retries, concurrent sweeps). A correction is always a NEW entry (the source systems already post corrections
    as new rows - reversals, clawbacks, adjustments - and each becomes its own journal entry).

HOW IT IS FED - without rewriting the money paths that are already tested (risk rule of the work order)
The existing money records are themselves immutable and idempotent: vendor_ledger (vendor money), wallet_transactions (HomeGenie
money), orders (paid_at), order_refunds (completed customer refunds). `sync()` turns each final source record into exactly one
balanced journal entry, keyed by that record. The release job runs it; finance can run it on demand. Nothing in the sources is
changed. `reconcile()` proves the journal agrees with every source (vendor payables, HomeGenie wallets, collections).

WHAT IS NOT INVENTED: amounts are exactly what the sources record. GST stays inside the values the sources carry (vendor sales are
GST-inclusive line values); no GST remittance, fee split or commercial rule is assumed here. Money that no source allocates (for
example the platform's own products, or collections whose vendor sale is not posted) stays visible in `clearing:orders` - it is
reported, never hidden or guessed.
"""
import logging
from typing import Optional

from pymongo.errors import DuplicateKeyError

from core import db, now_iso
from money import paise_of

logger = logging.getLogger("homegenies")

# account -> (kind, label). kind decides the natural sign of a balance: asset/expense = debit - credit; liability/revenue = credit - debit
ACCOUNTS = {
    "cash:gateway": ("asset", "Online collections (payment gateway)"),
    "cash:cod": ("asset", "Cash-on-delivery collections (not yet deposited)"),
    "cash:bank": ("asset", "Home Genies Administration bank (payouts made)"),
    "clearing:orders": ("liability", "Collections not yet allocated (order clearing)"),
    "vendor:payable": ("liability", "Vendor payables"),
    "hg:pending": ("liability", "HomeGenie earnings - pending (in return window)"),
    "hg:available": ("liability", "HomeGenie earnings - available"),
    "hg:reserved": ("liability", "HomeGenie earnings - reserved for withdrawals / redemptions"),
    "rewards:payable": ("liability", "Rewards owed (points redeemed for rewards)"),
    "revenue:vendor_commission": ("revenue", "Admin revenue - vendor commission (by approved agreement)"),
    "revenue:cod_fee": ("revenue", "Admin revenue - cash handling (COD) fee"),
    "expense:hg_link_commission": ("expense", "HomeGenie 10% sharing commission"),
    "expense:hg_purchase_benefit": ("expense", "HomeGenie 30% personal purchase benefit"),
    "expense:hg_legacy_commission": ("expense", "Legacy commission (retired model, historical orders)"),
    "expense:hg_manual_credit": ("expense", "Manual HomeGenie credits (Super Admin approved)"),
    "expense:hg_other": ("expense", "Other HomeGenie wallet movements"),
    "expense:vendor_adjustments": ("expense", "Vendor ledger adjustments (Super Admin approved)"),
}

LINK_TYPES = {"HG_LINK_COMMISSION", "COMMISSION_REFERRAL"}
BENEFIT_TYPES = {"HG_PURCHASE_BENEFIT", "COMMISSION_DIRECT"}
HOLD_TYPES = ("WITHDRAWAL", "REWARD_REDEMPTION")


class UnbalancedEntry(ValueError):
    """Raised before anything is stored when an entry does not balance or uses an unknown account / bad amount."""


def _check(lines: list) -> int:
    if not lines:
        raise UnbalancedEntry("an entry needs lines")
    dr = cr = 0
    for ln in lines:
        if ln.get("account") not in ACCOUNTS:
            raise UnbalancedEntry(f"unknown account {ln.get('account')!r}")
        d, c = ln.get("debit", 0), ln.get("credit", 0)
        if not (isinstance(d, int) and isinstance(c, int)) or d < 0 or c < 0 or (d > 0) == (c > 0):
            raise UnbalancedEntry(f"each line is exactly one positive integer debit or credit: {ln}")
        dr += d
        cr += c
    if dr != cr:
        raise UnbalancedEntry(f"debits {dr} != credits {cr}")
    return dr


def dr(account: str, paise: int, party: Optional[str] = None) -> dict:
    return {"account": account, "debit": int(paise), "credit": 0, **({"party": party} if party else {})}


def cr(account: str, paise: int, party: Optional[str] = None) -> dict:
    return {"account": account, "debit": 0, "credit": int(paise), **({"party": party} if party else {})}


async def post(key: str, kind: str, lines: list, source: dict, at: Optional[str] = None, memo: str = "") -> tuple:
    """Store one balanced entry once. Returns (entry, created). A different entry under an existing key is refused (never
    overwritten) and logged as a conflict for finance."""
    lines = [ln for ln in lines if ln.get("debit", 0) or ln.get("credit", 0)]          # zero lines carry no information
    total = _check(lines)
    entry = {"_id": key, "id": key, "kind": kind, "lines": lines, "total_paise": total, "source": source, "at": at or now_iso(),
             "posted_at": now_iso(), "memo": memo}
    try:
        await db.journal_entries.insert_one(dict(entry))
        return entry, True
    except DuplicateKeyError:
        existing = await db.journal_entries.find_one({"_id": key})
        if existing and existing.get("lines") != lines:
            logger.error("journal conflict on %s: stored entry differs from the source mapping; nothing overwritten", key)
            raise UnbalancedEntry(f"conflict: {key} is already posted with different lines")
        return existing, False


# ------------------------------------------------------------------------------------------------ source -> entry mappings (pure)
def collection_entry(order: dict) -> Optional[tuple]:
    """A confirmed customer payment (online captured or COD cash confirmed): the whole amount collected by Home Genies."""
    if not order.get("paid_at"):
        return None
    total = paise_of(order, "total_paise", "total")
    if total <= 0:
        return None
    fee = paise_of(order, "cod_fee_paise", "cod_fee") if order.get("payment_method") == "cod" else 0
    fee = max(min(fee, total), 0)
    cash = "cash:cod" if order.get("payment_method") == "cod" else "cash:gateway"
    lines = [dr(cash, total, order["id"]), cr("clearing:orders", total - fee, order["id"]), cr("revenue:cod_fee", fee, order["id"])]
    return (f"collect:{order['id']}", "customer_collection", lines,
            {"type": "order_payment", "order_id": order["id"], "order_number": order.get("order_number"),
             "method": order.get("payment_method")}, order["paid_at"])


def refund_entry(event: dict, order: dict) -> Optional[tuple]:
    """A completed customer refund: the money goes back out of the account it came into."""
    if event.get("status") != "completed" or event.get("excess_only"):
        return None             # excess COD cash returned is not part of the recorded collection (reported by sync, not posted)
    amt = paise_of(event, "amount_paise", "amount")
    if amt <= 0:
        return None
    cash = "cash:cod" if order.get("payment_method") == "cod" else "cash:gateway"
    return (f"refund:{event['id']}", "customer_refund", [dr("clearing:orders", amt, order["id"]), cr(cash, amt, order["id"])],
            {"type": "order_refund", "refund_event": event["id"], "order_id": order["id"], "order_number": order.get("order_number")},
            event.get("completed_at") or event.get("created_at"))


def vendor_entry(row: dict) -> Optional[tuple]:
    """One vendor-ledger row (sale, reversal, refund share, commission, adjustment, settlement paid)."""
    amt, vid, t = int(row.get("amount_paise") or 0), row["vendor_id"], row.get("type")
    if amt == 0:
        return None
    a = abs(amt)
    oid = row.get("order_id")
    if t == "SALE_COLLECTED":
        lines = [dr("clearing:orders", a, oid), cr("vendor:payable", a, vid)]
    elif t in ("SALE_REVERSAL", "REFUND"):
        lines = [dr("vendor:payable", a, vid), cr("clearing:orders", a, oid)] if amt < 0 else \
            [dr("clearing:orders", a, oid), cr("vendor:payable", a, vid)]
    elif t == "COMMISSION":
        lines = [dr("vendor:payable", a, vid), cr("revenue:vendor_commission", a)] if amt < 0 else \
            [dr("revenue:vendor_commission", a), cr("vendor:payable", a, vid)]
    elif t == "ADJUSTMENT":
        lines = [dr("expense:vendor_adjustments", a), cr("vendor:payable", a, vid)] if amt > 0 else \
            [dr("vendor:payable", a, vid), cr("expense:vendor_adjustments", a)]
    elif t == "SETTLEMENT_PAID":
        lines = [dr("vendor:payable", a, vid), cr("cash:bank", a)] if amt < 0 else [dr("cash:bank", a), cr("vendor:payable", a, vid)]
    else:
        return None
    key = row.get("source_key") or row["id"]
    return (f"vendor:{key}", f"vendor_{t.lower()}", lines, {"type": "vendor_ledger", "entry_id": row["id"], "vendor_id": vid,
                                                            "order_id": oid, "ledger_type": t}, row.get("created_at"))


def _earning_account(ctype: Optional[str]) -> str:
    if ctype in LINK_TYPES:
        return "expense:hg_link_commission"
    if ctype in BENEFIT_TYPES:
        return "expense:hg_purchase_benefit"
    return "expense:hg_legacy_commission"


async def _commission_type(op_key: str) -> Optional[str]:
    """The commission a release / clawback row belongs to, found by the operation key the commission itself records (keys are not
    parsed: refund event ids contain ':')."""
    if op_key.startswith("release:"):
        c = await db.commissions.find_one({"release.op_key": op_key}, {"_id": 0, "type": 1})
    elif op_key.startswith("clawback:"):
        c = await db.commissions.find_one({"reversal_records.op_key": op_key}, {"_id": 0, "type": 1})
    else:
        return None
    return (c or {}).get("type")


def wallet_entry(row: dict, commission_type: Optional[str] = None) -> Optional[tuple]:
    """One wallet-ledger row, with exactly the effect wallet_reconcile.expected_aggregates gives it. Unknown shapes -> None
    (reported by sync as unmapped, never guessed)."""
    p = paise_of(row, "amount_paise", "amount")
    if p <= 0:
        return None
    uid, t, st, d = row["user_id"], row.get("type"), row.get("status"), row.get("direction")
    if t in HOLD_TYPES:
        if st == "HELD":
            lines = [dr("hg:available", p, uid), cr("hg:reserved", p, uid)]
        elif st == "REJECTED":
            lines = [dr("hg:reserved", p, uid), cr("hg:available", p, uid)]
        elif st == "PAID":
            lines = [dr("hg:reserved", p, uid), cr("cash:bank" if t == "WITHDRAWAL" else "rewards:payable", p)]
        elif st == "FAILED" and t == "WITHDRAWAL":
            lines = [dr("cash:bank", p), cr("hg:available", p, uid)]
        else:
            return None
    elif t == "POINTS_RELEASED":
        lines = [dr("hg:pending", p, uid), cr("hg:available", p, uid)]
    elif t == "COMMISSION_CLAWBACK" and st == "INFO":
        lines = [dr("hg:pending", p, uid), cr(_earning_account(commission_type), p)]
    elif st == "CLAWBACK":
        lines = [dr("hg:available", p, uid), cr(_earning_account(commission_type), p)]
    elif st == "PENDING" and d == "credit":
        lines = [dr(_earning_account(t), p), cr("hg:pending", p, uid)]
    elif st == "CREDITED" and d == "credit":
        lines = [dr("expense:hg_manual_credit" if t == "MANUAL_ADMIN_CREDIT" else "expense:hg_other", p), cr("hg:available", p, uid)]
    elif st == "DEBITED" and d == "debit":
        lines = [dr("hg:available", p, uid), cr("expense:hg_other", p)]
    else:
        return None
    key = row.get("op_key") or row["id"]
    return (f"wallet:{key}", f"hg_{(t or '').lower()}_{(st or '').lower()}", lines,
            {"type": "wallet_ledger", "entry_id": row["id"], "user_id": uid, "wallet_type": t, "status": st,
             "reference": row.get("reference")}, row.get("created_at"))


# ------------------------------------------------------------------------------------------------ sync (idempotent)
async def sync(max_rows: int = 20000) -> dict:
    """Post every final source record that has no journal entry yet. Safe to run any time, any number of times, concurrently."""
    out = {"posted": 0, "already": 0, "not_journaled": {}, "errors": []}
    have = {d["_id"] async for d in db.journal_entries.find({}, {"_id": 1})}

    def skip(reason):
        out["not_journaled"][reason] = out["not_journaled"].get(reason, 0) + 1

    async def put(spec):
        if not spec:
            return
        key = spec[0]
        if key in have:
            out["already"] += 1
            return
        try:
            _, created = await post(*spec)
            out["posted" if created else "already"] += 1
            have.add(key)
        except UnbalancedEntry as e:
            out["errors"].append({"key": key, "error": str(e)})

    async for o in db.orders.find({"paid_at": {"$nin": [None, ""]}}, {"_id": 0}).limit(max_rows):
        await put(collection_entry(o))
    orders = {}
    async for ev in db.order_refunds.find({"status": "completed"}, {"_id": 0}).limit(max_rows):
        if ev.get("excess_only"):
            skip("excess_cod_cash_returned")
            continue
        oid = ev.get("order_id")
        if oid not in orders:
            orders[oid] = await db.orders.find_one({"id": oid}, {"_id": 0, "id": 1, "order_number": 1, "payment_method": 1}) or {}
        if not orders[oid]:
            skip("refund_without_order")
            continue
        await put(refund_entry(ev, orders[oid]))
    async for row in db.vendor_ledger.find({}, {"_id": 0}).limit(max_rows):
        spec = vendor_entry(row)
        if spec is None:
            skip(f"vendor_{row.get('type')}")
        await put(spec)
    async for row in db.wallet_transactions.find({}, {"_id": 0}).limit(max_rows):
        if f"wallet:{row.get('op_key') or row['id']}" in have:
            out["already"] += 1
            continue
        spec = wallet_entry(row, await _commission_type(row.get("op_key") or ""))
        if spec is None:
            skip(f"wallet_{row.get('type')}_{row.get('status')}")
        await put(spec)
    return out


# ------------------------------------------------------------------------------------------------ reports
def _day_after(day: str) -> str:
    """'2026-12-15' -> '2026-12-16': entries are dated by ISO timestamp, so "up to and including the 15th" is "before the 16th"."""
    from datetime import date, timedelta
    return (date.fromisoformat(day[:10]) + timedelta(days=1)).isoformat()


def _signed(kind: str, d: int, c: int) -> int:
    return d - c if kind in ("asset", "expense") else c - d


async def trial_balance(date_from: Optional[str] = None, date_to: Optional[str] = None) -> dict:
    """Account totals over the entries dated in [date_from, date_to] (ISO dates; to is inclusive of that day). Debits must equal
    credits over any period, because every entry balances."""
    q = {}
    if date_from or date_to:
        q["at"] = {}
        if date_from:
            q["at"]["$gte"] = date_from
        if date_to:
            q["at"]["$lt"] = _day_after(date_to)
    acc = {a: {"debit": 0, "credit": 0} for a in ACCOUNTS}
    n = 0
    async for e in db.journal_entries.find(q, {"_id": 0, "lines": 1}):
        n += 1
        for ln in e["lines"]:
            acc[ln["account"]]["debit"] += ln["debit"]
            acc[ln["account"]]["credit"] += ln["credit"]
    rows = [{"account": a, "kind": ACCOUNTS[a][0], "label": ACCOUNTS[a][1], "debit_paise": v["debit"], "credit_paise": v["credit"],
             "balance_paise": _signed(ACCOUNTS[a][0], v["debit"], v["credit"])} for a, v in acc.items()]
    tdr, tcr = sum(r["debit_paise"] for r in rows), sum(r["credit_paise"] for r in rows)
    return {"entries": n, "accounts": rows, "total_debit_paise": tdr, "total_credit_paise": tcr, "balanced": tdr == tcr,
            "date_from": date_from, "date_to": date_to}


async def _party_balances(account: str) -> dict:
    out = {}
    async for e in db.journal_entries.find({"lines.account": account}, {"_id": 0, "lines": 1}):
        for ln in e["lines"]:
            if ln["account"] == account:
                out[ln.get("party")] = out.get(ln.get("party"), 0) + ln["credit"] - ln["debit"]
    return out


async def reconcile() -> dict:
    """Prove the journal agrees with every source system. Mismatches are listed, never corrected here."""
    issues = []
    tb = await trial_balance()
    if not tb["balanced"]:
        issues.append({"check": "journal_balanced", "debit": tb["total_debit_paise"], "credit": tb["total_credit_paise"]})
    async for e in db.journal_entries.find({}, {"_id": 1, "lines": 1}):
        if sum(ln["debit"] for ln in e["lines"]) != sum(ln["credit"] for ln in e["lines"]):
            issues.append({"check": "entry_balanced", "entry": e["_id"]})
    # vendor payables = vendor ledger balance, per vendor
    vp = await _party_balances("vendor:payable")
    async for v in db.vendor_ledger.aggregate([{"$group": {"_id": "$vendor_id", "bal": {"$sum": "$amount_paise"}}}]):
        if vp.get(v["_id"], 0) != v["bal"]:
            issues.append({"check": "vendor_payable", "vendor_id": v["_id"], "journal_paise": vp.get(v["_id"], 0), "ledger_paise": v["bal"]})
    # HomeGenie wallets: available = hg:available; pending (incl. open holds) = hg:pending + hg:reserved, per member
    avail, pend, resv = (await _party_balances("hg:available"), await _party_balances("hg:pending"), await _party_balances("hg:reserved"))
    async for w in db.wallets.find({}, {"_id": 0, "user_id": 1, "available_balance_paise": 1, "pending_balance_paise": 1}):
        u = w["user_id"]
        if avail.get(u, 0) != int(w.get("available_balance_paise") or 0):
            issues.append({"check": "hg_available", "user_id": u, "journal_paise": avail.get(u, 0), "wallet_paise": w.get("available_balance_paise")})
        if pend.get(u, 0) + resv.get(u, 0) != int(w.get("pending_balance_paise") or 0):
            issues.append({"check": "hg_pending", "user_id": u, "journal_paise": pend.get(u, 0) + resv.get(u, 0),
                           "wallet_paise": w.get("pending_balance_paise")})
    # every paid order has its collection entry
    missing = 0
    async for o in db.orders.find({"paid_at": {"$nin": [None, ""]}}, {"_id": 0, "id": 1, "total_paise": 1, "total": 1}):
        if paise_of(o, "total_paise", "total") > 0 and not await db.journal_entries.find_one({"_id": f"collect:{o['id']}"}, {"_id": 1}):
            missing += 1
    if missing:
        issues.append({"check": "collections_missing", "orders": missing})
    clearing = next(r for r in tb["accounts"] if r["account"] == "clearing:orders")["balance_paise"]
    # Phase 5 demo correction: every rupee left in order clearing must be explained per order, or it is an issue.
    explained, unexplained = await _explain_clearing()
    issues.extend({"check": "clearing_unexplained", **row} for row in unexplained)
    return {"ok": not issues, "issues": issues[:200], "issue_count": len(issues), "balanced": tb["balanced"], "entries": tb["entries"],
            "unallocated_collections_paise": clearing, "clearing_explained": explained[:200]}


async def _explain_clearing() -> tuple:
    """Money still held in order clearing, per order. It is collected from the customer but neither allocated to a vendor nor
    refunded. The only legitimate reason is an OPEN refund case for that order (the money is owed back to the customer).
    Returns (explained rows, unexplained rows)."""
    from returns_routes import OPEN_CASE_STATES
    bal: dict = {}
    async for e in db.journal_entries.find({"lines.account": "clearing:orders"}, {"lines": 1}):
        for ln in e["lines"]:
            if ln["account"] == "clearing:orders":
                bal[ln.get("party")] = bal.get(ln.get("party"), 0) + ln["credit"] - ln["debit"]
    explained, unexplained = [], []
    for oid, b in sorted(bal.items(), key=lambda kv: str(kv[0])):
        if not b:
            continue
        o = await db.orders.find_one({"id": oid}, {"_id": 0, "order_number": 1, "status": 1}) or {}
        row = {"order_id": oid, "order_number": o.get("order_number"), "order_status": o.get("status"), "balance_paise": b}
        open_cases = await db.refund_cases.find({"order_id": oid, "status": {"$in": OPEN_CASE_STATES}},
                                                {"_id": 0, "id": 1, "status": 1, "kind": 1, "amount_paise": 1}).to_list(20)
        owed = sum(int(cs.get("amount_paise") or 0) for cs in open_cases)
        if b > 0 and open_cases and owed >= b:
            explained.append({**row, "reason": "owed_to_customer_refund_case_open",
                              "refund_cases": [{"id": cs["id"], "status": cs["status"], "kind": cs.get("kind")} for cs in open_cases]})
        else:
            unexplained.append({**row, "open_refund_paise": owed})
    return explained, unexplained


# ------------------------------------------------------------------------------------------------ financial dashboard
async def summary(date_from: Optional[str] = None, date_to: Optional[str] = None) -> dict:
    """The financial dashboard, computed ONLY from the journal (so every figure reconciles to it): flows over the period and
    positions at its end. Collection-agent expenses are not recorded yet (the COD agent model is pending) and are reported as such."""
    flows = await trial_balance(date_from, date_to)
    position = await trial_balance(None, date_to)
    f = {r["account"]: r for r in flows["accounts"]}
    p = {r["account"]: r["balance_paise"] for r in position["accounts"]}
    q = {"at": {}} if (date_from or date_to) else {}
    if date_from:
        q["at"]["$gte"] = date_from
    if date_to:
        q["at"]["$lt"] = _day_after(date_to)
    by_kind = {}
    async for e in db.journal_entries.find(q, {"_id": 0, "kind": 1, "total_paise": 1}):
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + e["total_paise"]

    def credits(a):
        return f[a]["credit_paise"]

    def debits(a):
        return f[a]["debit_paise"]
    revenue = sum(r["balance_paise"] for r in flows["accounts"] if r["kind"] == "revenue")
    expenses = sum(r["balance_paise"] for r in flows["accounts"] if r["kind"] == "expense")
    assets = sum(v for a, v in p.items() if ACCOUNTS[a][0] == "asset")
    liabilities = sum(v for a, v in p.items() if ACCOUNTS[a][0] == "liability")
    return {
        "date_from": date_from, "date_to": date_to, "entries": flows["entries"], "balanced": flows["balanced"] and position["balanced"],
        "collections": {"online_paise": debits("cash:gateway"), "cod_paise": debits("cash:cod"),
                        "total_paise": debits("cash:gateway") + debits("cash:cod")},
        "refunds_paid_paise": by_kind.get("customer_refund", 0),
        "vendor": {"payable_at_end_paise": p["vendor:payable"], "settlements_paid_paise": by_kind.get("vendor_settlement_paid", 0),
                   "adjustments_net_paise": f["expense:vendor_adjustments"]["balance_paise"]},
        "admin_income": {"vendor_commission_paise": f["revenue:vendor_commission"]["balance_paise"],
                         "cod_fee_paise": f["revenue:cod_fee"]["balance_paise"], "total_paise": revenue},
        "homegenie": {"link_commission_net_paise": f["expense:hg_link_commission"]["balance_paise"],
                      "purchase_benefit_net_paise": f["expense:hg_purchase_benefit"]["balance_paise"],
                      "legacy_commission_net_paise": f["expense:hg_legacy_commission"]["balance_paise"],
                      "manual_credits_paise": f["expense:hg_manual_credit"]["balance_paise"],
                      "reversed_paise": credits("expense:hg_link_commission") + credits("expense:hg_purchase_benefit")
                      + credits("expense:hg_legacy_commission"),
                      "pending_at_end_paise": p["hg:pending"], "held_for_withdrawal_at_end_paise": p["hg:reserved"],
                      "available_at_end_paise": p["hg:available"], "released_paise": by_kind.get("hg_points_released_info", 0),
                      "withdrawals_paid_paise": by_kind.get("hg_withdrawal_paid", 0),
                      "withdrawals_failed_paise": by_kind.get("hg_withdrawal_failed", 0)},
        "collection_agent_expenses_paise": None,
        "collection_agent_note": "Not recorded yet: the COD collection-agent model (deposits, fees) is pending owner decisions.",
        "profit": {"revenue_paise": revenue, "expenses_paise": expenses, "net_paise": revenue - expenses},
        "position_at_end": {"assets_paise": assets, "liabilities_paise": liabilities, "net_paise": assets - liabilities,
                            "unallocated_collections_paise": p["clearing:orders"]},
    }
