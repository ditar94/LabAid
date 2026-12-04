/**
 * State for archiving or unarchiving a reagent lot.
 *
 * Archiving a lot that still has usable sealed vials is usually a mistake
 * (archived lots drop out of storage grids and stock counts), so that case
 * asks for confirmation first. Expired stock is the common reason to archive,
 * so for an expired lot the note starts as "Expired". Unarchiving needs no
 * questions. `LotArchiveDialogs` renders the popups.
 */
import { useState } from "react";
import api from "../api/client";
import type { Lot } from "../api/types";

interface ArchiveTarget {
  lotId: string;
  lotNumber: string;
}

interface Options {
  /** Refresh the lists that show the lot. */
  onArchived: () => void;
}

/** Popups and actions for archiving one lot at a time. */
export function useLotArchiveFlow({ onArchived }: Options) {
  // Asked first when the lot still has unexpired sealed vials.
  const [warning, setWarning] = useState<(ArchiveTarget & { sealedCount: number }) | null>(null);
  const [prompt, setPrompt] = useState<ArchiveTarget | null>(null);
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(false);

  const archive = async (lotId: string, archiveNote?: string) => {
    setLoading(true);
    try {
      const body = archiveNote ? { note: archiveNote } : undefined;
      await api.patch(`/lots/${lotId}/archive`, body);
      onArchived();
      setPrompt(null);
      setWarning(null);
      setNote("");
    } catch {
      // keep UI stable on failure
    } finally {
      setLoading(false);
    }
  };

  /** Start archiving (or unarchive straight away) from a lot's menu. */
  const start = (lot: Lot) => {
    if (lot.is_archived) {
      archive(lot.id);
      return;
    }

    const sealedCount = lot.vial_counts?.sealed ?? 0;
    const isExpired = lot.expiration_date
      ? new Date(lot.expiration_date) < new Date()
      : false;

    if (sealedCount > 0 && !isExpired) {
      setWarning({ lotId: lot.id, lotNumber: lot.lot_number, sealedCount });
    } else {
      setNote(isExpired ? "Expired" : "");
      setPrompt({ lotId: lot.id, lotNumber: lot.lot_number });
    }
  };

  /** The person confirmed archiving a lot with stock; ask for the note next. */
  const continueFromWarning = () => {
    if (!warning) return;
    const { lotId, lotNumber } = warning;
    setWarning(null);
    setNote("");
    setPrompt({ lotId, lotNumber });
  };

  return { warning, setWarning, prompt, setPrompt, note, setNote, loading, archive, start, continueFromWarning };
}

/** Everything `LotArchiveDialogs` needs from `useLotArchiveFlow`. */
export type LotArchiveFlow = ReturnType<typeof useLotArchiveFlow>;
