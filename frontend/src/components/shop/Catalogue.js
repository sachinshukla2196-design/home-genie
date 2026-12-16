import React, { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { ChevronDown, ChevronLeft, ChevronRight, Search, ShoppingCart, SlidersHorizontal, X, Check } from "lucide-react";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/context/I18nContext";
import { useCart } from "@/context/CartContext";
import { API } from "@/lib/api";

/**
 * The shop catalogue (work order 2026-12-11, Part 5), shared by the public Shop (/shop) and the signed-in app (/app/products).
 * Everything runs on the server (/api/catalog/search, /facets, /tree, /suggest): only approved products on sale are returned, so
 * nothing here can show a hidden product. The URL holds the whole state (search, category, filters, sort, page), so back / forward
 * and shared links work. No ratings, reviews or popularity numbers are shown: the catalogue has none.
 */
export const money = (v) => `₹${Number(v || 0).toLocaleString("en-IN")}`;
const FACETS = ["colour", "size", "material", "fabric"];
const PAGE_SIZE = 24;

function readState(sp) {
  const attrs = {};
  for (const [k, v] of sp.entries()) if (k.startsWith("attr.")) (attrs[k.slice(5)] = attrs[k.slice(5)] || []).push(v);
  return {
    q: sp.get("q") || "", category: sp.get("category") || "", sub: sp.get("sub") || "", sort: sp.get("sort") || "",
    min: sp.get("min") || "", max: sp.get("max") || "", stock: sp.get("stock") === "1", brands: sp.getAll("brand"), attrs,
    page: Math.max(parseInt(sp.get("page") || "1", 10) || 1, 1),
  };
}

export function ProductCard({ p, base, onAdd, added, t, lang }) {
  const navigate = useNavigate();
  const off = p.mrp > p.selling_price ? Math.round((1 - p.selling_price / p.mrp) * 100) : 0;
  const hasVariants = (p.variants || []).length > 0;
  const out = !(p.stock > 0);
  const name = lang === "hi" && p.name_hi ? p.name_hi : p.name;
  const alt = (src) => (p.image_alt && p.image_alt[src]) || name;
  const open = () => navigate(`${base}/${p.id}`);
  return (
    <article className="hg-card hg-lift group flex flex-col overflow-hidden" data-testid={`product-card-${p.sku}`}>
      <button type="button" onClick={open} className="relative block aspect-square overflow-hidden bg-[#FBF6EE] text-left" aria-label={name} data-testid="product-card-image">
        {p.images?.[0] && <img src={p.images[0]} alt={alt(p.images[0])} loading="lazy"
          className={`h-full w-full object-cover transition duration-700 ${p.images[1] ? "group-hover:opacity-0" : "group-hover:scale-105"}`} />}
        {p.images?.[1] && <img src={p.images[1]} alt="" aria-hidden loading="lazy"
          className="absolute inset-0 h-full w-full object-cover opacity-0 transition duration-700 group-hover:opacity-100" />}
        {off > 0 && <span className="hg-off-badge absolute right-2.5 top-2.5 rounded-lg px-2 py-0.5 text-xs font-bold shadow-sm" data-testid={`off-${p.sku}`}>-{off}%</span>}
        {out && <span className="absolute left-2.5 top-2.5 rounded-md bg-[#3B2417]/85 px-2 py-0.5 text-[11px] font-semibold text-[#FBF1DA]">{t("shop.outOfStock")}</span>}
      </button>
      <div className="flex flex-1 flex-col p-3.5 sm:p-4">
        <div className="line-clamp-1 text-[11px] font-semibold uppercase tracking-[0.12em] text-[#9A6A33]">{p.subcategory || p.category}</div>
        <h3 className="mt-1 line-clamp-2 min-h-[2.5rem] text-[15px] font-medium leading-snug text-ink">
          <button type="button" onClick={open} className="text-left hover:underline">{name}</button>
        </h3>
        <div className="mt-2 flex flex-wrap items-baseline gap-x-2">
          <span className="font-display text-lg font-semibold text-[#3B2417] dark:text-hg-lavender">{money(p.selling_price)}</span>
          {off > 0 && <span className="text-sm text-muted2 line-through">{money(p.mrp)}</span>}
        </div>
        <div className="flex-1" />
        <button type="button" disabled={out} onClick={() => (hasVariants ? open() : onAdd(p))} data-testid={`add-cart-${p.sku}`}
          className={`mt-3 inline-flex h-10 w-full items-center justify-center gap-1.5 rounded-full text-sm font-semibold transition ${out ? "cursor-not-allowed bg-brand-50 text-muted2" : hasVariants ? "border-[1.5px] border-[#3B2417]/70 text-[#3B2417] hover:bg-[#F4E6C6]" : "hg-btn"}`}>
          {out ? t("shop.outOfStock") : hasVariants ? t("shop.chooseOptions") : added ? <><Check size={16} aria-hidden /> {t("cta.added")}</> : <><ShoppingCart size={16} aria-hidden /> {t("cta.addToCart")}</>}
        </button>
      </div>
    </article>
  );
}

function CheckList({ title, values, chosen, onToggle, testid }) {
  if (!values || values.length === 0) return null;
  return (
    <fieldset className="border-t border-[#C9A13B]/20 py-4" data-testid={testid}>
      <legend className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-[#9A6A33]">{title}</legend>
      <div className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
        {values.map((v) => (
          <label key={v} className="flex cursor-pointer items-center gap-2.5 rounded-md px-1 py-0.5 text-sm text-ink hover:bg-[#F4E6C6]/60">
            <input type="checkbox" checked={chosen.includes(v)} onChange={() => onToggle(v)} className="h-4 w-4 accent-[#3B2417]" />
            <span className="truncate">{v}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function Catalogue({ base }) {
  const { t, lang } = useI18n();
  const { add } = useCart();
  const navigate = useNavigate();
  const [sp, setSp] = useSearchParams();
  const st = useMemo(() => readState(sp), [sp]);
  const [q, setQ] = useState(st.q);
  const [res, setRes] = useState(null);
  const [facets, setFacets] = useState(null);
  const [tree, setTree] = useState(null);
  const [open, setOpen] = useState({});
  const [sugg, setSugg] = useState(null);
  const [drawer, setDrawer] = useState(false);
  const [added, setAdded] = useState(null);
  const [price, setPrice] = useState({ min: st.min, max: st.max });
  const [retry, setRetry] = useState(0);              // bumped by "Try again" after a failed load
  const first = useRef(true);
  const sort = st.sort || (st.q ? "relevance" : "featured");

  const update = (fn, keepPage = false) => {
    const n = new URLSearchParams(sp);
    fn(n);
    if (!keepPage) n.delete("page");
    setSp(n, { replace: !keepPage });
  };

  // A failed request is shown as an error with a retry, never as an empty catalogue (owner work order 2026-12-15).
  useEffect(() => { API.get("/catalog/tree").then(({ data }) => setTree(data)).catch(() => setTree({ categories: [], total: null, error: true })); }, [retry]);
  useEffect(() => { setQ(st.q); }, [st.q]);
  useEffect(() => { setPrice({ min: st.min, max: st.max }); }, [st.min, st.max]);
  useEffect(() => { if (st.category) setOpen((o) => ({ ...o, [st.category]: true })); }, [st.category]);
  useEffect(() => {                                  // the search box updates the URL a moment after typing stops
    if (first.current) { first.current = false; return undefined; }
    const h = setTimeout(() => { if (q.trim() !== st.q) update((n) => { if (q.trim()) n.set("q", q.trim()); else n.delete("q"); n.delete("sort"); }); }, 350);
    return () => clearTimeout(h);
  }, [q]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (q.trim().length < 2 || q.trim() === st.q) { setSugg(null); return undefined; }
    const h = setTimeout(() => API.get("/catalog/suggest", { params: { q: q.trim() } }).then(({ data }) => setSugg(data)).catch(() => {}), 200);
    return () => clearTimeout(h);
  }, [q, st.q]);
  useEffect(() => {
    setFacets(null);
    API.get("/catalog/facets", { params: st.category ? { category: st.category } : {} }).then(({ data }) => setFacets(data)).catch(() => setFacets({ brands: [], attributes: {}, price: {} }));
  }, [st.category]);
  useEffect(() => {
    setRes(null);
    const params = [["sort", sort], ["page", st.page], ["page_size", PAGE_SIZE]];
    if (st.q) params.push(["q", st.q]);
    if (st.category) params.push(["category", st.category]);
    if (st.sub) params.push(["subcategory", st.sub]);
    if (st.min) params.push(["min_price", st.min]);
    if (st.max) params.push(["max_price", st.max]);
    if (st.stock) params.push(["in_stock", "true"]);
    st.brands.forEach((b) => params.push(["brand", b]));
    Object.entries(st.attrs).forEach(([k, vs]) => vs.forEach((v) => params.push([`attr.${k}`, v])));
    const qs = new URLSearchParams(params.map(([k, v]) => [k, String(v)])).toString();
    API.get(`/catalog/search?${qs}`).then(({ data }) => setRes(data)).catch(() => setRes({ items: [], total: null, pages: 1, error: true }));
  }, [sp, retry]); // eslint-disable-line react-hooks/exhaustive-deps

  const setCategory = (c, s = "") => update((n) => { n.delete("sub"); [...n.keys()].filter((k) => k.startsWith("attr.")).forEach((k) => n.delete(k)); n.delete("brand");
    if (c) n.set("category", c); else n.delete("category"); if (s) n.set("sub", s); });
  const toggleMulti = (key, v) => update((n) => { const cur = n.getAll(key); n.delete(key); (cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v]).forEach((x) => n.append(key, x)); });
  const clearAll = () => { setQ(""); setSp(new URLSearchParams(), { replace: true }); };
  const applyPrice = (e) => { e.preventDefault(); update((n) => { ["min", "max"].forEach((k) => { const v = String(price[k] || "").replace(/[^0-9]/g, ""); if (v) n.set(k, v); else n.delete(k); }); }); };
  const addToCart = (p) => {
    add(p);
    toast.success(t("cta.addToCart"));
    setAdded(p.id);
    setTimeout(() => setAdded((cur) => (cur === p.id ? null : cur)), 1400);
  };

  const chips = [];
  if (st.q) chips.push({ k: "q", label: `“${st.q}”`, rm: () => { setQ(""); update((n) => n.delete("q")); } });
  if (st.category) chips.push({ k: "c", label: st.category, rm: () => setCategory("") });
  if (st.sub) chips.push({ k: "s", label: st.sub, rm: () => update((n) => n.delete("sub")) });
  if (st.min || st.max) chips.push({ k: "p", label: `${st.min ? money(st.min) : "₹0"} – ${st.max ? money(st.max) : "…"}`, rm: () => update((n) => { n.delete("min"); n.delete("max"); }) });
  if (st.stock) chips.push({ k: "st", label: t("shop.inStockOnly"), rm: () => update((n) => n.delete("stock")) });
  st.brands.forEach((b) => chips.push({ k: `b${b}`, label: b, rm: () => toggleMulti("brand", b) }));
  Object.entries(st.attrs).forEach(([k, vs]) => vs.forEach((v) => chips.push({ k: `${k}${v}`, label: `${t(`shop.f.${k}`)}: ${v}`, rm: () => toggleMulti(`attr.${k}`, v) })));

  const total = res ? res.total : null;
  const countText = res?.error ? "" : total === 1 ? t("shop.count1") : t("shop.count", { n: total ?? "…" });

  const panel = (
    <div className="text-sm" data-testid="shop-sidebar">
      <nav aria-label={t("shop.categories")}>
        <div className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-[#9A6A33]">{t("shop.categories")}</div>
        <button type="button" onClick={() => setCategory("")} aria-current={!st.category ? "page" : undefined} data-testid="cat-all"
          className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left ${!st.category ? "bg-[#3B2417] font-semibold text-[#FBF1DA]" : "text-ink hover:bg-[#F4E6C6]/70"}`}>
          <span>{t("shop.allProducts")}</span>{tree && <span className="text-xs opacity-75">{tree.total}</span>}
        </button>
        {!tree && [...Array(4)].map((_, i) => <Skeleton key={i} className="mt-1.5 h-8 rounded-lg" />)}
        {tree?.error && <p className="mt-2 px-2.5 text-xs text-[#A8562F]" role="status" data-testid="tree-error">{t("shop.loadError")}</p>}
        <ul className="mt-1 space-y-0.5">
          {(tree?.categories || []).map((c) => {
            const on = st.category === c.category;
            const id = `subs-${c.category.replace(/[^a-z]/gi, "")}`;
            return (
              <li key={c.category}>
                <div className={`flex items-center rounded-lg ${on && !st.sub ? "bg-[#3B2417] text-[#FBF1DA]" : "text-ink hover:bg-[#F4E6C6]/70"}`}>
                  <button type="button" onClick={() => setCategory(c.category)} aria-current={on && !st.sub ? "page" : undefined} data-testid={`cat-${c.category}`}
                    className={`flex min-w-0 flex-1 items-center justify-between py-2 pl-2.5 pr-1 text-left ${on ? "font-semibold" : ""}`}>
                    <span className="truncate">{c.category}</span><span className="ml-2 text-xs opacity-75">{c.count}</span>
                  </button>
                  {c.subcategories.length > 0 && (
                    <button type="button" onClick={() => setOpen((o) => ({ ...o, [c.category]: !o[c.category] }))} aria-expanded={!!open[c.category]} aria-controls={id}
                      aria-label={t("shop.expand", { c: c.category })} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg" data-testid={`cat-toggle-${c.category}`}>
                      <ChevronDown size={16} className={`transition-transform ${open[c.category] ? "rotate-180" : ""}`} aria-hidden />
                    </button>
                  )}
                </div>
                {open[c.category] && (
                  <ul id={id} className="mb-1 ml-3 mt-0.5 space-y-0.5 border-l border-[#C9A13B]/30 pl-2">
                    {c.subcategories.map((s) => {
                      const son = on && st.sub === s.name;
                      return (
                        <li key={s.name}>
                          <button type="button" onClick={() => setCategory(c.category, s.name)} aria-current={son ? "page" : undefined} data-testid={`sub-${s.name}`}
                            className={`flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left ${son ? "bg-[#F4E6C6] font-semibold text-[#3B2417]" : "text-muted2 hover:bg-[#F4E6C6]/60 hover:text-ink"}`}>
                            <span className="truncate">{s.name}</span><span className="ml-2 text-xs">{s.count}</span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
      </nav>
      <div className="mt-5" data-testid="shop-filters">
        <div className="mb-1 flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-[0.12em] text-[#9A6A33]">{t("shop.filters")}</h2>
          {chips.length > 0 && <button type="button" onClick={clearAll} className="text-xs font-semibold text-[#A8562F] underline-offset-2 hover:underline" data-testid="clear-all-side">{t("shop.clearAll")}</button>}
        </div>
        <form onSubmit={applyPrice} className="border-t border-[#C9A13B]/20 py-4" data-testid="filter-price">
          <div className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-[#9A6A33]">{t("shop.price")}</div>
          <div className="flex items-center gap-2">
            <input inputMode="numeric" value={price.min} onChange={(e) => setPrice((x) => ({ ...x, min: e.target.value }))} aria-label={t("shop.min")} placeholder={facets?.price?.min ? String(Math.floor(facets.price.min)) : t("shop.min")}
              className="hgv-input h-9 w-full min-w-0 rounded-lg px-2.5 text-sm" data-testid="price-min" />
            <span aria-hidden className="text-muted2">–</span>
            <input inputMode="numeric" value={price.max} onChange={(e) => setPrice((x) => ({ ...x, max: e.target.value }))} aria-label={t("shop.max")} placeholder={facets?.price?.max ? String(Math.ceil(facets.price.max)) : t("shop.max")}
              className="hgv-input h-9 w-full min-w-0 rounded-lg px-2.5 text-sm" data-testid="price-max" />
            <button type="submit" className="h-9 shrink-0 rounded-lg bg-[#3B2417] px-3 text-xs font-semibold text-[#FBF1DA]" data-testid="price-apply">{t("shop.apply")}</button>
          </div>
        </form>
        <fieldset className="border-t border-[#C9A13B]/20 py-4">
          <legend className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-[#9A6A33]">{t("shop.availability")}</legend>
          <label className="flex cursor-pointer items-center gap-2.5 text-sm text-ink">
            <input type="checkbox" checked={st.stock} onChange={(e) => update((n) => { if (e.target.checked) n.set("stock", "1"); else n.delete("stock"); })} className="h-4 w-4 accent-[#3B2417]" data-testid="filter-stock" />
            {t("shop.inStockOnly")}
          </label>
        </fieldset>
        <CheckList title={t("shop.brand")} values={facets?.brands} chosen={st.brands} onToggle={(v) => toggleMulti("brand", v)} testid="filter-brand" />
        {FACETS.map((k) => (
          <CheckList key={k} title={t(`shop.f.${k}`)} values={facets?.attributes?.[k]} chosen={st.attrs[k] || []} onToggle={(v) => toggleMulti(`attr.${k}`, v)} testid={`filter-${k}`} />
        ))}
      </div>
    </div>
  );

  return (
    <div className="grid gap-6 lg:grid-cols-[250px_minmax(0,1fr)] lg:gap-8" data-testid="shop-catalogue">
      <aside className="hidden lg:block"><div className="sticky top-24 max-h-[calc(100vh-7rem)] overflow-y-auto pr-1">{panel}</div></aside>
      <Sheet open={drawer} onOpenChange={setDrawer}>
        <SheetContent side="left" className="w-[88vw] max-w-sm overflow-y-auto bg-[#FFFDF8] p-5" data-testid="shop-drawer">
          <SheetHeader className="mb-3 text-left"><SheetTitle>{t("shop.filters")}</SheetTitle><SheetDescription className="sr-only">{t("shop.categories")}</SheetDescription></SheetHeader>
          {panel}
          <button type="button" onClick={() => setDrawer(false)} className="hg-btn sticky bottom-0 mt-4 h-11 w-full rounded-full text-sm font-semibold" data-testid="drawer-show-results">
            {t("shop.showResults", { n: total ?? "…" })}
          </button>
        </SheetContent>
      </Sheet>

      <section className="min-w-0 space-y-4" aria-label={t("shop.title")}>
        <div className="relative flex flex-wrap items-center gap-2" data-testid="shop-tools">
          <div className="relative min-w-0 flex-1 basis-full sm:basis-auto">
            <Search size={17} className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted2" aria-hidden />
            <input type="search" value={q} onChange={(e) => setQ(e.target.value)} onBlur={() => setTimeout(() => setSugg(null), 200)}
              onKeyDown={(e) => { if (e.key === "Enter") { setSugg(null); update((n) => { if (q.trim()) n.set("q", q.trim()); else n.delete("q"); n.delete("sort"); }); } }}
              placeholder={t("shop.search")} aria-label={t("shop.searchLabel")} autoComplete="off"
              className="hgv-input h-11 w-full rounded-full pr-4 text-sm" style={{ paddingLeft: "2.5rem", marginTop: 0 }} data-testid="shop-search" />
            {sugg && (sugg.products.length > 0 || sugg.brands.length > 0) && (
              <div className="absolute left-0 right-0 top-12 z-30 rounded-2xl bg-white p-2 shadow-xl ring-1 ring-brand-100 dark:bg-hg-bg" role="listbox" data-testid="shop-suggest">
                {sugg.products.map((p) => <button key={p.id} role="option" aria-selected="false" onMouseDown={() => navigate(`${base}/${p.id}`)} className="block w-full truncate rounded-lg px-3 py-2 text-left text-sm hover:bg-brand-50">{p.name}</button>)}
                {sugg.brands.map((b) => <button key={b} role="option" aria-selected="false" onMouseDown={() => { setQ(""); setSugg(null); update((n) => { n.delete("q"); n.append("brand", b); }); }} className="block w-full rounded-lg px-3 py-2 text-left text-sm text-muted2 hover:bg-brand-50">{t("shop.brand")}: {b}</button>)}
              </div>
            )}
          </div>
          <button type="button" onClick={() => setDrawer(true)} className="inline-flex h-11 items-center gap-2 rounded-full border-[1.5px] border-[#3B2417]/60 px-4 text-sm font-semibold text-[#3B2417] lg:hidden" data-testid="open-filters">
            <SlidersHorizontal size={16} aria-hidden /> {t("shop.showFilters")}{chips.length > 0 && <span className="rounded-full bg-[#3B2417] px-1.5 text-[11px] text-[#FBF1DA]">{chips.length}</span>}
          </button>
          <label className="ml-auto inline-flex items-center gap-2 text-sm text-muted2">
            <span className="hidden whitespace-nowrap sm:inline">{t("shop.sort")}</span>
            <select value={sort} onChange={(e) => update((n) => n.set("sort", e.target.value))} aria-label={t("shop.sort")} className="hgv-input h-11 rounded-full px-4 text-sm text-ink" data-testid="shop-sort">
              {st.q && <option value="relevance">{t("shop.sort.relevance")}</option>}
              {["featured", "price_asc", "price_desc", "newest", "name"].map((k) => <option key={k} value={k}>{t(`shop.sort.${k}`)}</option>)}
            </select>
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2" data-testid="shop-active">
          <span className="mr-1 text-sm font-medium text-ink" aria-live="polite" data-testid="shop-count">{countText}</span>
          {chips.map((c) => (
            <button key={c.k} type="button" onClick={c.rm} aria-label={t("shop.removeFilter", { f: c.label })} data-testid="active-chip"
              className="inline-flex items-center gap-1 rounded-full bg-[#F4E6C6] px-3 py-1 text-xs font-medium text-[#3B2417] hover:bg-[#EBD7AC]">
              {c.label} <X size={13} aria-hidden />
            </button>
          ))}
          {chips.length > 0 && <button type="button" onClick={clearAll} className="text-xs font-semibold text-[#A8562F] underline-offset-2 hover:underline" data-testid="clear-all">{t("shop.clearAll")}</button>}
        </div>

        {!res ? (
          <div className="grid grid-cols-2 gap-3 sm:gap-5 md:grid-cols-3 2xl:grid-cols-4">{[...Array(8)].map((_, i) => <Skeleton key={i} className="h-80 rounded-3xl" />)}</div>
        ) : res.error ? (
          <div className="hg-card p-10 text-center" role="alert" data-testid="products-error">
            <div className="font-display text-lg font-semibold text-ink">{t("shop.loadError")}</div>
            <p className="mt-1 text-sm text-muted2">{t("shop.loadErrorHint")}</p>
            <button type="button" onClick={() => setRetry((n) => n + 1)} className="hg-btn mt-4 h-10 rounded-full px-5 text-sm font-semibold" data-testid="products-retry">{t("shop.retry")}</button>
          </div>
        ) : res.items.length === 0 ? (
          <div className="hg-card p-10 text-center" data-testid="products-empty">
            <div className="font-display text-lg font-semibold text-ink">{t(chips.length ? "shop.noResults" : "shop.noneOnSale")}</div>
            <p className="mt-1 text-sm text-muted2">{t(chips.length ? "shop.noResultsHint" : "shop.noneOnSaleHint")}</p>
            {chips.length > 0 && <button type="button" onClick={clearAll} className="hg-btn mt-4 h-10 rounded-full px-5 text-sm font-semibold">{t("shop.clearAll")}</button>}
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-3 sm:gap-5 md:grid-cols-3 2xl:grid-cols-4" data-testid="shop-grid">
            {res.items.map((p) => <ProductCard key={p.id} p={p} base={base} onAdd={addToCart} added={added === p.id} t={t} lang={lang} />)}
          </div>
        )}

        {res && res.pages > 1 && (
          <nav className="flex items-center justify-center gap-3 pt-2 text-sm" aria-label={t("shop.page", { p: st.page, n: res.pages })} data-testid="shop-pager">
            <button type="button" disabled={st.page <= 1} onClick={() => { update((n) => n.set("page", String(st.page - 1)), true); window.scrollTo({ top: 0 }); }}
              className="inline-flex h-10 items-center gap-1 rounded-full border border-[#3B2417]/30 px-4 disabled:opacity-40"><ChevronLeft size={16} aria-hidden /> {t("shop.prev")}</button>
            <span className="text-muted2">{t("shop.page", { p: st.page, n: res.pages })}</span>
            <button type="button" disabled={st.page >= res.pages} onClick={() => { update((n) => n.set("page", String(st.page + 1)), true); window.scrollTo({ top: 0 }); }}
              className="inline-flex h-10 items-center gap-1 rounded-full border border-[#3B2417]/30 px-4 disabled:opacity-40">{t("shop.next")} <ChevronRight size={16} aria-hidden /></button>
          </nav>
        )}
      </section>
    </div>
  );
}
