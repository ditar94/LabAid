/**
 * Opening and depleting vials from any screen, including the server's "are you sure?" checks
 * for lots pending QC or past expiry.
 */

import { useState, useCallback } from "react";
import api from "../api/client";
import type { StorageCell } from "../api/types";

// ── Options for configuring the hook per page ────────────────────────────
interface UseVialActionsOptions {
  /** Called after a successful open or deplete to refresh page data (grids, lists, etc.). */
  onRefresh?: () => void | Promise<void>;
  /** Called with a user-facing success message after open/deplete. */
  onSuccess?: (message: string) => void;
  /** Called with a user-facing error message on failure. */
  onError?: (message: string) => void;
}

/**
 * Which check stopped an open, from the server's X-Open-Check header on a 409:
 * a lot pending QC (confirm and give a reason) or past its expiry (confirm).
 */
export type OpenCheck = "qc_pending" | "expired";

/** A confirmation the server asked for, with its message. */
export interface OpenConfirm {
  message: string;
  check: OpenCheck | null;
}

// ── Return type — consumed by pages and OpenVialDialog ───────────────────
export interface UseVialActionsReturn {
  /** The cell currently targeted for open/deplete (drives dialog visibility). */
  openTarget: StorageCell | null;
  /** True while an API call is in flight. */
  openLoading: boolean;
  /**
   * The server's reason when it asked for confirmation (409) that the dialog
   * didn't anticipate, e.g. a lot that expired by the server's date but not
   * the browser's. The dialog shows it and offers to open anyway.
   */
  openConfirm: OpenConfirm | null;
  /** Set or clear the target cell (null hides the dialog). */
  setOpenTarget: (cell: StorageCell | null) => void;
  /**
   * Open the targeted vial. `force` confirms past QC and expiry warnings;
   * opening a lot that hasn't passed QC also needs `qcOverrideReason`.
   */
  handleOpenVial: (force: boolean, qcOverrideReason?: string) => Promise<void>;
  /** Deplete the targeted vial. */
  handleDepleteVial: () => Promise<void>;
  /** Grid cell click handler — only sets target for sealed/opened vials. */
  handleCellClick: (cell: StorageCell) => void;
}

/**
 * Shared hook for open/deplete vial actions.
 *
 * Each caller configures its own callbacks:
 *   - onRefresh: reload grids / data after mutation
 *   - onSuccess: show toast or message
 *   - onError:   show error toast or message
 */
export function useVialActions({
  onRefresh,
  onSuccess,
  onError,
}: UseVialActionsOptions = {}): UseVialActionsReturn {
  // The cell the user tapped — shown in OpenVialDialog
  const [openTarget, setOpenTargetState] = useState<StorageCell | null>(null);
  // Loading spinner while API call is in flight
  const [openLoading, setOpenLoading] = useState(false);
  const [openConfirm, setOpenConfirm] = useState<OpenConfirm | null>(null);

  // Any new target (or closing the dialog) clears a confirmation from the previous one
  const setOpenTarget = useCallback((cell: StorageCell | null) => {
    setOpenConfirm(null);
    setOpenTargetState(cell);
  }, []);

  // ── Open a sealed vial (POST /vials/:id/open) ─────────────────────────
  const handleOpenVial = useCallback(
    async (force: boolean, qcOverrideReason?: string) => {
      if (!openTarget?.vial) return;
      setOpenLoading(true);
      try {
        await api.post(`/vials/${openTarget.vial.id}/open?force=${force}`, {
          cell_id: openTarget.id,
          qc_override_reason: qcOverrideReason || null,
        });
        // Labs without storage tracking open from the scan result, where there's no cell to name
        onSuccess?.(openTarget.label ? `Vial opened from cell ${openTarget.label}. Status updated.` : "Vial opened. Status updated.");
        setOpenTarget(null);
        await onRefresh?.();
      } catch (err: any) {
        const check = err.response?.headers?.["x-open-check"];
        if (!force && err.response?.status === 409 && check !== "qc_failed") {
          // Keep the dialog open so the user can confirm with the server's reason in view.
          // A failed lot can never be opened, so that one falls through to an error.
          setOpenConfirm({
            message: err.response.data?.detail || "This vial needs confirmation before opening.",
            check: check === "qc_pending" || check === "expired" ? check : null,
          });
        } else {
          onError?.(err.response?.data?.detail || "Failed to open vial");
          setOpenTarget(null);
        }
      } finally {
        setOpenLoading(false);
      }
    },
    [openTarget, setOpenTarget, onRefresh, onSuccess, onError]
  );

  // ── Deplete an opened vial (POST /vials/:id/deplete) ──────────────────
  const handleDepleteVial = useCallback(
    async () => {
      if (!openTarget?.vial) return;
      setOpenLoading(true);
      try {
        await api.post(`/vials/${openTarget.vial.id}/deplete`);
        onSuccess?.(`Vial depleted from cell ${openTarget.label}. Status updated.`);
        setOpenTarget(null);
        await onRefresh?.();
      } catch (err: any) {
        onError?.(err.response?.data?.detail || "Failed to deplete vial");
        setOpenTarget(null);
      } finally {
        setOpenLoading(false);
      }
    },
    [openTarget, setOpenTarget, onRefresh, onSuccess, onError]
  );

  // ── Convenience click handler for grid cells ──────────────────────────
  // Only targets sealed or opened vials — ignores depleted/empty cells.
  const handleCellClick = useCallback((cell: StorageCell) => {
    if (!cell.vial || (cell.vial.status !== "sealed" && cell.vial.status !== "opened")) return;
    setOpenTarget(cell);
  }, [setOpenTarget]);

  return {
    openTarget,
    openLoading,
    openConfirm,
    setOpenTarget,
    handleOpenVial,
    handleDepleteVial,
    handleCellClick,
  };
}
