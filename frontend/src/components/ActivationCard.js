import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BadgeCheck, Info } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { useI18n } from "@/context/I18nContext";
import { API } from "@/lib/api";

/**
 * HomeGenie activation, explained BEFORE the qualifying purchase (product-alignment work order, 2026-12-10).
 * The rule is the owner-approved one (backend/activation_rules.py): ONE order of at least Rs 2,500 before GST, paid (or COD fully
 * collected), not cancelled or refunded, then an admin review. Everything shown comes from the server; nothing here can activate
 * anyone. Several smaller orders are never added together, so no cumulative "progress" is shown - only this cart's own value.
 */
export const rupees = (paise) => `₹${(Number(paise || 0) / 100).toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;

/** Text for the cart note, from the server's /me/homegenie-activation/check answer (pure, unit-tested). */
export function cartActivationText(t, check) {
  if (!check || !check.applies) return null;
  return check.meets_minimum
    ? t("act.cart.meets", { amt: rupees(check.subtotal_before_gst_paise) })
    : t("act.cart.short", { amt: rupees(check.subtotal_before_gst_paise), short: rupees(check.short_by_paise) });
}

export const isInactiveHomeGenie = (user) => user?.role === "distributor" && user?.status !== "green";

export function ActivationCard({ compact = false }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const [d, setD] = useState(null);
  useEffect(() => {
    if (user?.role !== "distributor") return;
    API.get("/me/homegenie-activation").then(({ data }) => setD(data)).catch(() => setD(null));
  }, [user?.role, user?.status]);
  if (!d || !d.applies) return null;
  const active = d.state === "active";
  return (
    <section className={`hg-card p-4 sm:p-5 ${active ? "" : "ring-1 ring-hg-gold/30"}`} aria-labelledby="act-title" data-testid="activation-card" data-state={d.state}>
      <div className="flex items-start gap-3">
        <span className="hg-icon-chip !h-9 !w-9 shrink-0 !rounded-xl">{active ? <BadgeCheck size={18} /> : <Info size={18} />}</span>
        <div className="min-w-0 flex-1 space-y-2 text-sm">
          <h2 id="act-title" className="font-display text-base font-semibold text-ink">{t("act.title")}</h2>
          <p className="font-medium text-ink" data-testid="activation-state">{t(`act.state.${d.state}`)}</p>
          {!active && !compact && <p className="text-muted2" data-testid="activation-rule">{t("act.rule")}</p>}
          {!active && (d.orders || []).length > 0 && (
            <ul className="space-y-1" data-testid="activation-orders">
              {d.orders.slice(0, 5).map((o) => (
                <li key={o.order_number} className="rounded-xl bg-brand-50/60 px-3 py-2 text-xs dark:bg-white/5">
                  <span className="font-medium text-ink">{t("act.order", { n: o.order_number, amt: rupees(o.subtotal_paise) })}</span>
                  <span className="block text-muted2">{t(`act.reason.${o.reason}`)}</span>
                </li>
              ))}
            </ul>
          )}
          <Link to="/app/learn#activation" className="inline-block text-sm font-medium text-hg-violet underline-offset-2 hover:underline dark:text-hg-lavender" data-testid="activation-learn">{t("act.learn")}</Link>
        </div>
      </div>
    </section>
  );
}

/** In the cart: how far THIS order is from Rs 2,500 before GST, worked out by the server with the order's own GST arithmetic. */
export function CartActivationNote({ items }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const [check, setCheck] = useState(null);
  const key = JSON.stringify((items || []).map((i) => [i.product_id, i.quantity, i.variant_sku || ""]));
  const show = isInactiveHomeGenie(user);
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
