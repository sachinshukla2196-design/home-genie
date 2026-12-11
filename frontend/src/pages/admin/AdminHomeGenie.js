import React, { useEffect, useState } from "react";
import { Coins } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { Pager } from "@/components/Pager";
import { useAuth } from "@/context/AuthContext";
import { useI18n } from "@/context/I18nContext";
import { can } from "@/lib/roles";
import { API, apiError } from "@/lib/api";

/**
 * Admin > HomeGenie earnings (work order 2026-12-11, Parts 6-7). READ-ONLY: this page credits, releases, reverses or cancels nothing.
 *  - Commissions: the 30 % direct-purchase benefit and the 10 % product-link commission as separate records, with their real state
 *    and the product-wise breakdown; earlier-rule (legacy) records only on their own tab, labelled as history.
 *  - Referral winners: which HomeGenie each customer's first paid purchase locked in (names and member IDs only, no contact details).
 *  - Legacy reconciliation (finance roles): what the retired inviter / team / v1 rules left behind, for the owner's decisions.
 */
export const rupees = (p) => `₹${(Number(p || 0) / 100).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
export const STATE_LABEL = { pending: "Pending", finalized: "Finalized (released)", reversed: "Reversed", on_hold: "On hold" };
const STATE_TONE = { pending: "bg-hg-gold/15 text-hg-gold", finalized: "bg-hg-success/15 text-hg-success", reversed: "bg-danger/10 text-danger", on_hold: "bg-brand-50 text-muted2" };
const SEL = "hgv-input !mt-0 h-10 rounded-full px-3 text-sm";

function Commissions({ group }) {
  const { t } = useI18n();
  const [f, setF] = useState({ type: "", state: "", hg: "", order: "" });
  const [page, setPage] = useState(1);
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    setD(null); setErr("");
    const params = { group, page, page_size: 25, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) };
    const h = setTimeout(() => API.get("/admin/homegenie/commissions", { params }).then(({ data }) => setD(data)).catch((e) => setErr(apiError(e))), 250);
    return () => clearTimeout(h);
  }, [group, f, page]);
  const set = (k) => (e) => { setF((x) => ({ ...x, [k]: e.target.value })); setPage(1); };
  const types = group === "legacy" ? ["COMMISSION_DIRECT", "COMMISSION_REFERRAL", "COMMISSION_TEAM"] : ["HG_PURCHASE_BENEFIT", "HG_LINK_COMMISSION"];
  return (
    <div className="space-y-4">
      {d && (
        <div className="grid gap-3 sm:grid-cols-3" data-testid={`hg-totals-${group}`}>
          {Object.entries(d.totals).map(([k, v]) => (
            <div key={k} className="hg-tile rounded-xl p-3 text-sm">
              <div className="text-xs text-muted2">{v.label}</div>
              <div className="font-display text-lg font-semibold tabular-nums text-ink">{rupees(v.amount_paise - v.reversed_paise)}</div>
              <div className="text-xs text-muted2">{v.records} records · {rupees(v.reversed_paise)} reversed</div>
            </div>
          ))}
        </div>
      )}
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <select aria-label="Type" value={f.type} onChange={set("type")} className={SEL}><option value="">All types</option>{types.map((x) => <option key={x} value={x}>{d?.totals?.[x]?.label || x}</option>)}</select>
        <select aria-label="State" value={f.state} onChange={set("state")} className={SEL}><option value="">All states</option>{Object.entries(STATE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        <input aria-label="HomeGenie ID" placeholder="HomeGenie ID" value={f.hg} onChange={set("hg")} className={SEL} />
        <input aria-label="Order number" placeholder="Order number" value={f.order} onChange={set("order")} className={SEL} />
      </div>
      {d && <p className="text-xs text-muted2">{d.note}</p>}
      {err ? <p className="text-sm text-danger">{err}</p> : !d ? <Skeleton className="h-40 rounded-2xl" /> : d.items.length === 0 ? <p className="text-sm text-muted2">No records.</p> : (
        <div className="-mx-5 overflow-x-auto sm:-mx-6">
          <table className="w-full min-w-[760px] text-sm" data-testid={`hg-commissions-${group}`}>
            <thead><tr className="text-left text-xs uppercase tracking-wide text-muted2">
              <th className="px-5 py-2 sm:px-6">Order</th><th className="px-3 py-2">Type</th><th className="px-3 py-2">HomeGenie</th><th className="px-3 py-2">Basis</th>
              <th className="px-3 py-2">Amount</th><th className="px-3 py-2">State</th><th className="px-5 py-2 sm:px-6">By product</th></tr></thead>
            <tbody>{d.items.map((r) => (
              <tr key={r.id} className="border-t border-brand-50 align-top">
                <td className="px-5 py-2.5 font-mono sm:px-6">{r.order_number}<div className="text-[11px] text-muted2">{(r.created_at || "").slice(0, 10)}</div></td>
                <td className="px-3 py-2.5">{r.label}</td>
                <td className="px-3 py-2.5">{r.homegenie.name || "—"}<div className="font-mono text-[11px] text-muted2">{r.homegenie.id}{r.homegenie.active_now ? "" : " · not active now"}</div></td>
                <td className="px-3 py-2.5 text-muted2">{r.percent != null && r.base_paise != null ? `${r.percent}% of ${rupees(r.base_paise)}` : "—"}</td>
                <td className="px-3 py-2.5 tabular-nums">{rupees(r.amount_paise)}{r.reversed_paise > 0 && <div className="text-[11px] text-danger">−{rupees(r.reversed_paise)}</div>}</td>
                <td className="px-3 py-2.5"><span className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${STATE_TONE[r.state] || ""}`}>{STATE_LABEL[r.state] || r.state}</span></td>
                <td className="px-5 py-2.5 text-xs sm:px-6">{(r.lines || []).length === 0 ? "—" : r.lines.map((ln, i) => (
                  <div key={i} className="flex justify-between gap-3"><span className="truncate">{ln.name} × {ln.quantity}</span><span className="tabular-nums">{rupees(ln.amount_paise)}</span></div>))}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      )}
      {d && <Pager page={page} pages={d.pages} total={d.total} onPage={setPage} t={t} />}
    </div>
  );
}

function Winners() {
  const { t } = useI18n();
  const [hg, setHg] = useState("");
  const [page, setPage] = useState(1);
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    setD(null);
    const h = setTimeout(() => API.get("/admin/homegenie/winners", { params: { page, ...(hg ? { hg } : {}) } }).then(({ data }) => setD(data)).catch((e) => setErr(apiError(e))), 250);
    return () => clearTimeout(h);
  }, [hg, page]);
  return (
    <div className="space-y-3">
      <input aria-label="HomeGenie ID" placeholder="HomeGenie ID" value={hg} onChange={(e) => { setHg(e.target.value); setPage(1); }} className={`${SEL} sm:max-w-xs`} />
      {d && <p className="text-xs text-muted2">{d.rule}</p>}
      {err ? <p className="text-sm text-danger">{err}</p> : !d ? <Skeleton className="h-32 rounded-2xl" /> : d.items.length === 0 ? <p className="text-sm text-muted2">No referral winners yet.</p> : (
        <div className="-mx-5 overflow-x-auto sm:-mx-6">
          <table className="w-full min-w-[620px] text-sm" data-testid="hg-winners">
            <thead><tr className="text-left text-xs uppercase tracking-wide text-muted2"><th className="px-5 py-2 sm:px-6">Customer</th><th className="px-3 py-2">HomeGenie</th><th className="px-3 py-2">Decided by order</th><th className="px-5 py-2 sm:px-6">Since</th></tr></thead>
            <tbody>{d.items.map((w, i) => (
              <tr key={i} className="border-t border-brand-50">
                <td className="px-5 py-2.5 sm:px-6">{w.customer.name || "—"} <span className="font-mono text-[11px] text-muted2">{w.customer.id}</span></td>
                <td className="px-3 py-2.5">{w.homegenie.name || "—"} <span className="font-mono text-[11px] text-muted2">{w.homegenie.id}{w.homegenie.active_now ? "" : " · not active now"}</span></td>
                <td className="px-3 py-2.5 font-mono">{w.order_number}</td>
                <td className="px-5 py-2.5 text-muted2 sm:px-6">{(w.won_at || "").slice(0, 10)}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      )}
      {d && <Pager page={page} pages={d.pages} total={d.total} onPage={setPage} t={t} />}
    </div>
  );
}

const KIND_LABEL = { legacy_team: "Team rule (retired)", legacy_inviter: "Inviter referral (v1, retired)", legacy_direct_v1: "Direct sale (v1)",
  current_30pct_benefit: "30% direct-purchase benefit (current)", current_10pct_link: "10% product-link commission (current)" };

function Legacy() {
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => { API.get("/admin/homegenie/legacy-inventory").then(({ data }) => setD(data)).catch((e) => setErr(apiError(e))); }, []);
  if (err) return <p className="text-sm text-danger">{err}</p>;
  if (!d) return <Skeleton className="h-40 rounded-2xl" />;
  return (
    <div className="space-y-4 text-sm" data-testid="hg-legacy">
      <div className="-mx-5 overflow-x-auto sm:-mx-6">
        <table className="w-full min-w-[720px]">
          <thead><tr className="text-left text-xs uppercase tracking-wide text-muted2"><th className="px-5 py-2 sm:px-6">Records</th><th className="px-3 py-2">Count</th><th className="px-3 py-2">Credited</th>
            <th className="px-3 py-2">Reversed</th><th className="px-3 py-2">Released (net)</th><th className="px-3 py-2">Pending (net)</th><th className="px-5 py-2 sm:px-6">Held (net)</th></tr></thead>
          <tbody>{Object.entries(d.commissions).map(([k, b]) => (
            <tr key={k} className="border-t border-brand-50">
              <td className="px-5 py-2.5 sm:px-6">{KIND_LABEL[k] || k}</td><td className="px-3 py-2.5 tabular-nums">{b.records}</td>
              <td className="px-3 py-2.5 tabular-nums">{rupees(b.amount_paise)}</td><td className="px-3 py-2.5 tabular-nums">{rupees(b.reversed_paise)}</td>
              <td className="px-3 py-2.5 tabular-nums">{rupees(b.released_net_paise)}</td><td className="px-3 py-2.5 tabular-nums">{rupees(b.pending_net_paise)}</td>
              <td className="px-5 py-2.5 tabular-nums sm:px-6">{rupees(b.held_net_paise)}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="hg-tile rounded-xl p-3"><div className="text-xs text-muted2">Paid withdrawals (all members)</div>
          <div className="font-semibold">{d.actual_payments.paid_withdrawals} · {rupees(d.actual_payments.paid_withdrawals_paise)}</div><div className="text-xs text-muted2">{d.actual_payments.note}</div></div>
        <div className="hg-tile rounded-xl p-3"><div className="text-xs text-muted2">Retired invitation structure (kept, drives nothing)</div>
          <div className="font-semibold">{d.invitation_structure.referral_relationships} links · {d.invitation_structure.accounts_with_inviter_link} accounts · {d.invitation_structure.admin_referral_codes} codes</div>
          <div className="text-xs text-muted2">{d.invitation_structure.note}</div></div>
      </div>
      <div className="hg-tile rounded-xl p-3">
        <div className="text-xs text-muted2">Still payable from retired rules (owner decision OD-LEG-01)</div>
        <div className="font-semibold">Inviter pending {rupees(d.still_payable_from_retired_rules_paise.legacy_inviter_pending)} · v1 direct pending {rupees(d.still_payable_from_retired_rules_paise.legacy_direct_v1_pending)} · team held {rupees(d.still_payable_from_retired_rules_paise.legacy_team_held)}</div>
        <div className="text-xs text-muted2">{d.still_payable_from_retired_rules_paise.note}</div>
      </div>
      <p className="text-xs font-medium text-ink">{d.deletion}</p>
    </div>
  );
}

export default function AdminHomeGenie() {
  const { user } = useAuth();
  const finance = can(user, "finance");
  if (!can(user, "hgEarnings")) return <p className="text-sm text-muted2">HomeGenie earnings are visible to super admins, admins and accounts admins.</p>;
  return (
    <div className="space-y-5" data-testid="admin-homegenie">
      <PageHeader title="HomeGenie earnings" subtitle="Read-only. 30% benefit and 10% product-link commission are separate records; nothing can be changed here." icon={Coins} />
      <SectionCard>
        <Tabs defaultValue="current">
          <TabsList className="flex-wrap">
            <TabsTrigger value="current" data-testid="hg-tab-current">Current commissions</TabsTrigger>
            <TabsTrigger value="winners" data-testid="hg-tab-winners">Referral winners</TabsTrigger>
            <TabsTrigger value="legacy" data-testid="hg-tab-legacy">Earlier-rule records</TabsTrigger>
            {finance && <TabsTrigger value="inventory" data-testid="hg-tab-inventory">Legacy reconciliation</TabsTrigger>}
          </TabsList>
          <TabsContent value="current" className="pt-4"><Commissions group="current" /></TabsContent>
          <TabsContent value="winners" className="pt-4"><Winners /></TabsContent>
          <TabsContent value="legacy" className="pt-4"><Commissions group="legacy" /></TabsContent>
          {finance && <TabsContent value="inventory" className="pt-4"><Legacy /></TabsContent>}
        </Tabs>
      </SectionCard>
    </div>
  );
}
