import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Handshake, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { useAuth } from "@/context/AuthContext";
import { API, apiError } from "@/lib/api";

/**
 * Vendor promotion proposals (backend/vendor_promotions.py). A vendor proposes a discount and how much of it they fund; the terms are
 * frozen when sent. Finance (super admin / accounts admin) approves; admins may also reject or send back for changes. Every decision
 * needs a reason and is bound to the exact submitted terms, so an approved funding share can never be changed silently. An approved
 * proposal can become ONE Marketing Studio campaign draft that features the products: the discount itself is not applied at
 * checkout until the funding, settlement and GST decisions are approved (OD-P08-02).
 */
const DECIDE = ["super_admin", "accounts_admin"];
const REVIEW = ["super_admin", "accounts_admin", "admin"];
const rs = (p) => `₹${(Number(p || 0) / 100).toLocaleString("en-IN")}`;
const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "");
export const discountText = (d) => (!d ? "" : d.kind === "percent" ? `${d.percent}% off${d.max_discount_paise ? ` (up to ${rs(d.max_discount_paise)})` : ""}` : `${rs(d.flat_paise)} off`);

export default function AdminVendorPromotions() {
  const { user } = useAuth();
  const role = user?.role;
  const [d, setD] = useState(null);
  const load = useCallback(() => {
    API.get("/admin/vendor-promotions").then(({ data }) => setD(data)).catch((e) => { toast.error(apiError(e)); setD({ items: [] }); });
  }, []);
  useEffect(() => { load(); }, [load]);
  const decide = async (p, action) => {
    const reason = window.prompt(`Reason (at least 10 characters; the vendor sees it):`);
    if (!reason) return;
    try { await API.post(`/admin/vendor-promotions/${p.id}/decision`, { action, version: p.version, reason }); toast.success("Decision saved"); load(); }
    catch (e) { toast.error(apiError(e)); }
  };
  const campaign = async (p) => {
    try { const { data } = await API.post(`/admin/vendor-promotions/${p.id}/campaign`); toast.success(data.already ? "The campaign draft already exists" : "Campaign draft created in Marketing"); load(); }
    catch (e) { toast.error(apiError(e)); }
  };
  return (
    <div className="space-y-5" data-testid="admin-vendor-promotions">
      <PageHeader title="Vendor promotions" subtitle="Promotion proposals vendors have sent for review." icon={Handshake} />
      {d?.checkout_note && <p className="hg-card p-4 text-sm text-ink" role="note" data-testid="vp-checkout-note">{d.checkout_note}</p>}
      <SectionCard title="Proposals">
        {!d ? <Loader2 className="animate-spin text-muted2" /> : d.items.length === 0 ? <p className="text-sm text-muted2" data-testid="vp-empty">No proposals have been sent for review.</p> : (
          <ul className="space-y-3">
            {d.items.map((p) => (
              <li key={p.id} className="hg-tile space-y-1.5 p-4 text-sm" data-testid={`vp-${p.id}`} data-status={p.status}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-ink">{p.title} <span className="font-normal text-muted2">· {p.vendor_name}</span></span>
                  <span className="rounded-full bg-brand-50 px-2 py-0.5 text-xs text-ink">{p.status.replace("_", " ")} · v{p.version}</span>
                </div>
                {p.description && <p className="text-muted2">{p.description}</p>}
                <p className="text-ink">{discountText(p.discount)} · vendor funds <b>{p.vendor_funding_pct}%</b> of the discount · {p.scope === "category" ? `category ${p.category}` : `${(p.product_ids || []).length} product(s)`} · {day(p.starts_at)} – {day(p.ends_at)}</p>
                {p.funding_note && <p className="text-xs text-muted2">Funding note: {p.funding_note}</p>}
                {p.decision_reason && <p className="text-xs text-muted2">Decision: {p.decision_reason}</p>}
                {p.approved_terms_hash && <p className="font-mono text-[11px] text-muted2">approved terms {p.approved_terms_hash.slice(0, 12)}…</p>}
                <div className="flex flex-wrap gap-2 pt-1">
                  {p.status === "submitted" && DECIDE.includes(role) && <Button size="sm" onClick={() => decide(p, "approve")} data-testid={`vp-approve-${p.id}`}>Approve funding terms</Button>}
                  {p.status === "submitted" && REVIEW.includes(role) && <Button size="sm" variant="outline" onClick={() => decide(p, "request_changes")}>Ask for changes</Button>}
                  {p.status === "submitted" && REVIEW.includes(role) && <Button size="sm" variant="outline" onClick={() => decide(p, "reject")}>Reject</Button>}
                  {p.status === "approved" && REVIEW.includes(role) && (p.campaign_id
                    ? <span className="text-xs text-muted2">Campaign draft created (Marketing).</span>
                    : <Button size="sm" variant="outline" onClick={() => campaign(p)} data-testid={`vp-campaign-${p.id}`}>Create campaign draft</Button>)}
                </div>
              </li>
            ))}
          </ul>
        )}
      </SectionCard>
    </div>
  );
}
