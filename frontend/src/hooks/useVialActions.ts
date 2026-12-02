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
  openConfirmMessage: string | null;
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
  const [openConfirmMessage, setOpenConfirmMessage] = useState<string | null>(null);

  // Any new target (or closing the dialog) clears a confirmation from the previous one
  const setOpenTarget = useCallback((cell: StorageCell | null) => {
    setOpenConfirmMessage(null);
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
        onSuccess?.(`Vial opened from cell ${openTarget.label}. Status updated.`);
        setOpenTarget(null);
        await onRefresh?.();
      } catch (err: any) {
        if (!force && err.response?.status === 409) {
          // Keep the dialog open so the user can confirm with the server's reason in view
          setOpenConfirmMessage(err.response.data?.detail || "This vial needs confirmation before opening.");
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
    openConfirmMessage,
    setOpenTarget,
    handleOpenVial,
    handleDepleteVial,
    handleCellClick,
  };
}
