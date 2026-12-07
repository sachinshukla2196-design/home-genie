import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, ChevronRight, Eye, Loader2, RefreshCw, Scale, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { PageHeader } from "@/components/PageHeader";
import { Pager, SearchBox } from "@/components/Pager";
import { useAuth } from "@/context/AuthContext";
import { API, apiError } from "@/lib/api";
import {
  FIELD_ORDER, ISSUE_LIMIT, canViewReconciliation, checkLabel, domainLabel, fieldLabel, filterIssues, flattenIssues, formatPaise,
  formatTime, humanize, isPaiseField, optionCounts, paginate, reasonLabel, remediationText, splitIds, summarizeDomains,
} from "@/lib/reconciliation";

/**
 * Task E4: the finance reconciliation screen. READ-ONLY - it only GETs /admin/finance/reconciliation and
 * /admin/finance/system-integrity and shows what they return (ids, order numbers, references, states and integer paise).
 * There is deliberately no action here: corrections go through the normal order / refund / finance workflows.
 * Visible to the finance roles only (lib/roles.js "finance" = backend finance_routes.FINANCE_ROLES); the server stays the authority.
 */

const PAGE_SIZE = 20;
const SELECT = "h-11 w-full rounded-xl bg-white px-3 text-sm text-ink ring-1 ring-brand-100 dark:bg-white/5 dark:ring-white/15 sm:w-auto";
const PAGER_T = (k) => ({ "vp.results": "issues", "vp.prev": "Previous", "vp.next": "Next", "vp.page": "Page" }[k] || k);

const STATUS_TONE = {
  ok: "bg-hg-success/15 text-hg-success ring-hg-success/30",
  attention: "bg-hg-gold/15 text-aurum-700 ring-hg-gold/40 dark:text-hg-gold",
  error: "bg-danger/10 text-danger ring-danger/30",
};
const STATUS_TEXT = { ok: "OK", attention: "Needs attention", error: "Check failed" };
const SEVERITY_TONE = {
  critical: "bg-danger/10 text-danger ring-danger/30",
  high: "bg-hg-pink/15 text-hg-pink ring-hg-pink/30",
  medium: "bg-hg-gold/15 text-aurum-700 ring-hg-gold/40 dark:text-hg-gold",
  low: "bg-brand-50 text-hg-violet ring-brand-100",
  unrated: "bg-brand-50 text-muted2 ring-brand-100",
};

function Pill({ tone, children, testid }) {
  return <span data-testid={testid} className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ${tone}`}>{children}</span>;
}
export const StatusPill = ({ status }) => <Pill tone={STATUS_TONE[status] || STATUS_TONE.error} testid="recon-status">{STATUS_TEXT[status] || humanize(status)}</Pill>;
export const SeverityPill = ({ severity }) => <Pill tone={SEVERITY_TONE[severity] || SEVERITY_TONE.unrated} testid="recon-severity">{humanize(severity)}</Pill>;

/** Shown instead of the page to every role the backend would refuse; the page (and its requests) is never mounted. */
export function FinanceOnly() {
  return (
    <div role="note" className="hg-card flex items-start gap-3 p-5 text-sm text-ink" data-testid="recon-finance-only">
      <ShieldCheck size={18} className="mt-0.5 shrink-0 text-hg-gold" aria-hidden />
      <div>
        <p className="font-semibold">Finance administrators only</p>
        <p className="mt-1 text-muted2">Finance reconciliation is available to the super admin and accounts admin roles. Your role can see the rest of the admin panel.</p>
      </div>
    </div>
  );
}

export default function AdminReconciliation() {
  const { user } = useAuth();
  if (!canViewReconciliation(user)) return <FinanceOnly />;
  return <ReconciliationScreen />;
}

function ReconciliationScreen() {
  const [report, setReport] = useState(null);
  const [integrity, setIntegrity] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [integrityError, setIntegrityError] = useState("");
  const [filters, setFilters] = useState({ domain: "", severity: "", reason: "" });
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [openKey, setOpenKey] = useState(null);
  const req = useRef(0);

  const load = useCallback(async () => {
    const id = ++req.current;                                   // only the latest request may update the screen
    setLoading(true);
    setError("");
    const [r, s] = await Promise.allSettled([API.get("/admin/finance/reconciliation"), API.get("/admin/finance/system-integrity")]);
    if (id !== req.current) return;
    if (r.status === "fulfilled") setReport(r.value.data);
    else setError(apiError(r.reason, "The reconciliation report could not be loaded."));
    if (s.status === "fulfilled") { setIntegrity(s.value.data); setIntegrityError(""); }
    else setIntegrityError(apiError(s.reason, "System integrity could not be loaded."));
    setLoading(false);
  }, []);
  useEffect(() => { load(); return () => { req.current += 1; }; }, [load]);

  const domains = useMemo(() => summarizeDomains(report), [report]);
  const issues = useMemo(() => flattenIssues(report), [report]);
  const filtered = useMemo(() => filterIssues(issues, { ...filters, q }), [issues, filters, q]);
  const view = paginate(filtered, page, PAGE_SIZE);
  const open = openKey ? issues.find((x) => x.key === openKey) : null;
  const setFilter = (k, v) => { setFilters((f) => ({ ...f, [k]: v, ...(k === "domain" ? { reason: "" } : {}) })); setPage(1); };
  const clear = () => { setFilters({ domain: "", severity: "", reason: "" }); setQ(""); setPage(1); };
  const filtering = filters.domain || filters.severity || filters.reason || q.trim();

  return (
    <div className="min-w-0 space-y-5" data-testid="recon-page">
      <PageHeader title="Finance reconciliation" icon={Scale}
        subtitle="Read-only checks across every money area. Nothing on this screen changes any record."
        actions={<Button variant="outline" className="h-11 rounded-full" onClick={load} disabled={loading} data-testid="recon-refresh">
          <RefreshCw size={16} className={loading ? "animate-spin" : ""} aria-hidden /> {loading ? "Running…" : "Refresh"}</Button>} />

      <p className="flex items-start gap-2 rounded-xl bg-brand-50 px-4 py-3 text-xs text-hg-text2 dark:bg-white/5 dark:text-muted2" data-testid="recon-readonly">
        <Eye size={14} className="mt-0.5 shrink-0" aria-hidden />
        Inspection only. Make any correction through the normal order, refund and finance workflows, then refresh this report.
      </p>

      {error && (
        <div role="alert" className="flex items-start gap-3 rounded-xl bg-danger/10 px-4 py-3 text-sm text-danger ring-1 ring-danger/25" data-testid="recon-error">
          <AlertTriangle size={18} className="mt-0.5 shrink-0" aria-hidden />
          <div className="min-w-0"><p className="font-semibold">The report could not be loaded.</p>
            <p className="break-words">{error}{report ? ` Showing the previous report from ${formatTime(report.generated_at)}.` : ""}</p></div>
        </div>
      )}

      {loading && !report && (
        <div className="hg-card flex items-center gap-3 p-5 text-sm text-muted2" role="status" data-testid="recon-loading">
          <Loader2 size={18} className="animate-spin" aria-hidden /> Running the reconciliation. This can take several seconds…
        </div>
      )}

      {report && (
        <>
          <Summary report={report} domains={domains} issues={issues} loading={loading}
            onDomain={(d) => { setFilters({ domain: d, severity: "", reason: "" }); setQ(""); setPage(1); }} activeDomain={filters.domain} />

          <section className="hg-card min-w-0 space-y-4 p-4 sm:p-6" aria-labelledby="recon-issues-h" data-testid="recon-issues">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 id="recon-issues-h" className="font-display text-lg font-semibold text-ink">Issues</h2>
              <span className="text-xs text-muted2" data-testid="recon-count">{filtered.length} of {issues.length} listed</span>
            </div>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
              <SearchBox value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Order number, ID or reference" testid="recon-search" />
              <FilterSelect label="Domain" value={filters.domain} onChange={(v) => setFilter("domain", v)} options={optionCounts(issues, "domain")} text={domainLabel} testid="recon-f-domain" />
              <FilterSelect label="Severity" value={filters.severity} onChange={(v) => setFilter("severity", v)} options={optionCounts(issues, "severity")} text={humanize} testid="recon-f-severity" />
              <FilterSelect label="Reason" value={filters.reason} onChange={(v) => setFilter("reason", v)}
                options={optionCounts(filterIssues(issues, { domain: filters.domain }), "reason")} text={reasonLabel} testid="recon-f-reason" />
              {filtering && <Button variant="ghost" className="h-11 rounded-full" onClick={clear} data-testid="recon-clear">Clear filters</Button>}
            </div>
            {domains.some((d) => d.capped) && (
              <p className="text-xs text-muted2" data-testid="recon-capped">The list shows at most {ISSUE_LIMIT} issues per domain; the check counts above are complete.</p>
            )}
            {view.total === 0 ? (
              <p className="rounded-xl bg-brand-50/60 px-4 py-6 text-center text-sm text-muted2 dark:bg-white/5" data-testid="recon-empty">
                {issues.length === 0 ? "No issues listed. Every domain's checks are shown above." : "No issues match these filters."}
              </p>
            ) : <IssueList items={view.items} onOpen={setOpenKey} />}
            <Pager page={view.page} pages={view.pages} total={view.total} onPage={setPage} t={PAGER_T} testid="recon-pager" />
          </section>
        </>
      )}

      <IntegrityPanel data={integrity} error={integrityError} loading={loading && !integrity} />

      <IssueDetail issue={open} onClose={() => setOpenKey(null)} />
    </div>
  );
}

function FilterSelect({ label, value, onChange, options, text, testid }) {
  const has = !value || options.some((o) => o.value === value);
  return (
    <select aria-label={label} className={SELECT} value={value} onChange={(e) => onChange(e.target.value)} data-testid={testid}>
      <option value="">{label}: all</option>
      {!has && <option value={value}>{text(value)} (0)</option>}
      {options.map((o) => <option key={o.value} value={o.value}>{text(o.value)} ({o.count})</option>)}
    </select>
  );
}

function Summary({ report, domains, issues, loading, onDomain, activeDomain }) {
  const sev = optionCounts(issues, "severity");
  const attention = domains.filter((d) => d.status !== "ok").length;
  return (
    <section className="hg-card min-w-0 space-y-4 p-4 sm:p-6" aria-labelledby="recon-summary-h" data-testid="recon-summary">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 id="recon-summary-h" className="flex flex-wrap items-center gap-2 font-display text-lg font-semibold text-ink">
            Overall <StatusPill status={report.status} /></h2>
          <p className="mt-1 text-xs text-muted2">Generated {formatTime(report.generated_at)}{loading ? " · refreshing…" : ""}
            {report.read_only ? " · read-only report" : ""}</p>
        </div>
        <div className="flex flex-wrap gap-1.5 text-xs" data-testid="recon-sev-counts">
          <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-muted2 dark:bg-white/5">{attention} of {domains.length} domains need a look</span>
          {sev.map((s) => <Pill key={s.value} tone={SEVERITY_TONE[s.value] || SEVERITY_TONE.unrated}>{humanize(s.value)}: {s.count}</Pill>)}
        </div>
      </div>
      <ul className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3" data-testid="recon-domains">
        {domains.map((d) => <DomainCard key={d.name} d={d} onDomain={onDomain} active={activeDomain === d.name} />)}
      </ul>
    </section>
  );
}

function DomainCard({ d, onDomain, active }) {
  const flagged = d.checks.filter((c) => c.flagged);
  return (
    <li className={`min-w-0 rounded-2xl bg-white/60 p-4 ring-1 dark:bg-white/5 ${active ? "ring-hg-gold" : "ring-brand-100 dark:ring-white/10"}`} data-testid={`recon-domain-${d.name}`}>
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 break-words font-semibold text-ink">{domainLabel(d.name)}</h3>
        <StatusPill status={d.status} />
      </div>
      {d.error && <p className="mt-2 text-xs text-danger">This check did not finish ({d.error}). Other domains are unaffected; refresh to retry.</p>}
      {flagged.length > 0 && (
        <ul className="mt-2 space-y-1 text-xs">
          {flagged.map((c) => <li key={c.name} className="flex justify-between gap-2"><span className="min-w-0 break-words text-ink">{checkLabel(c.name)}</span>
            <span className="font-semibold tabular-nums text-aurum-700 dark:text-hg-gold">{c.count}</span></li>)}
        </ul>
      )}
      {d.checks.length > 0 && (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-muted2 hover:text-ink">All checks ({d.checks.length})</summary>
          <ul className="mt-1.5 space-y-1">
            {d.checks.map((c) => <li key={c.name} className="flex justify-between gap-2">
              <span className="min-w-0 break-words text-muted2">{checkLabel(c.name)}{c.attention ? "" : " (info)"}</span>
              <span className={`tabular-nums ${c.flagged ? "font-semibold text-ink" : "text-muted2"}`}>{typeof c.count === "object" ? JSON.stringify(c.count) : isPaiseField(c.name) ? (formatPaise(c.count) ?? String(c.count)) : String(c.count)}</span></li>)}
          </ul>
        </details>
      )}
      <div className="mt-3 flex items-center justify-between gap-2 text-xs">
        <span className="text-muted2">{d.listed} listed{d.capped ? ` (first ${ISSUE_LIMIT})` : ""}</span>
        {d.listed > 0 && <button type="button" className="min-h-[44px] rounded-full px-2 font-medium text-hg-violet underline-offset-2 hover:underline dark:text-hg-gold"
          onClick={() => onDomain(d.name)} data-testid={`recon-show-${d.name}`}>Show issues</button>}
      </div>
    </li>
  );
}

const ref = (x) => x.orderNumber || x.orderIds.join(", ") || x.orderRef || x.reference || "—";

function IssueList({ items, onOpen }) {
  return (
    <>
      {/* phones: cards */}
      <ul className="space-y-2 md:hidden" data-testid="recon-cards">
        {items.map((x) => (
          <li key={x.key}>
            <button type="button" onClick={() => onOpen(x.key)} className="flex w-full min-w-0 items-start gap-3 rounded-xl bg-white/60 p-3 text-left ring-1 ring-brand-100 hover:ring-hg-gold dark:bg-white/5 dark:ring-white/10" data-testid="recon-card">
              <span className="min-w-0 flex-1 space-y-1">
                <span className="flex flex-wrap items-center gap-1.5"><SeverityPill severity={x.severity} /><span className="text-[11px] text-muted2">{domainLabel(x.domain)}</span></span>
                <span className="block break-words text-sm font-medium text-ink">{reasonLabel(x.reason)}</span>
                <span className="block break-all font-mono text-xs text-muted2">{ref(x)}</span>
                {x.raw.amount_paise != null && <span className="block text-xs tabular-nums text-ink">{formatPaise(x.raw.amount_paise) ?? `${x.raw.amount_paise} paise`}</span>}
              </span>
              <ChevronRight size={16} className="mt-1 shrink-0 text-muted2" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
      {/* tablets and up: a table that scrolls inside its own box */}
      <div className="hidden overflow-x-auto rounded-xl ring-1 ring-brand-100 dark:ring-white/10 md:block">
        <table className="w-full min-w-[720px] text-left text-sm" data-testid="recon-table">
          <thead className="bg-brand-50/70 text-xs text-muted2 dark:bg-white/5">
            <tr><th className="px-3 py-2 font-medium">Severity</th><th className="px-3 py-2 font-medium">Domain</th><th className="px-3 py-2 font-medium">Reason</th>
              <th className="px-3 py-2 font-medium">Order / reference</th><th className="px-3 py-2 text-right font-medium">Amount</th><th className="px-3 py-2"><span className="sr-only">Details</span></th></tr>
          </thead>
          <tbody>
            {items.map((x) => (
              <tr key={x.key} className="border-t border-brand-50 align-top dark:border-white/10" data-testid="recon-row">
                <td className="px-3 py-2"><SeverityPill severity={x.severity} /></td>
                <td className="whitespace-nowrap px-3 py-2 text-xs text-muted2">{domainLabel(x.domain)}</td>
                <td className="px-3 py-2 text-ink">{reasonLabel(x.reason)}</td>
                <td className="max-w-[16rem] break-all px-3 py-2 font-mono text-xs text-ink">{ref(x)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{x.raw.amount_paise != null ? (formatPaise(x.raw.amount_paise) ?? `${x.raw.amount_paise} paise`) : "—"}</td>
                <td className="px-3 py-2 text-right"><Button size="sm" variant="outline" className="rounded-full" onClick={() => onOpen(x.key)} data-testid="recon-view">View</Button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Value({ k, v }) {
  if (v === null || v === undefined || v === "") return <span className="text-muted2">—</span>;
  if (isPaiseField(k)) {
    const f = formatPaise(v);
    return <span className="tabular-nums">{f ?? String(v)} <span className="text-xs text-muted2">({String(v)} paise)</span></span>;
  }
  if (k === "order_id") {
    return <span className="flex flex-wrap gap-x-3 gap-y-1">{splitIds(v).map((id) => (
      <Link key={id} to={`/admin/orders/${encodeURIComponent(id)}`} className="break-all font-mono text-xs font-medium text-hg-violet underline dark:text-hg-gold" data-testid="recon-order-link">{id}</Link>))}</span>;
  }
  if (k === "severity") return <SeverityPill severity={String(v).toLowerCase()} />;
  if (k === "reason" || k === "issue") return <span>{reasonLabel(v)} <span className="block break-all font-mono text-[11px] text-muted2">{String(v)}</span></span>;
  if (k === "detected_at") return <span>{formatTime(v)}</span>;
  if (Array.isArray(v)) {
    return v.length === 0 ? <span className="text-muted2">none</span>
      : <span className="flex flex-wrap gap-1">{v.map((x, i) => <span key={i} className="break-all rounded bg-brand-50 px-1.5 py-0.5 font-mono text-[11px] dark:bg-white/5">{typeof x === "object" ? JSON.stringify(x) : String(x)}</span>)}</span>;
  }
  if (typeof v === "object") {
    return (
      <dl className="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        {Object.entries(v).map(([kk, vv]) => <React.Fragment key={kk}><dt className="text-muted2">{fieldLabel(kk)}</dt>
          <dd className="min-w-0 break-all font-mono text-ink">{vv == null || vv === "" ? "—" : isPaiseField(kk) ? (formatPaise(vv) ?? String(vv)) : typeof vv === "object" ? JSON.stringify(vv) : String(vv)}</dd></React.Fragment>)}
      </dl>
    );
  }
  return <span className="break-all font-mono text-xs">{String(v)}</span>;
}

function IssueDetail({ issue, onClose }) {
  const raw = issue?.raw || {};
  const keys = Object.keys(raw);
  const ordered = [...FIELD_ORDER.filter((k) => keys.includes(k)), ...keys.filter((k) => !FIELD_ORDER.includes(k)).sort()];
  return (
    <Dialog open={!!issue} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[88vh] w-[calc(100vw-2rem)] max-w-2xl overflow-y-auto rounded-2xl" data-testid="recon-detail">
        {issue && (
          <>
            <DialogHeader>
              <DialogTitle className="pr-6 font-display text-ink">{reasonLabel(issue.reason)}</DialogTitle>
              <DialogDescription className="text-muted2">{domainLabel(issue.domain)} · read-only finding</DialogDescription>
            </DialogHeader>
            <div className="rounded-xl bg-brand-50 p-3 text-sm text-ink dark:bg-white/5" data-testid="recon-remediation">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted2">Recommended remediation</p>
              <p className="mt-1">{remediationText(raw.remediation)}</p>
              {raw.remediation && <p className="mt-1 break-all font-mono text-[11px] text-muted2">{String(raw.remediation)}</p>}
              <p className="mt-2 text-xs text-muted2">Nothing can be changed from this screen.</p>
            </div>
            <dl className="divide-y divide-brand-50 text-sm dark:divide-white/10" data-testid="recon-fields">
              {ordered.filter((k) => k !== "remediation").map((k) => (
                <div key={k} className="grid grid-cols-1 gap-1 py-2 sm:grid-cols-[10rem_minmax(0,1fr)] sm:gap-3">
                  <dt className="text-xs font-medium text-muted2">{fieldLabel(k)}</dt>
                  <dd className="min-w-0 text-ink"><Value k={k} v={raw[k]} /></dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function IntegrityPanel({ data, error, loading }) {
  const mp = data?.money_protection;
  const areas = Object.entries(mp?.areas || {});
  const jobs = Array.isArray(data?.jobs) ? data.jobs : [];
  return (
    <section className="hg-card min-w-0 space-y-3 p-4 sm:p-6" aria-labelledby="recon-integrity-h" data-testid="recon-integrity">
      <h2 id="recon-integrity-h" className="font-display text-lg font-semibold text-ink">System integrity</h2>
      {loading && <p className="flex items-center gap-2 text-sm text-muted2"><Loader2 size={16} className="animate-spin" aria-hidden /> Loading…</p>}
      {error && <p role="alert" className="text-sm text-danger" data-testid="recon-integrity-error">{error}</p>}
      {data && (
        <div className="grid min-w-0 grid-cols-1 gap-3 md:grid-cols-3">
          <div className="min-w-0 rounded-2xl bg-white/60 p-4 ring-1 ring-brand-100 dark:bg-white/5 dark:ring-white/10">
            <div className="flex items-center justify-between gap-2"><h3 className="text-sm font-semibold text-ink">Money protection</h3>
              <StatusPill status={mp?.ready ? "ok" : "error"} /></div>
            {!mp?.ready && <p className="mt-1 text-xs text-danger">Not ready: money writes are refused until the required indexes are in place.</p>}
            <ul className="mt-2 space-y-1 text-xs">
              {areas.map(([a, s]) => <li key={a} className="flex justify-between gap-2"><span className="min-w-0 break-words text-muted2">{humanize(a)}</span>
                <span className={s?.state === "ok" ? "text-hg-success" : "font-semibold text-danger"}>{humanize(s?.state || "unknown")}
                  {(s?.missing?.length || 0) + (s?.conflict?.length || 0) > 0 ? ` (${(s?.missing?.length || 0) + (s?.conflict?.length || 0)})` : ""}</span></li>)}
            </ul>
          </div>
          <div className="min-w-0 rounded-2xl bg-white/60 p-4 ring-1 ring-brand-100 dark:bg-white/5 dark:ring-white/10">
            <h3 className="text-sm font-semibold text-ink">Post-payment completion</h3>
            <dl className="mt-2 space-y-1 text-xs">
              <div className="flex justify-between gap-2"><dt className="text-muted2">Awaiting completion</dt><dd className="tabular-nums text-ink">{data.completion?.awaiting_completion ?? "—"}</dd></div>
              <div className="flex justify-between gap-2"><dt className="text-muted2">Blocked for finance</dt><dd className="tabular-nums text-ink">{data.completion?.blocked_for_finance ?? "—"}</dd></div>
            </dl>
          </div>
          <div className="min-w-0 rounded-2xl bg-white/60 p-4 ring-1 ring-brand-100 dark:bg-white/5 dark:ring-white/10">
            <h3 className="text-sm font-semibold text-ink">Repair jobs</h3>
            {jobs.length === 0 ? <p className="mt-2 text-xs text-muted2">No repair job checkpoints recorded.</p> : (
              <ul className="mt-2 space-y-1.5 text-xs">
                {jobs.map((j, i) => <li key={j.job || i} className="min-w-0">
                  <span className="break-all font-mono text-ink">{String(j.job)}</span>
                  <span className="block text-muted2">{j.in_progress ? "in progress" : "finished"} · {formatTime(j.updated_at || j.at)}
                    {j.scanned != null ? ` · scanned ${j.scanned}` : ""}{j.failed != null ? ` · failed ${j.failed}` : ""}</span></li>)}
              </ul>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
