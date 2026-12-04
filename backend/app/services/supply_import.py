"""Set up or edit many supplies at once from a spreadsheet (CSV).

The lab downloads its supply list (or a starter sheet when it has none),
edits it in Excel or Sheets, and uploads it. Each row is matched to an
existing supply by name, ignoring case, and updated; any other row creates a
new supply. A blank cell leaves that field as it is. "In stock now" records a
shelf count, so a lab can enter its starting stock in the same sheet.

Uploads are previewed first. Nothing is saved unless every row is valid, so
a sheet is never half-imported. Each change goes through the usual supply
service calls and is audited the same way as an edit in the app.
"""
import csv
import io
import re
from dataclasses import dataclass, field

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models.models import Supply, User
from app.schemas.schemas import SupplyCountEntry, SupplyCreate, SupplyImportResult, SupplyImportRow, SupplyUpdate
from app.services import supply_service
from app.services.csv_renderer import _CONTROL_PREFIXES, _FORMULA_CHARS, safe_csv_cell
from app.services.stock_levels import max_stock_error

MAX_ROWS = 2000
MAX_BYTES = 1_000_000

# Spreadsheet column → supply field, in the order the downloaded sheet uses.
COLUMNS = (
    ("Name", "name"),
    ("Category", "category"),
    ("Location", "location"),
    ("Vendor", "vendor"),
    ("Catalog #", "catalog_number"),
    ("Counted by the", "unit_name"),
    ("Ordered by the", "package_name"),
    ("Units per pack", "units_per_package"),
    ("Reorder at", "low_stock_threshold"),
    ("Order quantity", "reorder_quantity"),
    ("Max stock", "max_stock"),
    ("Track lot and expiry", "tracks_expiry"),
    ("Barcode", "barcode"),
    ("Notes", "notes"),
    ("In stock now", "in_stock"),
)

# Other headings people are likely to use for the same columns.
_ALIASES = {
    "item": "name", "itemname": "name", "description": "name", "product": "name",
    "catalog": "catalog_number", "catalognumber": "catalog_number", "catno": "catalog_number", "cat": "catalog_number",
    "unit": "unit_name", "countedby": "unit_name", "countedin": "unit_name",
    "pack": "package_name", "package": "package_name", "orderedby": "package_name", "orderedin": "package_name",
    "perpack": "units_per_package", "unitsperpackage": "units_per_package", "packsize": "units_per_package",
    "reorderlevel": "low_stock_threshold", "reorderpoint": "low_stock_threshold", "lowstock": "low_stock_threshold",
    "minimum": "low_stock_threshold", "min": "low_stock_threshold", "par": "low_stock_threshold",
    "orderqty": "reorder_quantity", "reorderquantity": "reorder_quantity",
    "max": "max_stock", "maximum": "max_stock", "maxlevel": "max_stock", "maxinstock": "max_stock",
    "tracksexpiry": "tracks_expiry", "expiry": "tracks_expiry", "tracklotandexpiry": "tracks_expiry",
    "instock": "in_stock", "onhand": "in_stock", "quantity": "in_stock", "count": "in_stock", "qty": "in_stock",
}
_INT_FIELDS = ("units_per_package", "low_stock_threshold", "reorder_quantity", "max_stock", "in_stock")
_YES = {"yes", "y", "true", "1", "x"}
_NO = {"no", "n", "false", "0"}

# Shown on the starter sheet so a lab sees what a filled-in row looks like.
_EXAMPLES = (
    ("Nitrile gloves, M", "Gloves", "Room 210, shelf B", "Fisher Scientific", "19-130-1597B",
     "box", "case", "10", "6", "2", "20", "no", "", "", "14"),
    ("FACS Lysing Solution 10X", "Buffers", "Cytometer room, fridge 2", "BD Biosciences", "349202",
     "bottle", "", "", "2", "3", "", "yes", "", "Store at room temperature", ""),
)


def _unescape(cell: str) -> str:
    """Undo safe_csv_cell's leading quote, so "-80 Freezer" survives a download and re-upload.

    Excel shows the quote-prefixed text as plain text but may keep the quote
    when the sheet is saved as CSV again.
    """
    rest = cell[1:]
    if cell.startswith("'") and (rest.startswith(_CONTROL_PREFIXES) or rest.lstrip().startswith(_FORMULA_CHARS)):
        return rest
    return cell


def _key(heading: str) -> str:
    """Reduce a column heading to lowercase letters and digits, so "Units per case",
    "units_per_case" and "UNITS PER CASE " all match the same column.
    """
    return re.sub(r"[^a-z0-9]", "", heading.lower())


_HEADINGS = {_key(label): name for label, name in COLUMNS} | _ALIASES


def export_csv(db: Session, lab_id) -> str:
    """The lab's supplies in the import layout, or a starter sheet with examples when it has none.

    "In stock now" is left blank: filling it in is how a count is entered, and
    re-uploading the sheet unchanged then changes nothing.
    """
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([label for label, _ in COLUMNS])
    supplies = supply_service.list_supplies(db, lab_id, include_inactive=False)
    if not supplies:
        writer.writerows(_EXAMPLES)
    for s in supplies:
        values = {
            **{name: getattr(s, name, None) for _, name in COLUMNS},
            "units_per_package": s.units_per_package if s.package_name else None,
            "tracks_expiry": "yes" if s.tracks_expiry else "no",
            "in_stock": None,
        }
        writer.writerow([safe_csv_cell("" if values[name] is None else values[name]) for _, name in COLUMNS])
    return out.getvalue()


@dataclass
class _Row:
    """One sheet row being imported: its spreadsheet row number (as Excel shows it, for
    error messages), its cell values by field, and the problems found in it.
    """
    number: int
    values: dict
    errors: list[str] = field(default_factory=list)


def _read_rows(raw: bytes) -> tuple[list[_Row], list[str]]:
    """Parse the upload into rows of field values, plus the headings that weren't recognized."""
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is too large. Split it into sheets of under 2,000 rows.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Excel on Windows saves CSV in this encoding.
    reader = csv.reader(io.StringIO(text))
    headings = next(reader, None)
    if not headings:
        raise HTTPException(status_code=422, detail="The file is empty")
    fields = [_HEADINGS.get(_key(h)) for h in headings]
    if "name" not in fields:
        raise HTTPException(status_code=422, detail='The sheet needs a "Name" column. Start from the downloaded sheet.')
    ignored = [h.strip() for h, f in zip(headings, fields) if not f and h.strip()]

    rows: list[_Row] = []
    for number, cells in enumerate(reader, start=2):  # Row 1 is the headings, as numbered in Excel.
        values = {f: _unescape(cell).strip() for f, cell in zip(fields, cells) if f and _unescape(cell).strip()}
        if not values:
            continue
        rows.append(_Row(number, values))
        if len(rows) > MAX_ROWS:
            raise HTTPException(status_code=413, detail=f"Import at most {MAX_ROWS} rows at a time")
    if not rows:
        raise HTTPException(status_code=422, detail="The sheet has no rows to import")
    return rows, ignored


def _parse_values(row: _Row) -> dict:
    """Turn a row's text cells into typed field values, noting any that can't be read."""
    parsed: dict = {}
    for name, text in row.values.items():
        if name in _INT_FIELDS:
            try:
                parsed[name] = int(float(text.replace(",", "")))
            except ValueError:
                row.errors.append(f'{_label(name)} must be a number, not "{text}"')
        elif name == "tracks_expiry":
            if text.lower() in _YES:
                parsed[name] = True
            elif text.lower() in _NO:
                parsed[name] = False
            else:
                row.errors.append(f'{_label(name)} must be yes or no, not "{text}"')
        else:
            parsed[name] = text
    return parsed


def _label(name: str) -> str:
    """The column heading the sheet uses for a field, so errors name the column the user sees."""
    return next(label for label, n in COLUMNS if n == name)


def _validation_messages(err: ValidationError) -> list[str]:
    """Turn schema validation errors into one plain message per problem, naming the sheet's
    column rather than the internal field.
    """
    messages = []
    for e in err.errors():
        name = e["loc"][0] if e["loc"] else ""
        label = _label(name) if any(n == name for _, n in COLUMNS) else str(name)
        messages.append(f"{label}: {e['msg'].lower()}")
    return messages


def _changed_fields(supply: Supply, changes: dict) -> list[str]:
    """Which of the row's values differ from the saved supply, so the preview can say "no
    changes" for rows re-uploaded as they were.
    """
    return [name for name, value in changes.items() if getattr(supply, name) != value]


def import_supplies(db: Session, user: User, lab_id, raw: bytes, apply: bool) -> SupplyImportResult:
    """Preview an uploaded sheet, or (with ``apply``) save it when every row is valid.

    Raises 422 when ``apply`` is set and any row has an error; the preview
    lists them so they can be fixed in the sheet.
    """
    rows, ignored = _read_rows(raw)
    existing = {s.name.strip().lower(): s for s in supply_service.list_supplies(db, lab_id, include_inactive=True)}
    seen: dict[str, int] = {}
    plans: list[tuple[_Row, Supply | None, dict, int | None]] = []
    out_rows: list[SupplyImportRow] = []

    for row in rows:
        values = _parse_values(row)
        name = values.get("name", "")
        in_stock = values.pop("in_stock", None)
        if not name:
            row.errors.append("Name is missing")
        elif name.lower() in seen:
            row.errors.append(f"Same name as row {seen[name.lower()]}")
        else:
            seen[name.lower()] = row.number
        supply = existing.get(name.lower()) if name else None
        # Match the lab's saved spelling now, so a sheet typed in another case
        # neither reports a location change nor renames the location.
        if "location" in values:
            values["location"] = supply_service.canonical_location(db, lab_id, values["location"])
        # A pack size only means something with a pack name; a sheet that gives
        # just a count per pack for an item bought singly would be confusing.
        pack = values.get("package_name", supply.package_name if supply else None)
        if values.get("units_per_package", 1) > 1 and not pack:
            row.errors.append('Fill in "Ordered by the" (e.g. case) to use "Units per pack"')
        if pack and "units_per_package" not in values and not supply:
            row.errors.append(f'Fill in how many {values.get("unit_name", "units")} come in one {pack}')
        level_error = max_stock_error(
            values.get("low_stock_threshold", supply.low_stock_threshold if supply else None),
            values.get("max_stock", supply.max_stock if supply else None),
        )
        if level_error:
            row.errors.append(level_error)
        tracks = values.get("tracks_expiry", supply.tracks_expiry if supply else False)
        if in_stock is not None:
            if in_stock < 0:
                row.errors.append("In stock now can't be negative")
            elif tracks:
                row.errors.append("This item tracks lots: receive its stock with lot and expiry instead of In stock now")
            elif supply and not supply.is_active:
                row.errors.append("This supply is archived. Restore it before entering stock")
        try:
            if supply:
                SupplyUpdate(**values)
            else:
                SupplyCreate(**values)
        except ValidationError as err:
            row.errors.extend(_validation_messages(err))

        changes = values if not supply else {k: v for k, v in values.items() if k != "name"}
        changed = _changed_fields(supply, changes) if supply else []
        action = "create" if not supply else ("update" if changed else "unchanged")
        out_rows.append(SupplyImportRow(
            row=row.number, name=name or None, action=action,
            changes=[_label(n) for n in changed], in_stock=in_stock, errors=row.errors,
        ))
        plans.append((row, supply, changes if supply else values, in_stock))

    error_count = sum(1 for r in out_rows if r.errors)
    result = SupplyImportResult(
        rows=out_rows,
        created=sum(1 for r in out_rows if r.action == "create"),
        updated=sum(1 for r in out_rows if r.action == "update"),
        counted=sum(1 for r in out_rows if r.in_stock is not None),
        errors=error_count,
        ignored_columns=ignored,
        applied=False,
    )
    if not apply:
        return result
    if error_count:
        raise HTTPException(status_code=422, detail="Fix the rows with problems and upload the sheet again")

    counts: list[SupplyCountEntry] = []
    for row, supply, values, in_stock in plans:
        if supply is None:
            supply = supply_service.create_supply(db, user, SupplyCreate(**values))
        elif _changed_fields(supply, values):
            locked = supply_service.get_supply(db, lab_id, supply.id, for_update=True)
            supply_service.update_supply(db, user, locked, SupplyUpdate(**values))
        if in_stock is not None:
            counts.append(SupplyCountEntry(supply_id=supply.id, counted=in_stock))
    if counts:
        db.flush()
        supply_service.record_counts(db, user, lab_id, counts, "Entered from a spreadsheet")
    result.applied = True
    return result
