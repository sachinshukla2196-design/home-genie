import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { ShoppingBag, UserRound, LogIn } from "lucide-react";
import { Logo } from "@/components/Logo";
import { LanguageSwitcher } from "@/components/LanguageSwitcher";
import { Catalogue } from "@/components/shop/Catalogue";
import ProductDetail from "@/pages/ProductDetail";
import { useI18n } from "@/context/I18nContext";
import { useAuth } from "@/context/AuthContext";
import { useCart } from "@/context/CartContext";
import { homeRouteFor } from "@/lib/homeRoute";

/** The public shop (work order 2026-12-11, Part 5): anyone can browse, search and open products; buying needs an account
 *  (the cart is kept on this device and the visitor signs in at checkout). */
export function ShopShell({ children }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const { count } = useCart();
  const navigate = useNavigate();
  const toCart = () => navigate(user ? "/app/cart" : "/login?next=/app/cart");
  return (
    <div className="min-h-screen bg-[#FFFDF8]" data-testid="shop-page">
      <header className="sticky top-0 z-40 border-b border-[#C9A13B]/20 bg-[#FBF6EC]/90 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-2 px-4 sm:h-[72px] sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link to="/" aria-label="HOME GENIES home" data-testid="shop-logo"><Logo size="md" className="hidden sm:inline-flex" /><Logo size="sm" className="sm:hidden" showText={false} /></Link>
            <Link to="/shop" className="hidden rounded-full bg-[#3B2417] px-3.5 py-1.5 text-sm font-semibold tracking-wide text-[#FBF1DA] md:inline-flex" aria-current="page">{t("shop.title")}</Link>
          </div>
          <div className="flex items-center gap-1.5 sm:gap-2.5">
            <LanguageSwitcher />
            <button type="button" onClick={toCart} className="relative inline-flex h-10 w-10 items-center justify-center rounded-full border-[1.5px] border-[#3B2417]/60 bg-[#FFFDF8] text-[#3B2417] hover:bg-[#F4E6C6]"
              aria-label={t("shop.cartCount", { n: count })} data-testid="shop-cart">
              <ShoppingBag size={18} aria-hidden />
              {count > 0 && <span className="absolute -right-1 -top-1 min-w-[20px] rounded-full bg-[#A8562F] px-1 text-center text-[11px] font-bold leading-5 text-white">{count}</span>}
            </button>
            {user ? (
              <Link to={homeRouteFor(user)} className="inline-flex h-10 items-center gap-1.5 rounded-full border-[1.5px] border-[#3B2417]/70 bg-[#FFFDF8] px-3 text-sm font-semibold text-[#3B2417] hover:bg-[#F4E6C6] sm:px-4" data-testid="shop-account">
                <UserRound size={16} aria-hidden /><span className="hidden sm:inline">{t("shop.account")}</span>
              </Link>
            ) : (
              <Link to="/login" className="inline-flex h-10 items-center gap-1.5 rounded-full border-[1.5px] border-[#3B2417]/70 bg-[#FFFDF8] px-3 text-sm font-semibold text-[#3B2417] hover:bg-[#F4E6C6] sm:px-4" data-testid="shop-login">
                <LogIn size={16} aria-hidden /><span className="hidden sm:inline">{t("shop.login")}</span>
              </Link>
            )}
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6 sm:py-8">{children}</main>
    </div>
  );
}

export default function Shop() {
  const { t } = useI18n();
  return (
    <ShopShell>
      <div className="mb-6">
        <h1 className="font-serif text-3xl font-extrabold text-[#2B1A10] sm:text-4xl" data-testid="shop-title">{t("shop.title")}</h1>
        <p className="mt-1 text-sm text-muted2 sm:text-base">{t("shop.sub")}</p>
      </div>
      <Catalogue base="/shop" />
    </ShopShell>
  );
}

export function ShopProduct() {
  return <ShopShell><ProductDetail /></ShopShell>;
}
