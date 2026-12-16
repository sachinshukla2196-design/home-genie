import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { UserCheck, X } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { API, apiError } from "@/lib/api";

const NOTE_MIN = 10;
const NOTE_MAX = 1000;

/** Client-side check of the assessment note, with the same limits the server enforces (pure, unit-tested). */
export function assessmentError(note) {
  const n = (note || "").trim().length;
  if (n < NOTE_MIN) return `Write the suitability assessment (at least ${NOTE_MIN} characters).`;
  if (n > NOTE_MAX) return `The assessment must be at most ${NOTE_MAX} characters.`;
  return "";
}

// HomeGenie applications (owner decisions 2026-12-15): approval = the admin's suitability assessment, recorded with a mandatory
// note. No purchase is needed to be approved. Afterwards the HomeGenie's first personal purchase of at least Rs 2,500 excluding
// GST (the qualifying purchase) unlocks sharing and earns the one-time 30% benefit. Approval never pays or replays commission;
// the server re-checks authority and the account on every request and approves at most once.
export default function AdminActivations() {
  const [data, setData] = useState(null);
  const [pick, setPick] = useState(null);       // the applicant being assessed
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { const { data } = await API.get("/admin/activations"); setData(data); }
    catch (e) { toast.error(apiError(e)); setData({ items: [], error: true }); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const open = (user) => { setPick(user); setNote(""); setError(""); };
  const close = () => { if (!busy) setPick(null); };
  const approve = async () => {
    if (busy) return;
    const invalid = assessmentError(note);
    if (invalid) { setError(invalid); return; }
    setBusy(true); setError("");
    try {
      const { data: r } = await API.post(`/admin/activations/${pick.id}/approve`, { assessment_note: note.trim() });
      toast.success(r.already ? "Already approved" : "HomeGenie application approved");
      setPick(null); load();
    } catch (e) { setError(apiError(e)); } finally { setBusy(false); }
  };

  return (
    <div data-testid="admin-activations">
      <PageHeader title="HomeGenie applications" subtitle="Assess each application and approve suitable applicants. Approval needs no purchase; sharing opens after the approved HomeGenie's first purchase of ₹2,500 or more excluding GST." icon={UserCheck} />
      <SectionCard title="Waiting for assessment" bodyClassName="p-0">
        {!data ? <Skeleton className="m-4 h-24" /> : data.error ? (
          <p className="p-5 text-sm text-danger" role="alert" data-testid="activations-error">The applications could not be loaded. <button type="button" className="underline" onClick={() => { setData(null); load(); }}>Try again</button></p>
        ) : data.items.length === 0 ? (
          <p className="p-5 text-sm text-muted2" data-testid="activations-empty">No HomeGenie application is waiting for assessment.</p>
        ) : (
          <ul className="divide-y divide-brand-50">
            {data.items.map(({ user }) => (
              <li key={user.id} className="flex flex-wrap items-center justify-between gap-3 p-4" data-testid={`activation-${user.distributor_id}`}>
                <div className="min-w-0">
                  <p className="font-medium text-ink">{user.full_name} <span className="font-mono text-xs text-muted2">{user.distributor_id}</span></p>
                  <p className="text-xs text-muted2">
                    {[user.city, user.state].filter(Boolean).join(", ") || "Location not given"}
                    {user.created_at ? ` · applied ${new Date(user.created_at).toLocaleDateString("en-IN")}` : ""}
                  </p>
                </div>
                <Button size="sm" className="hg-btn rounded-full" onClick={() => open(user)} data-testid={`activation-review-${user.distributor_id}`}>Assess & approve</Button>
              </li>
            ))}
          </ul>
        )}
      </SectionCard>

      {pick && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm" onClick={close} data-testid="activation-modal">
          <form noValidate onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); approve(); }} className="hg-glass w-full max-w-md rounded-3xl p-5 sm:p-6"
            role="dialog" aria-modal="true" aria-labelledby="activation-modal-title">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 id="activation-modal-title" className="font-display text-lg font-semibold text-ink">Approve {pick.full_name}</h3>
                <p className="text-xs text-muted2">{pick.distributor_id}</p>
              </div>
              <button type="button" onClick={close} aria-label="Close" className="flex h-9 w-9 items-center justify-center rounded-full text-muted2 hover:bg-brand-50"><X size={18} /></button>
            </div>
            <p className="mt-4 text-sm text-muted2">Approval records your assessment and makes this applicant an approved HomeGenie. It pays nothing. Product sharing opens only after their first personal purchase of ₹2,500 or more excluding GST is paid.</p>
            <div className="mt-4">
              <Label htmlFor="activation-note" className="text-sm text-ink">Suitability assessment (required, kept internal)</Label>
              <textarea id="activation-note" value={note} maxLength={NOTE_MAX} rows={4} onChange={(e) => setNote(e.target.value)}
                className="mt-1.5 w-full rounded-xl border border-brand-50 bg-transparent p-3 text-sm text-ink focus:outline-none focus:ring-2 focus:ring-hg-gold/40"
                aria-invalid={Boolean(error)} aria-describedby="activation-note-help" data-testid="activation-note" />
              <p id="activation-note-help" className="mt-1 text-xs text-muted2">{note.trim().length}/{NOTE_MAX} · at least {NOTE_MIN} characters</p>
            </div>
            {error && <p role="alert" className="mt-3 text-sm text-danger" data-testid="activation-error">{error}</p>}
            <div className="mt-6 flex gap-3">
              <Button type="button" variant="outline" onClick={close} className="h-11 flex-1 rounded-full border-brand-50 bg-transparent">Cancel</Button>
              <Button type="submit" disabled={busy} className="hg-btn h-11 flex-1 rounded-full" data-testid="activation-confirm">{busy ? "Approving…" : "Approve application"}</Button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
