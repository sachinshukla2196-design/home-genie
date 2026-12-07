import {
  ISSUE_LIMIT, canViewReconciliation, checkLabel, domainLabel, fieldLabel, filterIssues, flattenIssues, formatPaise, humanize, isPaiseField,
  optionCounts, paginate, reasonLabel, remediationText, severityRank, splitIds, summarizeDomains,
} from "@/lib/reconciliation";

// Task E4: pure helpers of the read-only finance reconciliation screen.

describe("formatPaise (integer arithmetic only)", () => {
  test("whole paise become rupees with 2 decimals and Indian grouping", () => {
    expect(formatPaise(0)).toBe("₹0.00");
    expect(formatPaise(5)).toBe("₹0.05");
    expect(formatPaise(99)).toBe("₹0.99");
    expect(formatPaise(100)).toBe("₹1.00");
    expect(formatPaise(123456)).toBe("₹1,234.56");
    expect(formatPaise(12345678)).toBe("₹1,23,456.78");
    expect(formatPaise(1234567890)).toBe("₹1,23,45,678.90");
  });
  test("values that floating point would round wrongly stay exact", () => {
    expect(formatPaise(1005)).toBe("₹10.05");                       // 10.05 is not representable as a float
    expect(formatPaise(Number.MAX_SAFE_INTEGER)).toBe("₹9,00,71,99,25,47,409.91");
    expect(formatPaise("900719925474099312")).toBe("₹9,00,71,99,25,47,40,993.12");   // beyond 2^53, as a digit string
    expect(formatPaise(BigInt("100000000000000001"))).toBe("₹1,00,00,00,00,00,00,000.01");
  });
  test("negatives, zero padding and empties", () => {
    expect(formatPaise(-250)).toBe("-₹2.50");
    expect(formatPaise(-1)).toBe("-₹0.01");
    expect(formatPaise("-0")).toBe("₹0.00");
    expect(formatPaise("007")).toBe("₹0.07");
    expect(formatPaise(null)).toBe("—");
    expect(formatPaise(undefined)).toBe("—");
    expect(formatPaise("")).toBe("—");
  });
  test("anything that is not whole paise is refused (null) rather than shown as a wrong amount", () => {
    expect(formatPaise(12.5)).toBeNull();
    expect(formatPaise(Number.MAX_SAFE_INTEGER + 2)).toBeNull();
    expect(formatPaise(NaN)).toBeNull();
    expect(formatPaise("12.50")).toBeNull();
    expect(formatPaise("₹12")).toBeNull();
    expect(formatPaise({})).toBeNull();
  });
});

describe("labels with a readable fallback", () => {
  test("known codes get friendly labels", () => {
    expect(domainLabel("cod")).toBe("Cash on delivery");
    expect(reasonLabel("cod_collected_more_than_order_total")).toBe("COD collected more than the order total");
    expect(checkLabel("events_stuck")).toBe("Payment events stuck");
    expect(checkLabel("cod_hold_amount_changed")).toBe(reasonLabel("cod_hold_amount_changed"));   // a check named like a reason
    expect(remediationText("open_refund_obligation")).toMatch(/refund obligation/);
  });
  test("unknown codes (new server checks) still read as words", () => {
    expect(humanize("cod_brand_new_check_name")).toBe("Cod brand new check name");
    expect(reasonLabel("some_new_reason")).toBe("Some new reason");
    expect(checkLabel("liabilities_new_counter")).toBe("Liabilities new counter");
    expect(domainLabel("new_domain")).toBe("New domain");
    expect(reasonLabel("legacy wallet not upgraded to paise")).toBe("Legacy wallet not upgraded to paise");
    expect(humanize("")).toBe("Unspecified");
    expect(humanize(null)).toBe("Unspecified");
    expect(reasonLabel("toString")).toBe("ToString");                // no prototype keys leak in as labels
    expect(remediationText("brand_new_remediation")).toBe("Brand new remediation.");
    expect(remediationText(undefined)).toMatch(/No remediation category/);
  });
});

describe("P03DC-OD-01 refund reductions (partial write-offs)", () => {
  test("the new checks, reasons, remediations and fields read as words", () => {
    expect(checkLabel("reductions_without_approval")).toBe("Refunds lowered without a second approval");
    expect(checkLabel("partial_writeoff_cases")).toBe("Refunds partly written off");
    expect(checkLabel("reduction_requests_pending")).toBe("Refund reductions awaiting approval");
    expect(reasonLabel("refund_partially_written_off")).toMatch(/partial write-off/);
    expect(reasonLabel("refund_reduced_without_approval")).toMatch(/without a second approval/);
    expect(remediationText("none_approved_partial_writeoff")).toMatch(/No action/);
    expect(remediationText("finance_review_reduction")).toMatch(/Finance to review/);
    expect(fieldLabel("original_amount_paise")).toBe("Original amount");
  });
  test("the written-off total is a money check, shown in rupees from integer paise", () => {
    expect(isPaiseField("partial_writeoff_paise")).toBe(true);
    expect(formatPaise(115500)).toBe("₹1,155.00");
    expect(isPaiseField("partial_writeoff_cases")).toBe(false);
  });
  test("only the unapproved reduction is an attention check", () => {
    const d = summarizeDomains({ domains: { refunds: { status: "ok", attention_checks: ["reductions_without_approval"],
      checks: { reductions_without_approval: 0, partial_writeoff_cases: 2, partial_writeoff_paise: 115500 }, issues: [] } } })[0];
    expect(d.checks.find((c) => c.name === "partial_writeoff_cases").attention).toBe(false);
    expect(d.checks.find((c) => c.name === "reductions_without_approval").attention).toBe(true);
    expect(d.flaggedCount).toBe(0);
  });
});

const REPORT = {
  generated_at: "2026-11-28T10:00:00+00:00", read_only: true, status: "attention",
  domains: {
    payments: { status: "attention", checks: { status_mismatch: 1, events_failed: 0, events_rejected_for_review: 3 },
      attention_checks: ["status_mismatch", "events_failed"],
      issues: [{ order: "HG-1001", issue: "order_paid_attempt_not_paid" }, { session: "cs_test_77", issue: "paid_attempt_without_order" }] },
    cod: { status: "attention", checks: { cod_collected_more_than_order_total: 1, cod_evidence_reference_on_more_than_one_order: 1, cod_new_thing: 0 },
      attention_checks: ["cod_collected_more_than_order_total", "cod_evidence_reference_on_more_than_one_order"],
      issues: [
        { severity: "medium", reason: "cod_evidence_reference_on_more_than_one_order", order_id: "o-2,o-3", order_number: null,
          collection_ref: "AWB-555", vendor_ids: [], amount_paise: null, currency: "INR", remediation: "review_evidence_reference" },
        { severity: "critical", reason: "cod_collected_more_than_order_total", order_id: "o-1", order_number: "HG-2001",
          collection_ref: "AWB-111", vendor_ids: ["v-9"], amount_paise: 150050, currency: "INR",
          detected_state: { status: "delivered", payment_status: "paid", discrepancy: null }, remediation: "finance_review_wrong_order_or_amount" },
      ] },
    liabilities: { status: "attention", checks: { refund_owed_but_order_active: 1 }, attention_checks: ["refund_owed_but_order_active"],
      issues: [{ severity: "high", reason: "refund_owed_but_order_active", order_id: "o-4", order_number: "HG-3001", payment_session: "cs_live_abc",
        liability_id: "rc-1", amount_paise: 99900, currency: "INR", gateway: "stripe", remediation: "finance_review" }] },
    stock: { status: "ok", checks: { stock_negative: 0, journal_stuck: 0 }, attention_checks: ["stock_negative", "journal_stuck"], issues: [] },
    wallets: { status: "error", error: "TimeoutError", checks: {}, issues: [] },
  },
};

describe("flattening, filtering and search", () => {
  const all = flattenIssues(REPORT);
  test("every listed issue across every domain, most severe first, legacy shapes included", () => {
    expect(all).toHaveLength(5);
    expect(all.map((x) => x.severity)).toEqual(["critical", "high", "medium", "unrated", "unrated"]);
    expect(all[0]).toMatchObject({ domain: "cod", reason: "cod_collected_more_than_order_total", orderIds: ["o-1"], orderNumber: "HG-2001" });
    expect(all[3]).toMatchObject({ domain: "payments", reason: "order_paid_attempt_not_paid", orderIds: [], orderRef: "HG-1001" });
    expect(all[2].orderIds).toEqual(["o-2", "o-3"]);               // one reference shared by several orders
    expect(new Set(all.map((x) => x.key)).size).toBe(5);
  });
  test("severity rank: unknown severities sort with unrated, after low", () => {
    expect(severityRank("critical")).toBeLessThan(severityRank("high"));
    expect(severityRank("low")).toBeLessThan(severityRank("bogus"));
    expect(severityRank("bogus")).toBe(severityRank(undefined));
  });
  test("filters by domain, severity and reason; empty means any", () => {
    expect(filterIssues(all, {})).toHaveLength(5);
    expect(filterIssues(all, { domain: "cod" })).toHaveLength(2);
    expect(filterIssues(all, { severity: "unrated" }).map((x) => x.domain)).toEqual(["payments", "payments"]);
    expect(filterIssues(all, { domain: "cod", reason: "cod_collected_more_than_order_total" })).toHaveLength(1);
    expect(filterIssues(all, { domain: "stock" })).toHaveLength(0);
  });
  test("search matches order numbers, ids and references, case-insensitively, but not labels or amounts", () => {
    expect(filterIssues(all, { q: "hg-2001" }).map((x) => x.raw.order_id)).toEqual(["o-1"]);
    expect(filterIssues(all, { q: " HG-1001 " })).toHaveLength(1);          // legacy "order" field
    expect(filterIssues(all, { q: "o-3" })).toHaveLength(1);                // inside a joined order_id
    expect(filterIssues(all, { q: "awb-" })).toHaveLength(2);               // collection references
    expect(filterIssues(all, { q: "cs_live_abc" })).toHaveLength(1);        // payment session
    expect(filterIssues(all, { q: "rc-1" })).toHaveLength(1);               // liability id
    expect(filterIssues(all, { q: "v-9" })).toHaveLength(1);                // vendor id in an array
    expect(filterIssues(all, { q: "finance_review" })).toHaveLength(0);     // remediation codes are not searched
    expect(filterIssues(all, { q: "150050" })).toHaveLength(0);             // nor amounts
    expect(filterIssues(all, { q: "AWB", domain: "liabilities" })).toHaveLength(0);
  });
  test("option counts for the drop-downs", () => {
    expect(optionCounts(all, "severity")).toEqual([{ value: "critical", count: 1 }, { value: "high", count: 1 }, { value: "medium", count: 1 }, { value: "unrated", count: 2 }]);
    expect(optionCounts(all, "domain").map((o) => o.value)).toEqual(["payments", "liabilities", "cod"]);
  });
  test("an empty or missing report gives no issues", () => {
    expect(flattenIssues(null)).toEqual([]);
    expect(flattenIssues({ domains: { x: { issues: null } } })).toEqual([]);
    expect(splitIds(null)).toEqual([]);
  });
});

describe("pagination (client side)", () => {
  const list = Array.from({ length: 45 }, (_, i) => i);
  test("pages, totals and slices", () => {
    expect(paginate(list, 1, 20)).toMatchObject({ page: 1, pages: 3, total: 45, items: list.slice(0, 20) });
    expect(paginate(list, 3, 20).items).toEqual([40, 41, 42, 43, 44]);
  });
  test("out-of-range pages are clamped; empty lists have one empty page", () => {
    expect(paginate(list, 9, 20).page).toBe(3);
    expect(paginate(list, 0, 20).page).toBe(1);
    expect(paginate(list, "x", 20).page).toBe(1);
    expect(paginate([], 1, 20)).toEqual({ items: [], page: 1, pages: 1, total: 0 });
    expect(paginate(null, 1, 20)).toEqual({ items: [], page: 1, pages: 1, total: 0 });
  });
});

describe("domain summary", () => {
  test("server order, flagged attention checks first, errors and capped lists surfaced", () => {
    const s = summarizeDomains(REPORT);
    expect(s.map((d) => d.name)).toEqual(["payments", "wallets", "stock", "liabilities", "cod"]);
    const pay = s[0];
    expect(pay.checks[0]).toEqual({ name: "status_mismatch", count: 1, attention: true, flagged: true });
    expect(pay.checks.find((c) => c.name === "events_rejected_for_review")).toMatchObject({ attention: false, flagged: false });
    expect(pay.flaggedCount).toBe(1);
    expect(s[1]).toMatchObject({ status: "error", error: "TimeoutError", listed: 0, capped: false });
    const capped = summarizeDomains({ domains: { cod: { status: "attention", checks: { a: 250 }, attention_checks: ["a"],
      issues: Array.from({ length: ISSUE_LIMIT }, () => ({})) } } });
    expect(capped[0]).toMatchObject({ listed: ISSUE_LIMIT, capped: true, flaggedCount: 250 });
  });
});

describe("role gate mirrors finance_routes.require_finance", () => {
  test("only super_admin and accounts_admin", () => {
    expect(canViewReconciliation({ role: "super_admin" })).toBe(true);
    expect(canViewReconciliation({ role: "accounts_admin" })).toBe(true);
    ["admin", "support_admin", "customer", "vendor", undefined].forEach((role) => expect(canViewReconciliation({ role })).toBe(false));
    expect(canViewReconciliation(null)).toBe(false);
  });
});
