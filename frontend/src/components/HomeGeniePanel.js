import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BadgeCheck, BookOpen, Coins, Gift, Megaphone, Share2, ShoppingBag, Trophy } from "lucide-react";
import { SectionCard } from "@/components/PageHeader";
import { ProgressBar } from "@/components/motion";
import { useI18n } from "@/context/I18nContext";
import { API } from "@/lib/api";
import { learnTopics } from "@/pages/Learn";

/**
 * The HomeGenie panel (founder work order 2026-12-10, Part 8, sections A-H). Every figure comes from the server:
 *   A status ............ /me/homegenie-activation (ActivationCard) + /dashboard plan rates
 *   B purchase benefit .. /homegenie/earnings (purchase_benefit) + /commissions/statement (HG_PURCHASE_BENEFIT rows)
 *   C share & earn ...... /homegenie/earnings (referral) + HomeGeniePerformance (/homegenie/metrics)
 *   D promotions ........ /homegenie/promotions (published AND sharing enabled, server-decided)
 *   E points ............ /points/summary (points only, never shown as money)
 *   F milestones ........ /dashboard badge (personal link sales this month; recognition only)
 *   G rewards ........... /rewards/catalogue + /rewards/redemptions
 *   H learn ............. the Learn page's own topics
 * No customer name, mobile number or email is requested or shown anywhere in the panel.
 */
export const SECTIONS = [
  ["hg-status", "hgp.nav.status"], ["hg-benefit", "hgp.nav.benefit"], ["hg-share", "hgp.nav.share"], ["hg-promos", "hgp.nav.promos"],
  ["hg-points", "hgp.nav.points"], ["hg-milestones", "hgp.nav.milestones"], ["hg-rewards", "hgp.nav.rewards"], ["hg-learn", "hgp.nav.learn"],
];
const num = (v) => Number(v || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const ptsOf = (paise, pv) => Math.floor(Number(paise || 0) / (pv || 100));
const LINK = "inline-flex items-center gap-1.5 text-sm font-medium text-hg-violet underline-offset-2 hover:underline dark:text-hg-lavender";
const dateOf = (iso, lang) => (iso ? new Date(iso).toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", { day: "numeric", month: "short", year: "numeric" }) : "");

export function PanelNav() {
  const { t } = useI18n();
  return (
    <nav aria-label={t("hgp.navLabel")} className="no-scrollbar -mx-4 flex gap-2 overflow-x-auto px-4 pb-1" data-testid="hg-panel-nav">
      {SECTIONS.map(([id, key], i) => (
        <a key={id} href={`#${id}`} className="hg-tile shrink-0 rounded-full px-3.5 py-2 text-sm font-medium text-ink hover:ring-1 hover:ring-hg-gold/40">
          <span className="mr-1 text-muted2">{String.fromCharCode(65 + i)}</span>{t(key)}
        </a>
      ))}
    </nav>
  );
}

function Tile({ label, value, testid, tone = "text-ink" }) {
  return (
    <div className="hg-tile min-w-0 p-3.5" data-testid={testid}>
      <div className="text-xs text-muted2">{label}</div>
      <div className={`mt-1 font-display text-lg font-semibold tabular-nums ${tone}`}>{value}</div>
    </div>
  );
}

function Breakdown({ b, t, prefix, pv }) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <Tile label={t("hgp.orders")} value={num(b?.orders)} testid={`${prefix}-orders`} />
      <Tile label={t("hgp.pending")} value={t("hgp.pts", { n: num(ptsOf(b?.pending_paise, pv)) })} testid={`${prefix}-pending`} tone="text-hg-gold" />
      <Tile label={t("hgp.released")} value={t("hgp.pts", { n: num(ptsOf(b?.released_paise, pv)) })} testid={`${prefix}-released`} />
      <Tile label={t("hgp.reversed")} value={t("hgp.pts", { n: num(ptsOf(b?.reversed_paise, pv)) })} testid={`${prefix}-reversed`} />
    </div>
  );
}

/** A: who you are in the programme and what activation gives. The activation card itself (rule, remaining, review) sits above. */
export function StatusBenefits({ plan }) {
  const { t } = useI18n();
  return (
    <SectionCard title={t("hgp.a.benefitsTitle")} icon={BadgeCheck} testid="hg-benefits">
      <ul className="space-y-2 text-sm text-ink">
        <li data-testid="hg-benefit-30">{t("hgp.a.b1", { pct: Number(plan?.direct_pct ?? 30) })}</li>
        <li data-testid="hg-benefit-10">{t("hgp.a.b2", { pct: Number(plan?.referral_pct ?? 10) })}</li>
        <li>{t("hgp.a.b3")}</li>
        <li className="text-muted2" data-testid="plan-team-retired">{t("hgp.a.b4")}</li>
      </ul>
      <p className="mt-3 text-xs text-muted2">{t("plan.base")} · {t("plan.release")} ({plan?.return_window_days ?? 7} {t("common.days")})</p>
    </SectionCard>
  );
}

/** B: the 30% direct-purchase benefit on the member's own purchases. */
export function PurchaseBenefit({ earnings, active, plan }) {
  const { t, lang } = useI18n();
  const [rows, setRows] = useState(null);
  useEffect(() => {
    API.get("/commissions/statement").then(({ data }) => setRows((data.items || []).filter((r) => r.type === "HG_PURCHASE_BENEFIT").slice(0, 5)))
      .catch(() => setRows([]));
  }, []);
  const b = earnings?.purchase_benefit;
  return (
    <SectionCard title={t("hgp.b.title")} icon={ShoppingBag} testid="hg-purchase-benefit">
      <p className="text-sm text-muted2">{t("hgp.b.how", { pct: Number(plan?.direct_pct ?? 30) })}</p>
      {!active && <p className="mt-2 text-sm font-medium text-ink" data-testid="hg-benefit-inactive">{t("hgp.b.inactive")}</p>}
      <div className="mt-4"><Breakdown b={b} t={t} prefix="hg-benefit" pv={earnings?.point_value_paise} /></div>
      <h4 className="mt-4 text-sm font-semibold text-ink">{t("hgp.b.history")}</h4>
      {rows && rows.length === 0 && <p className="mt-1 text-sm text-muted2" data-testid="hg-benefit-empty">{t("hgp.b.empty")}</p>}
      {rows && rows.length > 0 && (
        <ul className="mt-2 space-y-2" data-testid="hg-benefit-rows">
          {rows.map((r) => (
            <li key={r.id} className="hg-tile flex items-center justify-between gap-3 p-3 text-sm">
              <span className="min-w-0"><span className="block truncate font-medium text-ink">{r.order_number}</span>
                <span className="text-xs text-muted2">{dateOf(r.created_at, lang)} · {r.released_at ? t("hgp.released") : r.status === "REVERSED" ? t("hgp.reversed") : t("hgp.pending")}</span></span>
              <span className="shrink-0 font-display font-semibold tabular-nums text-ink">{t("hgp.pts", { n: num(ptsOf(r.net_paise, earnings?.point_value_paise)) })}</span>
            </li>
          ))}
        </ul>
      )}
    </SectionCard>
  );
}

/** C: the 10% referral commission on purchases through the member's product links. */
export function ShareEarn({ earnings, plan, children }) {
  const { t } = useI18n();
  const earlier = earnings?.earlier_rules;
  const earlierPts = earlier ? ptsOf((earlier.pending_paise || 0) + (earlier.released_paise || 0) + (earlier.held_paise || 0), earnings?.point_value_paise) : 0;
  return (
    <SectionCard title={t("hgp.c.title")} icon={Share2} testid="hg-share-earn"
      action={<Link to="/app/studio" className={LINK} data-testid="hg-open-studio">{t("hgp.c.open")}</Link>}>
      <p className="text-sm text-muted2" data-testid="hg-rule-10">{t("hgp.c.how", { pct: Number(plan?.referral_pct ?? 10) })}</p>
      <h4 className="mt-4 text-sm font-semibold text-ink">{t("hgp.c.linkSales")}</h4>
      <div className="mt-2"><Breakdown b={earnings?.referral} t={t} prefix="hg-referral" pv={earnings?.point_value_paise} /></div>
      {earlierPts > 0 && <p className="mt-3 text-xs text-muted2" data-testid="legacy-team-commission">{t("hgp.legacy", { pts: t("hgp.pts", { n: num(earlierPts) }) })}</p>}
      {children && <div className="mt-5">{children}</div>}
    </SectionCard>
  );
}

/** D: promotions an admin published AND allowed HomeGenies to share. */
export function MyPromotions() {
  const { t, lang } = useI18n();
  const [d, setD] = useState(null);
  useEffect(() => { API.get("/homegenie/promotions").then(({ data }) => setD(data)).catch(() => setD({ items: [] })); }, []);
  const items = d?.items || [];
  return (
    <SectionCard title={t("hgp.d.title")} icon={Megaphone} testid="hg-promotions"
      action={items.length > 0 ? <Link to="/app/studio?tab=promotions" className={LINK} data-testid="hg-promos-open">{t("hgp.d.open")}</Link> : null}>
      <p className="text-sm text-muted2">{t("hgp.d.sub")}</p>
      {d && items.length === 0 && <p className="mt-2 text-sm text-muted2" data-testid="hg-promos-empty">{t("hgp.d.empty")}</p>}
      {items.length > 0 && (
        <ul className="mt-3 space-y-2">
          {items.slice(0, 3).map((c) => (
            <li key={c.id} className="hg-tile p-3 text-sm" data-testid={`hg-promo-${c.id}`}>
              <div className="font-medium text-ink">{c.title}</div>
              <div className="text-xs text-muted2">{c.eligibility}{c.ends_at ? ` · ${t("hgp.d.until", { date: dateOf(c.ends_at, lang) })}` : ""}</div>
            </li>
          ))}
        </ul>
      )}
      {d?.coupons_withheld > 0 && <p className="mt-2 text-xs text-muted2">{t("hgp.d.coupon")}</p>}
    </SectionCard>
  );
}

/** E: points, never shown as money. */
export function MyPoints() {
  const { t, lang } = useI18n();
  const [d, setD] = useState(null);
  const [more, setMore] = useState(false);
  useEffect(() => { API.get("/points/summary").then(({ data }) => setD(data)).catch(() => setD(null)); }, []);
  const p = (n) => t("hgp.pts", { n: num(n) });
  const tiles = d ? [
    ["hgp.e.available", d.available, "hg-pts-available", "text-hg-gold"], ["hgp.e.pending", d.pending, "hg-pts-pending"],
    ["hgp.e.released", d.released, "hg-pts-released"], ["hgp.e.reversed", d.reversed, "hg-pts-reversed"],
    ["hgp.e.redeemed", d.redeemed, "hg-pts-redeemed"], ["hgp.e.setAside", d.set_aside_for_rewards + d.set_aside_for_withdrawals, "hg-pts-set-aside"],
    ["hgp.e.withdrawn", d.withdrawn, "hg-pts-withdrawn"],
  ] : [];
  const hist = (d?.history || []).slice(0, more ? 50 : 6);
  return (
    <SectionCard title={t("hgp.e.title")} icon={Coins} testid="hg-points">
      {!d ? <div className="h-24 animate-pulse rounded-2xl bg-brand-50" /> : (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {tiles.map(([k, v, id, tone]) => <Tile key={k} label={t(k)} value={p(v)} testid={id} tone={tone} />)}
          </div>
          <p className="mt-3 text-xs text-muted2">{t("hgp.e.note")}</p>
          <h4 className="mt-4 text-sm font-semibold text-ink">{t("hgp.e.history")}</h4>
          {hist.length === 0 ? <p className="mt-1 text-sm text-muted2" data-testid="hg-pts-history-empty">{t("hgp.e.noHistory")}</p> : (
            <ul className="mt-2 space-y-2" data-testid="hg-pts-history">
              {hist.map((h, i) => (
                <li key={h.id || i} className="hg-tile flex items-center justify-between gap-3 p-3 text-sm">
                  <span className="min-w-0"><span className="block truncate font-medium text-ink">{h.description || (h.type || "").replace(/_/g, " ").toLowerCase()}</span>
                    <span className="text-xs text-muted2">{dateOf(h.created_at, lang)}</span></span>
                  <span className={`shrink-0 font-display font-semibold tabular-nums ${h.direction === "credit" ? "text-hg-success" : "text-ink"}`}>{h.direction === "credit" ? "+" : "−"}{p(h.points)}</span>
                </li>
              ))}
            </ul>
          )}
          {!more && (d.history || []).length > 6 && <button type="button" onClick={() => setMore(true)} className={`${LINK} mt-2`}>{t("hgp.e.more")}</button>}
        </>
      )}
    </SectionCard>
  );
}

/** F: personal monthly milestones from the badge service (thresholds are the admin-configured ones; nothing invented here). */
export function MyMilestones({ badge }) {
  const { t } = useI18n();
  const inr = (v) => `₹${Number(v || 0).toLocaleString("en-IN")}`;
  return (
    <SectionCard title={t("hgp.f.title")} icon={Trophy} testid="hg-milestones">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><div className="text-xs text-muted2">{t("hgp.f.current")}</div>
          <div className="font-display text-xl font-semibold text-hg-gold" data-testid={badge?.badge ? "badge-earned" : "badge-none"}>{badge?.badge || t("badge.none")}</div></div>
        <div className="text-sm font-semibold tabular-nums text-ink" data-testid="badge-sales">{inr(badge?.sales_value)}{badge?.next_target ? ` / ${inr(badge.next_target)}` : ""}</div>
      </div>
      {badge?.next_badge ? (
        <>
          <div className="mt-3"><ProgressBar pct={badge.progress_pct || 0} testid="badge-progress" /></div>
          <div className="mt-2 text-sm font-medium text-ink" data-testid="badge-next">{inr(badge.remaining)} {t("badge.toGo")} · {badge.next_badge}</div>
        </>
      ) : badge?.badge ? <p className="mt-2 text-sm text-ink">{t("hgp.f.top")}</p> : null}
      {(badge?.tiers || []).length > 0 && (
        <p className="mt-3 text-xs text-muted2" data-testid="badge-tiers">{t("hgp.f.levels")}: {badge.tiers.map((x) => `${x.name} ${inr(x.sales)}`).join(" · ")}</p>
      )}
      <p className="mt-2 text-xs text-muted2">{t("hgp.f.rule")}</p>
    </SectionCard>
  );
}

/** G: a short view of the rewards catalogue; the full catalogue and requests are on the Rewards page. */
export function MyRewards() {
  const { t } = useI18n();
  const [c, setC] = useState(null);
  const [open, setOpen] = useState(0);
  useEffect(() => {
    API.get("/rewards/catalogue").then(({ data }) => setC(data)).catch(() => setC({ items: [] }));
    API.get("/rewards/redemptions").then(({ data }) => setOpen((data.items || []).filter((r) => ["requested", "approved"].includes(r.status)).length)).catch(() => {});
  }, []);
  const n = c?.items?.length || 0;
  return (
    <SectionCard title={t("hgp.g.title")} icon={Gift} testid="hg-rewards"
      action={<Link to="/app/rewards" className={LINK} data-testid="hg-rewards-open">{t("hgp.g.open")}</Link>}>
      {c && n === 0 && <p className="text-sm text-muted2" data-testid="hg-rewards-empty">{t("rw.catalog.d")}</p>}
      {n > 0 && <p className="text-sm text-ink" data-testid="hg-rewards-count">{t("hgp.g.count", { n })}</p>}
      {c && !c.redemption_enabled && n > 0 && <p className="mt-1 text-xs text-muted2" data-testid="hg-rewards-off">{t("rwc.off")}</p>}
      {open > 0 && <p className="mt-1 text-sm text-ink">{t("hgp.g.requests", { n: open })}</p>}
    </SectionCard>
  );
}

/** H: the Learn topics, linked by anchor. */
export function LearnLinks() {
  const { t, lang } = useI18n();
  return (
    <SectionCard title={t("hgp.h.title")} icon={BookOpen} testid="hg-learn">
      <p className="text-sm text-muted2">{t("hgp.h.sub")}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        {learnTopics(lang, {}).map((tp) => (
          <Link key={tp.id} to={`/app/learn#${tp.id}`} className="hg-tile rounded-full px-3 py-1.5 text-xs font-medium text-ink">{tp.t}</Link>
        ))}
      </div>
    </SectionCard>
  );
}
