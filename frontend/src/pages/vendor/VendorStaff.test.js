import React, { act } from "react";
import { createRoot } from "react-dom/client";

// V6-03: the staff screen pre-selects the role's defaults and labels added / removed permissions; the request carries only the
// adjustments (the server validates and enforces them).
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock("@/lib/api", () => ({ API: { get: (...a) => mockGet(...a), post: (...a) => mockPost(...a), put: (...a) => mockPut(...a), delete: jest.fn() },
  apiError: () => "error" }));
jest.mock("@/context/I18nContext", () => ({ useI18n: () => ({ t: (k) => k, lang: "en" }) }));
jest.mock("@/components/PageHeader", () => ({
  PageHeader: ({ title }) => <h1>{title}</h1>,
  SectionCard: ({ title, children, testid }) => <section data-testid={testid}><h2>{title}</h2>{children}</section>,
}));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
const VendorStaff = require("@/pages/vendor/VendorStaff").default;

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const INFO = {
  "products.read": { module: "Products", label: "See products", risk: "low", description: "d" },
  "inventory.read": { module: "Inventory", label: "See stock", risk: "low", description: "d" },
  "orders.read": { module: "Orders", label: "See orders", risk: "medium", description: "d" },
  "orders.pack": { module: "Orders", label: "Mark orders packed", risk: "low", description: "d" },
  "finance.read": { module: "Money", label: "See earnings", risk: "high", description: "d" },
};
const MEMBER = { id: "m1", name: "Asha", mobile: "******1234", role: "warehouse_staff", status: "active", invited_at: null,
  permissions: ["orders.read", "orders.pack", "inventory.read", "products.read"], effective_permissions: ["inventory.read", "orders.pack", "orders.read", "products.read"],
  role_defaults: ["inventory.read", "orders.pack", "orders.read"], extra_permissions: ["products.read"], removed_permissions: [] };
const DATA = {
  staff: [MEMBER], presets: { store_manager: [], warehouse_staff: [], finance_viewer: [] }, permissions: Object.keys(INFO), permission_info: INFO,
  preset_info: { store_manager: { label: "Store manager", description: "Runs the store." }, warehouse_staff: { label: "Warehouse staff", description: "Picks and packs." }, finance_viewer: { label: "Finance viewer", description: "Money." } },
  preset_effective: { store_manager: ["orders.read", "products.read"], warehouse_staff: ["inventory.read", "orders.pack", "orders.read"], finance_viewer: ["finance.read"] },
  grantable: Object.keys(INFO), adjustments_supported: true,
};

async function mount() {
  mockGet.mockResolvedValue({ data: DATA });
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => { root.render(<VendorStaff />); });
  await act(async () => { await Promise.resolve(); });
  return { el, unmount: () => act(() => root.unmount()) };
}
const q = (el, id) => el.querySelector(`[data-testid="${id}"]`);
const status = (el, scope, p) => q(el, scope).querySelector(`[data-testid="staff-perm-row-${p}"]`).getAttribute("data-status");
const tick = (el, scope, p) => act(async () => { q(el, scope).querySelector(`[data-testid="staff-perm-${p}"]`).click(); });

test("inviting: role defaults are ticked, extra ticks are 'added', unticked defaults are 'removed', and only those are sent", async () => {
  const { el, unmount } = await mount();
  const form = "staff-invite";
  expect(status(el, form, "products.read")).toBe("default");          // the default role (store manager) is pre-selected
  const role = q(el, "staff-role");
  await act(async () => { role.value = "warehouse_staff"; role.dispatchEvent(new Event("change", { bubbles: true })); });
  expect(status(el, form, "orders.read")).toBe("default");            // choosing a role pre-selects that role's defaults
  expect(status(el, form, "products.read")).toBe("none");
  await tick(el, form, "products.read");
  await tick(el, form, "orders.pack");
  expect(status(el, form, "products.read")).toBe("added");
  expect(status(el, form, "orders.pack")).toBe("removed");
  expect(q(el, "staff-perms-summary").textContent).toContain("1 added");
  expect(q(el, "staff-perms-summary").textContent).toContain("1 removed");
  const setVal = (input, v) => { Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, v); input.dispatchEvent(new Event("input", { bubbles: true })); };
  await act(async () => { setVal(q(el, "staff-mobile"), "9876543210"); setVal(q(el, "staff-name"), "Ravi Kumar"); });
  mockPost.mockResolvedValue({ data: { token: "tok" } });
  await act(async () => { q(el, "staff-submit").click(); });
  expect(mockPost).toHaveBeenCalledWith("/vendor/staff/invitations", { mobile: "9876543210", full_name: "Ravi Kumar", role: "warehouse_staff",
    permissions: [], extra_permissions: ["products.read"], removed_permissions: ["orders.pack"] });
  unmount();
});

test("editing a member starts from the server's view and a role change resets to the new role's defaults", async () => {
  const { el, unmount } = await mount();
  expect(q(el, "staff-adj-m1").textContent).toBe("1 added");
  await act(async () => { q(el, "staff-edit-m1").click(); });
  const ed = "staff-edit";
  expect(status(el, ed, "products.read")).toBe("added");
  expect(status(el, ed, "orders.read")).toBe("default");
  await tick(el, ed, "inventory.read");
  expect(status(el, ed, "inventory.read")).toBe("removed");
  mockPut.mockResolvedValue({ data: { ok: true } });
  await act(async () => { q(el, "staff-save-m1").click(); });
  expect(mockPut).toHaveBeenCalledWith("/vendor/staff/m1", { role: "warehouse_staff", permissions: [], extra_permissions: ["products.read"], removed_permissions: ["inventory.read"] });
  await act(async () => { q(el, "staff-edit-m1").click(); });
  const sel = q(el, "staff-role-m1");
  await act(async () => { sel.value = "finance_viewer"; sel.dispatchEvent(new Event("change", { bubbles: true })); });
  expect(status(el, ed, "finance.read")).toBe("default");
  expect(status(el, ed, "products.read")).toBe("none");
  unmount();
});
