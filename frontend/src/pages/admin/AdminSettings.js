import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import { Settings, Percent, Building2, Save } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Skeleton } from "@/components/ui/skeleton";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { useI18n } from "@/context/I18nContext";
import { API, apiError } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { can, rolesText } from "@/lib/roles";

export default function AdminSettings() {
  const { t } = useI18n();
  const { user } = useAuth();
  const [s, setS] = useState(null);
  const [savedWindow, setSavedWindow] = useState(null);     // D-05: the stored return window, to tell whether it is being changed
  const [windowReason, setWindowReason] = useState("");
  const set = (k) => (e) => setS((p) => ({ ...p, [k]: e.target?.value ?? e }));
  const loaded = (data) => { setS(data); setSavedWindow(data.return_window_days); setWindowReason(""); };

  useEffect(() => { API.get("/admin/settings").then(({ data }) => loaded(data)).catch(() => {}); }, []);
  // OWNER-APPROVED D-05: only the server's RETURN_WINDOW_ROLES may change the return window, and only with a reason.
  const mayChangeWindow = can(user, "returnWindow");
  // Phase 5 (instruction section 11): money rules (commission %, points, GST, COD, withdrawal switches) are changed by a Super Admin
  // only (admin_routes.MONEY_POLICY_SETTINGS); others see them read-only. The server enforces this.
  const mayChangeMoney = can(user, "superAdmin");
  const windowChanged = s != null && s.return_window_days !== "" && s.return_window_days != null && Number(s.return_window_days) !== savedWindow;

  // ADM-01: send exactly the fields this screen shows (the server ignores unknown keys, so the old payload silently saved
  // almost nothing). The screen then shows what the server actually stored, so a success message always means "saved".
  const NUMBER_FIELDS = ["commission_direct_pct", "commission_referral_pct", "point_value", "cod_fee",
    "badge_t1_sales", "badge_t2_sales", "badge_t3_sales", "badge_t4_sales", "gst_percent"];
  const INT_FIELDS = ["return_window_days"];
  const BOOL_FIELDS = ["points_withdrawal_enabled", "cod_enabled", "require_kyc_for_withdrawal"];
  const TEXT_FIELDS = ["company_name", "company_email", "company_phone", "company_address"];
  const [saving, setSaving] = useState(false);
  const save = async () => {
    const body = {};
    for (const k of NUMBER_FIELDS) { if (s[k] !== "" && s[k] != null) { const n = Number(s[k]); if (Number.isNaN(n)) { toast.error(`${k.replace(/_/g, " ")} must be a number`); return; } body[k] = n; } }
    for (const k of INT_FIELDS) { if (s[k] !== "" && s[k] != null) { const n = Number(s[k]); if (!Number.isInteger(n)) { toast.error("Return window must be whole days"); return; } body[k] = n; } }
    for (const k of BOOL_FIELDS) if (typeof s[k] === "boolean") body[k] = s[k];
    for (const k of TEXT_FIELDS) if (s[k] != null) body[k] = String(s[k]);
    if (windowChanged) {
      if (windowReason.trim().length < 5) { toast.error("Give a reason for changing the return window (at least 5 characters)"); return; }
      body.return_window_reason = windowReason.trim();
    }
    setSaving(true);
    try {
      const { data } = await API.put("/admin/settings", body);
      loaded(data);
      toast.success("Settings saved");
    } catch (e) { toast.error(apiError(e)); } finally { setSaving(false); }
  };

  if (!s) return (
    <div className="mx-auto max-w-4xl space-y-5">
      <PageHeader title={t("nav.settings")} icon={Settings} />
      <Skeleton className="h-80 rounded-[20px]" />
      <Skeleton className="h-56 rounded-[20px]" />
    </div>
  );

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <PageHeader title={t("nav.settings")} icon={Settings} />
      <SectionCard title="Commission & Points" icon={Percent}>
        <p className="-mt-1 mb-4 text-sm text-muted2">Percentages apply to the product price before GST, on paid eligible orders placed after 10 Dec 2026. The direct-purchase benefit goes to an active HomeGenie on their own purchases; the referral commission goes to the HomeGenie whose link won the customer (first paid purchase through a valid link). Inviting people never earns anything.</p>
        {!mayChangeMoney && <p className="mb-4 rounded-xl bg-hg-gold/10 p-3 text-xs text-ink ring-1 ring-hg-gold/25" role="note" data-testid="set-money-locked">Only a Super Admin can change commission, points, GST, cash-on-delivery and withdrawal rules. You can view them here.</p>}
        <div className="grid gap-4 md:grid-cols-2">
          <F label="Personal purchase benefit % (first qualifying purchase only, excluding GST)" type="number" value={s.commission_direct_pct} onChange={set("commission_direct_pct")} testid="set-direct-pct" disabled={!mayChangeMoney} />
          <F label="Sharing commission % (purchases through the HomeGenie's links)" type="number" value={s.commission_referral_pct} onChange={set("commission_referral_pct")} testid="set-referral-pct" disabled={!mayChangeMoney} />
          <p className="text-xs text-muted2 sm:col-span-2" data-testid="set-team-retired">There is no inviter, team or downline commission (since 10 Dec 2026). Orders placed earlier keep the rules they were placed under; earlier team commission records are kept for the audit trail and are not released.</p>
          <div>
            <F label="Return window (days) before points release" type="number" value={s.return_window_days} onChange={set("return_window_days")} testid="set-return-window" disabled={!mayChangeWindow} />
            {!mayChangeWindow && <p className="mt-1 text-xs text-muted2" data-testid="set-return-window-locked">Only {rolesText("returnWindow")} can change the return window.</p>}
            {mayChangeWindow && windowChanged && <div className="mt-2"><F label="Reason for changing the return window" value={windowReason} onChange={(e) => setWindowReason(e.target.value)} testid="set-return-window-reason" /></div>}
          </div>
          <F label="Point value (Rs per point)" type="number" value={s.point_value} onChange={set("point_value")} testid="set-point-value" disabled={!mayChangeMoney} />
          <F label="GST %" type="number" value={s.gst_percent} onChange={set("gst_percent")} testid="set-gst" disabled={!mayChangeMoney} />
        </div>
        <div className="my-5 border-t border-brand-50" />
        <div className="grid gap-4 md:grid-cols-2">
          <F label="Cash handling fee (COD)" type="number" value={s.cod_fee} onChange={set("cod_fee")} testid="set-cod-fee" disabled={!mayChangeMoney} />
          <F label="Bronze badge — monthly sales" type="number" value={s.badge_t1_sales} onChange={set("badge_t1_sales")} testid="set-badge-1" />
          <F label="Silver badge — monthly sales" type="number" value={s.badge_t2_sales} onChange={set("badge_t2_sales")} testid="set-badge-2" />
          <F label="Gold badge — monthly sales" type="number" value={s.badge_t3_sales} onChange={set("badge_t3_sales")} testid="set-badge-3" />
          <F label="Diamond badge — monthly sales" type="number" value={s.badge_t4_sales} onChange={set("badge_t4_sales")} testid="set-badge-4" />
        </div>
      </SectionCard>
      <SectionCard bodyClassName="space-y-2.5">
        <label className="hg-tile flex cursor-pointer items-center justify-between gap-3 rounded-xl p-3.5 text-sm text-ink"><span className="min-w-0">Cash on delivery available</span><Switch checked={s.cod_enabled} onCheckedChange={(v) => setS((p) => ({ ...p, cod_enabled: v }))} data-testid="set-cod-enabled" disabled={!mayChangeMoney} /></label>
        <label className="hg-tile flex cursor-pointer items-center justify-between gap-3 rounded-xl p-3.5 text-sm text-ink"><span className="min-w-0">Allow point withdrawal to bank</span><Switch checked={s.points_withdrawal_enabled} onCheckedChange={(v) => setS((p) => ({ ...p, points_withdrawal_enabled: v }))} data-testid="set-withdraw-enabled" disabled={!mayChangeMoney} /></label>
        <label className="hg-tile flex cursor-pointer items-center justify-between gap-3 rounded-xl p-3.5 text-sm text-ink"><span className="min-w-0">Require identity verification before point withdrawal</span><Switch checked={s.require_kyc_for_withdrawal} onCheckedChange={(v) => setS((p) => ({ ...p, require_kyc_for_withdrawal: v }))} data-testid="set-kyc-req" disabled={!mayChangeMoney} /></label>
      </SectionCard>
      <SectionCard title="Company Information" icon={Building2}>
        <div className="grid gap-4 md:grid-cols-2">
          <div className="md:col-span-2"><F label="Company Name" value={s.company_name} onChange={set("company_name")} testid="set-company-name" /></div>
          <F label="Email" value={s.company_email} onChange={set("company_email")} testid="set-company-email" />
          <F label="Phone" value={s.company_phone} onChange={set("company_phone")} testid="set-company-phone" />
          <div className="md:col-span-2"><F label="Address" value={s.company_address} onChange={set("company_address")} testid="set-company-address" /></div>
        </div>
      </SectionCard>
      <div className="flex justify-end">
        <Button onClick={save} disabled={saving} className="hg-btn h-11 w-full rounded-full px-8 sm:w-auto" data-testid="settings-save"><Save size={16} className="mr-1.5" /> {saving ? "Saving…" : t("cta.save")}</Button>
      </div>
    </div>
  );
}

function F({ label, type = "text", value, onChange, testid, disabled = false }) {
  return <div><Label className="text-sm text-ink">{label}</Label><Input type={type} value={value ?? ""} onChange={onChange} disabled={disabled} className="mt-1.5" data-testid={testid} /></div>;
}
