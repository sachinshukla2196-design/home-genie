/**
 * HomeGenie sales attribution (founder decision FOUNDER-2026-12-10-ATTRIBUTION: the purchase winner).
 *
 * Two kinds of share link can start a referral in this browser:
 *   - a tracked product link  /s/<10-character code>  (opened by pages/ShareLanding.js), and
 *   - a legacy link           /app/products/<id>?ref=HG000123  (or /?ref=HG000123 for the shop).
 * When one is opened the server checks it (an active HomeGenie who is not the visitor) and returns a SIGNED referral token that
 * records, by the server's clock, when it was opened. Each opened link counts for 15 days from its own opening; a later link
 * never resets an earlier one. This browser keeps the MOST RECENT valid token and offers it to the server at sign-in and with
 * each order; the server records every opening on the account.
 *
 * The server decides who earns: the HomeGenie whose valid link led to the customer's FIRST paid eligible purchase becomes that
 * customer's referral winner, and stays the winner for later purchases. Links opened after that never replace the winner.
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

/** Keep a referral token the server just issued (the most recent valid link replaces the one held here; the server keeps
 *  every opening and decides the winner). */
export function holdReferral(referral) {
  try {
    if (!referral?.token || !(referral.expires_ms > Date.now())) return false;
    localStorage.setItem(KEY, JSON.stringify({ kind: "token", token: referral.token, exp: referral.expires_ms }));
    return true;
  } catch { return false; /* storage unavailable: the referral is simply not remembered */ }
}

/** Offer the held token to the account (signed-in users only). The server records the opening with its own 15-day window;
 *  whatever it answers, this browser then forgets the token (a network error keeps it for the next try). */
export async function claimHeldReferral() {
  const held = read();
  if (!held || !localStorage.getItem("anj_token")) return null;
  try {
    const { data } = await API.post("/attribution/claim", { attribution_token: held.token });
    clearSellerRef();
    return data;
  } catch { return null; }
}

/** A legacy ?ref=HG... link: ask the server for a referral token. */
export function captureSellerRef(search, pathname) {
  try {
    const path = pathname ?? window.location.pathname;
    if (path.startsWith("/register")) return;
    const ref = (new URLSearchParams(search ?? window.location.search).get("ref") || "").trim().toUpperCase();
    if (!ID_RE.test(ref) || pending.has(ref)) return;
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
