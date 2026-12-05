"""Whole-database fingerprint for the read-only checks of the Programme 03 reconciliation suites.

Root cause of P03E-FLAKY-02 (Programme 03-F): `tests/conftest.py` sets ORDER_SUBMIT_WINDOW_SECONDS=0, so every duplicate-submission
claim (`order_submissions`) a test creates has ALREADY expired; MongoDB's own TTL monitor (every 60 s, `ttlMonitorSleepSecs`)
deletes such documents at an arbitrary moment. A before / after comparison whose window contained one of those passes saw documents
disappear that the code under test never touched (captured in the 03-F full regression; reproduced by running the TTL monitor
every second).

Documents MongoDB itself may delete during a comparison are therefore left out: those in a TTL-indexed collection whose expiry
(indexed date + expireAfterSeconds) is before now + TTL_MARGIN_SECONDS. Everything else is compared - including every write the code
under test makes to a TTL collection with a later expiry. The margin must exceed the comparison window (seconds in these suites).
"""
import json
from datetime import datetime, timedelta, timezone

TTL_MARGIN_SECONDS = 300


async def _ttl_fields(db, name):
    out = []
    for spec in (await db[name].index_information()).values():
        if "expireAfterSeconds" in spec and len(spec.get("key", [])) == 1:
            out.append((spec["key"][0][0], int(spec["expireAfterSeconds"])))
    return out


def _may_expire(doc, ttl, horizon):
    for field, after in ttl:
        v = doc.get(field)
        if isinstance(v, datetime):
            exp = (v if v.tzinfo else v.replace(tzinfo=timezone.utc)) + timedelta(seconds=after)
            if exp < horizon:
                return True
    return False


async def db_fingerprint(db) -> dict:
    horizon = datetime.now(timezone.utc) + timedelta(seconds=TTL_MARGIN_SECONDS)
    out = {}
    for name in sorted(await db.list_collection_names()):
        ttl = await _ttl_fields(db, name)
        docs = await db[name].find({}).to_list(None)
        out[name] = sorted(json.dumps(d, default=str, sort_keys=True) for d in docs if not (ttl and _may_expire(d, ttl, horizon)))
    return out
