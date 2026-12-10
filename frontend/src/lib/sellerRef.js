/**
 * HomeGenie sales attribution (OD-P08-01: the FIRST valid HomeGenie link wins, for 15 days from when it was opened).
 *
 * Two kinds of share link can start a referral in this browser:
 *   - a tracked product link  /s/<10-character code>  (opened by pages/ShareLanding.js), and
 *   - a legacy link           /app/products/<id>?ref=HG000123  (or /?ref=HG000123 for the shop).
 * When one is opened the server checks it (an active HomeGenie who is not the visitor) and returns a SIGNED referral token that
 * records, by the server's clock, when it was opened. This browser keeps only the FIRST token until its 15 days are over: a later
 * link, from anyone, never replaces it here (the server enforces the same rule on the account). The token is offered to the
 * server at sign-in and with each order; once saved to the account it also works on other devices, and the window never moves.
 *
 * Rules that keep attribution honest:
 *  - a bare code is never sent (the server ignores codes without a signed time);
 *  - /register?ref=... is a SPONSOR code for a new member, never a seller code (no earning from recruitment);
 *  - the token is cleared on logout (shared devices) and once the server has answered a claim for it.
 */
import { API } from "@/lib/api";

const KEY = "hg_seller_ref";
const ID_RE = /^HG\d{4,10}$/;
const pending = new Set();

function read() {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "null");
    if (!raw || raw.kind !== "token" || typeof raw.token !== "string" || !(raw.exp > Date.now())) {
      if (raw) localStorage.removeItem(KEY);      // an older code without a signed time, or the 15 days are over
      return null;
    }
    return raw;
  } catch { return null; }
}

/** Keep a referral token the server just issued, unless this browser already holds one that is still valid (first wins). */
export function holdReferral(referral) {
  try {
    if (!referral?.token || !(referral.expires_ms > Date.now())) return false;
    if (read()) return false;
    localStorage.setItem(KEY, JSON.stringify({ kind: "token", token: referral.token, exp: referral.expires_ms }));
    return true;
  } catch { return false; /* storage unavailable: the referral is simply not remembered */ }
}

/** Offer the held token to the account (signed-in users only). The server keeps the first valid referral and never moves its
 *  window; whatever it answers, this browser then forgets the token (a network error keeps it for the next try). */
export async function claimHeldReferral() {
  const held = read();
  if (!held || !localStorage.getItem("anj_token")) return null;
  try {
    const { data } = await API.post("/attribution/claim", { attribution_token: held.token });
    clearSellerRef();
    return data;
  } catch { return null; }
}

/** A legacy ?ref=HG... link: ask the server for a referral token (only if this browser holds none). */
export function captureSellerRef(search, pathname) {
  try {
    const path = pathname ?? window.location.pathname;
    if (path.startsWith("/register")) return;
    const ref = (new URLSearchParams(search ?? window.location.search).get("ref") || "").trim().toUpperCase();
    if (!ID_RE.test(ref) || read() || pending.has(ref)) return;
    pending.add(ref);
    API.post("/marketing/ref-visit", { ref })
      .then(({ data }) => { if (holdReferral(data?.referral)) claimHeldReferral(); })
      .catch(() => { /* the referral is simply not remembered */ })
      .finally(() => pending.delete(ref));
  } catch { /* ignore */ }
}

/** What POST /api/orders receives: {attribution_token} or {}. */
export function attributionPayload() {
  const held = read();
  return held ? { attribution_token: held.token } : {};
}

export function hasHeldReferral() {
  return !!read();
}

export function clearSellerRef() {
  try { localStorage.removeItem(KEY); } catch { /* ignore */ }
}

export function trackedLinkUrl(path) {
  return `${window.location.origin}${path}`;
}
