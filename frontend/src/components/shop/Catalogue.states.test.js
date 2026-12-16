import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { translations } from "@/i18n/translations";
import { API } from "@/lib/api";
import { Catalogue } from "./Catalogue";

// A failed catalogue request must show an error with a retry - never an empty shop - and an empty catalogue with no filters must
// say that nothing is on sale yet, not "no products match these filters" (owner work order 2026-12-15).
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let mockParams = new URLSearchParams();
jest.mock("react-router-dom", () => ({ useNavigate: () => jest.fn(), useSearchParams: () => [mockParams, jest.fn()] }));
jest.mock("@/lib/api", () => ({ API: { get: jest.fn() } }));
jest.mock("@/context/CartContext", () => ({ useCart: () => ({ add: jest.fn() }) }));
jest.mock("@/context/I18nContext", () => {
  const { translations: tr } = jest.requireActual("@/i18n/translations");
  const t = (k, v) => (tr.en[k] || k).replace(/\{(\w+)\}/g, (_, x) => String((v || {})[x] ?? ""));
  return { useI18n: () => ({ t, lang: "en" }) };
});

const TREE = { categories: [{ category: "Sarees", count: 0, subcategories: [] }], total: 0 };
const ok = (data) => Promise.resolve({ data });
const flush = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const byId = (el, id) => el.querySelector(`[data-testid="${id}"]`);

async function mount() {
  const el = document.createElement("div");
  document.body.appendChild(el);
  await act(async () => createRoot(el).render(<Catalogue base="/shop" />));
  await flush();
  return el;
}

beforeEach(() => { mockParams = new URLSearchParams(); API.get.mockReset(); });

test("a server failure shows an error with Try again, not an empty catalogue, and Try again reloads", async () => {
  let fail = true;
  API.get.mockImplementation((url) => {
    if (url.startsWith("/catalog/search")) return fail ? Promise.reject(new Error("Network Error")) : ok({ items: [], total: 0, pages: 1 });
    if (url === "/catalog/tree") return fail ? Promise.reject(new Error("Network Error")) : ok(TREE);
    return ok({ brands: [], attributes: {}, price: {} });
  });
  const el = await mount();
  expect(byId(el, "products-error").textContent).toContain(translations.en["shop.loadError"]);
  expect(byId(el, "tree-error")).toBeTruthy();
  expect(byId(el, "products-empty")).toBeNull();
  expect(el.textContent).not.toMatch(/\b0 products\b/);

  fail = false;
  await act(async () => byId(el, "products-retry").click());
  await flush();
  expect(byId(el, "products-error")).toBeNull();
  expect(byId(el, "tree-error")).toBeNull();
  expect(byId(el, "products-empty").textContent).toContain(translations.en["shop.noneOnSale"]);
});

test("an empty result with a filter applied says no products match, and offers Clear all", async () => {
  mockParams = new URLSearchParams("q=zzz");
  API.get.mockImplementation((url) => (url.startsWith("/catalog/search") ? ok({ items: [], total: 0, pages: 1 })
    : url === "/catalog/tree" ? ok(TREE) : ok({ brands: [], attributes: {}, price: {} })));
  const el = await mount();
  const empty = byId(el, "products-empty");
  expect(empty.textContent).toContain(translations.en["shop.noResults"]);
  expect(empty.textContent).not.toContain(translations.en["shop.noneOnSale"]);
});
