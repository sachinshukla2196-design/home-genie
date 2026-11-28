"""Image uploads for profile photos and platform (product / merchandising) images.

V6-01: the storage provider is chosen per deployment - Emergent object storage when EMERGENT_LLM_KEY is set, otherwise a
server-side Cloudinary upload when Cloudinary is configured (IMAGE_STORAGE_PROVIDER may force one). With neither, uploads answer
503 "Image storage is not configured" instead of the old misleading 502 "please try again". Every upload is content-sniffed,
at most 5 MB, stored under a server-chosen path inside the uploader's own folder, and recorded in `files`; success is reported only
when the provider write AND the `files` record (and, for a profile photo, the user's photo reference) were saved."""
import os
import uuid
import logging
import asyncio
import time
import requests
from pymongo import ReturnDocument
from fastapi import APIRouter, HTTPException, Request, Depends, UploadFile, File
from fastapi.responses import Response, RedirectResponse
from core import db, now_iso, new_id, get_current_user, require_vendor_admin, rate_limit, log_audit, clean_user

logger = logging.getLogger("homegenies")
router = APIRouter(prefix="/api", tags=["files"])

STORAGE_BASE = (os.environ.get("INTEGRATION_PROXY_URL") or "").strip() or "https://integrations.emergentagent.com"
STORAGE_URL = STORAGE_BASE.rstrip("/") + "/objstore/api/v1/storage"
EMERGENT_KEY = os.environ.get("EMERGENT_LLM_KEY")
APP_NAME = "home-genies"
MAX_BYTES = 5 * 1024 * 1024
ALLOWED = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
# V6-01: the browser's declared type is only a first filter (the real type is sniffed from the bytes). Common aliases and "no type"
# are accepted so a real JPG/PNG/WebP is not refused because a browser labels it oddly; anything else (text/plain, ...) is refused.
_DECLARED_OK = set(ALLOWED) | {"image/jpg", "image/pjpeg", "image/x-png", "", "application/octet-stream"}
# V6-01: provider calls must end well inside the serverless limit (vercel.json maxDuration = 60 s): (connect, read) seconds.
_TIMEOUT = (10, 40)
_storage_key = None


class StorageNotConfigured(Exception):
    """No image storage provider is configured on this deployment."""


def _emergent_key() -> str:
    return (os.environ.get("EMERGENT_LLM_KEY") or "").strip()


def _cloudinary_cfg():
    """The same Cloudinary configuration the signed direct uploads use (governance_routes._cloud); None when incomplete."""
    from governance_routes import _cloud            # imported lazily: governance_routes imports half the app
    cfg = _cloud()
    return cfg if (cfg["cloud_name"] and cfg["api_key"] and cfg["api_secret"]) else None


def storage_provider():
    """V6-01: which provider stores NEW uploads. IMAGE_STORAGE_PROVIDER (emergent | cloudinary) forces one; otherwise Emergent when
    its key is set, else Cloudinary when it is configured, else None (uploads answer 503 "not configured", never "try again")."""
    forced = (os.environ.get("IMAGE_STORAGE_PROVIDER") or "").strip().lower()
    if forced == "emergent":
        return "emergent" if _emergent_key() else None
    if forced == "cloudinary":
        return "cloudinary" if _cloudinary_cfg() else None
    if _emergent_key():
        return "emergent"
    if _cloudinary_cfg():
        return "cloudinary"
    return None


def init_storage(force: bool = False):
    global _storage_key
    if _storage_key and not force:
        return _storage_key
    key = _emergent_key()
    if not key:
        raise StorageNotConfigured("EMERGENT_LLM_KEY is not configured")
    resp = requests.post(f"{STORAGE_URL}/init", json={"emergent_key": key}, timeout=_TIMEOUT)
    resp.raise_for_status()
    _storage_key = resp.json()["storage_key"]
    return _storage_key


def _emergent_put(path: str, data: bytes, content_type: str) -> dict:
    for attempt in range(2):
        key = init_storage(force=attempt == 1)
        resp = requests.put(f"{STORAGE_URL}/objects/{path}",
                            headers={"X-Storage-Key": key, "Content-Type": content_type}, data=data, timeout=_TIMEOUT)
        if resp.status_code == 404 and attempt == 0:
            continue
        resp.raise_for_status()
        result = resp.json()
        if not result.get("path"):
            raise RuntimeError("storage answered without a path")
        return {"path": result["path"], "size": result.get("size", len(data)), "provider": "emergent"}


def _cloudinary_location(path: str) -> tuple:
    """Server-fixed Cloudinary folder and public id for a server-built storage path `home-genies/<folder>/<owner>/<uuid>.<ext>`.
    Platform images go to the platform folder the signed uploads and validators already recognise; profile photos to the owner's."""
    _, folder, owner, name = path.split("/")
    public_id = name.rsplit(".", 1)[0]
    if folder == "profile":
        return f"homegenies/users/{owner}/profile", public_id
    return f"homegenies/platform/{folder}", public_id


def _cloudinary_put(path: str, data: bytes, content_type: str) -> dict:
    """V6-01: server-side upload to Cloudinary (signed with the API secret, which never leaves the server). The folder and public id
    are fixed by the server from the server-built path; no overwrite; image formats only."""
    from governance_routes import cloudinary_signature
    cfg = _cloudinary_cfg()
    if not cfg:
        raise StorageNotConfigured("Cloudinary is not configured")
    folder, public_id = _cloudinary_location(path)
    params = {"folder": folder, "public_id": public_id, "timestamp": int(time.time()), "overwrite": "false",
              "allowed_formats": "jpg,png,webp"}
    if cfg["upload_preset"]:
        params["upload_preset"] = cfg["upload_preset"]
    resp = requests.post(f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/image/upload",
                         data={**params, "api_key": cfg["api_key"], "signature": cloudinary_signature(params, cfg["api_secret"])},
                         files={"file": (path.rsplit("/", 1)[1], data, content_type)}, timeout=_TIMEOUT)
    resp.raise_for_status()
    result = resp.json()
    url = result.get("secure_url") or ""
    if not url.startswith(f"https://res.cloudinary.com/{cfg['cloud_name']}/image/upload/"):
        raise RuntimeError("Cloudinary answered without a usable image URL")
    return {"path": path, "size": result.get("bytes", len(data)), "provider": "cloudinary", "remote_url": url,
            "remote_id": result.get("public_id")}


def _put(path: str, data: bytes, content_type: str) -> dict:
    """Store one object with the configured provider. Returns {"path", "size", "provider", ["remote_url"]}.
    Raises StorageNotConfigured when there is no provider, requests errors when the provider fails."""
    provider = storage_provider()
    if provider == "emergent":
        return _emergent_put(path, data, content_type)
    if provider == "cloudinary":
        return _cloudinary_put(path, data, content_type)
    raise StorageNotConfigured("no image storage provider is configured")


def _get(path: str) -> tuple[bytes, str]:
    """Read an object written to Emergent storage (Cloudinary records are served by redirect, see serve_file)."""
    for attempt in range(2):
        key = init_storage(force=attempt == 1)
        resp = requests.get(f"{STORAGE_URL}/objects/{path}", headers={"X-Storage-Key": key}, timeout=_TIMEOUT)
        if resp.status_code == 404 and attempt == 0:
            continue
        resp.raise_for_status()
        return resp.content, resp.headers.get("Content-Type", "application/octet-stream")


def _public_url(request: Request, path: str) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    scheme = "http" if host.startswith(("localhost", "127.0.0.1")) else "https"
    return f"{scheme}://{host}/api/files/{path}"


def sniff_image_type(data: bytes) -> str:
    """CAT-08: the real type from the file's first bytes. The browser's Content-Type header is not trusted."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


NOT_CONFIGURED = "Image storage is not configured on this server yet. Please contact support."


def _storage_error(e: Exception) -> HTTPException:
    """Map a provider failure to an honest answer (logged without the file or any secret)."""
    if isinstance(e, StorageNotConfigured):
        logger.error("Image upload refused: %s", e)
        return HTTPException(status_code=503, detail=NOT_CONFIGURED)
    if isinstance(e, requests.Timeout):
        logger.error("Image storage timed out")
        return HTTPException(status_code=504, detail="Image storage did not respond in time. Please try again in a moment.")
    status = e.response.status_code if isinstance(e, requests.HTTPError) and e.response is not None else 0
    logger.error("Image storage write failed (%s, status=%s)", type(e).__name__, status)
    if status == 439:
        return HTTPException(status_code=507, detail="Storage quota exceeded. Please contact support.")
    if status in (401, 403):        # the provider refused our credentials: configuration, retrying will not help
        return HTTPException(status_code=503, detail="Image storage is not set up correctly on this server. Please contact support.")
    if status in (400, 413, 415, 422):
        return HTTPException(status_code=400, detail="The image storage refused this file. Please choose a different JPG, PNG or WebP image.")
    return HTTPException(status_code=502, detail="The image could not be stored right now. Please try again in a moment.")


async def _upload_image(request: Request, file: UploadFile, folder: str, owner_id: str) -> str:
    """Validate, store and record one image. The path is chosen here - `home-genies/<folder>/<owner_id>/<random>.<ext>` - from the
    authenticated owner; nothing the client sends (file name, form fields, query) can choose or reach another folder."""
    declared = (file.content_type or "").split(";")[0].strip().lower()
    if declared not in _DECLARED_OK:
        raise HTTPException(status_code=400, detail="Only JPG, PNG or WebP images are allowed.")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="Image too large. Maximum size is 5 MB.")
    if not data:
        raise HTTPException(status_code=400, detail="Empty file.")
    real = sniff_image_type(data)
    if not real:
        raise HTTPException(status_code=400, detail="This file is not a real JPG, PNG or WebP image.")
    ctype = real                        # store and serve it as what it really is
    path = f"{APP_NAME}/{folder}/{owner_id}/{uuid.uuid4()}.{ALLOWED[ctype]}"
    try:
        result = await asyncio.to_thread(_put, path, data, ctype)
    except Exception as e:
        raise _storage_error(e)
    stored = (result or {}).get("path") or ""
    if not stored.startswith(f"{APP_NAME}/{folder}/{owner_id}/") or ".." in stored:
        logger.error("Image storage answered an unexpected path")
        raise HTTPException(status_code=502, detail="The image could not be stored right now. Please try again in a moment.")
    record = {
        # the client's file name is kept as a label only (never used in the path), without directories, at most 120 characters
        "id": new_id(), "storage_path": stored, "original_filename": os.path.basename((file.filename or "").replace("\\", "/"))[:120],
        "content_type": ctype, "size": result.get("size", len(data)), "folder": folder,
        "owner_id": owner_id, "provider": result.get("provider", "emergent"), "is_deleted": False, "created_at": now_iso(),
    }
    if result.get("remote_url"):
        record["remote_url"], record["remote_id"] = result["remote_url"], result.get("remote_id")
    try:
        await db.files.insert_one(record)
    except Exception:
        logger.exception("Image stored but its file record could not be saved")
        raise HTTPException(status_code=500, detail="The image could not be saved. Please try again.")
    return _public_url(request, stored)


@router.post("/uploads/profile-photo")
async def upload_profile_photo(request: Request, file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    """Any signed-in user: stores the photo under the user's OWN folder and (V6-01) saves it as the user's profile photo in the same
    request, so the photo survives refresh / re-login even if the browser never sends a second request. Answers the updated user."""
    await rate_limit("upload_sign", "user:" + user["id"])
    url = await _upload_image(request, file, "profile", user["id"])
    try:
        # atomic: the answer is the account exactly as THIS write left it (a later quick upload simply wins afterwards)
        updated = await db.users.find_one_and_update({"id": user["id"]}, {"$set": {"photo": url, "updated_at": now_iso()}},
                                                     return_document=ReturnDocument.AFTER)
    except Exception:
        logger.exception("Profile photo stored but the profile could not be updated")
        raise HTTPException(status_code=500, detail="The photo was uploaded but could not be saved to your profile. Please try again.")
    if not updated or updated.get("photo") != url:
        raise HTTPException(status_code=500, detail="The photo was uploaded but could not be saved to your profile. Please try again.")
    await log_audit(user, "profile_photo_updated", "user", user["id"], new_value={"url": url}, request=request)
    return {"url": url, "persisted": True, "user": clean_user(updated)}


@router.post("/admin/uploads/product-image")
async def upload_product_image(request: Request, file: UploadFile = File(...), admin: dict = Depends(require_vendor_admin)):
    # Programme 01 (B-009): only the roles that may edit platform products / merchandising (super admin, admin) may upload
    await rate_limit("upload_sign", "admin:" + admin["id"])
    url = await _upload_image(request, file, "products", admin["id"])
    await log_audit(admin, "admin_image_uploaded", "platform_media", "products", new_value={"url": url}, request=request)
    return {"url": url}


@router.post("/admin/uploads/image")
async def upload_platform_image(request: Request, kind: str = "product", file: UploadFile = File(...),
                                admin: dict = Depends(require_vendor_admin)):
    """Programme 01 (B-009): server-side upload of a platform image (used when direct upload is not configured). Real image type
    is sniffed from the bytes (the browser's type and file name are not trusted), 5 MB maximum, stored under a server-chosen
    path (no client path, so no traversal or overwrite), recorded in `files`, audited."""
    folders = {"product": "products", "merchandising": "merchandising"}
    if kind not in folders:
        raise HTTPException(status_code=400, detail="kind must be product or merchandising.")
    await rate_limit("upload_sign", "admin:" + admin["id"])
    url = await _upload_image(request, file, folders[kind], admin["id"])
    await log_audit(admin, "admin_image_uploaded", "platform_media", folders[kind], new_value={"url": url}, request=request)
    return {"url": url}


@router.get("/files/{path:path}")
async def serve_file(path: str):
    record = await db.files.find_one({"storage_path": path, "is_deleted": False}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=404, detail="File not found")
    if record.get("provider") == "cloudinary":
        # V6-01: Cloudinary serves its own CDN copy; the stored URL was checked to be OUR cloud's image URL at upload time
        url = record.get("remote_url") or ""
        if not url.startswith("https://res.cloudinary.com/"):
            raise HTTPException(status_code=404, detail="File not found")
        return RedirectResponse(url, status_code=302, headers={"Cache-Control": "public, max-age=86400"})
    try:
        data, ctype = await asyncio.to_thread(_get, path)
    except StorageNotConfigured:
        logger.error("File read refused: Emergent storage is not configured")
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    except Exception:
        logger.exception("Storage read error")
        raise HTTPException(status_code=502, detail="Could not load file.")
    return Response(content=data, media_type=record.get("content_type") or ctype,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})
