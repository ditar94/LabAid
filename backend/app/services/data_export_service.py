"""Full lab data export: every record a lab keeps, plus its uploaded documents, in one zip.

Lab admins download this so their data is never locked inside LabAid. Each
table becomes a CSV that opens in Excel, and every stored document (QC
certificates, packing slips, invoices) is copied into ``documents/``. Rows
keep their IDs so the CSVs can be joined, and each reference to a person,
reagent, lot or supply also gets a readable name column beside it.
"""

import csv
import io
import json
import logging
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.models import (
    Antibody,
    AuditLog,
    CocktailLot,
    CocktailLotDocument,
    CocktailLotSource,
    CocktailRecipe,
    CocktailRecipeComponent,
    Fluorochrome,
    Lab,
    Lot,
    LotDocument,
    LotRequest,
    ReagentComponent,
    ReagentOrder,
    ReagentOrderDocument,
    ReagentOrderReceipt,
    StorageCell,
    StorageUnit,
    SupportTicket,
    Supply,
    SupplyBatch,
    SupplyMovement,
    TicketReply,
    User,
    Vial,
)
from app.services.audit import is_support, log_audit
from app.services.csv_renderer import safe_csv_cell
from app.services.labels import antibody_label
from app.services.object_storage import object_storage

logger = logging.getLogger(__name__)

# Columns that are internal bookkeeping or secrets, never lab data.
_HIDDEN_COLUMNS = {
    "lab_id", "file_path", "storage_class",
    "expiry_alert_sent_at", "qc_alert_sent_at", "overstock_alert_sent_at",
    "target_normalized", "fluorochrome_normalized", "name_normalized",
    "hashed_password", "invite_token", "invite_token_expires_at",
    "failed_login_attempts", "locked_until", "must_change_password",
}


@dataclass(frozen=True)
class _Table:
    """One CSV in the export.

    Tables without their own ``lab_id`` are scoped through ``parent``, the
    lab-owned model they belong to, joined on ``parent_fk``.
    """
    filename: str
    model: type
    parent: type | None = None
    parent_fk: str | None = None


# Lab-owned models deliberately left out: LabAuthProvider holds SSO client
# secrets, DemoLead is a sales lead rather than lab data, and VendorCatalog is
# shared across labs. ExternalIdentity is sign-in plumbing for users.csv rows.
_TABLES = (
    _Table("reagents.csv", Antibody),
    _Table("reagent_components.csv", ReagentComponent, Antibody, "antibody_id"),
    _Table("reagent_lots.csv", Lot),
    _Table("vials.csv", Vial),
    _Table("supplies.csv", Supply),
    _Table("supply_batches.csv", SupplyBatch),
    _Table("supply_movements.csv", SupplyMovement),
    _Table("orders.csv", ReagentOrder),
    _Table("order_receipts.csv", ReagentOrderReceipt, ReagentOrder, "order_id"),
    _Table("lot_requests.csv", LotRequest),
    _Table("cocktail_recipes.csv", CocktailRecipe),
    _Table("cocktail_recipe_components.csv", CocktailRecipeComponent, CocktailRecipe, "recipe_id"),
    _Table("cocktail_lots.csv", CocktailLot),
    _Table("cocktail_lot_sources.csv", CocktailLotSource, CocktailLot, "cocktail_lot_id"),
    _Table("storage_units.csv", StorageUnit),
    _Table("storage_cells.csv", StorageCell, StorageUnit, "storage_unit_id"),
    _Table("fluorochromes.csv", Fluorochrome),
    _Table("users.csv", User),
    _Table("audit_log.csv", AuditLog),
    _Table("support_tickets.csv", SupportTicket),
    _Table("support_ticket_replies.csv", TicketReply, SupportTicket, "ticket_id"),
)

# Every kind of uploaded file LabAid stores (supply spreadsheet imports are
# read and discarded, not kept), with the folder its files go into and the
# column naming the record each file belongs to.
_DOCUMENT_TABLES = (
    ("reagent_lot_documents.csv", LotDocument, "documents/reagent-lots", "lot_id"),
    ("cocktail_lot_documents.csv", CocktailLotDocument, "documents/cocktail-lots", "cocktail_lot_id"),
    ("order_documents.csv", ReagentOrderDocument, "documents/orders", "order_id"),
)

_README = """LabAid data export
==================

Lab: {lab_name}
Exported: {exported_at}

Every record your lab keeps in LabAid, as CSV files that open in Excel or
Google Sheets, plus every document you uploaded.

How the files fit together
--------------------------
Each row has an "id". Columns ending in "_id" or "_by" point to a row in
another file (for example vials.csv "lot_id" is an "id" in reagent_lots.csv).
Next to each of those columns is a "(name)" column with the readable name,
so most files make sense on their own.

reagents.csv                    Antibodies and IVD kits
reagent_components.csv          Markers inside multi-marker kits
reagent_lots.csv                Lots, with expiry and QC approval
vials.csv                       Every vial: received, opened (when, by whom), depleted
supplies.csv                    General supplies
supply_batches.csv              Supply stock on the shelf, by lot where tracked
supply_movements.csv            Every supply count change
orders.csv                      Order requests and their status
order_receipts.csv              Each delivery received against an order
lot_requests.csv                Scanned lots submitted for approval
cocktail_recipes.csv            Cocktail recipes
cocktail_recipe_components.csv  Reagents in each recipe
cocktail_lots.csv               Prepared cocktail lots
cocktail_lot_sources.csv        Which reagent lot went into each cocktail lot
storage_units.csv               Freezer boxes and racks
storage_cells.csv               Positions in each storage unit
fluorochromes.csv               Fluorochrome colors
users.csv                       People in your lab
audit_log.csv                   The full audit trail: who changed what, and when
support_tickets.csv             Support requests your lab sent to LabAid
support_ticket_replies.csv      Replies on those support requests
reagent_lot_documents.csv       Documents uploaded to reagent lots
cocktail_lot_documents.csv      Documents uploaded to cocktail lots
order_documents.csv             Packing slips, invoices and other order documents

documents/                      The uploaded files themselves. The
                                "file_in_export" column in each *_documents.csv
                                gives each file's path in this folder.

Times are in UTC.
"""

_UNSAFE_PATH_CHARS = re.compile(r"[^A-Za-z0-9._ (),+-]+")


def _cell(value) -> str:
    """Render one database value as spreadsheet text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return value


def _safe_path_part(name: str | None, fallback: str) -> str:
    """Keep a user-typed lot number or file name from steering a path in the zip."""
    cleaned = _UNSAFE_PATH_CHARS.sub("_", name or "").strip(" .")
    return cleaned[:120] or fallback


class _Names:
    """Readable names for the IDs that rows point to, loaded once per export."""

    def __init__(self, db: Session, lab_id: UUID):
        self._db = db
        self.by_table: dict[str, dict] = {
            "users": {u.id: u.full_name for u in db.query(User).filter(User.lab_id == lab_id)},
            "antibodies": {a.id: antibody_label(a) for a in db.query(Antibody).filter(Antibody.lab_id == lab_id)},
            "lots": {lot.id: lot.lot_number for lot in db.query(Lot).filter(Lot.lab_id == lab_id)},
            "supplies": {s.id: s.name for s in db.query(Supply).filter(Supply.lab_id == lab_id)},
            "cocktail_recipes": {
                r.id: r.name for r in db.query(CocktailRecipe).filter(CocktailRecipe.lab_id == lab_id)
            },
            "cocktail_lots": {
                c.id: c.lot_number for c in db.query(CocktailLot).filter(CocktailLot.lab_id == lab_id)
            },
            "storage_units": {
                s.id: s.name for s in db.query(StorageUnit).filter(StorageUnit.lab_id == lab_id)
            },
        }

    def lookup(self, table: str, key) -> str:
        """Name for ``key`` in ``table``.

        Support staff act in a lab without belonging to it, so audit rows can
        name a user from outside the lab's own list; those are looked up once.
        """
        names = self.by_table[table]
        if key not in names and table == "users":
            user = self._db.get(User, key)
            names[key] = user.full_name if user else ""
        return names.get(key, "")


def _columns(model) -> list[tuple[str, str | None]]:
    """(column name, referenced table with readable names or None) for each exported column."""
    result = []
    for col in model.__table__.columns:
        if col.name in _HIDDEN_COLUMNS:
            continue
        target = next((fk.column.table.name for fk in col.foreign_keys), None)
        result.append((col.name, target))
    return result


def _header(columns: list[tuple[str, str | None]], names: _Names) -> list[str]:
    """CSV header for a table: each column, plus a readable "(name)" column after every id
    that points at a named row, so the export makes sense without joining tables by hand.
    """
    header = []
    for name, target in columns:
        header.append(name)
        if target in names.by_table:
            header.append(f"{name} (name)")
    return header


def _row(obj, columns: list[tuple[str, str | None]], names: _Names, extra: list | None = None) -> list:
    """One CSV row for a database row, with the readable name after each id column and every
    cell made safe against spreadsheet formulas.
    """
    row = []
    for name, target in columns:
        value = getattr(obj, name)
        row.append(_cell(value))
        if target in names.by_table:
            row.append(names.lookup(target, value) if value is not None else "")
    row.extend(extra or [])
    return [safe_csv_cell(v) for v in row]


def _write_csv(zf: zipfile.ZipFile, filename: str, header: list[str], rows) -> int:
    """Write one table into the export zip and return how many rows it held, for the export's summary."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    count = 0
    for row in rows:
        writer.writerow(row)
        count += 1
    # A byte-order mark makes Excel read the file as UTF-8, so names like "µL" survive.
    zf.writestr(filename, "﻿" + buf.getvalue())
    return count


def _query(db: Session, lab_id: UUID, table: _Table):
    """All of a table's rows for this lab, oldest first. Tables without their own lab_id
    (such as vials of a lot) are reached through their parent, so nothing from another lab
    can leak in.
    """
    if table.parent is None:
        q = db.query(table.model).filter(table.model.lab_id == lab_id)
    else:
        q = (
            db.query(table.model)
            .join(table.parent, getattr(table.model, table.parent_fk) == table.parent.id)
            .filter(table.parent.lab_id == lab_id)
        )
    order = getattr(table.model, "created_at", None)
    return q.order_by(order if order is not None else table.model.id)


def _read_document(file_path: str) -> bytes | None:
    """Fetch a stored file's bytes, from object storage or the local uploads folder."""
    try:
        if object_storage.enabled and not file_path.startswith("uploads"):
            data, _ = object_storage.download(file_path)
            return data.read()
        if os.path.exists(file_path):
            with open(file_path, "rb") as fh:
                return fh.read()
    except Exception:
        logger.warning("Data export could not read a stored document (%s)", file_path)
    return None


def _document_folders(db: Session, lab_id: UUID, names: _Names) -> dict[str, dict]:
    """Folder name for each parent record, so a person browsing the zip can find a file.

    Reagent lots read "CD3-FITC - lot 12345", cocktail lots "Recipe - lot C-01"
    and orders "2026-11-04 CD3-FITC (ab12cd34)"; the short ID keeps two orders
    of the same item on the same day apart.
    """
    lots = {
        lot.id: f"{names.lookup('antibodies', lot.antibody_id)} - lot {lot.lot_number}"
        for lot in db.query(Lot).filter(Lot.lab_id == lab_id)
    }
    cocktail_lots = {
        c.id: f"{names.lookup('cocktail_recipes', c.recipe_id)} - lot {c.lot_number}"
        for c in db.query(CocktailLot).filter(CocktailLot.lab_id == lab_id)
    }
    orders = {}
    for o in db.query(ReagentOrder).filter(ReagentOrder.lab_id == lab_id):
        item = (
            names.lookup("antibodies", o.antibody_id) if o.antibody_id
            else names.lookup("supplies", o.supply_id) if o.supply_id
            else o.item_name or "order"
        )
        day = o.created_at.strftime("%Y-%m-%d") if o.created_at else ""
        orders[o.id] = f"{day} {item} ({str(o.id)[:8]})".strip()
    return {"lot_id": lots, "cocktail_lot_id": cocktail_lots, "order_id": orders}


def _write_documents(zf: zipfile.ZipFile, db: Session, lab_id: UUID, names: _Names) -> dict[str, int]:
    """Copy every kept document into the zip and write one index CSV per document table.

    Deleted documents stay in the index, as the record of what was removed and
    by whom, but their files are not copied.
    """
    folders = _document_folders(db, lab_id, names)
    counts: dict[str, int] = {}
    used_paths: set[str] = set()
    for filename, model, folder, parent_fk in _DOCUMENT_TABLES:
        columns = _columns(model)
        header = _header(columns, names) + ["file_in_export"]
        rows = []
        for doc in _query(db, lab_id, _Table(filename, model)):
            in_export = ""
            if not doc.is_deleted:
                parent_key = getattr(doc, parent_fk)
                parent_name = folders[parent_fk].get(parent_key)
                directory = f"{folder}/{_safe_path_part(parent_name, str(parent_key)[:8])}"
                path = _unique_path(f"{directory}/{_safe_path_part(doc.file_name, 'document')}", used_paths)
                data = _read_document(doc.file_path)
                if data is None:
                    in_export = "missing: the stored file could not be read"
                else:
                    zf.writestr(path, data)
                    in_export = path
            rows.append(_row(doc, columns, names, [in_export]))
        counts[filename] = _write_csv(zf, filename, header, rows)
    return counts


def _unique_path(path: str, used: set[str]) -> str:
    """Add " (2)", " (3)" before the extension when two files share a name."""
    candidate, n = path, 1
    stem, dot, ext = path.rpartition(".")
    if not dot or "/" in ext:
        stem, dot, ext = path, "", ""
    while candidate in used:
        n += 1
        candidate = f"{stem} ({n}){dot}{ext}"
    used.add(candidate)
    return candidate


def build_lab_export(db: Session, lab_id: UUID) -> tuple[str, dict[str, int]]:
    """Write the lab's full export to a temporary zip file.

    Returns the file's path and the row count per CSV. The caller deletes the
    file once it has been sent. Building on disk rather than in memory keeps a
    lab with many documents from exhausting the server's memory.
    """
    lab = db.query(Lab).filter(Lab.id == lab_id).one()
    names = _Names(db, lab_id)
    fd, path = tempfile.mkstemp(prefix="labaid-export-", suffix=".zip")
    os.close(fd)
    counts: dict[str, int] = {}
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("README.txt", _README.format(
                lab_name=lab.name,
                exported_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            ))
            for table in _TABLES:
                columns = _columns(table.model)
                counts[table.filename] = _write_csv(
                    zf, table.filename, _header(columns, names),
                    (_row(obj, columns, names) for obj in _query(db, lab_id, table)),
                )
            counts.update(_write_documents(zf, db, lab_id, names))
    except Exception:
        os.remove(path)
        raise
    return path, counts


def export_lab_data(db: Session, user: User) -> tuple[str, str]:
    """Build the export for the user's lab and record the download in the audit log.

    Returns (temporary zip path, download file name). A full export is the
    whole lab's data leaving the system, so the audit trail notes who took it
    and how much it held. The caller commits.
    """
    lab = db.query(Lab).filter(Lab.id == user.lab_id).one()
    path, counts = build_lab_export(db, lab.id)
    documents = sum(counts[name] for name, *_ in _DOCUMENT_TABLES)
    log_audit(
        db, lab_id=lab.id, user_id=user.id,
        action="lab.data_exported", entity_type="lab", entity_id=lab.id,
        after_state={"rows": counts},
        note=f"Full data export downloaded ({documents} document records)",
        is_support_action=is_support(user),
    )
    return path, export_filename(lab.name)


def export_filename(lab_name: str) -> str:
    """Download name such as ``LabAid-export-Smith_Lab-2026-12-03.zip``."""
    return f"LabAid-export-{_safe_path_part(lab_name, 'lab').replace(' ', '_')}-{date.today().isoformat()}.zip"
