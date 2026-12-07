"""Programme 03: the financial reconciliation framework. READ-ONLY.

One report across every money domain, built from the existing per-domain checks plus the Programme 03 ones:

  payments     paid orders vs their payment attempts, captured attempts not applied to an order, verified gateway amounts vs
               order totals, payment events needing attention (failed / stuck / rejected / unmatched)
  wallets      wallet aggregates vs the wallet ledger (wallet_reconcile), commission intents, distribution audit
  withdrawals  every keyed withdrawal request vs its wallet operations and ledger rows (withdrawal_intents.withdrawal_audit)
  settlements  snapshot integrity (settlement_snapshot.audit), paid settlements without their ledger entry, open-per-vendor rule
  vendor_ledger  vendors settled beyond what they were owed
  refunds      refund obligations without a case; cancelled orders with money in and no obligation record at all; cases by state
  commissions  paid orders without a commission plan / vendor groups without their sale entry (order_completion), unfunded plans
  stock        negative stock, stock journal transactions left unfinished (stock crash recovery, dry run)
  liabilities  (Programme 03-B) captured money on cancelled orders without an obligation; interrupted late-payment decisions;
               refund owed but the order is active or earned revenue; duplicated / orphaned refund liabilities; one gateway
               payment or bank reference used for more than one order - each issue with severity, ids, amount, gateway, reason,
               detection time and a remediation category
  cod          (Programme 03-C) COD collections vs cancellation, the amount due, the vendor ledger and the audit trail; holds
               left open on cancelled orders (each issue: severity, order, collection reference, vendors, paise, state, reason,
               detection time, remediation)

Nothing here writes: only find / count / aggregate / distinct, and the repair sweeps in DRY-RUN mode (which write nothing).
Every domain is isolated: one failing check is reported as `error` and never hides the others. Reports carry record ids, order
numbers, operation keys and counts - never names, e-mail addresses, mobile numbers, addresses or bank details.
"""
import logging
from datetime import datetime, timedelta, timezone

from core import db, now_iso
from money import paise_of

logger = logging.getLogger("homegenies")
LIMIT = 100              # ids listed per issue type (counts are always complete)


def _domain(checks: dict, issues: list, attention: tuple, info: list = ()) -> dict:
    """`attention` names the checks whose non-zero value means something needs a person (the others are informational).
    `info` rows (P03DC-OD-01: approved partial write-offs) are listed after the issues but never make the domain need attention."""
    bad = any(checks.get(k) for k in attention)
    return {"status": "attention" if bad or issues else "ok", "checks": checks, "attention_checks": list(attention),
            "issues": (list(issues) + list(info))[:LIMIT]}


async def payments() -> dict:
    issues, mismatch, unapplied, missing_tx = [], 0, 0, 0
    q = {"payment_status": "paid", "payment_method": {"$ne": "cod"}, "paid_session_id": {"$type": "string"}}
    async for o in db.orders.find(q, {"_id": 0, "id": 1, "order_number": 1, "paid_session_id": 1, "total_paise": 1, "total": 1}):
        tx = await db.payment_transactions.find_one({"session_id": o["paid_session_id"]}, {"_id": 0})
        if not tx:
            missing_tx += 1
            issues.append({"order": o.get("order_number") or o["id"], "issue": "paid_without_payment_attempt"})
            continue
        if tx.get("payment_status") != "paid":
            mismatch += 1
            issues.append({"order": o.get("order_number") or o["id"], "issue": "order_paid_attempt_not_paid"})
        gw = tx.get("gateway_amount_paise")
        if isinstance(gw, int) and gw != paise_of(o, "total_paise", "total"):
            mismatch += 1
            issues.append({"order": o.get("order_number") or o["id"], "issue": "gateway_amount_differs_from_order_total"})
    async for tx in db.payment_transactions.find({"payment_status": "paid"}, {"_id": 0, "session_id": 1, "order_id": 1}):
        o = await db.orders.find_one({"id": tx.get("order_id")}, {"_id": 0, "paid_session_id": 1, "duplicate_payments": 1,
                                                                   "order_number": 1, "needs_refund": 1, "payment_status": 1})
        if not o:
            unapplied += 1
            issues.append({"session": tx["session_id"], "issue": "paid_attempt_without_order"})
        elif o.get("paid_session_id") != tx["session_id"] and \
                not any(d.get("session_id") == tx["session_id"] for d in o.get("duplicate_payments") or []) and not o.get("needs_refund"):
            unapplied += 1
            issues.append({"order": o.get("order_number"), "session": tx["session_id"], "issue": "captured_not_applied_or_flagged"})
    from payment_events import STALE_SECONDS
    stale = (datetime.now(timezone.utc) - timedelta(seconds=STALE_SECONDS)).isoformat()
    ev = {s: await db.webhook_events.count_documents({"status": s}) for s in ("failed", "rejected", "unmatched")}
    ev_stuck = await db.webhook_events.count_documents({"status": "processing", "claimed_at": {"$lt": stale}})
    return _domain({"status_mismatch": mismatch, "attempt_missing": missing_tx, "captured_unapplied": unapplied,
                    "events_failed": ev["failed"], "events_stuck": ev_stuck,
                    "events_rejected_for_review": ev["rejected"], "events_unmatched_for_review": ev["unmatched"]}, issues,
                   ("status_mismatch", "attempt_missing", "captured_unapplied", "events_failed", "events_stuck"))


async def wallets() -> dict:
    from wallet_reconcile import reconcile
    r = await reconcile()
    dist = r["distribution_audit"]
    issues = [{"user_id": d.get("user_id"), "issue": d.get("issue") or f"{d.get('field')}_differs_by_{d.get('difference_paise')}_paise"}
              for d in r["discrepancies"]]
    issues += [{"commission_id": i["commission_id"], "issue": i["issue"]} for i in r["commission_issues"]]
    return _domain({"wallets_checked": r["wallets_checked"], "aggregate_issues": len(r["discrepancies"]),
                    "commission_intent_issues": len(r["commission_issues"]),
                    "distribution_incomplete_issues": len(dist["incomplete_plans"]),
                    "legacy_released_unverified": r["legacy_released_unverified"],
                    "legacy_flagged_without_plan": len(dist["flagged_without_plan"]),
                    "orphan_ledger_users": len(r["orphan_ledger_users"])}, issues,
                   ("aggregate_issues", "commission_intent_issues", "distribution_incomplete_issues"))


async def withdrawals() -> dict:
    from withdrawal_intents import withdrawal_audit
    a = await withdrawal_audit(limit_report=LIMIT)
    return _domain({"keyed_checked": a["keyed"], "legacy_unkeyed": a["legacy_unkeyed"], "reserving_now": a["reserving"],
                    "reserving_stuck": a["reserving_stale"], "record_issues": len(a["issues"]),
                    "effects_due": await db.withdrawal_requests.count_documents({"effects_due": True})}, a["issues"],
                   ("reserving_stuck", "record_issues"))


async def settlements() -> dict:
    import settlement_snapshot as SS
    a = await SS.audit(limit_report=LIMIT)
    issues = list(a["issues"])
    ledger_missing = 0
    async for s in db.settlements.find({"status": "paid"}, {"_id": 0, "id": 1, "number": 1}):
        if not await db.vendor_ledger.find_one({"source_key": f"settle:{s['id']}"}, {"_id": 1}):
            ledger_missing += 1
            issues.append({"settlement_id": s["id"], "number": s.get("number"), "issue": "paid_without_ledger_entry"})
    # Programme 03-F (audit): the reverse direction - a settlement payment posted to the ledger whose settlement is not `paid`
    ledger_orphan = 0
    async for e in db.vendor_ledger.find({"source_key": {"$regex": "^settle:"}}, {"_id": 0, "source_key": 1, "vendor_id": 1}):
        sid = e["source_key"].split(":", 1)[1]
        st = (await db.settlements.find_one({"id": sid}, {"_id": 0, "status": 1}) or {}).get("status")
        if st != "paid":
            ledger_orphan += 1
            issues.append({"settlement_id": sid, "vendor_id": e.get("vendor_id"), "issue": "ledger_payment_without_paid_settlement",
                           "settlement_status": st})
    multi = await db.settlements.aggregate([{"$match": {"status": {"$in": ["requested", "approved"]}}},
                                            {"$group": {"_id": "$vendor_id", "n": {"$sum": 1}}}, {"$match": {"n": {"$gt": 1}}}]).to_list(None)
    issues += [{"vendor_id": m["_id"], "issue": "more_than_one_open_settlement"} for m in multi]
    return _domain({"with_snapshot": a["with_snapshot"], "legacy_without_snapshot": a["legacy_without_snapshot"],
                    "snapshot_issues": len(a["issues"]), "ledger_entry_missing": ledger_missing, "open_rule_issues": len(multi),
                    "ledger_payment_without_paid_settlement": ledger_orphan}, issues,
                   ("snapshot_issues", "ledger_entry_missing", "open_rule_issues", "ledger_payment_without_paid_settlement"))


async def vendor_ledger() -> dict:
    import ledger as L
    issues, overpaid, checked = [], 0, 0
    for vid in await db.vendor_ledger.distinct("vendor_id"):
        b = await L.balances(vid)
        checked += 1
        if b["pending_settlement_paise"] < 0:
            overpaid += 1
            issues.append({"vendor_id": vid, "issue": "settled_more_than_owed", "difference_paise": b["pending_settlement_paise"]})
    return _domain({"vendors_checked": checked, "vendors_overpaid": overpaid}, issues, ("vendors_overpaid",))


async def refunds() -> dict:
    from returns_routes import ensure_cases_for_flagged_orders
    dry = await ensure_cases_for_flagged_orders(dry_run=True, max_seconds=20)       # per obligation kind, dry run (writes nothing)
    missing = sum(int((r or {}).get("eligible", 0)) for k, r in dry.items() if k not in ("refund_holds", "reopen_covered"))
    holds_out_of_sync = int((dry.get("refund_holds") or {}).get("eligible", 0))      # Programme 03-E: reservations to release
    # owner-approved P03B-OD-02: covered obligations whose covering case closed without a refund and that are not re-opened yet
    to_reopen = int((dry.get("reopen_covered") or {}).get("eligible", 0))
    # P03-A15: money in on a cancelled order with NO obligation marker and NO case is invisible to the marker-driven sweep
    # (audit P03-A01 customer cancel, P03-A02 late payment crash, P03-A03 COD resolve after cancel). Reported, never repaired here.
    unmarked = []
    q = {"status": "cancelled", "payment_status": {"$in": ["paid", "partially_refunded"]}, "needs_refund": {"$ne": True},
         "refund_due_cancel": {"$ne": True}, "fulfilments.refund_due": {"$ne": True}, "late_payment_due": {"$exists": False}}
    async for o in db.orders.find(q, {"_id": 0, "id": 1, "order_number": 1}):
        if not await db.refund_cases.find_one({"order_id": o["id"]}, {"_id": 1}):
            unmarked.append({"order": o.get("order_number") or o["id"], "issue": "cancelled_with_money_in_and_no_refund_record"})
    states = {s: await db.refund_cases.count_documents({"status": s})
              for s in ("awaiting_review", "initiated", "confirmed", "failed", "resolved")}
    # OWNER-APPROVED P03DC-OD-01: the part of a case that was lowered (original - current amount) is a PARTIAL WRITE-OFF. Every
    # such case is listed (informational when each reduction was approved by a second finance administrator; needs attention
    # when it was lowered without that approval - e.g. before the policy).
    partial, unapproved, written_off = [], [], 0
    async for cs in db.refund_cases.find({"original_amount_paise": {"$exists": True}},
                                         {"_id": 0, "id": 1, "number": 1, "order_id": 1, "order_number": 1, "status": 1,
                                          "amount_paise": 1, "original_amount_paise": 1, "amount_changes": 1}):
        reduced = int(cs.get("original_amount_paise") or 0) - int(cs.get("amount_paise") or 0)
        if reduced <= 0:
            continue
        written_off += reduced
        changes = cs.get("amount_changes") or []
        approved = bool(changes) and all(ch.get("approval_id") and ch.get("approved_by") for ch in changes)
        row = {"severity": "low" if approved else "medium",
               "reason": "refund_partially_written_off" if approved else "refund_reduced_without_approval",
               "order_id": cs.get("order_id"), "order_number": cs.get("order_number"), "liability_id": cs.get("number") or cs["id"],
               "amount_paise": reduced, "original_amount_paise": int(cs["original_amount_paise"]),
               "current_amount_paise": int(cs["amount_paise"]), "currency": "INR", "detected_state": cs.get("status"),
               "approval_ids": ",".join(ch["approval_id"] for ch in changes if ch.get("approval_id")), "detected_at": now_iso(),
               "remediation": "none_approved_partial_writeoff" if approved else "finance_review_reduction"}
        (partial if approved else unapproved).append(row)
    pending_reductions = await db.financial_approvals.count_documents({"kind": "refund_reduction", "status": {"$in": ["pending", "approving"]}})
    return _domain({"obligations_without_case": missing, "unrecorded_cancelled_money": len(unmarked), "cases_failed": states["failed"],
                    "refund_holds_out_of_sync": holds_out_of_sync, "obligations_to_reopen": to_reopen,
                    "reductions_without_approval": len(unapproved), "partial_writeoff_cases": len(partial) + len(unapproved),
                    "partial_writeoff_paise": written_off, "reduction_requests_pending": pending_reductions,
                    **{f"cases_{k}": v for k, v in states.items() if k != "failed"}}, unmarked + unapproved,
                   ("obligations_without_case", "unrecorded_cancelled_money", "cases_failed", "refund_holds_out_of_sync",
                    "obligations_to_reopen", "reductions_without_approval"), info=partial)


async def commissions() -> dict:
    from order_completion import completion_audit
    a = await completion_audit(limit_report=LIMIT)
    unfunded = await db.commission_plans.count_documents({"funding.sufficient": False})
    issues = [{"order": x, "issue": "paid_without_commission_plan"} for x in a["paid_without_plan"]]
    issues += [{"order_vendor": x, "issue": "paid_vendor_group_without_sale_entry"} for x in a["paid_vendor_groups_without_sale"]]
    return _domain({"completion_due": a["completion_due"], "completion_blocked_for_finance": a["completion_blocked"],
                    "plan_missing": len(a["paid_without_plan"]), "sale_entry_missing": len(a["paid_vendor_groups_without_sale"]),
                    "plans_unfunded_for_review": unfunded}, issues,
                   ("completion_due", "completion_blocked_for_finance", "plan_missing", "sale_entry_missing"))


async def stock() -> dict:
    from stock import run_recovery
    neg = await db.products.find({"$or": [{"stock": {"$lt": 0}}, {"variants.stock": {"$lt": 0}}]}, {"_id": 0, "id": 1}).to_list(LIMIT)
    rec = await run_recovery(limit=200, dry_run=True, max_seconds=20)

    def n(x):
        return (x.get("eligible", 0) + x.get("updated", 0)) if isinstance(x, dict) else int(x or 0)
    stuck = n(rec.get("txns")) + n(rec.get("intents"))
    return _domain({"stock_negative": len(neg), "journal_stuck": stuck},
                   [{"product_id": p["id"], "issue": "negative_stock"} for p in neg], ("stock_negative", "journal_stuck"))


LIABILITY_LIVE_STATES = ("awaiting_review", "initiated", "failed", "confirmed")      # a case that still owes or has paid money
MONEY_IN = ("paid", "partially_refunded", "refunded")


def _issue(severity: str, reason: str, remediation: str, order: dict = None, *, payment=None, liability=None, amount=None,
           gateway=None) -> dict:
    o = order or {}
    return {"severity": severity, "reason": reason, "order_id": o.get("id"), "order_number": o.get("order_number"),
            "payment_session": payment, "liability_id": liability, "amount_paise": amount, "currency": "INR",
            "gateway": gateway, "detected_at": now_iso(), "remediation": remediation}


async def _gateway(order: dict):
    sid = order.get("paid_session_id")
    if not sid:
        return None, None
    tx = await db.payment_transactions.find_one({"session_id": sid}, {"_id": 0, "provider": 1})
    return sid, (tx or {}).get("provider")


async def liabilities() -> dict:
    """Programme 03-B (P03-A01 / P03-A02): every captured payment is accounted for - a valid sale, a recorded refund obligation,
    a refund in progress / done, or a pending late-payment decision; and no obligation is duplicated or orphaned."""
    issues, c = [], {"cancelled_money_without_obligation": 0, "late_payment_unresolved": 0, "late_payment_pending": 0,
                     "liabilities_awaiting_cash": 0,
                     "refund_owed_order_active": 0, "refund_owed_order_has_revenue": 0, "duplicate_order_liability": 0,
                     "liabilities_exceed_money_in": 0, "orphan_liability": 0, "duplicate_payment_reference": 0}
    now = now_iso()
    # 1. money in on a cancelled order with no obligation of any kind (P03-A01 / P03-A02 / P03-A03 symptoms)
    q = {"status": "cancelled", "payment_status": {"$in": ["paid", "partially_refunded"]}, "needs_refund": {"$ne": True},
         "refund_due_cancel": {"$ne": True}, "fulfilments.refund_due": {"$ne": True}, "late_payment_due": {"$exists": False}}
    async for o in db.orders.find(q, {"_id": 0, "id": 1, "order_number": 1, "paid_session_id": 1, "total_paise": 1, "total": 1}):
        # Programme 03-F (P03F-R05 visibility): only a case that still promises or paid money counts - one closed WITHOUT a refund
        # (e.g. the case that covered this order's cancellation) leaves the money unaccounted for (owner decision P03B-OD-02)
        if not await db.refund_cases.find_one({"order_id": o["id"], **COVERING}, {"_id": 1}):
            c["cancelled_money_without_obligation"] += 1
            sid, gw = await _gateway(o)
            issues.append(_issue("critical", "cancelled_order_with_captured_money_and_no_obligation", "open_refund_obligation",
                                 o, payment=sid, amount=paise_of(o, "total_paise", "total"), gateway=gw))
    # 2. late payments whose decision is still pending (lease expired = interrupted; else in progress)
    async for o in db.orders.find({"late_payment_due": {"$exists": True}}, {"_id": 0, "id": 1, "order_number": 1, "late_payment_due": 1,
                                                                            "total_paise": 1, "total": 1}):
        m = o["late_payment_due"]
        if (m.get("lease_until") or "") < now:
            c["late_payment_unresolved"] += 1
            tx = await db.payment_transactions.find_one({"session_id": m.get("session_id")}, {"_id": 0, "provider": 1}) or {}
            issues.append(_issue("high", "late_payment_decision_interrupted", "run_late_payment_repair", o, payment=m.get("session_id"),
                                 amount=paise_of(o, "total_paise", "total"), gateway=tx.get("provider")))
        else:
            c["late_payment_pending"] += 1
    # 3. a refund is owed, yet the order is active or earned revenue (the payment silently treated as a sale)
    async for o in db.orders.find({"needs_refund": True}, {"_id": 0, "id": 1, "order_number": 1, "status": 1, "paid_session_id": 1,
                                                         "total_paise": 1, "total": 1}):
        sid, gw = await _gateway(o)
        if o.get("status") != "cancelled":
            c["refund_owed_order_active"] += 1
            issues.append(_issue("high", "refund_owed_but_order_active", "finance_review", o, payment=sid, gateway=gw))
        sales = await db.vendor_ledger.aggregate([{"$match": {"order_id": o["id"], "type": {"$in": ["SALE_COLLECTED", "SALE_REVERSAL"]}}},
                                                  {"$group": {"_id": None, "n": {"$sum": "$amount_paise"}}}]).to_list(1)
        if await db.commission_plans.find_one({"_id": o["id"]}, {"_id": 1}) or (sales and sales[0]["n"] > 0):
            c["refund_owed_order_has_revenue"] += 1
            issues.append(_issue("high", "refund_owed_order_recorded_as_revenue", "finance_review", o, payment=sid, gateway=gw))
    # 4. duplicated / orphaned liabilities
    per_order = await db.refund_cases.aggregate([
        {"$match": {"status": {"$in": list(LIABILITY_LIVE_STATES)}}},
        {"$group": {"_id": "$order_id", "total": {"$sum": "$amount_paise"}, "kinds": {"$push": "$kind"}, "ids": {"$push": "$id"},
                    "amounts": {"$push": "$amount_paise"}, "states": {"$push": "$status"}}}]).to_list(None)
    for g in per_order:
        o = await db.orders.find_one({"id": g["_id"]}, {"_id": 0, "id": 1, "order_number": 1, "payment_status": 1, "total_paise": 1,
                                                        "total": 1, "paid_session_id": 1, "refunded_paise": 1, "refunded_amount": 1,
                                                        "payment_method": 1, "cod_collected_paise": 1, "cod_excess_paise": 1})
        if o and o.get("payment_method") == "cod" and o.get("payment_status") not in MONEY_IN and await db.refund_cases.count_documents(
                {"order_id": o["id"], "status": {"$in": list(LIABILITY_LIVE_STATES)}, "awaiting_cash": {"$ne": True}}) == 0:
            # Programme 03-F (owner-approved P03E-R06, COD only): cases waiting for COD cash reserve nothing until it is recorded -
            # legitimate. Other orders without money in are still reported (unchanged 03-B behaviour).
            c["liabilities_awaiting_cash"] = c.get("liabilities_awaiting_cash", 0) + 1
            continue
        if not o or o.get("payment_status") not in MONEY_IN:
            c["orphan_liability"] += 1
            issues.append(_issue("medium", "liability_without_money_in", "finance_review", o or {"id": g["_id"]},
                                 liability=g["ids"][0], amount=g["total"]))
            continue
        order_level = [k for k in g["kinds"] if k in ("cancellation", "late_payment")]
        if len(order_level) > 1:
            c["duplicate_order_liability"] += 1
            issues.append(_issue("high", "more_than_one_order_level_liability", "finance_review_duplicate", o, liability=",".join(g["ids"]),
                                 amount=g["total"]))
        open_total = sum(a for a, st in zip(g["amounts"], g["states"]) if st in ("awaiting_review", "initiated", "failed"))
        from cod_rules import refundable_total_paise as _rt      # Programme 03-D (review F5): COD - what was actually collected
        remaining = _rt(o, paise_of(o, "total_paise", "total")) - paise_of(o, "refunded_paise", "refunded_amount")
        if open_total > remaining:            # open promises beyond the money still held (confirmed refunds already reduced it)
            c["liabilities_exceed_money_in"] += 1
            issues.append(_issue("high", "liabilities_exceed_money_in", "finance_review_duplicate", o, liability=",".join(g["ids"]),
                                 amount=open_total))
    # 5. one gateway payment / bank reference used for more than one order
    for field in ("razorpay_payment_id", "reference"):
        dup = await db.payment_transactions.aggregate([
            {"$match": {field: {"$type": "string", "$ne": ""}}},
            {"$group": {"_id": f"${field}", "orders": {"$addToSet": "$order_id"}}},
            {"$match": {"orders.1": {"$exists": True}}}]).to_list(None)
        for d in dup:
            c["duplicate_payment_reference"] += 1
            issues.append(_issue("high", f"{field}_used_for_more_than_one_order", "finance_review",
                                 {"id": ",".join(sorted(x for x in d["orders"] if x))}))
    # 6. Programme 03-D (P03C-R04): a refund shown without money behind it
    c.update({"order_marked_refunded_without_refund": 0, "refund_recorded_without_money_in": 0, "refund_exceeds_money_in": 0})
    from cod_rules import refundable_total_paise
    async for o in db.orders.find({"$or": [{"status": "refunded"}, {"payment_status": {"$in": ["refunded", "partially_refunded"]}},
                                           {"refunded_paise": {"$gt": 0}}]},
                                  {"_id": 0, "id": 1, "order_number": 1, "status": 1, "payment_status": 1, "payment_method": 1, "paid_at": 1,
                                   "paid_session_id": 1, "cod_collected_paise": 1, "cod_collection": 1, "cod_excess_paise": 1, "refunded_paise": 1, "refunded_amount": 1,
                                   "total_paise": 1, "total": 1, "stock_reserved": 1, "items": 1}):
        refunded = paise_of(o, "refunded_paise", "refunded_amount")
        cod = o.get("payment_method") == "cod"
        money_in = (isinstance(o.get("cod_collected_paise"), int) or bool(o.get("cod_collection")) or bool(o.get("paid_at"))) if cod \
            else bool(o.get("paid_at") or o.get("paid_session_id"))       # (legacy COD confirmations carry paid_at only)
        if o.get("status") == "refunded" and o.get("payment_status") != "refunded":
            c["order_marked_refunded_without_refund"] += 1
            i = _issue("high", "order_marked_refunded_without_refund", "finance_review_status", o, amount=refunded)
            i["detected_state"] = {"status": o.get("status"), "payment_status": o.get("payment_status"), "payment_method": o.get("payment_method"),
                                   "stock_still_reserved": bool(o.get("stock_reserved")) and any(li.get("stock_released") is not True
                                                                                                for li in o.get("items") or [])}
            issues.append(i)
        if (refunded > 0 or o.get("payment_status") in ("refunded", "partially_refunded")) and not money_in:
            c["refund_recorded_without_money_in"] += 1
            issues.append(_issue("critical", "refund_recorded_without_money_in", "finance_review_reverse_refund_record", o, amount=refunded))
        elif money_in and refunded > refundable_total_paise(o, paise_of(o, "total_paise", "total")):
            c["refund_exceeds_money_in"] += 1
            issues.append(_issue("critical", "refund_exceeds_money_in", "finance_review_reverse_refund_record", o, amount=refunded))
    return _domain(c, issues, ("cancelled_money_without_obligation", "late_payment_unresolved", "refund_owed_order_active",
                               "refund_owed_order_has_revenue", "duplicate_order_liability", "liabilities_exceed_money_in",
                               "orphan_liability", "duplicate_payment_reference", "order_marked_refunded_without_refund",
                               "refund_recorded_without_money_in", "refund_exceeds_money_in"))


COD_CASE_STATES = ("awaiting_review", "initiated", "failed", "confirmed", "resolved")     # promised or paid back
# review F9 (03-D): a case counts as covering money only while it still promises it or after it paid it - not "resolved: no_refund"
COVERING = {"$or": [{"status": {"$in": ["awaiting_review", "initiated", "failed", "confirmed"]}},
                    {"status": "resolved", "outcome": {"$ne": "no_refund"}}]}
UNSUPPLIED_CASE_KINDS = ("cancellation", "vendor_rejection", "returned_to_origin", "admin_refund")   # cases that can cover goods not supplied


def _cod_issue(severity: str, reason: str, remediation: str, o: dict, amount=None) -> dict:
    """Programme 03-C issue shape: severity, order, collection reference, vendors, amount (paise), currency, detected state,
    reason, detection time, remediation category. Ids, states and amounts only."""
    c = o.get("cod_collection") or {}
    return {"severity": severity, "reason": reason, "order_id": o.get("id"), "order_number": o.get("order_number"),
            "collection_ref": c.get("reference"), "vendor_ids": sorted({f.get("vendor_id") for f in o.get("fulfilments") or []
                                                                         if f.get("vendor_id")}),
            "amount_paise": amount, "currency": "INR",
            "detected_state": {"status": o.get("status"), "payment_status": o.get("payment_status"),
                               "discrepancy": (o.get("cod_discrepancy") or {}).get("status")},
            "detected_at": now_iso(), "remediation": remediation}


async def cod() -> dict:
    """Programme 03-C (P03-A03): cash-on-delivery collections vs the order, the cancellation, the vendor ledger and the audit trail.
    Attention: a collection recorded after the order's cancellation time, or a cancelled collected order with no live refund
    obligation; a cancelled / refunded order with an open hold (cash reported, no path - P03C-OD-01); a hold whose amount due
    changed after it was reported; a collection record whose amounts disagree, exceed the order, or differ from what was due
    without an accepted short collection; a hold whose state contradicts the payment; vendor sales on an order whose cash is not
    in, or above the cash collected; cash collected for goods a vendor did not supply with no refund owed for them; one courier /
    provider reference on more than one order; more than one collection record for one order.
    Informational (counts): paid COD orders without an evidence record (orders from before Batch 12 have none), collections whose
    audit record is missing (the order itself carries who / when / evidence), open holds, cash due.
    Read-only. One aggregation over the vendor ledger (it has no order index); the other lookups use existing indexes."""
    from cod_rules import expected_cod_paise, CLOSED_ORDER_STATUSES
    from eligibility import NOT_SUPPLIED
    issues = []
    c = {k: 0 for k in ("cod_resolved_after_cancellation", "cancelled_cod_collection_without_obligation",
                        "cancelled_order_with_open_cod_discrepancy", "cod_hold_amount_changed", "cod_collection_record_inconsistent",
                        "cod_collected_more_than_order_total", "cod_amount_mismatch_unexplained", "cod_discrepancy_state_mismatch",
                        "cod_sale_recorded_without_collection", "cod_sales_exceed_collected_cash", "cod_collected_for_unsupplied_goods",
                        "cod_evidence_reference_on_more_than_one_order", "cod_collection_recorded_more_than_once",
                        "cod_paid_without_collection_record", "cod_collection_audit_missing", "cod_open_holds", "cod_awaiting_cash",
                        "cod_hold_reports_excess_cash", "cod_sale_on_unsupplied_group", "cod_commission_on_unsupplied_goods",
                        "cod_audit_marker_stale", "cod_cash_reported_on_closed_order", "cod_report_conflicts_with_collection",
                        "cod_excess_without_refund_case")}
    proj = {"_id": 0, "id": 1, "order_number": 1, "status": 1, "payment_status": 1, "cancelled_at": 1, "cod_collected_at": 1,
            "cod_collection": 1, "cod_collected_paise": 1, "cod_expected_paise": 1, "cod_discrepancy": 1, "cod_short_collected": 1,
            "total_paise": 1, "total": 1, "fulfilments": 1, "items": 1, "prices_include_gst": 1, "subtotal": 1, "subtotal_paise": 1,
            "cod_fee_paise": 1, "refund_due_cancel": 1, "needs_refund": 1, "cod_collection_audited": 1, "cod_excess_paise": 1,
            "refunded_paise": 1, "refunded_amount": 1,
            "cod_excess_due": 1}
    per_vendor = {(g["_id"]["o"], g["_id"]["v"]): g["n"] for g in await db.vendor_ledger.aggregate([
        {"$match": {"type": {"$in": ["SALE_COLLECTED", "SALE_REVERSAL", "REFUND"]}, "order_id": {"$type": "string"}}},
        {"$group": {"_id": {"o": "$order_id", "v": "$vendor_id"}, "n": {"$sum": "$amount_paise"}}}]).to_list(None)}
    ledger = {g["_id"]: g for g in await db.vendor_ledger.aggregate([
        {"$match": {"type": {"$in": ["SALE_COLLECTED", "SALE_REVERSAL"]}, "order_id": {"$type": "string"}}},
        {"$group": {"_id": "$order_id", "n": {"$sum": "$amount_paise"},
                    "sale": {"$max": {"$cond": [{"$eq": ["$type", "SALE_COLLECTED"]}, 1, 0]}}}}]).to_list(None)}
    # --- not yet collected: holds and cash due
    async for o in db.orders.find({"payment_method": "cod", "payment_status": {"$in": ["cod_pending", "cod_discrepancy"]}}, proj):
        d = o.get("cod_discrepancy") or {}
        if o["payment_status"] == "cod_discrepancy":
            if o.get("status") in CLOSED_ORDER_STATUSES:
                c["cancelled_order_with_open_cod_discrepancy"] += 1
                issues.append(_cod_issue("high", "cancelled_order_with_open_cod_discrepancy", "finance_review_reported_cash", o,
                                         amount=d.get("collected_paise")))
            else:
                c["cod_open_holds"] += 1
                if isinstance(d.get("collected_paise"), int) and d["collected_paise"] > expected_cod_paise(o):
                    c["cod_hold_reports_excess_cash"] += 1     # Programme 03-D: cash reported above what is due (P03C-OD-02)
                    issues.append(_cod_issue("medium", "cod_hold_reports_excess_cash", "finance_review_excess_cash", o,
                                             amount=d["collected_paise"] - expected_cod_paise(o)))
                if isinstance(d.get("expected_paise"), int) and expected_cod_paise(o) != d["expected_paise"]:
                    c["cod_hold_amount_changed"] += 1         # a vendor did not supply its part after the hold was reported
                    issues.append(_cod_issue("medium", "cod_hold_amount_changed", "finance_review_amount_due_changed", o,
                                             amount=expected_cod_paise(o)))
            if d.get("status") != "open":
                c["cod_discrepancy_state_mismatch"] += 1
                issues.append(_cod_issue("high", "cod_discrepancy_state_mismatch", "finance_review", o))
        elif o.get("status") not in CLOSED_ORDER_STATUSES:
            c["cod_awaiting_cash"] += 1
        if (ledger.get(o["id"]) or {}).get("sale"):
            c["cod_sale_recorded_without_collection"] += 1
            issues.append(_cod_issue("critical", "cod_sale_recorded_without_collection", "finance_review_vendor_ledger", o))
    # --- collected (money in)
    async for o in db.orders.find({"payment_method": "cod", "payment_status": {"$in": list(MONEY_IN)}}, proj):
        rec = o.get("cod_collection") or {}
        got = o.get("cod_collected_paise")
        total = paise_of(o, "total_paise", "total")
        if (o.get("cod_discrepancy") or {}).get("status") == "open":
            c["cod_discrepancy_state_mismatch"] += 1
            issues.append(_cod_issue("high", "cod_discrepancy_state_mismatch", "finance_review", o))
        if not rec and not isinstance(got, int):
            c["cod_paid_without_collection_record"] += 1           # informational: pre-Batch-12 orders carry no evidence record
            continue
        if o.get("status") == "cancelled":
            # Programme 03-E: cash recorded on a cancelled order through the approved hold close (P03C-OD-01 option C) is expected
            approved_close = (o.get("cod_discrepancy") or {}).get("status") == "closed_cash_received"
            after = not approved_close and bool(o.get("cancelled_at")) and (o.get("cod_collected_at") or "") > o["cancelled_at"]
            obligation = o.get("refund_due_cancel") or o.get("needs_refund") \
                or any(f.get("refund_due") for f in o.get("fulfilments") or []) \
                or await db.refund_cases.find_one({"order_id": o["id"], **COVERING}, {"_id": 1})
            if after:
                c["cod_resolved_after_cancellation"] += 1
                issues.append(_cod_issue("critical", "cod_resolved_after_cancellation", "finance_review_reverse_collection", o, amount=got))
            elif not obligation and paise_of(o, "refunded_paise", "refunded_amount") < (got or 0):
                # pre-P03-F audit F7: a legacy one-step refund returned the cash without a case - nothing is owed
                c["cancelled_cod_collection_without_obligation"] += 1
                issues.append(_cod_issue("critical", "cancelled_cod_collection_without_obligation", "open_refund_obligation", o, amount=got))
        if rec and (rec.get("collected_paise") != got or rec.get("expected_paise") != o.get("cod_expected_paise")):
            c["cod_collection_record_inconsistent"] += 1
            issues.append(_cod_issue("high", "cod_collection_record_inconsistent", "finance_review", o, amount=got))
        excess = o.get("cod_excess_paise") if isinstance(o.get("cod_excess_paise"), int) else 0
        if isinstance(got, int) and got - excess > total:
            c["cod_collected_more_than_order_total"] += 1
            issues.append(_cod_issue("critical", "cod_collected_more_than_order_total", "finance_review_wrong_order_or_amount", o, amount=got))
        exp = o.get("cod_expected_paise")
        if isinstance(got, int) and isinstance(exp, int) and got != exp and not o.get("cod_short_collected") \
                and not (excess and got - exp == excess):            # Programme 03-E: an excess recorded as owed back explains it
            c["cod_amount_mismatch_unexplained"] += 1
            issues.append(_cod_issue("high", "cod_amount_mismatch_unexplained", "finance_review", o, amount=got))
        net = (ledger.get(o["id"]) or {}).get("n", 0)
        excess_key = f"cancel:{o['id']}" if (o.get("cod_discrepancy") or {}).get("status") == "closed_cash_received" else f"codexcess:{o['id']}"
        if excess and not o.get("cod_excess_due") and not await db.refund_cases.find_one(
                {"source_key": excess_key, **COVERING}, {"_id": 1}):
            c["cod_excess_without_refund_case"] += 1                 # Programme 03-E: excess recorded, nothing owed back
            issues.append(_cod_issue("high", "cod_excess_without_refund_case", "open_refund_obligation", o, amount=excess))
        if isinstance(got, int) and net > got:
            c["cod_sales_exceed_collected_cash"] += 1
            issues.append(_cod_issue("high", "cod_sales_exceed_collected_cash", "finance_review_vendor_ledger", o, amount=net))
        if isinstance(exp, int):
            unsupplied = exp - expected_cod_paise(o)          # cash collected for goods a vendor then did not supply (C-8)
            groups = sum(1 for f in o.get("fulfilments") or [] if f.get("status") in NOT_SUPPLIED)
            if unsupplied > groups:                           # 1 paisa per group: GST-exclusive pro-rating may round differently
                owed = await db.refund_cases.aggregate([
                    {"$match": {"order_id": o["id"], **COVERING, "kind": {"$in": list(UNSUPPLIED_CASE_KINDS)}}},
                    {"$group": {"_id": None, "n": {"$sum": "$amount_paise"}}}]).to_list(1)
                if (owed[0]["n"] if owed else 0) + groups < unsupplied:
                    c["cod_collected_for_unsupplied_goods"] += 1
                    issues.append(_cod_issue("high", "cod_collected_for_unsupplied_goods", "open_refund_obligation", o, amount=unsupplied))
        gone = [f.get("vendor_id") for f in o.get("fulfilments") or [] if f.get("status") in NOT_SUPPLIED]
        for vid in gone:                                          # Programme 03-D: a group not supplied keeps no net sale
            if per_vendor.get((o["id"], vid), 0) > 0:
                c["cod_sale_on_unsupplied_group"] += 1
                i = _cod_issue("high", "cod_sale_on_unsupplied_group", "finance_review_vendor_ledger", o, amount=per_vendor[(o["id"], vid)])
                i["vendor_ids"] = [vid]
                issues.append(i)
        if gone:
            from cod_rules import unsupplied_goods_paise
            plan = await db.commission_plans.find_one({"_id": o["id"]}, {"_id": 0, "base_paise": 1})
            allowed = paise_of(o, "subtotal_paise", "subtotal") - unsupplied_goods_paise(o)[1]
            if plan and isinstance(plan.get("base_paise"), int) and plan["base_paise"] > allowed + len(gone) \
                    and not await db.refund_cases.find_one({"order_id": o["id"], **COVERING,
                                                            "kind": {"$in": list(UNSUPPLIED_CASE_KINDS)}}, {"_id": 1}):
                c["cod_commission_on_unsupplied_goods"] += 1
                issues.append(_cod_issue("high", "cod_commission_on_unsupplied_goods", "finance_review_commission", o,
                                         amount=plan["base_paise"] - allowed))
        marker = o.get("cod_collection_audited") or {}
        if marker.get("state") == "pending" and (marker.get("at") or "") < (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat():
            c["cod_audit_marker_stale"] += 1                       # informational: a retry recovers the audit record
        if rec and not await db.audit_logs.find_one({"entity_id": o["id"], "action": {"$in": ["cod_collected", "cod_discrepancy_resolved"]}},
                                                    {"_id": 1}):
            c["cod_collection_audit_missing"] += 1
    # --- one courier / provider reference on more than one order; more than one collection record for one order
    for g in await db.orders.aggregate([
            {"$match": {"payment_method": "cod", "cod_collection.reference": {"$type": "string", "$ne": ""}}},
            {"$group": {"_id": "$cod_collection.reference", "orders": {"$addToSet": "$id"}}},
            {"$match": {"orders.1": {"$exists": True}}}]).to_list(None):
        c["cod_evidence_reference_on_more_than_one_order"] += 1
        i = _cod_issue("medium", "cod_evidence_reference_on_more_than_one_order", "review_evidence_reference", {"id": ",".join(sorted(g["orders"]))})
        i["collection_ref"] = g["_id"]
        issues.append(i)
    # --- Programme 03-D (review F3): cash reported on a cancelled / refunded order (refused attempts keep the amount), and a
    # mismatch report that lost to a full confirmation - both live only in the audit trail
    for action, key, sev in (("cod_collection_refused", "cod_cash_reported_on_closed_order", "medium"),
                             ("cod_report_after_collection", "cod_report_conflicts_with_collection", "medium")):
        for g in await db.audit_logs.aggregate([
                {"$match": {"action": action}},
                {"$project": {"entity_id": 1, "p": {"$ifNull": ["$new_value.reported.collected_paise", "$new_value.collected_paise"]}}},
                {"$match": {"p": {"$gt": 0}}},
                {"$group": {"_id": "$entity_id", "max": {"$max": "$p"}, "n": {"$sum": 1}}}]).to_list(None):
            o = await db.orders.find_one({"id": g["_id"]}, proj) or {"id": g["_id"]}
            if key == "cod_report_conflicts_with_collection" and o.get("cod_collected_paise") == g["max"]:
                continue                                       # the losing report agreed with the recorded amount
            c[key] += 1
            i = _cod_issue(sev, key, "finance_review_reported_cash", o, amount=g["max"])
            i["reports"] = g["n"]
            issues.append(i)
    for g in await db.audit_logs.aggregate([
            {"$match": {"action": {"$in": ["cod_collected", "cod_discrepancy_resolved"]}}},
            {"$group": {"_id": "$entity_id", "n": {"$sum": 1}}}, {"$match": {"n": {"$gt": 1}}}]).to_list(None):
        o = await db.orders.find_one({"id": g["_id"]}, proj) or {"id": g["_id"]}
        c["cod_collection_recorded_more_than_once"] += 1
        issues.append(_cod_issue("high", "cod_collection_recorded_more_than_once", "finance_review_duplicate", o))
    return _domain(c, issues, ("cod_resolved_after_cancellation", "cancelled_cod_collection_without_obligation",
                               "cancelled_order_with_open_cod_discrepancy", "cod_hold_amount_changed", "cod_collection_record_inconsistent",
                               "cod_collected_more_than_order_total", "cod_amount_mismatch_unexplained", "cod_discrepancy_state_mismatch",
                               "cod_sale_recorded_without_collection", "cod_sales_exceed_collected_cash", "cod_collected_for_unsupplied_goods",
                               "cod_evidence_reference_on_more_than_one_order", "cod_collection_recorded_more_than_once",
                               "cod_hold_reports_excess_cash", "cod_sale_on_unsupplied_group", "cod_commission_on_unsupplied_goods",
                               "cod_cash_reported_on_closed_order", "cod_report_conflicts_with_collection",
                               "cod_excess_without_refund_case"))


DOMAINS = {"payments": payments, "wallets": wallets, "withdrawals": withdrawals, "settlements": settlements,
           "vendor_ledger": vendor_ledger, "refunds": refunds, "commissions": commissions, "stock": stock,
           "liabilities": liabilities, "cod": cod}


async def run(domains=None) -> dict:
    """The full report (or the named domains). Read-only; safe to run at any time."""
    out = {"generated_at": now_iso(), "read_only": True, "domains": {}}
    for name, fn in DOMAINS.items():
        if domains and name not in domains:
            continue
        try:
            out["domains"][name] = await fn()
        except Exception as e:                      # one domain failing never hides the others
            logger.exception("reconciliation domain %s failed", name)
            out["domains"][name] = {"status": "error", "error": type(e).__name__, "checks": {}, "issues": []}
    st = [d["status"] for d in out["domains"].values()]
    out["status"] = "error" if "error" in st else ("attention" if "attention" in st else "ok")
    return out
