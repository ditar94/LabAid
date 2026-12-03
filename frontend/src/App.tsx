import { BrowserRouter, Routes, Route, Navigate, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { SharedDataProvider } from "./context/SharedDataContext";
import { ToastProvider } from "./context/ToastContext";
import Layout from "./components/Layout";
import { lazy, Suspense, type ComponentType, type ReactNode } from "react";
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

// Lazy-loaded pages — each becomes a separate chunk
const pageImporters: Array<() => Promise<unknown>> = [];

/** `lazy()` that also remembers the importer so `preloadAppChunks` can fetch it early. */
function lazyPage<T extends ComponentType>(importer: () => Promise<{ default: T }>) {
  pageImporters.push(importer);
  return lazy(importer);
}

/**
 * Download every page chunk in the background once someone is signed in.
 *
 * Without this, the first click on a page waits for its chunk, and a slow
 * response from the host (we have seen 20 s stalls) made sidebar links look
 * dead. Repeat calls are cheap: the browser caches each module import.
 */
export function preloadAppChunks() {
  for (const importer of pageImporters) importer().catch(() => {});
}

const LabSetupWizardPage = lazyPage(() => import("./pages/LabSetupWizardPage"));
const ChangePasswordPage = lazyPage(() => import("./pages/ChangePasswordPage"));
const ForgotPasswordPage = lazyPage(() => import("./pages/ForgotPasswordPage"));
const SetPasswordPage = lazyPage(() => import("./pages/SetPasswordPage"));
const InventoryPage = lazyPage(() => import("./pages/InventoryPage"));
const StockCountPage = lazyPage(() => import("./pages/StockCountPage"));
const ScanSearchPage = lazyPage(() => import("./pages/ScanSearchPage"));
const StoragePage = lazyPage(() => import("./pages/StoragePage"));
const AuditPage = lazyPage(() => import("./pages/AuditPage"));
const UsersPage = lazyPage(() => import("./pages/UsersPage"));
const LabsPage = lazyPage(() => import("./pages/LabsPage"));
const OrganizationPage = lazyPage(() => import("./pages/OrganizationPage"));
const FluorochromesPage = lazyPage(() => import("./pages/FluorochromesPage"));
const TicketsPage = lazyPage(() => import("./pages/TicketsPage"));
const SettingsPage = lazyPage(() => import("./pages/SettingsPage"));
const BillingPage = lazyPage(() => import("./pages/BillingPage"));
const GlobalSearchPage = lazyPage(() => import("./pages/GlobalSearchPage"));
const ReportsPage = lazyPage(() => import("./pages/ReportsPage"));
const CocktailsPage = lazyPage(() => import("./pages/CocktailsPage"));
const OrdersPage = lazyPage(() => import("./pages/OrdersPage"));
const SuppliesPage = lazyPage(() => import("./pages/SuppliesPage"));
const SupplyCountPage = lazyPage(() => import("./pages/SupplyCountPage"));
const TermsPage = lazyPage(() => import("./pages/TermsPage"));
const PrivacyPage = lazyPage(() => import("./pages/PrivacyPage"));
const DemoPage = lazyPage(() => import("./pages/DemoPage"));
const AnalyticsPage = lazyPage(() => import("./pages/AnalyticsPage"));
const SSOCallbackPage = lazyPage(() => import("./pages/SSOCallbackPage"));
const ConfirmDeletionPage = lazyPage(() => import("./pages/ConfirmDeletionPage"));
const NotFoundPage = lazyPage(() => import("./pages/NotFoundPage"));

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
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Suspense>
  );
}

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
