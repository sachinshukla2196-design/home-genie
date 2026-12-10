import React, { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import QRCode from "qrcode";
import { BookOpen, Copy, Facebook, Instagram, Link2, Loader2, Lock, Megaphone, MessageCircle, QrCode, Search, Share2, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { useAuth } from "@/context/AuthContext";
import { useI18n } from "@/context/I18nContext";
import { API, apiError } from "@/lib/api";
import { trackedLinkUrl } from "@/lib/sellerRef";
import { shareTargets } from "@/lib/campaignRef";
import { ActivationCard } from "@/components/ActivationCard";

const rs = (paise) => `₹${(Number(paise || 0) / 100).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const money = (v) => `₹${Number(v || 0).toLocaleString("en-IN")}`;
const PILLARS = ["Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"];
const BTN = "hg-tile inline-flex items-center gap-2 rounded-full px-4 py-2.5 text-sm font-medium text-ink ring-1 ring-transparent transition-colors hover:ring-hg-gold/40 disabled:opacity-50";

/** Programme 08 (Workstream B): the HomeGenie product-sharing and earnings panel. Product links only - the registration (invite)
 *  link is a separate page and earns nothing. Share buttons open the platform; we never say a post was shared unless the device
 *  reports it. Earnings come only from the commission engine. */
const TABS = ["products", "links", "promotions", "earnings"];

export default function Studio() {
  const { user } = useAuth();
  const { t } = useI18n();
  const [params] = useSearchParams();
  const [tab, setTab] = useState(TABS.includes(params.get("tab")) ? params.get("tab") : "products");
  const [share, setShare] = useState(null);       // {name, url}
  const [links, setLinks] = useState(null);
  const loadLinks = useCallback(() => API.get("/homegenie/links").then(({ data }) => setLinks(data)).catch((e) => toast.error(apiError(e))), []);
  useEffect(() => { loadLinks(); }, [loadLinks]);
  const active = user?.role === "distributor" && user?.status === "green";

  return (
    <div className="space-y-5" data-testid="studio-page">
      <PageHeader title={t("st.title")} subtitle={t("st.sub")} icon={Share2} />
      {!active && (
        <div className="space-y-3">
          <div className="hg-card flex items-center gap-3 p-4 text-sm text-ink ring-1 ring-hg-gold/30" data-testid="studio-locked">
            <Lock size={17} className="shrink-0 text-hg-gold" />
            {t("st.locked")}
          </div>
          <ActivationCard compact />
        </div>
      )}
      <InviteCard />
      <Link to="/app/learn" className="hg-card flex items-center gap-3 p-4 text-sm font-medium text-ink hover:ring-1 hover:ring-hg-gold/40" data-testid="studio-learn-link">
        <BookOpen size={18} className="shrink-0 text-hg-gold" /> {t("st.learn")}
      </Link>
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="products" data-testid="studio-tab-products">{t("st.tab.products")}</TabsTrigger>
          <TabsTrigger value="links" data-testid="studio-tab-links">{t("st.tab.links")}</TabsTrigger>
          <TabsTrigger value="promotions" data-testid="studio-tab-promotions">{t("st.tab.promotions")}</TabsTrigger>
          <TabsTrigger value="earnings" data-testid="studio-tab-earnings">{t("st.tab.earnings")}</TabsTrigger>
        </TabsList>
        <TabsContent value="products"><Catalogue onShare={setShare} onLinked={loadLinks} /></TabsContent>
        <TabsContent value="links"><MyLinks data={links} onShare={setShare} /></TabsContent>
        <TabsContent value="promotions"><Promotions onShare={setShare} distributorId={user?.distributor_id} /></TabsContent>
        <TabsContent value="earnings"><Earnings policy={links?.policy} /></TabsContent>
      </Tabs>
      <ShareDialog share={share} onClose={() => setShare(null)} />
    </div>
  );
}

function InviteCard() {
  const { t } = useI18n();
  return (
    <div className="hg-card flex flex-wrap items-center justify-between gap-3 p-4" data-testid="studio-invite-card">
      <div className="flex min-w-0 items-start gap-3">
        <UserPlus size={18} className="mt-0.5 shrink-0 text-hg-gold" />
        <div className="min-w-0 text-sm text-ink">
          <div className="font-semibold">{t("st.invite.t")}</div>
          <div className="text-muted2">{t("st.invite.d")}</div>
        </div>
      </div>
      <Link to="/app/referral" className={BTN} data-testid="studio-invite-link">{t("st.invite.open")}</Link>
    </div>
  );
}

function Catalogue({ onShare, onLinked }) {
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [page, setPage] = useState(1);
  const [d, setD] = useState(null);
  const [busy, setBusy] = useState("");
  const load = useCallback(() => {
    API.get("/homegenie/catalogue", { params: { q: q || undefined, category: cat || undefined, page } })
      .then(({ data }) => setD(data)).catch((e) => toast.error(apiError(e)));
  }, [q, cat, page]);
  useEffect(() => { load(); }, [load]);

  const getLink = async (p) => {
    setBusy(p.id);
    try {
      const { data } = await API.post("/homegenie/links", { product_id: p.id });
      if (data.demo) { toast.info(data.message); return; }
      onShare({ name: p.name, url: trackedLinkUrl(data.link.path), status: data.link.status });
      load(); onLinked();
    } catch (e) { toast.error(apiError(e)); } finally { setBusy(""); }
  };
  if (!d) return <Loader2 className="mt-4 animate-spin text-muted2" />;
  const pages = Math.max(1, Math.ceil(d.total / d.size));
  return (
    <div className="mt-3 space-y-4">
      <div className="flex flex-wrap gap-2">
        <div className="relative min-w-0 flex-1">
          <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted2" />
          <Input value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="Search products" className="h-11 pl-9" aria-label="Search products" data-testid="studio-search" />
        </div>
        <select value={cat} onChange={(e) => { setCat(e.target.value); setPage(1); }} aria-label="Category"
          className="h-11 rounded-xl bg-white px-3 text-sm text-ink ring-1 ring-brand-100 dark:bg-white/5" data-testid="studio-category">
          <option value="">All categories</option>{PILLARS.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </div>
      <p className="text-xs text-muted2" data-testid="studio-earning-note">{d.earning_note}</p>
      {d.demo && <p className="rounded-xl bg-hg-gold/10 p-3 text-sm text-ink" data-testid="studio-demo-note">Demo items are shown because no product is on sale yet. They cannot be bought and their links do not work.</p>}
      {!d.items.length && <p className="text-sm text-muted2" data-testid="studio-empty">No products match. Approved products on sale appear here.</p>}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {d.items.map((p) => (
          <div key={p.id} className="hg-card flex gap-3 p-3" data-testid={`studio-product-${p.id}`}>
            {p.image ? <img src={p.image} alt={p.name} className="h-20 w-20 shrink-0 rounded-xl object-cover" loading="lazy" /> : <div className="h-20 w-20 shrink-0 rounded-xl bg-brand-50" />}
            <div className="min-w-0 flex-1">
              <div className="line-clamp-2 text-sm font-medium text-ink">{p.name}{p.demo && <span className="ml-1 rounded bg-hg-gold/20 px-1.5 text-[11px] font-semibold">Demo</span>}</div>
              {!p.demo && <div className="mt-0.5 font-display font-semibold">{money(p.price)}{!p.in_stock && <span className="ml-2 text-xs font-normal text-danger">Out of stock</span>}</div>}
              {p.earning_estimate_paise != null && <div className="text-xs text-muted2">About {rs(p.earning_estimate_paise)} per paid unit (estimate)</div>}
              <Button size="sm" className="hg-btn mt-2 h-9 rounded-full px-4" disabled={(!d.can_share && !p.demo) || busy === p.id}
                title={!d.can_share && !p.demo ? "Your account must be active to create links" : undefined}
                onClick={() => getLink(p)} data-testid={`studio-getlink-${p.id}`}>
                {busy === p.id ? <Loader2 size={14} className="animate-spin" /> : <Link2 size={14} />}
                <span className="ml-1">{p.link ? "Share my link" : "Get my link"}</span>
              </Button>
            </div>
          </div>
        ))}
      </div>
      {pages > 1 && (
        <div className="flex items-center justify-center gap-2 text-sm">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span className="text-muted2">Page {page} of {pages}</span>
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </div>
  );
}

function MyLinks({ data, onShare }) {
  if (!data) return <Loader2 className="mt-4 animate-spin text-muted2" />;
  return (
    <div className="mt-3 space-y-3">
      <p className="text-xs text-muted2" data-testid="studio-policy">{data.policy?.text}</p>
      <p className="text-xs text-muted2" data-testid="studio-links-note">A link's orders are the orders, for any product, from customers whose first HomeGenie link was this one, placed in their {data.policy?.window_days ?? 15} days. Visits are approximate and never earn.</p>
      {!data.links.length && <p className="text-sm text-muted2" data-testid="studio-links-empty">You have no links yet. Choose a product and tap "Get my link".</p>}
      {data.links.map((lk) => (
        <div key={lk.code} className="hg-card p-4" data-testid={`studio-link-${lk.code}`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold text-ink">{lk.product_name || "Product"}</div>
              <div className="truncate text-xs text-muted2">{trackedLinkUrl(lk.path)}</div>
            </div>
            {lk.product_available
              ? <Button size="sm" className="hg-btn h-9 rounded-full px-4" onClick={() => onShare({ name: lk.product_name, url: trackedLinkUrl(lk.path) })} data-testid={`studio-share-${lk.code}`}><Share2 size={14} /><span className="ml-1">Share</span></Button>
              : <span className="text-xs text-danger" data-testid={`studio-unavailable-${lk.code}`}>{lk.status === "revoked" ? "Stopped by HOME GENIES" : "Product not on sale now"}</span>}
          </div>
          <dl className="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-6">
            <Stat label="Visits (approx.)" value={lk.visits_approx} />
            <Stat label="Orders placed" value={lk.orders_placed} />
            <Stat label="Orders paid" value={lk.orders_paid} />
            <Stat label="Pending" value={rs(lk.pending_paise)} />
            <Stat label="Released" value={rs(lk.released_paise)} />
            <Stat label="Reversed" value={rs(lk.reversed_paise)} />
          </dl>
        </div>
      ))}
    </div>
  );
}

function Stat({ label, value }) {
  return <div className="rounded-xl bg-brand-50/60 p-2 dark:bg-white/5"><dt className="text-muted2">{label}</dt><dd className="font-semibold text-ink tabular-nums">{value}</dd></div>;
}

/** Promotions an admin has published AND allowed HomeGenies to share (server-decided). The link is the promotion's own shop page with
 *  the HomeGenie's code: the server turns it into a signed referral exactly like a product link (homegenie_sharing.ref_visit). */
export function promotionUrl(origin, path, distributorId) {
  const p = path && path.startsWith("/") && !path.startsWith("//") ? path : "/app/products";
  return `${origin}${p}${p.includes("?") ? "&" : "?"}ref=${encodeURIComponent(distributorId || "")}`;
}

function Promotions({ onShare, distributorId }) {
  const [d, setD] = useState(null);
  useEffect(() => { API.get("/homegenie/promotions").then(({ data }) => setD(data)).catch((e) => toast.error(apiError(e))); }, []);
  if (!d) return <Loader2 className="mt-4 animate-spin text-muted2" />;
  return (
    <div className="mt-3 space-y-3" data-testid="studio-promotions">
      <p className="text-xs text-muted2">{d.note}</p>
      {d.can_share && !d.items.length && <p className="text-sm text-muted2" data-testid="studio-promotions-empty">There are no promotions you can share right now. When HOME GENIES allows sharing of a promotion, it appears here.</p>}
      {d.coupons_withheld > 0 && <p className="text-xs text-muted2" data-testid="studio-promotions-withheld">Promotions with a coupon are not shown, because coupons cannot be used at checkout yet.</p>}
      {d.items.map((c) => (
        <div key={c.id} className="hg-card flex flex-wrap items-center gap-3 p-4" data-testid={`studio-promo-${c.id}`}>
          {c.image ? <img src={c.image} alt="" className="h-16 w-24 shrink-0 rounded-xl object-cover" loading="lazy" /> : <span className="hg-icon-chip !h-12 !w-12 shrink-0"><Megaphone size={18} /></span>}
          <div className="min-w-0 flex-1 text-sm">
            <div className="font-semibold text-ink">{c.title}</div>
            {c.subtitle && <div className="text-muted2">{c.subtitle}</div>}
            <div className="text-xs text-muted2">{c.eligibility} · until {new Date(c.ends_at).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}</div>
          </div>
          <Button size="sm" className="hg-btn h-9 rounded-full px-4" onClick={() => onShare({ name: c.title, kind: "promotion", url: promotionUrl(window.location.origin, c.path, distributorId) })} data-testid={`studio-promo-share-${c.id}`}>
            <Share2 size={14} /><span className="ml-1">Share</span>
          </Button>
        </div>
      ))}
    </div>
  );
}

function Earnings({ policy }) {
  const { t } = useI18n();
  const [d, setD] = useState(null);
  useEffect(() => { API.get("/homegenie/earnings").then(({ data }) => setD(data)).catch((e) => toast.error(apiError(e))); }, []);
  if (!d) return <Loader2 className="mt-4 animate-spin text-muted2" />;
  const pts = (paise) => t("hgp.pts", { n: Math.floor(Number(paise || 0) / (d.point_value_paise || 100)).toLocaleString("en-IN") });
  const row = (title, b, id) => (
    <SectionCard title={title} testid={id}>
      <dl className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
        <Stat label={t("hgp.orders")} value={b.orders} /><Stat label={t("hgp.pending")} value={pts(b.pending_paise)} />
        <Stat label={t("hgp.released")} value={pts(b.released_paise)} /><Stat label={t("hgp.reversed")} value={pts(b.reversed_paise)} />
      </dl>
    </SectionCard>
  );
  const e = d.earlier_rules;
  const hasEarlier = e && (e.orders || e.pending_paise || e.released_paise || e.reversed_paise || e.held_paise);
  return (
    <div className="mt-3 space-y-4">
      {row(t("st.earn.benefit"), d.purchase_benefit, "studio-earn-benefit")}
      {row(t("st.earn.referral"), d.referral, "studio-earn-referral")}
      {row(t("st.earn.tracked"), d.via_tracked_links, "studio-earn-links")}
      {hasEarlier ? row(t("st.earn.earlier"), e, "studio-earn-earlier") : null}
      {policy && <p className="text-xs text-muted2">{policy.text}</p>}
      <SectionCard title={t("st.earn.help")} testid="studio-earn-help">
        <dl className="space-y-2 text-sm">
          {[["hgp.pending", "st.earn.pendingD"], ["hgp.released", "st.earn.releasedD"], ["hgp.reversed", "st.earn.reversedD"]].map(([k, v]) => (
            <div key={k}><dt className="font-semibold text-ink">{t(k)}</dt><dd className="text-muted2">{t(v)}</dd></div>
          ))}
        </dl>
        <p className="mt-3 text-xs text-muted2">{t("st.earn.foot")}</p>
      </SectionCard>
    </div>
  );
}

function ShareDialog({ share, onClose }) {
  const [qr, setQr] = useState("");
  const url = share?.url || "";
  const promo = share?.kind === "promotion";
  const text = share ? `Have a look at ${share.name} on HOME GENIES:` : "";
  useEffect(() => {
    setQr("");
    if (url) QRCode.toDataURL(url, { margin: 1, width: 240, color: { dark: "#3B2417", light: "#ffffff" } }).then(setQr).catch(() => {});
  }, [url]);
  if (!share) return null;
  const t = shareTargets(url, text);
  const copy = async (note) => {
    try { await navigator.clipboard.writeText(url); toast.success(note || "Link copied."); }
    catch { toast.error("Copying is blocked in this browser. Select the link and copy it."); }
  };
  const canNative = typeof navigator !== "undefined" && typeof navigator.share === "function";
  const native = async () => {
    try { await navigator.share({ title: share.name, text, url }); toast.success("Passed to the app you chose. Finish sharing there."); }
    catch (e) { if (e?.name !== "AbortError") toast.error("Sharing was not completed."); }
  };
  const instagram = () => (canNative ? native()
    : copy("Instagram has no share link on the web. Your link is copied: paste it into a story link sticker or your bio."));
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md" data-testid="share-dialog">
        <DialogHeader>
          <DialogTitle>Share {share.name}</DialogTitle>
          <DialogDescription>Your personal {promo ? "promotion" : "product"} link. Share it only with people who know you and want to hear from you.</DialogDescription>
        </DialogHeader>
        <div className="flex items-center gap-2">
          <input readOnly value={url} aria-label={promo ? "Your promotion link" : "Your product link"} onFocus={(e) => e.target.select()}
            className="hg-tile h-11 min-w-0 flex-1 rounded-xl px-3 text-sm text-ink outline-none" data-testid="share-url" />
          <Button onClick={() => copy()} className="hg-btn h-11 rounded-xl px-4" data-testid="share-copy"><Copy size={16} /></Button>
        </div>
        <div className="flex flex-wrap gap-2">
          <a href={t.whatsapp} target="_blank" rel="noreferrer" className={BTN} data-testid="share-whatsapp"
            onClick={() => toast.info("WhatsApp is opening. Choose the chat and press Send there.")}><MessageCircle size={16} className="text-hg-success" /> WhatsApp</a>
          <a href={t.facebook} target="_blank" rel="noreferrer" className={BTN} data-testid="share-facebook"
            onClick={() => toast.info("Facebook is opening. Your post is shared only when you post it there.")}><Facebook size={16} /> Facebook</a>
          <button type="button" className={BTN} onClick={instagram} data-testid="share-instagram"><Instagram size={16} /> Instagram</button>
          {canNative && <button type="button" className={BTN} onClick={native} data-testid="share-native"><Share2 size={16} /> More apps</button>}
        </div>
        <div className="flex flex-col items-center gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted2"><QrCode size={14} /> QR code for this {promo ? "promotion" : "product"}</div>
          {qr ? <img src={qr} alt={`QR code for ${share.name}`} className="h-44 w-44 rounded-lg bg-white p-2" data-testid="share-qr" /> : <div className="h-44 w-44 animate-pulse rounded-lg bg-brand-50" />}
          {qr && <a href={qr} download="home-genies-product-qr.png" className="text-sm font-medium text-hg-violet" data-testid="share-qr-download">Download QR</a>}
        </div>
      </DialogContent>
    </Dialog>
  );
}
