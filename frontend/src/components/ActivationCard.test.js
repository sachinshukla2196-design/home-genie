import { cartActivationText, hgProgramme, qualificationText, rupees } from "./ActivationCard";
import { assessmentError } from "@/pages/admin/AdminActivations";
import { journeySteps } from "./JourneyCard";
import { promotionUrl } from "@/pages/Studio";

jest.mock("react-router-dom", () => {
  const R = jest.requireActual("react");
  return { Link: ({ to, children, ...p }) => R.createElement("a", { href: to, ...p }, children), useNavigate: () => jest.fn(), useLocation: () => ({ hash: "" }) };
});
jest.mock("@/lib/api", () => ({ API: { get: jest.fn(() => Promise.resolve({ data: {} })), post: jest.fn() } }));

// a tiny stand-in for the i18n t(): returns the key and the variables, so the test checks WHICH message and WHICH numbers
const t = (key, vars) => `${key}${vars ? ` ${JSON.stringify(vars)}` : ""}`;

describe("activation explained before the purchase (single order of Rs 2,500 before GST)", () => {
  test("paise are shown as rupees", () => {
    expect(rupees(250000)).toBe("₹2,500");
    expect(rupees(199999)).toBe("₹1,999.99");
    expect(rupees(314190)).toBe("₹3,141.90");     // never "₹3,141.9"
  });

  test("a cart below the minimum says how much more THIS order needs", () => {
    const text = cartActivationText(t, { applies: true, meets_minimum: false, subtotal_before_gst_paise: 200000, short_by_paise: 50000 });
    expect(text).toBe('act.cart.short {"amt":"₹2,000","short":"₹500"}');
  });

  test("a cart at or above the minimum says it can count once paid", () => {
    expect(cartActivationText(t, { applies: true, meets_minimum: true, subtotal_before_gst_paise: 250000, short_by_paise: 0 }))
      .toBe('act.cart.meets {"amt":"₹2,500"}');
  });

  test("nothing is shown when the rule does not apply (qualified HomeGenie, customer) or there is no answer", () => {
    expect(cartActivationText(t, { applies: false, meets_minimum: false })).toBeNull();
    expect(cartActivationText(t, null)).toBeNull();
  });
});

describe("programme state from the server's user record (owner decisions 2026-12-15)", () => {
  test("application -> approved -> qualified -> purchase-suspended", () => {
    expect(hgProgramme({ role: "distributor", status: "red" })).toMatchObject({ isHg: true, approved: false, qualified: false, canShare: false });
    expect(hgProgramme({ role: "distributor", status: "green" })).toMatchObject({ approved: true, qualified: false, canShare: false });
    const q = { role: "distributor", status: "green", hg_qualification: { order_id: "o1", status: "provisional" } };
    expect(hgProgramme(q)).toMatchObject({ qualified: true, canShare: true, suspended: false });
    expect(hgProgramme({ ...q, hg_suspensions: { purchase: { since: "x" } } })).toMatchObject({ qualified: true, suspended: true });
    expect(hgProgramme({ role: "distributor", status: "green", activation: { order_id: "old" } }).qualified).toBe(true);   // earlier rule
    expect(hgProgramme({ role: "customer", status: "customer" })).toMatchObject({ isHg: false, approved: false, canShare: false });
    expect(hgProgramme({ role: "distributor", status: "red", hg_qualification: { order_id: "o" } }).canShare).toBe(false);   // never without approval
  });

  test("the qualifying purchase line names the benefit state and the value excluding GST", () => {
    expect(qualificationText(t, null)).toBeNull();
    expect(qualificationText(t, { order_number: "HG-1", value_paise: 300000, status: "provisional", benefit: true }))
      .toBe('act.q.benefit.provisional {"n":"HG-1","amt":"₹3,000"}');
    expect(qualificationText(t, { order_number: "HG-1", value_paise: 300000, status: "returned", benefit: true }))
      .toBe('act.q.benefit.returned {"n":"HG-1","amt":"₹3,000"}');
    expect(qualificationText(t, { order_number: "HG-2", value_paise: 260000, status: "confirmed", benefit: false }))
      .toBe('act.q.noBenefit.confirmed {"n":"HG-2","amt":"₹2,600"}');
  });

  test("the admin's assessment note has the same limits as the server", () => {
    expect(assessmentError("")).toMatch(/at least 10/);
    expect(assessmentError("   short   ")).toMatch(/at least 10/);
    expect(assessmentError("Identity checked and suitable.")).toBe("");
    expect(assessmentError("x".repeat(1001))).toMatch(/at most 1000/);
  });
});

describe("journey steps count sales, never sign-ups (no recruitment step)", () => {
  const base = { user: { status: "red" }, stats: {}, wallet: {}, badge: {} };
  test("referring people who register does not complete any step", () => {
    const steps = journeySteps({ ...base, stats: { referral_count: 25 } });
    expect(steps.every((s) => !s.done)).toBe(true);
  });
  test("step 4 is a sale through a product link and points to Share products", () => {
    const steps = journeySteps({ ...base, stats: { sales_count: 1 } });
    const s4 = steps.find((s) => s.id === 4);
    expect(s4.done).toBe(true);
    expect(s4.to).toBe("/app/studio");
    expect(steps.find((s) => s.id === 2).done).toBe(false);       // own shopping is step 2, sales do not tick it
  });
  test("step 1 is done only for an active (green) HomeGenie", () => {
    expect(journeySteps({ ...base, user: { status: "green" } })[0].done).toBe(true);
    expect(journeySteps(base)[0].done).toBe(false);
  });
});

describe("promotion links carry the HomeGenie's code on the promotion's own shop page", () => {
  test("adds ref to a path with or without a query", () => {
    expect(promotionUrl("https://shop.example", "/app/products?category=Sarees", "HG800001"))
      .toBe("https://shop.example/app/products?category=Sarees&ref=HG800001");
    expect(promotionUrl("https://shop.example", "/app/products", "HG800001")).toBe("https://shop.example/app/products?ref=HG800001");
  });
  test("an unsafe or missing path falls back to the shop", () => {
    expect(promotionUrl("https://shop.example", "//evil.example/x", "HG1")).toBe("https://shop.example/app/products?ref=HG1");
    expect(promotionUrl("https://shop.example", "https://evil.example", "HG1")).toBe("https://shop.example/app/products?ref=HG1");
    expect(promotionUrl("https://shop.example", "", "HG1")).toBe("https://shop.example/app/products?ref=HG1");
  });
});
