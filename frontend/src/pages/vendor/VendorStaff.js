import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { AlertTriangle, Copy, Info, RotateCcw, ShieldCheck, SlidersHorizontal, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { useI18n } from "@/context/I18nContext";
import { API, apiError } from "@/lib/api";
import { Pill, ResponsiveTable, StateBlock, fmtDate, useAction } from "@/components/vendor/kit";
import { accessPayload, adjustmentsOf, effectivePermissions, groupPermissions, permissionStatus, toggleAdjustment } from "@/lib/staffAccess";

const SELECT = "h-10 rounded-xl bg-white/5 px-3 text-sm text-ink ring-1 ring-white/15";
const MOBILE = /^[6-9]\d{9}$/;
const TONE = { active: "ok", invited: "info", suspended: "warn", revoked: "muted" };
const EMPTY = { mobile: "", full_name: "", role: "store_manager", permissions: [], extra: [], removed: [] };
const RISK_TONE = { low: "ok", medium: "warn", high: "bad" };

const STATUS = {
  default: { label: "Role default", tone: "ok" },
  added: { label: "Added", tone: "warn" },
  removed: { label: "Removed", tone: "bad" },
  chosen: { label: "Chosen", tone: "info" },
};

/** Batch 12, Phase 5 + V6-03: permissions grouped by area, each with a plain description and a risk level. For a ready-made role
 *  the role's defaults come pre-ticked; ticking more marks them "Added", unticking a default marks it "Removed". For a custom role
 *  every permission is chosen by hand. The server validates the saved set and decides every request; this only prepares it. */
function AccessChecklist({ info, role, defaults, adj, chosen, grantable, onToggle, onReset, readOnly, testid = "staff-perms" }) {
  const custom = role === "custom";
  const eff = custom ? [...chosen].sort() : effectivePermissions(defaults, adj);
  const added = custom ? [] : adj.extra.filter((p) => !defaults.includes(p));
  const removed = custom ? [] : adj.removed.filter((p) => defaults.includes(p));
  const canGrant = (p) => !grantable || grantable.includes(p);
  return (
    <div className="space-y-3" data-testid={testid}>
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted2" data-testid={`${testid}-summary`} aria-live="polite">
        <span className="font-semibold text-ink">{eff.length} permission{eff.length === 1 ? "" : "s"}</span>
        {custom ? <span>chosen one by one</span> : <>
          <span>· {defaults.length - removed.length} from the role</span>
          <span>· {added.length} added</span>
          <span>· {removed.length} removed</span>
        </>}
        {!custom && !readOnly && (added.length > 0 || removed.length > 0) && (
          <Button type="button" variant="ghost" size="sm" className="h-7 rounded-full px-2 text-xs" onClick={onReset} data-testid={`${testid}-reset`}>
            <RotateCcw size={12} aria-hidden /> Reset to role defaults
          </Button>
        )}
      </div>
      {!custom && <p className="flex flex-wrap gap-2 text-[11px] text-muted2" aria-hidden>
        <Pill tone="ok">Role default</Pill><Pill tone="warn">Added</Pill><Pill tone="bad">Removed</Pill></p>}
      {groupPermissions(info).map(([mod, perms]) => (
        <fieldset key={mod} className="hg-tile p-3">
          <legend className="px-1 text-sm font-semibold text-ink">{mod}</legend>
          <div className="mt-1 space-y-2">
            {perms.map(([p, i]) => {
              const st = custom ? (chosen.includes(p) ? "chosen" : null) : permissionStatus(p, defaults, adj);
              const checked = st === "default" || st === "added" || st === "chosen";
              const blocked = !checked && !canGrant(p);
              return (
                <label key={p} className={`flex items-start gap-2.5 text-sm ${readOnly || blocked ? "" : "cursor-pointer"}`} data-status={st || "none"} data-testid={`staff-perm-row-${p}`}>
                  <input type="checkbox" className="mt-1 h-4 w-4 accent-[#5C3A26]" checked={checked} disabled={readOnly || blocked}
                    onChange={() => onToggle(p)} data-testid={`staff-perm-${p}`} />
                  <span className="min-w-0">
                    <span className={`font-medium ${st === "removed" ? "text-muted2 line-through" : "text-ink"}`}>{i.label}</span>{" "}
                    <Pill tone={RISK_TONE[i.risk]}>{i.risk} risk</Pill>{" "}
                    {st && <Pill tone={STATUS[st].tone} testid={`staff-perm-status-${p}`}>{STATUS[st].label}</Pill>}
                    <span className="block text-xs text-muted2">{i.description}{blocked ? " You cannot grant this." : ""}</span>
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>
      ))}
      {eff.some((p) => info?.[p]?.risk === "high") && (
        <p className="flex gap-2 text-xs text-hg-gold" role="note"><AlertTriangle size={14} className="mt-0.5 shrink-0" /> This access includes high-risk permissions (they affect what customers buy or receive, or show money figures).</p>
      )}
    </div>
  );
}

/** Owner-only team management: invite (one-time link), set role and permissions, suspend, reactivate, resend and revoke. Every
 *  rule is enforced by the backend. */
export default function VendorStaff() {
  const { t, lang } = useI18n();
  const [d, setD] = useState(null);
  const [error, setError] = useState(null);
  const [link, setLink] = useState(null);
  const [form, setForm] = useState(EMPTY);
  const [tried, setTried] = useState(false);
  const [edit, setEdit] = useState(null);          // V6-03: {member, role, extra, removed, chosen} while changing someone's access
  const [run, busy] = useAction();

  const load = useCallback(() => {
    setError(null);
    API.get("/vendor/staff").then(({ data }) => setD(data)).catch((e) => setError(apiError(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  const editId = edit?.member?.id;
  useEffect(() => {                                 // bring the access editor into view when it opens
    const el = editId && document.querySelector('[data-testid="staff-edit"]');
    if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [editId]);

  const defaultsOf = (role) => (role === "custom" ? [] : (d?.preset_effective?.[role] || []));
  const formAdj = { extra: form.extra, removed: form.removed };
  const formEff = form.role === "custom" ? form.permissions : effectivePermissions(defaultsOf(form.role), formAdj);

  const linkFor = (token) => `${window.location.origin}/vendor/invite?token=${token}`;
  const mobileOk = MOBILE.test(form.mobile.trim());
  const problems = {
    mobile: mobileOk ? null : "vx.staff.errMobile",
    full_name: form.full_name.trim().length < 2 ? "vx.staff.errName" : null,
    permissions: formEff.length === 0 ? "vx.staff.errPerms" : null,
  };
  const valid = Object.values(problems).every((p) => !p);

  const invite = (e) => {
    e.preventDefault();
    setTried(true);
    if (!valid || busy) return;
    const access = accessPayload(form.role, defaultsOf(form.role), formAdj, form.permissions);
    run(() => API.post("/vendor/staff/invitations", { mobile: form.mobile.trim(), full_name: form.full_name.trim(), ...access }), { success: t("vx.staff.invited") })
      .then((r) => { if (r) { setLink(linkFor(r.data.token)); setForm(EMPTY); setTried(false); load(); } });
  };
  const resend = (m) => run(() => API.post(`/vendor/staff/${m.id}/resend`), { success: t("vx.staff.resent") })
    .then((r) => { if (r) { setLink(linkFor(r.data.token)); load(); } });
  const act = (m, fn, key) => run(fn, { success: t(key) }).then((r) => { if (r) load(); });

  // V6-03: editing a member starts from what the server enforces today (role defaults, added, removed)
  const startEdit = (m) => setEdit({ member: m, role: m.role, ...adjustmentsOf(m), chosen: m.role === "custom" ? [...(m.effective_permissions || [])] : [] });
  const editRole = (role) => setEdit((e) => (role === e.member.role
    ? { ...e, role, ...adjustmentsOf(e.member), chosen: role === "custom" ? [...(e.member.effective_permissions || [])] : [] }
    : { ...e, role, extra: [], removed: [], chosen: [] }));
  const editToggle = (p) => setEdit((e) => (e.role === "custom"
    ? { ...e, chosen: e.chosen.includes(p) ? e.chosen.filter((x) => x !== p) : [...e.chosen, p] }
    : { ...e, ...toggleAdjustment(e, defaultsOf(e.role), p) }));
  const editEff = edit ? (edit.role === "custom" ? edit.chosen : effectivePermissions(defaultsOf(edit.role), edit)) : [];
  const saveEdit = () => {
    if (!edit || busy || editEff.length === 0) return;
    const m = edit.member;
    run(() => API.put(`/vendor/staff/${m.id}`, accessPayload(edit.role, defaultsOf(edit.role), edit, edit.chosen)), { success: t("vx.staff.roleSaved") })
      .then((r) => { if (r) { setEdit(null); load(); } });
  };
  const copy = () => { if (navigator.clipboard && link) navigator.clipboard.writeText(link).then(() => toast.success(t("vx.staff.copied"))).catch(() => toast.error(t("vx.staff.copyFailed"))); };

  if (!d) return <StateBlock loading={!error} error={error} onRetry={load} rows={2} testid="staff" />;

  const roleOptions = Object.keys(d.presets).filter((r) => !d.preset_info?.[r]?.legacy).concat(["custom"]);
  const roleLabel = (r) => d.preset_info?.[r]?.label || (r === "custom" ? "Custom role" : t(`vx.staff.role.${r}`));
  const roleDesc = (r) => d.preset_info?.[r]?.description || (r === "custom" ? "Choose exactly what this person may do." : t(`vx.staff.desc.${r}`));
  const formToggle = (p) => setForm((f) => (f.role === "custom"
    ? { ...f, permissions: f.permissions.includes(p) ? f.permissions.filter((x) => x !== p) : [...f.permissions, p] }
    : { ...f, ...toggleAdjustment(f, defaultsOf(f.role), p) }));
  const grantable = Array.isArray(d.grantable) ? d.grantable : null;
  const adjText = (s) => {
    const a = (s.extra_permissions || []).length;
    const r = (s.removed_permissions || []).length;
    return a || r ? [a ? `${a} added` : null, r ? `${r} removed` : null].filter(Boolean).join(", ") : null;
  };

  const actions = (m) => {
    if (m.status === "revoked") return <span className="text-xs text-muted2">{t("vx.staff.removed")}</span>;
    return (
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" className="h-9 rounded-full" disabled={busy} onClick={() => startEdit(m)} aria-label={`${t("vx.staff.changeRole")}: ${m.name || m.mobile || ""}`} data-testid={`staff-edit-${m.id}`}><SlidersHorizontal size={14} aria-hidden /> {t("vx.staff.changeRole")}</Button>
        {m.status === "invited" && <Button variant="outline" size="sm" className="h-9 rounded-full" disabled={busy} onClick={() => resend(m)} data-testid={`staff-resend-${m.id}`}>{t("vx.staff.resend")}</Button>}
        {m.status === "active" && <Button variant="outline" size="sm" className="h-9 rounded-full" disabled={busy} onClick={() => act(m, () => API.post(`/vendor/staff/${m.id}/suspend`), "vx.staff.suspended")} data-testid={`staff-suspend-${m.id}`}>{t("vx.staff.suspend")}</Button>}
        {m.status === "suspended" && <Button variant="outline" size="sm" className="h-9 rounded-full" disabled={busy} onClick={() => act(m, () => API.post(`/vendor/staff/${m.id}/reactivate`), "vx.staff.reactivated")} data-testid={`staff-reactivate-${m.id}`}>{t("vx.staff.reactivate")}</Button>}
        <Button variant="outline" size="sm" className="h-9 rounded-full border-danger/40 text-danger" disabled={busy} onClick={() => act(m, () => API.delete(`/vendor/staff/${m.id}`), "vx.staff.revokedMsg")} data-testid={`staff-revoke-${m.id}`}>{t("vx.staff.revoke")}</Button>
      </div>
    );
  };

  const columns = [
    { key: "name", label: t("vx.staff.col.name"), render: (s) => <span className="font-medium text-ink">{s.name || "—"}</span> },
    { key: "mobile", label: t("vx.staff.col.mobile"), render: (s) => <span className="tabular-nums">{s.mobile || "—"}</span> },
    { key: "role", label: t("vx.staff.col.role"), render: (s) => (
      <span>{roleLabel(s.role)}{adjText(s) && <span className="block text-xs text-muted2" data-testid={`staff-adj-${s.id}`}>{adjText(s)}</span>}</span>) },
    { key: "status", label: t("vx.staff.col.status"), render: (s) => <Pill tone={TONE[s.status] || "muted"} testid={`staff-status-${s.id}`}>{t(`vx.staff.st.${s.status}`)}</Pill> },
    { key: "added", label: t("vx.staff.col.added"), render: (s) => <span className="text-xs text-muted2">{fmtDate(s.invited_at, lang)}{s.invite_expires_at ? ` · ${t("vx.staff.expires", { d: fmtDate(s.invite_expires_at, lang) })}` : ""}</span> },
    { key: "actions", label: t("vx.staff.col.actions"), render: actions },
  ];
  const editRoles = edit ? Object.keys(d.presets).filter((r) => !d.preset_info?.[r]?.legacy || r === edit.member.role).concat(["custom"]) : [];

  return (
    <div className="space-y-6" data-testid="vendor-staff">
      <PageHeader title={t("vx.nav.staff")} subtitle={t("vx.staff.sub")} icon={Users} />
      <p className="flex gap-2 rounded-xl bg-hg-gold/10 p-3 text-xs text-ink ring-1 ring-hg-gold/25" role="note" data-testid="staff-note"><Info size={14} className="mt-0.5 shrink-0" aria-hidden /> {t("vx.staff.note")}</p>

      {link && (
        <SectionCard title={t("vx.staff.linkTitle")} testid="staff-link">
          <p className="text-xs text-muted2">{t("vx.staff.linkNote")}</p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded-lg bg-white/5 px-3 py-2 text-xs text-ink ring-1 ring-white/15" data-testid="staff-link-url">{link}</code>
            <Button variant="outline" className="h-9 rounded-full" onClick={copy}><Copy size={14} /> {t("vx.staff.copy")}</Button>
            <Button variant="ghost" className="h-9 rounded-full" onClick={() => setLink(null)}>{t("vx.staff.done")}</Button>
          </div>
        </SectionCard>
      )}

      <SectionCard title={t("vx.staff.invite")} icon={Users} testid="staff-invite">
        <form onSubmit={invite} noValidate className="grid gap-4 sm:grid-cols-2" data-testid="staff-form">
          <div>
            <label htmlFor="st-mobile" className="text-sm font-medium text-ink">{t("vx.staff.mobile")}</label>
            <Input id="st-mobile" inputMode="numeric" maxLength={10} value={form.mobile} onChange={(e) => setForm({ ...form, mobile: e.target.value })} className="mt-1.5" data-testid="staff-mobile" />
            {tried && problems.mobile && <p role="alert" className="mt-1 text-xs text-danger">{t(problems.mobile)}</p>}
          </div>
          <div>
            <label htmlFor="st-name" className="text-sm font-medium text-ink">{t("vx.staff.name")}</label>
            <Input id="st-name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className="mt-1.5" data-testid="staff-name" />
            {tried && problems.full_name && <p role="alert" className="mt-1 text-xs text-danger">{t(problems.full_name)}</p>}
          </div>
          <div>
            <label htmlFor="st-role" className="text-sm font-medium text-ink">{t("vx.staff.roleLabel")}</label>
            <select id="st-role" className={`${SELECT} mt-1.5 w-full`} value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value, permissions: [], extra: [], removed: [] })} data-testid="staff-role">
              {roleOptions.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
            </select>
            <p className="mt-1 text-xs text-muted2">{roleDesc(form.role)}</p>
          </div>
          {d.permission_info && (
            <div className="sm:col-span-2">
              <div className="flex items-center gap-2 text-sm font-medium text-ink"><ShieldCheck size={15} aria-hidden /> {t("vx.staff.perms")}</div>
              <p className="mb-2 text-xs text-muted2">{form.role === "custom"
                ? "Give only what this person needs. Team, bank, profile and payout settings always stay with you, the owner."
                : "The role's standard permissions are ticked. Tick more to add them for this person, or untick a default to remove it. Team, bank, profile and payout settings always stay with you, the owner."}</p>
              <AccessChecklist info={d.permission_info} role={form.role} defaults={defaultsOf(form.role)} adj={formAdj} chosen={form.permissions}
                grantable={grantable} onToggle={formToggle} onReset={() => setForm({ ...form, extra: [], removed: [] })} />
              {tried && problems.permissions && <p role="alert" className="mt-1 text-xs text-danger">{t(problems.permissions)}</p>}
            </div>
          )}
          <div className="sm:col-span-2">
            <Button type="submit" disabled={busy} className="hg-btn h-11 rounded-full px-6" data-testid="staff-submit">{t("vx.staff.send")}</Button>
          </div>
        </form>
      </SectionCard>

      {edit && d.permission_info && (
        <SectionCard title={`${t("vx.staff.changeRole")}: ${edit.member.name || edit.member.mobile || ""}`} icon={SlidersHorizontal} testid="staff-edit">
          <div className="grid gap-4">
            <div className="sm:max-w-sm">
              <label htmlFor="st-edit-role" className="text-sm font-medium text-ink">{t("vx.staff.roleLabel")}</label>
              <select id="st-edit-role" className={`${SELECT} mt-1.5 w-full`} value={edit.role} onChange={(e) => editRole(e.target.value)} data-testid={`staff-role-${edit.member.id}`}>
                {editRoles.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
              </select>
              <p className="mt-1 text-xs text-muted2">{roleDesc(edit.role)}</p>
            </div>
            <AccessChecklist info={d.permission_info} role={edit.role} defaults={defaultsOf(edit.role)} adj={edit} chosen={edit.chosen}
              grantable={grantable} onToggle={editToggle} onReset={() => setEdit({ ...edit, extra: [], removed: [] })} testid="staff-edit-perms" />
            {editEff.length === 0 && <p role="alert" className="text-xs text-danger">{t("vx.staff.errPerms")}</p>}
            <div className="flex flex-wrap gap-2">
              <Button className="hg-btn h-10 rounded-full px-5" disabled={busy || editEff.length === 0} onClick={saveEdit} data-testid={`staff-save-${edit.member.id}`}>{t("vx.staff.save")}</Button>
              <Button variant="ghost" className="h-10 rounded-full" onClick={() => setEdit(null)} data-testid="staff-edit-cancel">Cancel</Button>
            </div>
          </div>
        </SectionCard>
      )}

      <SectionCard title={t("vx.nav.staff")} icon={Users} testid="staff-list">
        {d.staff.length === 0
          ? <p className="hg-tile p-6 text-center text-sm text-muted2" data-testid="staff-empty">{t("vx.staff.none")}</p>
          : <ResponsiveTable columns={columns} rows={d.staff} rowKey={(s) => s.id} caption={t("vx.nav.staff")} testid="staff-table" />}
      </SectionCard>
    </div>
  );
}
