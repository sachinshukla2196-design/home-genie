"""V6-04: deleting a notification.

A member deletes one of their OWN notifications (DELETE /api/notifications/{id}). It is a soft delete (`deleted_at`) so the rows
other writers use as "already sent" markers stay, and every list / count the member sees leaves it out. Checked against the
PERSISTED database: persistence after reload, scope (someone else's id is refused exactly like an unknown id), idempotent retries
and concurrent duplicates, unread counts, and the vendor list's filters.
In-process, THROWAWAY database on the isolated test MongoDB only; no SMS, e-mail or push provider is called.
Run in its own process: `pytest tests/test_v6_04_notifications.py -n 0`.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_v604_test"), "JWT_SECRET": "v604-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)
os.environ.pop("STRIPE_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import db_indexes  # noqa: E402
from core import db, hash_password, create_token, now_iso, new_id, create_notification, notify_order_vendors  # noqa: E402

S = {}


def _hdr(key):
    return {"Authorization": f"Bearer {create_token(S[key]['id'])}"}


def _run(c, fn):
    return c.portal.call(fn)


@pytest.fixture(scope="module")
def c():
    with TestClient(server.app, raise_server_exceptions=False) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            await db_indexes.apply()
            for key, role, did in (("cust", "customer", "CUV60401"), ("hg", "distributor", "HGV60401"), ("adm", "admin", "V604ADM"),
                                   ("sup", "super_admin", "V604SUP"), ("ven", "vendor", "V604VEN")):
                u = {"id": new_id(), "distributor_id": did, "full_name": key, "mobile": f"91000770{len(S):02d}", "email": None,
                     "password_hash": hash_password("Pass-1234x"), "role": role,
                     "status": "customer" if role == "customer" else "green", "account_status": "active",
                     "created_at": now_iso(), "updated_at": now_iso()}
                await db.users.insert_one(dict(u))
                S[key] = u
            S["vendor"] = {"id": new_id(), "user_id": S["ven"]["id"], "vendor_code": "V604", "business_name": "Vendor V604",
                           "status": "approved", "categories": ["Sarees"], "created_at": now_iso(), "updated_at": now_iso()}
            await db.vendors.insert_one(dict(S["vendor"]))
        _run(client, seed)
        yield client
        _run(client, lambda: server.client.drop_database(os.environ["DB_NAME"]))


# ---------------------------------------------------------------------------------------------------------------- helpers
def _notify(c, key, ntype="order", title="Hello", read=False, meta=None):
    n = _run(c, lambda: create_notification(S[key]["id"], ntype, title, title + " message", meta=meta))
    if read:
        _run(c, lambda: db.notifications.update_one({"id": n["id"]}, {"$set": {"read": True}}))
    return n["id"]


def _row(c, nid):
    return _run(c, lambda: db.notifications.find_one({"id": nid}, {"_id": 0}))


def _list(c, key):
    r = c.get("/api/notifications", headers=_hdr(key))
    assert r.status_code == 200, r.text
    return r.json()


def _ids(c, key):
    return [n["id"] for n in _list(c, key)["items"]]


def _delete(c, key, nid):
    return c.delete(f"/api/notifications/{nid}", headers=_hdr(key))


def _fresh(c, key):
    """Start a test with an empty inbox for this account (rows of other tests are removed outright: test data only)."""
    _run(c, lambda: db.notifications.delete_many({"user_id": S[key]["id"]}))


# ---------------------------------------------------------------------------------------------------------------- delete own
def test_delete_own_notification_removes_it_and_persists_after_reload(c):
    _fresh(c, "cust")
    keep, gone = _notify(c, "cust", title="Keep"), _notify(c, "cust", title="Gone")
    assert set(_ids(c, "cust")) == {keep, gone}
    r = _delete(c, "cust", gone)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and body["deleted"] and body["already_deleted"] is False and body["id"] == gone
    # persistence: a fresh read (what a page refresh does) still leaves it out
    assert _ids(c, "cust") == [keep]
    assert _ids(c, "cust") == [keep]
    # soft delete: the row is kept, marked, and owned by the same member
    row = _row(c, gone)
    assert row is not None and row["deleted_at"] and row["deleted_by"] == S["cust"]["id"] and row["user_id"] == S["cust"]["id"]
    assert _row(c, keep).get("deleted_at") is None


def test_deleted_notification_is_left_out_of_the_dashboard_preview(c):
    _fresh(c, "hg")
    keep, gone = _notify(c, "hg", title="Keep"), _notify(c, "hg", title="Gone")
    assert _delete(c, "hg", gone).status_code == 200
    r = c.get("/api/dashboard", headers=_hdr("hg"))
    assert r.status_code == 200, r.text
    ids = [n["id"] for n in r.json()["notifications"]]
    assert keep in ids and gone not in ids


# ---------------------------------------------------------------------------------------------------------------- scope
def test_someone_elses_notification_is_refused_like_an_unknown_id(c):
    _fresh(c, "cust")
    _fresh(c, "hg")
    theirs = _notify(c, "hg", title="Private")
    r_other = _delete(c, "cust", theirs)
    r_unknown = _delete(c, "cust", "does-not-exist-" + new_id())
    assert r_other.status_code == 404 and r_unknown.status_code == 404
    assert r_other.json() == r_unknown.json() == {"detail": "Notification not found."}      # nothing reveals that the id exists
    assert _row(c, theirs).get("deleted_at") is None
    assert _ids(c, "hg") == [theirs]


@pytest.mark.parametrize("who", ["adm", "sup", "ven"])
def test_admin_and_vendor_roles_cannot_delete_a_members_notification(c, who):
    _fresh(c, "cust")
    nid = _notify(c, "cust")
    r = _delete(c, who, nid)
    assert r.status_code == 404, r.text
    assert _row(c, nid).get("deleted_at") is None and _ids(c, "cust") == [nid]


def test_admin_deletes_only_their_own_notification(c):
    _fresh(c, "adm")
    nid = _notify(c, "adm", ntype="security")
    assert _delete(c, "adm", nid).status_code == 200
    assert _ids(c, "adm") == []


def test_unauthenticated_delete_is_refused(c):
    _fresh(c, "cust")
    nid = _notify(c, "cust")
    assert c.delete(f"/api/notifications/{nid}").status_code == 401
    assert c.delete(f"/api/notifications/{nid}", headers={"Authorization": "Bearer not-a-token"}).status_code == 401
    assert _row(c, nid).get("deleted_at") is None


def test_nonexistent_id_is_404_and_changes_nothing(c):
    _fresh(c, "cust")
    nid = _notify(c, "cust")
    r = _delete(c, "cust", "nope")
    assert r.status_code == 404
    assert _ids(c, "cust") == [nid]


# ---------------------------------------------------------------------------------------------------------------- retries
def test_repeated_delete_is_idempotent_and_keeps_the_first_timestamp(c):
    _fresh(c, "cust")
    nid = _notify(c, "cust")
    first = _delete(c, "cust", nid)
    assert first.status_code == 200 and first.json()["already_deleted"] is False
    stamp = _row(c, nid)["deleted_at"]
    again = _delete(c, "cust", nid)
    assert again.status_code == 200, again.text
    assert again.json()["deleted"] is True and again.json()["already_deleted"] is True
    assert _row(c, nid)["deleted_at"] == stamp
    assert _ids(c, "cust") == []


def test_concurrent_duplicate_deletes_succeed_once(c):
    _fresh(c, "cust")
    nid = _notify(c, "cust")
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: _delete(c, "cust", nid), range(6)))
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    assert sum(1 for r in results if r.json()["already_deleted"] is False) == 1
    assert _ids(c, "cust") == []


# ---------------------------------------------------------------------------------------------------------------- counts
def test_unread_count_follows_deletes_and_read_markers_are_kept(c):
    _fresh(c, "cust")
    unread_a, unread_b = _notify(c, "cust", title="A"), _notify(c, "cust", title="B")
    read_c = _notify(c, "cust", title="C", read=True)
    assert _list(c, "cust")["unread"] == 2
    r = _delete(c, "cust", read_c)                       # deleting a READ notification leaves the unread count alone
    assert r.json()["unread"] == 2 and _list(c, "cust")["unread"] == 2
    r = _delete(c, "cust", unread_a)                     # deleting an UNREAD one takes it off the count
    assert r.json()["unread"] == 1
    data = _list(c, "cust")
    assert data["unread"] == 1 and [n["id"] for n in data["items"]] == [unread_b]
    assert next(n for n in data["items"] if n["id"] == unread_b)["read"] is False      # the survivor keeps its own state


def test_read_actions_never_touch_or_resurrect_a_deleted_notification(c):
    _fresh(c, "cust")
    live, gone = _notify(c, "cust", title="Live"), _notify(c, "cust", title="Gone")
    assert _delete(c, "cust", gone).status_code == 200
    assert c.post(f"/api/notifications/{gone}/read", headers=_hdr("cust")).status_code == 200
    assert c.post("/api/notifications/read-all", headers=_hdr("cust")).status_code == 200
    assert _row(c, gone)["read"] is False and _row(c, gone)["deleted_at"]
    assert _row(c, live)["read"] is True
    assert _ids(c, "cust") == [live] and _list(c, "cust")["unread"] == 0


def test_older_rows_without_the_field_still_list(c):
    _fresh(c, "cust")
    legacy = new_id()
    _run(c, lambda: db.notifications.insert_one({"id": legacy, "user_id": S["cust"]["id"], "type": "order", "title": "Old",
                                                 "message": "Old", "meta": {}, "read": False, "created_at": now_iso()}))
    data = _list(c, "cust")
    assert [n["id"] for n in data["items"]] == [legacy] and data["unread"] == 1
    assert _delete(c, "cust", legacy).status_code == 200 and _ids(c, "cust") == []


# ---------------------------------------------------------------------------------------------------------------- vendor list + filters
def _vendor_list(c, **params):
    r = c.get("/api/vendor/notifications", params=params, headers=_hdr("ven"))
    assert r.status_code == 200, r.text
    return r.json()


def test_vendor_list_filters_totals_and_unread_leave_deleted_rows_out(c):
    _fresh(c, "ven")
    o1, o2 = _notify(c, "ven", ntype="order", title="O1"), _notify(c, "ven", ntype="order", title="O2")
    s1 = _notify(c, "ven", ntype="stock", title="S1")
    o3_read = _notify(c, "ven", ntype="order", title="O3", read=True)
    before = _vendor_list(c)
    assert before["total"] == 4 and before["unread"] == 3
    assert _delete(c, "ven", o1).status_code == 200
    all_rows = _vendor_list(c)
    assert {n["id"] for n in all_rows["items"]} == {o2, s1, o3_read} and all_rows["total"] == 3 and all_rows["unread"] == 2
    orders = _vendor_list(c, type="order")
    assert {n["id"] for n in orders["items"]} == {o2, o3_read} and orders["total"] == 2
    unread_orders = _vendor_list(c, type="order", unread="true")
    assert [n["id"] for n in unread_orders["items"]] == [o2] and unread_orders["total"] == 1
    stock = _vendor_list(c, type="stock", unread="true")
    assert [n["id"] for n in stock["items"]] == [s1] and stock["unread"] == 2       # unread is account-wide, as before
    paged = _vendor_list(c, page=1, page_size=2)
    assert paged["total"] == 3 and len(paged["items"]) == 2 and o1 not in {n["id"] for n in paged["items"]}


def test_deleting_a_dedupe_marker_does_not_make_the_notice_send_again(c):
    """The reason it is a soft delete: notify_order_vendors skips an order notice whose marker row exists."""
    _fresh(c, "ven")
    order = {"id": "ord-" + new_id(), "fulfilments": [{"vendor_id": S["vendor"]["id"]}]}
    _run(c, lambda: notify_order_vendors(order, "New order", "You have a new order"))
    first = _ids(c, "ven")
    assert len(first) == 1
    assert _delete(c, "ven", first[0]).status_code == 200
    _run(c, lambda: notify_order_vendors(order, "New order", "You have a new order"))
    assert _ids(c, "ven") == []
    assert _run(c, lambda: db.notifications.count_documents({"user_id": S["ven"]["id"]})) == 1
