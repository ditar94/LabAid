"""Lot endpoints: list, create, edit, QC approval, bulk depletion and archiving.

A lot is one vendor lot of an antibody. Its vials are handled in
``routers/vials.py`` and ``services/vial_service.py``.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import case, func
from sqlalchemy.orm import Session, subqueryload

from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import Antibody, Lab, Lot, LotDocument, QCStatus, StorageCell, StorageUnit, User, UserRole, Vial, VialStatus
from app.schemas.schemas import LotArchiveRequest, LotCreate, LotOut, LotStorageLocation, LotUpdate, LotUpdateQC, LotWithCounts, VialCounts, VialOut
from app.services.audit import log_audit, snapshot_lot
from app.services import order_service
from app.services.object_storage import object_storage
from app.services.order_email import send_order_emails
from app.services.vial_service import (
    deplete_all_opened,
    deplete_all_lot,
    received_expiry_note,
    require_expiration_date,
)
from app.services.vendor_catalog_service import (
    update_shared_catalog_from_catalog_number,
    update_shared_catalog_from_gtin,
)

router = APIRouter(prefix="/api/lots", tags=["lots"])


def _flag_low_stock(db: Session, user: User, lot: Lot, background_tasks: BackgroundTasks) -> None:
    """After a lot's sealed stock shrank, request an order if its antibody is now below the reorder point."""
    background_tasks.add_task(send_order_emails, order_service.flag_low_stock(db, user, {lot.antibody_id}))


@router.get("/", response_model=list[LotWithCounts])
def list_lots(
    antibody_id: UUID | None = None,
    lab_id: UUID | None = None,
    include_archived: bool = False,
    limit: int = 500,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List the lab's lots with vial counts, QC-document flag and storage locations.

    Counts, antibodies, QC documents and storage locations are each loaded
    in one batch query for the whole page, rather than per lot. A super
    admin may pass ``lab_id`` to list another lab's lots.
    """
    q = db.query(Lot)
    if current_user.role == UserRole.SUPER_ADMIN and lab_id:
        q = q.filter(Lot.lab_id == lab_id)
    else:
        q = q.filter(Lot.lab_id == current_user.lab_id)

    if antibody_id:
        q = q.filter(Lot.antibody_id == antibody_id)

    if not include_archived:
        q = q.filter(Lot.is_archived.is_(False))
    lots = q.options(subqueryload(Lot.documents)).order_by(Lot.created_at.desc()).offset(offset).limit(min(limit, 1000)).all()

    if not lots:
        return []


    # Batch query: vial counts per lot in one query
    lot_ids = [lot.id for lot in lots]
    counts_q = (
        db.query(
            Vial.lot_id,
            func.sum(case((Vial.status == VialStatus.SEALED, 1), else_=0)).label("sealed"),
            func.sum(case((Vial.status == VialStatus.OPENED, 1), else_=0)).label("opened"),
            func.sum(case((Vial.status == VialStatus.DEPLETED, 1), else_=0)).label("depleted"),
            func.sum(case((Vial.status != VialStatus.DEPLETED, 1), else_=0)).label("total"),
        )
        .filter(Vial.lot_id.in_(lot_ids))
        .group_by(Vial.lot_id)
        .all()
    )
    counts_map = {
        row.lot_id: VialCounts(
            sealed=row.sealed or 0,
            opened=row.opened or 0,
            depleted=row.depleted or 0,
            total=row.total or 0,
        )
        for row in counts_q
    }

    # Batch query: antibody info
    ab_ids = list({lot.antibody_id for lot in lots})
    abs_q = db.query(Antibody).filter(Antibody.id.in_(ab_ids)).all()
    ab_map = {ab.id: ab for ab in abs_q}

    # Batch query: which lots have a QC document
    qc_doc_lot_ids = {
        r[0]
        for r in db.query(LotDocument.lot_id)
        .filter(
            LotDocument.lot_id.in_(lot_ids),
            LotDocument.is_qc_document.is_(True),
            LotDocument.is_deleted == False,  # noqa: E712
        )
        .distinct()
        .all()
    }

    # Batch query: storage locations per lot
    storage_locations_q = (
        db.query(
            Vial.lot_id,
            StorageUnit.id.label("unit_id"),
            StorageUnit.name.label("unit_name"),
            StorageUnit.is_temporary,
            func.count(Vial.id).label("vial_count"),
        )
        .join(StorageCell, Vial.location_cell_id == StorageCell.id)
        .join(StorageUnit, StorageCell.storage_unit_id == StorageUnit.id)
        .filter(
            Vial.lot_id.in_(lot_ids),
            Vial.location_cell_id.isnot(None),
            Vial.status.in_([VialStatus.SEALED, VialStatus.OPENED]),
        )
        .group_by(Vial.lot_id, StorageUnit.id, StorageUnit.name, StorageUnit.is_temporary)
        .all()
    )

    # Build storage locations map per lot
    storage_map: dict[UUID, list[LotStorageLocation]] = {}
    for row in storage_locations_q:
        if row.lot_id not in storage_map:
            storage_map[row.lot_id] = []
        storage_map[row.lot_id].append(
            LotStorageLocation(
                unit_id=row.unit_id,
                unit_name=row.unit_name,
                is_temporary=row.is_temporary,
                vial_count=row.vial_count,
            )
        )

    results = []
    for lot in lots:
        ab = ab_map.get(lot.antibody_id)
        locations = storage_map.get(lot.id, [])
        has_temp = any(loc.is_temporary for loc in locations)
        is_split = len(locations) > 1
        results.append(
            LotWithCounts(
                id=lot.id,
                antibody_id=lot.antibody_id,
                lab_id=lot.lab_id,
                lot_number=lot.lot_number,
                vendor_barcode=lot.vendor_barcode,
                expiration_date=lot.expiration_date,
                qc_status=lot.qc_status,
                qc_approved_by=lot.qc_approved_by,
                qc_approved_at=lot.qc_approved_at,
                is_archived=lot.is_archived,
                archive_note=lot.archive_note,
                created_at=lot.created_at,
                vial_counts=counts_map.get(lot.id, VialCounts()),
                antibody_target=ab.target if ab else None,
                antibody_fluorochrome=ab.fluorochrome if ab else None,
                documents=lot.documents,
                has_qc_document=lot.id in qc_doc_lot_ids,
                storage_locations=locations,
                has_temp_storage=has_temp,
                is_split=is_split,
            )
        )

    return results


@router.post("/", response_model=LotOut)
def create_lot(
    body: LotCreate,
    lab_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Register a new lot of a reagent; its vials are received separately.

    The lot's expiry is required (or "no expiry printed" must be ticked). When it was
    scanned, the barcode's product details are saved to the shared catalog so the next lab
    scanning that product gets the fields filled in.
    """
    target_lab_id = current_user.lab_id
    if current_user.role == UserRole.SUPER_ADMIN and lab_id:
        target_lab_id = lab_id

    ab = (
        db.query(Antibody)
        .filter(Antibody.id == body.antibody_id, Antibody.lab_id == target_lab_id)
        .first()
    )
    if not ab:
        raise HTTPException(status_code=404, detail="Antibody not found")
    require_expiration_date(body.expiration_date, body.no_expiration_date)

    # Create the lot (exclude barcode metadata fields from model_dump)
    lot_data = body.model_dump(exclude={
        "no_expiration_date", "barcode_format", "barcode_gtin", "barcode_vendor", "barcode_catalog_number",
    })
    lot = Lot(lab_id=target_lab_id, **lot_data)
    db.add(lot)
    db.flush()

    # Update shared vendor catalog based on barcode format
    if body.barcode_format == "gs1" and body.barcode_gtin:
        # GS1 barcodes: use GTIN as the unique key
        update_shared_catalog_from_gtin(
            db=db,
            gtin=body.barcode_gtin,
            antibody=ab,
            lab_id=target_lab_id,
            vendor=body.barcode_vendor,
            catalog_number=body.barcode_catalog_number,
        )
    elif body.barcode_format == "sysmex" and body.barcode_catalog_number:
        # Sysmex barcodes: use catalog_number as the unique key
        update_shared_catalog_from_catalog_number(
            db=db,
            catalog_number=body.barcode_catalog_number,
            antibody=ab,
            lab_id=target_lab_id,
            vendor=body.barcode_vendor,
        )

    log_audit(
        db,
        lab_id=target_lab_id,
        user_id=current_user.id,
        action="lot.created",
        entity_type="lot",
        entity_id=lot.id,
        after_state=snapshot_lot(lot),
        note=received_expiry_note(body.expiration_date, body.no_expiration_date),
    )

    db.commit()
    db.refresh(lot)
    return lot


@router.patch("/{lot_id}", response_model=LotOut)
def update_lot(
    lot_id: UUID,
    body: LotUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Edit a lot's number, vendor barcode or expiration date.

    Once a lot has passed QC, its lot number and expiration date are what
    the approval was for, so only a supervisor or admin may change them, and
    must give a reason, which goes in the audit note. Before approval anyone
    who can receive may correct them.
    """
    q = db.query(Lot).filter(Lot.id == lot_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(Lot.lab_id == current_user.lab_id)
    lot = q.first()
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")

    changes_approved_identity = lot.qc_status == QCStatus.APPROVED and (
        (body.lot_number is not None and body.lot_number != lot.lot_number)
        or (body.expiration_date is not None and body.expiration_date != lot.expiration_date)
    )
    reason = (body.reason or "").strip() or None
    if changes_approved_identity:
        if current_user.role == UserRole.TECH:
            raise HTTPException(
                status_code=403,
                detail="This lot has passed QC. Ask a supervisor to change its lot number or expiration date.",
            )
        if not reason:
            raise HTTPException(
                status_code=400,
                detail="Give a reason for changing the lot number or expiration date of a lot that has passed QC.",
            )

    before = snapshot_lot(lot)
    old_expiration = lot.expiration_date

    if body.lot_number is not None:
        lot.lot_number = body.lot_number
    if body.vendor_barcode is not None:
        lot.vendor_barcode = body.vendor_barcode or None
    if body.expiration_date is not None:
        if body.expiration_date != lot.expiration_date:
            lot.expiry_alert_sent_at = None  # report the new date in the next expiry digest
        lot.expiration_date = body.expiration_date

    log_audit(
        db,
        lab_id=lot.lab_id,
        user_id=current_user.id,
        action="lot.update",
        entity_type="lot",
        entity_id=lot.id,
        before_state=before,
        after_state=snapshot_lot(lot),
        note=reason,
    )

    db.commit()
    db.refresh(lot)
    # An earlier expiration date can put the lot out of date today, which lowers usable stock.
    if lot.expiration_date != old_expiration:
        _flag_low_stock(db, current_user, lot, background_tasks)
    return lot


@router.patch("/{lot_id}/qc", response_model=LotOut)
def update_qc_status(
    lot_id: UUID,
    body: LotUpdateQC,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)),
):
    """Set a lot's QC status and record who approved it.

    Failing a lot needs a reason, which goes into the audit note along with
    any note given for an approval. When the lab has the ``qc_doc_required``
    setting, approval is refused with 409 until a QC document is attached
    to the lot.
    """
    q = db.query(Lot).filter(Lot.id == lot_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(Lot.lab_id == current_user.lab_id)
    lot = q.first()
    
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")

    note = (body.note or "").strip() or None
    if body.qc_status == QCStatus.FAILED and not note:
        raise HTTPException(status_code=400, detail="Give a reason for failing this lot's QC.")

    before = snapshot_lot(lot)

    # Enforce QC document requirement if lab has the setting enabled
    if body.qc_status == QCStatus.APPROVED:
        lab = db.get(Lab, lot.lab_id)
        if lab and (lab.settings or {}).get("qc_doc_required", False):
            has_qc_doc = db.query(LotDocument.id).filter(
                LotDocument.lot_id == lot_id,
                LotDocument.is_qc_document.is_(True),
            ).first() is not None
            if not has_qc_doc:
                raise HTTPException(
                    status_code=409,
                    detail="A QC document must be uploaded before this lot can be approved. Your lab requires QC documentation for lot approval.",
                )

    lot.qc_status = body.qc_status
    if body.qc_status == QCStatus.APPROVED:
        lot.qc_approved_by = current_user.id
        lot.qc_approved_at = datetime.now(timezone.utc)
    else:
        lot.qc_approved_by = None
        lot.qc_approved_at = None
    if body.qc_status == QCStatus.PENDING:
        lot.qc_alert_sent_at = None  # back in the queue, so list it in the next QC digest

    log_audit(
        db,
        lab_id=lot.lab_id,
        user_id=current_user.id,
        action=f"lot.qc_{body.qc_status.value}",
        entity_type="lot",
        entity_id=lot.id,
        before_state=before,
        after_state=snapshot_lot(lot),
        note=note,
    )

    db.commit()
    if body.qc_status == QCStatus.FAILED:
        _flag_low_stock(db, current_user, lot, background_tasks)
    db.refresh(lot)
    return lot


@router.post("/{lot_id}/deplete-all", response_model=list[VialOut])
def deplete_all_vials(
    lot_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(
        UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH
    )),
):
    """Deplete every opened vial in the lot. Sealed vials are left alone."""
    return deplete_all_opened(db, lot_id=lot_id, user=current_user)


@router.post("/{lot_id}/deplete-all-lot", response_model=list[VialOut])
def deplete_entire_lot(
    lot_id: UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(
        UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR
    )),
):
    """Deplete every sealed and opened vial in the lot."""
    vials = deplete_all_lot(db, lot_id=lot_id, user=current_user)
    _flag_low_stock(db, current_user, db.get(Lot, lot_id), background_tasks)
    return vials


@router.patch("/{lot_id}/archive", response_model=LotOut)
def archive_lot(
    lot_id: UUID,
    background_tasks: BackgroundTasks,
    body: LotArchiveRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(
        UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR
    )),
):
    """Toggle a lot between archived and active.

    Archiving takes the lot's vials out of their storage cells and moves
    its documents to the cold storage class. Unarchiving moves the
    documents back to hot but doesn't put vials back in cells.
    """
    q = db.query(Lot).filter(Lot.id == lot_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(Lot.lab_id == current_user.lab_id)
    lot = q.first()
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")

    before = snapshot_lot(lot)
    lot.is_archived = not lot.is_archived
    if lot.is_archived:
        lot.archive_note = body.note if body else None
        # Vacate storage cells so archived-lot vials don't block new placements
        db.query(Vial).filter(Vial.lot_id == lot.id, Vial.location_cell_id.isnot(None)).update(
            {Vial.location_cell_id: None}, synchronize_session="fetch"
        )
    else:
        lot.archive_note = None

    log_audit(
        db,
        lab_id=lot.lab_id,
        user_id=current_user.id,
        action="lot.archived" if lot.is_archived else "lot.unarchived",
        entity_type="lot",
        entity_id=lot.id,
        before_state=before,
        after_state=snapshot_lot(lot),
        note=body.note if body else None,
    )

    # Transition document storage class
    if object_storage.enabled:
        new_class = "cold" if lot.is_archived else "hot"
        for doc in lot.documents:
            if not doc.file_path.startswith("uploads"):
                try:
                    object_storage.update_tags(doc.file_path, {
                        "storage-class": new_class,
                        "lab-active": "true",
                    })
                except Exception:
                    pass
            doc.storage_class = new_class

    db.commit()
    if lot.is_archived:
        _flag_low_stock(db, current_user, lot, background_tasks)
    db.refresh(lot)
    return lot


@router.get("/{lot_id}", response_model=LotOut)
def get_lot(
    lot_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One lot from the user's lab."""
    q = db.query(Lot).filter(Lot.id == lot_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(Lot.lab_id == current_user.lab_id)

    lot = q.first()
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")
    return lot
