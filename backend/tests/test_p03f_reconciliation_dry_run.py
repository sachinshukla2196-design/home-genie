"""Programme 03-F: reconciliation dry run against a PRODUCTION-SHAPED SYNTHETIC dataset (no production data, no production system).

Dataset (deterministic, seed 0303; built directly in a throwaway database on the isolated test MongoDB):
  ~1,000 orders across the shapes production holds - online paid with their paid payment attempt; legacy orders with float-only
  money fields (no *_paise); platform goods without vendor fulfilments; vendor goods with their keyed sale entries; COD collected
  (with evidence), COD held, COD cash still due, cancelled before cash; partially refunded; cancelled paid with its refund case;
  legacy refund cases created before reservations existed (no `refund_holds`); refund cases waiting for COD cash (P03E-R06);
  more than one sweep batch (250) of cancellation obligations still to be turned into cases, plus a live sweep checkpoint left in
  the middle of them (as an interrupted maintenance run would leave it).
Seeded inconsistencies (9 kinds, each on known orders) - the dry run must find every one, and report nothing else in the
liabilities / cod / refunds domains.
Checked: strictly read-only (whole-database fingerprint before / after, including job_checkpoints / job_runs / job_failures);
not fooled by pagination, the live checkpoint or legacy shapes; reproducible (two runs give the same findings).
Limitations: synthetic, not sampled from production; other domains (wallets, withdrawals, settlements, stock) are exercised for
read-only behaviour only; volumes are far below production scale.
"""
import json
import os
import random

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_p03f_dryrun_test"), "JWT_SECRET": "p03f-dry-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import db_indexes  # noqa: E402
import reconciliation  # noqa: E402
from core import db, now_iso  # noqa: E402

R = random.Random(303)
T0 = "2026-10-01T10:00:00+00:00"
SEEDED = {}                 # reason -> set of order ids that MUST be reported


def _id(prefix, n):
    return f"{prefix}-{n:05d}-" + "".join(R.choice("0123456789abcdef") for _ in range(8))


def _order(oid, n, **kw):
    total_p = kw.pop("total_p", R.choice([49900, 120000, 204900, 89900, 1500000]))
    legacy = kw.pop("legacy", False)
    o = {"id": oid, "order_number": f"ORD{n:06d}", "user_id": f"user-{n % 97}", "status": "delivered", "payment_method": "online",
         "payment_status": "paid", "total": total_p / 100, "subtotal": total_p / 100, "items": [], "fulfilments": [],
         "created_at": T0, "updated_at": T0, "refunded_amount": 0.0}
    if not legacy:
        o.update({"total_paise": total_p, "subtotal_paise": total_p, "refunded_paise": 0})
    o.update(kw)
    return o


def _seed(reason, oid):
    SEEDED.setdefault(reason, set()).add(oid)


async def build():
    orders, txs, cases, ledger = [], [], [], []
    n = 0

    def nxt():
        nonlocal n
        n += 1
        return n
    # --- clean online paid (with their paid attempt), incl. legacy float-only shapes
    for i in range(300):
        k = nxt(); oid = _id("on", k); sid = f"cs_{oid}"
        o = _order(oid, k, legacy=(i % 5 == 0), paid_session_id=sid, paid_at=T0)
        orders.append(o)
        txs.append({"id": f"tx-{oid}", "session_id": sid, "order_id": oid, "payment_status": "paid", "status": "complete",
                    "amount": o["total"], "provider": "stripe", "created_at": T0})
    # --- vendor goods with their keyed sale entries
    for i in range(120):
        k = nxt(); oid = _id("vg", k); sid = f"cs_{oid}"; vid = f"vendor-{i % 7}"
        o = _order(oid, k, total_p=120000, paid_session_id=sid, paid_at=T0,
                   items=[{"vendor_id": vid, "total_paise": 120000, "total": 1200.0, "taxable_paise": 114286}],
                   fulfilments=[{"vendor_id": vid, "status": "delivered", "events": [{"status": "delivered", "at": T0}]}])
        orders.append(o)
        txs.append({"id": f"tx-{oid}", "session_id": sid, "order_id": oid, "payment_status": "paid", "status": "complete",
                    "amount": 1200.0, "provider": "razorpay", "created_at": T0})
        ledger.append({"id": f"le-{oid}", "vendor_id": vid, "type": "SALE_COLLECTED", "amount_paise": 120000, "order_id": oid,
                       "source_key": f"sale:{oid}:{vid}", "posted_at": T0})
    # --- COD: collected with evidence / held / cash due / cancelled before cash
    for i in range(160):
        k = nxt(); oid = _id("cod", k); t = R.choice([49900, 89900])
        shape = i % 4
        if shape == 0:
            o = _order(oid, k, total_p=t, payment_method="cod", payment_status="paid", paid_at=T0, cod_collected_paise=t,
                       cod_expected_paise=t, cod_collected_at=T0,
                       cod_collection={"type": "courier_confirmation", "reference": f"AWB-{oid}", "collected_paise": t, "expected_paise": t})
        elif shape == 1:
            o = _order(oid, k, total_p=t, payment_method="cod", payment_status="cod_discrepancy", status="confirmed",
                       cod_discrepancy={"status": "open", "expected_paise": t, "collected_paise": t - 1000, "reason": "amount_mismatch"})
        elif shape == 2:
            o = _order(oid, k, total_p=t, payment_method="cod", payment_status="cod_pending", status="confirmed")
        else:
            o = _order(oid, k, total_p=t, payment_method="cod", payment_status="cod_pending", status="cancelled", cancelled_at=T0)
        orders.append(o)
    # --- partially refunded, and cancelled paid orders with their (legacy, hold-less) case
    for i in range(80):
        k = nxt(); oid = _id("rf", k); sid = f"cs_{oid}"
        if i % 2 == 0:
            o = _order(oid, k, total_p=204900, paid_session_id=sid, paid_at=T0, payment_status="partially_refunded",
                       refunded_paise=50000, refunded_amount=500.0)
        else:
            o = _order(oid, k, total_p=204900, paid_session_id=sid, paid_at=T0, status="cancelled", cancelled_at=T0)
            cases.append({"id": f"rc-{oid}", "number": f"RFD{k:06d}", "source_key": f"cancel:{oid}", "order_id": oid, "kind": "cancellation",
                          "amount_paise": 204900, "status": "awaiting_review", "events": [], "created_at": T0})
        orders.append(o)
        txs.append({"id": f"tx-{oid}", "session_id": sid, "order_id": oid, "payment_status": "paid", "status": "complete",
                    "amount": 2049.0, "provider": "stripe", "created_at": T0})
    # --- refund cases waiting for COD cash (owner-approved P03E-R06): tracked, nothing reserved
    for i in range(20):
        k = nxt(); oid = _id("aw", k)
        o = _order(oid, k, total_p=89900, payment_method="cod", payment_status="cod_pending", status="delivered",
                   refund_holds=[{"key": f"return:{oid}", "amount_paise": 0, "requested_paise": 89900, "awaiting_cash": True, "kind": "return", "at": T0}],
                   refund_hold_version=1)
        orders.append(o)
        cases.append({"id": f"rc-{oid}", "number": f"RFD{k:06d}", "source_key": f"return:{oid}", "order_id": oid, "kind": "return",
                      "amount_paise": 89900, "status": "awaiting_review", "awaiting_cash": True, "events": [], "created_at": T0})
    # --- MORE THAN ONE SWEEP BATCH of cancellation obligations still to be turned into cases (marker written, case pending)
    marked = []
    for i in range(250):
        k = nxt(); oid = _id("ob", k); sid = f"cs_{oid}"
        orders.append(_order(oid, k, total_p=49900, paid_session_id=sid, paid_at=T0, status="cancelled", cancelled_at=T0, refund_due_cancel=True))
        txs.append({"id": f"tx-{oid}", "session_id": sid, "order_id": oid, "payment_status": "paid", "status": "complete",
                    "amount": 499.0, "provider": "stripe", "created_at": T0})
        marked.append(oid)
    # --- seeded inconsistencies
    def bad(prefix, reason, **kw):
        k = nxt(); oid = _id(prefix, k); sid = f"cs_{oid}"
        o = _order(oid, k, paid_session_id=sid, paid_at=T0, **kw)
        orders.append(o)
        if o["payment_method"] != "cod":
            txs.append({"id": f"tx-{oid}", "session_id": sid, "order_id": oid, "payment_status": "paid", "status": "complete",
                        "amount": o["total"], "provider": "stripe", "created_at": T0})
        _seed(reason, oid)
        return o
    for i in range(3):
        bad("x1", "cancelled_order_with_captured_money_and_no_obligation", status="cancelled", cancelled_at=T0)
    for i in range(2):
        o = bad("x2", "cod_resolved_after_cancellation", total_p=49900, payment_method="cod", status="cancelled", cancelled_at=T0,
                cod_collected_paise=49900, cod_expected_paise=49900, cod_collected_at="2026-10-02T10:00:00+00:00",
                cod_collection={"type": "courier_confirmation", "reference": "AWB-X2-" + str(i), "collected_paise": 49900, "expected_paise": 49900})
        cases.append({"id": f"rc-{o['id']}", "number": "RFDX2" + str(i), "source_key": f"cancel:{o['id']}", "order_id": o["id"],
                      "kind": "cancellation", "amount_paise": 49900, "status": "awaiting_review", "events": [], "created_at": T0})
    for i in range(2):
        o = bad("x3", "refund_recorded_without_money_in", payment_status="refunded", refunded_paise=49900)
        o.pop("paid_session_id"); o.pop("paid_at")
        txs.pop()                                       # no attempt either: money was never in
    for i in range(2):
        o = bad("x4", "liabilities_exceed_money_in", total_p=120000)
        for j in range(2):
            cases.append({"id": f"rc-{o['id']}-{j}", "number": f"RFDX4{i}{j}", "source_key": f"x4:{o['id']}:{j}", "order_id": o["id"],
                          "kind": "goodwill", "amount_paise": 100000, "status": "awaiting_review", "events": [], "created_at": T0})
    for i in range(2):
        o = bad("x5", "cod_sale_on_unsupplied_group", total_p=120000, payment_method="cod", cod_collected_paise=120000,
                cod_expected_paise=120000, cod_collection={"type": "courier_confirmation", "reference": f"AWB-X5-{i}",
                                                           "collected_paise": 120000, "expected_paise": 120000},
                items=[{"vendor_id": "vendor-x5", "total_paise": 120000, "total": 1200.0, "taxable_paise": 114286}],
                fulfilments=[{"vendor_id": "vendor-x5", "status": "rejected", "events": []}])
        ledger.append({"id": f"le-{o['id']}", "vendor_id": "vendor-x5", "type": "SALE_COLLECTED", "amount_paise": 120000, "order_id": o["id"],
                       "source_key": f"sale:{o['id']}:vendor-x5", "posted_at": T0})
        cases.append({"id": f"rc-{o['id']}", "number": f"RFDX5{i}", "source_key": f"vreject:{o['id']}:vendor-x5", "order_id": o["id"],
                      "kind": "vendor_rejection", "amount_paise": 120000, "status": "awaiting_review", "events": [], "created_at": T0})
    for i in range(2):
        bad("x6", "cod_excess_without_refund_case", total_p=49900, payment_method="cod", cod_collected_paise=59900, cod_expected_paise=49900,
            cod_excess_paise=10000, cod_collection={"type": "courier_confirmation", "reference": f"AWB-X6-{i}", "collected_paise": 59900,
                                                    "expected_paise": 49900})
    for i in range(2):
        o = bad("x7", "order_marked_refunded_without_refund", payment_method="cod", payment_status="cod_pending", status="refunded")
        o.pop("paid_session_id"); o.pop("paid_at")
    for i in range(2):
        bad("x8", "cancelled_order_with_open_cod_discrepancy", payment_method="cod", payment_status="cod_discrepancy", status="cancelled",
            cancelled_at=T0, cod_discrepancy={"status": "open", "expected_paise": 49900, "collected_paise": 30000})
    ref = "AWB-SHARED-REF"
    for i in range(2):
        bad("x9", "cod_evidence_reference_on_more_than_one_order", payment_method="cod", cod_collected_paise=49900, cod_expected_paise=49900,
            total_p=49900, cod_collection={"type": "courier_confirmation", "reference": ref, "collected_paise": 49900, "expected_paise": 49900})
    await db.orders.insert_many(orders)
    await db.payment_transactions.insert_many(txs)
    await db.refund_cases.insert_many(cases)
    await db.vendor_ledger.insert_many(ledger)
    # a live maintenance run interrupted in the MIDDLE of the obligations (as production could leave it)
    mid = sorted(marked)[len(marked) // 2]
    await db.job_checkpoints.insert_one({"_id": "refund_obligations_cancel", "last_key": mid, "updated_at": now_iso()})
    return marked


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app, raise_server_exceptions=False) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            await db_indexes.apply()
            return await build()
        client.marked = client.portal.call(seed)
        yield client
        client.portal.call(lambda: server.client.drop_database(os.environ["DB_NAME"]))


def _fingerprint(c):
    """Whole database, minus documents MongoDB's TTL monitor may delete meanwhile (P03E-FLAKY-02: tests/fingerprint_util.py)."""
    from fingerprint_util import db_fingerprint
    return c.portal.call(lambda: db_fingerprint(db))


def _findings(report):
    """(domain, reason, order) for every issue in the domains under test - detection time excluded so runs compare."""
    out = set()
    for dom in ("liabilities", "cod"):
        for i in report["domains"][dom]["issues"]:
            for oid in str(i.get("order_id") or "").split(","):
                out.add((dom, i["reason"], oid))
    return out


def test_dry_run_is_read_only_complete_reproducible_and_finds_every_seeded_issue(c):
    before = _fingerprint(c)
    r1 = c.portal.call(lambda: reconciliation.run())
    r2 = c.portal.call(lambda: reconciliation.run())
    assert _fingerprint(c) == before                                            # read-only: nothing written anywhere
    assert r1["read_only"] is True and all(d["status"] != "error" for d in r1["domains"].values()), \
        {k: d.get("error") for k, d in r1["domains"].items() if d["status"] == "error"}
    f1, f2 = _findings(r1), _findings(r2)
    assert f1 == f2                                                             # reproducible
    found = {(reason, oid) for _, reason, oid in f1}
    for reason, oids in SEEDED.items():                                         # every seeded inconsistency is found
        for oid in oids:
            assert (reason, oid) in found, f"missed {reason} on {oid}"
    seeded_ids = set().union(*SEEDED.values())
    unexpected = sorted(x for x in f1 if x[2] not in seeded_ids)
    assert not unexpected, unexpected[:10]                                      # nothing on the clean, legacy or waiting shapes
    # pagination and the live checkpoint do not hide obligations: all 250 still-to-open cancellation cases are counted
    assert r1["domains"]["refunds"]["checks"]["obligations_without_case"] >= 250
    # cases waiting for COD cash are legitimate (owner-approved P03E-R06): counted, not reported as issues
    assert r1["domains"]["liabilities"]["checks"]["liabilities_awaiting_cash"] == 20
    print("\nDRY RUN SUMMARY", json.dumps({k: {"status": d["status"], "issues": len(d["issues"]),
                                               "attention": {x: d["checks"].get(x) for x in d.get("attention_checks", []) if d["checks"].get(x)}}
                                           for k, d in r1["domains"].items()}, sort_keys=True))
