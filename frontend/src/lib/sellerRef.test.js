import { API } from "@/lib/api";
import { attributionPayload, captureSellerRef, claimHeldReferral, clearSellerRef, hasHeldReferral, holdReferral } from "./sellerRef";
import { campaignRef, rememberCampaignClick, shareTargets, visitorId } from "./campaignRef";

jest.mock("@/lib/api", () => ({ API: { post: jest.fn() } }));

const DAY = 86400000;
const ref = (token, days = 15) => ({ token, expires_ms: Date.now() + days * DAY });
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => { localStorage.clear(); API.post.mockReset(); });

describe("sellerRef (purchase winner: the browser offers the most recent valid link; the server decides)", () => {
  test("the most recent valid referral token is the one offered", () => {
    expect(holdReferral(ref("first.sig"))).toBe(true);
    expect(holdReferral(ref("second.sig"))).toBe(true);
    expect(attributionPayload()).toEqual({ attribution_token: "second.sig" });
    expect(holdReferral(ref("expired.sig", -1))).toBe(false);   // an expired token never replaces a valid one
    expect(attributionPayload()).toEqual({ attribution_token: "second.sig" });
  });

  test("an expired or missing token is not kept, and an ended window frees the slot", () => {
    expect(holdReferral(null)).toBe(false);
    expect(holdReferral({ token: "x.sig", expires_ms: Date.now() - 1 })).toBe(false);
    expect(attributionPayload()).toEqual({});
    holdReferral(ref("old.sig"));
    const raw = JSON.parse(localStorage.getItem("hg_seller_ref"));
    localStorage.setItem("hg_seller_ref", JSON.stringify({ ...raw, exp: Date.now() - 1 }));
    expect(attributionPayload()).toEqual({});
    expect(holdReferral(ref("new.sig"))).toBe(true);
  });

  test("a bare code from an older app version is never sent", () => {
    localStorage.setItem("hg_seller_ref", JSON.stringify({ kind: "ref", ref: "HG000123", at: Date.now() }));
    expect(attributionPayload()).toEqual({});
    localStorage.setItem("hg_seller_ref", JSON.stringify({ kind: "link", code: "Ab3dE5gH9k", at: Date.now() }));
    expect(attributionPayload()).toEqual({});
    expect(localStorage.getItem("hg_seller_ref")).toBeNull();
  });

  test("a legacy ?ref= link asks the server for a token; a /register sponsor code never does", async () => {
    API.post.mockResolvedValue({ data: { valid: true, referral: ref("legacy.sig") } });
    captureSellerRef("?ref=hg000123", "/register");
    captureSellerRef("?ref=XX1", "/");
    expect(API.post).not.toHaveBeenCalled();
    captureSellerRef("?ref=hg000123", "/app/products/x");
    await flush();
    expect(API.post).toHaveBeenCalledWith("/marketing/ref-visit", { ref: "HG000123" });
    expect(attributionPayload()).toEqual({ attribution_token: "legacy.sig" });
    API.post.mockResolvedValue({ data: { valid: true, referral: ref("later.sig") } });
    captureSellerRef("?ref=HG000777", "/");                // a later valid link replaces the held token
    captureSellerRef("?ref=HG000777", "/");                // the same code while its request is pending: no second request
    await flush();
    expect(API.post).toHaveBeenCalledTimes(2);
    expect(attributionPayload()).toEqual({ attribution_token: "later.sig" });
  });

  test("an inactive HomeGenie's link (no token) stores nothing", async () => {
    API.post.mockResolvedValue({ data: { valid: true, referral: null } });
    captureSellerRef("?ref=HG000123", "/");
    await flush();
    expect(hasHeldReferral()).toBe(false);
  });

  test("the token is offered to the account only when signed in, then forgotten; a network error keeps it", async () => {
    holdReferral(ref("t.sig"));
    expect(await claimHeldReferral()).toBeNull();          // not signed in
    expect(API.post).not.toHaveBeenCalled();
    localStorage.setItem("anj_token", "jwt");
    API.post.mockRejectedValueOnce(new Error("offline"));
    expect(await claimHeldReferral()).toBeNull();
    expect(hasHeldReferral()).toBe(true);
    API.post.mockResolvedValueOnce({ data: { status: "recorded" } });
    expect(await claimHeldReferral()).toEqual({ status: "recorded" });
    expect(API.post).toHaveBeenLastCalledWith("/attribution/claim", { attribution_token: "t.sig" });
    expect(hasHeldReferral()).toBe(false);
  });

  test("logout clears the token", () => {
    holdReferral(ref("t.sig"));
    clearSellerRef();
    expect(attributionPayload()).toEqual({});
  });
});

describe("campaignRef (reporting only)", () => {
  test("visitor id is random and stable in this browser", () => {
    const v = visitorId();
    expect(v).toMatch(/^[0-9a-f]{24}$/);
    expect(visitorId()).toBe(v);
  });

  test("the last tapped campaign is remembered for 7 days", () => {
    rememberCampaignClick("c-1");
    expect(campaignRef()).toBe("c-1");
    localStorage.setItem("hg_campaign_click", JSON.stringify({ id: "c-1", at: Date.now() - 8 * 86400000 }));
    expect(campaignRef()).toBeNull();
  });

  test("share targets encode the text and link; Instagram has no web share link", () => {
    const t = shareTargets("https://shop.example/s/Ab3dE5gH9k", "Have a look at Saree & more on HOME GENIES:");
    expect(t.whatsapp).toBe("https://wa.me/?text=" + encodeURIComponent("Have a look at Saree & more on HOME GENIES: https://shop.example/s/Ab3dE5gH9k"));
    expect(t.facebook).toBe("https://www.facebook.com/sharer/sharer.php?u=" + encodeURIComponent("https://shop.example/s/Ab3dE5gH9k"));
    expect(t.instagram).toBeUndefined();
  });
});
