import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Gift, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { useAuth } from "@/context/AuthContext";
import { API, apiError } from "@/lib/api";

/**
 * Reward catalogue and redemptions (backend/rewards.py). The server enforces every rule; this page only offers what the role may do:
 *  - super admin / admin create and edit items (draft | planned | unavailable);
 *  - super admin / accounts admin make an item AVAILABLE (not the admin who last edited it), approve, reject and mark handed over
 *    (a different admin than the approver, with a hand-over reference);
 *  - only a super admin opens or closes redemption, with a reason. It is closed by default: reward tax treatment and the
 *    hand-over process are open owner / tax-adviser decisions.
 * Members are identified by their HomeGenie ID only.
 */
const EDIT = ["super_admin", "admin"];
const FINANCE = ["super_admin", "accounts_admin"];
const BLANK = { name: "", name_hi: "", description: "", image: "", image_alt: "", category: "", points_required: "", stock: "", fulfilment_note: "", status: "draft" };
const TONE = { draft: "bg-brand-50 text-muted2", planned: "bg-hg-gold/15 text-hg-gold", available: "bg-hg-success/15 text-hg-success", unavailable: "bg-danger/10 text-danger" };

export default function AdminRewards() {
  const { user } = useAuth();
  const role = user?.role;
  const [d, setD] = useState(null);
  const [reds, setReds] = useState(null);
  const [form, setForm] = useState(null);        // {…item} being created / edited
  const [busy, setBusy] = useState(false);
  const [switchReason, setSwitchReason] = useState("");
  const load = useCallback(() => {
    API.get("/admin/rewards/items").then(({ data }) => setD(data)).catch((e) => { toast.error(apiError(e)); setD({ items: [] }); });
    API.get("/admin/rewards/redemptions").then(({ data }) => setReds(data.items || [])).catch(() => setReds([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  const save = async () => {
    setBusy(true);
    try {
      const body = { ...form, points_required: Number(form.points_required), stock: Number(form.stock) };
      if (form.id) await API.put(`/admin/rewards/items/${form.id}`, body);
      else await API.post("/admin/rewards/items", body);
      toast.success("Saved"); setForm(null); load();
    } catch (e) { toast.error(apiError(e)); } finally { setBusy(false); }
  };
  const flip = async () => {
    try { await API.post("/admin/rewards/redemption-switch", { enabled: !d.redemption_enabled, reason: switchReason }); toast.success("Updated"); setSwitchReason(""); load(); }
    catch (e) { toast.error(apiError(e)); }
  };
  const act = async (rid, action) => {
    let extra = {};
    if (action === "reject") {
      const reason = window.prompt("Reason for not approving (at least 10 characters; the member sees it):");
      if (!reason) return;
      extra = { reason };
    }
    if (action === "fulfil") {
      const ref = window.prompt("Hand-over reference (delivery or receipt number):");
      if (!ref) return;
      extra = { fulfilment_reference: ref };
    }
    try { await API.post(`/admin/rewards/redemptions/${rid}/action`, { action, ...extra }); toast.success("Done"); load(); }
    catch (e) { toast.error(apiError(e)); }
  };
  const f = (k) => ({ value: form?.[k] ?? "", onChange: (e) => setForm((x) => ({ ...x, [k]: e.target.value })), id: `rw-${k}` });

  return (
    <div className="space-y-5" data-testid="admin-rewards">
      <PageHeader title="Rewards" subtitle="The reward catalogue HomeGenies see, and their reward requests." icon={Gift} />
      <SectionCard title="Redemption" testid="admin-rewards-switch">
        {!d ? <Loader2 className="animate-spin text-muted2" /> : (
          <div className="space-y-2 text-sm">
            <p className="font-medium text-ink" data-testid="admin-rewards-state">{d.redemption_enabled ? "Open: active HomeGenies can request available rewards." : "Closed: members can browse the catalogue but cannot request anything."}</p>
            <p className="text-xs text-muted2">The tax treatment of rewards and the hand-over process are open owner and tax-adviser decisions (OD-ALIGN-06). Keep redemption closed until they are approved.</p>
            {role === "super_admin" && (
              <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-0 flex-1"><Label htmlFor="rw-switch-reason">Reason (required, at least 10 characters)</Label>
                  <Input id="rw-switch-reason" value={switchReason} onChange={(e) => setSwitchReason(e.target.value)} /></div>
                <Button variant="outline" onClick={flip} disabled={switchReason.trim().length < 10} data-testid="admin-rewards-flip">{d.redemption_enabled ? "Close redemption" : "Open redemption"}</Button>
              </div>
            )}
          </div>
        )}
      </SectionCard>

      <SectionCard title="Catalogue" testid="admin-rewards-items"
        action={EDIT.includes(role) && !form ? <Button size="sm" onClick={() => setForm({ ...BLANK })} data-testid="admin-rewards-new">New reward</Button> : null}>
        {form && (
          <div className="mb-4 grid gap-3 rounded-2xl bg-brand-50/50 p-4 sm:grid-cols-2" data-testid="admin-rewards-form">
            <div><Label htmlFor="rw-name">Name</Label><Input {...f("name")} /></div>
            <div><Label htmlFor="rw-name_hi">Name in Hindi (optional)</Label><Input {...f("name_hi")} /></div>
            <div className="sm:col-span-2"><Label htmlFor="rw-description">Description</Label><Textarea {...f("description")} /></div>
            <div><Label htmlFor="rw-points_required">Points required</Label><Input type="number" min="1" {...f("points_required")} /></div>
            <div><Label htmlFor="rw-stock">Stock</Label><Input type="number" min="0" {...f("stock")} /></div>
            <div><Label htmlFor="rw-image">Image path (local /path or https)</Label><Input {...f("image")} /></div>
            <div><Label htmlFor="rw-image_alt">Image description</Label><Input {...f("image_alt")} /></div>
            <div className="sm:col-span-2"><Label htmlFor="rw-fulfilment_note">How it is handed over (shown to members; no promises you cannot keep)</Label><Textarea {...f("fulfilment_note")} /></div>
            <div><Label htmlFor="rw-status">Status</Label>
              <select {...f("status")} className="hg-tile h-10 w-full rounded-xl px-3 text-sm text-ink">
                {["draft", "planned", "unavailable", ...(form.id && FINANCE.includes(role) ? ["available"] : [])].map((s) => <option key={s} value={s}>{s}</option>)}
              </select></div>
            <div className="flex items-end gap-2">
              <Button onClick={save} disabled={busy} data-testid="admin-rewards-save">{busy && <Loader2 size={14} className="mr-1 animate-spin" />}Save</Button>
              <Button variant="outline" onClick={() => setForm(null)} disabled={busy}>Cancel</Button>
            </div>
          </div>
        )}
        {!d ? <Loader2 className="animate-spin text-muted2" /> : d.items.length === 0 ? <p className="text-sm text-muted2" data-testid="admin-rewards-empty">No rewards yet. Nothing is shown to members until a reward is planned or made available.</p> : (
          <ul className="space-y-2">
            {d.items.map((it) => (
              <li key={it.id} className="hg-tile flex flex-wrap items-center justify-between gap-2 p-3 text-sm" data-testid={`admin-reward-${it.id}`}>
                <span className="min-w-0"><span className="font-medium text-ink">{it.name}</span>
                  <span className={`ml-2 rounded-full px-2 py-0.5 text-xs ${TONE[it.status] || ""}`}>{it.status}</span>
                  {it.is_demo && <span className="ml-1 rounded-full bg-brand-50 px-2 py-0.5 text-xs text-muted2">demo</span>}
                  <span className="block text-xs text-muted2">{it.points_required} points · {it.stock_left ?? it.stock} of {it.stock} left · v{it.version}</span></span>
                {(EDIT.includes(role) || FINANCE.includes(role)) && <Button size="sm" variant="outline" onClick={() => setForm({ ...BLANK, ...it })}>Edit</Button>}
              </li>
            ))}
          </ul>
        )}
      </SectionCard>

      <SectionCard title="Reward requests" testid="admin-rewards-requests">
        {!reds ? <Loader2 className="animate-spin text-muted2" /> : reds.length === 0 ? <p className="text-sm text-muted2">No reward requests.</p> : (
          <ul className="space-y-2">
            {reds.map((r) => (
              <li key={r.id} className="hg-tile flex flex-wrap items-center justify-between gap-2 p-3 text-sm" data-testid={`admin-redemption-${r.id}`}>
                <span className="min-w-0"><span className="font-medium text-ink">{r.item_name}</span> <span className="font-mono text-xs text-muted2">{r.distributor_id}</span>
                  <span className="block text-xs text-muted2">{r.points} points · {r.status}{r.fulfilment_reference ? ` · ref ${r.fulfilment_reference}` : ""}{r.is_demo ? " · demo" : ""}</span></span>
                {FINANCE.includes(role) && (
                  <span className="flex gap-2">
                    {r.status === "requested" && <Button size="sm" onClick={() => act(r.id, "approve")}>Approve</Button>}
                    {r.status === "approved" && r.approved_by !== user?.id && <Button size="sm" onClick={() => act(r.id, "fulfil")}>Mark handed over</Button>}
                    {["requested", "approved"].includes(r.status) && <Button size="sm" variant="outline" onClick={() => act(r.id, "reject")}>Do not approve</Button>}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </SectionCard>
    </div>
  );
}
