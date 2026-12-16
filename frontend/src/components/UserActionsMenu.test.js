import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { userRowActions, UserActionsMenu } from "@/components/UserActionsMenu";

// V6-06: the per-row Actions menu offers exactly what the separate buttons offered (same conditions), plus the Approve
// HomeGenie entry for a RED HomeGenie when the viewer is an activation approver. The server stays the authority.
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
if (!globalThis.ResizeObserver) globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };

const pending = { id: "u1", distributor_id: "HG0001", full_name: "Red HG", role: "distributor", status: "red", blocked: false };
const active = { id: "u2", distributor_id: "HG0002", full_name: "Green HG", role: "distributor", status: "green", blocked: false };
const blocked = { id: "u3", distributor_id: "HG0003", full_name: "Blocked HG", role: "distributor", status: "red", blocked: true, account_status: "blocked" };
const customer = { id: "u4", distributor_id: "CU0004", full_name: "Customer", role: "customer", status: "customer", blocked: false };
const vendor = { id: "u5", distributor_id: "VN0005", full_name: "Vendor", role: "vendor", status: "red", blocked: false };
const ROLE = (role) => ({ id: "me", role });

describe("which actions each row offers", () => {
  test("a pending (RED) HomeGenie, seen by an admin or super admin", () => {
    for (const r of ["admin", "super_admin"]) {
      expect(userRowActions(pending, ROLE(r))).toEqual(["approve", "edit", "resetPassword", "credit", "block", "delete"]);
    }
  });

  test("an active (GREEN) HomeGenie has no approve entry", () => {
    // Phase 5: an approved HomeGenie offers the compliance suspension to an approver; once suspended, reactivation instead
    expect(userRowActions(active, ROLE("admin"))).toEqual(["edit", "suspend", "resetPassword", "credit", "block", "delete"]);
    const held = { ...active, hg_suspensions: { compliance: { since: "2026-12-16" } } };
    expect(userRowActions(held, ROLE("super_admin"))).toContain("reactivate");
    expect(userRowActions(held, ROLE("super_admin"))).not.toContain("suspend");
    for (const r of ["accounts_admin", "support_admin"]) {
      expect(userRowActions(active, ROLE(r))).not.toContain("suspend");
    }
  });

  test("a blocked account offers Unblock instead of Block, never both", () => {
    const a = userRowActions(blocked, ROLE("super_admin"));
    expect(a).toContain("unblock");
    expect(a).not.toContain("block");
    expect(userRowActions(active, ROLE("super_admin"))).not.toContain("unblock");
  });

  test("customers and vendors are never offered HomeGenie approval", () => {
    expect(userRowActions(customer, ROLE("super_admin"))).not.toContain("approve");
    expect(userRowActions(vendor, ROLE("super_admin"))).not.toContain("approve");
  });

  test("support and accounts admins: no password reset and no approval (the server refuses both)", () => {
    for (const r of ["support_admin", "accounts_admin"]) {
      expect(userRowActions(pending, ROLE(r))).toEqual(["edit", "credit", "block", "delete"]);
    }
  });

  test("no row and no viewer", () => {
    expect(userRowActions(null, ROLE("admin"))).toEqual([]);
    expect(userRowActions(pending, null)).toEqual(["edit", "credit", "block", "delete"]);
  });
});

function mount(node) {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => root.render(node));
  return { el, unmount: () => act(() => root.unmount()) };
}
const q = (id) => document.body.querySelector(`[data-testid="${id}"]`);
const openMenu = (trigger) => act(() => { trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });

describe("the menu itself", () => {
  test("opens from the keyboard, lists the row's actions in a portal, and runs the chosen one after closing", async () => {
    jest.useFakeTimers();
    const handlers = { approve: jest.fn(), edit: jest.fn(), resetPassword: jest.fn(), credit: jest.fn(), block: jest.fn(), unblock: jest.fn(), delete: jest.fn() };
    const { el, unmount } = mount(<UserActionsMenu user={blocked} me={ROLE("admin")} handlers={handlers} />);
    const trigger = q("user-actions-HG0003");
    expect(trigger.getAttribute("aria-label")).toBe("Actions for Blocked HG");
    openMenu(trigger);
    const menu = q("user-actions-menu-HG0003");
    expect(menu).not.toBeNull();
    expect(el.contains(menu)).toBe(false);                      // rendered in a portal, so the table cannot clip it
    expect(menu.getAttribute("role")).toBe("menu");
    expect(q("block-toggle-HG0003").textContent).toContain("Unblock");
    expect(q("approve-hg-HG0003")).not.toBeNull();
    act(() => q("delete-user-HG0003").click());
    expect(q("user-actions-menu-HG0003")).toBeNull();           // closed first
    expect(handlers.delete).not.toHaveBeenCalled();
    act(() => { jest.runAllTimers(); });
    expect(handlers.delete).toHaveBeenCalledWith(blocked);
    expect(handlers.block).not.toHaveBeenCalled();
    unmount();
    jest.useRealTimers();
  });

  test("a busy row cannot be opened again (no second request while one is running)", () => {
    const { unmount } = mount(<UserActionsMenu user={active} me={ROLE("admin")} busy handlers={{}} />);
    const trigger = q("user-actions-HG0002");
    expect(trigger.disabled).toBe(true);
    expect(trigger.getAttribute("aria-busy")).toBe("true");
    openMenu(trigger);
    expect(q("user-actions-menu-HG0002")).toBeNull();
    unmount();
  });

  test("Escape closes the menu", () => {
    const { unmount } = mount(<UserActionsMenu user={active} me={ROLE("admin")} handlers={{}} />);
    openMenu(q("user-actions-HG0002"));
    const menu = q("user-actions-menu-HG0002");
    expect(menu).not.toBeNull();
    act(() => { menu.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
    expect(q("user-actions-menu-HG0002")).toBeNull();
    unmount();
  });
});
