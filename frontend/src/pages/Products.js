import React from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ShoppingCart } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/context/I18nContext";
import { useCart } from "@/context/CartContext";
import { MerchSections } from "@/components/MerchSections";
import { CampaignBanners } from "@/components/CampaignBanners";
import { Catalogue } from "@/components/shop/Catalogue";

/** The signed-in catalogue: the same Shop catalogue (components/shop/Catalogue.js) inside the app, plus banners and curated
 *  sections while browsing without a search or filter. */
export default function Products() {
  const { t } = useI18n();
  const { count } = useCart();
  const navigate = useNavigate();
  const [sp] = useSearchParams();
  const browsing = [...sp.keys()].length === 0;
  return (
    <div className="space-y-5">
      <div className="hidden flex-wrap items-center justify-between gap-3 lg:flex">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ink">{t("nav.products")}</h1>
          <p className="text-sm text-muted2">{t("shop.sub")}</p>
        </div>
        <Button onClick={() => navigate("/app/cart")} variant="outline" className="rounded-full border-forest/20 text-forest" data-testid="view-cart-btn">
          <ShoppingCart size={16} className="mr-1.5" /> {t("cart.title")} {count > 0 && `(${count})`}
        </Button>
      </div>
      {browsing && <CampaignBanners />}
      {browsing && <MerchSections />}
      <Catalogue base="/app/products" />
    </div>
  );
}
