import React from "react";
import { Ban, KeyRound, Loader2, MoreVertical, Pencil, PauseCircle, PlayCircle, Trash2, UserCheck, Wallet } from "lucide-react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { can } from "@/lib/roles";

/**
 * V6-06: the one "Actions" menu per row of Admin → Users. Which actions a row offers is exactly what the page offered before
 * as separate buttons; this is a convenience only and the SERVER decides every action (admin_routes / activation_routes).
 *   approve        a RED HomeGenie (role distributor, status not green) and an approver (ROLE_SETS.activationApprover, the
 *                  same as activation_routes.APPROVER_ROLES). It opens the existing activation review, where the qualifying
 *                  order is checked and approved; nothing is approved from this menu.
 *   edit           always (the server applies _guard_target).
 *   resetPassword  super_admin / admin only (decision 10; admin_reset_password refuses everyone else).
 *   credit         always, as before (the server requires a finance admin and maker-checker approval).
 *   block/unblock  one or the other, by `blocked`.
 *   delete         always, with the page's confirmation (the server deactivates; it never erases).
 *   suspend /      Phase 5: an APPROVED HomeGenie and an approver - compliance suspension (fraud / policy) with reason and evidence,
 *   reactivate     or reactivation after review. Money out stops; links, shop and sales continue. The server enforces the roles.
 */
export const RESET_ROLES = ["super_admin", "admin"];

export function userRowActions(u, me) {
  if (!u) return [];
  const out = [];
  if (u.role === "distributor" && u.status !== "green" && can(me, "activationApprover")) out.push("approve");
  out.push("edit");
  if (u.role === "distributor" && u.status === "green" && can(me, "activationApprover")) {
    out.push(u.hg_suspensions?.compliance ? "reactivate" : "suspend");
  }
  if (RESET_ROLES.includes(me?.role)) out.push("resetPassword");
  out.push("credit");
  out.push(u.blocked ? "unblock" : "block");
  out.push("delete");
  return out;
}

const ITEMS = {
  approve: { label: "Approve HomeGenie…", icon: UserCheck, testid: "approve-hg" },
  edit: { label: "Edit profile", icon: Pencil, testid: "edit-user" },
  suspend: { label: "Compliance suspension…", icon: PauseCircle, testid: "hg-suspend", tone: "text-danger focus:text-danger" },
  reactivate: { label: "Reactivate after review…", icon: PlayCircle, testid: "hg-reactivate" },
  resetPassword: { label: "Reset password", icon: KeyRound, testid: "reset-pw" },
  credit: { label: "Credit ₹", icon: Wallet, testid: "credit-user", tone: "text-hg-gold" },
  block: { label: "Block", icon: Ban, testid: "block-toggle", tone: "text-hg-gold" },
  unblock: { label: "Unblock", icon: Ban, testid: "block-toggle" },
  delete: { label: "Delete", icon: Trash2, testid: "delete-user", tone: "text-danger focus:text-danger" },
};

/** `handlers` maps an action id to a function of the user. Each runs after the menu has closed, so a confirmation or a dialog
 * it opens gets the focus and the menu's focus return does not fight it. */
export function UserActionsMenu({ user: u, me, busy = false, handlers }) {
  const actions = userRowActions(u, me);
  const run = (id) => { const fn = handlers && handlers[id]; if (fn) setTimeout(() => fn(u), 0); };
  const did = u.distributor_id;
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild disabled={busy}>
        <button type="button" aria-label={`Actions for ${u.full_name || did}`} aria-busy={busy || undefined}
          className="inline-flex h-9 w-9 items-center justify-center rounded-full border border-brand-50 text-ink transition-colors hover:bg-brand-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-hg-violet disabled:opacity-50 data-[state=open]:bg-brand-50"
          data-testid={`user-actions-${did}`}>
          {busy ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <MoreVertical size={16} aria-hidden />}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" collisionPadding={12} className="min-w-[12rem] rounded-xl border-brand-50 p-1 shadow-lg" data-testid={`user-actions-menu-${did}`}>
        <DropdownMenuLabel className="truncate text-xs font-medium text-muted2">{did}</DropdownMenuLabel>
        {actions.map((id) => {
          const it = ITEMS[id];
          const Icon = it.icon;
          return (
            <React.Fragment key={id}>
              {id === "delete" && <DropdownMenuSeparator />}
              <DropdownMenuItem onSelect={() => run(id)} disabled={busy} className={`cursor-pointer rounded-lg py-2 ${it.tone || ""}`} data-testid={`${it.testid}-${did}`}>
                <Icon aria-hidden /> {it.label}
              </DropdownMenuItem>
            </React.Fragment>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
