import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import {
  Coins, Package, ShoppingBag, Share2, LifeBuoy, User, ArrowRight,
  Sparkles, CheckCircle2, ChevronRight,
  ArrowUpRight, ArrowDownRight, BookOpen,
} from "lucide-react";
import { EmptyState } from "@/components/EmptyState";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/context/I18nContext";
import { useAuth } from "@/context/AuthContext";
import { API } from "@/lib/api";
import { Stagger, StaggerItem, pressable } from "@/components/motion";
import { SectionCard } from "@/components/PageHeader";
import { HomeGeniePerformance } from "@/components/HomeGeniePerformance";
import { MerchSections } from "@/components/MerchSections";
import { CampaignBanners } from "@/components/CampaignBanners";
import { ActivationCard, hgProgramme } from "@/components/ActivationCard";
import { LearnLinks, MyMilestones, MyPoints, MyPromotions, MyRewards, PanelNav, PurchaseBenefit, ShareEarn, StatusBenefits } from "@/components/HomeGeniePanel";

export default function Dashboard() {
  const { t } = useI18n();
  const { user } = useAuth();
  const navigate = useNavigate();
  const [d, setD] = useState(null);
  const [featured, setFeatured] = useState([]);
  const [earn, setEarn] = useState(null);

  useEffect(() => {
    API.get("/dashboard").then(({ data }) => setD(data)).catch(() => {});
    if (user?.role === "distributor") API.get("/homegenie/earnings").then(({ data }) => setEarn(data)).catch(() => {});
    API.get("/products").then(({ data }) => setFeatured((data || []).slice(0, 8))).catch(() => {});
  }, [user?.role]);

  const sym = d?.settings?.currency_symbol || "₹";
  const money = (v) => `${sym}${Number(v || 0).toLocaleString("en-IN")}`;
  const pts = (v) => `${Number(v || 0).toLocaleString("en-IN")} pts`;
  const hg = hgProgramme(user);              // application -> approval -> qualifying purchase (owner decisions 2026-12-15)
  const approved = hg.approved;
  const sharing = hg.qualified && !hg.suspended;

  const quick = [
    { key: "qa.shop", icon: ShoppingBag, to: "/app/products" },
    { key: "qa.share", icon: Share2, to: "/app/studio" },
    { key: "qa.orders", icon: Package, to: "/app/orders" },
    { key: "qa.wallet", icon: Coins, to: "/app/wallet" },
    { key: "nav.withdrawals", icon: Coins, to: "/app/withdrawals" },
    { key: "qa.profile", icon: User, to: "/app/profile" },
    { key: "qa.support", icon: LifeBuoy, to: "/legal/support" },
    { key: "nav.learn", icon: BookOpen, to: "/app/learn" },
  ];

  if (user?.role === "customer" && d) return <CustomerHome d={d} featured={featured} money={money} />;

  if (!d) return (
    <div className="space-y-6">
      <Skeleton className="h-28 w-full rounded-xl" />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">{[...Array(4)].map((_, i) => <Skeleton key={i} className="h-28 rounded-xl" />)}</div>
    </div>
  );

  return (
    <div className="space-y-5" data-testid="homegenie-dashboard">
      <div className="hidden flex-wrap items-center justify-between gap-3 lg:flex">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ink">{t("dash.greeting")}, {user?.full_name?.split(" ")[0]}</h1>
          <div className="mt-1 flex items-center gap-2 text-sm text-muted2">
            <span className="font-semibold text-forest" data-testid="dash-member-id">{user?.distributor_id}</span>
          </div>
        </div>
      </div>

      <PanelNav />

      {/* A. My HomeGenie status */}
      <section id="hg-status" className="scroll-mt-24 space-y-5" aria-label={t("hgp.a.title")}>
      {!approved ? (
        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
          className="relative overflow-hidden rounded-3xl hg-violet p-6 sm:p-8" data-testid="pending-banner">
          <div className="relative flex flex-wrap items-center justify-between gap-4">
            <div>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-gold/20 px-2.5 py-1 text-xs font-semibold text-gold"><Sparkles size={12} /> {t("status.red")}</span>
              <h2 className="mt-3 font-display text-xl font-medium sm:text-2xl">{t("dash.pendingBanner")}</h2>
              <p className="mt-1 max-w-xl text-white/75">{t("dash.pendingBannerSub")}</p>
            </div>
            <Button onClick={() => navigate("/app/products")} className="btn-gold rounded-full px-6" data-testid="shop-now-btn">
              {t("cta.shopNow")} <ArrowRight size={16} className="ml-1.5" />
            </Button>
          </div>
        </motion.div>
      ) : sharing ? (
        <div className="hg-card flex items-center gap-3 p-4 text-forest" data-testid="active-banner">
          <CheckCircle2 size={22} /> <span className="font-medium">{t("dash.activeMsg")}</span>
        </div>
      ) : null}

      {!sharing && <ActivationCard />}
      {/* qualified, but the qualifying purchase is still inside its return window: say so (benefit pending / not credited) */}
      {sharing && user?.hg_qualification?.status === "provisional" && <ActivationCard compact />}
      <StatusBenefits plan={d.plan} />
      </section>

      {/* B. My direct-purchase benefit (30% on the member's own eligible purchases) */}
      <section id="hg-benefit" className="scroll-mt-24"><PurchaseBenefit earnings={earn} active={approved} plan={d.plan} /></section>

      {/* C. Share & Earn (10% referral commission on purchases through the member's links) */}
      <section id="hg-share" className="scroll-mt-24">
        <ShareEarn earnings={earn} plan={d.plan}><HomeGeniePerformance /></ShareEarn>
      </section>

      {/* D. My promotions */}
      <section id="hg-promos" className="scroll-mt-24"><MyPromotions /></section>

      {/* E. My points */}
      <section id="hg-points" className="scroll-mt-24"><MyPoints /></section>

      {/* F. My milestones */}
      <section id="hg-milestones" className="scroll-mt-24"><MyMilestones badge={d.badge} /></section>

      {/* G. My rewards */}
      <section id="hg-rewards" className="scroll-mt-24"><MyRewards /></section>

      {/* H. Learn */}
      <section id="hg-learn" className="scroll-mt-24"><LearnLinks /></section>

      <div className="grid gap-5">
        {/* Quick actions */}
        <SectionCard title={t("dash.quickActions")} icon={Sparkles}>
          <Stagger className="grid grid-cols-3 gap-2.5">
            {quick.map((q) => {
              const Icon = q.icon;
              return (
                <StaggerItem as="button" key={q.key} {...pressable} onClick={() => navigate(q.to)} data-testid={`qa-${q.key.split(".")[1]}`}
                  className="hg-tile group flex min-w-0 flex-col items-center gap-2 p-3 text-center text-xs font-medium text-ink transition-colors hover:bg-brand-50/60">
                  <span className="hg-icon-chip !h-10 !w-10 transition-transform duration-300 group-hover:scale-110"><Icon size={19} /></span>
                  <span className="w-full break-words leading-tight">{t(q.key)}</span>
                </StaggerItem>
              );
            })}
          </Stagger>
        </SectionCard>
      </div>

      {/* Recent orders + point activity */}
      <div className="grid gap-5 lg:grid-cols-2">
        <SectionCard title={t("dash.recentOrders")} icon={Package} className="min-w-0"
          action={<button onClick={() => navigate("/app/orders")} className="group flex shrink-0 items-center gap-1 rounded-full px-2 py-1 text-sm font-medium text-hg-violet hover:bg-brand-50 dark:text-hg-lavender">{t("cta.viewAll")} <ChevronRight size={16} className="transition-transform group-hover:translate-x-0.5" /></button>}>
          {d.recent_orders.length === 0 ? <EmptyState icon={Package} title={t("empty.orders")} ctaLabel={t("cta.shopNow")} onCta={() => navigate("/app/products")} testid="empty-orders" /> : (
            <Stagger className="space-y-2.5">
              {d.recent_orders.map((o) => (
                <StaggerItem key={o.id} className="hg-tile flex items-center justify-between gap-3 p-3.5">
                  <div className="flex min-w-0 items-center gap-3">
                    <span className="hg-icon-chip !h-9 !w-9 shrink-0 !rounded-xl"><Package size={16} /></span>
                    <div className="min-w-0"><div className="truncate font-medium text-ink">{o.order_number}</div><div className="truncate text-xs capitalize text-muted2">{o.status}</div></div>
                  </div>
                  <div className="shrink-0 font-display font-semibold tabular-nums text-ink">{money(o.total)}</div>
                </StaggerItem>
              ))}
            </Stagger>
          )}
        </SectionCard>

        <SectionCard title={t("dash.recentTxns")} icon={Coins} className="min-w-0"
          action={<button onClick={() => navigate("/app/wallet")} className="group flex shrink-0 items-center gap-1 rounded-full px-2 py-1 text-sm font-medium text-hg-violet hover:bg-brand-50 dark:text-hg-lavender">{t("cta.viewAll")} <ChevronRight size={16} className="transition-transform group-hover:translate-x-0.5" /></button>}>
          {d.recent_transactions.length === 0 ? <EmptyState icon={Coins} title={t("empty.wallet")} testid="empty-txns" /> : (
            <Stagger className="space-y-2.5">
              {d.recent_transactions.map((tx) => {
                const credit = tx.direction === "credit";
                return (
                  <StaggerItem key={tx.id} className="hg-tile flex items-center justify-between gap-3 p-3.5">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ring-1 ${credit ? "bg-hg-success/15 text-hg-success ring-hg-success/25" : "bg-danger/10 text-danger ring-danger/25"}`}>
                        {credit ? <ArrowUpRight size={16} /> : <ArrowDownRight size={16} />}
                      </span>
                      <div className="min-w-0"><div className="truncate font-medium text-ink">{t(`txn.${tx.type}`) === `txn.${tx.type}` ? tx.type.replace(/_/g, " ").toLowerCase() : t(`txn.${tx.type}`)}</div><div className="text-xs text-muted2">{(tx.created_at || "").slice(0, 10)}</div></div>
                    </div>
                    <div className={`shrink-0 font-display font-semibold tabular-nums ${credit ? "text-hg-success" : "text-danger"}`}>{credit ? "+" : "-"}{pts(tx.amount)}</div>
                  </StaggerItem>
                );
              })}
            </Stagger>
          )}
        </SectionCard>
      </div>

      {/* Featured products — real catalogue only */}
      {featured.length > 0 && (
        <div data-testid="featured-products">
          <div className="mb-3 flex items-center justify-between">
            <h3 className="flex items-center gap-2.5 font-display text-lg font-semibold text-ink"><span className="hg-icon-chip !h-9 !w-9 !rounded-xl"><ShoppingBag size={18} /></span> {t("nav.products")}</h3>
            <button onClick={() => navigate("/app/products")} className="group flex items-center gap-1 rounded-full px-2 py-1 text-sm font-medium text-hg-lavender hover:bg-brand-50">{t("cta.viewAll")} <ChevronRight size={16} className="transition-transform group-hover:translate-x-0.5" /></button>
          </div>
          <Stagger className="no-scrollbar -mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-3 pt-1">
            {featured.map((p) => {
              const off = p.mrp > p.selling_price ? Math.round((1 - p.selling_price / p.mrp) * 100) : 0;
              return (
                <StaggerItem as="button" key={p.id} {...pressable} onClick={() => navigate(`/app/products/${p.id}`)} className="hg-card hg-lift group w-44 shrink-0 snap-start overflow-hidden text-left" data-testid={`featured-${p.sku}`}>
                  <div className="relative aspect-[4/3] overflow-hidden bg-brand-50">
                    {p.images?.[0] && <img src={p.images[0]} alt={p.name} loading="lazy" className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-110" />}
                    {off > 0 && <span className="hg-off-badge absolute right-2 top-2 rounded-lg px-2 py-0.5 text-xs font-bold shadow-sm">-{off}%</span>}
                  </div>
                  <div className="p-3">
                    <div className="line-clamp-1 text-sm font-medium text-ink">{p.name}</div>
                    <div className="mt-1 flex items-baseline gap-1.5">
                      <span className="font-semibold text-hg-lavender">{money(p.selling_price)}</span>
                      {off > 0 && <span className="text-xs text-muted2 line-through">{money(p.mrp)}</span>}
                    </div>
                  </div>
                </StaggerItem>
              );
            })}
          </Stagger>
        </div>
      )}
    </div>
  );
}


/** Owner decision 5: a CUSTOMER account shops; it has no points, earnings, sharing, KYC or withdrawals. Its home shows its
 *  own orders and the shop, from the same /dashboard data. */
function CustomerHome({ d, featured, money }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const navigate = useNavigate();
  const links = [
    { key: "qa.shop", icon: ShoppingBag, to: "/app/products" },
    { key: "qa.orders", icon: Package, to: "/app/orders" },
    { key: "qa.profile", icon: User, to: "/app/profile" },
    { key: "qa.support", icon: LifeBuoy, to: "/legal/support" },
  ];
  return (
    <div className="space-y-5" data-testid="customer-dashboard">
      <div className="hg-hero hg-sheen relative overflow-hidden rounded-3xl p-6 sm:p-7">
        <h1 className="font-display text-2xl font-semibold sm:text-3xl">{t("dash.greeting")}, {user?.full_name?.split(" ")[0]}</h1>
        <p className="mt-1 text-white/85">{t("cust.homeSub")}</p>
        <Button onClick={() => navigate("/app/products")} className="btn-gold mt-5 rounded-full px-6" data-testid="customer-shop-btn">
          {t("cta.shopNow")} <ArrowRight size={16} className="ml-1.5" />
        </Button>
      </div>
      <Stagger className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {links.map((q) => (
          <StaggerItem as="button" key={q.key} {...pressable} onClick={() => navigate(q.to)} data-testid={`cqa-${q.key.split(".")[1]}`}
            className="hg-tile group flex min-w-0 flex-col items-center gap-2 p-4 text-center text-sm font-medium text-ink hover:bg-brand-50/60">
            <span className="hg-icon-chip !h-10 !w-10"><q.icon size={19} /></span>
            <span className="w-full break-words leading-tight">{t(q.key)}</span>
          </StaggerItem>
        ))}
      </Stagger>
      <SectionCard title={t("dash.recentOrders")} icon={Package} className="min-w-0">
        {d.recent_orders.length === 0 ? <EmptyState icon={Package} title={t("empty.orders")} ctaLabel={t("cta.shopNow")} onCta={() => navigate("/app/products")} testid="customer-empty-orders" /> : (
          <div className="space-y-2.5">
            {d.recent_orders.map((o) => (
              <button key={o.id} onClick={() => navigate(`/app/orders/${o.id}`)} className="hg-tile flex w-full items-center justify-between gap-3 p-3.5 text-left">
                <div className="min-w-0"><div className="truncate font-medium text-ink">{o.order_number}</div><div className="truncate text-xs capitalize text-muted2">{o.status}</div></div>
                <div className="shrink-0 font-display font-semibold tabular-nums text-ink">{money(o.total)}</div>
              </button>
            ))}
          </div>
        )}
      </SectionCard>
      <CampaignBanners />
      <MerchSections />
      {featured.length > 0 && (
        <SectionCard title={t("cust.forYou")} icon={Sparkles} className="min-w-0">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {featured.slice(0, 8).map((p) => (
              <button key={p.id} onClick={() => navigate(`/app/products/${p.id}`)} className="hg-tile overflow-hidden p-0 text-left">
                {p.images?.[0] ? <img src={p.images[0]} alt={p.name} className="aspect-square w-full object-cover" loading="lazy" />
                  : <div className="flex aspect-square w-full items-center justify-center bg-brand-50"><ShoppingBag size={28} className="text-muted2" /></div>}
                <div className="p-2.5"><div className="line-clamp-2 text-sm font-medium text-ink">{p.name}</div>
                  <div className="mt-1 font-display font-semibold tabular-nums text-ink">{money(p.selling_price)}</div></div>
              </button>
            ))}
          </div>
        </SectionCard>
      )}
    </div>
  );
}
