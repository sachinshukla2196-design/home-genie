import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Gift, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useI18n } from "@/context/I18nContext";
import { API, apiError } from "@/lib/api";

/**
 * Reward catalogue and requests (founder work order 2026-12-10, Part 6) from backend/rewards.py. The server decides everything:
 * which items are shown, whether requests are open, whether this member can request, the points price and the stock. Points are
 * set aside on request and used only when the reward is handed over. Nothing here promises delivery or a date.
 */
const STATUS_TONE = { available: "bg-hg-success/15 text-hg-success", planned: "bg-hg-gold/15 text-hg-gold", unavailable: "bg-brand-50 text-muted2" };
const num = (v) => Number(v || 0).toLocaleString("en-IN");
const newKey = () => (window.crypto?.randomUUID ? window.crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`).replace(/-/g, "");

/** Why an item cannot be requested right now, or null if it can (pure, unit-tested). */
export function blockReason(item, cat) {
  if (cat?.paused) return "paused";
  if (!cat?.can_redeem) return cat?.redemption_enabled ? "inactive" : "off";
  if (item.status === "planned") return "planned";
  if (item.status !== "available") return "unavailable";
  if (!item.in_stock) return "stock";
  if ((cat.points_available || 0) < item.points_required) return "points";
  return null;
}

export function RewardsCatalogue() {
  const { t, lang } = useI18n();
  const [cat, setCat] = useState(null);
  const [reqs, setReqs] = useState(null);
  const [ask, setAsk] = useState(null);          // {item, key}
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    API.get("/rewards/catalogue").then(({ data }) => setCat(data)).catch(() => setCat({ items: [] }));
    API.get("/rewards/redemptions").then(({ data }) => setReqs(data.items || [])).catch(() => setReqs([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  const send = async () => {
    setBusy(true);
    try {
      await API.post("/rewards/redeem", { item_id: ask.item.id, idempotency_key: ask.key });   // the same key on a retry: one request
      toast.success(t("rwc.sent"));
      setAsk(null);
      load();
    } catch (e) { toast.error(apiError(e)); }
    finally { setBusy(false); }
  };
  const cancel = async (rid) => {
    try { await API.post(`/rewards/redemptions/${rid}/cancel`, {}); toast.success(t("rwc.cancelled")); load(); }
    catch (e) { toast.error(apiError(e)); }
  };

  if (!cat) return <div className="hg-card flex justify-center p-6"><Loader2 className="animate-spin text-muted2" /></div>;
  const items = cat.items || [];
  return (
    <div className="space-y-5">
      <section className="hg-card p-5" aria-labelledby="rw-catalog-title" data-testid="rewards-catalog">
        <h2 id="rw-catalog-title" className="flex items-center gap-2 font-display text-lg font-semibold text-ink"><Gift size={18} className="text-hg-gold" /> {t("rwc.title")}</h2>
        {items.length === 0 ? <p className="mt-1.5 text-sm text-muted2" data-testid="rewards-catalog-notice">{t("rw.catalog.d")}</p> : (
          <>
            {!cat.redemption_enabled && <p className="mt-1.5 rounded-xl bg-hg-gold/10 p-3 text-sm text-ink" role="status" data-testid="rewards-off">{t("rwc.off")}</p>}
            {cat.redemption_enabled && cat.paused && (
              <div className="mt-1.5 space-y-1 rounded-xl bg-hg-gold/10 p-3 text-sm text-ink" role="status" data-testid="rewards-paused">
                <p className="font-medium">{t("rwc.paused")}</p>
                {cat.paused.purchase && <p>{t("withdraw.paused.purchase")}</p>}
                {cat.paused.compliance && <p data-testid="rewards-paused-compliance">{t("withdraw.paused.compliance")}</p>}
              </div>
            )}
            <p className="mt-2 text-sm text-muted2">{t("rwc.rules")}</p>
            <p className="mt-2 text-sm font-medium text-ink" data-testid="rewards-my-points">{t("rwc.yourPoints", { n: num(cat.points_available) })}</p>
            <ul className="mt-4 grid gap-3 sm:grid-cols-2">
              {items.map((it) => {
                const why = blockReason(it, cat);
                const name = lang === "hi" && it.name_hi ? it.name_hi : it.name;
                return (
                  <li key={it.id} className="hg-tile flex gap-3 p-3" data-testid={`reward-${it.id}`} data-status={it.status}>
                    {it.image ? <img src={it.image} alt={it.image_alt || name} className="h-20 w-20 shrink-0 rounded-xl object-cover" loading="lazy" />
                      : <span className="flex h-20 w-20 shrink-0 items-center justify-center rounded-xl bg-brand-50"><Gift size={24} className="text-muted2" /></span>}
                    <div className="min-w-0 flex-1 text-sm">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-semibold text-ink">{name}</span>
                        <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_TONE[it.status] || ""}`}>{t(`rwc.st.${it.status}`)}</span>
                        {it.is_demo && <span className="rounded-full bg-brand-50 px-2 py-0.5 text-[11px] text-muted2">{t("rwc.demo")}</span>}
                      </div>
                      <div className="mt-0.5 font-display font-semibold tabular-nums text-hg-gold">{t("rwc.points", { n: num(it.points_required) })}</div>
                      {it.description && <p className="mt-0.5 line-clamp-2 text-xs text-muted2">{it.description}</p>}
                      {it.status === "planned" && <p className="mt-1 text-xs text-muted2">{t("rwc.plannedNote")}</p>}
                      {why === null && (
                        <Button size="sm" className="hg-btn mt-2 h-9 rounded-full px-4" onClick={() => setAsk({ item: it, key: newKey() })} data-testid={`reward-redeem-${it.id}`}>{t("rwc.redeem")}</Button>
                      )}
                      {why === "points" && <p className="mt-1 text-xs text-muted2">{t("rwc.need", { n: num(it.points_required - (cat.points_available || 0)) })}</p>}
                      {why === "stock" && <p className="mt-1 text-xs text-muted2">{t("rwc.outOfStock")}</p>}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </section>

      {cat.items?.length > 0 || (reqs && reqs.length) ? (
        <section className="hg-card p-5" aria-labelledby="rw-req-title" data-testid="rewards-requests">
          <h2 id="rw-req-title" className="font-display text-lg font-semibold text-ink">{t("rwc.history")}</h2>
          {!reqs ? <Loader2 className="mt-2 animate-spin text-muted2" /> : reqs.length === 0 ? <p className="mt-1.5 text-sm text-muted2">{t("rwc.noHistory")}</p> : (
            <ul className="mt-3 space-y-2">
              {reqs.map((r) => (
                <li key={r.id} className="hg-tile flex flex-wrap items-center justify-between gap-2 p-3 text-sm" data-testid={`reward-req-${r.id}`} data-status={r.status}>
                  <span className="min-w-0"><span className="block font-medium text-ink">{r.item_name}</span>
                    <span className="text-xs text-muted2">{t("rwc.points", { n: num(r.points) })} · {t(`rwc.rs.${r.status}`)}{r.closed_reason_text ? ` · ${r.closed_reason_text}` : ""}</span></span>
                  {r.status === "requested" && <Button size="sm" variant="outline" className="h-9 rounded-full" onClick={() => cancel(r.id)} data-testid={`reward-cancel-${r.id}`}>{t("rwc.cancelReq")}</Button>}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      <Dialog open={!!ask} onOpenChange={(o) => !o && !busy && setAsk(null)}>
        <DialogContent className="max-w-md" data-testid="reward-confirm">
          <DialogHeader>
            <DialogTitle>{ask && t("rwc.confirmT", { name: lang === "hi" && ask.item.name_hi ? ask.item.name_hi : ask.item.name })}</DialogTitle>
            <DialogDescription>{ask && t("rwc.confirmD", { n: num(ask.item.points_required) })}</DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setAsk(null)} disabled={busy}>{t("rwc.cancel")}</Button>
            <Button className="hg-btn" onClick={send} disabled={busy} data-testid="reward-confirm-send">{busy && <Loader2 size={14} className="mr-1 animate-spin" />}{t("rwc.confirm")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
