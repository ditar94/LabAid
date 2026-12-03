"""Match a scanned GS1 label to a lab's lot when the stored string differs."""
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.models import Lot
from app.services.gs1_parser import GS, extract_fields, normalize_barcode, parse_gs1


def _label_key(barcode: str) -> str:
    """A GS1 label with the scanner prefix and every GS separator removed."""
    return normalize_barcode(barcode).replace(GS, "")


def find_lot_by_gs1_label(db: Session, lab_id: UUID, barcode: str) -> Lot | None:
    """Find the lab's lot for a GS1 label that was stored as a different string.

    The same vial scans differently depending on the device: a phone camera
    keeps the GS separators that a USB keyboard scanner drops, and some
    suppliers print a per-vial serial number (AI 21). Without this, a tech
    scanning a vial the lab already has is offered to register it again.
    A stored lot matches when it has the same GTIN and either the same label
    once separators are removed, or the same lot number.
    """
    fields = extract_fields(parse_gs1(barcode))
    gtin = fields["gtin"]
    if not gtin:
        return None

    candidates = (
        db.query(Lot)
        .filter(Lot.lab_id == lab_id, Lot.vendor_barcode.contains(gtin))
        .order_by(Lot.created_at)
        .all()
    )
    same_product = [c for c in candidates if extract_fields(parse_gs1(c.vendor_barcode))["gtin"] == gtin]

    key = _label_key(barcode)
    for candidate in same_product:
        if _label_key(candidate.vendor_barcode) == key:
            return candidate
    if fields["lot_number"]:
        for candidate in same_product:
            if candidate.lot_number == fields["lot_number"]:
                return candidate
    return None
