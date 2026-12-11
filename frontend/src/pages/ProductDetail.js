import React, { useEffect, useState } from "react";
import { Link, useParams, useNavigate, useLocation } from "react-router-dom";
import { motion, AnimatePresence } from "framer-motion";
import { toast } from "sonner";
import { ArrowLeft, Check, Minus, Plus, ShoppingCart, Zap, PackageX, Share2, ChevronRight, Tag } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/EmptyState";
import { Stagger, StaggerItem, pressable } from "@/components/motion";
import { useI18n } from "@/context/I18nContext";
import { useCart } from "@/context/CartContext";
import { useAuth } from "@/context/AuthContext";
import { trackedLinkUrl } from "@/lib/sellerRef";
import { WishButton } from "@/components/WishButton";
import { RelatedProducts } from "@/components/RelatedProducts";
import { API, apiError } from "@/lib/api";

// Labels for the category attributes shown under "Product details" (keys from backend catalogue_templates.py). Unknown keys fall
// back to a readable version of the key. Internal / compliance-only keys are not shown to shoppers.
const ATTR_LABEL = {
  fabric: "Fabric", weave_style: "Weave / technique", pattern: "Pattern", colour: "Colour", length_m: "Saree length", blouse_piece: "Blouse piece",
  blouse_length_m: "Blouse piece length", included_accessories: "Also included", occasion: "Occasion", care_instructions: "Care",
  origin: "Region", country_of_origin: "Country of origin", product_type: "Type", gender: "Made for", fit: "Fit", style: "Style",
  material: "Material", size: "Size", size_chart: "Size chart", net_quantity: "Net quantity", skin_type: "Skin type", hair_type: "Hair type",
  shade: "Shade", ingredients: "Ingredients", directions: "How to use", warnings: "Warnings", shelf_life_months: "Shelf life",
  storage_instructions: "Storage", manufacturer: "Manufacturer", quantity: "Pack contents", dimensions: "Dimensions", weight_g: "Weight",
  capacity: "Capacity", usage_instructions: "How to use", safety_info: "Safety", warranty: "Warranty",
};
const HIDDEN_ATTRS = new Set(["batch_no", "expiry_date", "licence_number", "manufacturer_address", "importer_details"]);
const UNIT = { length_m: " m", blouse_length_m: " m", weight_g: " g", shelf_life_months: " months" };

export default function ProductDetail() {
  const { id } = useParams();
  const { pathname } = useLocation();
  const base = pathname.startsWith("/shop") ? "/shop" : "/app/products";      // the public shop or the signed-in app
  const { t, lang } = useI18n();
  const { add } = useCart();
  const navigate = useNavigate();
  const [p, setP] = useState(null);
  const [failed, setFailed] = useState(false);
  const [qty, setQty] = useState(1);
  const [picked, setPicked] = useState({});
  const [added, setAdded] = useState(false);
  const [img, setImg] = useState(0);
  const [offers, setOffers] = useState(null);
  const sym = "₹";

  useEffect(() => {
    setP(null); setFailed(false); setImg(0); setVsku(""); setQty(1); setOffers(null);
    API.get(`/products/${id}`).then(({ data }) => setP(data)).catch(() => setFailed(true));
    API.get(`/promotions/for-product/${id}`).then(({ data }) => setOffers(data)).catch(() => setOffers(null));
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  const money = (v) => `${sym}${Number(v).toLocaleString("en-IN")}`;
  // CAT-01: products with real variants (own SKU, price, stock) are bought by variant SKU; the server requires it.
  const [vsku, setVsku] = useState("");
  const { user } = useAuth();
  // HG-01: an activated HomeGenie shares THIS product with their own link; if the customer's first paid purchase comes through it
  // (within 15 days of opening it), that HomeGenie becomes the customer's referral winner and earns 10% on their purchases.
  const canShare = user?.role === "distributor" && user?.status === "green" && !!user?.distributor_id;
  // Programme 08: the HomeGenie's tracked link for this product (/s/<code>, no member ID in the URL). More options: /app/studio.
  const share = async () => {
    let url;
    try { url = trackedLinkUrl((await API.post("/homegenie/links", { product_id: p.id })).data.link.path); }
    catch (err) { toast.error(apiError(err)); return; }
    try {
      if (navigator.share) { await navigator.share({ title: p.name, url }); toast.success("Passed to the app you chose. Finish sharing there."); return; }
      await navigator.clipboard.writeText(url);
      toast.success("Your product link is copied.");
    } catch (err) { if (err?.name !== "AbortError") toast.error("Could not share. Copy this link: " + url); }
  };
  const variants = p?.variants || [];
  const chosen = variants.find((x) => x.sku === vsku);
  const vName = (x) => Object.values(x.attributes || {}).join(" / ") || x.sku;
  const variantLabel = () => chosen ? vName(chosen)
    : (p?.options || []).map((o) => `${o.name}: ${picked[o.name] || ""}`).filter((x) => !x.endsWith(": ")).join(" / ");
  const missingChoice = () => (variants.length > 0 ? !chosen
    : (p?.options || []).some((o) => (o.values || []).length > 0 && !picked[o.name]));
  const guard = () => { if (missingChoice()) { toast.error(t("product.chooseOptions")); return false; } return true; };
  const unitPrice = chosen?.price || p?.selling_price;
  const unitMrp = chosen?.mrp || p?.mrp;
  const addLine = () => add(p, qty, variantLabel(), chosen ? chosen.sku : "", unitPrice);

  const backBtn = (
    <button onClick={() => navigate(base)} className="group mb-4 inline-flex items-center gap-1.5 rounded-full px-2 py-1 text-sm font-medium text-muted2 transition-colors hover:bg-brand-50 hover:text-ink" data-testid="back-products">
      <ArrowLeft size={16} className="transition-transform group-hover:-translate-x-0.5" /> {t("cta.back")}
    </button>
  );

  if (!p && failed) return (
    <div className="mx-auto max-w-lg">
      {backBtn}
      <EmptyState icon={PackageX} title={t("product.unavailable")} ctaLabel={t("cta.shopNow")} onCta={() => navigate(base)} testid="product-unavailable" />
    </div>
  );

  if (!p) return (
    <div className="grid gap-6 lg:grid-cols-2 lg:gap-8">
      <Skeleton className="aspect-square w-full rounded-3xl" />
      <div className="space-y-4">
        <Skeleton className="h-5 w-24 rounded-full" />
        <Skeleton className="h-9 w-3/4 rounded-xl" />
        <Skeleton className="h-8 w-40 rounded-xl" />
        <Skeleton className="h-24 w-full rounded-2xl" />
        <Skeleton className="h-11 w-full rounded-full" />
      </div>
    </div>
  );

  const off = unitMrp > unitPrice ? Math.round((1 - unitPrice / unitMrp) * 100) : 0;
  const images = (p.images || []).filter(Boolean);
  const altOf = (src) => (p.image_alt && p.image_alt[src]) || p.name;
  const stockNow = chosen ? chosen.stock : variants.length > 0 ? variants.reduce((s, x) => s + (x.stock || 0), 0) : p.stock;
  const out = !(stockNow > 0);
  const name = lang === "hi" && p.name_hi ? p.name_hi : p.name;
  const fmt = (k, v) => (typeof v === "boolean" ? (v ? t("shop.yes") : t("shop.no")) : Array.isArray(v) ? v.join(", ") : `${v}${UNIT[k] || ""}`);
  const details = Object.entries(p.attributes || {}).filter(([k, v]) => !HIDDEN_ATTRS.has(k) && v !== "" && v !== null && !(Array.isArray(v) && !v.length));
  const buyNow = () => { if (!guard()) return; addLine(); navigate(user ? "/app/cart" : "/login?next=/app/cart"); };
  const crumbQ = (k, v) => `${base}?${new URLSearchParams(k === "sub" ? { category: p.category, sub: v } : { category: v }).toString()}`;

  const addToCart = () => {
    if (!guard()) return;
    addLine();
    toast.success(t("cta.addToCart"));
    setAdded(true);
    setTimeout(() => setAdded(false), 1400);
  };

  return (
    <div>
      <nav aria-label={t("shop.breadcrumb")} className="mb-4 hidden text-sm text-muted2 sm:block" data-testid="product-breadcrumbs">
        <ol className="flex flex-wrap items-center gap-1">
          <li><Link to={base} className="hover:text-ink hover:underline">{t("shop.title")}</Link></li>
          {p.category && <li className="flex items-center gap-1"><ChevronRight size={14} aria-hidden /><Link to={crumbQ("category", p.category)} className="hover:text-ink hover:underline">{p.category}</Link></li>}
          {p.subcategory && <li className="flex items-center gap-1"><ChevronRight size={14} aria-hidden /><Link to={crumbQ("sub", p.subcategory)} className="hover:text-ink hover:underline">{p.subcategory}</Link></li>}
          <li className="flex min-w-0 items-center gap-1"><ChevronRight size={14} aria-hidden /><span aria-current="page" className="truncate text-ink">{name}</span></li>
        </ol>
      </nav>
      <div className="sm:hidden">{backBtn}</div>
      <div className="grid gap-6 lg:grid-cols-2 lg:gap-8">
        <motion.div initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
          className="space-y-3 lg:sticky lg:top-24 lg:self-start" data-testid="product-gallery">
          <div className="hg-card relative aspect-square overflow-hidden !rounded-3xl bg-[#FBF6EE]">
            {images[img] && <img src={images[img]} alt={altOf(images[img])} className="h-full w-full object-cover" data-testid="gallery-main" />}
            {off > 0 && <span className="hg-off-badge absolute right-3 top-3 rounded-lg px-2.5 py-1 text-sm font-bold shadow-sm">-{off}%</span>}
            {images.length > 1 && <span className="absolute bottom-3 left-3 rounded-full bg-[#3B2417]/75 px-2.5 py-0.5 text-xs font-medium text-[#FBF1DA]" aria-live="polite">{t("shop.image", { n: img + 1, t: images.length })}</span>}
          </div>
          {images.length > 1 && (
            <div className="flex gap-2.5" role="group" aria-label={t("shop.details")}>
              {images.map((src, i) => (
                <button key={src} type="button" onClick={() => setImg(i)} aria-label={t("shop.showImage", { n: i + 1 })} aria-pressed={img === i} data-testid={`gallery-thumb-${i}`}
                  className={`h-20 w-20 overflow-hidden rounded-xl bg-[#FBF6EE] ring-2 transition sm:h-24 sm:w-24 ${img === i ? "ring-[#3B2417]" : "ring-transparent hover:ring-[#C9A13B]/60"}`}>
                  <img src={src} alt="" className="h-full w-full object-cover" />
                </button>
              ))}
            </div>
          )}
        </motion.div>

        <Stagger className="hg-card min-w-0 space-y-5 p-5 sm:p-6">
          <StaggerItem>
            {p.category && <span className="inline-flex rounded-full bg-[#F4E6C6] px-3 py-1 text-xs font-semibold text-[#3B2417]">{[p.category, p.subcategory].filter(Boolean).join(" · ")}</span>}
            <h1 className="hg-keep-h1 mt-3 break-words font-display text-2xl font-semibold text-ink sm:text-3xl">{name}</h1>
            {p.brand && <div className="mt-1 text-sm text-muted2">{p.brand}</div>}
            <div className="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <span className="font-display text-3xl font-semibold tabular-nums text-hg-violet dark:text-hg-lavender">{money(unitPrice)}</span>
              {off > 0 && <span className="text-lg text-muted2 line-through">{money(unitMrp)}</span>}
              {off > 0 && <span className="rounded-full bg-hg-success/15 px-2.5 py-0.5 text-xs font-semibold text-hg-success ring-1 ring-hg-success/25">{off}% OFF</span>}
            </div>
            <div className={`mt-2 text-sm font-semibold ${out ? "text-danger" : stockNow <= 5 ? "text-[#A8562F]" : "text-hg-success"}`} data-testid="product-availability">
              {out ? t("shop.outOfStock") : stockNow <= 5 ? t("shop.onlyLeft", { n: stockNow }) : t("shop.inStock")}
            </div>
          </StaggerItem>

          <StaggerItem>
            <p className="break-words leading-relaxed text-muted2">{lang === "hi" && p.description_hi ? p.description_hi : p.description}</p>
            <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted2">
              <span className="hg-tile rounded-full px-3 py-1">GST: {p.gst_percent}%</span>
              <span className="hg-tile rounded-full px-3 py-1">SKU: {chosen ? chosen.sku : p.sku}</span>
            </div>
            {(p.highlights || []).length > 0 && (
              <div className="mt-4" data-testid="product-highlights">
                <div className="text-xs font-semibold uppercase tracking-wide text-muted2">{t("shop.highlights")}</div>
                <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-sm text-ink">{p.highlights.map((h) => <li key={h}>{h}</li>)}</ul>
              </div>
            )}
          </StaggerItem>

          {offers && offers.offers.length > 0 && (
            <StaggerItem data-testid="product-offers">
              <div className="rounded-2xl border border-[#C9A13B]/40 bg-[#FBF1DA]/60 p-4">
                <div className="flex items-center gap-2 text-sm font-semibold text-[#3B2417]"><Tag size={16} aria-hidden /> {t("shop.offers")}</div>
                <ul className="mt-2 space-y-2">
                  {offers.offers.map((o) => (
                    <li key={o.campaign_id} className="text-sm">
                      <div className="font-medium text-ink">{o.title}</div>
                      {o.summary && <div className="text-muted2">{o.summary}</div>}
                      <div className="text-xs text-muted2">
                        {o.min_order_paise > 0 && <span className="mr-2">{t("shop.minOrder", { v: money(o.min_order_paise / 100) })}</span>}
                        {o.ends_at && t("shop.offerEnds", { d: new Date(o.ends_at).toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", { day: "numeric", month: "short", year: "numeric" }) })}
                      </div>
                    </li>
                  ))}
                </ul>
                <p className="mt-2 text-xs text-muted2">{t("shop.offersNote")}</p>
              </div>
            </StaggerItem>
          )}

          {variants.length > 0 && (
            <StaggerItem data-testid="variant-skus">
              <div className="text-xs font-semibold uppercase tracking-wide text-muted2">Choose an option</div>
              <div className="mt-2 flex flex-wrap gap-2">
                {variants.map((x) => {
                  const out = !(x.stock > 0);
                  const active = vsku === x.sku;
                  return (
                    <button key={x.sku} type="button" disabled={out} onClick={() => setVsku(x.sku)} aria-pressed={active}
                      data-testid={`variant-sku-${x.sku}`}
                      className={`rounded-full px-4 py-2 text-sm font-medium transition-colors ${active ? "hg-chip-on text-white" : "hg-chip-off"} ${out ? "cursor-not-allowed opacity-50 line-through" : ""}`}>
                      {vName(x)}{x.price && x.price !== p.selling_price ? ` · ${money(x.price)}` : ""}{out ? " · out of stock" : ""}
                    </button>
                  );
                })}
              </div>
            </StaggerItem>
          )}

          {variants.length === 0 && (p.options || []).length > 0 && (
            <StaggerItem className="space-y-4" data-testid="variant-options">
              {(p.options || []).map((opt) => (
                <div key={opt.name}>
                  <div className="text-xs font-semibold uppercase tracking-wide text-muted2">{opt.name}</div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {(opt.values || []).map((v) => {
                      const active = picked[opt.name] === v;
                      return (
                        <motion.button key={v} type="button" whileTap={{ scale: 0.94 }} onClick={() => setPicked((x) => ({ ...x, [opt.name]: v }))}
                          data-testid={`variant-${opt.name}-${v}`} aria-pressed={active}
                          className={`relative rounded-full px-4 py-2 text-sm font-medium transition-colors ${active ? "text-white" : "hg-chip-off"}`}>
                          {active && <motion.span layoutId={`opt-pill-${opt.name}`} className="hg-chip-on absolute inset-0 rounded-full" transition={{ type: "spring", stiffness: 480, damping: 34 }} />}
                          <span className="relative">{v}</span>
                        </motion.button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </StaggerItem>
          )}

          <StaggerItem>
            <div className="text-xs font-semibold uppercase tracking-wide text-muted2">{t("cart.qty")}</div>
            <div className="hg-tile mt-2 inline-flex items-center rounded-full p-1">
              <motion.button whileTap={{ scale: 0.88 }} onClick={() => setQty((q) => Math.max(1, q - 1))} aria-label="Decrease quantity"
                className="flex h-9 w-9 items-center justify-center rounded-full text-ink transition-colors hover:bg-brand-50" data-testid="qty-minus"><Minus size={16} /></motion.button>
              <span className="w-10 text-center font-semibold tabular-nums text-ink" data-testid="qty-value">{qty}</span>
              <motion.button whileTap={{ scale: 0.88 }} onClick={() => setQty((q) => q + 1)} aria-label="Increase quantity"
                className="flex h-9 w-9 items-center justify-center rounded-full text-ink transition-colors hover:bg-brand-50" data-testid="qty-plus"><Plus size={16} /></motion.button>
            </div>
          </StaggerItem>

          <StaggerItem className="grid gap-3 sm:grid-cols-2">
            <motion.div {...pressable}>
              <Button onClick={addToCart} disabled={out} className="hg-btn h-11 w-full overflow-hidden rounded-full px-6" data-testid="detail-add-cart">
                <AnimatePresence mode="wait" initial={false}>
                  {added ? (
                    <motion.span key="ok" className="inline-flex items-center gap-1.5" initial={{ y: 14, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: -14, opacity: 0 }}>
                      <Check size={16} /> {t("cta.added")}
                    </motion.span>
                  ) : (
                    <motion.span key="add" className="inline-flex items-center gap-1.5" initial={{ y: 14, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: -14, opacity: 0 }}>
                      <ShoppingCart size={16} /> {t("cta.addToCart")}
                    </motion.span>
                  )}
                </AnimatePresence>
              </Button>
            </motion.div>
            <motion.div {...pressable}>
              <Button onClick={buyNow} disabled={out} variant="outline"
                className="h-11 w-full rounded-full border-brand-50 bg-transparent px-6 text-ink" data-testid="detail-buy-now">
                <Zap size={16} className="mr-1.5" /> {t("cta.buyNow")}
              </Button>
            </motion.div>
          </StaggerItem>
          {!user && <StaggerItem><p className="text-xs text-muted2" data-testid="login-to-buy">{t("shop.loginToBuy")}</p></StaggerItem>}
          <StaggerItem><WishButton productId={p.id} /></StaggerItem>
          {canShare && (
            <StaggerItem>
              <Button type="button" variant="outline" onClick={share} className="h-11 w-full rounded-full border-hg-gold/40 bg-transparent text-ink sm:w-auto sm:px-6" data-testid="share-product">
                <Share2 size={16} className="mr-2" aria-hidden /> Share this product
              </Button>
              <p className="mt-1.5 text-xs text-muted2">Orders placed through your link are credited to you once they qualify. <Link to="/app/studio" className="font-medium text-hg-violet">More sharing options</Link></p>
            </StaggerItem>
          )}
          {details.length > 0 && (
            <StaggerItem data-testid="product-details">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-muted2">{t("shop.details")}</h2>
              <dl className="mt-2 divide-y divide-[#C9A13B]/15 rounded-2xl ring-1 ring-[#C9A13B]/25">
                {details.map(([k, v]) => (
                  <div key={k} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3 px-4 py-2.5 text-sm">
                    <dt className="text-muted2">{ATTR_LABEL[k] || k.replace(/_/g, " ")}</dt>
                    <dd className="break-words text-ink">{fmt(k, v)}</dd>
                  </div>
                ))}
              </dl>
            </StaggerItem>
          )}
        </Stagger>
      </div>
      <div className="mt-8"><RelatedProducts productId={p.id} base={base} /></div>
    </div>
  );
}
