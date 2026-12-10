import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Link } from "react-router-dom";
import { Switch } from "@/components/ui/switch";
import { API, apiError } from "@/lib/api";

/** Programme 08: promotional messages, kept apart from service notifications. Off until the customer opts in; order, payment,
 *  delivery and account notifications are never affected by this choice. Nothing is e-mailed, texted or pushed. */
export function OffersPanel() {
  const [consent, setConsent] = useState(null);
  const [inbox, setInbox] = useState(null);
  const load = useCallback(() => {
    API.get("/me/marketing-consent").then(({ data }) => setConsent(data)).catch(() => {});
    API.get("/promotions/inbox").then(({ data }) => setInbox(data)).catch(() => {});
  }, []);
  useEffect(() => { load(); }, [load]);
  const toggle = async (v) => {
    try { await API.put("/me/marketing-consent", { opt_in: v }); toast.success(v ? "You will see offers here." : "Offers are turned off."); load(); }
    catch (e) { toast.error(apiError(e)); }
  };
  if (!consent) return null;
  return (
    <section className="hg-card space-y-3 p-4" aria-label="Offers" data-testid="offers-panel">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-display text-base font-semibold text-ink">Offers</h2>
          <p className="text-xs text-muted2">{consent.notice}</p>
        </div>
        <Switch checked={consent.opt_in} onCheckedChange={toggle} aria-label="Show offers" data-testid="offers-optin" />
      </div>
      {consent.opt_in && inbox && !inbox.messages.length && <p className="text-sm text-muted2" data-testid="offers-empty">No offers right now.</p>}
      {consent.opt_in && inbox?.messages.map((m) => (
        <div key={m.campaign_id} className="rounded-xl bg-brand-50/60 p-3 text-sm dark:bg-white/5" data-testid={`offer-${m.campaign_id}`}>
          <div className="font-semibold text-ink">{m.title}</div>
          <div className="text-ink">{m.body}</div>
          <div className="mt-1 text-xs text-muted2">{m.terms.eligibility} Refunds: {m.terms.refund_rule} Cancellation: {m.terms.cancellation_rule}</div>
          {m.link && <Link to={m.link} className="mt-1 inline-block text-xs font-medium text-hg-violet">See the offer</Link>}
        </div>
      ))}
    </section>
  );
}
