// V6-03: the vendor staff permission checklist. A ready-made role pre-selects its defaults; the owner may add permissions on
// top and remove defaults. Only these adjustments are sent; the server re-validates them, resolves the final set and enforces
// it on every request (backend/vendor_staff.py `resolve_access`, `authorize_staff`). Nothing here is authorization.

const without = (list, p) => list.filter((x) => x !== p);
const has = (list, p) => (list || []).includes(p);

/** The adjustments after ticking / unticking `p`. A role default toggles in `removed`, anything else in `extra`. */
export function toggleAdjustment({ extra = [], removed = [] }, defaults, p) {
  if (has(defaults, p)) return { extra: without(extra, p), removed: has(removed, p) ? without(removed, p) : [...removed, p] };
  return { extra: has(extra, p) ? without(extra, p) : [...extra, p], removed: without(removed, p) };
}

/** What the person will be able to do: role defaults, plus added, minus removed (sorted). */
export function effectivePermissions(defaults, { extra = [], removed = [] }) {
  return [...new Set([...(defaults || []), ...extra])].filter((p) => !has(removed, p)).sort();
}

/** "default" (granted by the role), "added", "removed" (a default taken away) or null (not granted). */
export function permissionStatus(p, defaults, { extra = [], removed = [] }) {
  if (has(defaults, p)) return has(removed, p) ? "removed" : "default";
  return has(extra, p) ? "added" : null;
}

/** The adjustments to start editing a member from: what the server reports as added / removed against the role defaults. */
export function adjustmentsOf(member) {
  return { extra: [...(member?.extra_permissions || [])], removed: [...(member?.removed_permissions || [])] };
}

/** Permissions grouped by area, in catalogue order: [[module, [[permission, info], ...]], ...]. */
export function groupPermissions(info) {
  const groups = new Map();
  Object.entries(info || {}).forEach(([p, i]) => {
    if (!groups.has(i.module)) groups.set(i.module, []);
    groups.get(i.module).push([p, i]);
  });
  return [...groups.entries()];
}

/** The request body for a role assignment: custom roles send their chosen list, ready-made roles send only adjustments that
 *  still apply (an "added" permission the role already grants is dropped; a "removed" one must be a default). */
export function accessPayload(role, defaults, { extra = [], removed = [] }, chosen = []) {
  if (role === "custom") return { role, permissions: [...chosen].sort(), extra_permissions: [], removed_permissions: [] };
  return {
    role, permissions: [],
    extra_permissions: extra.filter((p) => !has(defaults, p)).sort(),
    removed_permissions: removed.filter((p) => has(defaults, p)).sort(),
  };
}
