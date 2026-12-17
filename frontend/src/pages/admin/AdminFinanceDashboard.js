import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { BarChart3, CheckCircle2, Download, AlertTriangle, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/context/AuthContext";
import { API, apiError } from "@/lib/api";
import { can } from "@/lib/roles";
import { downloadCsv } from "@/components/vendor/kit";

/**
 * Phase 5 (instruction section 12): the financial dashboard. Every figure comes from GET /api/admin/finance/dashboard, which
 * computes it from the central double-entry journal and reconciles the journal to the source records. Nothing here is calculated
 * or invented in the browser. Finance roles only (the server enforces it). Admin screens are English (decision D-P4-11).
 */
export const inr = (paise) => {
  if (paise === null || paise === undefined) return "—";
  const p = Math.round(Number(paise));
  const sign = p < 0 ? "-" : "";
  const a = Math.abs(p);
  return `${sign}₹${Math.floor(a / 100).toLocaleString("en-IN")}.${String(a % 100).padStart(2, "0")}`;
};

/** The groups of figures shown, in order (pure, unit-tested). */
export function dashboardGroups(d) {
  if (!d) return [];
  const hg = d.homegenie, v = d.vendor, ai = d.admin_income, pr = d.profit, pos = d.position_at_end;
  return [
    ["Collections", [["Online", d.collections.online_paise], ["Cash on delivery", d.collections.cod_paise], ["Total", d.collections.total_paise],
      ["Customer refunds paid", d.refunds_paid_paise]]],
    ["Vendors", [["Payables at end", v.payable_at_end_paise], ["Settlements paid", v.settlements_paid_paise], ["Adjustments (net)", v.adjustments_net_paise]]],
    ["Admin income", [["Vendor commission", ai.vendor_commission_paise], ["COD fee", ai.cod_fee_paise], ["Total", ai.total_paise]]],
    ["HomeGenies", [["10% sharing commission (net)", hg.link_commission_net_paise], ["30% personal purchase benefit (net)", hg.purchase_benefit_net_paise],
      ["Reversed", hg.reversed_paise], ["Released", hg.released_paise], ["Pending at end", hg.pending_at_end_paise],
      ["Held for open withdrawal and reward requests", hg.held_for_withdrawal_at_end_paise], ["Available at end", hg.available_at_end_paise],
      ["Withdrawals sent to the bank", hg.withdrawals_paid_paise], ["Returned by the bank (payout failed)", hg.withdrawals_failed_paise],
      ["Withdrawals paid (net)", hg.withdrawals_paid_paise - hg.withdrawals_failed_paise],
      ["Manual credits", hg.manual_credits_paise], ["Legacy commission (net)", hg.legacy_commission_net_paise]]],
    ["Result", [["Revenue", pr.revenue_paise], ["Expenses", pr.expenses_paise], ["Profit / (loss)", pr.net_paise],
      ["Collection-agent expenses", d.collection_agent_expenses_paise]]],
    ["Position at end", [["Assets", pos.assets_paise], ["Liabilities", pos.liabilities_paise], ["Net financial position", pos.net_paise],
      ["Collections not yet allocated", pos.unallocated_collections_paise]]],
  ];
}

export default function AdminFinanceDashboard() {
  const { user } = useAuth();
  const fin = can(user, "finance");
  const [range, setRange] = useState({ date_from: "", date_to: "" });
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const params = Object.fromEntries(Object.entries(range).filter(([, x]) => x));

  const load = useCallback(() => {
    if (!fin) return;
    setErr(null);
    API.get("/admin/finance/dashboard", { params }).then(({ data }) => setD(data)).catch((e) => { setD(null); setErr(apiError(e)); });
  }, [fin, range.date_from, range.date_to]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, []);            // eslint-disable-line react-hooks/exhaustive-deps

  const sync = async () => {
    setBusy(true);
    try {
      const { data } = await API.post("/admin/finance/journal/sync");
      toast.success(`Journal up to date: ${data.posted} new entr${data.posted === 1 ? "y" : "ies"} posted.`);
      if (data.errors?.length) toast.error(`${data.errors.length} record(s) could not be posted — see the reconciliation list.`);
      load();
    } catch (e) { toast.error(apiError(e)); } finally { setBusy(false); }
  };
  const download = async (format) => {
    try { await downloadCsv("/admin/finance/dashboard/export", `financial-summary.${format}`, { ...params, format }); }
    catch (e) { toast.error(e.message || apiError(e)); }
  };

  if (!fin) return <div className="space-y-5"><PageHeader title="Financial dashboard" icon={BarChart3} />
    <p className="hg-card p-5 text-sm text-muted2" data-testid="fd-finance-only">The financial dashboard is visible to finance administrators only.</p></div>;

  return (
    <div className="space-y-5" data-testid="finance-dashboard">
      <PageHeader title="Financial dashboard" icon={BarChart3} />
      <SectionCard>
        <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
          <label className="text-sm text-ink">From<Input type="date" value={range.date_from} onChange={(e) => setRange((r) => ({ ...r, date_from: e.target.value }))} className="mt-1" data-testid="fd-from" /></label>
          <label className="text-sm text-ink">To<Input type="date" value={range.date_to} onChange={(e) => setRange((r) => ({ ...r, date_to: e.target.value }))} className="mt-1" data-testid="fd-to" /></label>
          <Button onClick={load} className="hg-btn h-10 rounded-full px-5" data-testid="fd-apply">Apply</Button>
          <Button variant="outline" onClick={sync} disabled={busy} className="h-10 rounded-full px-4" data-testid="fd-sync"><RefreshCw size={14} className="mr-1.5" /> Post new records</Button>
          <Button variant="outline" onClick={() => download("pdf")} className="h-10 rounded-full px-4" data-testid="fd-pdf"><Download size={14} className="mr-1.5" /> PDF</Button>
          <Button variant="outline" onClick={() => download("xlsx")} className="h-10 rounded-full px-4" data-testid="fd-xlsx"><Download size={14} className="mr-1.5" /> Excel</Button>
        </div>
      </SectionCard>
      {err && <p className="hg-card p-4 text-sm text-danger" role="alert" data-testid="fd-error">{err}</p>}
      {!d && !err && <Skeleton className="h-40 w-full rounded-2xl" />}
      {d && (
        <>
          <div className={`hg-card flex items-start gap-3 p-4 text-sm ${d.reconciliation.ok && d.balanced ? "text-forest" : "text-danger"}`} data-testid="fd-reconciled" data-ok={String(d.reconciliation.ok && d.balanced)}>
            {d.reconciliation.ok && d.balanced ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}
            <span>{d.reconciliation.ok && d.balanced
              ? `Journal balanced and reconciled to every source record (${d.entries} entries in this period).`
              : `${d.reconciliation.issue_count} reconciliation issue(s): ${d.reconciliation.issues.slice(0, 3).map((i) => i.check).join(", ")}. Finance must review before relying on these figures.`}</span>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            {dashboardGroups(d).map(([title, rows]) => (
              <SectionCard key={title} title={title}>
                <dl className="space-y-1.5 text-sm" data-testid={`fd-group-${title}`}>
                  {rows.map(([label, value]) => (
                    <div key={label} className="flex items-baseline justify-between gap-3">
                      <dt className="text-muted2">{label}</dt>
                      <dd className="font-medium tabular-nums text-ink">{value === null ? <span className="text-xs text-muted2">not recorded yet</span> : inr(value)}</dd>
                    </div>
                  ))}
                </dl>
              </SectionCard>
            ))}
          </div>
          {(d.reconciliation.clearing_explained || []).length > 0 && (
            <SectionCard title="Collected money not yet allocated — explained">
              <p className="mb-2 text-xs text-muted2">Paid by the customer, not owed to a vendor, not yet refunded. Each order has an open refund case, so this money is owed back to the customer.</p>
              <dl className="space-y-1.5 text-sm" data-testid="fd-clearing">
                {d.reconciliation.clearing_explained.map((r) => (
                  <div key={r.order_id} className="flex items-baseline justify-between gap-3" data-testid={`fd-clearing-${r.order_number || r.order_id}`}>
                    <dt className="text-muted2">Order {r.order_number || r.order_id} — refund case {(r.refund_cases || []).map((c) => c.status.replace(/_/g, " ")).join(", ")}</dt>
                    <dd className="font-medium tabular-nums text-ink">{inr(r.balance_paise)}</dd>
                  </div>
                ))}
              </dl>
            </SectionCard>
          )}
          <p className="text-xs text-muted2">{d.collection_agent_note}</p>
        </>
      )}
    </div>
  );
}
