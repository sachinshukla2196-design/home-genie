import { accessPayload, adjustmentsOf, effectivePermissions, groupPermissions, permissionStatus, toggleAdjustment } from "@/lib/staffAccess";

// V6-03: role defaults pre-selected; owner adds or removes; only adjustments are sent (the server resolves and enforces).
const DEF = ["orders.read", "orders.pack", "inventory.read"];

test("ticking a non-default adds it; unticking a default removes it; ticking again undoes", () => {
  let a = { extra: [], removed: [] };
  a = toggleAdjustment(a, DEF, "products.read");
  expect(a).toEqual({ extra: ["products.read"], removed: [] });
  a = toggleAdjustment(a, DEF, "orders.pack");
  expect(a).toEqual({ extra: ["products.read"], removed: ["orders.pack"] });
  expect(effectivePermissions(DEF, a)).toEqual(["inventory.read", "orders.read", "products.read"]);
  expect(permissionStatus("orders.read", DEF, a)).toBe("default");
  expect(permissionStatus("products.read", DEF, a)).toBe("added");
  expect(permissionStatus("orders.pack", DEF, a)).toBe("removed");
  expect(permissionStatus("finance.read", DEF, a)).toBeNull();
  a = toggleAdjustment(toggleAdjustment(a, DEF, "orders.pack"), DEF, "products.read");
  expect(a).toEqual({ extra: [], removed: [] });
});

test("the request carries only adjustments that still apply; custom roles carry their chosen list", () => {
  expect(accessPayload("warehouse_staff", DEF, { extra: ["products.read", "orders.read"], removed: ["orders.pack", "finance.read"] }))
    .toEqual({ role: "warehouse_staff", permissions: [], extra_permissions: ["products.read"], removed_permissions: ["orders.pack"] });
  expect(accessPayload("custom", [], { extra: ["x"], removed: ["y"] }, ["orders.read", "orders.pack"]))
    .toEqual({ role: "custom", permissions: ["orders.pack", "orders.read"], extra_permissions: [], removed_permissions: [] });
  expect(adjustmentsOf({ extra_permissions: ["a"], removed_permissions: ["b"] })).toEqual({ extra: ["a"], removed: ["b"] });
  expect(adjustmentsOf({})).toEqual({ extra: [], removed: [] });
});

test("permissions are grouped by area in catalogue order", () => {
  const g = groupPermissions({ "a.read": { module: "A" }, "b.read": { module: "B" }, "a.edit": { module: "A" } });
  expect(g.map(([m, ps]) => [m, ps.map(([p]) => p)])).toEqual([["A", ["a.read", "a.edit"]], ["B", ["b.read"]]]);
});
