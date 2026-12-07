/**
 * Task E4: pure helpers for the READ-ONLY finance reconciliation screen (pages/admin/AdminReconciliation.js).
 *
 * The report comes from GET /api/admin/finance/reconciliation (backend reconciliation.run()). Nothing here changes anything; it
 * only labels, formats, flattens, filters and pages what the server sent. Every check / reason / remediation code is rendered
 * generically: known codes get a friendly label, unknown ones (new checks added server-side) fall back to a readable form.
 */
import { can } from "@/lib/roles";

/** Mirrors reconciliation.LIMIT: issues listed per domain are capped there; the counts in `checks` are always complete. */
export const ISSUE_LIMIT = 100;

/** The server's domain order (reconciliation.DOMAINS); unknown domains sort after these. */
export const DOMAIN_ORDER = ["payments", "wallets", "withdrawals", "settlements", "vendor_ledger", "refunds", "commissions", "stock",
  "liabilities", "cod"];

export const SEVERITY_ORDER = ["critical", "high", "medium", "low", "unrated"];

export const DOMAIN_LABELS = {
  payments: "Payments", wallets: "Wallets", withdrawals: "Withdrawals", settlements: "Settlements", vendor_ledger: "Vendor ledger",
  refunds: "Refunds", commissions: "Commissions", stock: "Stock", liabilities: "Refund liabilities", cod: "Cash on delivery",
};

export const REASON_LABELS = {
  // liabilities (Programme 03-B)
  cancelled_order_with_captured_money_and_no_obligation: "Cancelled order holds captured money but has no refund obligation",
  late_payment_decision_interrupted: "Late-payment decision was interrupted",
  refund_owed_but_order_active: "Refund owed but the order is still active",
  refund_owed_order_recorded_as_revenue: "Refund owed but the order is recorded as revenue",
  liability_without_money_in: "Refund liability without any money received",
  more_than_one_order_level_liability: "More than one order-level refund liability",
  liabilities_exceed_money_in: "Refund liabilities exceed the money received",
  order_marked_refunded_without_refund: "Order marked refunded without a refund record",
  refund_recorded_without_money_in: "Refund recorded without any money received",
  refund_exceeds_money_in: "Refund exceeds the money received",
  // cod (Programme 03-C / 03-D)
  cancelled_order_with_open_cod_discrepancy: "Cancelled order still has an open COD hold",
  cod_hold_reports_excess_cash: "COD hold reports more cash than was due",
  cod_hold_amount_changed: "Amount due changed after the COD hold was reported",
  cod_discrepancy_state_mismatch: "COD hold state contradicts the payment status",
  cod_sale_recorded_without_collection: "Vendor sale recorded but the COD cash is not in",
  cod_resolved_after_cancellation: "COD collection recorded after the order was cancelled",
  cancelled_cod_collection_without_obligation: "Cancelled COD order was collected with no refund obligation",
  cod_collection_record_inconsistent: "COD collection record amounts disagree",
  cod_collected_more_than_order_total: "COD collected more than the order total",
  cod_amount_mismatch_unexplained: "COD amount differs from the amount due without an accepted short collection",
  cod_sales_exceed_collected_cash: "Vendor sales exceed the COD cash collected",
  cod_collected_for_unsupplied_goods: "COD cash collected for goods not supplied, with no refund owed",
  cod_sale_on_unsupplied_group: "Vendor sale recorded for goods not supplied",
  cod_commission_on_unsupplied_goods: "Commission recorded on goods not supplied",
  cod_evidence_reference_on_more_than_one_order: "One courier / provider reference on more than one order",
  cod_collection_recorded_more_than_once: "COD collection recorded more than once",
  cod_cash_reported_on_closed_order: "Cash reported on a cancelled or refunded order",
  cod_report_conflicts_with_collection: "Cash report conflicts with the recorded collection",
  // payments / wallets / withdrawals / settlements / ledger / refunds / commissions / stock
  paid_without_payment_attempt: "Paid order without a payment attempt",
  order_paid_attempt_not_paid: "Order is paid but its payment attempt is not",
  gateway_amount_differs_from_order_total: "Gateway amount differs from the order total",
  paid_attempt_without_order: "Paid attempt without an order",
  captured_not_applied_or_flagged: "Captured payment neither applied nor flagged",
  duplicate_wallet: "More than one wallet for one user",
  distribution_ledger_missing: "Commission distribution without its ledger rows",
  distribution_incomplete: "Commission distribution incomplete",
  release_ledger_missing: "Commission release without its ledger rows",
  release_incomplete: "Commission release incomplete",
  clawback_ledger_missing: "Commission clawback without its ledger rows",
  clawback_incomplete: "Commission clawback incomplete",
  wallet_settled_but_request_open: "Wallet settled but the withdrawal request is still open",
  paid_without_ledger_entry: "Paid settlement without its ledger entry",
  more_than_one_open_settlement: "More than one open settlement for a vendor",
  settled_more_than_owed: "Vendor settled more than owed",
  cancelled_with_money_in_and_no_refund_record: "Cancelled order with money in and no refund record",
  paid_without_commission_plan: "Paid order without a commission plan",
  paid_vendor_group_without_sale_entry: "Paid vendor group without its sale entry",
  negative_stock: "Negative stock",
  refund_partially_written_off: "Refund lowered with approval (partial write-off)",
  refund_reduced_without_approval: "Refund lowered without a second approval",
};

export const CHECK_LABELS = {
  status_mismatch: "Status mismatches", attempt_missing: "Payment attempt missing", captured_unapplied: "Captured, not applied",
  events_failed: "Payment events failed", events_stuck: "Payment events stuck", events_rejected_for_review: "Events rejected (review)",
  events_unmatched_for_review: "Events unmatched (review)", wallets_checked: "Wallets checked", aggregate_issues: "Wallet aggregate issues",
  commission_intent_issues: "Commission intent issues", distribution_incomplete_issues: "Distributions incomplete",
  keyed_checked: "Keyed requests checked", legacy_unkeyed: "Legacy (unkeyed) requests", reserving_now: "Reserving now",
  reserving_stuck: "Reserving, stuck", record_issues: "Record issues", effects_due: "Effects due",
  with_snapshot: "With snapshot", legacy_without_snapshot: "Legacy, no snapshot", snapshot_issues: "Snapshot issues",
  ledger_entry_missing: "Ledger entry missing", open_rule_issues: "Open-settlement rule issues",
  vendors_checked: "Vendors checked", vendors_overpaid: "Vendors overpaid",
  obligations_without_case: "Obligations without a case", unrecorded_cancelled_money: "Unrecorded cancelled money", cases_failed: "Refund cases failed",
  obligations_to_reopen: "Refunds owed again, not re-opened yet",
  reductions_without_approval: "Refunds lowered without a second approval", partial_writeoff_cases: "Refunds partly written off",
  partial_writeoff_paise: "Partly written off (total)", reduction_requests_pending: "Refund reductions awaiting approval",
  completion_due: "Completion due", completion_blocked_for_finance: "Completion blocked for finance", plan_missing: "Commission plan missing",
  sale_entry_missing: "Sale entry missing", plans_unfunded_for_review: "Plans unfunded (review)",
  stock_negative: "Negative stock", journal_stuck: "Stock journal stuck",
};

export const REMEDIATION_TEXT = {
  open_refund_obligation: "Finance to confirm the money position and open a refund obligation through the refunds workflow.",
  run_late_payment_repair: "Run the late-payment repair through the normal repair process, then re-run this report.",
  finance_review: "Finance to review this order's money records and decide the correction through the normal workflow.",
  finance_review_duplicate: "Finance to review the duplicated records and keep only the genuine one through the normal workflow.",
  finance_review_status: "Finance to review the order status against its refund records.",
  finance_review_reverse_refund_record: "Finance to review: the refund record may need reversing, as no matching money was received.",
  finance_review_reported_cash: "Finance to review the cash that was reported for this order.",
  finance_review_excess_cash: "Finance to review the cash reported above the amount due.",
  finance_review_amount_due_changed: "Finance to review why the amount due changed after the cash was reported.",
  finance_review_vendor_ledger: "Finance to review the vendor ledger entries for this order.",
  finance_review_reverse_collection: "Finance to review: the collection recorded after cancellation may need reversing.",
  finance_review_wrong_order_or_amount: "Finance to check whether the collection was recorded on the wrong order or with the wrong amount.",
  finance_review_commission: "Finance to review the commission recorded on goods that were not supplied.",
  review_evidence_reference: "Check the courier / provider reference: the same reference appears on more than one order.",
  none_approved_partial_writeoff: "No action: a different finance administrator approved this reduction. Shown so written-off amounts stay visible.",
  finance_review_reduction: "Finance to review why this refund was lowered without a second approval, and correct it through the refunds workflow.",
};

export const FIELD_LABELS = {
  severity: "Severity", reason: "Reason", issue: "Reason", order_id: "Order ID", order_number: "Order number", order: "Order reference",
  payment_session: "Payment session", session: "Payment session", liability_id: "Liability ID", amount_paise: "Amount", currency: "Currency",
  gateway: "Gateway", collection_ref: "Collection reference", vendor_ids: "Vendor IDs", vendor_id: "Vendor ID", detected_state: "Detected state",
  detected_at: "Detected at", reports: "Reports", remediation: "Remediation", user_id: "User ID", commission_id: "Commission ID",
  op_key: "Operation key", settlement_id: "Settlement ID", number: "Settlement number", withdrawal_id: "Withdrawal ID", status: "Status",
  difference_paise: "Difference", product_id: "Product ID", order_vendor: "Order / vendor", wallets: "Wallets",
  original_amount_paise: "Original amount", current_amount_paise: "Amount now owed", approval_ids: "Approval IDs",
};

/** Detail-view field order; any other field the server sends follows, alphabetically. */
export const FIELD_ORDER = ["severity", "reason", "issue", "order_number", "order_id", "order", "amount_paise", "currency", "detected_state",
  "remediation", "payment_session", "session", "liability_id", "gateway", "collection_ref", "vendor_ids", "vendor_id", "reports", "detected_at"];

/** "cod_hold_amount_changed" -> "Cod hold amount changed". Never empty. */
export function humanize(code) {
  const s = String(code == null ? "" : code).replace(/[_\-.]+/g, " ").replace(/\s+/g, " ").trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "Unspecified";
}

export const labelFor = (map, code) => (code != null && Object.prototype.hasOwnProperty.call(map, code) ? map[code] : humanize(code));
export const domainLabel = (d) => labelFor(DOMAIN_LABELS, d);
export const reasonLabel = (r) => labelFor(REASON_LABELS, r);
export const checkLabel = (c) => (Object.prototype.hasOwnProperty.call(CHECK_LABELS, c) ? CHECK_LABELS[c] : reasonLabel(c));
export const fieldLabel = (f) => labelFor(FIELD_LABELS, f);
export function remediationText(code) {
  if (code == null || code === "") return "No remediation category was supplied for this finding. Investigate with finance before any correction.";
  return Object.prototype.hasOwnProperty.call(REMEDIATION_TEXT, code) ? REMEDIATION_TEXT[code] : `${humanize(code)}.`;
}

export const isPaiseField = (key) => typeof key === "string" && (key === "amount_paise" || key.endsWith("_paise"));

/**
 * Integer paise -> "₹1,23,456.78" (Indian grouping) using string / integer arithmetic only - no floating-point division.
 * Accepts a safe integer number, a bigint, or a string of digits. Returns "—" for null / undefined / "", and null for anything
 * that is not whole paise (the caller then shows the raw value rather than a misleading amount).
 */
export function formatPaise(value) {
  if (value === null || value === undefined || value === "") return "—";
  let raw;
  if (typeof value === "bigint") raw = value.toString();
  else if (typeof value === "number") { if (!Number.isSafeInteger(value)) return null; raw = String(value); }
  else if (typeof value === "string" && /^-?\d+$/.test(value.trim())) raw = value.trim();
  else return null;
  const neg = raw.startsWith("-");
  const digits = (neg ? raw.slice(1) : raw).replace(/^0+(?=\d)/, "").padStart(3, "0");
  const rupees = digits.slice(0, -2).replace(/^0+(?=\d)/, "");
  const paise = digits.slice(-2);
  const grouped = rupees.length > 3
    ? `${rupees.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${rupees.slice(-3)}`
    : rupees;
  return `${neg && /[1-9]/.test(digits) ? "-" : ""}₹${grouped}.${paise}`;
}

export const normalizeSeverity = (s) => {
  const v = String(s == null ? "" : s).trim().toLowerCase();
  return v || "unrated";
};
export const severityRank = (s) => {
  const i = SEVERITY_ORDER.indexOf(normalizeSeverity(s));
  return i === -1 ? SEVERITY_ORDER.length - 1 : i;          // an unknown severity sorts with "unrated", after "low"
};
const domainRank = (d) => { const i = DOMAIN_ORDER.indexOf(d); return i === -1 ? DOMAIN_ORDER.length : i; };

/** order_id may carry several ids joined by "," (one reference shared by several orders). */
export const splitIds = (v) => (v == null || v === "" ? [] : String(v).split(",").map((x) => x.trim()).filter(Boolean));

// fields that are labels / times / money, not identifiers - left out of the free-text search
const NOT_SEARCHED = new Set(["severity", "reason", "issue", "remediation", "currency", "detected_at", "detected_state"]);

function searchText(raw) {
  const parts = [];
  for (const [k, v] of Object.entries(raw || {})) {
    if (NOT_SEARCHED.has(k) || isPaiseField(k)) continue;
    if (typeof v === "string" || typeof v === "number") parts.push(String(v));
    else if (Array.isArray(v)) v.forEach((x) => { if (typeof x === "string" || typeof x === "number") parts.push(String(x)); });
  }
  return parts.join("\n").toLowerCase();
}

/** Every listed issue across every domain, one flat list, most severe first (then server domain order, then server order). */
export function flattenIssues(report) {
  const out = [];
  Object.entries((report && report.domains) || {}).forEach(([domain, d]) => {
    ((d && Array.isArray(d.issues) && d.issues) || []).forEach((raw, i) => {
      const r = raw && typeof raw === "object" ? raw : { issue: String(raw) };
      out.push({
        key: `${domain}:${i}`, domain, index: i, raw: r,
        severity: normalizeSeverity(r.severity),
        reason: String(r.reason || r.issue || "unspecified"),
        orderIds: splitIds(r.order_id),
        orderNumber: r.order_number || null,
        orderRef: r.order || r.order_vendor || null,
        reference: r.collection_ref || r.payment_session || r.session || r.liability_id || r.settlement_id || r.withdrawal_id
          || r.commission_id || r.user_id || r.vendor_id || r.product_id || null,
        _search: searchText(r),
      });
    });
  });
  return out.sort((a, b) => severityRank(a.severity) - severityRank(b.severity) || domainRank(a.domain) - domainRank(b.domain)
    || (a.domain < b.domain ? -1 : a.domain > b.domain ? 1 : 0) || a.index - b.index);
}

/** filters: {domain, severity, reason, q} - an empty value means "any". The search matches ids, order numbers and references. */
export function filterIssues(issues, { domain = "", severity = "", reason = "", q = "" } = {}) {
  const needle = String(q || "").trim().toLowerCase();
  return (issues || []).filter((x) => (!domain || x.domain === domain) && (!severity || x.severity === severity)
    && (!reason || x.reason === reason) && (!needle || x._search.includes(needle)));
}

export function paginate(list, page, pageSize = 20) {
  const total = (list || []).length;
  const size = Math.max(1, Math.floor(pageSize) || 1);
  const pages = Math.max(1, Math.ceil(total / size));
  const p = Math.min(Math.max(1, Math.floor(Number(page)) || 1), pages);
  return { items: (list || []).slice((p - 1) * size, p * size), page: p, pages, total };
}

/** Distinct values (with counts) for a filter drop-down, in a stable order. */
export function optionCounts(issues, field) {
  const m = new Map();
  (issues || []).forEach((x) => m.set(x[field], (m.get(x[field]) || 0) + 1));
  const keys = [...m.keys()];
  if (field === "severity") keys.sort((a, b) => severityRank(a) - severityRank(b));
  else if (field === "domain") keys.sort((a, b) => domainRank(a) - domainRank(b));
  else keys.sort((a, b) => reasonLabel(a).localeCompare(reasonLabel(b)));
  return keys.map((k) => ({ value: k, count: m.get(k) }));
}

/** Per-domain summary rows in server order: status, every check (attention ones first), listed issues, capped flag, error. */
export function summarizeDomains(report) {
  return Object.entries((report && report.domains) || {})
    .sort(([a], [b]) => domainRank(a) - domainRank(b))
    .map(([name, d]) => {
      const dd = d || {};
      const attention = new Set(Array.isArray(dd.attention_checks) ? dd.attention_checks : []);
      const checks = Object.entries(dd.checks || {}).map(([k, v]) => ({ name: k, count: v, attention: attention.has(k),
        flagged: attention.has(k) && Number(v) > 0 }))
        .sort((a, b) => Number(b.flagged) - Number(a.flagged) || Number(b.attention) - Number(a.attention));
      const listed = Array.isArray(dd.issues) ? dd.issues.length : 0;
      return { name, status: dd.status || "error", error: dd.error || null, checks, listed, capped: listed >= ISSUE_LIMIT,
        flaggedCount: checks.filter((c) => c.flagged).reduce((s, c) => s + (Number(c.count) || 0), 0) };
    });
}

/** Mirrors backend finance_routes.require_finance (FINANCE_ROLES = {"super_admin", "accounts_admin"}) via lib/roles.js. */
export const canViewReconciliation = (user) => can(user, "finance");

/** ISO time -> readable local time; the raw value when it does not parse. */
export function formatTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "medium" });
}
