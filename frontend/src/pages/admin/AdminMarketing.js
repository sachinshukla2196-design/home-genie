import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { BarChart3, Eye, Loader2, Megaphone, Pencil, Plus, Ticket } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { ImageInput } from "@/components/vendor/ImageInput";
import { API, apiError } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";

/** Programme 08 (Workstream A): Admin Marketing Studio. Campaigns (banner, promotional message, coupon) are drafted, previewed,
 *  approved by a DIFFERENT administrator (a finance role when there is a coupon), then published, paused or ended with a reason.
 *  Every action is enforced and audited by the server (backend/marketing_studio.py); buttons a role cannot use are not offered. */
const PILLARS = ["Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"];
const AUDIENCE = { all: "All customers", new_customers: "First order only", returning_customers: "Customers who ordered before" };
const TONE = { live: "bg-hg-success/15 text-hg-success", scheduled: "bg-hg-gold/15 text-hg-gold", expired: "bg-danger/10 text-danger",
  draft: "bg-brand-50 text-ink", in_review: "bg-hg-violet/10 text-hg-violet", approved: "bg-hg-gold/15 text-ink", paused: "bg-brand-50 text-muted2",
  ended: "bg-brand-50 text-muted2" };
const SELECT = "h-11 w-full rounded-xl bg-white px-3 text-sm text-ink ring-1 ring-brand-100 dark:bg-white/5 dark:ring-white/15";
const AUTHOR = ["super_admin", "admin"];
const toLocal = (iso) => (iso ? new Date(iso).toLocaleString("sv-SE", { timeZone: "Asia/Kolkata" }).slice(0, 16).replace(" ", "T") : "");
const fromLocal = (v) => (v ? `${v}:00+05:30` : null);
const rs = (paise) => `₹${(Number(paise || 0) / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
const toPaise = (v) => Math.round(Number(v || 0) * 100);
const ist = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) : "—");

export default function AdminMarketing() {
  const { user } = useAuth();
  const [d, setD] = useState(null);
  const [edit, setEdit] = useState(null);
  const [view, setView] = useState(null);
  const [attr, setAttr] = useState(null);
  const load = useCallback(() => API.get("/admin/marketing/campaigns").then(({ data }) => setD(data)).catch((e) => toast.error(apiError(e))), []);
  useEffect(() => { load(); API.get("/admin/marketing/attribution").then(({ data }) => setAttr(data)).catch(() => {}); }, [load]);
  if (!d) return <Loader2 className="animate-spin text-muted2" />;
  const canAuthor = AUTHOR.includes(user?.role);
  return (
    <div className="space-y-5" data-testid="admin-marketing">
      <PageHeader title="Marketing studio" subtitle="Campaigns, banners, offers and coupons. Approval by a second administrator before anything is published." icon={Megaphone}
        actions={canAuthor && <Button className="hg-btn h-11 rounded-full px-5" onClick={() => setEdit({})} data-testid="mk-new"><Plus size={16} className="mr-1" /> New campaign</Button>} />
      {!canAuthor && <p className="hg-card p-4 text-sm text-ink" data-testid="mk-readonly">Your role can view campaigns, previews and reports{user?.role === "accounts_admin" ? ", and approve campaigns that carry a coupon" : ""}. Creating and publishing is for super admins and admins.</p>}
      <p className="rounded-xl bg-hg-gold/10 p-3 text-sm text-ink" data-testid="mk-redemption-note"><Ticket size={14} className="mr-1 inline" />{d.redemption_note}</p>
      <SectionCard title="Campaigns" testid="mk-list">
        {!d.campaigns.length && <p className="text-sm text-muted2" data-testid="mk-empty">No campaigns yet.</p>}
        <div className="divide-y divide-brand-50">
          {d.campaigns.map((c) => (
            <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-3" data-testid={`mk-row-${c.id}`}>
              <div className="min-w-0">
                <div className="flex items-center gap-2"><span className="truncate font-medium text-ink">{c.name}</span>
                  <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${TONE[c.state] || ""}`} data-testid={`mk-state-${c.id}`}>{c.state.replace("_", " ")}</span></div>
                <div className="text-xs text-muted2">{ist(c.starts_at)} → {ist(c.ends_at)} · {AUDIENCE[c.audience]}{c.coupon ? ` · coupon ${c.coupon.code}` : ""} · v{c.version}</div>
              </div>
              <div className="flex gap-2">
                {canAuthor && c.status === "draft" && <Button size="sm" variant="outline" onClick={() => setEdit(c)} data-testid={`mk-edit-${c.id}`}><Pencil size={14} /></Button>}
                <Button size="sm" variant="outline" onClick={() => setView(c.id)} data-testid={`mk-open-${c.id}`}><Eye size={14} className="mr-1" /> Open</Button>
              </div>
            </div>
          ))}
        </div>
      </SectionCard>
      {attr && (
        <SectionCard title="HomeGenie link attribution" testid="mk-attribution">
          <p className="text-sm text-ink">{attr.public.text}</p>
          <p className="mt-1 text-xs text-muted2">{attr.change_note}</p>
          <p className="mt-2 text-xs text-muted2">{attr.active_links} active product links · {attr.active_attributions} customers inside their {attr.policy?.window_days} days · {attr.attributed_orders} orders attributed to a HomeGenie</p>
        </SectionCard>
      )}
      {edit && <Editor initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); load(); }} />}
      {view && <Detail id={view} me={user} onClose={() => { setView(null); load(); }} onEdit={(c) => { setView(null); setEdit(c); }} />}
    </div>
  );
}

function blank() {
  const now = new Date();
  const start = new Date(now.getTime() + 3600e3).toISOString();
  const end = new Date(now.getTime() + 8 * 86400e3).toISOString();
  return { name: "", summary: "", starts_at: start, ends_at: end, audience: "all", categories: [], product_ids: [], min_order_paise: 0,
    banner: null, message: null, coupon: null, terms: { refund_rule: "", cancellation_rule: "" } };
}

function Editor({ initial, onClose, onSaved }) {
  const [f, setF] = useState(() => ({ ...blank(), ...initial }));
  const [saving, setSaving] = useState(false);
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));
  const sub = (k, kk, v) => setF((x) => ({ ...x, [k]: { ...(x[k] || {}), [kk]: v } }));
  const save = async () => {
    setSaving(true);
    const body = { name: f.name, summary: f.summary, starts_at: f.starts_at, ends_at: f.ends_at, audience: f.audience, categories: f.categories,
      product_ids: f.product_ids, min_order_paise: f.min_order_paise, banner: f.banner, message: f.message, coupon: f.coupon, terms: f.terms };
    try {
      if (f.id) await API.put(`/admin/marketing/campaigns/${f.id}`, body); else await API.post("/admin/marketing/campaigns", body);
      toast.success("Saved as a draft. Submit it for approval when ready."); onSaved();
    } catch (e) { toast.error(apiError(e)); } finally { setSaving(false); }
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto" data-testid="mk-editor">
        <DialogHeader><DialogTitle>{f.id ? "Edit draft" : "New campaign"}</DialogTitle>
          <DialogDescription>Dates are India time. Everything here is checked again by the server.</DialogDescription></DialogHeader>
        <div className="space-y-3">
          <L label="Name"><Input value={f.name} onChange={(e) => set("name", e.target.value)} data-testid="mk-f-name" /></L>
          <L label="Internal summary"><Input value={f.summary} onChange={(e) => set("summary", e.target.value)} /></L>
          <div className="grid gap-3 sm:grid-cols-2">
            <L label="Starts"><Input type="datetime-local" value={toLocal(f.starts_at)} onChange={(e) => set("starts_at", fromLocal(e.target.value))} data-testid="mk-f-start" /></L>
            <L label="Ends"><Input type="datetime-local" value={toLocal(f.ends_at)} onChange={(e) => set("ends_at", fromLocal(e.target.value))} data-testid="mk-f-end" /></L>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <L label="Who is eligible"><select className={SELECT} value={f.audience} onChange={(e) => set("audience", e.target.value)} data-testid="mk-f-audience">
              {Object.entries(AUDIENCE).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></L>
            <L label="Minimum order (₹, 0 = none)"><Input type="number" min="0" value={f.min_order_paise / 100} onChange={(e) => set("min_order_paise", toPaise(e.target.value))} data-testid="mk-f-min" /></L>
          </div>
          <fieldset className="text-sm"><legend className="font-medium text-ink">Categories (none = all)</legend>
            <div className="mt-1 flex flex-wrap gap-2">{PILLARS.map((c) => (
              <label key={c} className="flex items-center gap-1.5 rounded-full px-3 py-1.5 ring-1 ring-brand-100">
                <input type="checkbox" checked={f.categories.includes(c)} onChange={(e) => set("categories", e.target.checked ? [...f.categories, c] : f.categories.filter((x) => x !== c))} /> {c}</label>))}</div>
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            <L label="Refund rule (shown to customers)"><textarea className={`${SELECT} h-20 py-2`} value={f.terms.refund_rule} onChange={(e) => sub("terms", "refund_rule", e.target.value)} data-testid="mk-f-refund" /></L>
            <L label="Cancellation rule (shown to customers)"><textarea className={`${SELECT} h-20 py-2`} value={f.terms.cancellation_rule} onChange={(e) => sub("terms", "cancellation_rule", e.target.value)} data-testid="mk-f-cancel" /></L>
          </div>

          <Toggle label="Banner on the shop home" on={!!f.banner} onChange={(v) => set("banner", v ? { title: "", subtitle: "", image_desktop: "", image_mobile: "", alt: "", link: "" } : null)} testid="mk-f-banner-on" />
          {f.banner && (
            <div className="space-y-3 rounded-xl p-3 ring-1 ring-brand-100">
              <L label="Title"><Input value={f.banner.title} onChange={(e) => sub("banner", "title", e.target.value)} data-testid="mk-f-btitle" /></L>
              <L label="Subtitle"><Input value={f.banner.subtitle} onChange={(e) => sub("banner", "subtitle", e.target.value)} /></L>
              <div className="text-sm"><div className="font-medium text-ink">Desktop image</div><ImageInput admin kind="merchandising" value={f.banner.image_desktop ? [f.banner.image_desktop] : []} max={1} onChange={(v) => sub("banner", "image_desktop", v[0] || "")} testid="mk-img-d" /></div>
              <div className="text-sm"><div className="font-medium text-ink">Mobile image (optional)</div><ImageInput admin kind="merchandising" value={f.banner.image_mobile ? [f.banner.image_mobile] : []} max={1} onChange={(v) => sub("banner", "image_mobile", v[0] || "")} testid="mk-img-m" /></div>
              <L label="Image description (for screen readers)"><Input value={f.banner.alt} onChange={(e) => sub("banner", "alt", e.target.value)} data-testid="mk-f-alt" /></L>
              <L label="Opens page (starts with /)"><Input value={f.banner.link} onChange={(e) => sub("banner", "link", e.target.value)} placeholder="/app/products?category=Sarees" data-testid="mk-f-link" /></L>
            </div>
          )}
          <Toggle label="Promotional message (only customers who opted in see it, in their Offers inbox)" on={!!f.message} onChange={(v) => set("message", v ? { title: "", body: "" } : null)} testid="mk-f-msg-on" />
          {f.message && (
            <div className="space-y-3 rounded-xl p-3 ring-1 ring-brand-100">
              <L label="Title"><Input value={f.message.title} onChange={(e) => sub("message", "title", e.target.value)} data-testid="mk-f-mtitle" /></L>
              <L label="Message"><textarea className={`${SELECT} h-20 py-2`} value={f.message.body} onChange={(e) => sub("message", "body", e.target.value)} data-testid="mk-f-mbody" /></L>
            </div>
          )}
          <Toggle label="Coupon (configuration only; needs finance approval)" on={!!f.coupon} onChange={(v) => set("coupon", v ? { code: "", kind: "percent", percent: 10, flat_paise: null, max_discount_paise: 10000, total_limit: 100, per_customer_limit: 1, stackable: false, single_use: false } : null)} testid="mk-f-coupon-on" />
          {f.coupon && (
            <div className="grid gap-3 rounded-xl p-3 ring-1 ring-brand-100 sm:grid-cols-2">
              <p className="text-xs text-muted2 sm:col-span-2" data-testid="mk-f-coupon-note">Customers cannot use coupons at checkout yet (OD-P08-02). You can set one up, preview it and have it approved; it will not change any order until checkout is switched on.</p>
              <L label="Code"><Input value={f.coupon.code} onChange={(e) => sub("coupon", "code", e.target.value.toUpperCase())} data-testid="mk-f-code" /></L>
              <L label="Type"><select className={SELECT} value={f.coupon.kind} onChange={(e) => setF((x) => ({ ...x, coupon: { ...x.coupon, kind: e.target.value, percent: e.target.value === "percent" ? 10 : null, flat_paise: e.target.value === "flat" ? 10000 : null, max_discount_paise: e.target.value === "percent" ? 10000 : null } }))}>
                <option value="percent">Percentage off</option><option value="flat">Amount off</option></select></L>
              {f.coupon.kind === "percent" ? <>
                <L label="Percentage (1–90)"><Input type="number" value={f.coupon.percent ?? ""} onChange={(e) => sub("coupon", "percent", Number(e.target.value))} /></L>
                <L label="Maximum discount (₹)"><Input type="number" value={(f.coupon.max_discount_paise || 0) / 100} onChange={(e) => sub("coupon", "max_discount_paise", toPaise(e.target.value))} /></L>
              </> : <L label="Amount off (₹)"><Input type="number" value={(f.coupon.flat_paise || 0) / 100} onChange={(e) => sub("coupon", "flat_paise", toPaise(e.target.value))} /></L>}
              <label className="flex items-center gap-2 text-sm sm:col-span-2"><input type="checkbox" checked={!!f.coupon.single_use} onChange={(e) => setF((x) => ({ ...x, coupon: { ...x.coupon, single_use: e.target.checked, ...(e.target.checked ? { per_customer_limit: 1 } : {}) } }))} data-testid="mk-f-single-use" /> Single use: each customer can use it once</label>
              <L label="Total uses"><Input type="number" min="1" value={f.coupon.total_limit} onChange={(e) => sub("coupon", "total_limit", Number(e.target.value))} data-testid="mk-f-total" /></L>
              <L label="Uses per customer"><Input type="number" min="1" disabled={!!f.coupon.single_use} value={f.coupon.per_customer_limit} onChange={(e) => sub("coupon", "per_customer_limit", Number(e.target.value))} data-testid="mk-f-per-customer" /></L>
              <label className="flex items-center gap-2 text-sm sm:col-span-2"><input type="checkbox" checked={f.coupon.stackable} onChange={(e) => sub("coupon", "stackable", e.target.checked)} /> Allow combining with other coupons that also allow it</label>
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button className="hg-btn" disabled={saving} onClick={save} data-testid="mk-f-save">{saving && <Loader2 size={14} className="mr-1 animate-spin" />}Save draft</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function L({ label, children }) {
  return <label className="block space-y-1 text-sm"><span className="font-medium text-ink">{label}</span>{children}</label>;
}

function Toggle({ label, on, onChange, testid }) {
  return <label className="flex items-center gap-2 text-sm font-medium text-ink"><input type="checkbox" checked={on} onChange={(e) => onChange(e.target.checked)} data-testid={testid} /> {label}</label>;
}

const NEEDS_REASON = { reject: "Why is it sent back?", pause: "Why pause it?", end: "Why end it?" };

function Detail({ id, me, onClose, onEdit }) {
  const [pv, setPv] = useState(null);
  const [perf, setPerf] = useState(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState("");
  const [quote, setQuote] = useState(null);
  const load = useCallback(() => {
    API.get(`/admin/marketing/campaigns/${id}/preview`).then(({ data }) => setPv(data)).catch((e) => toast.error(apiError(e)));
    API.get(`/admin/marketing/campaigns/${id}/performance`).then(({ data }) => setPerf(data)).catch(() => {});
  }, [id]);
  useEffect(() => { load(); }, [load]);
  const [shareReason, setShareReason] = useState("");
  if (!pv) return null;
  const c = pv.campaign;
  const author = AUTHOR.includes(me?.role);
  const reviewer = (c.coupon ? ["super_admin", "accounts_admin"] : AUTHOR).includes(me?.role);
  const isMaker = [c.created_by, c.submitted_by, c.updated_by].includes(me?.id);
  const actions = [
    author && c.status === "draft" && "submit",
    reviewer && !isMaker && c.status === "in_review" && "approve",
    reviewer && !isMaker && c.status === "in_review" && "reject",
    author && ["in_review", "approved"].includes(c.status) && "withdraw",
    author && c.status === "approved" && "publish",
    author && c.status === "published" && "pause",
    author && c.status === "paused" && "resume",
    author && ["approved", "published", "paused"].includes(c.status) && "end",
  ].filter(Boolean);
  const act = async (a) => {
    setBusy(a);
    try { await API.post(`/admin/marketing/campaigns/${id}/action`, { action: a, version: c.version, reason: reason || undefined }); toast.success(`Done: ${a}.`); setReason(""); load(); }
    catch (e) { toast.error(apiError(e)); } finally { setBusy(""); }
  };
  const canShareSwitch = AUTHOR.includes(me?.role);
  const setSharing = async (enabled) => {
    setBusy("sharing");
    try {
      await API.post(`/admin/marketing/campaigns/${id}/sharing`, { enabled, version: c.version, reason: shareReason || undefined });
      toast.success(enabled ? "HomeGenies can now share this campaign." : "HomeGenies can no longer share this campaign.");
      setShareReason(""); load();
    } catch (e) { toast.error(apiError(e)); } finally { setBusy(""); }
  };
  const tryCoupon = async () => {
    try {
      const { data } = await API.get("/catalog/search", { params: { page_size: 2, category: c.categories?.[0] || undefined } });
      const items = (data.items || []).slice(0, 2).map((p) => ({ product_id: p.id, quantity: 1 }));
      if (!items.length) { toast.info("There is no product on sale to try the coupon with."); return; }
      setQuote((await API.post(`/admin/marketing/campaigns/${id}/preview-quote`, { items, first_order: true })).data);
    } catch (e) { toast.error(apiError(e)); }
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto" data-testid="mk-detail">
        <DialogHeader><DialogTitle>{c.name}</DialogTitle>
          <DialogDescription>Status: {c.state.replace("_", " ")} · version {c.version}{c.approved_by ? " · approved" : ""}{c.needs_finance_approval ? " · coupon: finance approval required" : ""}</DialogDescription></DialogHeader>
        <div className="space-y-4 text-sm">
          <section aria-label="Preview" className="space-y-2" data-testid="mk-preview">
            <h3 className="font-semibold text-ink">Customer preview</h3>
            {pv.banner && <div className="relative overflow-hidden rounded-2xl">
              <img src={pv.banner.image_desktop} alt={pv.banner.alt} className="h-36 w-full object-cover" />
              <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/55 to-transparent p-3 text-white"><div className="font-display font-semibold">{pv.banner.title}</div><div className="text-xs">{pv.banner.subtitle}</div></div></div>}
            {pv.message && <div className="rounded-xl bg-brand-50/60 p-3"><div className="font-semibold">{pv.message.title}</div><div>{pv.message.body}</div><div className="mt-1 text-xs text-muted2">{pv.message_audience}</div></div>}
            <p><span className="font-medium">Eligibility:</span> {pv.eligibility_text}</p>
            {pv.coupon_terms && <p><span className="font-medium">Coupon:</span> {pv.coupon_terms}</p>}
            <p><span className="font-medium">Refunds:</span> {pv.terms.refund_rule}</p>
            <p><span className="font-medium">Cancellation:</span> {pv.terms.cancellation_rule}</p>
            {c.coupon && <Button size="sm" variant="outline" onClick={tryCoupon} data-testid="mk-try-coupon">Try the coupon on a sample cart</Button>}
            {quote && <div className="rounded-xl p-3 ring-1 ring-brand-100" data-testid="mk-quote">
              Cart {rs(quote.items_total_paise)} → discount {rs(quote.discount_paise)} → pays {rs(quote.final_paise)}
              {quote.coupons.map((q) => <div key={q.code} className="text-xs text-muted2">{q.code}: {q.eligible ? "eligible" : q.reason_text}</div>)}
              <div className="text-xs text-muted2">{quote.note}</div></div>}
          </section>
          {perf && <section aria-label="Performance" data-testid="mk-performance">
            <h3 className="mb-1 flex items-center gap-1 font-semibold text-ink"><BarChart3 size={14} /> Performance</h3>
            <table className="w-full text-left text-xs"><tbody>
              {perf.metrics.map((m) => <tr key={m.key} className="border-t border-brand-50 align-top" data-testid={`mk-metric-${m.key}`}>
                <td className="py-1.5 pr-2 font-medium text-ink">{m.label}</td>
                <td className="py-1.5 pr-2 tabular-nums">{m.value === null ? "Not available" : m.key.endsWith("_paise") ? rs(m.value) : m.value}</td>
                <td className="py-1.5 pr-2"><span className="rounded bg-brand-50 px-1.5 py-0.5">{m.quality}</span></td>
                <td className="py-1.5 text-muted2">{m.note}</td></tr>)}
            </tbody></table>
          </section>}
          <section aria-label="Actions" className="space-y-2">
            {actions.some((a) => NEEDS_REASON[a]) && <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (needed to send back, pause or end)" data-testid="mk-reason" />}
            <div className="flex flex-wrap gap-2">
              {author && c.status === "draft" && <Button size="sm" variant="outline" onClick={() => onEdit(c)}>Edit</Button>}
              {actions.map((a) => <Button key={a} size="sm" className={a === "end" || a === "reject" ? "" : "hg-btn"} variant={a === "end" || a === "reject" ? "outline" : "default"}
                disabled={!!busy || (NEEDS_REASON[a] && reason.trim().length < 10)} onClick={() => act(a)} data-testid={`mk-act-${a}`}>{busy === a && <Loader2 size={12} className="mr-1 animate-spin" />}{a[0].toUpperCase() + a.slice(1)}</Button>)}
            </div>
            {c.status === "in_review" && isMaker && <p className="text-xs text-muted2" data-testid="mk-maker-note">You created, edited or submitted this campaign, so a different administrator must review it.</p>}
            {c.status === "in_review" && !reviewer && !isMaker && <p className="text-xs text-muted2">{c.coupon ? "A super admin or accounts admin must approve a campaign with a coupon." : "A super admin or admin must approve it."}</p>}
          </section>
          {c.funding && <p className="rounded-xl bg-hg-gold/10 p-3 text-xs text-ink" data-testid="mk-funding"><span className="font-semibold">Funding:</span> {c.funding.note} HomeGenie commission will be worked out on the price before the discount (founder direction).</p>}
          <section aria-label="HomeGenie sharing" className="space-y-2" data-testid="mk-sharing">
            <h3 className="font-semibold text-ink">HomeGenie sharing</h3>
            <p className="text-xs text-muted2" data-testid="mk-sharing-state">{c.homegenie_sharing ? "Active HomeGenies can share this campaign while it is live." : "HomeGenies cannot share this campaign."}{" "}
              {c.coupon ? "A campaign with a coupon cannot be shared while coupons cannot be used at checkout." : "Sharing can be allowed only after the campaign is published."}</p>
            {canShareSwitch && !c.homegenie_sharing && ["published", "paused"].includes(c.status) && !c.coupon && <div className="flex flex-wrap gap-2">
              <Input value={shareReason} onChange={(e) => setShareReason(e.target.value)} placeholder="Why HomeGenies may share it (at least 10 characters)" aria-label="Reason for allowing sharing" className="min-w-0 flex-1" data-testid="mk-share-reason" />
              <Button size="sm" className="hg-btn" disabled={!!busy || shareReason.trim().length < 10} onClick={() => setSharing(true)} data-testid="mk-share-allow">Allow sharing</Button></div>}
            {canShareSwitch && c.homegenie_sharing && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => setSharing(false)} data-testid="mk-share-stop">Stop sharing</Button>}
          </section>
          <section aria-label="History"><h3 className="font-semibold text-ink">History</h3>
            <ul className="mt-1 space-y-0.5 text-xs text-muted2">{(c.history || []).map((h, i) => <li key={i}>{ist(h.at)} · {h.action} (v{h.version}){h.reason ? ` — ${h.reason}` : ""}</li>)}</ul></section>
        </div>
      </DialogContent>
    </Dialog>
  );
}
