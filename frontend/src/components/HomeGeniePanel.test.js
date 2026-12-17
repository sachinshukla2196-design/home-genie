import { SECTIONS } from "./HomeGeniePanel";
import { blockReason } from "./RewardsCatalogue";
import { discountText } from "@/pages/admin/AdminVendorPromotions";
import { learnTopics } from "@/pages/Learn";
import { translations } from "@/i18n/translations";

jest.mock("react-router-dom", () => {
  const R = jest.requireActual("react");
  return { Link: ({ to, children, ...p }) => R.createElement("a", { href: to, ...p }, children), useNavigate: () => jest.fn(),
    useLocation: () => ({ hash: "" }), useSearchParams: () => [new URLSearchParams(), jest.fn()] };
});
jest.mock("@/lib/api", () => ({ API: { get: jest.fn(() => Promise.resolve({ data: {} })), post: jest.fn() }, apiError: () => "" }));

describe("HomeGenie panel sections A-H", () => {
  test("eight sections in the work-order order, each with a label in English and Hindi", () => {
    expect(SECTIONS.map(([id]) => id)).toEqual(["hg-status", "hg-benefit", "hg-share", "hg-promos", "hg-points", "hg-milestones", "hg-rewards", "hg-learn"]);
    for (const [, key] of SECTIONS) {
      expect(translations.en[key]).toBeTruthy();
      expect(translations.hi[key]).toBeTruthy();
    }
  });
});

describe("reward redemption is decided by the server's catalogue answer (never by the browser alone)", () => {
  const item = { status: "available", in_stock: true, points_required: 100 };
  const open = { can_redeem: true, redemption_enabled: true, points_available: 150 };

  test("switched off for everyone -> off; on but not for this account -> inactive", () => {
    expect(blockReason(item, { ...open, can_redeem: false, redemption_enabled: false })).toBe("off");
    expect(blockReason(item, { ...open, can_redeem: false })).toBe("inactive");
    expect(blockReason(item, null)).toBe("off");
  });

  test("a suspended HomeGenie sees 'paused' before anything else (no request button)", () => {
    expect(blockReason(item, { ...open, can_redeem: false, paused: { compliance: true, purchase: false } })).toBe("paused");
  });

  test("planned, unavailable and out-of-stock items can never be requested", () => {
    expect(blockReason({ ...item, status: "planned" }, open)).toBe("planned");
    expect(blockReason({ ...item, status: "draft" }, open)).toBe("unavailable");
    expect(blockReason({ ...item, in_stock: false }, open)).toBe("stock");
  });

  test("not enough available points -> points; exactly enough -> allowed", () => {
    expect(blockReason(item, { ...open, points_available: 99 })).toBe("points");
    expect(blockReason(item, { ...open, points_available: 100 })).toBeNull();
  });
});

describe("vendor promotion discounts are described exactly, from integer paise", () => {
  test("percent, percent with a cap, and flat", () => {
    expect(discountText({ kind: "percent", percent: 10 })).toBe("10% off");
    expect(discountText({ kind: "percent", percent: 15, max_discount_paise: 25000 })).toBe("15% off (up to ₹250)");
    expect(discountText({ kind: "flat", flat_paise: 10050 })).toBe("₹100.5 off");
    expect(discountText(null)).toBe("");
  });
});

describe("Learn: 13 tutorials in English and Hindi, no team topics, no video links", () => {
  const IDS = ["welcome", "user-vs-hg", "activation", "benefit", "start", "links", "sharing", "referral", "tracking", "points", "badges", "rewards", "tips"];

  test.each(["en", "hi"])("%s has the same 13 topics, each with a title and text", (lang) => {
    const topics = learnTopics(lang, { direct: 30, referral: 10 });
    expect(topics.map((x) => x.id)).toEqual(IDS);
    for (const x of topics) {
      expect(x.t).toBeTruthy();
      expect(Array.isArray(x.p) && x.p.length).toBeTruthy();
    }
  });

  test("the rates shown come from the settings passed in, and nothing promises team or downline earnings or videos", () => {
    const text = JSON.stringify(learnTopics("en", { direct: 30, referral: 10 }));
    expect(text).toMatch(/30%/);
    expect(text).toMatch(/10%/);
    expect(text).not.toMatch(/youtube|vimeo|\.mp4|watch the video/i);
    expect(text).not.toMatch(/downline|team commission (is|will be) paid|earn from your team/i);
  });
});

test("every English key has a Hindi translation and none is empty", () => {
  const en = Object.keys(translations.en).sort();
  const hi = Object.keys(translations.hi).sort();
  expect(hi).toEqual(en);
  for (const k of en) {
    expect(String(translations.en[k]).trim()).not.toBe("");
    expect(String(translations.hi[k]).trim()).not.toBe("");
  }
});
