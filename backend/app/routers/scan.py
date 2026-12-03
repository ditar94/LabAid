from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import (
    Antibody, CocktailLot, CocktailLotSource, CocktailLotStatus, CocktailRecipe,
    CocktailRecipeComponent, Lot, QCStatus, StorageCell, StorageUnit, User, UserRole,
    Vial, VialStatus,
)
from app.routers.storage import build_grid_cells
from sqlalchemy import func as sa_func
from sqlalchemy import or_

from app.schemas.schemas import (
    CocktailLotSourceOut,
    CocktailLotWithDetails,
    CocktailRecipeOut,
    GUDIDDevice,
    OlderCocktailLotSummary,
    OlderLotSummary,
    ScanEnrichRequest,
    ScanEnrichResult,
    ScanLookupRequest,
    ScanLookupResult,
    StorageGridOut,
)
from app.services.barcode_parser import parse_sysmex_barcode
from app.services.gs1_parser import GS, extract_fields, normalize_barcode, parse_gs1
from app.services.gudid_client import lookup_gudid, search_gudid_by_catalog
from app.services.vendor_catalog_service import get_fluorochrome_variations, lookup_vendor_catalog
from app.services.vendor_catalog_names import get_vendor_suggestion, normalize_vendor
from app.services.product_name_parser import parse_product_fields
from app.services.sysmex_catalog import lookup_sysmex_catalog
from app.services.fluorochrome_catalog import normalize_fluorochrome

router = APIRouter(prefix="/api/scan", tags=["scan"])


def _build_cocktail_scan_result(
    db: Session,
    cocktail_lot: CocktailLot,
    older_cocktail_lots: list[OlderCocktailLotSummary] | None = None,
) -> ScanLookupResult:
    """Build a full ScanLookupResult for a matched cocktail lot."""
    recipe = db.query(CocktailRecipe).filter(CocktailRecipe.id == cocktail_lot.recipe_id).first()
    sources = db.query(CocktailLotSource).filter(CocktailLotSource.cocktail_lot_id == cocktail_lot.id).all()

    # Resolve source details -- load ALL recipe components (for recipe_out enrichment too)
    components = db.query(CocktailRecipeComponent).filter(
        CocktailRecipeComponent.recipe_id == cocktail_lot.recipe_id
    ).order_by(CocktailRecipeComponent.ordinal).all()
    comp_map = {c.id: c for c in components}
    source_lot_ids = [s.source_lot_id for s in sources]
    source_lots = {sl.id: sl for sl in db.query(Lot).filter(Lot.id.in_(source_lot_ids)).all()} if source_lot_ids else {}
    ab_ids = {c.antibody_id for c in components if c.antibody_id}
    abs_map = {a.id: a for a in db.query(Antibody).filter(Antibody.id.in_(ab_ids)).all()} if ab_ids else {}

    resolved_sources = []
    for s in sources:
        comp = comp_map.get(s.component_id)
        src_lot = source_lots.get(s.source_lot_id)
        ab = abs_map.get(comp.antibody_id) if comp and comp.antibody_id else None
        resolved_sources.append(CocktailLotSourceOut(
            id=s.id,
            component_id=s.component_id,
            source_lot_id=s.source_lot_id,
            source_lot_number=src_lot.lot_number if src_lot else None,
            antibody_target=ab.target if ab else None,
            antibody_fluorochrome=ab.fluorochrome if ab else None,
        ))

    # Build enriched cocktail lot details
    cl_details = CocktailLotWithDetails.model_validate(cocktail_lot, from_attributes=True)
    cl_details.recipe_name = recipe.name if recipe else None
    cl_details.sources = resolved_sources

    # Resolve storage location
    if cocktail_lot.location_cell_id:
        cell = db.query(StorageCell).filter(StorageCell.id == cocktail_lot.location_cell_id).first()
        if cell:
            unit = db.query(StorageUnit).filter(StorageUnit.id == cell.storage_unit_id).first()
            cl_details.storage_unit_name = unit.name if unit else None
            cl_details.storage_cell_label = cell.label

    # Resolve created_by name
    if cocktail_lot.created_by:
        creator = db.query(User.full_name).filter(User.id == cocktail_lot.created_by).first()
        cl_details.created_by_name = creator.full_name if creator else None

    # Build recipe out with enriched components
    recipe_out = None
    if recipe:
        recipe_out = CocktailRecipeOut.model_validate(recipe, from_attributes=True)
        for comp_out in recipe_out.components:
            if comp_out.antibody_id:
                ab = abs_map.get(comp_out.antibody_id)
                if ab:
                    comp_out.antibody_target = ab.target
                    comp_out.antibody_fluorochrome = ab.fluorochrome
            else:
                comp_out.antibody_target = comp_out.free_text_name

    return ScanLookupResult(
        is_cocktail=True,
        cocktail_lot=cl_details,
        cocktail_recipe=recipe_out,
        older_cocktail_lots=older_cocktail_lots or [],
        vials=[],
        opened_vials=[],
        storage_grids=[],
        qc_warning=None,
    )


def _label_key(barcode: str) -> str:
    """A GS1 label with the scanner prefix and every GS separator removed."""
    return normalize_barcode(barcode).replace(GS, "")


def _find_lot_by_gs1_label(db: Session, lab_id: UUID, barcode: str) -> Lot | None:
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


@router.post("/lookup", response_model=ScanLookupResult)
def scan_lookup(
    body: ScanLookupRequest,
    lab_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """
    Core workflow: scan a vendor barcode, find the lot, its vials, and their
    storage locations. Returns grid data with highlighted cells.
    """
    if current_user.role == UserRole.SUPER_ADMIN:
        target_lab_id = lab_id
        if not target_lab_id:
            raise HTTPException(status_code=400, detail="lab_id is required for super admin scan")
    else:
        target_lab_id = current_user.lab_id

    q = db.query(Lot).filter(Lot.vendor_barcode == body.barcode)
    if target_lab_id:
        q = q.filter(Lot.lab_id == target_lab_id)
    lot = q.first()

    # Fallback: try matching by lot_number if no vendor_barcode match
    if not lot:
        q2 = db.query(Lot).filter(Lot.lot_number == body.barcode)
        if target_lab_id:
            q2 = q2.filter(Lot.lab_id == target_lab_id)
        lot = q2.first()

    if not lot and target_lab_id:
        lot = _find_lot_by_gs1_label(db, target_lab_id, body.barcode)

    if not lot:
        # Try cocktail lot lookup before returning 404
        cl_q = db.query(CocktailLot).filter(CocktailLot.vendor_barcode == body.barcode)
        if target_lab_id:
            cl_q = cl_q.filter(CocktailLot.lab_id == target_lab_id)
        cocktail_lot = cl_q.first()
        if not cocktail_lot:
            cl_q2 = db.query(CocktailLot).filter(CocktailLot.lot_number == body.barcode)
            if target_lab_id:
                cl_q2 = cl_q2.filter(CocktailLot.lab_id == target_lab_id)
            cocktail_lot = cl_q2.first()

        if cocktail_lot:
            return _build_cocktail_scan_result(db, cocktail_lot)

        # Fallback: search CocktailRecipe by name (case-insensitive)
        recipe_match = db.query(CocktailRecipe).filter(
            CocktailRecipe.name.ilike(body.barcode.strip()),
        )
        if target_lab_id:
            recipe_match = recipe_match.filter(CocktailRecipe.lab_id == target_lab_id)
        recipe_match = recipe_match.first()

        if recipe_match:
            # Find all active (non-archived) cocktail lots, ordered FEFO
            active_lots = db.query(CocktailLot).filter(
                CocktailLot.recipe_id == recipe_match.id,
                CocktailLot.is_archived.is_(False),
                CocktailLot.status == CocktailLotStatus.ACTIVE,
            ).order_by(
                CocktailLot.expiration_date.asc(),
                CocktailLot.created_at.asc(),
            ).all()

            if active_lots:
                recent_lot = active_lots[0]  # FEFO: earliest expiration first
                older = [
                    OlderCocktailLotSummary(
                        id=ol.id,
                        lot_number=ol.lot_number,
                        preparation_date=ol.preparation_date,
                        expiration_date=ol.expiration_date,
                        qc_status=ol.qc_status.value if ol.qc_status else "",
                        renewal_count=ol.renewal_count,
                        test_count=ol.test_count,
                    )
                    for ol in active_lots[1:]
                ]
                return _build_cocktail_scan_result(db, recent_lot, older_cocktail_lots=older)

            # No active lots — return recipe info only
            components = db.query(CocktailRecipeComponent).filter(
                CocktailRecipeComponent.recipe_id == recipe_match.id
            ).order_by(CocktailRecipeComponent.ordinal).all()
            ab_ids = {c.antibody_id for c in components if c.antibody_id}
            abs_map = {a.id: a for a in db.query(Antibody).filter(Antibody.id.in_(ab_ids)).all()} if ab_ids else {}

            recipe_out = CocktailRecipeOut.model_validate(recipe_match, from_attributes=True)
            for comp_out in recipe_out.components:
                if comp_out.antibody_id:
                    ab = abs_map.get(comp_out.antibody_id)
                    if ab:
                        comp_out.antibody_target = ab.target
                        comp_out.antibody_fluorochrome = ab.fluorochrome
                else:
                    comp_out.antibody_target = comp_out.free_text_name

            return ScanLookupResult(
                is_cocktail=True,
                cocktail_lot=None,
                cocktail_recipe=recipe_out,
                vials=[],
                opened_vials=[],
                storage_grids=[],
                qc_warning=None,
            )

        raise HTTPException(status_code=404, detail="No lot found for this barcode")

    antibody = db.query(Antibody).filter(Antibody.id == lot.antibody_id).first()

    # Get all sealed vials for this lot (the ones that can be opened)
    vials = (
        db.query(Vial)
        .filter(
            Vial.lot_id == lot.id,
            Vial.status == VialStatus.SEALED,
        )
        .all()
    )

    # Get all opened vials for this lot (for deplete / return-to-storage)
    opened_vials = (
        db.query(Vial)
        .filter(
            Vial.lot_id == lot.id,
            Vial.status == VialStatus.OPENED,
        )
        .all()
    )

    # Find all storage grids containing vials from this lot
    storage_grids: list[StorageGridOut] = []

    # Collect cell IDs from both sealed and opened vials
    all_vial_cell_ids = [v.location_cell_id for v in vials + opened_vials if v.location_cell_id]

    if all_vial_cell_ids:
        # Get all unique storage unit IDs that contain vials from this lot
        cells_with_vials = (
            db.query(StorageCell)
            .filter(StorageCell.id.in_(all_vial_cell_ids))
            .all()
        )
        unit_ids = list(set(c.storage_unit_id for c in cells_with_vials))

        # Batch-load all storage units and their cells in 2 queries (not N+1)
        units = db.query(StorageUnit).filter(StorageUnit.id.in_(unit_ids)).all()
        all_cells = (
            db.query(StorageCell)
            .filter(StorageCell.storage_unit_id.in_(unit_ids))
            .order_by(StorageCell.storage_unit_id, StorageCell.row, StorageCell.col)
            .all()
        )
        cells_by_unit: dict[UUID, list[StorageCell]] = {u.id: [] for u in units}
        for cell in all_cells:
            cells_by_unit[cell.storage_unit_id].append(cell)
        for unit in units:
            storage_grids.append(StorageGridOut(
                unit=unit,
                cells=build_grid_cells(db, cells_by_unit.get(unit.id, [])),
            ))

    # QC warning
    qc_warning = None
    if lot.qc_status == QCStatus.FAILED:
        qc_warning = "This lot failed QC and can't be used."
    elif lot.qc_status != QCStatus.APPROVED:
        qc_warning = f"WARNING: Lot QC status is '{lot.qc_status.value}'. Lot must be approved before opening vials."

    # Use-first lots: same antibody, non-archived, with sealed vials, that should
    # be consumed before this lot (sorted by expiration date — FEFO, matching
    # the inventory page's "Current"/"New" badge logic). Failed and expired
    # lots are left out, so nobody is told to use a lot they shouldn't.
    older_lot_summaries: list[OlderLotSummary] = []
    sibling_lot_rows = (
        db.query(Lot)
        .filter(
            Lot.antibody_id == lot.antibody_id,
            Lot.lab_id == lot.lab_id,
            Lot.id != lot.id,
            Lot.is_archived == False,  # noqa: E712
            Lot.qc_status != QCStatus.FAILED,
            or_(Lot.expiration_date.is_(None), Lot.expiration_date >= date.today()),
        )
        .all()
    )

    # Batch: sealed counts per sibling lot
    sibling_ids = [sl.id for sl in sibling_lot_rows]
    sealed_counts: dict = {}
    if sibling_ids:
        sealed_counts = dict(
            db.query(Vial.lot_id, sa_func.count(Vial.id))
            .filter(Vial.lot_id.in_(sibling_ids), Vial.status == VialStatus.SEALED)
            .group_by(Vial.lot_id)
            .all()
        )

    # Filter to only lots with sealed vials, then sort by expiration (FEFO)
    siblings_with_sealed = [sl for sl in sibling_lot_rows if sealed_counts.get(sl.id, 0) > 0]

    def _exp_sort_key(l: Lot):
        """Sort: lots WITH expiration first (ascending), then lots WITHOUT."""
        return (l.expiration_date is None, l.expiration_date or "")

    siblings_with_sealed.sort(key=_exp_sort_key)

    # Determine use-first lots: siblings that sort before this lot
    scanned_lot_key = _exp_sort_key(lot)
    scanned_has_sealed = len(vials) > 0
    use_first_lots = [
        sl for sl in siblings_with_sealed
        if _exp_sort_key(sl) < scanned_lot_key
        or (_exp_sort_key(sl) == scanned_lot_key and sl.created_at < lot.created_at)
    ]

    if use_first_lots:
        use_first_ids = [sl.id for sl in use_first_lots]

        # Batch: storage summary
        storage_summaries: dict[UUID, str] = {}
        unit_counts_rows = (
            db.query(Vial.lot_id, StorageUnit.name, sa_func.count(Vial.id))
            .join(StorageCell, Vial.location_cell_id == StorageCell.id)
            .join(StorageUnit, StorageCell.storage_unit_id == StorageUnit.id)
            .filter(
                Vial.lot_id.in_(use_first_ids),
                Vial.status == VialStatus.SEALED,
                Vial.location_cell_id.isnot(None),
            )
            .group_by(Vial.lot_id, StorageUnit.name)
            .all()
        )
        for lot_id_val, unit_name, count in unit_counts_rows:
            parts = storage_summaries.get(lot_id_val, [])
            if isinstance(parts, str):
                parts = []
            parts.append(f"{count} in {unit_name}")
            storage_summaries[lot_id_val] = parts

        for use_first in use_first_lots:
            parts = storage_summaries.get(use_first.id, [])
            summary = ", ".join(parts) if isinstance(parts, list) and parts else "not stored"
            older_lot_summaries.append(
                OlderLotSummary(
                    id=use_first.id,
                    lot_number=use_first.lot_number,
                    vendor_barcode=use_first.vendor_barcode,
                    created_at=use_first.created_at,
                    sealed_count=sealed_counts[use_first.id],
                    storage_summary=summary,
                )
            )

    # Determine if this is the "current" lot (soonest-expiring with sealed vials)
    is_current = False
    if not older_lot_summaries and scanned_has_sealed:
        # No use-first lots exist; check if any later-expiring siblings exist
        later_siblings = [
            sl for sl in siblings_with_sealed
            if _exp_sort_key(sl) > scanned_lot_key
            or (_exp_sort_key(sl) == scanned_lot_key and sl.created_at > lot.created_at)
        ]
        if later_siblings:
            is_current = True

    return ScanLookupResult(
        lot=lot,
        antibody=antibody,
        vials=vials,
        opened_vials=opened_vials,
        storage_grids=storage_grids,
        qc_warning=qc_warning,
        older_lots=older_lot_summaries,
        is_current_lot=is_current,
    )


@router.post("/enrich", response_model=ScanEnrichResult)
async def scan_enrich(
    body: ScanEnrichRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """
    Parse barcode and enrich with product data from GUDID or shared catalog.

    Supports:
    - Sysmex QR codes (23-char format) with shared vendor catalog lookup
    - GS1 DataMatrix barcodes with AccessGUDID lookup

    Called when /scan/lookup returns 404 (unknown barcode) to auto-populate
    registration form fields.
    """
    warnings: list[str] = []
    barcode = body.barcode.strip()

    # ── Try Sysmex format first (fast regex check) ─────────────────────────
    sysmex = parse_sysmex_barcode(barcode)
    if sysmex:
        # Look up in shared vendor catalog by catalog_number
        catalog_entry = lookup_vendor_catalog(
            db,
            catalog_number=sysmex["catalog_number"],
        )

        if catalog_entry:
            # Get fluorochrome variations from other labs
            fluoro_variations = []
            if catalog_entry.fluorochrome_normalized:
                fluoro_variations = get_fluorochrome_variations(db, catalog_entry.fluorochrome_normalized)

            # Use catalog entry's designation if set, otherwise use barcode's designation
            # (IVD products in catalog should return "ivd" designation)
            designation = catalog_entry.designation or sysmex["designation"]

            return ScanEnrichResult(
                parsed=True,
                format="sysmex",
                catalog_number=sysmex["catalog_number"],
                lot_number=sysmex["lot_number"],
                expiration_date=sysmex["expiration_date"],
                suggested_designation=designation,
                vendor=catalog_entry.vendor,
                # RUO/ASR fields
                target=catalog_entry.target,
                fluorochrome=catalog_entry.fluorochrome,
                clone=catalog_entry.clone,
                target_normalized=catalog_entry.target_normalized,
                fluorochrome_normalized=catalog_entry.fluorochrome_normalized,
                # IVD field
                product_name=catalog_entry.product_name,
                # Confidence info for frontend
                catalog_use_count=catalog_entry.use_count,
                catalog_conflict_count=catalog_entry.conflict_count,
                from_shared_catalog=True,
                fluorochrome_variations=fluoro_variations,
                warnings=[],
            )
        else:
            # No shared catalog entry - check static Sysmex catalog first (instant)
            sysmex_product = lookup_sysmex_catalog(sysmex["catalog_number"])

            if sysmex_product:
                # Found in static Sysmex catalog
                return ScanEnrichResult(
                    parsed=True,
                    format="sysmex",
                    catalog_number=sysmex["catalog_number"],
                    lot_number=sysmex["lot_number"],
                    expiration_date=sysmex["expiration_date"],
                    suggested_designation=sysmex["designation"],
                    vendor=normalize_vendor(sysmex["vendor"]),
                    target=sysmex_product.target,
                    fluorochrome=normalize_fluorochrome(sysmex_product.fluorochrome),
                    clone=sysmex_product.clone,
                    catalog_use_count=0,
                    catalog_conflict_count=0,
                    from_shared_catalog=False,
                    warnings=["Product found in Sysmex catalog. Fields will be saved for future scans."],
                )

            # Not in static catalog - try GUDID search by catalog number
            gudid_results = await search_gudid_by_catalog(sysmex["catalog_number"])

            if gudid_results:
                # Found in GUDID - parse brand name AND description for target/fluorochrome
                # (BD puts info in description, others use brand name)
                device = gudid_results[0]
                parsed = parse_product_fields(
                    device.get("brand_name"),
                    device.get("description"),
                )
                # For Sysmex barcodes, use "SYSMEX" as vendor (they distribute products
                # from various manufacturers like EXBIO)
                vendor = normalize_vendor(sysmex["vendor"])

                if parsed.is_multitest:
                    # Multi-target panel - use product_name, suggest IVD designation
                    return ScanEnrichResult(
                        parsed=True,
                        format="sysmex",
                        catalog_number=sysmex["catalog_number"],
                        lot_number=sysmex["lot_number"],
                        expiration_date=sysmex["expiration_date"],
                        suggested_designation="IVD",
                        vendor=vendor,
                        target=None,
                        fluorochrome=None,
                        product_name=parsed.product_name,
                        gtin=device.get("gtin"),
                        catalog_use_count=0,
                        catalog_conflict_count=0,
                        from_shared_catalog=False,
                        warnings=["Multi-target panel detected. Product name preserved."],
                    )

                # Use description as product_name if brand_name is "N/A"
                brand = device.get("brand_name") or ""
                product_name = brand if brand.upper() not in ("N/A", "NA", "") else device.get("description")

                return ScanEnrichResult(
                    parsed=True,
                    format="sysmex",
                    catalog_number=sysmex["catalog_number"],
                    lot_number=sysmex["lot_number"],
                    expiration_date=sysmex["expiration_date"],
                    suggested_designation=sysmex["designation"],
                    vendor=vendor,
                    # Parsed from GUDID brand name or description
                    target=parsed.target,
                    fluorochrome=parsed.fluorochrome,
                    product_name=product_name,
                    # GTIN from GUDID (useful for future lookups)
                    gtin=device.get("gtin"),
                    catalog_use_count=0,
                    catalog_conflict_count=0,
                    from_shared_catalog=False,
                    warnings=["Product found in FDA database. Fields will be saved for future scans."],
                )
            else:
                # Not in GUDID either - return parsed data only
                return ScanEnrichResult(
                    parsed=True,
                    format="sysmex",
                    catalog_number=sysmex["catalog_number"],
                    lot_number=sysmex["lot_number"],
                    expiration_date=sysmex["expiration_date"],
                    suggested_designation=sysmex["designation"],
                    vendor=normalize_vendor(sysmex["vendor"]),
                    catalog_use_count=0,
                    catalog_conflict_count=0,
                    from_shared_catalog=False,
                    warnings=["Product not yet in community catalog or FDA database. Fields will be saved for future scans."],
                )

    # ── Try GS1 format ─────────────────────────────────────────────────────
    parsed = parse_gs1(barcode)
    if not parsed:
        return ScanEnrichResult(
            parsed=False,
            warnings=["Could not parse barcode format. Enter fields manually."],
        )

    fields = extract_fields(parsed)

    # Look up device info via AccessGUDID if we have a GTIN
    gudid_devices: list[GUDIDDevice] = []
    vendor: str | None = None
    catalog_number: str | None = fields["catalog_number"]

    gtin = fields["gtin"]
    if gtin:
        # First check shared catalog by GTIN
        catalog_entry = lookup_vendor_catalog(db, gtin=gtin)
        if catalog_entry:
            # Get fluorochrome variations from other labs
            fluoro_variations = []
            if catalog_entry.fluorochrome_normalized:
                fluoro_variations = get_fluorochrome_variations(db, catalog_entry.fluorochrome_normalized)

            return ScanEnrichResult(
                parsed=True,
                format="gs1",
                gtin=gtin,
                lot_number=fields["lot_number"],
                expiration_date=fields["expiration_date"],
                serial=fields["serial"],
                catalog_number=catalog_entry.catalog_number,
                vendor=catalog_entry.vendor,
                all_ais=fields["all_ais"],
                # RUO/ASR fields from catalog
                target=catalog_entry.target,
                fluorochrome=catalog_entry.fluorochrome,
                clone=catalog_entry.clone,
                target_normalized=catalog_entry.target_normalized,
                fluorochrome_normalized=catalog_entry.fluorochrome_normalized,
                # IVD field
                product_name=catalog_entry.product_name,
                suggested_designation=catalog_entry.designation,
                # Confidence info
                catalog_use_count=catalog_entry.use_count,
                catalog_conflict_count=catalog_entry.conflict_count,
                from_shared_catalog=True,
                fluorochrome_variations=fluoro_variations,
                gudid_devices=[],
                warnings=[],
            )

        # Not in shared catalog - try GUDID
        raw_devices = await lookup_gudid(gtin)
        gudid_devices = [GUDIDDevice(**d) for d in raw_devices]

        if not gudid_devices:
            warnings.append("No device found in FDA database for this GTIN.")
            warnings.append("Product not yet in community catalog. Fields will be saved for future scans.")
        elif len(gudid_devices) == 1:
            # Single match — auto-populate vendor and catalog (normalize vendor name)
            device = gudid_devices[0]
            vendor = normalize_vendor(device.company_name)
            if device.catalog_number:
                catalog_number = device.catalog_number
            warnings.append("Product not yet in community catalog. Fields will be saved for future scans.")
    else:
        warnings.append("No GTIN found in barcode; skipping FDA device lookup.")

    # Parse brand name AND description to extract target/fluorochrome
    # (BD puts info in description, others use brand name)
    parsed_target: str | None = None
    parsed_fluorochrome: str | None = None
    parsed_product_name: str | None = None
    suggested_designation: str | None = None

    if gudid_devices and len(gudid_devices) == 1:
        device = gudid_devices[0]
        parsed = parse_product_fields(device.brand_name, device.description)

        if parsed.is_multitest:
            # Multi-target panel (e.g., "Multitest CD3/CD16+CD56/CD45/CD19")
            # Don't try to extract individual target/fluorochrome
            parsed_product_name = parsed.product_name
            suggested_designation = "IVD"
        else:
            parsed_target = parsed.target
            parsed_fluorochrome = parsed.fluorochrome

    # Get vendor suggestion if vendor doesn't match catalog exactly
    vendor_suggestion = get_vendor_suggestion(vendor) if vendor else None

    return ScanEnrichResult(
        parsed=True,
        format="gs1",
        gtin=gtin,
        lot_number=fields["lot_number"],
        expiration_date=fields["expiration_date"],
        serial=fields["serial"],
        catalog_number=catalog_number,
        vendor=vendor,
        all_ais=fields["all_ais"],
        gudid_devices=gudid_devices,
        suggested_designation=suggested_designation,
        # Parsed from GUDID brand name or description
        target=parsed_target,
        fluorochrome=parsed_fluorochrome,
        product_name=parsed_product_name,
        catalog_use_count=0,
        catalog_conflict_count=0,
        from_shared_catalog=False,
        vendor_suggestion=vendor_suggestion,
        warnings=warnings,
    )
