/**
 * State for approving or failing a reagent lot's QC, and for the documents
 * popup that the approval may need.
 *
 * A lab can require a QC document before a lot is approved. The server then
 * refuses the approval with 409, and the flow switches to "upload the QC
 * document, then approve" instead of showing an error, so a supervisor never
 * hits a dead end. `LotQcDialogs` renders the popups this state drives.
 */
import { useState } from "react";
import api from "../api/client";
import type { Lot } from "../api/types";
import { errorDetail } from "../utils/supplies";

interface Options {
  /** Called with the lot the server returned after its QC status changed. */
  onLotUpdated: (lot: Lot) => void;
}

/** Popups and actions for a lot's QC decision and its documents. */
export function useLotQcFlow({ onLotUpdated }: Options) {
  const [confirmLot, setConfirmLot] = useState<Lot | null>(null);
  const [failLot, setFailLot] = useState<Lot | null>(null);
  // The lab requires a QC document and the lot has none yet.
  const [blockedLot, setBlockedLot] = useState<Lot | null>(null);
  const [docLot, setDocLot] = useState<Lot | null>(null);
  // The documents popup was opened to finish an approval, so it offers "Upload & Approve".
  const [approveAfterUpload, setApproveAfterUpload] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  const requestApprove = (lot: Lot | null) => {
    setNote("");
    setError(null);
    setConfirmLot(lot);
  };

  const requestFail = (lot: Lot) => {
    setNote("");
    setError(null);
    setFailLot(lot);
  };

  const openDocs = (lot: Lot) => setDocLot(lot);

  const closeDocs = () => {
    setDocLot(null);
    setApproveAfterUpload(false);
  };

  /** Leave the "QC document required" notice for the documents popup, ready to approve. */
  const continueToUpload = () => {
    const lot = blockedLot;
    setBlockedLot(null);
    setApproveAfterUpload(true);
    setDocLot(lot);
  };

  const updateQc = async (lot: Lot, status: "approved" | "failed") => {
    try {
      const { data: updatedLot } = await api.patch<Lot>(`/lots/${lot.id}/qc`, {
        qc_status: status,
        note: note.trim() || null,
      });
      onLotUpdated(updatedLot);
      setConfirmLot(null);
      setFailLot(null);
    } catch (err) {
      const conflict = (err as { response?: { status?: number } }).response?.status === 409;
      if (status === "approved" && conflict) {
        setConfirmLot(null);
        setBlockedLot(lot);
      } else {
        setError(errorDetail(err, "Failed to update QC"));
      }
    }
  };

  /** Approve after the QC document is uploaded from the documents popup. */
  const approveAfterDocUpload = async (lot: Lot) => {
    let updatedLot: Lot;
    try {
      const { data } = await api.patch<Lot>(`/lots/${lot.id}/qc`, { qc_status: "approved" });
      updatedLot = data;
    } catch (err) {
      // DocumentModal shows this message under its buttons.
      throw new Error(errorDetail(err, "Upload succeeded, but lot approval failed."));
    }
    onLotUpdated(updatedLot);
    closeDocs();
  };

  return {
    confirmLot,
    setConfirmLot,
    failLot,
    setFailLot,
    blockedLot,
    setBlockedLot,
    docLot,
    approveAfterUpload,
    note,
    setNote,
    error,
    requestApprove,
    requestFail,
    openDocs,
    closeDocs,
    continueToUpload,
    updateQc,
    approveAfterDocUpload,
  };
}

/** Everything `LotQcDialogs` needs from `useLotQcFlow`. */
export type LotQcFlow = ReturnType<typeof useLotQcFlow>;
