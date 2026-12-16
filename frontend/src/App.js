import "@/App.css";
import { useEffect } from "react";
import { captureSellerRef } from "@/lib/sellerRef";
import { BrowserRouter, Routes, Route, Navigate, useLocation } from "react-router-dom";
import { Toaster } from "sonner";
import { I18nProvider } from "@/context/I18nContext";
import { AuthProvider } from "@/context/AuthContext";
import { CartProvider } from "@/context/CartContext";
import { ThemeProvider, useTheme } from "@/context/ThemeContext";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import MemberOnly from "@/components/MemberOnly";
import Addresses from "@/pages/Addresses";
import Wishlist from "@/pages/Wishlist";
import { AppLayout } from "@/components/AppLayout";
import { AdminLayout } from "@/components/AdminLayout";
import { VendorLayout, useVendor } from "@/components/VendorLayout";

import Landing from "@/pages/Landing";
import Login from "@/pages/Login";
import AuthCallback from "@/pages/AuthCallback";
import AdminSecureLogin from "@/pages/AdminSecureLogin";
import Register from "@/pages/Register";
import { LoginOtp, ForgotPassword } from "@/pages/AuthExtras";
import Dashboard from "@/pages/Dashboard";
import Products from "@/pages/Products";
import Shop, { ShopProduct } from "@/pages/Shop";
import ProductDetail from "@/pages/ProductDetail";
import Cart from "@/pages/Cart";
import Checkout from "@/pages/Checkout";
import PaymentSuccess from "@/pages/PaymentSuccess";
import PaymentCancel from "@/pages/PaymentCancel";
import Orders from "@/pages/Orders";
import OrderDetail from "@/pages/OrderDetail";
import Wallet from "@/pages/Wallet";
import Studio from "@/pages/Studio";
import Learn from "@/pages/Learn";
import ShareLanding from "@/pages/ShareLanding";
import AdminMarketing from "@/pages/admin/AdminMarketing";
import AdminRewards from "@/pages/admin/AdminRewards";
import AdminHomeGenie from "@/pages/admin/AdminHomeGenie";
import AdminVendorPromotions from "@/pages/admin/AdminVendorPromotions";
import VendorPromotions from "@/pages/vendor/VendorPromotions";
import Notifications from "@/pages/Notifications";
import Profile from "@/pages/Profile";
import Rewards from "@/pages/Rewards";

import AdminDashboard from "@/pages/admin/AdminDashboard";
import AdminUsers from "@/pages/admin/AdminUsers";
import AdminProducts from "@/pages/admin/AdminProducts";
import AdminCatalogue, { AdminCatalogueStudio } from "@/pages/admin/AdminCatalogue";
import AdminOrderOps, { AdminOrderDetail, AdminPaymentEvents } from "@/pages/admin/AdminOrderOps";
import AdminMerchandising from "@/pages/admin/AdminMerchandising";
import VendorProductStudio from "@/pages/vendor/VendorProductStudio";
import AdminOrders from "@/pages/admin/AdminOrders";
import AdminActivations from "@/pages/admin/AdminActivations";
import AdminReports from "@/pages/admin/AdminReports";
import AdminSettings from "@/pages/admin/AdminSettings";
import AdminAuditLogs from "@/pages/admin/AdminAuditLogs";
import AdminTeam from "@/pages/admin/AdminTeam";
import AdminReconciliation from "@/pages/admin/AdminReconciliation";
import AdminFinanceDashboard from "@/pages/admin/AdminFinanceDashboard";
import Legal from "@/pages/Legal";
import Withdrawals from "@/pages/Withdrawals";
import Kyc from "@/pages/Kyc";
import AdminKyc from "@/pages/admin/AdminKyc";
import AdminOperations from "@/pages/admin/AdminOperations";
import AdminWithdrawals from "@/pages/admin/AdminWithdrawals";
import AdminVendors from "@/pages/admin/AdminVendors";
import AdminVendorCreate from "@/pages/admin/AdminVendorCreate";
import AdminAgreements from "@/pages/admin/AdminAgreements";
import AdminBenefits from "@/pages/admin/AdminBenefits";
import { RoleGate } from "@/components/RoleGate";      // Programme 02 / W7: no request a role would be refused
import VendorTerms from "@/pages/vendor/VendorTerms";
import VendorOwnerInvite from "@/pages/vendor/VendorOwnerInvite";
import VendorDashboard from "@/pages/vendor/VendorDashboard";
import VendorProducts from "@/pages/vendor/VendorProducts";
import VendorOrders from "@/pages/vendor/VendorOrders";
import VendorProfile from "@/pages/vendor/VendorProfile";
import VendorInventory from "@/pages/vendor/VendorInventory";
import VendorDispatch from "@/pages/vendor/VendorDispatch";
import VendorReturns from "@/pages/vendor/VendorReturns";
import VendorAnalytics from "@/pages/vendor/VendorAnalytics";
import VendorReports from "@/pages/vendor/VendorReports";
import VendorEarnings from "@/pages/vendor/VendorEarnings";
import VendorShipping from "@/pages/vendor/VendorShipping";
import VendorStaff from "@/pages/vendor/VendorStaff";
import VendorStaffInvite from "@/pages/vendor/VendorStaffInvite";
import { PendingApproval } from "@/components/vendor/PendingApproval";
import VendorAdvancement from "@/pages/vendor/VendorAdvancement";
import VendorFinance from "@/pages/vendor/VendorFinance";
import VendorCod from "@/pages/vendor/VendorCod";
import VendorNotifications from "@/pages/vendor/VendorNotifications";
import VendorSupport from "@/pages/vendor/VendorSupport";
import VendorSecurity from "@/pages/vendor/VendorSecurity";
import { VendorRegister, VendorLogin } from "@/pages/vendor/VendorAuth";
import VendorApply from "@/pages/vendor/VendorApply";
import AdminVendorApplications from "@/pages/admin/AdminVendorApplications";
import AdminVendorOnboarding from "@/pages/admin/AdminVendorOnboarding";

function App() {
  return (
    <I18nProvider>
      <ThemeProvider>
        <AuthProvider>
          <CartProvider>
            <ThemedToaster />
            <BrowserRouter>
              <SellerRefCapture />
              <AppRoutes />
            </BrowserRouter>
          </CartProvider>
        </AuthProvider>
      </ThemeProvider>
    </I18nProvider>
  );
}

// Toasts follow the light/dark theme and use the glass styling.
// Vendor data pages need an approved vendor account. Until then the page explains what is pending, inside the portal.
function VendorGate({ children, obligations = false }) {
  const { vendor } = useVendor();
  if (vendor === null) return null;
  // Batch 9: a suspended vendor still sees the orders and returns it owes customers (the server allows exactly these).
  const ok = vendor && (["approved", "active"].includes(vendor.status) || (obligations && vendor.status === "suspended"));
  return ok ? children : <PendingApproval vendor={vendor} />;
}
function VendorHome() {
  return <VendorGate><VendorDashboard /></VendorGate>;
}

function ThemedToaster() {
  const { theme } = useTheme();
  return (
    <Toaster position="top-center" richColors theme={theme} closeButton
      toastOptions={{ className: "!rounded-2xl !border !border-white/15 !backdrop-blur-xl !shadow-2xl" }} />
  );
}

// Synchronously intercept the Google OAuth return (session_id in the URL fragment) BEFORE
// ProtectedRoute runs, otherwise the user gets bounced to /login before the session exchange.
function AppRoutes() {
  const location = useLocation();
  if (location.hash?.includes("session_id=")) return <AuthCallback />;
  return (
              <Routes>
                <Route path="/" element={<Landing />} />
                <Route path="/login" element={<Login />} />
                <Route path="/admin-secure-login" element={<AdminSecureLogin />} />
                <Route path="/register" element={<Register />} />
                <Route path="/login-otp" element={<LoginOtp />} />
                <Route path="/forgot" element={<ForgotPassword />} />
                <Route path="/legal/:slug" element={<Legal />} />
                <Route path="/s/:code" element={<ShareLanding />} />
                <Route path="/shop" element={<Shop />} />
                <Route path="/shop/:id" element={<ShopProduct />} />
                <Route path="/payment/success" element={<ProtectedRoute><PaymentSuccess /></ProtectedRoute>} />
                <Route path="/payment/cancel" element={<ProtectedRoute><PaymentCancel /></ProtectedRoute>} />

                <Route path="/app" element={<ProtectedRoute><AppLayout /></ProtectedRoute>}>
                  <Route index element={<Navigate to="/app/dashboard" replace />} />
                  <Route path="dashboard" element={<Dashboard />} />
                  <Route path="products" element={<Products />} />
                  <Route path="products/:id" element={<ProductDetail />} />
                  <Route path="cart" element={<Cart />} />
                  <Route path="checkout" element={<Checkout />} />
                  <Route path="orders" element={<Orders />} />
                  <Route path="orders/:id" element={<OrderDetail />} />
                  <Route path="rewards" element={<MemberOnly><Rewards /></MemberOnly>} />
                  <Route path="wallet" element={<MemberOnly><Wallet /></MemberOnly>} />
                  <Route path="withdrawals" element={<MemberOnly><Withdrawals /></MemberOnly>} />
                  <Route path="kyc" element={<MemberOnly><Kyc /></MemberOnly>} />
                  {/* Work order 2026-12-11: the invitation page is retired with the inviter / team model; sharing lives in Share & Sell */}
                  <Route path="referral" element={<Navigate to="/app/studio" replace />} />
                  <Route path="studio" element={<MemberOnly><Studio /></MemberOnly>} />
                  <Route path="wishlist" element={<Wishlist />} />
                  <Route path="addresses" element={<Addresses />} />
                  <Route path="notifications" element={<Notifications />} />
                  <Route path="profile" element={<Profile />} />
                  <Route path="learn" element={<Learn />} />
                </Route>

                <Route path="/admin" element={<ProtectedRoute admin><AdminLayout /></ProtectedRoute>}>
                  <Route index element={<AdminDashboard />} />
                  <Route path="users" element={<AdminUsers />} />
                  <Route path="products" element={<AdminProducts />} />
                  <Route path="catalogue" element={<AdminCatalogue />} />
                  <Route path="order-ops" element={<Navigate to="/admin/orders" replace />} />
                  <Route path="merchandising" element={<AdminMerchandising />} />
                  <Route path="marketing" element={<AdminMarketing />} />
                  <Route path="rewards" element={<AdminRewards />} />
                  <Route path="homegenie" element={<RoleGate set="hgEarnings" what="HomeGenie earnings"><AdminHomeGenie /></RoleGate>} />
                  <Route path="vendor-promotions" element={<AdminVendorPromotions />} />
                  <Route path="orders/:id" element={<AdminOrderDetail />} />
                  <Route path="catalogue/studio/:draftId" element={<AdminCatalogueStudio />} />
                  <Route path="orders" element={<AdminOrderOps />} />
                  <Route path="orders/exceptions" element={<AdminOrders />} />
                  <Route path="orders/events" element={<RoleGate set="finance" what="Payment events"><AdminPaymentEvents /></RoleGate>} />
                  <Route path="activations" element={<RoleGate set="activationApprover" what="HomeGenie activation"><AdminActivations /></RoleGate>} />
                  <Route path="withdrawals" element={<AdminWithdrawals />} />
                  <Route path="kyc" element={<AdminKyc />} />
                  <Route path="operations" element={<AdminOperations />} />
                  <Route path="vendors" element={<AdminVendors />} />
                  <Route path="vendors/new" element={<AdminVendorCreate />} />
                  <Route path="vendor-applications" element={<RoleGate set="vendorApplications" what="Vendor applications"><AdminVendorApplications /></RoleGate>} />
                  <Route path="vendors/:id/onboarding" element={<AdminVendorOnboarding />} />
                  <Route path="agreements" element={<AdminAgreements />} />
                  <Route path="benefits" element={<RoleGate set="finance" what="Advancement benefits"><AdminBenefits /></RoleGate>} />
                  <Route path="reports" element={<AdminReports />} />
                  <Route path="settings" element={<AdminSettings />} />
                  <Route path="audit" element={<AdminAuditLogs />} />
                  <Route path="team" element={<RoleGate set="superAdmin" what="The admin team"><AdminTeam /></RoleGate>} />
                  <Route path="finance/dashboard" element={<AdminFinanceDashboard />} />   {/* Phase 5: finance only (page + server) */}
                  <Route path="finance/reconciliation" element={<AdminReconciliation />} />   {/* the page gates itself to the finance roles */}
                </Route>

                <Route path="/vendor/login" element={<VendorLogin />} />
                <Route path="/vendor/register" element={<VendorRegister />} />
                <Route path="/vendor/apply" element={<VendorApply />} />
                <Route path="/vendor/invite" element={<VendorStaffInvite />} />
                <Route path="/vendor/owner-invite" element={<VendorOwnerInvite />} />
                <Route path="/vendor" element={<ProtectedRoute vendor><VendorLayout /></ProtectedRoute>}>
                  <Route index element={<Navigate to="dashboard" replace />} />
                  <Route path="dashboard" element={<VendorHome />} />
                  <Route path="orders" element={<VendorGate obligations><VendorOrders /></VendorGate>} />
                  <Route path="products" element={<VendorGate><VendorProducts /></VendorGate>} />
                  <Route path="products/new" element={<VendorGate><VendorProductStudio /></VendorGate>} />
                  <Route path="products/:productId/edit" element={<VendorGate><VendorProductStudio /></VendorGate>} />
                  <Route path="products/studio/:draftId" element={<VendorGate><VendorProductStudio /></VendorGate>} />
                  <Route path="inventory" element={<VendorGate><VendorInventory /></VendorGate>} />
                  <Route path="dispatch" element={<VendorGate obligations><VendorDispatch /></VendorGate>} />
                  <Route path="returns" element={<VendorGate obligations><VendorReturns /></VendorGate>} />
                  <Route path="analytics" element={<VendorGate><VendorAnalytics /></VendorGate>} />
                  <Route path="reports" element={<VendorGate><VendorReports /></VendorGate>} />
                  <Route path="advancement" element={<VendorGate><VendorAdvancement /></VendorGate>} />
                  <Route path="promotions" element={<VendorGate><VendorPromotions /></VendorGate>} />
                  <Route path="finance" element={<VendorGate><VendorFinance /></VendorGate>} />
                  <Route path="earnings" element={<VendorGate><VendorEarnings /></VendorGate>} />
                  <Route path="terms" element={<VendorGate><VendorTerms /></VendorGate>} />
                  <Route path="shipping" element={<VendorGate obligations><VendorShipping /></VendorGate>} />
                  <Route path="cod" element={<VendorGate><VendorCod /></VendorGate>} />
                  <Route path="notifications" element={<VendorGate><VendorNotifications /></VendorGate>} />
                  <Route path="support" element={<VendorGate><VendorSupport /></VendorGate>} />
                  <Route path="staff" element={<VendorStaff />} />
                  <Route path="security" element={<VendorSecurity />} />
                  <Route path="profile" element={<VendorProfile />} />
                </Route>

                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
  );
}

export default App;


/** HG-01: remember a HomeGenie share code from any page the visitor lands on (see lib/sellerRef.js for the rules). */
function SellerRefCapture() {
  const loc = useLocation();
  useEffect(() => { captureSellerRef(loc.search, loc.pathname); }, [loc.search, loc.pathname]);
  return null;
}
