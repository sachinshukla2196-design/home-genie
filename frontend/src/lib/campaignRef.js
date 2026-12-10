/**
 * Programme 08: campaign reporting helpers. Nothing here affects money or attribution to a HomeGenie.
 *  - visitorId(): a random id kept in this browser so banner views/clicks are counted once per browser per day. The server hashes it
 *    with the day; it identifies no person, account or device.
 *  - the campaign whose banner was last tapped (and still live at order time, checked by the server) is sent with the order for
 *    "attributed orders" reporting only.
 */
const VKEY = "hg_visitor";
const CKEY = "hg_campaign_click";
const TTL_DAYS = 7;

export function visitorId() {
  try {
    let v = localStorage.getItem(VKEY);
    if (!v || v.length < 8) {
      const a = new Uint8Array(12);
      (window.crypto || {}).getRandomValues ? window.crypto.getRandomValues(a) : a.forEach((_, i) => { a[i] = Math.floor(Math.random() * 256); });
      v = Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
      localStorage.setItem(VKEY, v);
    }
    return v;
  } catch { return "anonymous-visitor"; }
}

export function rememberCampaignClick(id) {
  try { localStorage.setItem(CKEY, JSON.stringify({ id, at: Date.now() })); } catch { /* ignore */ }
}

export function campaignRef() {
  try {
    const raw = JSON.parse(localStorage.getItem(CKEY) || "null");
    if (!raw?.id || Date.now() - raw.at > TTL_DAYS * 86400000) return null;
    return raw.id;
  } catch { return null; }
}

/** Share-text and platform URLs for a tracked link. Instagram has no web share link, so it is handled by the device share sheet. */
export function shareTargets(url, text) {
  const msg = `${text} ${url}`;
  return {
    whatsapp: `https://wa.me/?text=${encodeURIComponent(msg)}`,
    facebook: `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(url)}`,
  };
}
