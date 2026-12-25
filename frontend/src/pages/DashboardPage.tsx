/**
 * The screen everyone lands on after signing in. For a lab it shows the
 * cards that need someone today (lot requests, lots waiting on QC, low
 * stock, incoming orders, expiring lots, vials in temporary storage) and
 * opens each card's list in place so it can be acted on without leaving.
 * Super admins get a separate view of trials, renewals and revenue.
 */
import { Suspense, useEffect, useMemo, useState, useCallback, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type {
  Antibody, Lot, TempStorageSummary, TempStorageSummaryItem,
  StorageGrid as StorageGridData,
  LotRequest,
  CocktailLot,
  AdminDashboardStats,
  ReagentOrder,
  Supply,
} from "../api/types";
import { StorageView } from "../components/storage";
import type { StorageViewHandle } from "../components/storage";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useMediaQuery } from "../hooks/useMediaQuery";
import {
  Clock,
  Thermometer,
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  CreditCard,
  PackagePlus,
  Users,
  FlaskConical,
  ArrowRight,
  Truck,
} from "lucide-react";
import { useToast } from "../context/ToastContext";
import { usePullToRefresh } from "../hooks/usePullToRefresh";
import PullToRefresh from "../components/PullToRefresh";
import IncomingOrders from "../components/IncomingOrders";
import CopyButton from "../components/CopyButton";
import LotTable from "../components/LotTable";
import LotCardList from "../components/LotCardList";
import { formatDate, todayISO } from "../utils/format";
import { isUsableStockLot } from "../utils/lotActions";
import LowStockSupplies from "../components/LowStockSupplies";
import { lowSupplies } from "../utils/supplies";
import { ORDER_STATUS_BADGE, formatDay, incomingOrders, isReceivableOrder, orderStatusHint, orderStatusLabel, suggestedOrderQuantity } from "../utils/orders";
import { useFluoroMap } from "../hooks/useFluoroMap";
import { lazyPreloaded } from "../utils/preload";

/*
 * The dashboard ships in the first download because it is the screen people
 * land on after signing in. These pieces only appear after a click (the order
 * and lot popups, with the date picker and barcode scanner they pull in) or
 * for super admins (revenue), so they load on demand and keep that first
 * download small. They are registered with preloadAppChunks, which fetches
 * them in the background after sign-in, so the first click doesn't wait.
 */
const LotRequestReviewModal = lazyPreloaded(() => import("../components/LotRequestReviewModal"));
const OrderActionModal = lazyPreloaded(() => import("../components/OrderActionModal"));
const OrderFormModal = lazyPreloaded(() => import("../components/OrderFormModal"));
const ReceiveOrderModal = lazyPreloaded(() => import("../components/ReceiveOrderModal"));
const RevenueHeadline = lazyPreloaded<object>(() =>
  import("../components/RevenueOverview").then((m) => ({ default: m.RevenueHeadline })),
);

const DEFAULT_EXPIRY_WARN_DAYS = 30;
const CURRENT_LOT_EXPIRY_WARN_DAYS = 7;
const EMPTY_LOT_AGE_MAP = new Map<string, "current" | "new">();

const DASHBOARD_CARDS = ["requests", "pending", "low", "incoming", "expiring", "temp"] as const;
type DashboardCard = (typeof DASHBOARD_CARDS)[number];

/** Lab dashboard, or the super admin overview when no lab is being viewed. */
export default function DashboardPage() {
  const { user, labSettings } = useAuth();
  const { labs, fluorochromes, selectedLab, setSelectedLab } = useSharedData();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  // Other pages (the All labs overview) link straight to one card's list with ?open=<card>.
  const [selectedCard, setSelectedCard] = useState<DashboardCard | null>(() => {
    const requested = searchParams.get("open");
    return DASHBOARD_CARDS.find((card) => card === requested) ?? null;
  });
  const [adminCard, setAdminCard] = useState<"rerequested" | "trials" | "expiring" | "unconverted" | "subscribers" | "renewals" | null>(null);
  const [reviewingRequest, setReviewingRequest] = useState<LotRequest | null>(null);
  const [reorderAntibody, setReorderAntibody] = useState<Antibody | null>(null);
  const [placingOrder, setPlacingOrder] = useState<ReagentOrder | null>(null);
  const [receivingOrder, setReceivingOrder] = useState<ReagentOrder | null>(null);

  // Temp storage drill-down + move (local UI state only)
  const [tempSelectedItem, setTempSelectedItem] = useState<TempStorageSummaryItem | null>(null);
  const [tempGrid, setTempGrid] = useState<StorageGridData | null>(null);
  const [tempGridLoading, setTempGridLoading] = useState(false);
  const [tempMessage, setTempMessage] = useState<string | null>(null);
  const [tempError, setTempError] = useState<string | null>(null);
  const tempViewRef = useRef<StorageViewHandle>(null);
  const tempHighlightVialIds = useMemo(
    () => tempSelectedItem ? new Set(tempSelectedItem.vial_ids) : new Set<string>(),
    [tempSelectedItem],
  );

  const isMobile = useMediaQuery("(max-width: 768px)");
  const LotList = isMobile ? LotCardList : LotTable;
  // The low-stock tables have six columns, so beside the sidebar on an iPad
  // (810 px portrait, 1080 px landscape) Catalog ran off the right edge. They
  // switch to cards at a wider breakpoint than the rest of the dashboard.
  const compactLowStock = useMediaQuery("(max-width: 1100px)");
  const { addToast } = useToast();

  const isSupervisorPlus = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const labParams = selectedLab ? { lab_id: selectedLab } : undefined;

  // ── Data queries (cached, stale-while-revalidate) ──

  const { data: antibodies = [], isSuccess: abLoaded } = useQuery({
    queryKey: ["antibodies", selectedLab],
    queryFn: () => api.get<Antibody[]>("/antibodies/", { params: labParams }).then(r => r.data),
    enabled: !!selectedLab,
  });

  const { data: allLots = [], isSuccess: lotsLoaded } = useQuery({
    queryKey: ["lots", selectedLab],
    queryFn: () => api.get<Lot[]>("/lots/", { params: labParams }).then(r => r.data),
    enabled: !!selectedLab,
  });

  const { data: lowStock = [], isSuccess: lowStockLoaded } = useQuery({
    queryKey: ["antibodies", "low-stock", selectedLab],
    queryFn: () => api.get<Antibody[]>("/antibodies/low-stock", { params: labParams }).then(r => r.data),
    enabled: !!selectedLab,
  });

  // Supplies only exist inside a lab, so a super admin sees them only while impersonating.
  const suppliesEnabled = labSettings.supplies_enabled !== false && !!user?.lab_id;
  const { data: supplies = [], isSuccess: suppliesLoaded } = useQuery({
    queryKey: ["supplies", selectedLab, false],
    queryFn: () => api.get<Supply[]>("/supplies/", { params: { include_inactive: false } }).then(r => r.data),
    enabled: !!selectedLab && suppliesEnabled,
  });
  const lowSupplyList = useMemo(() => lowSupplies(supplies), [supplies]);

  const { data: openOrders = [] } = useQuery({
    queryKey: ["orders", selectedLab, "open"],
    queryFn: () => api.get<ReagentOrder[]>("/orders/", { params: { open_only: true } }).then(r => r.data),
    enabled: !!selectedLab,
  });

  const { data: tempSummary, isSuccess: tempLoaded } = useQuery({
    queryKey: ["temp-storage", "summary", selectedLab],
    queryFn: () => api.get<TempStorageSummary>("/storage/temp-storage/summary", { params: labParams }).then(r => r.data),
    enabled: !!selectedLab,
  });

  const { data: allRequests = [], isSuccess: requestsLoaded } = useQuery({
    queryKey: ["lot-requests", selectedLab],
    queryFn: () => api.get<LotRequest[]>("/lot-requests/").then(r => r.data),
    enabled: !!selectedLab && !!isSupervisorPlus,
  });

  // ── Admin dashboard (super admin, no lab impersonated) ──

  const isAdminDashboard = user?.role === "super_admin" && !selectedLab;

  const { data: adminStats, isLoading: adminLoading } = useQuery({
    queryKey: ["admin-dashboard"],
    queryFn: () => api.get<AdminDashboardStats>("/admin/dashboard").then(r => r.data),
    enabled: isAdminDashboard,
  });

  const { data: funnel } = useQuery<{ total_demos: number; converted_to_trial: number; converted_to_paid: number; demo_to_trial_rate: number }>({
    queryKey: ["conversion-funnel"],
    queryFn: () => api.get("/admin/conversion-funnel").then(r => r.data),
    enabled: isAdminDashboard,
  });

  const cocktailsEnabled = labSettings.cocktails_enabled === true;

  const { data: allCocktailLots = [], isSuccess: cocktailLotsLoaded } = useQuery({
    queryKey: ["cocktail-lots", selectedLab],
    queryFn: () => api.get<CocktailLot[]>("/cocktails/lots", { params: labParams }).then(r => r.data),
    enabled: !!selectedLab && cocktailsEnabled,
  });

  // ── Derived state (computed from query data) ──

  const dataLoaded = abLoaded || lotsLoaded;
  const pendingLots = useMemo(() => allLots.filter(l => l.qc_status === "pending"), [allLots]);
  const pendingRequests = useMemo(() => allRequests.filter(r => r.status === "pending"), [allRequests]);

  const pendingCocktailLots = useMemo(
    () => allCocktailLots.filter(cl => cl.qc_status === "pending" && cl.status === "active" && !cl.is_archived),
    [allCocktailLots],
  );

  const expiredCocktailLots = useMemo(() => {
    const now = new Date();
    return allCocktailLots.filter(cl =>
      cl.status === "active" &&
      !cl.is_archived &&
      cl.qc_status !== "pending" &&
      new Date(cl.expiration_date) < now
    );
  }, [allCocktailLots]);

  const expiringLots = useMemo(() => {
    const expiryWarnDays = labSettings.expiry_warn_days ?? DEFAULT_EXPIRY_WARN_DAYS;
    const now = new Date();
    const cutoff = new Date();
    cutoff.setDate(cutoff.getDate() + expiryWarnDays);
    // Only consider lots that still have usable vials (sealed or opened)
    const hasUsableVials = (l: Lot) =>
      (l.vial_counts?.sealed ?? 0) + (l.vial_counts?.opened ?? 0) > 0;
    const expiring = allLots
      .filter(l => {
        if (!l.expiration_date || !hasUsableVials(l)) return false;
        const exp = new Date(l.expiration_date);
        return exp <= cutoff && exp >= now;
      })
      .sort((a, b) => new Date(a.expiration_date!).getTime() - new Date(b.expiration_date!).getTime());
    const expired = allLots
      .filter(l => {
        if (!l.expiration_date || !hasUsableVials(l)) return false;
        return new Date(l.expiration_date) < now;
      })
      .sort((a, b) => new Date(a.expiration_date!).getTime() - new Date(b.expiration_date!).getTime());
    return [...expired, ...expiring];
  }, [allLots, labSettings.expiry_warn_days]);

  // Invalidate all dashboard queries (used by pull-to-refresh + mutation callbacks)
  const invalidateDashboard = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ["antibodies"] });
    queryClient.invalidateQueries({ queryKey: ["lots"] });
    queryClient.invalidateQueries({ queryKey: ["temp-storage"] });
    queryClient.invalidateQueries({ queryKey: ["lot-requests"] });
    queryClient.invalidateQueries({ queryKey: ["cocktail-lots"] });
    queryClient.invalidateQueries({ queryKey: ["orders"] });
  }, [queryClient]);

  const ptr = usePullToRefresh({
    onRefresh: async () => { invalidateDashboard(); },
    disabled: !isMobile,
  });

  const daysUntil = (dateStr: string) => {
    const diff = Math.ceil(
      (new Date(dateStr).getTime() - new Date().getTime()) /
        (1000 * 60 * 60 * 24)
    );
    if (diff < 0) return `${Math.abs(diff)}d overdue`;
    if (diff === 0) return "today";
    return `${diff}d`;
  };

  const fluoroMap = useFluoroMap(fluorochromes);
  const antibodyMap = useMemo(() => new Map(antibodies.map((ab) => [ab.id, ab])), [antibodies]);
  const lotLabel = (lot: Lot) => {
    if (lot.antibody_target && lot.antibody_fluorochrome) {
      return `${lot.antibody_target}-${lot.antibody_fluorochrome}`;
    }
    const ab = antibodyMap.get(lot.antibody_id);
    if (!ab) return "—";
    return ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join("-") || "—";
  };
  const lotVendor = (lot: Lot) => antibodyMap.get(lot.antibody_id)?.vendor || "—";

  // ── Badge computations ──

  // Helper: compute sealed vial totals per antibody
  const abVialStats = useMemo(() => {
    const map = new Map<string, { total: number; approved: number; pending: number }>();
    const today = todayISO();
    for (const ab of antibodies) {
      const abLots = allLots.filter(
        (l) => l.antibody_id === ab.id && isUsableStockLot(l, today)
      );
      const total = abLots.reduce(
        (s, l) => s + (l.vial_counts?.sealed ?? 0), 0
      );
      const approved = abLots
        .filter((l) => l.qc_status === "approved")
        .reduce((s, l) => s + (l.vial_counts?.sealed ?? 0), 0);
      const pending = abLots
        .filter((l) => l.qc_status === "pending")
        .reduce((s, l) => s + (l.vial_counts?.sealed ?? 0), 0);
      map.set(ab.id, { total, approved, pending });
    }
    return map;
  }, [antibodies, allLots]);

  // Pending QC badges: contextual — "Low Approved Stock" means approving THIS lot is urgent
  const pendingQCBadges = useMemo(() => {
    const badges = new Map<string, string[]>();
    const now = new Date();
    const warnCutoff = new Date();
    warnCutoff.setDate(warnCutoff.getDate() + CURRENT_LOT_EXPIRY_WARN_DAYS);

    for (const lot of pendingLots) {
      const ab = antibodyMap.get(lot.antibody_id);
      if (!ab) continue;
      const lotBadges: string[] = [];
      const stats = abVialStats.get(ab.id);

      // Approved sealed vials below min ready stock — approving this lot is urgent
      if (ab.approved_low_threshold != null && stats && stats.approved < ab.approved_low_threshold) {
        lotBadges.push("Low Approved Stock");
      }

      // Current approved lot expiring within 7 days — this pending lot may be needed soon
      if (!lotBadges.length) {
        const approvedLots = allLots
          .filter(
            (l) =>
              l.antibody_id === ab.id &&
              l.qc_status === "approved" &&
              !l.is_archived &&
              ((l.vial_counts?.sealed ?? 0) + (l.vial_counts?.opened ?? 0)) > 0
          )
          .sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());

        const currentLot = approvedLots[0];
        if (currentLot?.expiration_date) {
          const exp = new Date(currentLot.expiration_date);
          if (exp <= warnCutoff && exp >= now) {
            lotBadges.push("Low Approved Stock");
          }
        }
      }

      if (lotBadges.length) {
        badges.set(lot.id, lotBadges);
      }
    }
    return badges;
  }, [pendingLots, allLots, antibodyMap, abVialStats]);

  // Expiring lots badges: contextual — what backup exists for this antibody?
  const expiringLotBadges = useMemo(() => {
    const badges = new Map<string, { label: string; color: string }[]>();
    for (const lot of expiringLots) {
      const lotBadges: { label: string; color: string }[] = [];
      const otherLots = allLots.filter(
        (l) =>
          l.antibody_id === lot.antibody_id &&
          l.id !== lot.id &&
          !l.is_archived &&
          (l.vial_counts?.sealed ?? 0) > 0
      );

      if (otherLots.length === 0) {
        lotBadges.push({ label: "No Other Lots", color: "badge-red" });
      } else {
        const hasApproved = otherLots.some((l) => l.qc_status === "approved");
        const hasPending = otherLots.some((l) => l.qc_status === "pending");
        if (hasApproved) {
          lotBadges.push({ label: "Backup Lot Available", color: "badge-green" });
        } else if (hasPending) {
          lotBadges.push({ label: "QC New Lot(s) to Replace", color: "badge-yellow" });
        }
      }

      if (lotBadges.length) {
        badges.set(lot.id, lotBadges);
      }
    }
    return badges;
  }, [expiringLots, allLots]);

  const openOrderByAntibody = useMemo(() => {
    const map = new Map<string, ReagentOrder>();
    for (const order of openOrders) {
      if (order.antibody_id && !map.has(order.antibody_id)) map.set(order.antibody_id, order);
    }
    return map;
  }, [openOrders]);

  const canOrder = user?.role !== "read_only";

  // An open order replaces the red "Reorder" badge, so the list doesn't ask for something already in hand.
  // Other badges (such as the QC prompt) still show.
  const stockBadgeFor = (ab: Antibody) => {
    const badge = lowStockBadges.get(ab.id);
    return badge?.color === "badge-red" && openOrderByAntibody.has(ab.id) ? undefined : badge;
  };

  const isApprover = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const canPlace = isApprover || (canOrder && labSettings.order_approval_required === false);

  // The next step on an open order, right where the low stock shows: place it, or receive it.
  const renderReorderAction = (ab: Antibody) => {
    const order = openOrderByAntibody.get(ab.id);
    if (order) {
      const next =
        (order.status === "requested" && isApprover) || (order.status === "approved" && canPlace)
          ? { label: "Mark ordered", onClick: () => setPlacingOrder(order) }
          : canOrder && isReceivableOrder(order) && order.status !== "approved"
            ? { label: "Receive", onClick: () => setReceivingOrder(order) }
            : null;
      return (
        <>
          <span
            className={`badge ${ORDER_STATUS_BADGE[order.status]}`}
            style={{ marginLeft: 6 }}
            title={orderStatusHint(order.status, labSettings.order_approval_required !== false)}
          >
            {orderStatusLabel(order.status, labSettings.order_approval_required !== false)}
            {order.expected_date && isReceivableOrder(order) && order.status !== "approved"
              ? `, arriving ${formatDay(order.expected_date)}`
              : ""}
          </span>
          {next && (
            <button
              className="btn-chip btn-chip-secondary"
              style={{ marginLeft: 6 }}
              onClick={(e) => { e.stopPropagation(); next.onClick(); }}
            >
              {next.label}
            </button>
          )}
        </>
      );
    }
    if (!canOrder || lowStockBadges.get(ab.id)?.color !== "badge-red") return null;
    return (
      <button
        className="btn-chip btn-chip-primary"
        style={{ marginLeft: 6 }}
        onClick={(e) => { e.stopPropagation(); setReorderAntibody(ab); }}
      >
        Reorder
      </button>
    );
  };

  // Low stock badges: contextual — reorder from vendor, or just approve pending lots?
  const lowStockBadges = useMemo(() => {
    const badges = new Map<string, { label: string; color: string }>();
    for (const ab of lowStock) {
      const stats = abVialStats.get(ab.id);
      if (!stats) continue;

      // If total sealed (including pending QC) below reorder point → must reorder
      if (ab.low_stock_threshold != null && stats.total < ab.low_stock_threshold) {
        const reorderLabel = stats.total === 0
          ? "No Stock \u2014 Reorder"
          : `Low Stock (${stats.total} vial${stats.total === 1 ? "" : "s"}) \u2014 Reorder`;
        badges.set(ab.id, { label: reorderLabel, color: "badge-red" });
      }
      // If approved sealed are low but total is above reorder point → QC will fix it
      else if (ab.approved_low_threshold != null && stats.approved < ab.approved_low_threshold) {
        badges.set(ab.id, { label: "QC New Lot(s) to Resolve", color: "badge-yellow" });
      }
    }
    return badges;
  }, [lowStock, abVialStats]);

  const storageEnabled = labSettings.storage_enabled !== false;
  const cards = [
    ...(isSupervisorPlus && pendingRequests.length > 0
      ? [{ key: "requests" as const, label: "Pending Reagents", count: pendingRequests.length, className: "info", icon: PackagePlus }]
      : []),
    { key: "pending" as const, label: "Pending QC", count: pendingLots.length + pendingCocktailLots.length + expiredCocktailLots.length, className: "warn", icon: Clock },
    ...(storageEnabled
      ? [{ key: "temp" as const, label: "Temp Storage", count: tempSummary?.total_vials ?? 0, className: "warn", icon: Thermometer }]
      : []),
    { key: "low" as const, label: "Low Stock", count: lowStock.length + lowSupplyList.length, className: "danger", icon: AlertTriangle },
    { key: "incoming" as const, label: "Incoming Orders", count: incomingOrders(openOrders).length, className: "info", icon: Truck },
    { key: "expiring" as const, label: "Expiring Lots", count: expiringLots.length, className: "warn", icon: CalendarClock },
  ];

  // Open the most urgent non-empty list once each lab's data is in, so the dashboard never lands
  // blank. Runs once per lab (a super admin can switch labs) and never overrides a card the user opened.
  const autoOpenedLabRef = useRef<string | null>(null);
  const mostUrgentCard = (["requests", "low", "expiring", "incoming", "pending", "temp"] as const)
    .find((key) => cards.some((c) => c.key === key && c.count > 0));
  useEffect(() => {
    const loaded = abLoaded && lotsLoaded && lowStockLoaded && tempLoaded
      && (!isSupervisorPlus || requestsLoaded) && (!cocktailsEnabled || cocktailLotsLoaded)
      && (!suppliesEnabled || suppliesLoaded);
    if (!selectedLab || autoOpenedLabRef.current === selectedLab || !loaded) return;
    autoOpenedLabRef.current = selectedLab;
    if (mostUrgentCard) setSelectedCard((current) => current ?? mostUrgentCard);
  }, [selectedLab, abLoaded, lotsLoaded, lowStockLoaded, tempLoaded, requestsLoaded, isSupervisorPlus,
    cocktailsEnabled, cocktailLotsLoaded, suppliesEnabled, suppliesLoaded, mostUrgentCard]);

  const navigateToInventory = (antibodyId: string) => {
    const params = new URLSearchParams();
    params.set("antibodyId", antibodyId);
    if (user?.role === "super_admin" && selectedLab) {
      params.set("labId", selectedLab);
    }
    navigate(`/inventory?${params.toString()}`);
  };

  const handleRowKey = (e: React.KeyboardEvent, antibodyId: string) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      navigateToInventory(antibodyId);
    }
  };

  const onKeyActivate = (e: React.KeyboardEvent, handler: () => void) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      handler();
    }
  };

  // Helper: render antibody label + vendor as a prefix column for LotTable/LotCardList
  const renderLotPrefix = (lot: Lot, extraBadges?: React.ReactNode) => {
    const label = lotLabel(lot);
    const color = lot.antibody_fluorochrome
      ? fluoroMap.get(lot.antibody_fluorochrome.toLowerCase())
      : undefined;
    const ab = antibodyMap.get(lot.antibody_id);
    return (
      <div>
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          {color && <div className="color-dot" style={{ backgroundColor: color }} />}
          {label}
          {ab && <span className={`badge badge-designation-${ab.designation}`} style={{ marginLeft: 6, fontSize: "0.75em" }}>{ab.designation.toUpperCase()}</span>}
          {extraBadges}
        </div>
        <div style={{ fontSize: "0.85em", color: "var(--text-muted)" }}>{lotVendor(lot)}</div>
      </div>
    );
  };

  // ── Temp storage drill-down handlers ──

  // Toggle drill-down for a temp storage lot item
  const handleTempLotClick = useCallback(async (item: TempStorageSummaryItem) => {
    // Collapse if clicking the same lot
    if (tempSelectedItem?.lot_id === item.lot_id) {
      setTempSelectedItem(null);
      setTempGrid(null);
      setTempMessage(null);
      setTempError(null);
      return;
    }

    // Expand new lot
    setTempSelectedItem(item);
    setTempMessage(null);
    setTempError(null);

    if (!tempSummary?.unit_id) return;

    // Load the temp storage grid (source)
    setTempGridLoading(true);
    try {
      const gridRes = await api.get<StorageGridData>(`/storage/units/${tempSummary.unit_id}/grid`);
      setTempGrid(gridRes.data);
    } catch (err: any) {
      setTempError(err.response?.data?.detail || "Failed to load temp storage grid");
    } finally {
      setTempGridLoading(false);
    }
  }, [tempSelectedItem, tempSummary]);

  // Auto-enter move mode when temp grid loads with a selected item
  const handleTempRefresh = useCallback(async () => {
    queryClient.invalidateQueries({ queryKey: ["temp-storage", "summary", selectedLab] });
    setTempSelectedItem(null);
    setTempGrid(null);
  }, [selectedLab, queryClient]);

  useEffect(() => {
    if (tempGrid && tempSelectedItem) {
      tempViewRef.current?.enterMoveMode(new Set(tempSelectedItem.vial_ids));
    }
  }, [tempGrid, tempSelectedItem]);

  const allClear = dataLoaded && cards.every((c) => c.count === 0);

  // ── Super Admin Business Dashboard ──
  if (isAdminDashboard) {
    const loaded = !adminLoading && !!adminStats;
    const s = adminStats;

    const adminCards = [
      { key: "rerequested" as const, label: "Re-requested", count: s?.rerequested_leads.length ?? 0, cls: "warn", Icon: Users },
      { key: "trials" as const, label: "Active Trials", count: s?.active_trials ?? 0, cls: "info", Icon: FlaskConical, nav: "/labs" },
      { key: "expiring" as const, label: "Expiring Trials", count: s?.trials_ending_soon ?? 0, cls: "warn", Icon: CalendarClock },
      { key: "unconverted" as const, label: "Unconverted", count: s?.expired_trials_not_converted ?? 0, cls: "danger", Icon: AlertTriangle },
      { key: "subscribers" as const, label: "Active Subs", count: s?.active_subscriptions ?? 0, cls: "info", Icon: CreditCard, nav: "/labs" },
      { key: "renewals" as const, label: "Renewals Soon", count: s?.renewals_soon ?? 0, cls: "warn", Icon: CalendarClock },
    ];

    const adminAllClear = loaded && adminCards.every(c => c.count === 0) && (s?.past_due_subscriptions ?? 0) === 0;

    return (
      <div>
        <div className="page-header">
          <h1>Dashboard</h1>
        </div>

        <Suspense fallback={null}>
          <RevenueHeadline />
        </Suspense>

        {loaded && s && (
          <div className="admin-overview">
            <span><strong>{s.active_demos}</strong> active demo{s.active_demos !== 1 ? "s" : ""}</span>
            <span className="admin-overview-sep">&middot;</span>
            <span><strong>{s.available_demo_labs}</strong> available lab{s.available_demo_labs !== 1 ? "s" : ""}</span>
            <span className="admin-overview-sep">&middot;</span>
            <span><strong>{s.recent_leads}</strong> lead{s.recent_leads !== 1 ? "s" : ""} this week</span>
            <span className="admin-overview-sep">&middot;</span>
            <span><strong>{s.active_trials}</strong> active trial{s.active_trials !== 1 ? "s" : ""}</span>
            <span className="admin-overview-sep">&middot;</span>
            <span><strong>{s.active_subscriptions}</strong> active sub{s.active_subscriptions !== 1 ? "s" : ""}</span>
            {(s.past_due_subscriptions ?? 0) > 0 && (
              <>
                <span className="admin-overview-sep">&middot;</span>
                <span className="text-danger"><strong>{s.past_due_subscriptions}</strong> past due</span>
              </>
            )}
            {(s.suspended_labs ?? 0) > 0 && (
              <>
                <span className="admin-overview-sep">&middot;</span>
                <span className="text-danger"><strong>{s.suspended_labs}</strong> suspended</span>
              </>
            )}
            {funnel && funnel.total_demos > 0 && (
              <>
                <span className="admin-overview-sep">&middot;</span>
                <span><strong>{funnel.demo_to_trial_rate.toFixed(0)}%</strong> demo&rarr;trial</span>
              </>
            )}
          </div>
        )}

        {adminAllClear && (
          <div className="dashboard-all-clear">
            <CheckCircle2 size={32} />
            <div>
              <div className="all-clear-title">All clear</div>
              <div className="all-clear-desc">No actionable items right now.</div>
            </div>
          </div>
        )}

        <div className="stats-grid stagger-reveal">
          {adminCards.map((card) => {
            const Icon = card.Icon;
            return (
              <button
                key={card.key}
                type="button"
                className={`stat-card priority-card ${card.cls} ${
                  adminCard === card.key ? "selected" : ""
                }${loaded && card.count === 0 ? " clear" : ""}`}
                onClick={() => "nav" in card && card.nav ? navigate(card.nav) : setAdminCard(adminCard === card.key ? null : card.key)}
                aria-expanded={!("nav" in card) && adminCard === card.key}
                aria-controls={!("nav" in card) ? `dashboard-section-${card.key}` : undefined}
              >
                <div className="stat-icon-wrap">
                  {loaded && card.count === 0 ? <CheckCircle2 size={20} /> : <Icon size={20} />}
                </div>
                <div className="stat-value">{loaded ? card.count : <span className="shimmer shimmer-text" />}</div>
                <div className="stat-label">{card.label}</div>
              </button>
            );
          })}
        </div>

        <div className={`dashboard-section-wrapper${adminCard === "rerequested" ? " open" : ""}`}>
          <div className="dashboard-section-inner">
          <div className="dashboard-section" id="dashboard-section-rerequested">
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <h2 style={{ margin: 0 }}>Re-requested Demos</h2>
              <button className="btn-sm btn-secondary" onClick={() => navigate("/demos")}>
                Go to Demos <ArrowRight size={14} style={{ marginLeft: 4, verticalAlign: "middle" }} />
              </button>
            </div>
            {!s?.rerequested_leads.length ? (
              <p className="page-desc">No re-requested leads.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Email</th>
                    <th>Source</th>
                    <th>Submitted</th>
                    <th>Logins</th>
                  </tr>
                </thead>
                <tbody>
                  {s.rerequested_leads.map((lead) => (
                    <tr key={lead.id}>
                      <td>{lead.email}</td>
                      <td>{lead.source || "—"}</td>
                      <td>{formatDate(lead.created_at)}</td>
                      <td>{lead.login_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          </div>
        </div>

        <div className={`dashboard-section-wrapper${adminCard === "expiring" ? " open" : ""}`}>
          <div className="dashboard-section-inner">
          <div className="dashboard-section" id="dashboard-section-expiring">
            <h2>Expiring Trials</h2>
            {!s?.expiring_trials.length ? (
              <p className="page-desc">No trials expiring soon.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Lab</th>
                    <th>Billing Email</th>
                    <th>Time Left</th>
                    <th>Trial Ends</th>
                  </tr>
                </thead>
                <tbody>
                  {s.expiring_trials.map((trial) => (
                    <tr key={trial.lab_id}>
                      <td>{trial.lab_name}</td>
                      <td>{trial.billing_email || "—"}</td>
                      <td>
                        <span className="badge badge-yellow">
                          {trial.trial_ends_at ? daysUntil(trial.trial_ends_at) : "—"}
                        </span>
                      </td>
                      <td>{trial.trial_ends_at ? formatDate(trial.trial_ends_at) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          </div>
        </div>

        <div className={`dashboard-section-wrapper${adminCard === "unconverted" ? " open" : ""}`}>
          <div className="dashboard-section-inner">
          <div className="dashboard-section" id="dashboard-section-unconverted">
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <h2 style={{ margin: 0 }}>Expired — Not Converted</h2>
              <button className="btn-sm btn-secondary" onClick={() => navigate("/labs")}>
                Go to Labs <ArrowRight size={14} style={{ marginLeft: 4, verticalAlign: "middle" }} />
              </button>
            </div>
            {!s?.expired_unconverted.length ? (
              <p className="page-desc">No expired unconverted trials.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Lab</th>
                    <th>Billing Email</th>
                    <th>Trial Ended</th>
                    <th>Created</th>
                  </tr>
                </thead>
                <tbody>
                  {s.expired_unconverted.map((trial) => (
                    <tr key={trial.lab_id}>
                      <td>{trial.lab_name}</td>
                      <td>{trial.billing_email || "—"}</td>
                      <td>{trial.trial_ends_at ? formatDate(trial.trial_ends_at) : "—"}</td>
                      <td>{formatDate(trial.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          </div>
        </div>

        <div className={`dashboard-section-wrapper${adminCard === "renewals" ? " open" : ""}`}>
          <div className="dashboard-section-inner">
          <div className="dashboard-section" id="dashboard-section-renewals">
            <h2>Renewals Coming Up (30 days)</h2>
            {!s?.renewals_coming_up.length ? (
              <p className="page-desc">No renewals coming up.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Lab</th>
                    <th>Billing Email</th>
                    <th>Renews</th>
                    <th>Time Left</th>
                  </tr>
                </thead>
                <tbody>
                  {s.renewals_coming_up.map((sub) => (
                    <tr key={sub.lab_id}>
                      <td>{sub.lab_name}</td>
                      <td>{sub.billing_email || "—"}</td>
                      <td>{sub.current_period_end ? formatDate(sub.current_period_end) : "—"}</td>
                      <td>
                        <span className="badge badge-yellow">
                          {sub.current_period_end ? daysUntil(sub.current_period_end) : "—"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div ref={ptr.containerRef}>
      <PullToRefresh
        pulling={ptr.pulling}
        refreshing={ptr.refreshing}
        pullDistance={ptr.pullDistance}
        progress={ptr.progress}
        isPastThreshold={ptr.isPastThreshold}
      />
      <div className="page-header">
        <h1>Dashboard</h1>
        {user?.role === "super_admin" && labs.length > 0 && (() => {
          const accessibleLabs = labs.filter(l => l.settings?.support_access_enabled);
          return accessibleLabs.length > 0 ? (
            <div className="lab-selector">
              <ChevronDown size={14} className="lab-selector-icon" />
              <select
                value={selectedLab}
                onChange={(e) => setSelectedLab(e.target.value)}
              >
                {accessibleLabs.map((lab) => (
                  <option key={lab.id} value={lab.id}>
                    {lab.name}
                  </option>
                ))}
              </select>
            </div>
          ) : null;
        })()}
      </div>

      {allClear && (
        <div className="dashboard-all-clear">
          <CheckCircle2 size={32} />
          <div>
            <div className="all-clear-title">All clear</div>
            <div className="all-clear-desc">No pending actions or alerts right now.</div>
          </div>
        </div>
      )}

      <div className="stats-grid stagger-reveal">
        {cards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.key}
              type="button"
              className={`stat-card priority-card ${card.className} ${
                selectedCard === card.key ? "selected" : ""
              }${dataLoaded && card.count === 0 ? " clear" : ""}`}
              onClick={() =>
                setSelectedCard(selectedCard === card.key ? null : card.key)
              }
              aria-expanded={selectedCard === card.key}
              aria-controls={`dashboard-section-${card.key}`}
            >
              <div className={`stat-icon-wrap`}>
                {dataLoaded && card.count === 0 ? <CheckCircle2 size={20} /> : <Icon size={20} />}
              </div>
              <div className="stat-value">{dataLoaded ? card.count : <span className="shimmer shimmer-text" />}</div>
              <div className="stat-label">{card.label}</div>
            </button>
          );
        })}
      </div>

      <div className={`dashboard-section-wrapper${selectedCard === "requests" ? " open" : ""}`}>
        <div className="dashboard-section-inner">
        <div className="dashboard-section" id="dashboard-section-requests">
          <h2>Pending Reagents</h2>
          {pendingRequests.length === 0 ? (
            <p className="page-desc">No pending requests.</p>
          ) : isMobile ? (
            <div className="dash-card-list">
              {pendingRequests.map((req) => {
                const ab = req.proposed_antibody as Record<string, string>;
                const abLabel = ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join(" - ") || "Unnamed";
                return (
                  <div key={req.id} className="dash-card clickable" onClick={() => setReviewingRequest(req)} onKeyDown={(e) => onKeyActivate(e, () => setReviewingRequest(req))} role="button" tabIndex={0}>
                    <div className="dash-card-title">{abLabel}</div>
                    <div className="dash-card-row"><span>Submitted by</span><span>{req.user_full_name || "Unknown"}</span></div>
                    <div className="dash-card-row"><span>Barcode</span><span style={{ fontSize: "0.85em", wordBreak: "break-all" }}>{req.barcode}</span></div>
                    <div className="dash-card-row"><span>Lot #</span><span>{req.lot_number || "—"}</span></div>
                    <div className="dash-card-row"><span>Quantity</span><span>{req.quantity}</span></div>
                    <div className="dash-card-row"><span>Submitted</span><span>{formatDate(req.created_at)}</span></div>
                    <div className="dash-card-row">
                      <span />
                      <button className="btn-sm" onClick={(e) => { e.stopPropagation(); setReviewingRequest(req); }}>Review</button>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Pending Antibody</th>
                  <th>Submitted By</th>
                  <th>Lot #</th>
                  <th>Qty</th>
                  <th>Submitted</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {pendingRequests.map((req) => {
                  const ab = req.proposed_antibody as Record<string, string>;
                  const abLabel = ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join(" - ") || "Unnamed";
                  return (
                    <tr key={req.id}>
                      <td>
                        {abLabel}
                        {ab.designation && (
                          <span className={`badge badge-designation-${ab.designation}`} style={{ marginLeft: 6, fontSize: "0.75em" }}>
                            {String(ab.designation).toUpperCase()}
                          </span>
                        )}
                      </td>
                      <td>{req.user_full_name || "Unknown"}</td>
                      <td>{req.lot_number || "—"}</td>
                      <td>{req.quantity}</td>
                      <td>{formatDate(req.created_at)}</td>
                      <td>
                        <button className="btn-sm" onClick={() => setReviewingRequest(req)}>Review</button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        </div>
      </div>

      <Suspense fallback={null}>
        {reorderAntibody && (
          <OrderFormModal
            antibody={reorderAntibody}
            suggestedQuantity={reorderAntibody.reorder_quantity ?? suggestedOrderQuantity(
              reorderAntibody.low_stock_threshold,
              abVialStats.get(reorderAntibody.id)?.total ?? 0,
              reorderAntibody.max_stock,
            )}
            onClose={() => setReorderAntibody(null)}
          />
        )}
        {placingOrder && <OrderActionModal order={placingOrder} kind="order" onClose={() => setPlacingOrder(null)} />}
        {receivingOrder && <ReceiveOrderModal order={receivingOrder} onClose={() => setReceivingOrder(null)} />}

        {reviewingRequest && (
          <LotRequestReviewModal
            request={reviewingRequest}
            onClose={() => setReviewingRequest(null)}
            onSuccess={() => {
              setReviewingRequest(null);
              addToast("Lot request processed", "success");
              invalidateDashboard();
            }}
          />
        )}
      </Suspense>

      <div className={`dashboard-section-wrapper${selectedCard === "pending" ? " open" : ""}`}>
        <div className="dashboard-section-inner">
        <div className="dashboard-section" id="dashboard-section-pending">
          <h2>Pending QC Lots</h2>
          {pendingLots.length === 0 && pendingCocktailLots.length === 0 && expiredCocktailLots.length === 0 ? (
            <p className="page-desc">No pending QC lots.</p>
          ) : (
            <>
              {pendingLots.length > 0 && (
                <LotList
                  lots={pendingLots}
                  sealedOnly={false}
                  hideDepleted
                  canQC={false}
                  storageEnabled={false}
                  lotAgeBadgeMap={EMPTY_LOT_AGE_MAP}
                  hideActions
                  hideQc
                  onLotClick={(lot) => navigateToInventory(lot.antibody_id)}
                  prefixColumn={{
                    header: "Reagent",
                    render: (lot) => renderLotPrefix(lot, <>
                      {pendingQCBadges.get(lot.id)?.map((badge, i) => (
                        <span key={i} className="badge badge-red" style={{ marginLeft: 6, fontSize: "0.7em" }}>{badge}</span>
                      ))}
                      {(labSettings.qc_doc_required ?? false) && !lot.has_qc_document && (
                        <span className="badge badge-orange needs-doc-badge" style={{ marginLeft: 6, fontSize: "0.7em" }}>Needs QC</span>
                      )}
                    </>),
                  }}
                />
              )}
              {(pendingCocktailLots.length > 0 || expiredCocktailLots.length > 0) && (
                isMobile ? (
                  <div className="dash-card-list" style={pendingLots.length > 0 ? { marginTop: "1rem" } : undefined}>
                    {pendingCocktailLots.map((cl) => (
                      <div key={cl.id} className="dash-card clickable" onClick={() => navigate("/cocktails")} onKeyDown={(e) => onKeyActivate(e, () => navigate("/cocktails"))} role="button" tabIndex={0}>
                        <div className="dash-card-title">{cl.recipe_name || "Cocktail"}</div>
                        <div className="dash-card-row"><span>Lot #</span><span>{cl.lot_number}</span></div>
                        <div className="dash-card-row"><span>Status</span><span><span className="badge badge-yellow">Pending QC</span></span></div>
                        <div className="dash-card-row"><span>Expires</span><span>{formatDate(cl.expiration_date)}</span></div>
                      </div>
                    ))}
                    {expiredCocktailLots.map((cl) => (
                      <div key={cl.id} className="dash-card clickable" onClick={() => navigate("/cocktails")} onKeyDown={(e) => onKeyActivate(e, () => navigate("/cocktails"))} role="button" tabIndex={0}>
                        <div className="dash-card-title">{cl.recipe_name || "Cocktail"}</div>
                        <div className="dash-card-row"><span>Lot #</span><span>{cl.lot_number}</span></div>
                        <div className="dash-card-row"><span>Status</span><span><span className="badge badge-red">Expired</span></span></div>
                        <div className="dash-card-row"><span>Expires</span><span>{formatDate(cl.expiration_date)}</span></div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <table style={pendingLots.length > 0 ? { marginTop: "1rem" } : undefined}>
                    <thead>
                      <tr>
                        <th>Cocktail</th>
                        <th>Lot #</th>
                        <th>Status</th>
                        <th>Expires</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pendingCocktailLots.map((cl) => (
                        <tr key={cl.id} className="clickable-row" onClick={() => navigate("/cocktails")} onKeyDown={(e) => onKeyActivate(e, () => navigate("/cocktails"))} role="button" tabIndex={0}>
                          <td>{cl.recipe_name || "Cocktail"}</td>
                          <td>{cl.lot_number}</td>
                          <td><span className="badge badge-yellow">Pending QC</span></td>
                          <td>{formatDate(cl.expiration_date)}</td>
                        </tr>
                      ))}
                      {expiredCocktailLots.map((cl) => (
                        <tr key={cl.id} className="clickable-row" onClick={() => navigate("/cocktails")} onKeyDown={(e) => onKeyActivate(e, () => navigate("/cocktails"))} role="button" tabIndex={0}>
                          <td>{cl.recipe_name || "Cocktail"}</td>
                          <td>{cl.lot_number}</td>
                          <td><span className="badge badge-red">Expired</span></td>
                          <td>{formatDate(cl.expiration_date)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
              )}
            </>
          )}
        </div>
        </div>
      </div>

      {storageEnabled && (
      <div className={`dashboard-section-wrapper${selectedCard === "temp" ? " open" : ""}`}>
        <div className="dashboard-section-inner">
        <div className="dashboard-section" id="dashboard-section-temp">
          <h2>Vials in Temporary Storage</h2>
          {!tempSummary || tempSummary.total_vials === 0 ? (
            <p className="page-desc">No vials in temporary storage.</p>
          ) : isMobile ? (
            <div className="dash-card-list">
              {tempSummary.lots.map((item) => (
                <div
                  key={item.lot_id}
                  className={`dash-card clickable${tempSelectedItem?.lot_id === item.lot_id ? " active" : ""}`}
                  onClick={() => handleTempLotClick(item)}
                  onKeyDown={(e) => onKeyActivate(e, () => handleTempLotClick(item))}
                  role="button"
                  tabIndex={0}
                >
                  <div className="dash-card-title">
                    {item.antibody_name || [item.antibody_target, item.antibody_fluorochrome].filter(Boolean).join("-") || "Unnamed"}
                  </div>
                  <div className="dash-card-row"><span>Lot #</span><span>{item.lot_number}</span></div>
                  <div className="dash-card-row"><span>Vials</span><span>{item.vial_count}</span></div>
                  {item.vendor_barcode && (
                    <div className="dash-card-row">
                      <span />
                      <button
                        className="btn-sm btn-secondary"
                        onClick={(e) => { e.stopPropagation(); navigate(`/scan-search?barcode=${encodeURIComponent(item.vendor_barcode!)}`); }}
                      >
                        Search Lot
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Reagent</th>
                  <th>Lot #</th>
                  <th>Vials</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {tempSummary.lots.map((item) => (
                  <tr
                    key={item.lot_id}
                    className={`clickable-row${tempSelectedItem?.lot_id === item.lot_id ? " active" : ""}`}
                    onClick={() => handleTempLotClick(item)}
                    onKeyDown={(e) => onKeyActivate(e, () => handleTempLotClick(item))}
                    role="button"
                    tabIndex={0}
                  >
                    <td>{item.antibody_name || [item.antibody_target, item.antibody_fluorochrome].filter(Boolean).join("-") || "Unnamed"}</td>
                    <td>{item.lot_number}</td>
                    <td>{item.vial_count}</td>
                    <td onClick={(e) => e.stopPropagation()}>
                      {item.vendor_barcode && (
                        <button
                          className="btn-sm btn-secondary"
                          onClick={() => navigate(`/scan-search?barcode=${encodeURIComponent(item.vendor_barcode!)}`)}
                        >
                          Search Lot
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {/* Drill-down: temp grid + move controls */}
          {tempSelectedItem && !tempGridLoading && tempGrid && (
            <StorageView
              ref={tempViewRef}
              grids={[tempGrid]}
              fluorochromes={fluorochromes}
              highlightVialIds={tempHighlightVialIds}
              highlightOnly
              onRefresh={handleTempRefresh}
              onClose={() => setTempSelectedItem(null)}
              excludeUnitIds={[tempGrid.unit.id]}
              toolbar={
                <>
                  {tempMessage && <p className="success" style={{ padding: "0 var(--space-md)" }}>{tempMessage}</p>}
                  {tempError && <p className="error" style={{ padding: "0 var(--space-md)" }}>{tempError}</p>}
                </>
              }
            />
          )}
        </div>
        </div>
      </div>
      )}

      <div className={`dashboard-section-wrapper${selectedCard === "low" ? " open" : ""}`}>
        <div className="dashboard-section-inner">
        <div className="dashboard-section" id="dashboard-section-low">
          <h2>Low Stock Reagents</h2>
          {lowStock.length === 0 ? (
            <p className="page-desc">No low stock reagents.</p>
          ) : compactLowStock ? (
            <div className="dash-card-list">
              {lowStock.map((ab) => {
                const stats = abVialStats.get(ab.id);
                const color = ab.fluorochrome ? fluoroMap.get(ab.fluorochrome.toLowerCase()) : ab.color ?? undefined;
                const badge = stockBadgeFor(ab);
                return (
                  <div key={ab.id} className="dash-card" onClick={() => navigateToInventory(ab.id)} role="button" tabIndex={0} onKeyDown={(e) => handleRowKey(e, ab.id)}>
                    <div className="dash-card-title">
                      {color && <div className="color-dot" style={{ backgroundColor: color }} />}
                      {ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join("-") || "Unnamed"}
                      <span className={`badge badge-designation-${ab.designation}`} style={{ marginLeft: 6, fontSize: "0.7em" }}>{ab.designation.toUpperCase()}</span>
                      {badge && <span className={`badge ${badge.color}`} style={{ marginLeft: 6, fontSize: "0.7em" }}>{badge.label}</span>}
                      {renderReorderAction(ab)}
                    </div>
                    {ab.name && ab.target && ab.fluorochrome && <div className="dash-card-row"><span>Antibody</span><span>{ab.target}-{ab.fluorochrome}</span></div>}
                    <div className="dash-card-row"><span>Vendor</span><span>{ab.vendor || "—"}</span></div>
                    <div className="dash-card-row"><span>Approved</span><span>{stats?.approved ?? 0}{ab.approved_low_threshold != null ? ` (min ${ab.approved_low_threshold})` : ""}</span></div>
                    <div className="dash-card-row"><span>Pending</span><span>{stats?.pending ?? 0}</span></div>
                    <div className="dash-card-row"><span>Total</span><span>{stats?.total ?? 0}{ab.low_stock_threshold != null ? ` (reorder at ${ab.low_stock_threshold})` : ""}</span></div>
                    <div className="dash-card-row"><span>Catalog #</span><span>{ab.catalog_number ? <span style={{ display: 'inline-flex', alignItems: 'center', gap: '2px' }}>{ab.catalog_number}<CopyButton value={ab.catalog_number} /></span> : "—"}</span></div>
                  </div>
                );
              })}
            </div>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Reagent</th>
                  <th>Vendor</th>
                  <th>Approved Vials</th>
                  <th>Pending Vials</th>
                  <th>Total Vials</th>
                  <th>Catalog #</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {lowStock.map((ab) => {
                  const stats = abVialStats.get(ab.id);
                  const color = ab.fluorochrome ? fluoroMap.get(ab.fluorochrome.toLowerCase()) : ab.color ?? undefined;
                  const badge = stockBadgeFor(ab);
                  return (
                    <tr key={ab.id} className="clickable-row" onClick={() => navigateToInventory(ab.id)} onKeyDown={(e) => handleRowKey(e, ab.id)} role="button" tabIndex={0}>
                      <td>
                        {color && <div className="color-dot" style={{ backgroundColor: color }} />}
                        {ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join("-") || "Unnamed"}
                        <span className={`badge badge-designation-${ab.designation}`} style={{ marginLeft: 6, fontSize: "0.75em" }}>{ab.designation.toUpperCase()}</span>
                        {ab.name && ab.target && ab.fluorochrome && <span className="inventory-subtitle">{ab.target}-{ab.fluorochrome}</span>}
                      </td>
                      <td>{ab.vendor || "—"}</td>
                      <td>
                        <span className="badge">{stats?.approved ?? 0}</span>
                        {ab.approved_low_threshold != null && (
                          <span className="text-muted text-xs" style={{ marginLeft: 4 }}>min {ab.approved_low_threshold}</span>
                        )}
                      </td>
                      <td><span className="badge">{stats?.pending ?? 0}</span></td>
                      <td>
                        <span className="badge">{stats?.total ?? 0}</span>
                        {ab.low_stock_threshold != null && (
                          <span className="text-muted text-xs" style={{ marginLeft: 4 }}>reorder at {ab.low_stock_threshold}</span>
                        )}
                      </td>
                      <td>{ab.catalog_number ? <span style={{ display: 'inline-flex', alignItems: 'center', gap: '2px', whiteSpace: 'nowrap' }}>{ab.catalog_number}<CopyButton value={ab.catalog_number} /></span> : "—"}</td>
                      <td>
                        {badge && <span className={`badge ${badge.color}`}>{badge.label}</span>}
                        {renderReorderAction(ab)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        {suppliesEnabled && (
          <div className="dashboard-section" id="dashboard-section-low-supplies">
            <h2>Low Stock Supplies</h2>
            <LowStockSupplies
              supplies={lowSupplyList}
              isMobile={compactLowStock}
              approvalRequired={labSettings.order_approval_required !== false}
              onOpen={(id) => navigate(`/supplies?supplyId=${encodeURIComponent(id)}`)}
            />
          </div>
        )}
        </div>
      </div>

      <div className={`dashboard-section-wrapper${selectedCard === "incoming" ? " open" : ""}`}>
        <div className="dashboard-section-inner">
        <div className="dashboard-section" id="dashboard-section-incoming">
          <h2>Incoming Orders</h2>
          <IncomingOrders orders={openOrders} onReceive={canOrder ? setReceivingOrder : undefined} />
        </div>
        </div>
      </div>

      <div className={`dashboard-section-wrapper${selectedCard === "expiring" ? " open" : ""}`}>
        <div className="dashboard-section-inner">
        <div className="dashboard-section" id="dashboard-section-expiring">
          <h2>Expiring Lots</h2>
          {expiringLots.length === 0 ? (
            <p className="page-desc">No expiring lots.</p>
          ) : (
            <LotList
              lots={expiringLots}
              sealedOnly
              canQC={false}
              storageEnabled={false}
              lotAgeBadgeMap={EMPTY_LOT_AGE_MAP}
              hideActions
              hideQc
              hideReceived
              onLotClick={(lot) => navigateToInventory(lot.antibody_id)}
              prefixColumn={{
                header: "Reagent",
                render: (lot) => renderLotPrefix(lot),
              }}
              extraColumns={[
                {
                  header: "Catalog #",
                  render: (lot) => {
                    const catNum = antibodyMap.get(lot.antibody_id)?.catalog_number;
                    return catNum ? <span style={{ display: 'inline-flex', alignItems: 'center', gap: '2px', whiteSpace: 'nowrap' }}>{catNum}<CopyButton value={catNum} /></span> : <>&#8212;</>;
                  },
                },
                {
                  header: "Status",
                  render: (lot) => {
                    const isExpired = new Date(lot.expiration_date!) < new Date();
                    return (
                      <span className={`badge ${isExpired ? "badge-red" : "badge-yellow"}`}>
                        {isExpired ? "Expired" : daysUntil(lot.expiration_date!)}
                      </span>
                    );
                  },
                },
                {
                  header: "Backup",
                  render: (lot) => (
                    <>
                      {expiringLotBadges.get(lot.id)?.map((badge, i) => (
                        <span key={i} className={`badge ${badge.color}`} style={{ fontSize: "0.8em" }}>{badge.label}</span>
                      ))}
                    </>
                  ),
                },
              ]}
            />
          )}
        </div>
        </div>
      </div>

    </div>
  );
}
