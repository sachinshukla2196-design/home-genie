import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { ProductCard, money } from "./Catalogue";
import { translations } from "@/i18n/translations";

jest.mock("react-router-dom", () => ({ useNavigate: () => jest.fn(), useSearchParams: () => [new URLSearchParams(), jest.fn()] }));
jest.mock("@/lib/api", () => ({ API: { get: jest.fn(() => Promise.resolve({ data: {} })) } }));

const t = (k, v) => (translations.en[k] || k).replace(/\{(\w+)\}/g, (_, x) => String((v || {})[x] ?? ""));
const base = { id: "p1", sku: "DEMO-1", name: "Linen Saree", category: "Sarees", subcategory: "Linen", selling_price: 1399, mrp: 1799,
  stock: 5, images: ["/demo/a.webp", "/demo/a-detail.webp"], image_alt: { "/demo/a.webp": "Illustration of a linen saree" } };
const card = (p) => renderToStaticMarkup(<ProductCard p={p} base="/shop" onAdd={() => {}} added={false} t={t} lang="en" />);

test("a simple product can be added to the cart, with its discount and descriptive image text", () => {
  const html = card(base);
  expect(html).toContain("Add to Cart");
  expect(html).toContain("-22%");
  expect(html).toContain('alt="Illustration of a linen saree"');
  expect(html).toContain("₹1,399");
});

test("a product with variants asks the shopper to choose first; an out-of-stock one cannot be added", () => {
  expect(card({ ...base, variants: [{ sku: "DEMO-1-M", attributes: { size: "M" }, stock: 2 }] })).toContain("Choose options");
  const out = card({ ...base, stock: 0 });
  expect(out).toContain("Out of stock");
  expect(out).toMatch(/<button[^>]*disabled=""[^>]*data-testid="add-cart-DEMO-1"/);
});

test("no ratings, reviews or popularity figures are shown", () => {
  expect(card(base)).not.toMatch(/rating|review|★|bestseller|sold/i);
  expect(money(2500)).toBe("₹2,500");
});

test("every shop string exists in English and Hindi", () => {
  const keys = Object.keys(translations.en).filter((k) => k.startsWith("shop."));
  expect(keys.length).toBeGreaterThan(50);
  for (const k of keys) expect(translations.hi[k]).toBeTruthy();
});
