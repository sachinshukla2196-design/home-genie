"""V6-01: image uploads - provider choice (Emergent / server-side Cloudinary / none), validation, ownership, persistence.

Root cause addressed: on a deployment without EMERGENT_LLM_KEY (the API runs on Vercel) every server-side upload failed with a
misleading 502 "Image upload failed. Please try again." Now the configured provider is used, "no provider" is an honest 503,
and success is reported only when the provider write, the `files` record and (profile photo) the user's photo reference exist.

Both providers are replaced by in-process fakes at the HTTP-call level (`requests.post/put/get`); any other outgoing request
fails the test, so no external service is ever called. In-process TestClient, THROWAWAY database (DB_NAME) on the isolated
test MongoDB only. Run alone: `pytest tests/test_v6_01_image_upload.py -n 0`.
"""
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

os.environ.update({"VERCEL": "1", "DB_NAME": os.environ.get("DB_NAME", "homegenies_v6_01_upload_test"), "JWT_SECRET": "v601-" + "k" * 40,
                   "CORS_ORIGINS": "https://home-genie-9zfc.vercel.app", "CRON_SECRET": "cron-test-secret"})
os.environ.pop("ADMIN_EMAIL", None)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
import db_indexes  # noqa: E402
import storage  # noqa: E402
from core import db  # noqa: E402
from p01_harness import World, seed_world, hdr  # noqa: E402

S = {}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64
CLOUD = {"CLOUDINARY_CLOUD_NAME": "hgtest", "CLOUDINARY_API_KEY": "k123", "CLOUDINARY_API_SECRET": "unit-test-secret-value",
         "CLOUDINARY_UPLOAD_PRESET": ""}
PROVIDER_ENV = ["EMERGENT_LLM_KEY", "IMAGE_STORAGE_PROVIDER", *CLOUD]


@pytest.fixture(scope="module")
def w():
    with TestClient(server.app, raise_server_exceptions=False) as client:
        async def seed():
            await server.client.drop_database(os.environ["DB_NAME"])
            await server._init_db()
            await db_indexes.apply()
            await seed_world(S, "V6")
        client.portal.call(seed)
        yield World(client, S, "V6SELL")
        client.portal.call(lambda: server.client.drop_database(os.environ["DB_NAME"]))


class FakeResp:
    def __init__(self, status=200, body=None, content=b"", ctype="application/json"):
        self.status_code, self._body, self.content, self.headers = status, body, content, {"Content-Type": ctype}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class Fake:
    """Both providers in memory. `fail` makes the next writes answer that HTTP status (or "timeout")."""

    def __init__(self):
        self.emergent, self.cloud, self.calls, self.fail, self.bad_url = {}, {}, [], None, False

    def _maybe_fail(self):
        if self.fail == "timeout":
            raise requests.Timeout("fake timeout")
        if self.fail:
            return FakeResp(self.fail, {"error": {"message": "nope"}})
        return None

    def post(self, url, json=None, data=None, files=None, timeout=None, **kw):
        assert timeout, "every provider call needs a timeout"
        if url.endswith("/objstore/api/v1/storage/init"):
            self.calls.append(("emergent_init",))
            assert json == {"emergent_key": os.environ["EMERGENT_LLM_KEY"]}
            return FakeResp(body={"storage_key": "sk-test"})
        if url == "https://api.cloudinary.com/v1_1/hgtest/image/upload":
            self.calls.append(("cloud_put", dict(data)))
            failed = self._maybe_fail()
            if failed:
                return failed
            params = {k: v for k, v in data.items() if k not in ("api_key", "signature")}
            to_sign = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] not in (None, ""))
            assert data["signature"] == hashlib.sha1((to_sign + CLOUD["CLOUDINARY_API_SECRET"]).encode()).hexdigest()
            assert data["api_key"] == "k123" and "api_secret" not in data and params["overwrite"] == "false"
            pid = f"{params['folder']}/{params['public_id']}"
            assert pid not in self.cloud, "an upload must never overwrite"
            name, body, ctype = files["file"]
            self.cloud[pid] = (body, ctype)
            ext = name.rsplit(".", 1)[1]
            url = "https://evil.example.com/x.jpg" if self.bad_url else f"https://res.cloudinary.com/hgtest/image/upload/v1/{pid}.{ext}"
            return FakeResp(body={"secure_url": url, "public_id": pid, "bytes": len(body)})
        raise AssertionError(f"unexpected POST {url}")

    def put(self, url, headers=None, data=None, timeout=None, **kw):
        assert timeout and headers["X-Storage-Key"] == "sk-test"
        path = url.split("/objstore/api/v1/storage/objects/", 1)[1]
        self.calls.append(("emergent_put", path))
        failed = self._maybe_fail()
        if failed:
            return failed
        assert path not in self.emergent, "an upload must never overwrite"
        self.emergent[path] = (data, headers["Content-Type"])
        return FakeResp(body={"path": path, "size": len(data)})

    def get(self, url, headers=None, timeout=None, **kw):
        path = url.split("/objstore/api/v1/storage/objects/", 1)[1]
        data, ctype = self.emergent[path]
        return FakeResp(content=data, ctype=ctype)


@pytest.fixture
def fake(monkeypatch):
    for k in PROVIDER_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(storage, "_storage_key", None)

    def no_network(*a, **k):
        raise AssertionError("no real network call may happen in this suite")
    monkeypatch.setattr(requests.sessions.Session, "request", no_network)
    f = Fake()
    monkeypatch.setattr(requests, "post", f.post)
    monkeypatch.setattr(requests, "put", f.put)
    monkeypatch.setattr(requests, "get", f.get)
    return f


@pytest.fixture
def emergent(fake, monkeypatch):
    monkeypatch.setenv("EMERGENT_LLM_KEY", "emergent-test-key")
    return fake


@pytest.fixture
def cloud(fake, monkeypatch):
    for k, v in CLOUD.items():
        monkeypatch.setenv(k, v)
    return fake


def _photo(w, who, data=JPG, name="photo.jpg", ctype="image/jpeg", **kw):
    return w.c.post("/api/uploads/profile-photo", headers=hdr(S[who]["id"]), files={"file": (name, data, ctype)}, **kw)


def _admin(w, who, data=PNG, name="p.png", ctype="image/png", endpoint="/api/admin/uploads/product-image"):
    return w.c.post(endpoint, headers=hdr(S[who]["id"]), files={"file": (name, data, ctype)})


def _path(url):
    return url.split("/api/files/", 1)[1]


def _rec(w, path):
    return w.run(lambda: db.files.find_one({"storage_path": path}, {"_id": 0}))


def _count(w):
    return w.run(lambda: db.files.count_documents({}))


def _user(w, who):
    return w.run(lambda: db.users.find_one({"id": S[who]["id"]}, {"_id": 0}))


# ================================================================ valid uploads, each provider
def test_emergent_profile_photo_is_stored_recorded_saved_on_the_profile_and_served(w, emergent):
    r = _photo(w, "cust")
    assert r.status_code == 200, r.text
    body = r.json()
    url, path = body["url"], _path(body["url"])
    assert path.startswith(f"home-genies/profile/{S['cust']['id']}/") and path.endswith(".jpg") and path in emergent.emergent
    rec = _rec(w, path)
    assert rec["provider"] == "emergent" and rec["owner_id"] == S["cust"]["id"] and rec["content_type"] == "image/jpeg" and not rec["is_deleted"]
    assert body["persisted"] is True and body["user"]["photo"] == url and "password_hash" not in body["user"]
    assert _user(w, "cust")["photo"] == url
    got = w.c.get(f"/api/files/{path}")
    assert got.status_code == 200 and got.content == JPG and got.headers["content-type"] == "image/jpeg"
    assert w.run(lambda: db.audit_logs.find_one({"action": "profile_photo_updated", "entity_id": S["cust"]["id"]})) is not None


def test_cloudinary_is_used_server_side_when_emergent_is_not_configured(w, cloud):
    r = _admin(w, "adm")
    assert r.status_code == 200, r.text
    path = _path(r.json()["url"])
    assert path.startswith(f"home-genies/products/{S['adm']['id']}/")
    rec = _rec(w, path)
    assert rec["provider"] == "cloudinary" and rec["remote_url"].startswith("https://res.cloudinary.com/hgtest/image/upload/")
    sent = [c[1] for c in cloud.calls if c[0] == "cloud_put"][-1]
    assert sent["folder"] == "homegenies/platform/products" and sent["public_id"] == path.rsplit("/", 1)[1].split(".")[0]
    assert sent["allowed_formats"] == "jpg,png,webp"
    got = w.c.get(f"/api/files/{path}", follow_redirects=False)
    assert got.status_code == 302 and got.headers["location"] == rec["remote_url"]


def test_cloudinary_profile_photo_goes_to_the_users_own_folder(w, cloud):
    r = _photo(w, "cust2")
    assert r.status_code == 200, r.text
    sent = [c[1] for c in cloud.calls if c[0] == "cloud_put"][-1]
    assert sent["folder"] == f"homegenies/users/{S['cust2']['id']}/profile"
    assert _user(w, "cust2")["photo"] == r.json()["url"]


def test_emergent_is_preferred_and_the_provider_can_be_forced(w, emergent, monkeypatch):
    for k, v in CLOUD.items():
        monkeypatch.setenv(k, v)
    assert storage.storage_provider() == "emergent"
    assert _rec(w, _path(_admin(w, "adm").json()["url"]))["provider"] == "emergent"
    monkeypatch.setenv("IMAGE_STORAGE_PROVIDER", "cloudinary")
    assert storage.storage_provider() == "cloudinary"
    assert _rec(w, _path(_admin(w, "adm").json()["url"]))["provider"] == "cloudinary"
    monkeypatch.delenv("CLOUDINARY_API_SECRET")
    assert storage.storage_provider() is None                     # forced to an unconfigured provider: not silently another one


@pytest.mark.parametrize("data,name,declared,real,ext", [
    (WEBP, "a.webp", "image/webp", "image/webp", "webp"),
    (JPG, "a.png", "image/png", "image/jpeg", "jpg"),              # declared PNG, really JPEG: stored and served as JPEG
    (JPG, "a.jpg", "image/jpg", "image/jpeg", "jpg"),              # a common browser alias is accepted
    (PNG, "a", "application/octet-stream", "image/png", "png"),    # no useful declared type: the bytes decide
])
def test_the_real_type_is_sniffed_from_the_bytes(w, emergent, data, name, declared, real, ext):
    r = _admin(w, "adm", data=data, name=name, ctype=declared)
    assert r.status_code == 200, r.text
    path = _path(r.json()["url"])
    assert path.endswith("." + ext) and _rec(w, path)["content_type"] == real and emergent.emergent[path][1] == real


# ================================================================ refused files
@pytest.mark.parametrize("data,name,ctype", [
    (b"just some text", "notes.txt", "text/plain"),
    (b"GIF89a" + b"\x00" * 32, "anim.png", "image/png"),          # a GIF is not an allowed type even when labelled PNG
    (b"<svg onload=alert(1)>", "logo.png", "image/png"),
    (b"MZ\x90\x00 executable", "photo.jpg", "image/jpeg"),
    (b"", "empty.jpg", "image/jpeg"),
    (JPG, "photo.html", "text/html"),                              # an explicit non-image type is refused before sniffing
])
def test_invalid_or_disguised_files_are_refused_and_nothing_is_stored(w, emergent, data, name, ctype):
    before, photo = _count(w), _user(w, "cust").get("photo")
    r = _photo(w, "cust", data=data, name=name, ctype=ctype)
    assert r.status_code == 400, r.text
    assert _count(w) == before and not [c for c in emergent.calls if c[0] == "emergent_put"] and _user(w, "cust").get("photo") == photo


def test_oversized_images_are_refused_without_calling_the_provider(w, emergent):
    before = _count(w)
    r = _admin(w, "adm", data=PNG + b"\x00" * (5 * 1024 * 1024))
    assert r.status_code == 400 and "5 MB" in r.json()["detail"]
    assert _count(w) == before and not emergent.calls
    assert _admin(w, "adm", data=PNG + b"\x00" * (5 * 1024 * 1024 - len(PNG))).status_code == 200    # exactly 5 MB is fine


# ================================================================ provider not configured / failing
def test_without_any_provider_uploads_answer_a_clear_503_and_record_nothing(w, fake):
    before, photo = _count(w), _user(w, "cust").get("photo")
    for r in (_photo(w, "cust"), _admin(w, "adm"), _admin(w, "adm", endpoint="/api/admin/uploads/image?kind=merchandising")):
        assert r.status_code == 503, r.text
        assert "not configured" in r.json()["detail"] and "try again" not in r.json()["detail"].lower()
    assert _count(w) == before and _user(w, "cust").get("photo") == photo and not fake.calls


@pytest.mark.parametrize("provider", ["emergent", "cloud"])
@pytest.mark.parametrize("fail,code", [(500, 502), ("timeout", 504), (401, 503), (439, 507), (400, 400)])
def test_a_provider_failure_is_never_reported_as_success(w, request, provider, fail, code):
    f = request.getfixturevalue(provider)
    f.fail = fail
    before, photo = _count(w), _user(w, "cust").get("photo")
    r = _photo(w, "cust")
    assert r.status_code == code, r.text
    assert "url" not in r.json() and _count(w) == before and _user(w, "cust").get("photo") == photo


def test_a_cloudinary_answer_without_our_image_url_is_a_failure(w, cloud):
    cloud.bad_url = True
    before = _count(w)
    assert _admin(w, "adm").status_code == 502 and _count(w) == before


def test_if_the_file_record_cannot_be_saved_the_upload_fails_and_the_profile_is_untouched(w, emergent, monkeypatch):
    coll = type(db.files)
    original = coll.insert_one

    def failing(self, doc, *a, **k):
        if self.name == "files":
            raise RuntimeError("db down")
        return original(self, doc, *a, **k)
    monkeypatch.setattr(coll, "insert_one", failing)
    photo = _user(w, "cust").get("photo")
    r = _photo(w, "cust")
    assert r.status_code == 500 and "could not be saved" in r.json()["detail"]
    assert _user(w, "cust").get("photo") == photo


def test_a_stored_file_is_not_readable_when_its_storage_is_gone(w, emergent, monkeypatch):
    path = _path(_admin(w, "adm").json()["url"])
    monkeypatch.delenv("EMERGENT_LLM_KEY")
    monkeypatch.setattr(storage, "_storage_key", None)
    r = w.c.get(f"/api/files/{path}")
    assert r.status_code == 503 and "not configured" in r.json()["detail"]


# ================================================================ authentication, roles, ownership
def test_signed_out_uploads_are_refused(w, emergent):
    for ep in ("/api/uploads/profile-photo", "/api/admin/uploads/product-image", "/api/admin/uploads/image"):
        assert w.c.post(ep, files={"file": ("p.png", PNG, "image/png")}).status_code == 401
    assert not emergent.calls


@pytest.mark.parametrize("who", ["cust", "cust2", "support", "fin", "uva"])
def test_only_content_admins_may_upload_platform_images(w, emergent, who):
    assert _admin(w, who).status_code == 403
    assert _admin(w, who, endpoint="/api/admin/uploads/image?kind=product").status_code == 403
    assert not [c for c in emergent.calls if c[0] == "emergent_put"]


def test_any_signed_in_role_may_set_its_own_profile_photo(w, emergent):
    for who in ("uva", "support", "sup"):
        r = _photo(w, who)
        assert r.status_code == 200 and f"/profile/{S[who]['id']}/" in r.json()["url"]


def test_the_client_cannot_choose_the_path_or_write_into_another_users_folder(w, emergent):
    victim_photo = _user(w, "cust2").get("photo")
    victim = S["cust2"]["id"]
    r = w.c.post(f"/api/uploads/profile-photo?user_id={victim}&path=home-genies/profile/{victim}/x.jpg&folder=products",
                 headers=hdr(S["cust"]["id"]),
                 data={"owner_id": victim, "user_id": victim, "path": f"home-genies/profile/{victim}/x.jpg", "folder": "products"},
                 files={"file": (f"../../{victim}/x.jpg", JPG, "image/jpeg")})
    assert r.status_code == 200, r.text
    path = _path(r.json()["url"])
    assert path.startswith(f"home-genies/profile/{S['cust']['id']}/") and victim not in path and ".." not in path
    rec = _rec(w, path)
    assert rec["owner_id"] == S["cust"]["id"] and rec["original_filename"] == "x.jpg"
    assert _user(w, "cust2").get("photo") == victim_photo and _user(w, "cust")["photo"] == r.json()["url"]
    assert all(p.startswith(f"home-genies/profile/{S['cust']['id']}/") for p in emergent.emergent)


def test_an_unexpected_provider_path_is_refused(w, emergent, monkeypatch):
    monkeypatch.setattr(storage, "_put", lambda path, data, ct: {"path": "home-genies/profile/someone-else/x.jpg", "size": 1})
    before = _count(w)
    assert _photo(w, "cust").status_code == 502 and _count(w) == before


def test_profile_uploads_are_rate_limited(w, emergent, monkeypatch):
    seen = []

    async def limiter(name, key):
        seen.append((name, key))
    monkeypatch.setattr(storage, "rate_limit", limiter)
    assert _photo(w, "cust").status_code == 200
    assert seen == [("upload_sign", "user:" + S["cust"]["id"])]


# ================================================================ persistence, duplicates, serving
def test_the_photo_survives_refresh_and_a_new_sign_in(w, emergent):
    url = _photo(w, "cust").json()["url"]
    me = w.c.get("/api/auth/me", headers=hdr(S["cust"]["id"]))               # a new token = a new session
    assert me.status_code == 200 and me.json()["photo"] == url
    assert w.c.get(f"/api/files/{_path(url)}").status_code == 200


def test_quick_duplicate_uploads_are_independent_and_leave_a_valid_profile_reference(w, emergent):
    before = _count(w)
    with ThreadPoolExecutor(max_workers=3) as pool:
        rs = list(pool.map(lambda _: _photo(w, "cust"), range(3)))
    assert all(r.status_code == 200 for r in rs), [(r.status_code, r.text[:300]) for r in rs]
    urls = {r.json()["url"] for r in rs}
    assert len(urls) == 3 and _count(w) == before + 3
    photo = _user(w, "cust")["photo"]
    assert photo in urls
    rec = _rec(w, _path(photo))
    assert rec and not rec["is_deleted"] and rec["owner_id"] == S["cust"]["id"]


def test_unknown_or_deleted_files_are_not_served(w, emergent):
    assert w.c.get("/api/files/home-genies/profile/nobody/x.jpg").status_code == 404
    path = _path(_admin(w, "adm").json()["url"])
    w.run(lambda: db.files.update_one({"storage_path": path}, {"$set": {"is_deleted": True}}))
    assert w.c.get(f"/api/files/{path}").status_code == 404


def test_a_tampered_cloudinary_record_is_never_redirected_elsewhere(w, cloud):
    path = _path(_admin(w, "adm").json()["url"])
    w.run(lambda: db.files.update_one({"storage_path": path}, {"$set": {"remote_url": "https://evil.example.com/x.jpg"}}))
    assert w.c.get(f"/api/files/{path}", follow_redirects=False).status_code == 404


# ================================================================ shared components keep working
def test_platform_server_upload_with_cloudinary_is_accepted_by_merchandising(w, cloud):
    r = _admin(w, "adm", endpoint="/api/admin/uploads/image?kind=merchandising")
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert _path(url).startswith("home-genies/merchandising/")
    sent = [c[1] for c in cloud.calls if c[0] == "cloud_put"][-1]
    assert sent["folder"] == "homegenies/platform/merchandising"
    body = {"kind": "banner", "title": "Diwali", "image_desktop": url, "alt": "Diwali sarees", "link": "/app/products?category=Sarees"}
    assert w.c.post("/api/admin/merch/sections", headers=hdr(S["adm"]["id"]), json=body).status_code == 200
    assert _admin(w, "adm", endpoint="/api/admin/uploads/image?kind=../profile").status_code == 400


def test_signed_direct_uploads_are_unchanged(w, fake, monkeypatch):
    assert w.c.post("/api/admin/uploads/sign", headers=hdr(S["adm"]["id"]), json={"kind": "product"}).json() == {"configured": False}
    assert w.c.post("/api/vendor/uploads/sign", headers=hdr(S["uva"]["id"]), json={"kind": "product"}).status_code == 503
    for k, v in CLOUD.items():
        monkeypatch.setenv(k, v)
    sig = w.c.post("/api/admin/uploads/sign", headers=hdr(S["adm"]["id"]), json={"kind": "product"}).json()
    assert sig["configured"] is True and sig["params"]["folder"] == "homegenies/platform/products" and "api_secret" not in sig
    assert not fake.calls


def test_the_old_two_step_profile_flow_still_works(w, emergent):
    url = _photo(w, "cust").json()["url"]
    r = w.c.put("/api/auth/profile/photo", headers=hdr(S["cust"]["id"]), json={"photo": url})
    assert r.status_code == 200 and r.json()["photo"] == url
    assert w.c.put("/api/auth/profile/photo", headers=hdr(S["cust"]["id"]), json={"photo": ""}).json()["photo"] == ""


def test_review_m1_profile_photo_links_are_bounded_and_the_admin_list_carries_no_photos(w):
    """V6 security review M1: the photo field keeps its tested behaviour (data image / web link) but https only, known image
    types only, bounded size - and the admin users list never ships photos (a multi-MB data URL per user could exceed limits)."""
    h = hdr(S["cust"]["id"])
    small = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABAQAAAAA6fptVAAAACklEQVR4nGMAAQAABQABDQottAAAAABJRU5ErkJggg=="
    assert w.c.put("/api/auth/profile/photo", headers=h, json={"photo": small}).status_code == 200
    assert w.c.put("/api/auth/profile/photo", headers=h, json={"photo": "https://example.com/x.jpg"}).status_code == 200
    for bad in ("http://example.com/x.jpg", "data:image/svg+xml;base64,PHN2Zz4=", "javascript:alert(1)",
                "data:image/png;base64," + "A" * 700_001, "https://example.com/" + "a" * 2100):
        assert w.c.put("/api/auth/profile/photo", headers=h, json={"photo": bad}).status_code == 400
    rows = w.c.get("/api/admin/users", headers=hdr(S["adm"]["id"])).json()
    assert rows and all("photo" not in u for u in rows)
