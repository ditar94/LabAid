"""Audit trail: writing audit log entries and rendering them for display.

The audit log is append-only. A database trigger (``audit_log_immutable``)
rejects updates and deletes, including when a lab deletes its data, because
labs rely on the log as a compliance record of who changed what and when.
The only exception is resetting a demo lab, which goes through the
``wipe_demo_audit_logs`` database function. Every service that changes data calls
``log_audit()`` with before and after snapshots built by the ``snapshot_*``
helpers at the bottom of this module.
"""

import json
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.models import AuditLog, User, UserRole
from app.services.labels import antibody_label


def is_support(user) -> bool:
    """Check if the current action is being performed by an impersonating super admin."""
    return getattr(user, "_is_impersonating", False)


def _is_super_admin_outside_own_lab(db: Session, user_id: UUID, lab_id: UUID) -> bool:
    """Whether ``user_id`` is a super admin acting in a lab that isn't theirs.

    Reads the stored user row. During impersonation the request's user object
    is detached with the impersonated ``lab_id``, so the row still holds the
    super admin's real lab. No autoflush, so the lookup can't flush a caller's
    half-built changes early.
    """
    with db.no_autoflush:
        actor = db.get(User, user_id)
    return actor is not None and actor.role == UserRole.SUPER_ADMIN and actor.lab_id != lab_id


def log_audit(
    db: Session,
    *,
    lab_id: UUID,
    user_id: UUID,
    action: str,
    entity_type: str,
    entity_id: UUID,
    before_state: dict | None = None,
    after_state: dict | None = None,
    note: str | None = None,
    is_support_action: bool = False,
) -> AuditLog:
    """Add an audit entry to the session. The caller commits it with its own change.

    ``before_state`` and ``after_state`` are snapshot dicts, stored as JSON.
    An entry by a super admin in a lab other than their own is always marked
    as support activity, so a caller that forgets ``is_support_action``
    can't make a support change look like the lab's own.
    """
    if not is_support_action:
        is_support_action = _is_super_admin_outside_own_lab(db, user_id, lab_id)
    entry = AuditLog(
        lab_id=lab_id,
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_state=json.dumps(before_state, default=str) if before_state else None,
        after_state=json.dumps(after_state, default=str) if after_state else None,
        note=note,
        is_support_action=is_support_action,
    )
    db.add(entry)
    return entry


def batch_resolve_audit_logs(
    db: "Session", logs: list
) -> tuple[dict["UUID", str], dict["UUID", dict]]:
    """Batch-resolve entity labels and lineage for a list of audit log rows.

    Audit rows store only an entity type and id. To show a readable label
    (such as "Lot 12345" instead of a UUID) and to filter the log by antibody
    or lot, this loads every referenced entity with one query per type rather
    than one per row. Most entities that no longer exist are left out of
    both maps, so callers must handle missing keys. Deleted lot documents
    are the exception: their lot is recovered from the ``lot_id`` stored in
    the entry's before or after state.

    Returns (labels_map, lineage_map) keyed by entity_id. The lineage maps an
    entity to its parent ids (lot_id, antibody_id, cocktail_recipe_id,
    cocktail_lot_id).
    """
    from app.models.models import (
        Antibody,
        CocktailLot,
        CocktailLotDocument,
        CocktailRecipe,
        Fluorochrome,
        Lab,
        Lot,
        LotDocument,
        ReagentOrder,
        StorageCell,
        StorageUnit,
        Supply,
        User,
        Vial,
    )

    # Group entity IDs by type
    ids_by_type: dict[str, set] = {}
    for log in logs:
        ids_by_type.setdefault(log.entity_type, set()).add(log.entity_id)

    labels: dict = {}
    lineage: dict = {}

    # ── Bulk-load each entity type ──

    ab_ids = ids_by_type.get("antibody", set())
    ab_map: dict = {}
    if ab_ids:
        rows = db.query(Antibody).filter(Antibody.id.in_(ab_ids)).all()
        ab_map = {a.id: a for a in rows}
        for a in rows:
            labels[a.id] = antibody_label(a)
            lineage[a.id] = {"lot_id": None, "antibody_id": a.id}

    lot_ids_direct = ids_by_type.get("lot", set())
    lot_map: dict = {}
    if lot_ids_direct:
        rows = db.query(Lot).filter(Lot.id.in_(lot_ids_direct)).all()
        lot_map = {l.id: l for l in rows}
        lot_ab_ids = {l.antibody_id for l in rows if l.antibody_id} - set(ab_map.keys())
        if lot_ab_ids:
            extra = db.query(Antibody).filter(Antibody.id.in_(lot_ab_ids)).all()
            ab_map.update({a.id: a for a in extra})
        for l in rows:
            ab = ab_map.get(l.antibody_id) if l.antibody_id else None
            if ab:
                labels[l.id] = f"{antibody_label(ab)} — Lot {l.lot_number}"
            else:
                labels[l.id] = f"Lot {l.lot_number}"
            lineage[l.id] = {"lot_id": l.id, "antibody_id": l.antibody_id}

    vial_ids = ids_by_type.get("vial", set())
    if vial_ids:
        vials = db.query(Vial).filter(Vial.id.in_(vial_ids)).all()
        vial_lot_ids = {v.lot_id for v in vials} - set(lot_map.keys())
        if vial_lot_ids:
            extra = db.query(Lot).filter(Lot.id.in_(vial_lot_ids)).all()
            lot_map.update({l.id: l for l in extra})
        extra_ab_ids = {lot_map[v.lot_id].antibody_id for v in vials if v.lot_id in lot_map and lot_map[v.lot_id].antibody_id} - set(ab_map.keys())
        if extra_ab_ids:
            extra = db.query(Antibody).filter(Antibody.id.in_(extra_ab_ids)).all()
            ab_map.update({a.id: a for a in extra})
        cell_ids = [v.location_cell_id for v in vials if v.location_cell_id]
        cell_map: dict = {}
        unit_map: dict = {}
        if cell_ids:
            cells = db.query(StorageCell).filter(StorageCell.id.in_(cell_ids)).all()
            cell_map = {c.id: c for c in cells}
            unit_ids = list({c.storage_unit_id for c in cells})
            if unit_ids:
                units = db.query(StorageUnit).filter(StorageUnit.id.in_(unit_ids)).all()
                unit_map = {u.id: u for u in units}

        for v in vials:
            lot = lot_map.get(v.lot_id)
            ab = ab_map.get(lot.antibody_id) if lot and lot.antibody_id else None
            if ab:
                label = f"{antibody_label(ab)} (Lot {lot.lot_number})"
            elif lot:
                label = f"Vial ({lot.lot_number})"
            else:
                label = "Vial"
            if v.location_cell_id and v.location_cell_id in cell_map:
                cell = cell_map[v.location_cell_id]
                unit = unit_map.get(cell.storage_unit_id)
                cell_label = cell.label or f"R{cell.row + 1}C{cell.col + 1}"
                if unit:
                    label += f" @ {unit.name} [{cell_label}]"
                else:
                    label += f" [{cell_label}]"
            labels[v.id] = label
            lineage[v.id] = {"lot_id": v.lot_id, "antibody_id": lot.antibody_id if lot else None}

    fluoro_ids = ids_by_type.get("fluorochrome", set())
    if fluoro_ids:
        rows = db.query(Fluorochrome).filter(Fluorochrome.id.in_(fluoro_ids)).all()
        for f in rows:
            labels[f.id] = f.name
            lineage[f.id] = {"lot_id": None, "antibody_id": None}

    user_entity_ids = ids_by_type.get("user", set())
    if user_entity_ids:
        rows = db.query(User).filter(User.id.in_(user_entity_ids)).all()
        for u in rows:
            labels[u.id] = u.full_name
            lineage[u.id] = {"lot_id": None, "antibody_id": None}

    lab_ids = ids_by_type.get("lab", set())
    if lab_ids:
        rows = db.query(Lab).filter(Lab.id.in_(lab_ids)).all()
        for lb in rows:
            labels[lb.id] = lb.name
            lineage[lb.id] = {"lot_id": None, "antibody_id": None}

    su_ids = ids_by_type.get("storage_unit", set())
    if su_ids:
        rows = db.query(StorageUnit).filter(StorageUnit.id.in_(su_ids)).all()
        for su in rows:
            labels[su.id] = su.name
            lineage[su.id] = {"lot_id": None, "antibody_id": None}

    doc_ids = ids_by_type.get("document", set()) | ids_by_type.get("lot_document", set())
    if doc_ids:
        docs = db.query(LotDocument).filter(LotDocument.id.in_(doc_ids)).all()
        doc_lot_ids = {d.lot_id for d in docs} - set(lot_map.keys())
        if doc_lot_ids:
            extra = db.query(Lot).filter(Lot.id.in_(doc_lot_ids)).all()
            lot_map.update({l.id: l for l in extra})
        doc_ab_ids = {lot_map[d.lot_id].antibody_id for d in docs if d.lot_id in lot_map and lot_map[d.lot_id].antibody_id} - set(ab_map.keys())
        if doc_ab_ids:
            extra = db.query(Antibody).filter(Antibody.id.in_(doc_ab_ids)).all()
            ab_map.update({a.id: a for a in extra})

        found_doc_ids = set()
        for d in docs:
            lot = lot_map.get(d.lot_id)
            ab = ab_map.get(lot.antibody_id) if lot and lot.antibody_id else None
            if ab and lot:
                labels[d.id] = f"{antibody_label(ab)} — Lot {lot.lot_number}"
            elif lot:
                labels[d.id] = f"Lot {lot.lot_number}"
            else:
                labels[d.id] = d.file_name
            lineage[d.id] = {"lot_id": d.lot_id, "antibody_id": lot.antibody_id if lot else None}
            found_doc_ids.add(d.id)

        # Fallback for deleted documents: parse state JSON from audit log entries
        missing_doc_ids = doc_ids - found_doc_ids
        if missing_doc_ids:
            for log in logs:
                if log.entity_id not in missing_doc_ids:
                    continue
                if log.entity_id in labels:
                    continue
                state_lot_id = None
                for state_json in (log.before_state, log.after_state):
                    if not state_json:
                        continue
                    try:
                        state = json.loads(state_json) if isinstance(state_json, str) else state_json
                        if not state_lot_id and state.get("lot_id"):
                            from uuid import UUID as _UUID
                            state_lot_id = _UUID(state["lot_id"]) if isinstance(state["lot_id"], str) else state["lot_id"]
                    except (json.JSONDecodeError, ValueError, TypeError):
                        continue
                if state_lot_id:
                    if state_lot_id not in lot_map:
                        lot_obj = db.query(Lot).filter(Lot.id == state_lot_id).first()
                        if lot_obj:
                            lot_map[state_lot_id] = lot_obj
                    lot = lot_map.get(state_lot_id)
                    if lot and lot.antibody_id:
                        if lot.antibody_id not in ab_map:
                            ab_obj = db.query(Antibody).filter(Antibody.id == lot.antibody_id).first()
                            if ab_obj:
                                ab_map[lot.antibody_id] = ab_obj
                        ab = ab_map.get(lot.antibody_id)
                        if ab:
                            labels[log.entity_id] = f"{antibody_label(ab)} — Lot {lot.lot_number}"
                        else:
                            labels[log.entity_id] = f"Lot {lot.lot_number}"
                    elif lot:
                        labels[log.entity_id] = f"Lot {lot.lot_number}"
                    lineage[log.entity_id] = {"lot_id": state_lot_id, "antibody_id": lot.antibody_id if lot else None}
                else:
                    lineage[log.entity_id] = {"lot_id": None, "antibody_id": None}

    # ── Orders and supplies ──
    supply_entity_ids = ids_by_type.get("supply", set())
    order_ids = ids_by_type.get("reagent_order", set())
    orders = db.query(ReagentOrder).filter(ReagentOrder.id.in_(order_ids)).all() if order_ids else []
    supply_ids = supply_entity_ids | {o.supply_id for o in orders if o.supply_id}
    supply_map = {sp.id: sp for sp in db.query(Supply).filter(Supply.id.in_(supply_ids)).all()} if supply_ids else {}
    for sp in supply_map.values():
        if sp.id in supply_entity_ids:
            labels[sp.id] = sp.name
            lineage[sp.id] = {"lot_id": None, "antibody_id": None}
    order_ab_ids = {o.antibody_id for o in orders if o.antibody_id} - set(ab_map.keys())
    if order_ab_ids:
        ab_map.update({a.id: a for a in db.query(Antibody).filter(Antibody.id.in_(order_ab_ids)).all()})
    for o in orders:
        supply = supply_map.get(o.supply_id) if o.supply_id else None
        item = antibody_label(ab_map.get(o.antibody_id)) or (supply.name if supply else None) or o.item_name
        labels[o.id] = f"Order: {item}" if item else "Order"
        lineage[o.id] = {"lot_id": None, "antibody_id": o.antibody_id}

    # ── Cocktail recipes ──
    cr_ids = ids_by_type.get("cocktail_recipe", set())
    if cr_ids:
        rows = db.query(CocktailRecipe).filter(CocktailRecipe.id.in_(cr_ids)).all()
        for r in rows:
            labels[r.id] = r.name
            lineage[r.id] = {"lot_id": None, "antibody_id": None, "cocktail_recipe_id": r.id, "cocktail_lot_id": None}

    # ── Cocktail lots ──
    cl_ids = ids_by_type.get("cocktail_lot", set())
    if cl_ids:
        cl_rows = db.query(CocktailLot).filter(CocktailLot.id.in_(cl_ids)).all()
        cl_recipe_ids = {c.recipe_id for c in cl_rows} - cr_ids
        if cl_recipe_ids:
            extra_recipes = db.query(CocktailRecipe).filter(CocktailRecipe.id.in_(cl_recipe_ids)).all()
        else:
            extra_recipes = []
        cr_map = {r.id: r for r in extra_recipes}
        # Also include recipes already loaded above
        for r_id in cr_ids:
            if r_id in labels and r_id not in cr_map:
                recipe_obj = db.query(CocktailRecipe).filter(CocktailRecipe.id == r_id).first()
                if recipe_obj:
                    cr_map[r_id] = recipe_obj
        for cl in cl_rows:
            recipe = cr_map.get(cl.recipe_id)
            if recipe:
                labels[cl.id] = f"{recipe.name} — Lot {cl.lot_number}"
            else:
                labels[cl.id] = f"Cocktail Lot {cl.lot_number}"
            lineage[cl.id] = {"lot_id": None, "antibody_id": None, "cocktail_recipe_id": cl.recipe_id, "cocktail_lot_id": cl.id}

    # ── Cocktail lot documents ──
    cld_ids = ids_by_type.get("cocktail_document", set())
    if cld_ids:
        cld_rows = db.query(CocktailLotDocument).filter(CocktailLotDocument.id.in_(cld_ids)).all()
        cld_lot_ids = {d.cocktail_lot_id for d in cld_rows}
        needed_cl_ids = cld_lot_ids - cl_ids
        if needed_cl_ids:
            extra_cls = db.query(CocktailLot).filter(CocktailLot.id.in_(needed_cl_ids)).all()
        else:
            extra_cls = []
        cl_map_doc = {c.id: c for c in extra_cls}
        # Also include cocktail lots already loaded above
        if cl_ids:
            for cl_row in cl_rows:
                if cl_row.id not in cl_map_doc:
                    cl_map_doc[cl_row.id] = cl_row
        for d in cld_rows:
            cl = cl_map_doc.get(d.cocktail_lot_id)
            if cl:
                labels[d.id] = f"Cocktail Lot {cl.lot_number}"
            else:
                labels[d.id] = d.file_name
            lineage[d.id] = {"lot_id": None, "antibody_id": None, "cocktail_recipe_id": cl.recipe_id if cl else None, "cocktail_lot_id": d.cocktail_lot_id}

    return labels, lineage


# ── Snapshots ─────────────────────────────────────────────────────────────
# Each snapshot_* helper returns the fields of a record that the audit log
# keeps as its before/after state. UUIDs, enums and dates are converted to
# strings or plain values, so the snapshot stays JSON-serializable and
# readable after the record changes.


def snapshot_vial(vial, *, db=None) -> dict:
    """Snapshot a vial. With ``db``, also record the storage unit and cell names.

    Names are stored rather than only the cell id, so the log still shows
    where the vial was after the cell is reused or the unit is renamed.
    """
    d = {
        "id": str(vial.id),
        "lot_id": str(vial.lot_id),
        "status": vial.status.value if vial.status else None,
        "location_cell_id": str(vial.location_cell_id) if vial.location_cell_id else None,
        "opened_at": str(vial.opened_at) if vial.opened_at else None,
        "opened_by": str(vial.opened_by) if vial.opened_by else None,
        "depleted_at": str(vial.depleted_at) if vial.depleted_at else None,
    }
    if db and vial.location_cell_id:
        from app.models.models import StorageCell, StorageUnit
        cell = db.get(StorageCell, vial.location_cell_id)
        if cell:
            unit = db.get(StorageUnit, cell.storage_unit_id)
            d["storage_unit"] = unit.name if unit else None
            d["storage_cell"] = cell.label or f"R{cell.row + 1}C{cell.col + 1}"
    return d


def snapshot_user(user) -> dict:
    """Audit snapshot of a user's identity, role and active flag; enough to show who gained
    or lost access, with no password data.
    """
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.value if user.role else None,
        "is_active": user.is_active,
        "lab_id": str(user.lab_id) if user.lab_id else None,
        "primary_user_id": str(user.primary_user_id) if user.primary_user_id else None,
    }


def snapshot_lab(lab) -> dict:
    """Audit snapshot of a lab's status, billing state, deletion dates and settings, so a
    settings or billing change shows exactly what moved.
    """
    return {
        "id": str(lab.id),
        "name": lab.name,
        "is_active": lab.is_active,
        "suspended_by_admin": getattr(lab, "suspended_by_admin", False),
        "billing_status": getattr(lab, "billing_status", None),
        "stripe_subscription_id": getattr(lab, "stripe_subscription_id", None),
        "trial_ends_at": str(lab.trial_ends_at) if getattr(lab, "trial_ends_at", None) else None,
        "current_period_end": str(lab.current_period_end) if getattr(lab, "current_period_end", None) else None,
        "cancel_at_period_end": getattr(lab, "cancel_at_period_end", False),
        "cancellation_reason": getattr(lab, "cancellation_reason", None),
        "plan_tier": getattr(lab, "plan_tier", "standard"),
        "organization_id": str(lab.organization_id) if getattr(lab, "organization_id", None) else None,
        "billed_with_lab_id": str(lab.billed_with_lab_id) if getattr(lab, "billed_with_lab_id", None) else None,
        "deleted_at": str(lab.deleted_at) if getattr(lab, "deleted_at", None) else None,
        "deletion_requested_at": str(lab.deletion_requested_at) if getattr(lab, "deletion_requested_at", None) else None,
        "settings": lab.settings or {},
    }


def snapshot_fluorochrome(fluoro) -> dict:
    """Audit snapshot of a lab's fluorochrome (name and display color)."""
    return {
        "id": str(fluoro.id),
        "name": fluoro.name,
        "color": fluoro.color,
        "is_active": fluoro.is_active,
        "lab_id": str(fluoro.lab_id),
    }


def snapshot_antibody(ab) -> dict:
    """Audit snapshot of a reagent's identity, stability and stock thresholds, including kit
    components, so a later reader can see what a lot was registered against.
    """
    return {
        "id": str(ab.id),
        "target": ab.target,
        "fluorochrome": ab.fluorochrome,
        "clone": ab.clone,
        "vendor": ab.vendor,
        "catalog_number": ab.catalog_number,
        "designation": ab.designation.value if ab.designation else None,
        "name": ab.name,
        "stability_days": ab.stability_days,
        "low_stock_threshold": ab.low_stock_threshold,
        "approved_low_threshold": ab.approved_low_threshold,
        "reorder_quantity": ab.reorder_quantity,
        "max_stock": ab.max_stock,
        "is_active": ab.is_active,
        "components": [
            {"target": c.target, "fluorochrome": c.fluorochrome, "clone": c.clone, "ordinal": c.ordinal}
            for c in (ab.components or [])
        ],
    }


def snapshot_lot(lot) -> dict:
    """Audit snapshot of a lot's QC state and archive flag, the fields lot changes actually move."""
    return {
        "id": str(lot.id),
        "lot_number": lot.lot_number,
        "qc_status": lot.qc_status.value if lot.qc_status else None,
        "qc_approved_by": str(lot.qc_approved_by) if lot.qc_approved_by else None,
        "is_archived": lot.is_archived,
    }


def snapshot_cocktail_recipe(recipe) -> dict:
    """Audit snapshot of a cocktail recipe: shelf life, renewals allowed and the antibodies
    and volumes it calls for.
    """
    return {
        "id": str(recipe.id),
        "name": recipe.name,
        "shelf_life_days": recipe.shelf_life_days,
        "max_renewals": recipe.max_renewals,
        "is_active": recipe.is_active,
        "components": [
            {"antibody_id": str(c.antibody_id), "volume_ul": c.volume_ul, "ordinal": c.ordinal}
            for c in (recipe.components or [])
        ],
    }


def snapshot_cocktail_lot(lot) -> dict:
    """Audit snapshot of a prepared cocktail batch: expiry, status, QC, renewals and where it is stored."""
    return {
        "id": str(lot.id),
        "lot_number": lot.lot_number,
        "recipe_id": str(lot.recipe_id),
        "expiration_date": str(lot.expiration_date) if lot.expiration_date else None,
        "status": lot.status.value if lot.status else None,
        "qc_status": lot.qc_status.value if lot.qc_status else None,
        "renewal_count": lot.renewal_count,
        "is_archived": lot.is_archived,
        "location_cell_id": str(lot.location_cell_id) if lot.location_cell_id else None,
    }


def snapshot_reagent_order(order) -> dict:
    """Audit snapshot of an order's item, quantities, price, purchasing details and status,
    so the history shows each stage and who moved it.
    """
    def _id(value):
        return str(value) if value else None

    return {
        "id": str(order.id),
        "antibody_id": _id(order.antibody_id),
        "supply_id": _id(order.supply_id),
        "item_name": order.item_name,
        "vendor": order.vendor,
        "catalog_number": order.catalog_number,
        "quantity": order.quantity,
        "units_per_package": order.units_per_package,
        "quantity_received": order.quantity_received,
        "unit_price": str(order.unit_price) if order.unit_price is not None else None,
        "cost_center": order.cost_center,
        "notes": order.notes,
        "status": order.status.value if order.status else None,
        "approved_by": _id(order.approved_by),
        "rejection_note": order.rejection_note,
        "ordered_by": _id(order.ordered_by),
        "po_number": order.po_number,
        "vendor_order_number": order.vendor_order_number,
        "expected_date": order.expected_date.isoformat() if order.expected_date else None,
        "cancelled_by": _id(order.cancelled_by),
        "cancel_note": order.cancel_note,
    }
