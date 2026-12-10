import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Handshake, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { useI18n } from "@/context/I18nContext";
import { API, apiError } from "@/lib/api";
import { discountText } from "@/pages/admin/AdminVendorPromotions";

/**
 * A vendor's promotion proposals (backend/vendor_promotions.py; the owner only). The vendor sets the discount and the share of it
 * they fund; sending it for review freezes those terms. HOME GENIES finance decides. The discount is not applied at checkout until
 * the funding, settlement and GST decisions are approved (OD-P08-02); the page says so and never implies otherwise.
 */
const PILLARS = ["Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"];
const L = {
  en: { title: "Promotions", sub: "Propose a promotion for your products. HOME GENIES reviews the terms and how much of the discount you fund.",
    new: "New proposal", none: "You have not proposed a promotion yet.", name: "Title", desc: "Description (optional)", scope: "Applies to",
    products: "Some of my products", category: "One category", pick: "Choose your approved products", cat: "Category", kind: "Discount",
    pct: "Percent off", flat: "Amount off (₹)", max: "Largest discount per order (₹, optional)", fund: "Share of the discount you fund (%)",
    fundNote: "Funding note (optional)", start: "Starts", end: "Ends", save: "Save draft", cancel: "Cancel", submit: "Send for review",
    withdraw: "Withdraw", edit: "Edit", saved: "Saved", sent: "Sent for review. The terms are now fixed.", gone: "Withdrawn",
    funds: "you fund {p}% of the discount", decision: "HOME GENIES says" },
  hi: { title: "प्रचार", sub: "अपने उत्पादों के लिए प्रचार प्रस्तावित करें। होम जीनीज़ शर्तों और छूट में आपके हिस्से की समीक्षा करता है।",
    new: "नया प्रस्ताव", none: "आपने अभी कोई प्रचार प्रस्तावित नहीं किया है।", name: "शीर्षक", desc: "विवरण (वैकल्पिक)", scope: "किस पर लागू",
    products: "मेरे कुछ उत्पाद", category: "एक श्रेणी", pick: "अपने स्वीकृत उत्पाद चुनें", cat: "श्रेणी", kind: "छूट",
    pct: "प्रतिशत छूट", flat: "राशि छूट (₹)", max: "प्रति ऑर्डर अधिकतम छूट (₹, वैकल्पिक)", fund: "छूट में आपका हिस्सा (%)",
    fundNote: "फ़ंडिंग नोट (वैकल्पिक)", start: "शुरू", end: "समाप्त", save: "ड्राफ़्ट सहेजें", cancel: "रद्द करें", submit: "समीक्षा के लिए भेजें",
    withdraw: "वापस लें", edit: "बदलें", saved: "सहेजा गया", sent: "समीक्षा के लिए भेजा गया। अब शर्तें तय हैं।", gone: "वापस लिया गया",
    funds: "छूट का {p}% आप देंगे", decision: "होम जीनीज़ का उत्तर" },
};
const BLANK = { title: "", description: "", scope: "products", product_ids: [], category: PILLARS[0], kind: "percent", percent: "", flat: "", max: "",
  vendor_funding_pct: "100", funding_note: "", starts_at: "", ends_at: "" };
const toDate = (iso) => (iso ? new Date(new Date(iso).getTime() + 330 * 60000).toISOString().slice(0, 10) : "");   // IST calendar day

export default function VendorPromotions() {
  const { lang } = useI18n();
  const s = L[lang] || L.en;
  const [d, setD] = useState(null);
  const [mine, setMine] = useState([]);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    API.get("/vendor/promotions").then(({ data }) => setD(data)).catch((e) => { toast.error(apiError(e)); setD({ items: [] }); });
  }, []);
  useEffect(() => {
    load();
    API.get("/vendor/products", { params: { approval: "approved", page: 1, page_size: 100 } }).then(({ data }) => setMine(data.items || [])).catch(() => {});
  }, [load]);

  const body = () => ({
    title: form.title, description: form.description, scope: form.scope, product_ids: form.scope === "products" ? form.product_ids : [],
    category: form.scope === "category" ? form.category : "",
    discount: form.kind === "percent"
      ? { kind: "percent", percent: Number(form.percent) || null, max_discount_paise: form.max ? Math.round(Number(form.max) * 100) : null }
      : { kind: "flat", flat_paise: Math.round(Number(form.flat) * 100) || null },
    vendor_funding_pct: Number(form.vendor_funding_pct), funding_note: form.funding_note,
    starts_at: form.starts_at ? `${form.starts_at}T00:00:00+05:30` : "", ends_at: form.ends_at ? `${form.ends_at}T23:59:59+05:30` : "", version: form.version,
  });
  const save = async () => {
    setBusy(true);
    try {
      if (form.id) await API.put(`/vendor/promotions/${form.id}`, body()); else await API.post("/vendor/promotions", body());
      toast.success(s.saved); setForm(null); load();
    } catch (e) { toast.error(apiError(e)); } finally { setBusy(false); }
  };
  const step = async (p, what) => {
    try { await API.post(`/vendor/promotions/${p.id}/${what}`, { version: p.version }); toast.success(what === "submit" ? s.sent : s.gone); load(); }
    catch (e) { toast.error(apiError(e)); }
  };
  const edit = (p) => setForm({ ...BLANK, ...p, kind: p.discount?.kind || "percent", percent: p.discount?.percent ?? "",
    flat: p.discount?.flat_paise ? p.discount.flat_paise / 100 : "", max: p.discount?.max_discount_paise ? p.discount.max_discount_paise / 100 : "",
    starts_at: toDate(p.starts_at), ends_at: toDate(p.ends_at), category: p.category || PILLARS[0] });
  const f = (k) => ({ id: `vpf-${k}`, value: form?.[k] ?? "", onChange: (e) => setForm((x) => ({ ...x, [k]: e.target.value })) });

  return (
    <div className="space-y-5" data-testid="vendor-promotions">
      <PageHeader title={s.title} subtitle={s.sub} icon={Handshake} />
      {d?.checkout_note && <p className="hg-card p-4 text-sm text-ink" role="note" data-testid="vendor-vp-note">{d.checkout_note}</p>}
      <SectionCard title={s.title} action={!form ? <Button size="sm" onClick={() => setForm({ ...BLANK })} data-testid="vendor-vp-new">{s.new}</Button> : null}>
        {form && (
          <div className="mb-4 grid gap-3 rounded-2xl bg-brand-50/50 p-4 sm:grid-cols-2" data-testid="vendor-vp-form">
            <div className="sm:col-span-2"><Label htmlFor="vpf-title">{s.name}</Label><Input {...f("title")} /></div>
            <div className="sm:col-span-2"><Label htmlFor="vpf-description">{s.desc}</Label><Textarea {...f("description")} /></div>
            <div><Label htmlFor="vpf-scope">{s.scope}</Label>
              <select {...f("scope")} className="hg-tile h-10 w-full rounded-xl px-3 text-sm text-ink"><option value="products">{s.products}</option><option value="category">{s.category}</option></select></div>
            {form.scope === "category" ? (
              <div><Label htmlFor="vpf-category">{s.cat}</Label>
                <select {...f("category")} className="hg-tile h-10 w-full rounded-xl px-3 text-sm text-ink">{PILLARS.map((c) => <option key={c} value={c}>{c}</option>)}</select></div>
            ) : (
              <fieldset className="sm:col-span-2"><legend className="text-sm font-medium text-ink">{s.pick}</legend>
                <div className="mt-1 grid max-h-48 gap-1 overflow-y-auto sm:grid-cols-2">
                  {mine.map((p) => (
                    <label key={p.id} className="flex items-center gap-2 text-sm text-ink">
                      <input type="checkbox" checked={form.product_ids.includes(p.id)}
                        onChange={(e) => setForm((x) => ({ ...x, product_ids: e.target.checked ? [...x.product_ids, p.id] : x.product_ids.filter((i) => i !== p.id) }))} />
                      <span className="truncate">{p.name}</span>
                    </label>
                  ))}
                </div></fieldset>
            )}
            <div><Label htmlFor="vpf-kind">{s.kind}</Label>
              <select {...f("kind")} className="hg-tile h-10 w-full rounded-xl px-3 text-sm text-ink"><option value="percent">{s.pct}</option><option value="flat">{s.flat}</option></select></div>
            {form.kind === "percent"
              ? <div><Label htmlFor="vpf-percent">{s.pct}</Label><Input type="number" min="1" max="90" {...f("percent")} /></div>
              : <div><Label htmlFor="vpf-flat">{s.flat}</Label><Input type="number" min="1" {...f("flat")} /></div>}
            {form.kind === "percent" && <div><Label htmlFor="vpf-max">{s.max}</Label><Input type="number" min="1" {...f("max")} /></div>}
            <div><Label htmlFor="vpf-vendor_funding_pct">{s.fund}</Label><Input type="number" min="0" max="100" {...f("vendor_funding_pct")} /></div>
            <div className="sm:col-span-2"><Label htmlFor="vpf-funding_note">{s.fundNote}</Label><Input {...f("funding_note")} /></div>
            <div><Label htmlFor="vpf-starts_at">{s.start}</Label><Input type="date" {...f("starts_at")} /></div>
            <div><Label htmlFor="vpf-ends_at">{s.end}</Label><Input type="date" {...f("ends_at")} /></div>
            <div className="flex gap-2 sm:col-span-2">
              <Button onClick={save} disabled={busy} data-testid="vendor-vp-save">{busy && <Loader2 size={14} className="mr-1 animate-spin" />}{s.save}</Button>
              <Button variant="outline" onClick={() => setForm(null)} disabled={busy}>{s.cancel}</Button>
            </div>
          </div>
        )}
        {!d ? <Loader2 className="animate-spin text-muted2" /> : d.items.length === 0 ? <p className="text-sm text-muted2" data-testid="vendor-vp-empty">{s.none}</p> : (
          <ul className="space-y-2">
            {d.items.map((p) => (
              <li key={p.id} className="hg-tile space-y-1 p-3 text-sm" data-testid={`vendor-vp-${p.id}`} data-status={p.status}>
                <div className="flex flex-wrap items-center justify-between gap-2"><span className="font-semibold text-ink">{p.title}</span>
                  <span className="rounded-full bg-brand-50 px-2 py-0.5 text-xs text-ink">{p.status.replace("_", " ")}</span></div>
                <p className="text-muted2">{discountText(p.discount)} · {s.funds.replace("{p}", p.vendor_funding_pct)} · {toDate(p.starts_at)} – {toDate(p.ends_at)}</p>
                {p.decision_reason && <p className="text-xs text-muted2">{s.decision}: {p.decision_reason}</p>}
                <div className="flex flex-wrap gap-2 pt-1">
                  {["draft", "changes_requested"].includes(p.status) && <Button size="sm" variant="outline" onClick={() => edit(p)}>{s.edit}</Button>}
                  {["draft", "changes_requested"].includes(p.status) && <Button size="sm" onClick={() => step(p, "submit")} data-testid={`vendor-vp-submit-${p.id}`}>{s.submit}</Button>}
                  {["draft", "submitted", "changes_requested"].includes(p.status) && <Button size="sm" variant="outline" onClick={() => step(p, "withdraw")}>{s.withdraw}</Button>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </SectionCard>
    </div>
  );
}
