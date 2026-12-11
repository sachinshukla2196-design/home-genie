const ADMIN_ROLES = ["super_admin", "admin", "accounts_admin", "support_admin"];

/** Landing page for a signed-in user, by role. */
export function homeRouteFor(user) {
  if (!user) return "/login";
  if (ADMIN_ROLES.includes(user.role)) return "/admin";
  if (user.role === "vendor" || user.role === "vendor_staff") return "/vendor";
  return "/app/dashboard";
}

/** After sign-in: a shopper (customer / HomeGenie) goes back to the page that sent them to log in (`?next=`), but ONLY to an
 *  internal shop or app path - never an absolute URL, protocol-relative URL or the admin / vendor areas. Everyone else goes home. */
export function afterLoginRoute(user, search) {
  const home = homeRouteFor(user);
  if (!user || home !== "/app/dashboard") return home;
  let next = "";
  try { next = new URLSearchParams(search || "").get("next") || ""; } catch { next = ""; }
  return /^\/(app|shop)(\/[A-Za-z0-9_\-/]*)?(\?[A-Za-z0-9_\-=&.%]*)?$/.test(next) && !next.includes("//") ? next : home;
}
