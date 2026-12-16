import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { API, apiError } from "@/lib/api";

/**
 * Phase 5 (instruction section 8): an admin suspends an approved HomeGenie for suspected fraud or a policy violation, or reactivates
 * her after the review. The server (activation_routes.compliance_router) enforces the role, the 10-1000 character reason /
 * resolution and at least one piece of evidence, and keeps an append-only history. Admin screens are English (decision D-P4-11).
 */
export function complianceError(mode, text, evidence) {
  const t = (text || "").trim();
  if (t.length < 10 || t.length > 1000) {
    return mode === "suspend" ? "Write the reason for the suspension (10–1000 characters)."
      : "Write the review outcome and resolution (10–1000 characters).";
  }
  if (mode === "suspend" && !(evidence || "").split("\n").some((l) => l.trim())) {
    return "Add at least one piece of evidence (one per line: order number, document reference or finding).";
  }
  return null;
}

const EVENT = {
  compliance_suspended: "Compliance suspension", compliance_reactivated: "Reactivated after review", suspended: "Purchase-related suspension",
  suspension_cleared: "Purchase suspension cleared", qualified: "Qualifying purchase", qualification_confirmed: "Qualifying purchase confirmed",
};

export function ComplianceDialog({ user: u, mode, onClose, onDone }) {
  const [text, setText] = useState("");
  const [evidence, setEvidence] = useState("");
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [hist, setHist] = useState(null);

  useEffect(() => {
    API.get(`/admin/homegenies/${u.id}/suspension-history`).then(({ data }) => setHist(data.history || [])).catch(() => setHist([]));
  }, [u.id]);

  const submit = async () => {
    const why = complianceError(mode, text, evidence);
    setErr(why);
    if (why || busy) return;
    setBusy(true);
    try {
      if (mode === "suspend") {
        await API.post(`/admin/homegenies/${u.id}/compliance-suspension`,
          { reason: text.trim(), evidence: evidence.split("\n").map((l) => l.trim()).filter(Boolean) });
        toast.success(`${u.full_name} is suspended: withdrawals and redemptions are paused.`);
      } else {
        const { data } = await API.post(`/admin/homegenies/${u.id}/compliance-reactivation`, { resolution: text.trim() });
        toast.success(data.purchase_suspension_remains ? "Reactivated. A purchase-related suspension still applies."
          : `${u.full_name} is reactivated.`);
      }
      onDone();
    } catch (e) { setErr(apiError(e)); } finally { setBusy(false); }
  };

  const field = "w-full rounded-xl border border-brand-50 bg-white/70 p-3 text-sm text-ink dark:bg-white/5";
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm" data-testid="compliance-modal" role="dialog" aria-modal="true" aria-labelledby="compliance-title">
      <div className="hg-card max-h-[90vh] w-full max-w-lg overflow-y-auto p-5">
        <div className="flex items-start justify-between gap-3">
          <h2 id="compliance-title" className="font-display text-lg font-semibold text-ink">
            {mode === "suspend" ? "Compliance suspension" : "Reactivate after review"} · {u.full_name}
          </h2>
          <button onClick={onClose} aria-label="Close" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-muted2 hover:bg-brand-50"><X size={18} /></button>
        </div>
        <p className="mt-2 text-sm text-muted2">
          {mode === "suspend"
            ? "Links, the public shop, customer orders and sales continue. Commissions stay recorded but are held: no withdrawal and no reward redemption until an admin reactivates after review."
            : "Lifts the compliance suspension only. A purchase-related suspension, if any, is cleared only by a replacement qualifying purchase."}
        </p>
        <label className="mt-4 block text-sm font-medium text-ink" htmlFor="compliance-text">{mode === "suspend" ? "Reason" : "Review outcome and resolution"}</label>
        <textarea id="compliance-text" rows={3} value={text} onChange={(e) => setText(e.target.value)} className={`${field} mt-1`} data-testid="compliance-text" />
        {mode === "suspend" && (
          <>
            <label className="mt-3 block text-sm font-medium text-ink" htmlFor="compliance-evidence">Evidence (one per line)</label>
            <textarea id="compliance-evidence" rows={3} value={evidence} onChange={(e) => setEvidence(e.target.value)} className={`${field} mt-1`} data-testid="compliance-evidence" />
          </>
        )}
        {err && <p className="mt-2 text-sm text-danger" role="alert" data-testid="compliance-error">{err}</p>}
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} className="rounded-full">Cancel</Button>
          <Button onClick={submit} disabled={busy} className="hg-btn rounded-full" data-testid="compliance-confirm">
            {mode === "suspend" ? "Suspend" : "Reactivate"}
          </Button>
        </div>
        <h3 className="mt-5 text-sm font-semibold text-ink">History</h3>
        {hist === null ? <p className="text-xs text-muted2">Loading…</p> : hist.length === 0 ? (
          <p className="text-xs text-muted2" data-testid="compliance-history-empty">No suspension history.</p>
        ) : (
          <ul className="mt-2 space-y-2 text-xs" data-testid="compliance-history">
            {hist.map((h) => (
              <li key={h.id} className="hg-tile p-2.5">
                <div className="font-medium text-ink">{EVENT[h.event] || h.event} · {(h.at || "").slice(0, 16).replace("T", " ")}</div>
                {h.reason && <div className="text-muted2">Reason: {h.reason}</div>}
                {h.evidence?.length > 0 && <div className="text-muted2">Evidence: {h.evidence.join("; ")}</div>}
                {h.resolution && <div className="text-muted2">Resolution: {h.resolution}</div>}
                {h.order_number && <div className="text-muted2">Order {h.order_number}</div>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
