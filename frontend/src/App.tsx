/**
 * The signed-in app's entry: providers (React Query, auth, shared lab data,
 * toasts) and every route. Sign-in, sign-up and the dashboard ship in the
 * first download so people never wait on a chunk to start; every other page
 * loads on demand and is preloaded in the background after sign-in.
 */
import { BrowserRouter, Routes, Route, Navigate, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { SharedDataProvider } from "./context/SharedDataContext";
import { ToastProvider } from "./context/ToastContext";
import Layout from "./components/Layout";
import { Suspense, type ReactNode } from "react";
import { lazyPreloaded } from "./utils/preload";
import ErrorBoundary from "./components/ErrorBoundary";
import "./App.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,     // 60s default — pages show cached data instantly
      gcTime: 5 * 60_000,    // 5min — keep unused data in memory
      refetchOnWindowFocus: true,
      retry: 1,
    },
  },
});

export { queryClient };

// Eagerly-loaded pages (entry points users hit first — no loading flash)
import LoginPage from "./pages/LoginPage";
import SignupPage from "./pages/SignupPage";
import SetupPage from "./pages/SetupPage";

// Eagerly-loaded: primary landing page after login — no chunk-load flash
import DashboardPage from "./pages/DashboardPage";

// Lazy-loaded pages — each becomes a separate chunk, fetched in the background after sign-in
const LabSetupWizardPage = lazyPreloaded(() => import("./pages/LabSetupWizardPage"));
const ChangePasswordPage = lazyPreloaded(() => import("./pages/ChangePasswordPage"));
const ForgotPasswordPage = lazyPreloaded(() => import("./pages/ForgotPasswordPage"));
const SetPasswordPage = lazyPreloaded(() => import("./pages/SetPasswordPage"));
const InventoryPage = lazyPreloaded(() => import("./pages/InventoryPage"));
const StockCountPage = lazyPreloaded(() => import("./pages/StockCountPage"));
const ScanSearchPage = lazyPreloaded(() => import("./pages/ScanSearchPage"));
const StoragePage = lazyPreloaded(() => import("./pages/StoragePage"));
const AuditPage = lazyPreloaded(() => import("./pages/AuditPage"));
const UsersPage = lazyPreloaded(() => import("./pages/UsersPage"));
const LabsPage = lazyPreloaded(() => import("./pages/LabsPage"));
const OrganizationPage = lazyPreloaded(() => import("./pages/OrganizationPage"));
const FluorochromesPage = lazyPreloaded(() => import("./pages/FluorochromesPage"));
const TicketsPage = lazyPreloaded(() => import("./pages/TicketsPage"));
const SuperAdminsPage = lazyPreloaded(() => import("./pages/SuperAdminsPage"));
const SettingsPage = lazyPreloaded(() => import("./pages/SettingsPage"));
const BillingPage = lazyPreloaded(() => import("./pages/BillingPage"));
const GlobalSearchPage = lazyPreloaded(() => import("./pages/GlobalSearchPage"));
const ReportsPage = lazyPreloaded(() => import("./pages/ReportsPage"));
const CocktailsPage = lazyPreloaded(() => import("./pages/CocktailsPage"));
const OrdersPage = lazyPreloaded(() => import("./pages/OrdersPage"));
const SuppliesPage = lazyPreloaded(() => import("./pages/SuppliesPage"));
const SupplyCountPage = lazyPreloaded(() => import("./pages/SupplyCountPage"));
const TermsPage = lazyPreloaded(() => import("./pages/TermsPage"));
const PrivacyPage = lazyPreloaded(() => import("./pages/PrivacyPage"));
const DemoPage = lazyPreloaded(() => import("./pages/DemoPage"));
const AnalyticsPage = lazyPreloaded(() => import("./pages/AnalyticsPage"));
const SSOCallbackPage = lazyPreloaded(() => import("./pages/SSOCallbackPage"));
const ConfirmDeletionPage = lazyPreloaded(() => import("./pages/ConfirmDeletionPage"));
const NotFoundPage = lazyPreloaded(() => import("./pages/NotFoundPage"));

/**
 * Let only signed-in users through, and first send them where they must go: to change a
 * temporary password, then (for a new lab's admin) to the lab setup wizard.
 */
function ProtectedRoute({ children }: { children: ReactNode }) {
  const { user, loading, labSettings } = useAuth();
  const location = useLocation();
  if (loading) return null;
  if (!user) return <Navigate to="/login" replace />;
  if (user.must_change_password && location.pathname !== "/change-password" && labSettings.password_enabled !== false) {
    return <Navigate to="/change-password" />;
  }
  // Lab admin first-login wizard (only after password change is done)
  if (
    user.role === "lab_admin" &&
    !user.must_change_password &&
    labSettings.setup_complete !== true &&
    location.pathname !== "/lab-setup"
  ) {
    return <Navigate to="/lab-setup" />;
  }
  return <>{children}</>;
}
/**
 * Every address in the app. Public pages come first; everything else is wrapped in
 * ProtectedRoute and the signed-in Layout.
 */
function AppRoutes() {
  return (
    <Suspense fallback={<div className="page-shell" />}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/signup" element={<SignupPage />} />
        <Route path="/setup" element={<SetupPage />} />
        <Route path="/set-password" element={<SetPasswordPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/terms" element={<TermsPage />} />
        <Route path="/privacy" element={<PrivacyPage />} />
        <Route path="/auth/callback" element={<SSOCallbackPage />} />
        <Route
          path="/change-password"
          element={
            <ProtectedRoute>
              <ChangePasswordPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/lab-setup"
          element={
            <ProtectedRoute>
              <LabSetupWizardPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/confirm-deletion"
          element={
            <ProtectedRoute>
              <ConfirmDeletionPage />
            </ProtectedRoute>
          }
        />
        <Route
          element={
            <ProtectedRoute>
              <Layout />
            </ProtectedRoute>
          }
        >
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/inventory/count" element={<StockCountPage />} />
          <Route path="/receive" element={<Navigate to="/scan-search" replace />} />
          <Route path="/scan" element={<Navigate to="/scan-search" replace />} />
          <Route path="/search" element={<Navigate to="/scan-search" replace />} />
          <Route path="/scan-search" element={<ScanSearchPage />} />
          <Route path="/storage" element={<StoragePage />} />
          <Route path="/cocktails" element={<CocktailsPage />} />
          <Route path="/orders" element={<OrdersPage />} />
          <Route path="/supplies" element={<SuppliesPage />} />
          <Route path="/supplies/count" element={<SupplyCountPage />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route path="/users" element={<UsersPage />} />
          <Route path="/labs" element={<LabsPage />} />
          <Route path="/all-labs" element={<OrganizationPage />} />
          <Route path="/demos" element={<DemoPage />} />
          <Route path="/fluorochromes" element={<FluorochromesPage />} />
          <Route path="/tickets" element={<TicketsPage />} />
          <Route path="/billing" element={<BillingPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/global-search" element={<GlobalSearchPage />} />
          <Route path="/analytics" element={<AnalyticsPage />} />
          <Route path="/super-admins" element={<SuperAdminsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Suspense>
  );
}

/** The app root: crash catch, data cache, sign-in state, shared lab data and toasts around the routes. */
export default function App() {
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        {/* Apply each navigation at once instead of in a React transition. In a
            transition, the old page and sidebar highlight stay on screen until
            the new page's chunk loads, so a slow download made clicks look ignored. */}
        <BrowserRouter useTransitions={false}>
          <AuthProvider>
            <SharedDataProvider>
              <ToastProvider>
                <AppRoutes />
              </ToastProvider>
            </SharedDataProvider>
          </AuthProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}
