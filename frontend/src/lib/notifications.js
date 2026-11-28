import { useCallback, useRef, useState } from "react";
import { toast } from "sonner";
import { API, apiError } from "@/lib/api";

/**
 * V6-04: deleting one of the signed-in user's own notifications (DELETE /api/notifications/{id}; a soft delete on the server,
 * which only ever touches the caller's own rows). The row is hidden at once (optimistic) and shown again if the server refuses.
 * One request per notification at a time, so a double click or a retry tap never sends a second request.
 */
export const UNREAD_EVENT = "hg:notifications-unread";

/** Tells the header bell / side-nav badge the new unread count without another request. */
export function announceUnread(unread) {
  if (typeof unread === "number" && typeof window !== "undefined") window.dispatchEvent(new CustomEvent(UNREAD_EVENT, { detail: { unread } }));
}

export function useNotificationDelete({ onDeleted, messages = {} } = {}) {
  const okMsg = messages.deleted || "Notification deleted";
  const failMsg = messages.failed || "The notification could not be deleted. Please try again.";
  const [hidden, setHidden] = useState(() => new Set());
  const [pending, setPending] = useState(() => new Set());
  const inflight = useRef(new Set());
  const toggle = (setter, id, on) => setter((s) => { const n = new Set(s); if (on) n.add(id); else n.delete(id); return n; });

  const remove = useCallback(async (n) => {
    const id = n && n.id;
    if (!id || inflight.current.has(id)) return false;
    inflight.current.add(id);
    toggle(setPending, id, true);
    toggle(setHidden, id, true);
    try {
      const { data } = await API.delete(`/notifications/${encodeURIComponent(id)}`);
      announceUnread(data && data.unread);
      toast.success(okMsg);
      if (onDeleted) onDeleted(n, data);
      return true;
    } catch (e) {
      toggle(setHidden, id, false);                 // restore: the server did not delete it
      toast.error(apiError(e, failMsg));
      return false;
    } finally {
      inflight.current.delete(id);
      toggle(setPending, id, false);
    }
  }, [onDeleted, okMsg, failMsg]);

  const visible = useCallback((items) => (items || []).filter((x) => !hidden.has(x.id)), [hidden]);
  return { remove, visible, isPending: (id) => pending.has(id), deleting: pending.size > 0 };
}
