import { reasonOf, statusKey } from "@/pages/Withdrawals";
import { reasonError } from "@/pages/admin/AdminWithdrawals";
import { complianceError } from "@/components/ComplianceDialog";

// Phase 5 (instruction sections 8 and 9). The server enforces every rule; these only keep the screens honest and helpful.
describe("member withdrawal history", () => {
  test("status labels are translated keys, legacy under_review shows as requested", () => {
    expect(statusKey("pending")).toBe("withdraw.status.requested");
    expect(statusKey("under_review")).toBe("withdraw.status.requested");
    expect(statusKey("payout_failed")).toBe("withdraw.status.payout_failed");
  });
  test("the member sees the rejection or failure reason, nothing for other states", () => {
    expect(reasonOf({ status: "rejected", rejection_reason: "Name mismatch on bank account" })).toBe("Name mismatch on bank account");
    expect(reasonOf({ status: "rejected", admin_note: "Older record reason" })).toBe("Older record reason");
    expect(reasonOf({ status: "payout_failed", failure_reason: "Bank returned the transfer" })).toBe("Bank returned the transfer");
    expect(reasonOf({ status: "paid", admin_note: "internal" })).toBeNull();
    expect(reasonOf({ status: "approved", admin_note: "internal" })).toBeNull();
  });
});

describe("finance withdrawal actions", () => {
  test("reject and payout-failed need a reason of 10+ characters; approve and pay do not", () => {
    expect(reasonError("reject", "")).toMatch(/at least 10/);
    expect(reasonError("mark_failed", "too short")).toMatch(/at least 10/);
    expect(reasonError("reject", "Bank details mismatch")).toBeNull();
    expect(reasonError("approve", "")).toBeNull();
    expect(reasonError("mark_paid", "")).toBeNull();
  });
});

describe("compliance suspension dialog", () => {
  test("suspension needs a reason and at least one evidence line", () => {
    expect(complianceError("suspend", "short", "ORD1")).toMatch(/reason/);
    expect(complianceError("suspend", "Suspected self-dealing", "  \n ")).toMatch(/evidence/);
    expect(complianceError("suspend", "Suspected self-dealing", "ORD000123")).toBeNull();
  });
  test("reactivation needs a written resolution only", () => {
    expect(complianceError("reactivate", "ok", "")).toMatch(/resolution/);
    expect(complianceError("reactivate", "Reviewed: orders were genuine", "")).toBeNull();
  });
});

describe("admin reports offered by role", () => {
  test("money reports are listed for finance roles only", () => {
    const { reportsFor } = require("@/pages/admin/AdminReports");
    expect(reportsFor({ role: "support_admin" })).toEqual(["registrations", "sales", "orders", "referrals"]);
    expect(reportsFor({ role: "admin" })).not.toContain("wallet");
    expect(reportsFor({ role: "accounts_admin" })).toContain("payments");
    expect(reportsFor({ role: "super_admin" })).toContain("wallet");
  });
});

describe("financial dashboard (figures come from the server's journal)", () => {
  const { inr, dashboardGroups } = require("@/pages/admin/AdminFinanceDashboard");
  test("paise are shown as exact rupees, negatives keep their sign, missing figures are not zero", () => {
    expect(inr(314190)).toBe("₹3,141.90");
    expect(inr(-5)).toBe("-₹0.05");
    expect(inr(0)).toBe("₹0.00");
    expect(inr(null)).toBe("—");
  });
  test("every group is shown and agent expenses stay 'not recorded' (null), never a made-up zero", () => {
    const d = { collections: { online_paise: 1, cod_paise: 2, total_paise: 3 }, refunds_paid_paise: 0,
      vendor: { payable_at_end_paise: 0, settlements_paid_paise: 0, adjustments_net_paise: 0 },
      admin_income: { vendor_commission_paise: 0, cod_fee_paise: 0, total_paise: 0 },
      homegenie: {}, profit: { revenue_paise: 0, expenses_paise: 0, net_paise: 0 }, collection_agent_expenses_paise: null,
      position_at_end: { assets_paise: 0, liabilities_paise: 0, net_paise: 0, unallocated_collections_paise: 0 } };
    const g = dashboardGroups(d);
    expect(g.map(([t]) => t)).toEqual(["Collections", "Vendors", "Admin income", "HomeGenies", "Result", "Position at end"]);
    expect(g[4][1].find(([l]) => l === "Collection-agent expenses")[1]).toBeNull();
    expect(dashboardGroups(null)).toEqual([]);
  });
  test("withdrawals: sent to the bank, returned by the bank, and the net paid (Rs 900 sent - Rs 400 returned = Rs 500)", () => {
    const d = { collections: {}, vendor: {}, admin_income: {}, profit: {}, position_at_end: {},
      homegenie: { withdrawals_paid_paise: 90000, withdrawals_failed_paise: 40000 } };
    const hg = Object.fromEntries(dashboardGroups(d).find(([t]) => t === "HomeGenies")[1]);
    expect(hg["Withdrawals sent to the bank"]).toBe(90000);
    expect(hg["Returned by the bank (payout failed)"]).toBe(40000);
    expect(hg["Withdrawals paid (net)"]).toBe(50000);
  });
});
