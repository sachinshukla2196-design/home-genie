import React, { act } from "react";
import { createRoot } from "react-dom/client";

// Task E4: the reconciliation page is finance-only, read-only, and renders any check / reason generically.
let mockUser = null;
const mockGet = jest.fn();
const mockPost = jest.fn();
// Jest 27 (CRA) cannot resolve react-router v7's package exports, so only the Link the page uses is stood in for.
jest.mock("react-router-dom", () => {
  const R = require("react");
  return { Link: ({ to, children, ...p }) => R.createElement("a", { href: to, ...p }, children) };
});
jest.mock("@/context/AuthContext", () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock("@/lib/api", () => ({
  API: { get: (...a) => mockGet(...a), post: (...a) => mockPost(...a), put: (...a) => mockPost(...a), patch: (...a) => mockPost(...a), delete: (...a) => mockPost(...a) },
  apiError: (e, fb) => e?.response?.data?.detail || e?.message || fb,
}));
const AdminReconciliation = require("@/pages/admin/AdminReconciliation").default;

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const REPORT = {
  generated_at: "2026-11-28T10:00:00+00:00", read_only: true, status: "attention",
  domains: {
    cod: { status: "attention", checks: { cod_collected_more_than_order_total: 1, cod_totally_new_check: 2 },
      attention_checks: ["cod_collected_more_than_order_total", "cod_totally_new_check"],
      issues: [{ severity: "critical", reason: "cod_collected_more_than_order_total", order_id: "ord-1", order_number: "HG-2001",
        collection_ref: "AWB-111", vendor_ids: ["v-9"], amount_paise: 150050, currency: "INR",
        detected_state: { status: "delivered", payment_status: "paid", discrepancy: null }, detected_at: "2026-11-28T10:00:00+00:00",
        remediation: "finance_review_wrong_order_or_amount" },
      { severity: "high", reason: "a_reason_the_ui_has_never_seen", order_id: "ord-2", order_number: "HG-2002", amount_paise: 1005 }] },
    stock: { status: "ok", checks: { stock_negative: 0 }, attention_checks: ["stock_negative"], issues: [] },
  },
};
const INTEGRITY = { money_protection: { ready: true, areas: { orders: { state: "ok", missing: [], conflict: [] } }, required: {} },
  completion: { awaiting_completion: 4, blocked_for_finance: 1 }, jobs: [{ job: "late_payment_repair", in_progress: false, at: "2026-11-27T09:00:00+00:00" }] };

async function mount() {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(<AdminReconciliation />); });
  return { el, unmount: () => act(() => root.unmount()) };
}
const flush = () => act(async () => { await Promise.resolve(); await Promise.resolve(); });

beforeEach(() => { mockGet.mockReset(); mockPost.mockReset(); document.body.innerHTML = ""; });

test("roles the backend refuses get 'Finance administrators only' and no request is made", async () => {
  for (const role of ["admin", "support_admin", undefined]) {
    mockUser = role ? { role } : null;
    const { el, unmount } = await mount();
    expect(el.textContent).toContain("Finance administrators only");
    expect(el.querySelector('[data-testid="recon-page"]')).toBeNull();
    unmount();
  }
  expect(mockGet).not.toHaveBeenCalled();
});

test("a finance role sees the report, generic labels, rupee amounts and an order link - and nothing that writes", async () => {
  mockUser = { role: "accounts_admin" };
  mockGet.mockImplementation((url) => Promise.resolve({ data: url.endsWith("/reconciliation") ? REPORT : INTEGRITY }));
  const { el, unmount } = await mount();
  await flush();
  expect(mockGet.mock.calls.map((c) => c[0]).sort()).toEqual(["/admin/finance/reconciliation", "/admin/finance/system-integrity"]);
  const text = el.textContent;
  expect(text).toContain("Cash on delivery");
  expect(text).toContain("COD collected more than the order total");
  expect(text).toContain("Cod totally new check");                // unknown check -> readable fallback
  expect(text).toContain("A reason the ui has never seen");       // unknown reason -> readable fallback
  expect(text).toContain("₹1,500.50");
  expect(text).toContain("₹10.05");
  expect(text).toContain("Awaiting completion");
  expect(el.querySelectorAll('[data-testid="recon-row"]').length).toBe(2);

  // the detail view: every field, formatted amount, detected state, remediation text and a link to the admin order page
  await act(async () => { el.querySelector('[data-testid="recon-view"]').click(); });
  const detail = document.querySelector('[data-testid="recon-detail"]');
  expect(detail).not.toBeNull();
  expect(detail.textContent).toContain("150050 paise");
  expect(detail.textContent).toContain("Detected state");
  expect(detail.textContent).toContain("delivered");
  expect(detail.textContent).toContain("AWB-111");
  expect(detail.textContent).toMatch(/wrong order or with the wrong amount/);
  expect(detail.querySelector('[data-testid="recon-order-link"]').getAttribute("href")).toBe("/admin/orders/ord-1");

  // refresh re-fetches (GET only); nothing on the page ever posts / puts / patches / deletes
  await act(async () => { el.querySelector('[data-testid="recon-refresh"]').click(); });
  await flush();
  expect(mockGet).toHaveBeenCalledTimes(4);
  expect(mockPost).not.toHaveBeenCalled();
  unmount();
});

test("search narrows the list and a load failure is shown as an error", async () => {
  mockUser = { role: "super_admin" };
  mockGet.mockImplementation((url) => (url.endsWith("/reconciliation")
    ? Promise.resolve({ data: REPORT }) : Promise.reject(Object.assign(new Error("x"), { response: { data: { detail: "Finance access required." } } }))));
  const { el, unmount } = await mount();
  await flush();
  expect(el.querySelector('[data-testid="recon-integrity-error"]').textContent).toContain("Finance access required.");
  const input = el.querySelector('[data-testid="recon-search"]');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  await act(async () => { setter.call(input, "hg-2002"); input.dispatchEvent(new Event("input", { bubbles: true })); });
  expect(el.querySelectorAll('[data-testid="recon-row"]').length).toBe(1);
  expect(el.querySelector('[data-testid="recon-count"]').textContent).toBe("1 of 2 listed");

  mockGet.mockImplementation(() => Promise.reject(new Error("Network Error")));
  await act(async () => { el.querySelector('[data-testid="recon-refresh"]').click(); });
  await flush();
  expect(el.querySelector('[data-testid="recon-error"]').textContent).toContain("Network Error");
  expect(el.querySelector('[data-testid="recon-error"]').textContent).toContain("Showing the previous report");
  unmount();
});
