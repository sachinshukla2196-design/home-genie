import React, { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Logo } from "@/components/Logo";
import { API } from "@/lib/api";
import { claimHeldReferral, holdReferral } from "@/lib/sellerRef";
import { visitorId } from "@/lib/campaignRef";

/** Programme 08: a HomeGenie's tracked product link (/s/<code>). The server confirms the link and counts the visit (no personal
 *  data) and, for an active HomeGenie, returns a signed referral token valid for 15 days from this opening. This browser keeps
 *  the most recent such token (lib/sellerRef.js) and saves the opening to the account if the visitor is signed in; the server
 *  decides the purchase winner at the first paid purchase. Then the product opens. Signing in may
 *  be needed first; the token survives that. Invalid, revoked or unavailable links store nothing. */
const MESSAGES = {
  unknown: "This link is not valid.",
  revoked: "This link is no longer active.",
  product_unavailable: "This product is not available right now.",
};

export default function ShareLanding() {
  const { code } = useParams();
  const navigate = useNavigate();
  const [state, setState] = useState({ phase: "loading" });

  useEffect(() => {
    let alive = true;
    API.post(`/marketing/visit/${encodeURIComponent(code || "")}`, { visitor: visitorId() })
      .then(({ data }) => {
        if (!alive) return;
        if (data.valid && data.self) { setState({ phase: "self", product: data.product_id }); return; }
        if (data.valid) {
          if (holdReferral(data.referral)) claimHeldReferral();
          navigate(`/app/products/${data.product_id}`, { replace: true });
          return;
        }
        setState({ phase: "invalid", reason: data.reason });
      })
      .catch(() => alive && setState({ phase: "error" }));
    return () => { alive = false; };
  }, [code, navigate]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-cream-100 px-4" data-testid="share-landing">
      <div className="hg-card w-full max-w-md p-6 text-center">
        <div className="mb-4 flex justify-center"><Logo /></div>
        {state.phase === "loading" && <p className="text-sm text-muted2" data-testid="share-landing-loading">Opening the product…</p>}
        {state.phase === "self" && (
          <>
            <p className="text-sm text-ink" data-testid="share-landing-self">This is your own link. Your own visits and purchases are not counted.</p>
            <Link to={`/app/products/${state.product}`} className="hg-btn mt-4 inline-flex rounded-full px-5 py-2.5 text-sm font-semibold">See the product</Link>
          </>
        )}
        {(state.phase === "invalid" || state.phase === "error") && (
          <>
            <p className="text-sm text-ink" data-testid="share-landing-invalid">
              {state.phase === "error" ? "We could not open this link. Please try again." : (MESSAGES[state.reason] || MESSAGES.unknown)}
            </p>
            <Link to="/app/products" className="hg-btn mt-4 inline-flex rounded-full px-5 py-2.5 text-sm font-semibold">Browse the shop</Link>
          </>
        )}
      </div>
    </div>
  );
}
