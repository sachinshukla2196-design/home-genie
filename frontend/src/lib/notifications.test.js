import React, { act } from "react";
import { createRoot } from "react-dom/client";

// V6-04: deleting a notification hides it at once, restores it when the server refuses, never sends a second request for the
// same notification while one is running, and tells the header badge the new unread count.
const mockDelete = jest.fn();
jest.mock("@/lib/api", () => ({ API: { delete: (...a) => mockDelete(...a) }, apiError: (e, f) => e?.response?.data?.detail || f }));
const mockToast = { success: jest.fn(), error: jest.fn() };
jest.mock("sonner", () => ({ toast: { success: (...a) => mockToast.success(...a), error: (...a) => mockToast.error(...a) } }));
const { useNotificationDelete, UNREAD_EVENT } = require("@/lib/notifications");

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const ITEMS = [{ id: "n1", title: "One" }, { id: "n2", title: "Two" }, { id: "n3", title: "Three" }];

let api;
function Probe({ onDeleted }) {
  api = useNotificationDelete({ onDeleted, messages: { deleted: "deleted!", failed: "failed!" } });
  return <ul>{api.visible(ITEMS).map((n) => <li key={n.id} data-pending={api.isPending(n.id) ? "1" : "0"}>{n.id}</li>)}</ul>;
}
function mount(node) {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => root.render(node));
  return { el, unmount: () => act(() => root.unmount()) };
}
const shown = (el) => [...el.querySelectorAll("li")].map((li) => li.textContent);
function deferred() { let resolve, reject; const p = new Promise((a, b) => { resolve = a; reject = b; }); return { p, resolve, reject }; }

beforeEach(() => { mockDelete.mockReset(); mockToast.success.mockReset(); mockToast.error.mockReset(); });

test("hidden immediately, gone after the server confirms, badge told the new unread count", async () => {
  const d = deferred();
  mockDelete.mockReturnValue(d.p);
  const onDeleted = jest.fn();
  const badge = jest.fn();
  window.addEventListener(UNREAD_EVENT, badge);
  const { el, unmount } = mount(<Probe onDeleted={onDeleted} />);
  let done;
  act(() => { done = api.remove(ITEMS[1]); });
  expect(shown(el)).toEqual(["n1", "n3"]);                       // optimistic
  expect(api.deleting).toBe(true);
  expect(mockDelete).toHaveBeenCalledWith("/notifications/n2");
  await act(async () => { d.resolve({ data: { ok: true, unread: 4 } }); await done; });
  expect(shown(el)).toEqual(["n1", "n3"]);
  expect(api.deleting).toBe(false);
  expect(onDeleted).toHaveBeenCalledWith(ITEMS[1], { ok: true, unread: 4 });
  expect(badge.mock.calls[0][0].detail).toEqual({ unread: 4 });
  expect(mockToast.success).toHaveBeenCalledWith("deleted!");
  window.removeEventListener(UNREAD_EVENT, badge);
  unmount();
});

test("restored in place when the server refuses, with the server's message", async () => {
  mockDelete.mockRejectedValue({ response: { status: 404, data: { detail: "Notification not found." } } });
  const onDeleted = jest.fn();
  const { el, unmount } = mount(<Probe onDeleted={onDeleted} />);
  let ok;
  await act(async () => { ok = await api.remove(ITEMS[0]); });
  expect(ok).toBe(false);
  expect(shown(el)).toEqual(["n1", "n2", "n3"]);                 // back, same order
  expect(onDeleted).not.toHaveBeenCalled();
  expect(mockToast.error).toHaveBeenCalledWith("Notification not found.");
  unmount();
});

test("a network failure restores it with the fallback message", async () => {
  mockDelete.mockRejectedValue(new Error("Network Error"));
  const { el, unmount } = mount(<Probe />);
  await act(async () => { await api.remove(ITEMS[2]); });
  expect(shown(el)).toEqual(["n1", "n2", "n3"]);
  expect(mockToast.error).toHaveBeenCalledWith("failed!");
  unmount();
});

test("a double click sends one request only", async () => {
  const d = deferred();
  mockDelete.mockReturnValue(d.p);
  const { unmount } = mount(<Probe />);
  let first, second;
  act(() => { first = api.remove(ITEMS[0]); second = api.remove(ITEMS[0]); });
  expect(await second).toBe(false);
  expect(mockDelete).toHaveBeenCalledTimes(1);
  await act(async () => { d.resolve({ data: { unread: 0 } }); await first; });
  expect(await first).toBe(true);
  unmount();
});
