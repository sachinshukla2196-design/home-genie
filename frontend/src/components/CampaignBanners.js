import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { API } from "@/lib/api";
import { rememberCampaignClick, visitorId } from "@/lib/campaignRef";

/** Programme 08: banners of LIVE, approved campaigns (GET /api/promotions/live). A view is reported once per browser per day
 *  (an estimate), a tap is reported and remembered so an order from this browser can be counted as "attributed" in campaign
 *  reports. No coupon codes are shown here (coupon checkout awaits OD-P08-02). Nothing is rendered when no campaign is live. */
export function CampaignBanners() {
  const [banners, setBanners] = useState([]);
  const navigate = useNavigate();
  useEffect(() => {
    let alive = true;
    API.get("/promotions/live").then(({ data }) => {
      if (!alive) return;
      const list = data.banners || [];
      setBanners(list);
      const v = visitorId();
      list.forEach((b) => API.post(`/promotions/${b.campaign_id}/event`, { kind: "view", visitor: v }).catch(() => {}));
    }).catch(() => {});
    return () => { alive = false; };
  }, []);
  if (!banners.length) return null;
  const open = (b) => {
    API.post(`/promotions/${b.campaign_id}/event`, { kind: "click", visitor: visitorId() }).catch(() => {});
    rememberCampaignClick(b.campaign_id);
    if (b.link) navigate(b.link);
  };
  return (
    <div className="space-y-4" data-testid="campaign-banners">
      {banners.map((b) => {
        const inner = (
          <>
            <picture>
              {b.image_mobile && <source media="(max-width: 640px)" srcSet={b.image_mobile} />}
              <img src={b.image_desktop} alt={b.alt} className="h-40 w-full rounded-3xl object-cover sm:h-56" loading="lazy" />
            </picture>
            <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/55 to-transparent p-4 text-left text-white">
              <div className="font-display text-lg font-semibold sm:text-2xl">{b.title}</div>{b.subtitle && <div className="text-sm text-white/85">{b.subtitle}</div>}
            </div>
          </>
        );
        return (
          <section key={b.campaign_id} aria-label={b.title} className="relative overflow-hidden rounded-3xl" data-testid="campaign-banner">
            {b.link
              ? <button type="button" onClick={() => open(b)} className="relative block w-full" data-testid={`campaign-banner-${b.campaign_id}`}>{inner}</button>
              : <div className="relative">{inner}</div>}
          </section>
        );
      })}
    </div>
  );
}
