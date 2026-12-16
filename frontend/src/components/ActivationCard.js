import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BadgeCheck, Info, PauseCircle } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { useI18n } from "@/context/I18nContext";
import { API } from "@/lib/api";

/**
 * The HomeGenie programme, explained from the server's own answer (owner decisions 2026-12-15, backend/hg_programme.py):
 *   application -> the admin's suitability assessment and approval (no purchase needed) -> the FIRST personal purchase of at
 *   least Rs 2,500 product value excluding GST (the qualifying purchase): it unlocks sharing and the 10 % commission, and earns
 *   the 30 % personal purchase benefit on that purchase only. If it is refunded inside the return window, withdrawals pause
 *   until a replacement qualifying purchase is paid.
 * Everything shown comes from the server; nothing here can approve or qualify anyone.
 */
export const rupees = (paise) => {
  const p = Math.round(Number(paise || 0));
  const d = p % 100 ? 2 : 0;                     // whole rupees stay "₹2,500"; any paise always show two digits ("₹3,141.90")
  return `₹${(p / 100).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d })}`;
};

/** Where a signed-in account stands in the programme, from the user record the server returned (mirrors hg_programme.py). */
export function hgProgramme(user) {
  const isHg = user?.role === "distributor";
  const approved = isHg && user?.status === "green";
  const qualified = approved && Boolean(user?.hg_qualification || user?.activation?.order_id);
  const suspended = Boolean(user?.hg_suspensions?.purchase);
  return { isHg, approved, qualified, suspended, canShare: qualified };
}

/** Text for the cart note, from the server's /me/homegenie-activation/check answer (pure, unit-tested). */
export function cartActivationText(t, check) {
  if (!check || !check.applies) return null;
  return check.meets_minimum
    ? t("act.cart.meets", { amt: rupees(check.subtotal_before_gst_paise) })
    : t("act.cart.short", { amt: rupees(check.subtotal_before_gst_paise), short: rupees(check.short_by_paise) });
}

/** The qualifying purchase line on the card (pure, unit-tested). */
export function qualificationText(t, q) {
  if (!q) return null;
  const status = q.status === "returned" ? "returned" : q.status === "confirmed" ? "confirmed" : "provisional";
  return t(`act.q.${q.benefit ? "benefit" : "noBenefit"}.${status}`, { n: q.order_number || "", amt: rupees(q.value_paise) });
}

export function ActivationCard({ compact = false }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const [d, setD] = useState(null);
  useEffect(() => {
    if (user?.role !== "distributor") return;
    API.get("/me/homegenie-activation").then(({ data }) => setD(data)).catch(() => setD(null));
  }, [user?.role, user?.status]);
  if (!d || !d.applies) return null;
  const done = d.state === "qualified";
  const paused = d.state === "purchase_suspended";
  const Icon = done ? BadgeCheck : paused ? PauseCircle : Info;
  const qText = qualificationText(t, d.qualification);
  return (
    <section className={`hg-card p-4 sm:p-5 ${done ? "" : "ring-1 ring-hg-gold/30"}`} aria-labelledby="act-title" data-testid="activation-card" data-state={d.state}>
      <div className="flex items-start gap-3">
        <span className="hg-icon-chip !h-9 !w-9 shrink-0 !rounded-xl"><Icon size={18} /></span>
        <div className="min-w-0 flex-1 space-y-2 text-sm">
          <h2 id="act-title" className="font-display text-base font-semibold text-ink">{t("act.title")}</h2>
          <p className="font-medium text-ink" data-testid="activation-state">{t(`act.state.${d.state}`)}</p>
          {!done && !compact && <p className="text-muted2" data-testid="activation-rule">{t("act.rule")}</p>}
          {qText && <p className="rounded-xl bg-brand-50/60 px-3 py-2 text-xs text-ink dark:bg-white/5" data-testid="activation-qualification">{qText}</p>}
          <Link to="/app/learn#activation" className="inline-block text-sm font-medium text-hg-violet underline-offset-2 hover:underline dark:text-hg-lavender" data-testid="activation-learn">{t("act.learn")}</Link>
        </div>
      </div>
    </section>
  );
}

/** In the cart: how far THIS order is from Rs 2,500 excluding GST, worked out by the server with the order's own GST arithmetic.
 *  Shown only when the server says the rule applies (an approved HomeGenie who still needs the qualifying purchase). */
export function CartActivationNote({ items }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const [check, setCheck] = useState(null);
  const key = JSON.stringify((items || []).map((i) => [i.product_id, i.quantity, i.variant_sku || ""]));
  const hg = hgProgramme(user);
  const show = hg.approved && (!hg.qualified || hg.suspended);
  useEffect(() => {
    if (!show) return undefined;
    const lines = JSON.parse(key);
    if (!lines.length) { setCheck(null); return undefined; }
    const timer = setTimeout(() => {
      API.post("/me/homegenie-activation/check", { items: lines.slice(0, 50).map(([product_id, quantity, variant_sku]) => ({ product_id, quantity, variant_sku })) })
        .then(({ data }) => setCheck(data)).catch(() => setCheck(null));
    }, 300);
    return () => clearTimeout(timer);
  }, [key, show]);
  const text = show ? cartActivationText(t, check) : null;
  if (!text) return null;
  return (
    <div className="rounded-xl bg-hg-gold/10 p-3 text-xs text-ink" role="status" data-testid="cart-activation-note" data-meets={check.meets_minimum ? "yes" : "no"}>
      <p>{text}</p>
      <p className="mt-1 text-muted2">{t("act.cart.estimate")} <Link to="/app/learn#activation" className="font-medium text-hg-violet">{t("act.learn")}</Link></p>
    </div>
  );
}
