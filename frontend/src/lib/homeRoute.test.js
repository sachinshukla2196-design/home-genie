import { afterLoginRoute, homeRouteFor } from "@/lib/homeRoute";

const shopper = { role: "distributor" };

test("a shopper returns to an internal shop or app page after login", () => {
  expect(afterLoginRoute(shopper, "?next=/app/cart")).toBe("/app/cart");
  expect(afterLoginRoute(shopper, "?next=/shop/abc-123")).toBe("/shop/abc-123");
  expect(afterLoginRoute({ role: "customer" }, "?next=%2Fshop%3Fcategory%3DSarees")).toBe("/shop?category=Sarees");
});

test("anything else is ignored and the user goes home", () => {
  for (const bad of ["?next=https://evil.example/app", "?next=//evil.example/app", "?next=/admin", "?next=/vendor/dashboard",
                     "?next=javascript:alert(1)", "?next=/app//evil.example", "", "?next="]) {
    expect(afterLoginRoute(shopper, bad)).toBe("/app/dashboard");
  }
  expect(afterLoginRoute({ role: "admin" }, "?next=/app/cart")).toBe("/admin");
  expect(afterLoginRoute({ role: "vendor" }, "?next=/app/cart")).toBe("/vendor");
  expect(homeRouteFor(null)).toBe("/login");
});
