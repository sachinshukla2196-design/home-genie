import { API, apiError } from "@/lib/api";

// V6-01: one place for server-side image uploads (profile photo, admin product image, admin platform images).
export const IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const MAX_IMAGE_BYTES = 5 * 1024 * 1024;          // the server's limit
// The API runs on a serverless host that refuses request bodies over ~4.5 MB before our code sees them (and without CORS
// headers, so the browser only reports a network error). Larger images are re-encoded in the browser before upload.
export const SERVER_SAFE_BYTES = 4 * 1024 * 1024;

/** A plain-language reason why this file cannot be uploaded, or "" when it may be. */
export function checkImageFile(file, { maxBytes = MAX_IMAGE_BYTES } = {}) {
  if (!file) return "Please choose an image.";
  if (!IMAGE_TYPES.includes(file.type)) return "Only JPG, PNG or WebP images are allowed.";
  if (!file.size) return "This file is empty.";
  if (file.size > maxBytes) return `Image too large. Maximum size is ${Math.round(maxBytes / (1024 * 1024))} MB.`;
  return "";
}

/** A meaningful message for a failed upload: the server's own explanation when it gave one. */
export function uploadErrorMessage(err) {
  const status = err?.response?.status;
  if (!err?.response) {
    return "The upload could not reach the server. Check your connection and try again (very large images may need to be made smaller).";
  }
  if (status === 401) return "Your session has expired. Please sign in again.";
  if (status === 413) return "Image too large. Please choose a smaller image.";
  if (status === 429) return "Too many uploads. Please wait a little and try again.";
  // the server's own reason when it gave one (axios' generic "Request failed with status code ..." is not shown to people)
  return err?.response?.data?.detail != null ? apiError(err) : "Upload failed. Please try again.";
}

function encode(canvas, type, quality) {
  return new Promise((resolve) => canvas.toBlob((b) => resolve(b), type, quality));
}

/** Returns the file unchanged when it is small enough for the server; otherwise a re-encoded, downscaled copy (WebP, else JPEG).
 *  Falls back to the original when the browser cannot re-encode it (the server then gives its own answer). */
export async function fitForServer(file, { limit = SERVER_SAFE_BYTES, maxSide = 2560 } = {}) {
  if (!file || file.size <= limit || typeof document === "undefined") return file;
  try {
    const url = URL.createObjectURL(file);
    const img = await new Promise((resolve, reject) => { const i = new Image(); i.onload = () => resolve(i); i.onerror = reject; i.src = url; });
    URL.revokeObjectURL(url);
    const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    for (const [type, q] of [["image/webp", 0.88], ["image/jpeg", 0.85], ["image/jpeg", 0.7]]) {
      const b = await encode(c, type, q);
      if (b && b.type === type && b.size <= limit) {
        const base = (file.name || "image").replace(/\.[^.]+$/, "");
        return new File([b], `${base}.${type === "image/webp" ? "webp" : "jpg"}`, { type });
      }
    }
  } catch { /* keep the original */ }
  return file;
}

/** Uploads one image to a server endpoint and resolves with the server's JSON only when it confirms a stored URL. */
export async function postImage(path, file, { filename, onProgress } = {}) {
  const fd = new FormData();
  if (filename) fd.append("file", file, filename); else fd.append("file", file);
  const { data } = await API.post(path, fd, {
    onUploadProgress: (e) => onProgress && e.total && onProgress(Math.round((e.loaded / e.total) * 100)),
  });
  if (!data || typeof data.url !== "string" || !/^(https?:\/\/|\/)/.test(data.url)) {
    const err = new Error("The server did not confirm the upload. Please try again.");
    err.response = { status: 502, data: { detail: err.message } };
    throw err;
  }
  return data;
}
