import React, { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { toast } from "sonner";
import { Banknote, Clock, CheckCircle2, XCircle, ShieldCheck, Lock, History, PauseCircle, AlertTriangle, Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { EmptyState } from "@/components/EmptyState";
import { PageHeader, SectionCard } from "@/components/PageHeader";
import { Stagger, StaggerItem, pressable } from "@/components/motion";
import { useI18n } from "@/context/I18nContext";
import { useAuth } from "@/context/AuthContext";
import { API, apiError } from "@/lib/api";
import { downloadCsv } from "@/components/vendor/kit";

const ICON = { pending: Clock, approved: CheckCircle2, paid: CheckCircle2, rejected: XCircle, payout_failed: AlertTriangle };
const PILL = {
  pending: "bg-hg-gold/15 text-hg-gold ring-hg-gold/30",
  approved: "bg-hg-violet/15 text-hg-violet ring-hg-lavender/30 dark:text-hg-lavender",
  paid: "bg-hg-success/15 text-hg-success ring-hg-success/30",
  rejected: "bg-danger/10 text-danger ring-danger/25",
  payout_failed: "bg-danger/10 text-danger ring-danger/25",
};

/** Status label key (pure): legacy "under_review" is shown as requested, like "pending". */
export const statusKey = (s) => `withdraw.status.${["pending", "under_review"].includes(s) ? "requested" : s}`;
/** The reason the member must see: a rejection or a failed payout (mandatory on the server). */
export const reasonOf = (r) => (r.status === "rejected" ? r.rejection_reason || r.admin_note
  : r.status === "payout_failed" ? r.failure_reason || r.admin_note : null) || null;

// Programme 03 (B-022): one key per withdrawal attempt, reused on every retry of it, so a retry after a lost response returns the
// same request instead of creating a second one. The server is the authority; this only lets it recognise the retry.
const newRequestKey = () => {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID();
  const b = window.crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
};

export default function Withdrawals() {
  const { t } = useI18n();
  const { user } = useAuth();
  const [w, setW] = useState(null);
  const [list, setList] = useState([]);
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState(null);
  const [stmt, setStmt] = useState({ date_from: "", date_to: "" });   // programme status from the server: can_withdraw, suspensions
  const attempt = useRef(null);            // { key, amount } of the attempt not yet answered by the server

  const load = () => {
    API.get("/wallet").then(({ data }) => setW(data)).catch(() => {});
    API.get("/me/homegenie-activation").then(({ data }) => setProg(data)).catch(() => setProg(null));
    API.get("/withdrawals").then(({ data }) => setList(data)).catch(() => {});
  };
  useEffect(() => { load(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async (e) => {
    e.preventDefault();
    const amt = Number(amount);
    if (!amt || amt <= 0) return toast.error(t("withdraw.enterAmount"));
    if (!attempt.current || attempt.current.amount !== amt) attempt.current = { key: newRequestKey(), amount: amt };
    setBusy(true);
    try {
      await API.post("/withdrawals", { amount: amt, request_key: attempt.current.key });
      attempt.current = null;
      toast.success(t("withdraw.submitted"));
      setAmount("");
      load();
    } catch (err) {
      const status = err?.response?.status;
      if (status && status < 500) attempt.current = null;   // answered: a new attempt gets a new key. No answer / 5xx: retry keeps it
      toast.error(apiError(err));
    } finally { setBusy(false); }
  };

  const available = Number(w?.available_balance || 0);

  return (
    <div className="mx-auto max-w-3xl space-y-5" data-testid="withdrawals-page">
      <PageHeader title={t("withdraw.title")} icon={Banknote} />

      <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
        className="hg-hero hg-sheen relative overflow-hidden rounded-3xl p-6 text-white sm:p-7">
        <span className="hg-orb -right-10 -top-12 h-40 w-40 bg-hg-pink/30" />
        <div className="relative">
          <div className="text-sm font-medium uppercase tracking-wider text-white/80">{t("wallet.available")}</div>
          <div className="mt-1 font-display text-4xl font-bold tabular-nums sm:text-5xl" data-testid="wd-available">
            {available.toLocaleString("en-IN")} pts
          </div>
          <p className="mt-2 text-xs text-white/75">{t("wallet.rate")}</p>
        </div>
      </motion.div>

      {user?.status !== "green" ? (
        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.08 }}
          className="hg-card flex items-start gap-3 p-5 text-sm text-ink" data-testid="wd-locked">
          <span className="hg-icon-chip !h-9 !w-9 shrink-0 !rounded-xl !bg-hg-gold/15 !text-hg-gold"><Lock size={17} /></span>
          <span className="pt-1.5">{t("referral.lockedNote")}</span>
        </motion.div>
      ) : prog?.applies && prog.can_withdraw === false ? (
        <div className="hg-card flex items-start gap-3 p-5 text-sm text-ink" data-testid="wd-paused" role="status">
          <span className="hg-icon-chip !h-9 !w-9 shrink-0 !rounded-xl !bg-hg-gold/15 !text-hg-gold"><PauseCircle size={17} /></span>
          <div className="space-y-1.5 pt-1">
            <p className="font-medium">{t("withdraw.paused.title")}</p>
            {prog.state === "purchase_suspended" && <p data-testid="wd-paused-purchase">{t("withdraw.paused.purchase")}</p>}
            {prog.compliance_suspended && <p data-testid="wd-paused-compliance">{t("withdraw.paused.compliance")}</p>}
            <p className="text-muted2">{t("withdraw.paused.keep")}</p>
          </div>
        </div>
      ) : (
        <motion.form initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.08, duration: 0.4 }}
          onSubmit={submit} className="hg-card p-5 sm:p-6" data-testid="wd-form">
          <h2 className="flex items-center gap-2.5 font-display text-lg font-semibold text-ink">
            <span className="hg-icon-chip !h-9 !w-9 !rounded-xl"><Banknote size={18} /></span> {t("withdraw.request")}
          </h2>
          <p className="mt-2 text-sm text-muted2">{t("withdraw.note")}</p>
          <div className="mt-4 flex flex-col gap-3 sm:flex-row">
            <Input type="number" min="1" value={amount} onChange={(e) => setAmount(e.target.value)}
              placeholder={t("withdraw.amount")} aria-label={t("withdraw.amount")} className="w-full sm:max-w-[240px]" data-testid="wd-amount" />
            <motion.div {...pressable}>
              <Button type="submit" disabled={busy} className="hg-btn h-11 w-full rounded-full px-6 sm:w-auto" data-testid="wd-submit">
                <Banknote size={16} className="mr-1.5" /> {t("withdraw.request")}
              </Button>
            </motion.div>
          </div>
          <div className="hg-tile mt-4 flex items-start gap-2 p-3 text-xs text-muted2">
            <ShieldCheck size={15} className="mt-0.5 shrink-0 text-hg-violet dark:text-hg-lavender" />
            <span>{t("withdraw.kycNote")}</span>
          </div>
        </motion.form>
      )}

      <SectionCard title={t("stmt.title")} icon={Download}>
        <p className="mb-3 text-sm text-muted2">{t("stmt.help")}</p>
        <div className="flex flex-wrap items-end gap-3" data-testid="hg-statement">
          <label className="text-sm text-ink">{t("stmt.from")}<Input type="date" value={stmt.date_from} onChange={(e) => setStmt((s) => ({ ...s, date_from: e.target.value }))} className="mt-1" data-testid="stmt-from" /></label>
          <label className="text-sm text-ink">{t("stmt.to")}<Input type="date" value={stmt.date_to} onChange={(e) => setStmt((s) => ({ ...s, date_to: e.target.value }))} className="mt-1" data-testid="stmt-to" /></label>
          {["pdf", "xlsx"].map((f) => (
            <Button key={f} variant="outline" className="h-10 rounded-full px-4" data-testid={`stmt-${f}`}
              onClick={() => downloadCsv("/wallet/statement/export", `homegenie-statement.${f}`, { format: f, ...Object.fromEntries(Object.entries(stmt).filter(([, v]) => v)) })
                .catch((e) => toast.error(e.message || apiError(e)))}>
              <Download size={15} className="mr-1.5" /> {t(`stmt.${f}`)}
            </Button>
          ))}
        </div>
      </SectionCard>

      <SectionCard title={t("withdraw.history")} icon={History}>
        {list.length === 0 ? (
          <EmptyState icon={Banknote} title={t("withdraw.empty")} testid="wd-empty" />
        ) : (
          <Stagger className="space-y-2.5">
            {list.map((r) => {
              const Icon = ICON[r.status] || Clock;
              const reason = reasonOf(r);
              return (
                <StaggerItem key={r.id} className="hg-tile flex items-center justify-between gap-3 p-3.5" data-testid={`wd-row-${r.request_number}`}>
                  <div className="flex min-w-0 items-center gap-3">
                    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ring-1 ${PILL[r.status] || PILL.pending}`}><Icon size={16} /></span>
                    <div className="min-w-0">
                      <div className="truncate font-medium text-ink">{r.request_number}</div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted2">
                        <span>{(r.created_at || "").slice(0, 10)}</span>
                        <span className={`rounded-full px-2.5 py-0.5 font-semibold ring-1 ${PILL[r.status] || PILL.pending}`} data-testid="wd-status">{t(statusKey(r.status))}</span>
                      </div>
                      {reason && (
                        <p className="mt-1 text-xs text-ink" data-testid="wd-reason">
                          {t("withdraw.reason", { r: reason })} {t("withdraw.returned")}
                        </p>
                      )}
                    </div>
                  </div>
                  <span className="shrink-0 font-display font-semibold tabular-nums text-ink">{Number(r.amount).toLocaleString("en-IN")} pts</span>
                </StaggerItem>
              );
            })}
          </Stagger>
        )}
      </SectionCard>
    </div>
  );
}
